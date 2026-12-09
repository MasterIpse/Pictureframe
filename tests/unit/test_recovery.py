import fcntl
import os
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from pictureframe.recovery import (
    Ledger, Recovery, Request, Settings, SystemActions, hardware_status, initialize,
)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state.db"
        initialize(self.path)
        self.settings = Settings(self.path, "lab", "pictureframe-kiosk.service")
        self.actions = Mock()
        self.actions.execute.return_value = "requested"
        self.actions.manager_failed.return_value = True
        self.now = 0
        self.start("first")

    def start(self, boot):
        self.ledger = Ledger(self.path, boot, self.actions, lambda: self.now)
        self.engine = Recovery(self.settings, self.ledger, 18, 30)

    def step(self, stamp, reason="not_associated", *, valid=True, browser=None, since=0):
        self.now = stamp
        signals = {k: {"status": "up"} for k in ("wlan", "ip_address", "gateway", "dns",
                                                  "internet", "home_assistant")}
        key = {"not_associated": "wlan", "ipv4_missing": "ip_address",
               "gateway_default_route_missing": "gateway", "tcp_timeout": "gateway",
               "dns_servfail": "dns", "ha_transport_failed": "home_assistant",
               "both_internet_targets_failed": "internet"}.get(reason)
        if key:
            signals[key] = {"status": "down", "confirmed": True, "reason": reason,
                            "measured_at": stamp, "failure_since": since}
        net = {"observed_at": stamp, "phase": "offline" if key else "healthy", "checks": signals}
        return self.engine.step(net, browser, valid, self.now)

    def commands(self):
        return [call.args[0] for call in self.actions.execute.call_args_list]

    def test_persistent_local_failure_escalates_at_boundaries(self):
        for at in sorted({*range(0, 340, 10), 29.99, 119.99, 299.99}):
            self.step(at)
            self.assertEqual(self.commands(), [action for threshold, action in
                             [(30, "reconnect"), (120, "network_restart"), (300, "reboot")]
                             if at >= threshold])

    def test_external_failures_and_unconfirmed_local_evidence(self):
        for reason in ("dns_servfail", "tcp_timeout", "both_internet_targets_failed",
                       "ha_transport_failed"):
            for at in range(0, 350, 10):
                self.step(at, reason)
        self.actions.execute.assert_not_called()
        self.actions.manager_failed.return_value = False
        for at in range(400, 800, 10):
            self.step(at)
        self.assertEqual(self.commands(), ["reconnect"])

    def test_transient_loss_of_local_proof_resets_its_timer(self):
        for at in range(0, 300, 10):
            self.step(at)
        self.actions.manager_failed.return_value = False
        self.step(300)
        self.actions.manager_failed.return_value = True
        for at in range(310, 610, 10):
            self.step(at)
        self.assertNotIn("reboot", self.commands())
        self.step(610)
        self.assertIn("reboot", self.commands())

    def test_invalid_time_then_fresh_valid_time(self):
        for at in range(0, 320, 10):
            self.step(at, valid=False)
        self.assertEqual(self.commands(), ["reconnect", "network_restart"])
        self.step(320)
        self.assertEqual(self.commands()[-1], "reboot")

    def test_active_manager_permanent_sdio_and_gateway_failure(self):
        self.actions.manager_failed.return_value = False
        self.actions.driver_event.side_effect = lambda now: now
        for now in range(0, 340, 10):
            self.step(now, "tcp_timeout")
            self.assertEqual(self.commands(), [action for threshold, action in
                [(30, "reconnect"), (120, "network_restart"), (300, "reboot")] if now >= threshold])

    def test_historical_driver_and_external_only_issues_do_not_escalate(self):
        self.actions.manager_failed.return_value = False
        self.actions.driver_event.return_value = 10
        for now in range(0, 400, 10):
            self.step(now, "tcp_timeout")
        self.actions.driver_event.side_effect = lambda now: now
        for reason in ("dns_servfail", "both_internet_targets_failed", "ha_transport_failed"):
            for now in range(400, 760, 10):
                self.step(now, reason)
        self.assertEqual(self.commands(), [])

    def test_driver_evidence_gap_restarts_holdoff(self):
        self.actions.manager_failed.return_value = False
        self.actions.driver_event.side_effect = lambda now: None if 100 <= now < 150 else now
        for now in range(0, 270, 10):
            self.step(now, "tcp_timeout")
        self.assertEqual(self.commands(), ["reconnect"])
        self.step(270, "tcp_timeout")
        self.assertEqual(self.commands()[-1], "network_restart")

    def test_denial_of_milder_action_blocks_reboot(self):
        self.actions.execute.side_effect = lambda name: ("requested" if name == "reconnect"
                                                         else "rejected")
        for at in range(0, 330, 10):
            self.step(at)
        self.assertEqual(self.commands(), ["reconnect", "network_restart"])

    def test_no_reboot_without_durable_notification_capacity(self):
        for at in range(0, 300, 10):
            self.step(at)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT INTO reboot_notices VALUES (?)", [(i,) for i in range(100, 116)])
        self.assertIn("Zustellung", self.step(300))
        self.assertNotIn("reboot", self.commands())

    def test_reconnect_activation_failure_allows_proven_manager_repair(self):
        self.actions.execute.side_effect = lambda name: ("activation_failed" if name == "reconnect"
                                                         else "requested")
        for at in range(0, 330, 10):
            self.step(at)
        self.assertEqual(self.commands(), ["reconnect", "network_restart", "reboot"])

    def test_process_restart_and_flapping_do_not_reset_incident(self):
        for at in range(0, 110, 10):
            self.step(at)
        self.start("first")
        self.step(110)
        self.step(120, None)
        self.step(130)
        self.assertEqual(self.commands(), ["reconnect"])
        for at in range(140, 180, 10):
            self.step(at, None)
        self.step(220, since=180)
        self.assertEqual(self.commands(), ["reconnect", "reconnect"])

    def test_browser_restart_and_visual_escalation(self):
        self.step(1, None, browser=(1, "clock_stale"))
        self.step(1.5, None, browser=(1, "clock_stale"))
        self.step(40, None, browser=(40, "clock_stale"))
        self.start("first")
        for at in [72, 73, 110, 111]:
            self.step(at, None, browser=(at, "browser_unresponsive"))
        self.assertEqual(self.commands(), ["browser_restart", "browser_restart"])
        for i, fault in enumerate(("time_unverified", "capture_unavailable", "browser_ambiguous",
                                   "clock_unreadable", "photo_unconfirmed")):
            at = 1000 + 2*i
            self.step(at, None, browser=(at, fault))
            self.step(at+1, None, browser=(at+1, fault))
        self.assertEqual(len(self.commands()), 2)

    def test_isolated_browser_crash_restart_with_network_or_stale_sample_suppressed(self):
        self.step(0, None, browser=(0, "browser_missing"))
        self.step(10, "dns_servfail", browser=(10, "browser_missing"))
        self.step(20, None, browser=(12, "browser_missing"))
        self.step(21, None, browser=(21, "browser_missing"))
        self.actions.execute.assert_not_called()
        self.step(22, None, browser=(22, "browser_missing"))
        self.assertEqual(self.commands(), ["browser_restart"])

    def test_cross_boot_limits_and_exact_expiry(self):
        def reserve(boot, uptime):
            self.start(boot)
            for action, stamp in (("reconnect", 30), ("network_restart", 120), ("reboot", uptime)):
                self.now = stamp
                result = self.ledger.apply(Request(action, "local", stamp, stamp+5), time_valid=True)
            return result
        self.assertIn("requested", reserve("A", 300))
        self.assertIn("gesperrt", reserve("B", 3599.9))
        self.now = 3600
        self.assertIn("requested", self.ledger.apply(Request("reboot", "local", 3600, 3610),
                                                      time_valid=True))
        self.assertIn("requested", reserve("C", 3600))
        self.assertIn("gesperrt", reserve("D", 3600))
        for uptime, expected in ((79199.9, "gesperrt"), (79200, "requested")):
            self.now = uptime
            result = self.ledger.apply(Request("reboot", "local", uptime, uptime+5), time_valid=True)
            self.assertIn(expected, result)

    def test_concurrent_request_crash_and_replay(self):
        request = Request("reconnect", "local", 0, 10)
        def crash(_):
            with self.assertRaises(BlockingIOError):
                self.ledger.apply(request)
            raise RuntimeError("simulated crash")
        self.actions.execute.side_effect = crash
        with self.assertRaises(RuntimeError):
            self.ledger.apply(request)
        self.start("first")
        self.assertIn("verbraucht", self.ledger.apply(request))
        self.now = 2
        self.assertIn("Bestätigung", self.ledger.apply(Request("network_restart", "local", 2, 20)))
        self.actions.execute.assert_called_once()

    def test_failed_storage_missing_db_and_maintenance_lock(self):
        request = Request("reconnect", "local", 0, 10)
        with self.path.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.ledger.apply(request)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TRIGGER full BEFORE INSERT ON events BEGIN "
                       "SELECT RAISE(FAIL,'disk full'); END")
        with self.assertRaises(sqlite3.Error):
            self.ledger.apply(request)
        with self.assertRaises(FileExistsError):
            initialize(self.path)
        self.path.write_bytes(b"damaged")
        with self.assertRaises(sqlite3.Error):
            self.ledger.apply(request)
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.ledger.apply(request)
        self.actions.execute.assert_not_called()

    def test_stale_evidence_blocked_at_reservation(self):
        self.now = 10
        self.assertIn("abgelaufen", self.ledger.apply(Request("reconnect", "local", 0, 10)))
        self.actions.execute.assert_not_called()

    def test_command_adapter_targets_specific_profile_and_units(self):
        adapter = SystemActions(self.settings, "wlan0")
        with patch("pictureframe.recovery.subprocess.run") as run:
            run.return_value.returncode = 0
            for action in ("reconnect", "browser_restart", "network_restart", "reboot"):
                self.assertEqual(adapter.execute(action), "requested")
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(commands[0][-4:], ["id", "lab", "ifname", "wlan0"])
            self.assertIn("--user", commands[1])
            self.assertEqual(commands[2][-1], "NetworkManager.service")
            self.assertEqual(commands[3][-1], "reboot")
            run.side_effect = subprocess.TimeoutExpired("test", 1)
            self.assertEqual(adapter.execute("browser_restart"), "timeout")
            self.assertFalse(adapter.manager_failed())

    def test_watchdog_inventory_reads_sysfs_attributes(self):
        root = self.path.parent / "sysfs"
        self.assertEqual(hardware_status(root), [])
        device = root / "watchdog0"
        device.mkdir(parents=True)
        (device / "identity").write_text("test watchdog\n")
        entry, = hardware_status(root)
        self.assertEqual(entry["identity"], "test watchdog")
        self.assertIsNone(entry["timeout"])

    def test_manager_must_have_failed_without_pending_job(self):
        adapter = SystemActions(self.settings, "wlan0")
        for state, job, expected in (("failed", "", True), ("failed", "12", False),
                                     ("active", "", False)):
            output = f"LoadState=loaded\nActiveState={state}\nJob={job}\n"
            with patch("pictureframe.recovery.subprocess.run", return_value=Mock(stdout=output)):
                self.assertEqual(adapter.manager_failed(), expected)

    def test_commands_in_isolated_processes_end_to_end(self):
        root = self.path.parent
        config = root / "recovery.toml"
        config.write_text('state_file="state.db"\nwifi_profile="lab"\n'
                          'browser_unit="kiosk.service"\n')
        settings = Settings.load(config)
        log = root / "commands"
        for name in ("systemctl", "nmcli"):
            executable = root / name
            executable.write_text(
                '#!/bin/sh\nif [ "$1" = show ]; then\n'
                ' printf "LoadState=loaded\\nActiveState=failed\\nJob=\\n"\n'
                'else\n printf "%s %s\\n" "${0##*/}" "$*" >> "$ACTION_LOG"\nfi\n')
            executable.chmod(0o700)
        self.ledger.actions = SystemActions(settings, "wlan0")
        with patch.dict(os.environ, {"PATH": str(root), "ACTION_LOG": str(log)}):
            for at in range(0, 330, 10):
                self.step(at, "gateway_default_route_missing")
            for at in (400, 440):
                self.step(at, None, browser=(at, "clock_stale"))
        self.assertEqual(log.read_text().splitlines(), [
            "nmcli --wait 15 connection up id lab ifname wlan0",
            "systemctl --no-ask-password --no-block restart NetworkManager.service",
            "systemctl --no-ask-password reboot",
            "systemctl --user --no-ask-password restart kiosk.service",
            "systemctl --user --no-ask-password restart kiosk.service",
        ])

    def test_second_local_cause_cannot_borrow_service_restart(self):
        for at in range(0, 200, 10):
            self.step(at)
        for at in range(200, 550, 10):
            self.step(at, "ipv4_missing", since=200)
        self.assertEqual(self.commands(), ["reconnect", "network_restart"])

    def test_browser_budget_survives_reboot_and_expires_at_600_seconds(self):
        for at in (1, 2, 31, 32):
            self.step(at, None, browser=(at, "browser_stopped"))
        self.start("next")
        for at in (1, 2, 569):
            self.step(at, None, browser=(at, "browser_stopped"))
        self.assertEqual(self.commands(), ["browser_restart", "browser_restart"])
        self.step(570, None, browser=(570, "browser_stopped"))
        self.assertEqual(self.commands(), ["browser_restart"] * 3)
