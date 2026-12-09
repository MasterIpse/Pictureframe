import unittest
from pathlib import Path

from pictureframe.network_config import NetworkConfig, Timing
from pictureframe.network_state import Check, NetworkState, Result, Status

UP = Result(Status.UP, "test_up")
DOWN = Result(Status.DOWN, "test_down")
UNKNOWN = Result(Status.UNKNOWN, "test_unknown")


def signals(*failed):
    return {check: DOWN if check in failed else UP for check in Check}


class StateTests(unittest.TestCase):
    def setUp(self):
        self.state = NetworkState(Timing())

    def observe(self, at, *failed):
        self.state.observe(signals(*failed), at)
        return self.state.snapshot(at)

    def test_isolated_failures_confirm_only_after_retry(self):
        for check in Check:
            with self.subTest(check=check):
                self.state = NetworkState(Timing())
                self.assertEqual(self.observe(1, check)["phase"], "suspect")
                confirmed = self.observe(2, check)
                self.assertEqual(confirmed["causes"], [check])
                self.assertFalse(confirmed["offline_requested"])

    def test_wlan_loss_masks_dependent_failure_but_retains_raw_result(self):
        self.observe(0, *Check)
        snapshot = self.observe(1, *Check)
        self.assertEqual(snapshot["causes"], [Check.WLAN])
        self.assertEqual(snapshot["checks"][Check.HA]["status"], Status.UNKNOWN)
        self.assertEqual(snapshot["checks"][Check.HA]["observed_status"], Status.DOWN)

    def test_ha_can_fail_independently_of_gateway(self):
        self.observe(0, Check.GATEWAY, Check.DNS, Check.INTERNET, Check.HA)
        snapshot = self.observe(1, Check.GATEWAY, Check.DNS, Check.INTERNET, Check.HA)
        self.assertEqual(snapshot["causes"], [Check.GATEWAY, Check.HA])

    def test_old_downstream_results_do_not_confirm_when_link_returns(self):
        self.observe(0, Check.WLAN, Check.HA)
        self.observe(1, Check.WLAN, Check.HA)
        self.assertEqual(self.observe(10, Check.HA)["causes"], [])
        self.assertEqual(self.observe(11, Check.HA)["causes"], [Check.HA])

    def test_success_and_unknown_reset_confirmation(self):
        self.observe(1, Check.DNS)
        self.observe(2)
        self.assertEqual(self.observe(3, Check.DNS)["causes"], [])
        self.state.observe({Check.DNS: UNKNOWN}, 4)
        self.assertEqual(self.observe(5, Check.DNS)["causes"], [])

    def test_duplicate_and_older_batches_cannot_replace_newer_state(self):
        self.observe(1, Check.DNS)
        self.observe(2)
        self.state.observe({Check.DNS: DOWN}, 1)
        self.state.observe({Check.DNS: DOWN}, 2)
        snapshot = self.state.snapshot(2)
        self.assertEqual(snapshot["checks"][Check.DNS]["status"], Status.UP)

    def test_offline_deadline_and_uninterrupted_recovery(self):
        for at in (0, 1, 10, 11):
            self.observe(at, Check.DNS)
        self.assertFalse(self.state.snapshot(19.999)["offline_requested"])
        self.assertTrue(self.state.snapshot(20)["offline_requested"])
        self.observe(21)
        self.observe(29, Check.DNS)
        self.observe(30)
        self.observe(40)
        self.assertTrue(self.observe(50)["offline_requested"])
        self.assertTrue(self.state.snapshot(59.999)["offline_requested"])
        self.assertEqual(self.state.snapshot(60)["phase"], "healthy")
        self.assertFalse(self.state.snapshot(60)["offline_requested"])

    def test_stale_data_interrupt_recovery_and_never_raise_offline_request(self):
        self.observe(0, Check.DNS)
        self.observe(1, Check.DNS)
        self.assertEqual(self.state.snapshot(20)["phase"], "unknown")
        self.assertFalse(self.state.snapshot(20)["offline_requested"])
        self.observe(21)
        self.observe(40)
        self.observe(50)
        self.assertEqual(self.state.snapshot(51)["phase"], "recovering")

    def test_offline_request_survives_unknown_until_recovery(self):
        for at in (0, 1, 10, 11, 20):
            self.observe(at, Check.INTERNET)
        self.state.scheduler_delayed(22, 3.2)
        snapshot = self.state.snapshot(22)
        self.assertEqual(snapshot["phase"], "unknown")
        self.assertTrue(snapshot["offline_requested"])
        self.assertEqual(snapshot["scheduler_lag_seconds"], 3.2)


class ConfigTests(unittest.TestCase):
    def test_example_config(self):
        root = Path(__file__).resolve().parents[2]
        config = NetworkConfig.load(root / "config/network-watchdog.example.toml")
        self.assertEqual(config.timing, Timing())

    def test_invalid_timing(self):
        for kwargs in ({"timeout": 5}, {"interval": True}, {"timeout": float("inf")},
                       {"offline_after": 0}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                Timing(**kwargs)
