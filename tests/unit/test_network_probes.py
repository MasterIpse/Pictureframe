import asyncio
import sys
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

from pictureframe.network_config import Endpoint, NetworkConfig, Timing
from pictureframe.network_probes import LinuxProbes, command, tcp
from pictureframe.network_state import Result, Status


def config(ha_url="http://192.0.2.20:8123/", *, ha_tls_name=None):
    return NetworkConfig(
        interface="wlan0", gateway=Endpoint("192.0.2.1", 443),
        dns_server="192.0.2.53", dns_name="example.org",
        internet=(Endpoint("198.51.100.10", 443), Endpoint("203.0.113.10", 443)),
        ha_url=ha_url, ha_status=200, timing=Timing(), ha_tls_name=ha_tls_name,
    )


class ProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_wlan_disconnected_and_tool_error_are_distinct(self):
        probes = LinuxProbes(config())
        with patch("pictureframe.network_probes.command", new=AsyncMock(side_effect=[
            (0, "Connected to 00:11:22:33:44:55 (on wlan0)"), (0, "Not connected."), (1, ""),
        ])):
            self.assertEqual((await probes.wlan()).status, Status.UP)
            self.assertEqual((await probes.wlan()).status, Status.DOWN)
            self.assertEqual((await probes.wlan()).status, Status.UNKNOWN)

    async def test_ip_address_and_gateway_use_configured_interface(self):
        probes = LinuxProbes(config())
        with patch("pictureframe.network_probes.command", new=AsyncMock(side_effect=[
            (0, '[{"addr_info":[{"family":"inet","scope":"link"}]}]'),
            (0, '[{"addr_info":[{"family":"inet","scope":"global"}]}]'),
            (0, '[]'), (0, '[{"dev":"wlan0"}]'),
            (0, '[{"gateway":"192.0.2.1"}]'), (0, '[{"dev":"eth0"}]'),
            (0, '[{"gateway":"192.0.2.1"}]'), (0, '[{"dev":"wlan0"}]'),
        ])), patch("pictureframe.network_probes.tcp", new=AsyncMock(
            return_value=Result(Status.UP, "tcp_connected"),
        )) as connect:
            self.assertEqual((await probes.address()).status, Status.DOWN)
            self.assertEqual((await probes.address()).status, Status.UP)
            self.assertEqual((await probes.gateway()).reason, "gateway_default_route_missing")
            self.assertEqual((await probes.gateway()).status, Status.DOWN)
            self.assertEqual((await probes.gateway()).status, Status.UP)
            connect.assert_awaited_once()

    async def test_dns_distinguishes_answer_servfail_and_timeout(self):
        probes = LinuxProbes(config())
        with patch("pictureframe.network_probes.command", new=AsyncMock(side_effect=[
            (0, ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 1\n"
                "example.org. 300 IN A 192.0.2.10"),
            (0, ";; ->>HEADER<<- opcode: QUERY, status: SERVFAIL, id: 1"),
            (9, ""),
        ])) as probe:
            self.assertEqual((await probes.dns()).status, Status.UP)
            self.assertEqual(await probes.dns(), Result(Status.DOWN, "dns_servfail"))
            self.assertEqual(await probes.dns(), Result(Status.DOWN, "dns_no_response"))
            self.assertIn("@192.0.2.53", probe.call_args.args)

    async def test_internet_checks_two_targets_and_preserves_partial_success(self):
        probes = LinuxProbes(config())
        with patch("pictureframe.network_probes.tcp", new=AsyncMock(side_effect=[
            Result(Status.DOWN, "tcp_timeout"), Result(Status.UP, "tcp_connected"),
            Result(Status.DOWN, "tcp_timeout"), Result(Status.DOWN, "tcp_timeout"),
            Result(Status.DOWN, "tcp_timeout"), Result(Status.UNKNOWN, "tcp_probe_error"),
        ])):
            self.assertEqual((await probes.internet()).status, Status.UP)
            self.assertEqual((await probes.internet()).status, Status.DOWN)
            self.assertEqual((await probes.internet()).status, Status.UNKNOWN)

    async def test_ha_tls_name_pins_dns_and_certificate_error_is_unknown(self):
        probes = LinuxProbes(config("https://192.0.2.20:8123/health",
                                    ha_tls_name="ha.example.org"))
        with patch("pictureframe.network_probes.command", new=AsyncMock(
            return_value=(60, "000"),
        )) as probe:
            self.assertEqual(await probes.home_assistant(), Result(Status.UNKNOWN, "ha_tls_unverified"))
            self.assertIn("ha.example.org:8123:192.0.2.20", probe.call_args.args)
            self.assertIn("https://ha.example.org:8123/health", probe.call_args.args)

    async def test_subprocess_timeout_cancels_and_reaps_child(self):
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(command(sys.executable, "-c", "import time; time.sleep(20)"), 0.1)

    async def test_tcp_and_http_against_real_loopback_server(self):
        async def handler(reader, writer):
            try:
                await reader.readuntil(b"\r\n\r\n")
                writer.write(b"HTTP/1.1 302 Found\r\nLocation: /elsewhere\r\n"
                             b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                await writer.drain()
            except asyncio.IncompleteReadError:
                pass
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with server:
            port = server.sockets[0].getsockname()[1]
            probes = LinuxProbes(config(f"http://127.0.0.1:{port}/health"))
            self.assertEqual((await tcp(Endpoint("127.0.0.1", port), 1)).status, Status.UP)
            self.assertEqual(await probes.home_assistant(),
                             Result(Status.DOWN, "ha_unexpected_http_302"))
            probes = LinuxProbes(replace(probes.config, ha_status=302))
            self.assertEqual(await probes.home_assistant(), Result(Status.UP, "ha_expected_status"))
