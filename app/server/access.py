from __future__ import annotations

import enum
import ipaddress
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from ..library.photo_library import PhotoLibrary

if TYPE_CHECKING:
    from ..share.albums import Album


class Role(enum.Enum):
    ADMIN = "admin"
    VIEWER = "viewer"
    VISITOR = "visitor"


EVERYONE = frozenset(Role)
LAN = frozenset({Role.ADMIN, Role.VIEWER})
ADMIN = frozenset({Role.ADMIN})


@dataclass(frozen=True)
class Scope:
    role: Role
    library: PhotoLibrary
    path: str
    album: Album | None = None
    client: str = ""


@dataclass(frozen=True)
class Reply:
    status: int
    body: bytes
    content_type: str = "text/plain"
    headers: tuple[tuple[str, str], ...] = ()


_LOOPBACK_NAMES = {"localhost", "127.0.0.1", "::1"}
_HOST_HEADER = re.compile(r"(?:\[(?P<v6>[0-9a-fA-F:.]+)\]|(?P<name>[^:\[\]@/\s]+))(?::\d*)?")


def host_allowed(header: str | None) -> bool:
    """A DNS rebinding page reaches this server under its own domain name, so only localhost and IP literals pass."""
    match = _HOST_HEADER.fullmatch(header or "")
    if not match:
        return False
    try:
        if match["v6"]:
            ipaddress.IPv6Address(match["v6"])
        elif match["name"].lower() != "localhost":
            ipaddress.IPv4Address(match["name"])
    except ValueError:
        return False
    return True


def is_loopback(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.partition("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def same_machine_origin(origin: str | None, port: int) -> bool:
    """A web page in the PC's own browser also connects from loopback, so its Origin must be this viewer's."""
    try:
        parts = urlsplit(origin or "")
        return parts.scheme == "http" and parts.hostname in _LOOPBACK_NAMES and (parts.port or 80) == port
    except ValueError:
        return False
