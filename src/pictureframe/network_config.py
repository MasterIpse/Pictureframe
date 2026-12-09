"""Konfiguration der prüfenden Netzwerkkomponente."""

import math
import re
import tomllib
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Timing:
    interval: float = 10
    timeout: float = 3
    retry_delay: float = 1
    scheduler_slack: float = 1
    offline_after: float = 20
    stable_for: float = 30

    def __post_init__(self):
        for name, value in vars(self).items():
            if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{name} muss eine positive Anzahl Sekunden sein")
        if self.confirmation_budget >= self.interval:
            raise ValueError("Erstprobe und Wiederholung müssen in ein Prüfintervall passen")

    @property
    def confirmation_budget(self):
        return 2 * self.timeout + self.retry_delay + self.scheduler_slack

    @property
    def max_age(self):
        return self.interval + self.confirmation_budget


@dataclass(frozen=True)
class Endpoint:
    ip: IPv4Address
    port: int

    def __post_init__(self):
        object.__setattr__(self, "ip", IPv4Address(self.ip))
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("TCP-Port muss zwischen 1 und 65535 liegen")


@dataclass(frozen=True)
class NetworkConfig:
    interface: str
    gateway: Endpoint
    dns_server: str
    dns_name: str
    internet: tuple[Endpoint, Endpoint]
    ha_url: str
    ha_status: int
    timing: Timing
    ha_tls_name: str | None = None

    @classmethod
    def load(cls, path: Path):
        with path.open("rb") as stream:
            values = tomllib.load(stream)
        try:
            timing = Timing(**values.pop("timing", {}))
            gateway = Endpoint(**values.pop("gateway"))
            internet = tuple(Endpoint(**entry) for entry in values.pop("internet"))
            return cls(**values, gateway=gateway, internet=internet, timing=timing)
        except (KeyError, TypeError, ValueError):
            raise ValueError("Ungültige Netzwerkkonfiguration") from None

    def __post_init__(self):
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,14}", self.interface):
            raise ValueError("Ungültiges Netzwerkinterface")
        object.__setattr__(self, "dns_server", str(IPv4Address(self.dns_server)))
        if not hostname(self.dns_name):
            raise ValueError("Ungültiger DNS-Testname")
        if len(self.internet) != 2 or self.internet[0].ip == self.internet[1].ip:
            raise ValueError("Zwei unterschiedliche Internet-Prüfadressen erforderlich")
        url = urlsplit(self.ha_url)
        if (url.scheme not in ("http", "https") or url.username is not None
                or url.query or url.fragment or not url.hostname or url.port == 0):
            raise ValueError("HA-URL ohne Zugangsdaten, Query und Fragment erwartet")
        IPv4Address(url.hostname)
        if type(self.ha_status) is not int or not 200 <= self.ha_status < 500:
            raise ValueError("Erwarteten HTTP-Status ausdrücklich konfigurieren")
        if self.ha_tls_name is not None and (
            url.scheme != "https" or not hostname(self.ha_tls_name)
        ):
            raise ValueError("TLS-Name erfordert HTTPS und einen gültigen Hostnamen")


def hostname(value: str) -> bool:
    return len(value) <= 253 and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in value.removesuffix(".").split(".")
    )
