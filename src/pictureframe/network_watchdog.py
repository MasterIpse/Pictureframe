"""Eigenständig ausführbarer Netzwerk-Watchdog."""

import argparse
import asyncio
import json
import time
from pathlib import Path

from .network_config import NetworkConfig, Timing
from .network_probes import LinuxProbes
from .network_state import Check, NetworkState, Result, Status


def boot_time():
    return time.clock_gettime(time.CLOCK_BOOTTIME)


class NetworkWatchdog:
    def __init__(self, timing: Timing, probes, publish, *, clock=boot_time, heartbeat=False):
        self.state = NetworkState(timing)
        self.timing = timing
        self.probes = probes
        self.publish = publish
        self.clock = clock
        self.last = None
        self.heartbeat = heartbeat

    def update(self, *, force=False):
        snapshot = self.state.snapshot(self.clock())
        if force or snapshot != self.last:
            self.publish(snapshot)
            self.last = snapshot

    async def wait(self, task):
        while not task.done():
            until = self.state.deadline - self.clock()
            if until == float("inf"):
                return await task
            completed, _ = await asyncio.wait({task}, timeout=max(0, until))
            if not completed:
                self.update()
        return task.result()

    async def probe(self, check):
        try:
            async with asyncio.timeout(self.timing.timeout):
                return await self.probes[check]()
        except TimeoutError:
            # Network timeouts are reported by the probes before this execution deadline.
            return Result(Status.UNKNOWN, "probe_timeout")
        except FileNotFoundError:
            return Result(Status.UNKNOWN, "tool_missing")
        except (OSError, ValueError):
            return Result(Status.UNKNOWN, "probe_error")

    async def collect(self, checks):
        tasks = [asyncio.create_task(self.probe(check)) for check in checks]
        batch = asyncio.gather(*tasks)
        try:
            return dict(zip(checks, await self.wait(batch), strict=True))
        finally:
            if not batch.done():
                batch.cancel()
                await asyncio.gather(batch, return_exceptions=True)

    async def sleep_until(self, deadline):
        while (now := self.clock()) < deadline:
            await asyncio.sleep(max(0, min(deadline, self.state.deadline) - now))
            if self.clock() < deadline:
                self.update()

    def record(self, results, deadline):
        now = self.clock()
        if now > deadline:
            self.state.scheduler_delayed(now, now - deadline + self.timing.scheduler_slack)
            self.update()
            return False
        self.state.observe(results, now)
        self.update()
        return True

    async def cycle(self, due):
        first = await self.collect(list(Check))
        if not self.record(first, due + self.timing.timeout + self.timing.scheduler_slack):
            return
        failures = [check for check, result in first.items() if result.status == Status.DOWN]
        if failures:
            await self.sleep_until(self.clock() + self.timing.retry_delay)
            second = await self.collect(failures)
            self.record(second, due + self.timing.confirmation_budget)

    async def run(self, *, once=False):
        due = self.clock()
        self.update()
        while True:
            await self.sleep_until(due)
            now = self.clock()
            if now - due > self.timing.scheduler_slack:
                self.state.scheduler_delayed(now, now - due)
                self.update()
                due = now
            await self.cycle(due)
            if self.heartbeat:
                self.update(force=True)
            if once:
                return
            due += self.timing.interval


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lesender Pictureframe-Netzwerk-Watchdog")
    parser.add_argument("--config", type=Path, required=True, help="Pfad zur TOML-Konfiguration")
    parser.add_argument("--once", action="store_true", help="Einen Prüfzyklus ausführen")
    parser.add_argument("--heartbeat", action="store_true", help="JSON auch pro Prüfzyklus ausgeben")
    args = parser.parse_args(argv)
    try:
        config = NetworkConfig.load(args.config)
    except (OSError, ValueError):
        parser.error("Konfiguration konnte nicht gelesen werden oder enthält ungültige Werte")
    probes = LinuxProbes(config)
    def publish(state):
        if args.heartbeat:
            checks = {}
            for key, signal in state["checks"].items():
                evidence = watchdog.state.evidence[key]
                measured = evidence.observed_at if evidence.first_failure is not None else None
                checks[key] = {**signal, "measured_at": measured,
                               "failure_since": evidence.reason_since if measured is not None else None}
            measured = watchdog.state.last_observation
            state = {**state, "observed_at": measured if measured >= 0 else 0, "checks": checks}
        print(json.dumps(state), flush=True)

    watchdog = NetworkWatchdog(config.timing, probes.methods, publish, heartbeat=args.heartbeat)
    try:
        asyncio.run(watchdog.run(once=args.once))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
