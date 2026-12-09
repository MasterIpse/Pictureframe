"""Zustände und Fristen des Netzwerk-Watchdogs."""

from dataclasses import dataclass
from enum import StrEnum
from math import inf

from .network_config import Timing


class Check(StrEnum):
    WLAN = "wlan"
    ADDRESS = "ip_address"
    GATEWAY = "gateway"
    DNS = "dns"
    INTERNET = "internet"
    HA = "home_assistant"


class Status(StrEnum):
    UP = "up"
    DOWN = "down"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Result:
    status: Status
    reason: str


@dataclass
class Evidence:
    result: Result = Result(Status.UNKNOWN, "not_measured")
    observed_at: float = -inf
    first_failure: float | None = None
    reason_since: float | None = None
    consecutive_failures: int = 0

    def observe(self, result: Result, at: float, max_age: float):
        if at <= self.observed_at:
            return
        if result.status != Status.DOWN or at - self.observed_at >= max_age:
            self.first_failure = None
            self.consecutive_failures = 0
        if result.status == Status.DOWN:
            if self.first_failure is None or result.reason != self.result.reason:
                self.reason_since = at
            if self.first_failure is None:
                self.first_failure = at
            self.consecutive_failures = min(2, self.consecutive_failures + 1)
        self.result = result
        self.observed_at = at


class NetworkState:
    # HA is a LAN endpoint. A gateway outage does not prevent a direct HA check.
    dependencies = {
        Check.ADDRESS: (Check.WLAN,),
        Check.GATEWAY: (Check.WLAN, Check.ADDRESS),
        Check.DNS: (Check.WLAN, Check.ADDRESS, Check.GATEWAY),
        Check.INTERNET: (Check.WLAN, Check.ADDRESS, Check.GATEWAY),
        Check.HA: (Check.WLAN, Check.ADDRESS),
    }

    def __init__(self, timing: Timing):
        self.timing = timing
        self.evidence = {check: Evidence() for check in Check}
        self.healthy_since = None
        self.offline_requested = False
        self.scheduler_lag_seconds = None
        self.deadline = inf
        self.last_observation = -inf

    def observe(self, results: dict[Check, Result], at: float):
        if at <= self.last_observation:
            return
        if self.deadline <= at:
            self.snapshot(at)
        self.last_observation = at
        for check, result in results.items():
            self.evidence[check].observe(result, at, self.timing.max_age)
        self.snapshot(at)

    def scheduler_delayed(self, at: float, delay: float):
        self.scheduler_lag_seconds = round(delay, 3)
        self.observe({check: Result(Status.UNKNOWN, "scheduler_delayed") for check in Check}, at)

    def snapshot(self, now: float) -> dict:
        checks = {}
        self.deadline = inf
        causes = []
        pending = False
        for check, evidence in self.evidence.items():
            status, reason = evidence.result.status, evidence.result.reason
            expires = evidence.observed_at + self.timing.max_age
            if expires <= now and evidence.observed_at != -inf:
                status, reason = Status.UNKNOWN, "stale"
            elif expires > now:
                self.deadline = min(self.deadline, expires)
            if status == Status.DOWN:
                blocked = next((dep for dep in self.dependencies.get(check, ())
                                if checks[dep]["status"] != Status.UP), None)
                if blocked is not None:
                    status, reason = Status.UNKNOWN, f"depends_on_{blocked}"
                    evidence.first_failure = None
                    evidence.consecutive_failures = 0
                else:
                    pending |= evidence.consecutive_failures < 2
                    if evidence.consecutive_failures >= 2:
                        causes.append(check)
                        offline_at = evidence.first_failure + self.timing.offline_after
                        if offline_at <= now:
                            self.offline_requested = True
                        elif not self.offline_requested:
                            self.deadline = min(self.deadline, offline_at)
            checks[check] = {
                "status": status, "reason": reason, "observed_status": evidence.result.status,
                "observed_reason": evidence.result.reason, "confirmed": check in causes,
            }

        if all(signal["status"] == Status.UP for signal in checks.values()):
            if self.healthy_since is None:
                self.healthy_since = now
            ready_at = self.healthy_since + self.timing.stable_for
            if now >= ready_at:
                self.offline_requested = False
                phase = "healthy"
            else:
                self.deadline = min(self.deadline, ready_at)
                phase = "recovering"
        else:
            self.healthy_since = None
            if causes:
                phase = "offline" if self.offline_requested else "degraded"
            else:
                phase = "suspect" if pending else "unknown"
        return {
            "phase": phase,
            "causes": causes,
            "offline_requested": self.offline_requested,
            "scheduler_lag_seconds": self.scheduler_lag_seconds,
            "checks": checks,
        }
