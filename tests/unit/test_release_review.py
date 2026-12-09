import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import Future

from pictureframe.display_monitor import DisplayMonitor, DisplayPoll, matches_clock
from pictureframe.display_probe import DisplayConfig, X11Probe, recognize
from pictureframe.mqtt_status import History, cpu_sample
from pictureframe.offline_display import ClockValidity
from pictureframe.supervision import NetworkFeed, ServiceHeartbeat

ROOT = Path(__file__).resolve().parents[2]


class ReleaseReviewTests(unittest.TestCase):
    def test_child_crash_and_hang_recover_without_restarting_display(self):
        for failure in ("raise SystemExit(1)", "time.sleep(30)"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as temp:
                marker = Path(temp) / "attempt"
                code = ("import json,time,sys\nfrom pathlib import Path\np=Path(sys.argv[1])\n"
                        f"if not p.exists():\n p.touch()\n {failure}\n"
                        "d=dict(status='up',reason='ok',confirmed=False)\n"
                        "checks=dict.fromkeys(('wlan','ip_address','gateway','dns','internet','home_assistant'),d)\n"
                        "print(json.dumps(dict(observed_at=time.clock_gettime(time.CLOCK_BOOTTIME),phase='healthy',"
                        "offline_requested=False,causes=[],checks=checks)),flush=True)\n"
                        "time.sleep(30)")
                feed = NetworkFeed([sys.executable, "-c", code, str(marker)], 0.6)
                try:
                    deadline = time.monotonic() + 5
                    while feed.latest is None and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertIsNotNone(feed.latest)
                finally:
                    feed.close()
                self.assertFalse(feed.thread.is_alive())

    def test_rendered_heartbeat_uses_main_loop_and_respects_rate(self):
        with tempfile.TemporaryDirectory() as temp, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
            addr = temp + "/notify"
            receiver.bind(addr)
            receiver.settimeout(0.1)
            beat = ServiceHeartbeat(addr)
            with patch("pictureframe.supervision.boot_time", side_effect=[10, 10.1, 11]):
                beat.rendered()
                self.assertEqual(receiver.recv(64), b"READY=1\nWATCHDOG=1")
                beat.rendered()
                with self.assertRaises(TimeoutError):
                    receiver.recv(64)
                beat.rendered()
                self.assertEqual(receiver.recv(64), b"WATCHDOG=1")

    def test_network_cover_starts_fresh_visible_trial(self):
        monitor = DisplayMonitor(40, 12, stable_for=30)
        monitor.suspend()
        monitor.observe({"browser":"ready"}, 0, True)
        for second in range(1, 30):
            monitor.observe({"browser":"ready"}, second, True)
        self.assertEqual(monitor.mode, "covered")
        monitor.observe({"browser":"ready"}, 30, True)
        self.assertEqual(monitor.mode, "trial")
        for sec, level in ((31, 0), (32, 255)):
            monitor.observe({"browser":"ready","photo":[level],"clock_matches":True}, sec, True)
        self.assertEqual(monitor.mode, "visible")

    def test_observed_offset_and_drift_share_one_error_budget(self):
        clock = ClockValidity(0.5, 1000)
        clock.valid(1000, 0, None)
        self.assertTrue(clock.valid(1001, 1, 1001))
        self.assertFalse(clock.valid(2001.6, 1001, 1001))
        self.assertFalse(clock.valid(2002, 1002, 1001))
        self.assertTrue(clock.valid(2003, 1003, 2003))

    def test_clock_across_both_dst_transitions_and_midnight(self):
        from datetime import datetime
        previous = os.environ.get("TZ")
        try:
            os.environ["TZ"] = "Europe/Berlin"
            time.tzset()
            for utc, before, after in (
                ("2026-03-29T01:00:00+00:00", "015959", "030000"),
                ("2026-10-25T01:00:00+00:00", "025959", "020000"),
                ("2026-12-09T23:00:00+00:00", "235959", "000000"),
            ):
                epoch = datetime.fromisoformat(utc).timestamp()
                self.assertTrue(matches_clock(before, epoch - 1, epoch - 1))
                self.assertTrue(matches_clock(after, epoch + 0.9, epoch + 0.9))
                self.assertFalse(matches_clock(before, epoch + 0.9, epoch + 0.9))
        finally:
            if previous is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = previous
            time.tzset()

    def test_fallback_loses_pixel_evidence_and_covers_stale_digits(self):
        poll = DisplayPoll(None, None)
        self.addCleanup(poll.close)
        self.assertTrue(poll.fallback(10, True, None))
        poll.fallback_pending = Future()
        poll.fallback_start = 10
        poll.fallback_pending.set_result({"clock_matches": False})
        self.assertFalse(poll.fallback(14, True, None))
        self.assertFalse(poll.fallback(15, True, None))
        self.assertTrue(poll.fallback(16, False, None))

    @unittest.skipUnless(os.environ.get("DISPLAY"), "X11-Testdisplay erforderlich")
    def test_external_reader_recognizes_native_fallback(self):
        import tkinter as tk
        from pictureframe.clock_overlay import calibrate_fallback
        from pictureframe.offline_display import OfflineWindow
        root = tk.Tk()
        glyphs = calibrate_fallback(root, tk)
        root.destroy()
        root = tk.Tk()
        self.addCleanup(root.destroy)
        screen = OfflineWindow(root, tk)
        probe = X11Probe()
        self.addCleanup(probe.connection.close)
        for value in ("23:59:59", "00:00:00"):
            screen.render(True, value, "Datum", "Ursache", "Status")
            root.update()
            actual = "".join(recognize(mask, glyphs) for mask in probe.digit_masks(screen.digit_boxes()))
            self.assertEqual(actual, value.replace(":", ""))

    def test_full_reboot_queue_retains_every_pending_notice(self):
        history = History(":memory:")
        self.addCleanup(history.db.close)
        with history.db:
            for i in range(64):
                self.assertTrue(history.put(str(i), "reboot"))
            self.assertFalse(history.put("next", "reboot"))
        self.assertEqual(history.pending()[0], "0")

    def test_cpu_uses_deltas_excluding_guest_and_handles_counter_reset(self):
        prev, percent = cpu_sample(None, "cpu 10 0 0 20 0 0 0 0 10 0")
        self.assertIsNone(percent)
        _, percent = cpu_sample(prev, "cpu 20 0 0 50 0 0 0 0 20 0")
        self.assertEqual(percent, 25.0)
        self.assertIsNone(cpu_sample(prev, "cpu 0 0 0 0 0 0 0 0")[1])

    @unittest.skipUnless(os.environ.get("DISPLAY"), "X11-Testdisplay erforderlich")
    def test_local_overlay_is_readable_outside_tk_and_withdraws(self):
        import tkinter as tk
        from pictureframe.clock_overlay import ClockOverlay, calibrate
        config = DisplayConfig.load(ROOT / "config/display-monitor.example.toml")
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        overlay = ClockOverlay(root, tk, config)
        glyphs = calibrate(root, overlay, config)
        probe = X11Probe()
        self.addCleanup(probe.connection.close)
        for value in ("2359","0000"):
            overlay.render(value)
            root.update()
            self.assertEqual("".join(recognize(mask, glyphs) for mask in probe.masks(config)), value)
        overlay.render(None)
        root.update()
        self.assertFalse(overlay.window.winfo_viewable())
