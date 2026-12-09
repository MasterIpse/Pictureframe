import os
import unittest

from pictureframe.offline_display import ClockValidity, OfflineWindow, display_state


class ClockTests(unittest.TestCase):
    def test_existing_marker_is_not_a_fresh_sync(self):
        clock = ClockValidity(0.5, 50)
        self.assertFalse(clock.valid(1000, 10, 999))
        self.assertFalse(clock.valid(1001, 11, 999))
        self.assertTrue(clock.valid(1002, 12, 1002))
        self.assertTrue(clock.valid(1005, 15, 1002))

    def test_backward_and_forward_jump_invalidate_until_new_sync(self):
        for jump in (-25, 25):
            with self.subTest(jump=jump):
                clock = ClockValidity(0.5, 50)
                clock.valid(1000, 10, None)
                self.assertTrue(clock.valid(1001, 11, 1001))
                self.assertFalse(clock.valid(1002 + jump, 12, 1001))
                self.assertFalse(clock.valid(1003 + jump, 13, 1001))
                self.assertTrue(clock.valid(1004 + jump, 14, 1004 + jump))

    def test_offline_expiry_is_bounded_by_age_and_drift(self):
        for drift, deadline in ((50, 3600), (1000, 1500)):
            with self.subTest(drift=drift):
                clock = ClockValidity(0.5, drift)
                clock.valid(1000, 10, None)
                self.assertTrue(clock.valid(1001, 11, 1001))
                self.assertTrue(clock.valid(1000 + deadline, 10 + deadline, 1001))
                self.assertFalse(clock.valid(1001 + deadline, 11 + deadline, 1001))

    def test_missing_bounds_or_marker_keeps_clock_hidden(self):
        clock = ClockValidity(None, None)
        clock.valid(1000, 10, None)
        self.assertFalse(clock.valid(1001, 11, 1001))
        clock = ClockValidity(0.5, 50)
        clock.valid(1000, 10, None)
        self.assertTrue(clock.valid(1001, 11, 1001))
        self.assertFalse(clock.valid(1002, 12, None))
        self.assertFalse(clock.valid(1003, 13, 1001))


class DisplayStateTests(unittest.TestCase):
    def test_switching_and_recovery(self):
        report = {"observed_at": 20, "phase": "suspect", "offline_requested": False,
                  "causes": []}
        self.assertFalse(display_state(report, 20, 15, False)[0])
        report.update(phase="offline", offline_requested=True, causes=["wlan", "dns"])
        visible, cause, _ = display_state(report, 21, 15, False)
        self.assertTrue(visible)
        self.assertIn("WLAN", cause)
        self.assertIn("Namensauflösung", cause)
        report.update(phase="recovering", causes=[])
        self.assertTrue(display_state(report, 25, 15, True)[0])
        report.update(phase="healthy", offline_requested=False)
        self.assertFalse(display_state(report, 30, 15, True)[0])
        self.assertTrue(display_state(report, 35, 15, False)[0])


@unittest.skipUnless(os.environ.get("DISPLAY"), "X11-Testdisplay erforderlich")
class WindowTests(unittest.TestCase):
    def test_window_overlays_and_withdraws_without_destroying_kiosk(self):
        import tkinter as tk

        kiosk = tk.Tk()
        self.addCleanup(kiosk.destroy)
        tk.Label(kiosk, text="Kiosk-Referenz").pack()
        layer = tk.Toplevel(kiosk)
        window = OfflineWindow(layer, tk)
        kiosk.update()
        self.assertFalse(layer.winfo_ismapped())
        self.assertTrue(kiosk.winfo_ismapped())
        window.render(True, "23:59:59", "08.12.2026", "WLAN gestört", "Prüfung läuft")
        kiosk.update()
        self.assertTrue(layer.winfo_ismapped())
        self.assertEqual(layer.winfo_width(), layer.winfo_screenwidth())
        self.assertLess(sum(label.winfo_reqheight() for label in window.labels),
                        layer.winfo_height())
        self.assertEqual(window.labels[0].cget("text"), "23:59:59")
        window.render(True, "00:00:00", "09.12.2026", "WLAN gestört", "Prüfung läuft")
        self.assertEqual(window.labels[1].cget("text"), "09.12.2026")
        window.render(True, None, None, "WLAN gestört", "Prüfung läuft")
        self.assertEqual(window.labels[0].cget("text"), "––:––:––")
        self.assertEqual(window.labels[1].cget("text"), "Systemzeit nicht verifiziert")
        window.render(False, None, None, "", "")
        kiosk.update()
        self.assertFalse(layer.winfo_ismapped())
        self.assertTrue(kiosk.winfo_ismapped())
