from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.system import netaddr  # noqa: E402
from app.system.netaddr import Interface  # noqa: E402


def iface(address, up=True, loopback=False, tunnel=False):
    return Interface(address, up, loopback, tunnel)


def listed(interfaces, default_route=None):
    with mock.patch("app.system.netaddr._read_interfaces", return_value=interfaces), \
            mock.patch("app.system.netaddr._default_route_address", return_value=default_route):
        return netaddr.local_ipv4_addresses()


class ListingTests(unittest.TestCase):
    def test_camera_access_point_on_another_subnet_is_listed_beside_a_wired_default_route(self):
        """The camera's own Wi-Fi has no gateway, so no probe target routes through it; only the interface list shows it."""
        found = listed([iface("192.168.1.20"), iface("192.168.100.5")], default_route="192.168.1.20")

        self.assertEqual(found, ["192.168.1.20", "192.168.100.5"])

    def test_default_route_address_comes_first_wherever_the_system_lists_it(self):
        found = listed([iface("10.8.0.2"), iface("192.168.1.20"), iface("172.17.0.1")], default_route="192.168.1.20")

        self.assertEqual(found, ["192.168.1.20", "10.8.0.2", "172.17.0.1"])

    def test_without_a_default_route_every_address_is_still_listed(self):
        self.assertEqual(listed([iface("192.168.100.5")], default_route=None), ["192.168.100.5"])

    def test_loopback_and_link_local_are_never_offered_to_the_camera(self):
        found = listed([iface("127.0.0.1", loopback=True), iface("169.254.3.4"), iface("0.0.0.0"), iface("192.168.1.20")])

        self.assertEqual(found, ["192.168.1.20"])

    def test_an_interface_that_is_down_is_not_offered(self):
        self.assertEqual(listed([iface("192.168.5.5", up=False), iface("192.168.1.20")]), ["192.168.1.20"])

    def test_tunnel_addresses_are_dropped_even_when_they_carry_the_default_route(self):
        """A full-tunnel VPN owns the default route, yet the camera can only reach the PC over a broadcast link."""
        found = listed([iface("100.64.0.9", tunnel=True), iface("192.168.100.5")], default_route="100.64.0.9")

        self.assertEqual(found, ["192.168.100.5"])

    def test_an_address_on_two_interfaces_is_listed_once(self):
        self.assertEqual(listed([iface("192.168.1.20"), iface("192.168.1.20")]), ["192.168.1.20"])


class FailedReadTests(unittest.TestCase):
    def test_a_failed_native_read_is_logged_and_lists_no_address(self):
        """A broken read must not stop the launch or the admin page; they show no address instead."""
        for failure in (OSError("boom"), AttributeError("no getifaddrs")):
            with self.subTest(failure=failure), mock.patch("app.system.netaddr._read_interfaces", side_effect=failure), \
                    self.assertLogs("app.system.netaddr", "WARNING"):
                self.assertEqual(netaddr.local_ipv4_addresses(), [])


class NativeReadTests(unittest.TestCase):
    def test_the_real_interface_list_decodes_the_loopback_address_as_loopback(self):
        """Guards the struct layout: a wrong offset or flag mask would not yield 127.0.0.1 marked loopback."""
        found = netaddr._read_interfaces()

        self.assertIn(Interface("127.0.0.1", True, True, False), found)

    def test_a_call_is_fast_enough_for_the_admin_page_to_poll(self):
        import time

        start = time.perf_counter()
        for _ in range(20):
            netaddr.local_ipv4_addresses()

        self.assertLess((time.perf_counter() - start) / 20, 0.1)


if __name__ == "__main__":
    unittest.main()
