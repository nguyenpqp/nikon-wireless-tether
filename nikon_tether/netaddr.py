from __future__ import annotations

import ctypes
import logging
import socket
import struct
import sys
from typing import NamedTuple

log = logging.getLogger(__name__)

# Probe targets for the UDP-connect trick. No packet is sent; the OS only picks the
# outgoing interface. Only the fallback uses the whole list.
_PROBE_TARGETS = ("8.8.8.8", "192.168.1.1", "192.168.0.1", "10.0.0.1", "172.16.0.1")

_AF_INET = 2
# Same values on macOS and Linux.
_IFF_UP, _IFF_LOOPBACK, _IFF_POINTOPOINT, _IFF_RUNNING = 0x1, 0x8, 0x10, 0x40


class Interface(NamedTuple):
    address: str
    up: bool
    loopback: bool
    # VPN and other tunnels. Their peer is one remote host, never the camera.
    tunnel: bool


class _IfAddrs(ctypes.Structure):
    pass


# macOS and Linux order these pointers the same way; only sockaddr differs (see below).
_IfAddrs._fields_ = [
    ("next", ctypes.POINTER(_IfAddrs)),
    ("name", ctypes.c_char_p),
    ("flags", ctypes.c_uint),
    ("addr", ctypes.c_void_p),
    ("netmask", ctypes.c_void_p),
    ("dest", ctypes.c_void_p),
    ("data", ctypes.c_void_p),
]


def _read_posix() -> list[Interface]:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.getifaddrs.argtypes = [ctypes.POINTER(ctypes.POINTER(_IfAddrs))]
    libc.freeifaddrs.argtypes = [ctypes.POINTER(_IfAddrs)]
    head = ctypes.POINTER(_IfAddrs)()
    if libc.getifaddrs(ctypes.byref(head)) != 0:
        raise OSError(ctypes.get_errno(), "getifaddrs failed")
    found = []
    try:
        node = head
        while node:
            entry = node.contents
            node = entry.next
            if not entry.addr:
                continue
            # sockaddr_in: macOS is {u8 len, u8 family, port, addr}, Linux is {u16 family, port, addr}.
            raw = ctypes.string_at(entry.addr, 8)
            family = raw[1] if sys.platform == "darwin" else struct.unpack("=H", raw[:2])[0]
            if family != _AF_INET:
                continue
            flags = entry.flags
            found.append(
                Interface(
                    socket.inet_ntoa(raw[4:8]),
                    up=bool(flags & _IFF_UP and flags & _IFF_RUNNING),
                    loopback=bool(flags & _IFF_LOOPBACK),
                    tunnel=bool(flags & _IFF_POINTOPOINT),
                )
            )
    finally:
        libc.freeifaddrs(head)
    return found


# Windows: GetAdaptersAddresses, laid out as in iptypes.h. Only the leading fields are
# declared; the buffer is allocated by the OS and read through these.
_IF_TYPE_PPP, _IF_TYPE_LOOPBACK, _IF_TYPE_TUNNEL = 23, 24, 131
_IF_OPER_UP = 1
_ERROR_BUFFER_OVERFLOW = 111
# Skip anycast, multicast and DNS server lists.
_GAA_FLAGS = 0x2 | 0x4 | 0x8


class _SocketAddress(ctypes.Structure):
    _fields_ = [("sockaddr", ctypes.c_void_p), ("length", ctypes.c_int)]


class _UnicastAddress(ctypes.Structure):
    pass


_UnicastAddress._fields_ = [
    ("length", ctypes.c_ulong),
    ("flags", ctypes.c_ulong),
    ("next", ctypes.POINTER(_UnicastAddress)),
    ("address", _SocketAddress),
]


class _AdapterAddresses(ctypes.Structure):
    pass


_AdapterAddresses._fields_ = [
    ("length", ctypes.c_ulong),
    ("if_index", ctypes.c_ulong),
    ("next", ctypes.POINTER(_AdapterAddresses)),
    ("adapter_name", ctypes.c_char_p),
    ("first_unicast", ctypes.POINTER(_UnicastAddress)),
    ("first_anycast", ctypes.c_void_p),
    ("first_multicast", ctypes.c_void_p),
    ("first_dns_server", ctypes.c_void_p),
    ("dns_suffix", ctypes.c_wchar_p),
    ("description", ctypes.c_wchar_p),
    ("friendly_name", ctypes.c_wchar_p),
    ("physical_address", ctypes.c_ubyte * 8),
    ("physical_address_length", ctypes.c_ulong),
    ("flags", ctypes.c_ulong),
    ("mtu", ctypes.c_ulong),
    ("if_type", ctypes.c_ulong),
    ("oper_status", ctypes.c_int),
]


def _read_windows() -> list[Interface]:
    iphlpapi = ctypes.WinDLL("iphlpapi")  # type: ignore[attr-defined]
    size = ctypes.c_ulong(16 * 1024)
    for _ in range(3):
        buffer = ctypes.create_string_buffer(size.value)
        status = iphlpapi.GetAdaptersAddresses(_AF_INET, _GAA_FLAGS, None, buffer, ctypes.byref(size))
        if status != _ERROR_BUFFER_OVERFLOW:
            break
    if status != 0:
        raise OSError(status, "GetAdaptersAddresses failed")
    found = []
    adapter = ctypes.cast(buffer, ctypes.POINTER(_AdapterAddresses))
    while adapter:
        info = adapter.contents
        unicast = info.first_unicast
        while unicast:
            sockaddr = ctypes.string_at(unicast.contents.address.sockaddr, 8)
            if struct.unpack("=H", sockaddr[:2])[0] == _AF_INET:
                found.append(
                    Interface(
                        socket.inet_ntoa(sockaddr[4:8]),
                        up=info.oper_status == _IF_OPER_UP,
                        loopback=info.if_type == _IF_TYPE_LOOPBACK,
                        tunnel=info.if_type in (_IF_TYPE_TUNNEL, _IF_TYPE_PPP),
                    )
                )
            unicast = unicast.contents.next
        adapter = info.next
    return found


def _read_interfaces() -> list[Interface]:
    return _read_windows() if sys.platform == "win32" else _read_posix()


def _usable(address: str) -> bool:
    return not address.startswith(("127.", "169.254.", "0."))


def _outgoing_address(target: str) -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((target, 9))
            return s.getsockname()[0]
        except OSError:
            return None


def _default_route_address() -> str | None:
    return _outgoing_address(_PROBE_TARGETS[0])


def _probed_addresses() -> list[str]:
    found: list[str] = []

    def add(ip: str | None) -> None:
        if ip and _usable(ip) and ip not in found:
            found.append(ip)

    for target in _PROBE_TARGETS:
        add(_outgoing_address(target))
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            add(info[4][0])
    except socket.gaierror:
        pass
    return found


def local_ipv4_addresses() -> list[str]:
    """The PC's IPv4 addresses, the default-route one first.

    Read from the interface list so a camera access point is found even when it has no
    gateway and another subnet. The UDP probes only run if that read fails.
    """
    try:
        found: list[str] = []
        for interface in _read_interfaces():
            if interface.up and not interface.loopback and not interface.tunnel and _usable(interface.address):
                if interface.address not in found:
                    found.append(interface.address)
    except Exception:
        log.warning("Không đọc được danh sách card mạng, dùng cách dò địa chỉ", exc_info=True)
        return _probed_addresses()
    if not found:
        # An unsupported sockaddr layout (BSD) decodes to nothing without raising.
        return _probed_addresses()
    first = _default_route_address()
    if first in found:
        found.remove(first)
        found.insert(0, first)
    return found
