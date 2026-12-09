"""Verwaltungsbefehle mit lokalen Git-Tags und einem simulierten Displaydienst."""
import fcntl
import hashlib
import json
import os
import pwd
import shutil
import signal
import sys
import time
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid


ROOT = Path(__file__).resolve().parents[2]


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.origin = self.base / "source"
        self.origin.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Integrationstest")
        src = self.origin / "src/pictureframe"
        src.mkdir(parents=True)
        (src / "offline_display.py").write_text("import sys\nassert '--check-config' in sys.argv\n")
        (src / "display_probe.py").write_text('print(\'{"browser":"ready"}\')\n')
        (src / "network_watchdog.py").write_text('import json\nprint(json.dumps({"checks":'
                                                '{k:{"status":"up"} for k in ("wlan","ip_address","gateway","dns","internet","home_assistant")}}))\n')
        deploy = self.origin / "deploy"
        deploy.mkdir()
        installed = subprocess.check_output(["dpkg-query", "-W", "-f=${Version}", "python3"], text=True)
        (deploy / "packages.lock").write_text("python3=" + installed + "\n")
        (deploy / "data-format").write_text("1")
        self.pins = {}
        self.hashes = {}
        for tag in ("v1", "v2", "v3"):
            (src / "build.py").write_text(f"VERSION = '{tag}'\n")
            self.git("add", ".")
            self.git("commit", "-qm", tag)
            self.git("tag", "-a", tag, "-m", tag)
            self.pins[tag] = self.git("rev-parse", "HEAD").strip()
            archive = subprocess.check_output(["git", "-C", self.origin, "-c", "tar.umask=0002",
                "archive", "--format=tar", self.pins[tag], "src/pictureframe", "deploy/packages.lock",
                "deploy/data-format"])
            self.hashes[tag] = hashlib.sha256(archive).hexdigest()
        cache = self.base / "cache"
        subprocess.run(["git", "clone", "-q", "--bare", self.origin, cache], check=True)
        self.state = self.base / "state"
        self.current = self.base / "opt/current"
        self.report = self.base / "status.json"
        self.config = self.base / "management.toml"
        profile = self.base / "profiles/lab"
        profile.mkdir(parents=True)
        (profile / "runtime.toml").write_text("initial_error=0.1\ndrift_ppm=10\n")
        self.config.write_text(f'installation="{self.current.parent}"\ntransactions="{self.state}"\n'
                               f'status_file="{self.report}"\nrepository="{cache}"\nselected="v1"\n'
                               'display=":0"\nxauthority="/unused"\nhealth_timeout=4\n' +
                               ''.join(f'[approved.{tag}]\ncommit="{pin}"\narchive_sha256="{self.hashes[tag]}"\napproval="lab"\nprofile="lab"\n'
                                       for tag, pin in self.pins.items()))
        self.bin = self.base / "usr/local/bin"
        self.env = dict(os.environ, DESTDIR=str(self.base), LAB=str(self.base),
                        PATH=f"{self.bin}:" + os.environ["PATH"])
        for _ in range(2):
            subprocess.run([ROOT / "deploy/install-tools.sh"], env=self.env, check=True)
        shutil.copyfile(src / "display_probe.py", self.base / "usr/local/libexec/pictureframe/display_probe.py")
        control = self.bin / "systemctl"
        control.write_text("""#!/usr/bin/python3
import json, os, signal, sys, time
from pathlib import Path
p = Path(os.environ["LAB"])
if sys.argv[1] == "stop" or "pictureframe-legacy-guard.service" in sys.argv: sys.exit(0)
r = p / "opt/current"
tag = (r / "VERSION").read_text().strip()
if sys.argv[1] == "restart":
    if (p / ("crash-" + tag)).exists():
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(1)
    if (p / ("deny-" + tag)).exists(): sys.exit(1)
t = time.clock_gettime(time.CLOCK_BOOTTIME)
data = dict(pid=1234, commit=(r/"COMMIT").read_text().strip(), tick=t, network_tick=t,
            boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(), network="healthy",
            time_valid=True, display="healthy", fallback_seen=True, guard_required=False, photo_at=t)
if (p / ("frozen-" + tag)).exists(): data["network_tick"] = 1
if (p / ("covered-" + tag)).exists(): data["guard_required"] = True
(p/"status.json").write_text(json.dumps(data))
if sys.argv[1] == "show": print("MainPID=1234", "ActiveState=active", sep=chr(10))
""")
        control.chmod(0o755)

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.origin, *args], text=True)

    def call(self, cmd, *args, success=True):
        if cmd == "resume":
            command = [self.base / "usr/local/libexec/pictureframe/admin", "resume"]
        else:
            command = [self.bin / ("pictureframe-" + cmd)]
        result = subprocess.run([*command, *args, "--config", self.config], env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return json.loads(result.stdout) if success else result.stderr

    def test_install_update_rollback_and_pin_mismatch(self):
        self.assertEqual(self.call("check-update")["commit"], self.pins["v1"])
        self.assertFalse(self.current.exists())
        self.call("update")
        self.call("update", "v2")
        self.assertEqual(self.call("status")["transaction"]["active"]["tag"], "v2")
        (self.base / "frozen-v2").touch()
        self.call("rollback")
        self.assertEqual((self.current / "VERSION").read_text().strip(), "v1")
        self.git("tag", "-f", "v2", self.pins["v3"])
        self.assertIn("Commit", self.call("update", "v2", success=False))
        self.assertEqual(self.call("diagnostics")["transaction"]["active"]["tag"], "v1")

    def test_frozen_candidate_returns_to_confirmed_release(self):
        self.call("update")
        (self.base / "frozen-v2").touch()
        self.assertIn("Rückweg bestätigt", self.call("update", "v2", success=False))
        self.assertEqual(self.call("status")["transaction"]["phase"], "restored")
        self.assertIn("Fortschritt", self.call("status")["transaction"]["error"])
        self.assertIn("erneute Freigabe", self.call("update", "v2", success=False))
        self.assertEqual((self.current / "VERSION").read_text().strip(), "v1")

    def test_unapproved_archive_and_malformed_receipt(self):
        self.config.write_text(self.config.read_text().replace(self.hashes["v1"], "0" * 64))
        self.assertIn("Releasearchiv", self.call("update", success=False))
        self.assertFalse(self.current.exists())
        self.report.write_bytes(b" " * 16385)
        self.assertEqual(self.call("status")["runtime"], {"status": "nicht verfügbar"})

    def test_candidate_requesting_independent_cover_is_rolled_back(self):
        self.call("update")
        (self.base / "covered-v2").touch()
        self.assertIn("Rückweg bestätigt", self.call("update", "v2", success=False))
        record = self.call("status")["transaction"]
        self.assertIn("Wartungsfläche", record["error"])
        self.assertEqual(record["active"]["tag"], "v1")

    @unittest.skipUnless(os.environ.get("PICTUREFRAME_TEST_SYSTEMD") and os.environ.get("DISPLAY"),
                         "Isoliertes X11 und systemd-Benutzermanager erforderlich")
    def test_systemd_replaces_stopped_gui_and_independent_guard_covers(self):
        from Xlib import display
        release = self.base / "real-app"
        src = release / "src"
        shutil.copytree(ROOT / "src", src)
        (release / "COMMIT").write_text(self.pins["v1"])
        self.current.parent.mkdir(exist_ok=True)
        self.current.symlink_to(release)
        self.state.mkdir()
        (self.state / "transaction.json").write_text('{"phase":"confirmed"}')
        # Ausschließlich die lokalen X11-/Dienstpfade prüfen.
        watchdog = src / "pictureframe/network_watchdog.py"
        watchdog.write_text(watchdog.read_text().replace("raise SystemExit(main())", "time.sleep(30)"))
        env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(src), *[
            str(Path(p).resolve()) for p in os.environ["PYTHONPATH"].split(os.pathsep) if p]]))
        helper = self.base / "usr/local/libexec/pictureframe/admin"
        self.config.write_text(self.config.read_text().replace('display=":0"', f'display="{env["DISPLAY"]}"')
                               .replace('xauthority="/unused"', f'xauthority="{env.get("XAUTHORITY", "/unused")}"'))
        guard = subprocess.Popen([sys.executable, helper, "guard", "--config", self.config], env=env)
        self.addCleanup(guard.wait, 3)
        self.addCleanup(guard.terminate)
        x = display.Display()
        self.addCleanup(x.close)
        def guarded():
            return any(w.get_attributes().map_state == 2 and w.get_wm_name() == "Pictureframe-Wartung"
                       for w in x.screen().root.query_tree().children)
        def until(predicate, seconds):
            limit = time.monotonic() + seconds
            while time.monotonic() < limit:
                if predicate():
                    return
                time.sleep(0.05)
            self.fail("Zeitlimit für " + predicate.__name__)
        until(guarded, 5)
        unit = "pictureframe-review-" + uuid.uuid4().hex + ".service"
        self.addCleanup(subprocess.run, ["systemctl", "--user", "stop", unit], capture_output=True)
        cmd = ["systemd-run", "--user", "--collect", "--unit=" + unit, "-p", "Type=notify",
               "-p", "WatchdogSec=5s", "-p", "WatchdogSignal=SIGKILL", "-p", "LimitCORE=0",
               "-p", "Restart=on-failure", "-p", "RestartSec=1s"]
        keys = ("PYTHONPATH","DISPLAY","XAUTHORITY","TK_LIBRARY","TCL_LIBRARY","FONTCONFIG_FILE","LD_LIBRARY_PATH")
        # Der stabile Testhelfer nutzt isoliertes Python. Die TK-Testbibliothek liegt auf der VM separat.
        subprocess.run([*cmd, *["--setenv=" + k + "=" + env[k] for k in keys if k in env],
                        sys.executable, "-m", "pictureframe.offline_display", "--config",
                        ROOT / "config/network-watchdog.example.toml", "--status-file", self.report],
                       check=True, timeout=12, capture_output=True)
        until(lambda: self.report.exists() and not guarded(), 6)
        pid = json.loads(self.report.read_text())["pid"]
        os.kill(pid, signal.SIGSTOP)
        until(guarded, 4)
        until(lambda: self.report.exists() and json.loads(self.report.read_text())["pid"] != pid
              and not guarded(), 15)

    def test_first_activation_failure_returns_to_existing_kiosk(self):
        (self.base / "deny-v1").touch()
        self.call("update", success=False)
        self.assertFalse(self.current.exists())
        self.assertEqual(self.call("status")["transaction"]["phase"], "restored")

    def test_crash_and_failed_return_stop_automatic_changes(self):
        self.call("update")
        (self.base / "crash-v2").touch()
        self.call("update", "v2", success=False)
        self.assertEqual(self.call("status")["transaction"]["phase"], "prepared")
        (self.base / "deny-v1").touch()
        self.call("resume", success=False)
        self.assertEqual(self.call("resume"), "locked")
        self.call("update", "v3", success=False)
        (self.base / "deny-v1").unlink()
        self.call("rollback")
        self.assertEqual(self.call("status")["transaction"]["phase"], "restored")

    def test_lock_excludes_competing_transaction(self):
        self.state.mkdir()
        with (self.state / "admin.lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            self.call("update", success=False)
        self.assertFalse(self.current.exists())

    def test_interruption_before_switch_and_during_return_verification(self):
        self.call("update")
        previous = self.call("status")["transaction"]["active"]
        record = self.call("update", "v2")
        candidate = record["active"]
        journal = self.state / "transaction.json"
        self.current.unlink()
        self.current.symlink_to(self.current.parent / "releases" / ("v1-" + self.pins["v1"]))
        record.update(phase="prepared", active=previous, candidate=candidate, activation_boot="previous-boot")
        journal.write_text(json.dumps(record))
        helper = self.base / "usr/local/libexec/pictureframe/admin"
        blocked = subprocess.run([helper, "run", "--config", self.config], env=self.env, capture_output=True)
        self.assertIn(b"Unterbrochene Aktivierung", blocked.stderr)
        self.assertEqual(self.call("resume"), "Rückweg bestätigt")
        record.update(phase="verifying_return")
        journal.write_text(json.dumps(record))
        (self.base / "deny-v1").touch()
        self.assertEqual(self.call("resume"), "Rückweg bestätigt")
        self.assertEqual(self.call("status")["transaction"]["active"], previous)

    def test_browser_restart_and_configured_data_survive_update(self):
        self.call("update")
        actions = self.base / "browser-call"
        wrapper = self.bin / "runuser"
        wrapper.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{actions}"\n')
        wrapper.chmod(0o755)
        name = pwd.getpwuid(os.getuid()).pw_name
        original = self.config.read_text()
        self.config.write_text(f'session_user="{name}"\nbrowser_unit="lab-kiosk.service"\n' + original)
        self.call("restart")
        self.assertEqual(actions.read_text().splitlines()[-4:], ["systemctl", "--user", "restart", "lab-kiosk.service"])
        self.config.write_text(original)
        db = self.base / "recovery.sqlite"
        db.write_bytes(b"persistente Testdaten")
        self.config.write_text(f'recovery_db="{db}"\n' + original)
        self.call("update", "v2")
        self.call("rollback")
        self.assertEqual(db.read_bytes(), b"persistente Testdaten")

    @unittest.skipUnless(os.environ.get("DISPLAY"), "X11-Testdisplay erforderlich")
    def test_installed_application_reports_visible_fallback(self):
        release = self.base / "real-app"
        src = release / "src"
        shutil.copytree(ROOT / "src/pictureframe", src / "pictureframe", ignore=shutil.ignore_patterns("__pycache__"))
        (release / "COMMIT").write_text(self.pins["v1"])
        # Der isolierte Kindprozess liefert absichtlich keine Netzprobe.
        watchdog = src / "pictureframe/network_watchdog.py"
        watchdog.write_text(watchdog.read_text().replace("raise SystemExit(main())", "time.sleep(30)"))
        env = dict(os.environ, PYTHONPATH=str(src) + os.pathsep + os.environ.get("PYTHONPATH", ""))
        app = subprocess.Popen([sys.executable, "-m", "pictureframe.offline_display", "--config",
                                ROOT / "config/network-watchdog.example.toml", "--status-file", self.report],
                               env=env, start_new_session=True)
        try:
            for _ in range(50):
                if self.report.exists() and json.loads(self.report.read_text())["fallback_seen"]:
                    break
                self.assertIsNone(app.poll())
                time.sleep(0.1)
            data = json.loads(self.report.read_text())
            self.assertTrue(data["fallback_seen"])
            self.assertFalse(data["time_valid"])
            self.assertEqual((data["pid"], data["commit"]), (app.pid, self.pins["v1"]))
        finally:
            if app.poll() is None:
                os.killpg(app.pid, signal.SIGTERM)
            app.wait(timeout=3)
