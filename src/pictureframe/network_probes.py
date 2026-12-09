"""Lesende Linux-Proben mit kurzen, vom Watchdog gesetzten Fristen."""

import asyncio
import errno
import json
import os
import re
import socket
from urllib.parse import urlsplit

from .network_config import Endpoint, NetworkConfig
from .network_state import Check, Result, Status


async def command(*args: str) -> tuple[int, str]:
    child = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "LC_ALL": "C"},
    )
    try:
        stdout, _ = await child.communicate()
    except asyncio.CancelledError:
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
        await child.communicate()
        raise
    return child.returncode, stdout.decode(errors="replace").strip()


def ip_records(output):
    records = json.loads(output)
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise ValueError("Unerwartete Ausgabe von ip")
    return records


async def tcp(endpoint: Endpoint, timeout: float, *, refusal_is_response=False) -> Result:
    # A numeric IPv4 address avoids resolver work, including on the Internet probes.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as conn:
        conn.setblocking(False)
        try:
            async with asyncio.timeout(timeout):
                await asyncio.get_running_loop().sock_connect(conn, (str(endpoint.ip), endpoint.port))
        except ConnectionRefusedError:
            if refusal_is_response:
                return Result(Status.UP, "gateway_refused_tcp")
            return Result(Status.DOWN, "tcp_refused")
        except TimeoutError:
            return Result(Status.DOWN, "tcp_timeout")
        except OSError as exc:
            if exc.errno in {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ECONNRESET,
                             errno.ETIMEDOUT, errno.ENETDOWN}:
                return Result(Status.DOWN, "tcp_unreachable")
            return Result(Status.UNKNOWN, "tcp_probe_error")
    return Result(Status.UP, "tcp_connected")


class LinuxProbes:
    def __init__(self, config: NetworkConfig):
        self.config = config
        self.methods = {
            Check.WLAN: self.wlan, Check.ADDRESS: self.address, Check.GATEWAY: self.gateway,
            Check.DNS: self.dns, Check.INTERNET: self.internet, Check.HA: self.home_assistant,
        }

    async def wlan(self):
        code, output = await command("iw", "dev", self.config.interface, "link")
        if code == 0 and output.startswith("Connected to "):
            return Result(Status.UP, "associated")
        if code == 0 and output == "Not connected.":
            return Result(Status.DOWN, "not_associated")
        return Result(Status.UNKNOWN, "wlan_probe_error")

    async def address(self):
        code, output = await command("ip", "-j", "-4", "addr", "show", "dev", self.config.interface)
        if code != 0:
            return Result(Status.UNKNOWN, "address_probe_error")
        for interface in ip_records(output):
            for entry in interface.get("addr_info", []):
                if entry.get("family") == "inet" and entry.get("scope") == "global":
                    return Result(Status.UP, "ipv4_configured")
        return Result(Status.DOWN, "ipv4_missing")

    async def gateway(self):
        target = self.config.gateway
        default, direct = await asyncio.gather(
            command("ip", "-j", "-4", "route", "show", "default", "dev", self.config.interface),
            command("ip", "-j", "-4", "route", "get", str(target.ip)),
        )
        if default[0] != 0:
            return Result(Status.UNKNOWN, "gateway_route_unverified")
        if not any(route.get("gateway") == str(target.ip) for route in ip_records(default[1])):
            return Result(Status.DOWN, "gateway_default_route_missing")
        if direct[0] != 0:
            return Result(Status.UNKNOWN, "gateway_route_unverified")
        if not any(route.get("dev") == self.config.interface and "gateway" not in route
                   and route.get("type") != "local" for route in ip_records(direct[1])):
            return Result(Status.DOWN, "gateway_not_on_configured_link")
        return await tcp(target, self.config.timing.timeout * 0.8, refusal_is_response=True)

    async def dns(self):
        code, output = await command(
            "dig", "-r", f"@{self.config.dns_server}", self.config.dns_name.rstrip(".") + ".",
            "A", "+tries=1", f"+time={max(1, int(self.config.timing.timeout - 0.5))}",
            "+noall", "+comments", "+answer",
        )
        response = re.search(r"\bstatus: ([A-Z]+),", output)
        if response:
            if response[1] != "NOERROR":
                return Result(Status.DOWN, f"dns_{response[1].lower()}")
            if re.search(r"^[^;\s]\S+\s+\d+\s+IN\s+A\s+\d", output, re.MULTILINE):
                return Result(Status.UP, "dns_answer")
            return Result(Status.DOWN, "dns_answer_missing")
        if code == 9:
            return Result(Status.DOWN, "dns_no_response")
        return Result(Status.UNKNOWN, "dns_probe_error")

    async def internet(self):
        results = await asyncio.gather(
            *(tcp(target, self.config.timing.timeout * 0.9) for target in self.config.internet)
        )
        if any(result.status == Status.UP for result in results):
            return Result(Status.UP, "internet_target_reachable")
        if all(result.status == Status.DOWN for result in results):
            return Result(Status.DOWN, "both_internet_targets_failed")
        return Result(Status.UNKNOWN, "internet_target_unverified")

    async def home_assistant(self):
        url = urlsplit(self.config.ha_url)
        options = []
        if self.config.ha_tls_name:
            port = url.port or 443
            name = self.config.ha_tls_name
            options = ["--resolve", f"{name}:{port}:{url.hostname}"]
            url = url._replace(netloc=f"{name}:{port}")
        code, output = await command(
            "curl", "--disable", "--noproxy", "*", "--proto", "=http,https", "--globoff",
            "--silent", "--output", "/dev/null", "--write-out", "%{response_code}",
            "--max-time", str(self.config.timing.timeout * 0.9), *options, "--url", url.geturl(),
        )
        if code == 0 and re.fullmatch(r"[1-5]\d\d", output):
            if int(output) == self.config.ha_status:
                return Result(Status.UP, "ha_expected_status")
            return Result(Status.DOWN, f"ha_unexpected_http_{output}")
        if code in {7, 18, 28, 52, 55, 56}:
            return Result(Status.DOWN, "ha_transport_failed")
        if code in {35, 51, 60, 77}:
            return Result(Status.UNKNOWN, "ha_tls_unverified")
        return Result(Status.UNKNOWN, "ha_probe_error")
