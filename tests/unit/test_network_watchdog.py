import asyncio
import unittest
from collections import Counter

from pictureframe.network_config import Timing
from pictureframe.network_state import Check, Result, Status
from pictureframe.network_watchdog import NetworkWatchdog

UP = Result(Status.UP, "test_up")
DOWN = Result(Status.DOWN, "test_down")


class SimulatedWatchdog(NetworkWatchdog):
    """Führt dieselbe Zeitplanung ohne reale Wartezeit aus."""

    def __init__(self, check, failed_at, updates):
        self.now = 0
        self.check = check
        self.failed_at = failed_at
        self.starts = []
        super().__init__(Timing(), {}, lambda snapshot: updates.append((self.now, snapshot)),
                         clock=lambda: self.now)

    async def sleep_until(self, deadline):
        while self.state.deadline < deadline:
            self.now = self.state.deadline
            self.update()
        self.now = deadline
        self.update()

    async def collect(self, checks):
        self.starts.append(self.now)
        results = {
            check: DOWN if check == self.check and self.now >= self.failed_at else UP
            for check in checks
        }
        await self.sleep_until(self.now + self.timing.timeout)
        return results


class WatchdogTests(unittest.IsolatedAsyncioTestCase):
    async def test_detection_and_offline_deadlines_in_ten_phase_positions(self):
        for check in Check:
            for phase in range(10):
                with self.subTest(check=check, phase=phase):
                    events = []
                    failed_at = phase + 0.001
                    watchdog = SimulatedWatchdog(check, failed_at, events)
                    for due in range(0, 50, 10):
                        await watchdog.sleep_until(due)
                        await watchdog.cycle(due)
                    detected = next(at for at, snapshot in events if check in snapshot["causes"])
                    offline = next(at for at, snapshot in events if snapshot["offline_requested"])
                    self.assertLessEqual(detected - failed_at, 20)
                    self.assertEqual(offline, 33)
                    self.assertEqual(watchdog.starts[:3], [0, 10, 14])

    async def test_all_initial_probes_run_in_parallel_then_only_failures_retry(self):
        timing = Timing(interval=1, timeout=0.25, retry_delay=0.005, scheduler_slack=0.25)
        counts = Counter()
        all_started = asyncio.Event()

        async def probe(check):
            counts[check] += 1
            if len(counts) == len(Check):
                all_started.set()
            await all_started.wait()
            return DOWN if check == Check.HA else UP

        updates = []
        watchdog = NetworkWatchdog(timing, {check: lambda c=check: probe(c) for check in Check},
                                   updates.append)
        await watchdog.run(once=True)
        self.assertEqual(counts, {check: 2 if check == Check.HA else 1 for check in Check})
        self.assertEqual(updates[-1]["causes"], [Check.HA])

    async def test_unavailable_tools_and_probe_timeout_are_bounded(self):
        timing = Timing(interval=1, timeout=0.01, retry_delay=0.005, scheduler_slack=0.25)
        cancelled = asyncio.Event()

        async def hung():
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        async def missing():
            raise FileNotFoundError

        watchdog = NetworkWatchdog(timing, {Check.WLAN: hung, Check.ADDRESS: missing},
                                   lambda _: None)
        results = await watchdog.collect([Check.WLAN, Check.ADDRESS])
        self.assertTrue(cancelled.is_set())
        self.assertEqual(results[Check.WLAN], Result(Status.UNKNOWN, "probe_timeout"))
        self.assertEqual(results[Check.ADDRESS], Result(Status.UNKNOWN, "tool_missing"))

    async def test_cycle_drops_late_batch_and_reports_scheduler_delay(self):
        watchdog = SimulatedWatchdog(Check.HA, 100, [])
        watchdog.now = 2
        await watchdog.cycle(0)
        self.assertTrue(watchdog.last["scheduler_lag_seconds"])
        self.assertTrue(all(result["reason"] == "scheduler_delayed"
                            for result in watchdog.last["checks"].values()))
