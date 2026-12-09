#!/usr/bin/python3 -I
"""Releaseverwaltung außerhalb des wechselnden Releases."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib

COMMANDS = ("update", "rollback", "status", "restart", "check-update", "diagnostics")
APP = "pictureframe-display.service"
GUARD = "pictureframe-legacy-guard.service"


def sync_dir(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic(path, content):
    pending = path.with_name(path.name + ".new")
    with pending.open("wb") as tmp:
        tmp.write(content.encode())
        tmp.flush()
        os.fchmod(tmp.fileno(), 0o644)
        os.fsync(tmp.fileno())
    os.replace(pending, path)
    sync_dir(path.parent)


def run(args, timeout=60, **kwargs):
    return subprocess.run(args, timeout=timeout, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, **kwargs).stdout


def read(path):
    return json.loads(path.read_text())


def regular_reader(path):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("Reguläre Datei erforderlich")
    return os.fdopen(fd, "rb")


def bounded_status(path):
    with regular_reader(path) as stream:
        raw = stream.read(16385)
    if len(raw) > 16384:
        raise ValueError("Überlange Statusdatei")
    try:
        data = json.loads(raw)
    except RecursionError as exc:
        raise ValueError("Zu tief verschachtelter Laufstatus") from exc
    if not isinstance(data, dict):
        raise ValueError("Ungültiges Statusformat")
    tick = data.get("tick")
    if (type(data.get("pid")) is not int or data["pid"] <= 0 or type(tick) not in (int, float)
            or not 0 <= tick < 2**63):
        raise ValueError("Ungültiger Prozess- oder Zeitnachweis")
    for key in ("network_tick", "photo_at"):
        value = data.get(key)
        if key == "photo_at" and value is None:
            continue
        if type(value) not in (int, float) or not 0 <= value <= tick:
            raise ValueError("Ungültiger Statuswert")
    if any(type(data.get(key)) is not bool for key in ("time_valid", "fallback_seen")):
        raise ValueError("Ungültiger Sichtbarkeitsnachweis")
    return data


class Manager:
    def __init__(self, path):
        self.config = tomllib.loads(path.read_text())
        if os.geteuid() == 0:
            for role in ("fetch_user", "session_user"):
                if pwd.getpwnam(self.config[role]).pw_uid == 0:
                    raise ValueError(f"{role} benötigt ein unprivilegiertes Konto")
        self.etc = path.resolve().parent
        self.root = Path(self.config["installation"])
        self.state = Path(self.config["transactions"])
        self.report = Path(self.config["status_file"])
        self.current = self.root / "current"
        self.releases = self.root / "releases"
        self.journal = self.state / "transaction.json"
        self.deadline = self.config.get("health_timeout", 180)
        if not 1 <= self.deadline <= 1800:
            raise ValueError("Ungültiges Prüffenster")

    def record(self):
        if self.journal.exists():
            return read(self.journal)
        if os.path.lexists(self.current):
            raise ValueError("Transaktionshistorie fehlt bei vorhandener Installation")
        return {"phase": "confirmed", "active": None, "previous": None, "rejected": {}}

    def save(self, record, **changes):
        record.update(changes)
        atomic(self.journal, json.dumps(record) + "\n")

    def git_command(self, *args, limit=None):
        cmd = ["git", "--no-replace-objects", "-C", self.config["repository"], *args]
        if limit:
            cmd = ["prlimit", f"--fsize={limit}:{limit}", "--", *cmd]
        if self.config.get("fetch_user"):
            cmd = ["runuser", "-u", self.config["fetch_user"], "--", *cmd]
        return cmd

    def git(self, *args):
        return run(self.git_command(*args), timeout=120)

    def approved(self, tag):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,62}", tag):
            raise ValueError("Ungültiger Versionsname")
        item = self.config["approved"][tag]
        if not re.fullmatch("[0-9a-f]{64}", item["archive_sha256"]):
            raise ValueError("Freigegebene Archivprüfsumme fehlt")
        if not re.fullmatch("[0-9a-f]{40}", item["commit"]) or not re.fullmatch(
                "[a-zA-Z0-9_-]+", item["profile"]) or not item["approval"]:
            raise ValueError("Ungültige Freigabe")
        ref = "refs/tags/" + tag
        # fetch in privatem Namensraum. Parallel geänderte Referenzen können den Pin nicht ersetzen.
        self.git("fetch", "--no-tags", "origin", "+" + ref + ":refs/pictureframe/" + tag)
        commit = self.git("rev-parse", "refs/pictureframe/" + tag + "^{commit}").decode().strip()
        if commit != item["commit"]:
            raise ValueError("Tag weicht vom freigegebenen Commit ab")
        return {"tag": tag, **item}

    def release(self, item):
        return self.releases / (item["tag"] + "-" + item["commit"])

    def profile(self, item):
        return self.etc / "profiles" / item["profile"]

    def profile_digest(self, item):
        profile = self.profile(item)
        digest = hashlib.sha256()
        for path in sorted(profile.rglob("*")):
            if path.is_symlink():
                raise ValueError("Konfigurationsprofile dürfen keine Symlinks enthalten")
            if path.is_file():
                digest.update(os.fsencode(path.relative_to(profile)) + b"\0")
                digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def stage(self, item):
        target = self.release(item)
        if target.is_dir():
            if (target / "COMMIT").read_text().strip() != item["commit"]:
                raise ValueError("Installiertes Release widersprüchlich")
            if (target / "ARCHIVE_SHA256").read_text().strip() != item["archive_sha256"]:
                raise ValueError("Installiertes Archiv widerspricht Freigabe")
            return
        self.releases.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.releases, prefix=".stage-") as directory:
            tmp = Path(directory)
            archive = tmp / "source.tar"
            limit = 16 * 1024 * 1024
            cmd = self.git_command("-c", "tar.umask=0002", "archive", "--format=tar", item["commit"],
                                   "src/pictureframe", "deploy/packages.lock", "deploy/data-format", limit=limit)
            with archive.open("xb") as out:
                subprocess.run(cmd, check=True,
                               stdout=out, stderr=subprocess.DEVNULL, timeout=120)
            if shutil.disk_usage(tmp).free < archive.stat().st_size + 1024 * 1024:
                raise ValueError("Zu wenig Speicher für Bereitstellung")
            with archive.open("rb") as source:
                archive_hash = hashlib.file_digest(source, "sha256").hexdigest()
            if archive_hash != item["archive_sha256"]:
                raise ValueError("Releasearchiv weicht von der Freigabe ab")
            tree = tmp / "release"
            tree.mkdir()
            with tarfile.open(archive, "r:") as source:
                for member in source:
                    path = tree / member.name
                    if not path.resolve().is_relative_to(tree) or not (member.isdir() or member.isfile()):
                        raise ValueError("Ungültiger Archiveintrag")
                    if member.isdir():
                        path.mkdir(exist_ok=True, parents=True)
                    else:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with path.open("xb") as out:
                            shutil.copyfileobj(source.extractfile(member), out)
                            out.flush()
                            os.fsync(out.fileno())
            atomic(tree / "VERSION", item["tag"] + "\n")
            atomic(tree / "COMMIT", item["commit"] + "\n")
            atomic(tree / "ARCHIVE_SHA256", archive_hash + "\n")
            for base, _, _ in os.walk(tree, topdown=False):
                sync_dir(base)
            tree.rename(target)
            sync_dir(self.releases)

    def prune(self, record, candidate):
        for path in self.releases.glob(".stage-*"):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
        keep = {self.release(i) for i in (record["active"], record["previous"], candidate) if i}
        for path in self.releases.glob("*-*"):
            if path in keep or path.is_symlink() or not (path / "COMMIT").is_file():
                continue
            tag = (path / "VERSION").read_text().strip()
            commit = (path / "COMMIT").read_text().strip()
            if re.fullmatch(r"[0-9a-f]{40}", commit) and path.name == f"{tag}-{commit}":
                shutil.rmtree(path)

    def runtime(self, item):
        profile = self.profile(item)
        conf = tomllib.loads((profile / "runtime.toml").read_text())
        argv = ["--config", str(profile / "network.toml"), "--display-monitor", str(profile / "display.toml"),
                "--initial-error", str(conf["initial_error"]), "--drift-ppm", str(conf["drift_ppm"])]
        for name in ("clock_max_age", "clock_max_error"):
            if name in conf:
                argv.extend(["--" + name.replace("_", "-"), str(conf[name])])
        for flag in ("mqtt", "recovery"):
            if (profile / (flag + ".toml")).exists():
                argv.extend(["--" + flag, str(profile / (flag + ".toml"))])
        source = str(self.release(item) / "src")
        env = dict(os.environ, PYTHONPATH=source, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
                   PATH="/usr/local/bin:/usr/bin:/usr/sbin:/bin", DISPLAY=self.config["display"],
                   XAUTHORITY=self.config["xauthority"])
        return argv, env

    def application(self, item, module, args):
        _, env = self.runtime(item)
        if module == "display_probe":
            # Der erste Rückweg muss auch bei einem defekten Kandidaten prüfbar sein.
            cmd = ["/usr/bin/python3", "-I", str(Path(__file__).resolve().with_name("display_probe.py")), *args]
        else:
            cmd = ["/usr/bin/python3", "-m", "pictureframe." + module, *args]
        if self.config.get("session_user"):
            # runuser resets selected environment fields. Supply the verified runtime paths explicitly.
            cmd = ["runuser", "-u", self.config["session_user"], "--", "env",
                   *[k + "=" + env[k] for k in ("PATH","PYTHONPATH","PYTHONNOUSERSITE",
                                                 "PYTHONDONTWRITEBYTECODE","DISPLAY","XAUTHORITY")], *cmd]
        return run(cmd, env=env, cwd=self.profile(item), timeout=15)

    def preflight(self, item):
        if self.profile_digest(item) != item["profile_digest"]:
            raise ValueError("Konfigurationsprofil seit Freigabe geändert")
        if (self.release(item) / "deploy/data-format").read_text().strip() != "1":
            raise ValueError("Inkompatibles Betriebsdatenformat")
        for line in (self.release(item) / "deploy/packages.lock").read_text().splitlines():
            package, version = line.split("=", 1)
            installed = run(["dpkg-query", "-W", "-f=${db:Status-Abbrev} ${Version}", package])
            if installed.decode().strip() != "ii  " + version:
                raise ValueError("Paketstand abweichend: " + package)
        argv, _ = self.runtime(item)
        self.application(item, "offline_display", [*argv, "--check-config"])
        path = self.profile(item) / "recovery.toml"
        if path.exists():
            database = tomllib.loads(path.read_text())["state_file"]
            if (path.parent / database).resolve() != Path(self.config["recovery_db"]).resolve():
                raise ValueError("Recovery-Datenbank weicht von Wartungssperre ab")

    def link(self, item):
        if item is None:
            self.current.unlink(missing_ok=True)
        else:
            link = self.root / ".current.next"
            link.unlink(missing_ok=True)
            link.symlink_to(self.release(item))
            os.replace(link, self.current)
        sync_dir(self.root)

    def service(self, action, unit=APP):
        run(["systemctl", action, unit], timeout=45)

    def legacy(self, item):
        probe = self.application(item, "display_probe", ["--config", str(self.profile(item) / "display.toml"),
                                                         "--browser-only"])
        if json.loads(probe)["browser"] != "ready":
            raise ValueError("Bestandskiosk antwortet nicht")

    def live(self):
        data = bounded_status(self.report)
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        if data["boot"] != boot or not 0 <= time.clock_gettime(time.CLOCK_BOOTTIME)-data["tick"] < 6:
            raise ValueError("Laufstatus veraltet")
        return data

    def health(self, item, after):
        deadline = time.monotonic() + self.deadline
        first = None
        reason = "Kein aktueller Laufstatus"
        while time.monotonic() < deadline:
            try:
                status = self.live()
                unit = run(["systemctl", "show", "-p", "MainPID", "-p", "ActiveState", APP], timeout=3)
                fields = dict(line.split("=", 1) for line in unit.decode().splitlines())
                pid = int(fields["MainPID"])
                checks = {
                    "Dienst": fields["ActiveState"] == "active" and status["pid"] == pid > 0,
                    "Version": status["commit"] == item["commit"],
                    "Laufstatus": status["tick"] >= after,
                    "Netzwerk": status["network"] == "healthy",
                    "Zeitgültigkeit": status["time_valid"],
                    "Kioskuhr": status["display"] == "healthy",
                    "Ersatzfläche": status["fallback_seen"],
                    "Wartungsfläche": status.get("guard_required") is False,
                    "Fotowechsel": status["photo_at"] is not None and status["photo_at"] > after,
                }
                missing = [key for key, healthy in checks.items() if not healthy]
                if not missing:
                    reason = "Fortschritt des Netzwerk-Watchdogs"
                    if first and first[0] == pid and status["network_tick"] > first[1]:
                        return
                    if first is None or first[0] != pid:
                        first = pid, status["network_tick"]
                else:
                    reason = ", ".join(missing)
                    first = None
            except (OSError, TypeError, KeyError, ValueError, subprocess.SubprocessError) as error:
                reason = "Laufstatus oder Dienst nicht prüfbar (" + type(error).__name__ + ")"
                first = None
            time.sleep(1)
        raise ValueError("Funktionsprüfung abgelaufen: " + reason)

    def activate(self, item, legacy_probe, record=None):
        self.link(item)
        if record is not None:
            self.save(record, phase="verifying_return")
        if item is None:
            self.service("start", GUARD)
            self.service("stop")
            self.legacy(legacy_probe)
        else:
            after = time.clock_gettime(time.CLOCK_BOOTTIME)
            self.service("restart")
            self.health(item, after)

    def restore(self, record, reason):
        old, candidate = record["active"], record["candidate"]
        try:
            if record["phase"] == "verifying_return":
                if (old and self.current.resolve() != self.release(old)) or (not old and os.path.lexists(self.current)):
                    raise ValueError("Verweis auf Rückweg stimmt nicht")
                if old:
                    self.health(old, 0)
                else:
                    self.service("start", GUARD)
                    self.service("stop")
                    self.legacy(candidate)
            else:
                self.save(record, phase="restoring", error=reason)
                self.activate(old, candidate, record)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            self.save(record, phase="locked", error="Rückweg fehlgeschlagen: " + str(error))
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                self.service("start", GUARD)
            raise
        self.save(record, phase="restored", candidate=None)

    def transaction(self, record, item, *, manual_return=False):
        old = record["active"]
        if item == old:
            return
        if item and record["rejected"].get(item["tag"]) == item["approval"]:
            raise ValueError("Fehlgeschlagener Kandidat benötigt erneute Freigabe")
        if item:
            self.preflight(item)
        if old and not manual_return:
            self.preflight(old)
            self.health(old, 0)
        elif not old:
            self.legacy(item)
            network = self.application(item, "network_watchdog", [
                "--config", str(self.profile(item) / "network.toml"), "--once"])
            checks = json.loads(network.splitlines()[-1])["checks"]
            if not all(checks.get(key, {}).get("status") == "up" for key in
                       ("wlan", "ip_address", "gateway", "dns", "internet", "home_assistant")):
                raise ValueError("Externe Voraussetzungen vor Erstaktivierung nicht erfüllt")
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.save(record, phase="prepared", candidate=item, activation_boot=boot, error=None)
        try:
            self.activate(item, old)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
            if item:
                record["rejected"][item["tag"]] = item["approval"]
            self.restore(record, str(error))
            raise ValueError("Aktivierung gescheitert, Rückweg bestätigt") from error
        self.save(record, phase="confirmed", active=item, previous=old, candidate=None)

    def execute(self, command, tag):
        if command in ("run", "guard") and os.geteuid() == 0:
            raise ValueError("Grafikprozess benötigt das unprivilegierte Sitzungskonto")
        if command == "guard":
            import tkinter as tk
            os.environ.update(DISPLAY=self.config["display"], XAUTHORITY=self.config["xauthority"])
            root = tk.Tk()
            root.title("Pictureframe-Wartung")
            root.overrideredirect(True)
            root.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0")
            root.configure(background="black")
            root.attributes("-topmost", True)
            tk.Label(root, text="Wartung erforderlich\nSystemzeit ungeprüft",
                     fg="white", bg="black", font=("DejaVu Sans", 36)).pack(expand=True)
            root.update()
            # X-Server-spezifischer Startbeleg. Bei X-Neustart verschwindet das Root-Property.
            from Xlib import Xatom, display
            connection = display.Display(self.config["display"])
            try:
                connection.screen().root.change_property(connection.intern_atom("_PICTUREFRAME_GUARD_PID"),
                                                         Xatom.CARDINAL, 32, [os.getpid()])
                connection.sync()
            finally:
                connection.close()
            address = os.environ.get("NOTIFY_SOCKET")
            if address and address.startswith("@"):
                address = "\0" + address[1:]
            session_start = time.clock_gettime(time.CLOCK_BOOTTIME)
            next_beat = 0

            def heartbeat(now):
                nonlocal next_beat
                if now < next_beat:
                    return
                if address:
                    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
                        notify.setblocking(False)
                        with contextlib.suppress(OSError):
                            notify.sendto(b"READY=1\nWATCHDOG=1", address)
                next_beat = now + 1
            def guard():
                try:
                    status = self.live()
                    fresh = time.clock_gettime(time.CLOCK_BOOTTIME) - status["tick"] < 2.5
                    active = (self.current / "COMMIT").read_text().strip()
                    release = (fresh and status["tick"] >= session_start and active == status["commit"] and status["fallback_seen"]
                               and status.get("guard_required") is False
                               and (status.get("trial_until") is None or
                                    (status["time_valid"] and time.clock_gettime(time.CLOCK_BOOTTIME)
                                     < status["trial_until"] <= status["tick"] + 4))
                               and self.record()["phase"] != "locked")
                except (OSError, KeyError, ValueError, TypeError):
                    release = False
                if release:
                    if root.winfo_ismapped():
                        root.withdraw()
                else:
                    root.deiconify()
                    root.lift()
                root.after_idle(heartbeat, time.monotonic())
                root.after(250, guard)
            guard()
            root.mainloop()
            return
        if command in ("status", "diagnostics"):
            record = self.record()
            try:
                live = self.live()
            except (OSError, ValueError, KeyError):
                live = {"status": "nicht verfügbar"}
            result = {"transaction": record, "runtime": live}
            database = self.config.get("recovery_db")
            if database:
                try:
                    uri = Path(database).resolve().as_uri() + "?mode=ro"
                    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
                        result["actions"] = db.execute(
                            "SELECT id, action, reason, outcome FROM events ORDER BY id DESC LIMIT ?",
                            (8 if command == "diagnostics" else 1,)).fetchall()
                except sqlite3.Error:
                    result["actions"] = "unbekannt"
            if command == "diagnostics":
                result["storage_free"] = shutil.disk_usage(self.state.parent).free
                result["packages"] = subprocess.run(["dpkg-query", "-W", "systemd", "chromium", "python3"],
                    capture_output=True, timeout=5, text=True).stdout.splitlines()
                journal = subprocess.run(["journalctl", "--namespace=pictureframe", "--quiet", "-u", APP, "-n", "12", "-o", "json",
                                          "--output-fields=PRIORITY,_SYSTEMD_UNIT"], capture_output=True, timeout=5)
                result["journal"] = [{k: row[k] for k in ("PRIORITY", "__REALTIME_TIMESTAMP") if k in row}
                                     for row in map(json.loads, journal.stdout.splitlines())]
            return result
        if command == "run":
            record = self.record()
            if record["phase"] == "prepared" and record["activation_boot"] != Path(
                    "/proc/sys/kernel/random/boot_id").read_text().strip():
                raise ValueError("Unterbrochene Aktivierung wartet auf den Rückweg")
            if record["phase"] == "locked":
                raise ValueError("Wartungsfläche nach fehlgeschlagenem Rückweg aktiv")
            item = record["candidate"] if record["phase"] == "prepared" else record["active"]
            if not item or self.current.resolve() != self.release(item):
                raise ValueError("Keine ausführbare aktive Version")
            if self.profile_digest(item) != item["profile_digest"]:
                raise ValueError("Konfigurationsprofil verändert")
            argv, env = self.runtime(item)
            os.chdir(self.profile(item))
            os.execve("/usr/bin/python3", ["python3", "-m", "pictureframe.offline_display", *argv,
                                          "--status-file", str(self.report),
                                          "--maintenance-state", str(self.journal)], env)
        if command == "check-update":
            item = self.approved(tag or self.config["selected"])
            record = self.record()
            active = record["active"]
            status = "freigegeben"
            if active and active["tag"] == item["tag"] and active["commit"] == item["commit"]:
                status = "installiert"
            if record["rejected"].get(item["tag"]) == item["approval"]:
                status = "erneute Freigabe erforderlich"
            return {**item, "status": status, "installed": active["tag"] if active else None}
        self.state.mkdir(parents=True, exist_ok=True)
        with contextlib.ExitStack() as stack:
            lock = stack.enter_context((self.state / "admin.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            record = self.record()
            pending = record["phase"] in ("prepared", "restoring", "verifying_return")
            if command == "resume" and not pending:
                if record["phase"] in ("confirmed", "restored") and record["active"]:
                    self.service("start")
                    self.service("start", GUARD)
                elif record["phase"] in ("confirmed", "restored", "locked") and self.journal.exists():
                    self.service("start", GUARD)
                return record["phase"]
            if self.config.get("recovery_db"):
                lock = stack.enter_context(regular_reader(self.config["recovery_db"]))
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if pending:
                candidate = record["candidate"]
                if candidate:
                    record["rejected"][candidate["tag"]] = candidate["approval"]
                self.restore(record, "Unterbrochene Aktivierung")
                if command != "resume":
                    raise ValueError("Unterbrochene Transaktion zurückgerollt. Auftrag erneut aufrufen.")
                return "Rückweg bestätigt"
            if record["phase"] == "locked":
                if command == "rollback":
                    self.restore(record, "Manuell angeforderter Rückweg")
                    return "Rückweg bestätigt"
                raise ValueError("Wartung gesperrt: Rückweg manuell prüfen")
            old = record["active"]
            if (old and self.current.resolve() != self.release(old)) or (not old and os.path.lexists(self.current)):
                raise ValueError("Aktiver Verweis widerspricht Historie")
            if command == "restart":
                if not old:
                    raise ValueError("Kein aktives Release")
                after = time.clock_gettime(time.CLOCK_BOOTTIME)
                uid = run(["id", "-u", self.config["session_user"]]).decode().strip()
                run(["runuser", "-u", self.config["session_user"], "--", "env",
                     "XDG_RUNTIME_DIR=/run/user/" + uid, "systemctl", "--user", "restart",
                     self.config["browser_unit"]], timeout=45)
                self.health(old, after)
            elif command == "rollback":
                if not old and not record["previous"]:
                    raise ValueError("Kein geprüfter Rückweg vorhanden")
                self.transaction(record, record["previous"], manual_return=True)
            else:
                item = self.approved(tag or self.config["selected"])
                item["profile_digest"] = self.profile_digest(item)
                self.prune(record, item)
                self.stage(item)
                self.transaction(record, item)
            return self.record()


def main():
    name = Path(sys.argv[0]).name.removeprefix("pictureframe-")
    parser = argparse.ArgumentParser()
    if name not in COMMANDS:
        parser.add_argument("command", choices=(*COMMANDS, "run", "resume", "guard"))
    parser.add_argument("--config", type=Path, default=Path("/etc/pictureframe/management.toml"))
    parser.add_argument("version", nargs="?")
    args = parser.parse_args()
    if os.geteuid() == 0 and args.config != Path("/etc/pictureframe/management.toml"):
        parser.error("Administrative Aufrufe verwenden die Systemkonfiguration")
    command = getattr(args, "command", name)
    if args.version and command not in ("update", "check-update"):
        parser.error("Versionsargument nur für Update oder Freigabeprüfung")
    try:
        print(json.dumps(Manager(args.config).execute(command, args.version), ensure_ascii=False))
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        parser.exit(1, f"Verwaltung fehlgeschlagen: {error}\n")


if __name__ == "__main__":
    main()
