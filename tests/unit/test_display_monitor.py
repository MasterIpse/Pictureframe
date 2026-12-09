import os
import signal
import subprocess
import sys
import time
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from pictureframe.display_monitor import DisplayMonitor, matches_clock
from pictureframe.display_probe import X11Probe, process_state, recognize, renderers_stopped


def frame(level=0, clock_matches=True):
    return {"browser": "ready", "photo": [level] * 24, "clock_matches": clock_matches}


def renderer_pids(pid):
    process_rows = subprocess.check_output(
        ["ps", "-ww", "-o", "pid=,args=", "--sid", str(pid)], text=True,
    )
    return [int(row.split()[0]) for row in process_rows.splitlines()
            if "--type=renderer" in row.split()[1:]]


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.monitor = DisplayMonitor(photo_deadline=10, photo_delta=12)

    def test_browser_crash_or_freeze_covers_without_waiting_for_visual_deadline(self):
        for fault in ("browser_missing", "browser_stopped", "browser_unresponsive"):
            self.monitor.observe({"browser": fault}, 1, True)
            self.assertEqual(self.monitor.mode, "covered")
            self.assertEqual(self.monitor.fault, fault)

    def test_static_photo_detected_while_clock_is_correct(self):
        for second in range(11):
            self.monitor.observe(frame(second % 2), second, True)
        self.assertEqual(self.monitor.fault, "photo_unconfirmed")

    def test_frozen_or_wrong_clock_detected_while_photo_keeps_moving(self):
        self.monitor.observe(frame(), 0, True)
        for second in range(1, 4):
            self.monitor.observe(frame(255 * (second % 2), False), second, True)
        self.assertEqual(self.monitor.fault, "clock_stale")

    def test_recovery_requires_both_visible_progress_signals(self):
        self.monitor.observe({"browser": "browser_missing"}, 0, True)
        for second in range(1, 32):
            self.monitor.observe({"browser": "ready"}, second, True)
        self.assertEqual(self.monitor.mode, "trial")
        self.monitor.observe(frame(), 32, True)
        self.assertEqual(self.monitor.mode, "trial")
        self.monitor.observe(frame(255), 33, True)
        self.assertEqual(self.monitor.mode, "visible")
        self.assertIsNone(self.monitor.fault)

    def test_trial_retries_are_bounded_and_capture_loss_covers(self):
        self.monitor.observe({"browser": "capture_unavailable"}, 1, True)
        self.monitor.observe({"browser": "ready"}, 2, True)
        for second in range(3, 33):
            self.monitor.observe({"browser": "ready"}, second, True)
        self.monitor.observe(frame(), 33, True)
        self.monitor.observe(frame(), 43, True)
        self.assertEqual(self.monitor.mode, "covered")
        self.assertEqual(self.monitor.retry_after, 73)

    def test_clock_checks_recognized_digits_and_ignores_noisy_glyph(self):
        now = datetime(2026, 12, 8, 11, 12, 13).timestamp()
        self.assertTrue(matches_clock("111213", now, now))
        self.assertFalse(matches_clock("111211", now, now))
        mask = "1" * 30 + "0" * 66
        glyphs = {"1": mask, "9": "0" * 30 + "1" * 30 + "0" * 36}
        self.assertEqual(recognize(mask, glyphs), "1")
        self.assertEqual(recognize("0" * 96, glyphs), "?")

    def test_kernel_reports_sigstop_even_though_pid_still_exists(self):
        with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"]) as child:
            try:
                child.send_signal(signal.SIGSTOP)
                os.waitpid(child.pid, os.WUNTRACED)
                self.assertEqual(process_state(child.pid), "browser_stopped")
            finally:
                child.kill()
                child.wait()
            self.assertEqual(process_state(child.pid), "browser_missing")


@unittest.skipUnless(os.environ.get("PICTUREFRAME_TEST_CHROME") and os.environ.get("DISPLAY"),
                     "Lokales Test-Chromium und X11 erforderlich")
class BrowserTests(unittest.TestCase):
    def test_real_browser_pings_updates_stops_and_crashes(self):
        with TemporaryDirectory() as directory:
            page = Path(directory) / "index.html"
            page.write_text("""<body style="margin:0;background:red"><script>
            let blue=false; setInterval(() => {
                blue=!blue; document.body.style.background=blue?'blue':'red';
            }, 550);
            </script></body>""")
            argv = [os.environ["PICTUREFRAME_TEST_CHROME"], "--no-first-run",
                    "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND",
                    "--disable-gpu", "--disable-dev-shm-usage", "--kiosk", "--ozone-platform=x11",
                    f"--user-data-dir={directory}/profile"]
            if os.environ.get("PICTUREFRAME_TEST_CHROME_NO_SANDBOX"):
                argv.append("--no-sandbox")
            with subprocess.Popen([*argv, page.as_uri()], stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, start_new_session=True) as child:
                try:
                    probe = X11Probe()
                    self.addCleanup(probe.connection.close)
                    window_class = os.environ.get("PICTUREFRAME_TEST_WM_CLASS", "Chromium-browser")
                    for _ in range(60):
                        if probe.browser(window_class) == "ready":
                            break
                        time.sleep(0.1)
                    else:
                        self.fail("Testbrowser beantwortet keinen X11-Ping")
                    first = probe.sample([30, 60, 120, 120], 16, 12)
                    seen = []
                    for _ in range(8):
                        time.sleep(0.15)
                        seen.append(probe.sample([30, 60, 120, 120], 16, 12))
                    self.assertTrue(any(value != first for value in seen))
                    renderers = renderer_pids(child.pid)
                    self.assertTrue(renderers)
                    for pid in renderers:
                        os.kill(pid, signal.SIGSTOP)
                    try:
                        time.sleep(0.2)
                        self.assertTrue(renderers_stopped(child.pid))
                        self.assertEqual(probe.browser(window_class), "ready")
                        still = probe.sample([30, 60, 120, 120], 16, 12)
                        time.sleep(0.7)
                        again = probe.sample([30, 60, 120, 120], 16, 12)
                        monitor = DisplayMonitor(photo_deadline=3, photo_delta=12)
                        monitor.observe({**frame(), "photo": still}, 0, True)
                        monitor.observe({**frame(), "photo": again}, 3, True)
                        self.assertEqual(monitor.fault, "photo_unconfirmed")
                    finally:
                        for pid in renderers:
                            os.kill(pid, signal.SIGCONT)
                    child.send_signal(signal.SIGSTOP)
                    os.waitpid(child.pid, os.WUNTRACED)
                    self.assertEqual(probe.browser(window_class), "browser_stopped")
                    child.kill()
                    child.wait(timeout=5)
                    self.assertEqual(probe.browser(window_class), "browser_missing")
                finally:
                    try:
                        os.killpg(child.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    child.wait(timeout=5)
