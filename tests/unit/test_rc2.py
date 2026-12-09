import json
import os
from concurrent.futures import Future
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from pictureframe import kernel_health
from pictureframe.display_monitor import DisplayPoll, DisplayMonitor
from pictureframe.offline_display import ClockValidity

ROOT = Path(__file__).resolve().parents[2]


class Rc2Tests(unittest.TestCase):
    def test_driver_classification_rights_boot_age_and_temperature(self):
        for msg in ("brcmfmac: brcmf_sdiod_readl: error -110", "brcmf_sdio_bus_rxctl: timeout",
                    "brcmfmac: backplane transfer failed", "mmc1: CMD53 error -84"):
            self.assertIsNotNone(kernel_health.classify(msg, "mmc1"))
        for msg in ("mmc0: CMD53 error -84", "brcmfmac: associated", "mmc1: SDIO ready"):
            self.assertIsNone(kernel_health.classify(msg, "mmc1"))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "data"
            self.assertIsNone(kernel_health.temperature(p))
            p.write_text("45555")
            self.assertAlmostEqual(kernel_health.temperature(p), 45.555)
            record = dict(boot=kernel_health.BOOT.read_text().strip(),interface="wlan0",tick=100,
                          event=90,kind="sdio_transport",status="current")
            p.write_text(json.dumps(record))
            self.assertEqual(kernel_health.sample("wlan0", 105, p)["status"], "current")
            self.assertEqual(kernel_health.sample("wlan0", 110, p)["status"], "historical")
            self.assertEqual(kernel_health.sample("wlan0", 118, p)["status"], "unavailable")
            p.write_text(json.dumps(dict(record, status="journal_unreadable", event=None)))
            self.assertEqual(kernel_health.sample("wlan0", 101, p)["status"], "journal_unreadable")

    def test_boot_bound_anchor_and_offline_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "anchor"
            p.write_text(json.dumps(dict(boot="a",tick=10,marker=1000)))
            def clock(boot="a", ppm=200):
                return ClockValidity(1, ppm, 86400, 30, p, boot)
            self.assertTrue(clock().valid(87399, 86409, 1000))
            self.assertFalse(clock().valid(87400, 86410, 1000))
            self.assertFalse(clock(ppm=500).valid(81000, 80010, 1000))
            self.assertFalse(clock("b").valid(1000, 10, 1000))
            self.assertFalse(clock().valid(2000, 10, 1000))
            self.assertFalse(clock().valid(1000, 10, None))
            p.write_text("corrupt")
            self.assertFalse(clock().valid(1000, 10, 1000))

    def test_offline_capture_recovers_after_two_different_verified_readings(self):
        poll = DisplayPoll(None, None)
        self.addCleanup(poll.close)
        boxes = [[0, 0, 20, 20]] * 6
        def submit(*args):
            f = Future()
            f.set_result(next(results))
            return f
        results = iter([{}, {}, {}, {}, {"clock_matches":True, "clock":"010101"},
                        {"clock_matches":True,"clock":"010102"}, {}])
        with patch.object(poll.pool, "submit", side_effect=submit):
            for t in range(4):
                self.assertTrue(poll.fallback(t, True, boxes))
            self.assertFalse(poll.fallback(4, True, boxes))
            self.assertFalse(poll.fallback(13, True, boxes))
            self.assertTrue(poll.fallback(14, True, boxes))
            self.assertTrue(poll.fallback_trial)
            poll.fallback(15, True, boxes)
            self.assertTrue(poll.fallback_trial)
            self.assertTrue(poll.fallback(16, True, boxes))
            self.assertFalse(poll.fallback_trial)

    def test_static_photo_requires_explicit_profile_for_repair(self):
        for permit in (False, True):
            monitor = DisplayMonitor(5, 10, repair_photo_stall=permit)
            monitor.mode = "trial"
            sample = dict(browser="ready", photo=[12], clock_matches=True)
            monitor.observe(sample, 10, True)
            monitor.observe(sample, 15, True)
            self.assertEqual(monitor.recovery_sample[1], "photo_trial_failed" if permit else "photo_unconfirmed")

    def test_policy_scope(self):
        source = (ROOT / "deploy/polkit/49-pictureframe.rules").read_text()
        program = '''
let rule; const polkit={addRule:f=>rule=f,Result:{YES:1,NO:0}};
''' + source + '''
const subject={user:'ilan',system_unit:'pictureframe-display.service',no_new_privileges:true};
function decide(unit,verb,who=subject,id='org.freedesktop.systemd1.manage-units'){
 return rule({id,lookup:k=>({unit,verb})[k]},who);
}
if(decide('NetworkManager.service','restart')!==1 ||
   decide('ssh.service','restart')===1 || decide('NetworkManager.service','stop')===1 ||
   decide('NetworkManager.service','restart',{...subject,system_unit:'user-1000.service'})===1 ||
   decide('','','','org.freedesktop.login1.reboot')===1 ||
   decide('','',subject,'org.freedesktop.login1.reboot')!==1 ||
   decide('','',subject,'org.freedesktop.login1.reboot-ignore-inhibit')===1) process.exit(1);
'''
        subprocess.run(["node","-e",program], check=True)

    def test_session_requires_guard_on_current_x_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name, script in {
                "openbox-session": "/bin/sleep 1",
                "systemctl": 'echo "$*" >> "$CALLS"; case "$*" in *MainPID*) echo 123;; esac',
                "xprop": 'case "$*" in *GUARD_PID*) echo "guard = $REPLY";; *) echo "window id";; esac',
                "sleep": "/bin/sleep 0.1",
            }.items():
                p = d / name
                p.write_text("#!/bin/sh\n"+script+"\n")
                p.chmod(0o755)
            session = d/".config/pictureframe/session-init"
            session.parent.mkdir(parents=True)
            session.write_text("#!/bin/sh\nexit 0\n")
            session.chmod(0o700)
            for reply in ("42", "123"):
                calls = d / reply
                ret = subprocess.run(["sh",ROOT/"deploy/xinitrc"],env=dict(os.environ,
                    HOME=str(d),PATH=f"{d}:/usr/bin:/bin",CALLS=str(calls),REPLY=reply,DISPLAY=":test"),timeout=4)
                started = "--user start pictureframe-kiosk.service" in calls.read_text()
                self.assertEqual(started, reply=="123")
                self.assertEqual(ret.returncode == 0, started)

    def test_multi_function_sdio_card_and_missing_read_permission(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            driver = root/"bus/sdio/drivers/brcmfmac"
            driver.mkdir(parents=True)
            device = root/"devices/mmc1:0001:1"
            device.mkdir(parents=True)
            (device/"driver").symlink_to(driver)
            for name in ("mmc1:0001:1","mmc1:0001:2"):
                (driver/name).symlink_to(device)
            wlan = root/"class/net/wlan0"
            wlan.mkdir(parents=True)
            (wlan/"device").symlink_to(device)
            import time
            event = dict(MESSAGE="mmc1: CMD53 error -110",_BOOT_ID=kernel_health.BOOT.read_text().strip().replace("-",""),
                         __MONOTONIC_TIMESTAMP=int(time.monotonic()*1e6))
            with patch.object(kernel_health.subprocess,"run",return_value=Mock(returncode=0,stdout=json.dumps(event).encode())):
                self.assertEqual(kernel_health.measure("wlan0",None,root)["status"], "current")
                (driver/"mmc2:0001:1").symlink_to(device)
                self.assertEqual(kernel_health.measure("wlan0",None,root)["status"], "unavailable")
                (driver/"mmc2:0001:1").unlink()
            with patch.object(kernel_health.subprocess,"run",return_value=Mock(returncode=1,stdout=b"")):
                self.assertEqual(kernel_health.measure("wlan0",None,root)["status"], "journal_unreadable")

    def test_split_preserves_exec_and_rejects_competing_manager(self):
        import runpy
        split = runpy.run_path(str(ROOT/"deploy/prepare-session.py"))["split"]
        script = "#!/bin/sh\nxset s off\nunclutter &\nopenbox-session &\nsleep 1\nexec chromium --kiosk about:blank\n"
        parts = split(script)
        self.assertIn("xset s off", parts["session-init"])
        self.assertNotIn("openbox", parts["start-chromium"])
        self.assertIn("exec chromium --kiosk about:blank", parts["start-chromium"])
        with self.assertRaises(ValueError):
            split(script.replace("sleep 1","openbox &"))

    @unittest.skipUnless(os.environ.get("DISPLAY"), "X11 erforderlich")
    def test_transient_capture_outage_recovers_visible_offline_clock(self):
        import time
        import tkinter as tk
        from datetime import datetime
        from pictureframe.clock_overlay import calibrate_fallback
        from pictureframe.offline_display import OfflineWindow
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp)/"display.toml"
            profile.write_text((ROOT/"config/display-monitor.example.toml").read_text())
            root = tk.Tk()
            try:
                masks = calibrate_fallback(root, tk)
            finally:
                root.destroy()
            (profile.parent/"fallback-glyphs.json").write_text(json.dumps(masks))
            root = tk.Tk()
            self.addCleanup(root.destroy)
            win = OfflineWindow(root,tk)
            poll = DisplayPoll(profile,DisplayMonitor(10,12))
            self.addCleanup(poll.close)
            base = time.monotonic()
            poll.tick(base,True,True)
            poll.fallback(base,True,None)
            self.assertFalse(poll.fallback(base+4,True,None))
            start = time.monotonic()
            while time.monotonic()-start < 3.9:
                now = time.monotonic()-start + base+14
                poll.tick(now,True,True)
                win.render(True,datetime.now().strftime("%H:%M:%S"),"Datum","WLAN offline","Sichtprüfung")
                root.update()
                poll.fallback(now,True,win.digit_boxes())
                if not poll.fallback_trial and not poll.fallback_failed:
                    break
                time.sleep(0.06)
            self.assertFalse(poll.fallback_failed)
            self.assertFalse(poll.fallback_trial)
            self.assertEqual(poll.monitor.mode, "covered")

    @unittest.skipUnless(os.environ.get("DISPLAY"), "X11 erforderlich")
    def test_native_clock_rebuilds_once_per_observed_fault(self):
        import tkinter as tk
        from pictureframe.clock_overlay import ClockOverlay
        from pictureframe.display_probe import DisplayConfig
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        overlay = ClockOverlay(root, tk, DisplayConfig.load(ROOT/"config/display-monitor.example.toml"))
        rebuilt = overlay.repair((10, "clock_stale"))
        self.assertIsNot(overlay, rebuilt)
        self.assertIs(rebuilt.repair((10, "clock_stale")), rebuilt)
        rebuilt.render("1234")
        root.update()
        self.assertTrue(rebuilt.window.winfo_viewable())

    def test_graphics_session_failure_retries_with_capped_backoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name, body in {"startx":"exit 1","sleep":'echo "$1" >> "$LOG"; [ "$(wc -l < "$LOG")" -lt 4 ]'}.items():
                path = d/name
                path.write_text("#!/bin/sh\n"+body+"\n")
                path.chmod(0o700)
            log = d/"delays"
            subprocess.run(["sh",ROOT/"deploy/start-session"], env=dict(os.environ,
                PATH=f"{d}:/usr/bin:/bin",LOG=str(log)),timeout=4)
            self.assertEqual(log.read_text().split(),["10","30","300","300"])
