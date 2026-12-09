"""Begrenzte Wiederherstellung mit dauerhafter Reservierung vor jeder Aktion."""

import argparse
import fcntl
import json
import math
import os
import re
import sqlite3
import stat
import subprocess
import tomllib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import kernel_health
from .network_watchdog import boot_time


@dataclass(frozen=True)
class Settings:
    state_file: Path
    wifi_profile: str
    browser_unit: str
    reconnect_after: int = 30
    service_after: int = 120
    reboot_after: int = 300

    @classmethod
    def load(cls, path):
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        data["state_file"] = path.parent / data["state_file"]
        settings = cls(**data)
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.@-]*\.service", settings.browser_unit):
            raise ValueError("Ungültige Kiosk-Unit")
        if not settings.wifi_profile or settings.wifi_profile.startswith("-"):
            raise ValueError("Ungültiges WLAN-Profil")
        delays = (settings.reconnect_after, settings.service_after, settings.reboot_after)
        if any(type(delay) is not int for delay in delays):
            raise ValueError("Eskalationsfristen müssen ganze Sekunden sein")
        if not 0 < settings.reconnect_after < settings.service_after < settings.reboot_after:
            raise ValueError("Ungültige Eskalationsfolge")
        if settings.reboot_after < 300:
            raise ValueError("Systemneustart frühestens nach fünf Minuten")
        return settings


def initialize(path):
    # O_EXCL verhindert, dass ein erneuter Einrichtungsaufruf Sperren zurücksetzt.
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE timeline (id INTEGER PRIMARY KEY CHECK(id=1), boot TEXT NOT NULL,
                                   base REAL NOT NULL, latest REAL NOT NULL);
            INSERT INTO timeline VALUES (1, '', 0, 0);
            CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, boot TEXT NOT NULL,
                tick REAL NOT NULL, logical REAL NOT NULL, action TEXT NOT NULL,
                reason TEXT NOT NULL, outcome TEXT NOT NULL, active INTEGER NOT NULL);
        """)


class SystemActions:
    def __init__(self, settings, interface):
        self.interface = interface
        self.commands = {
            "reconnect": ["nmcli", "--wait", "15", "connection", "up", "id",
                          settings.wifi_profile, "ifname", interface],
            "network_restart": ["systemctl", "--no-ask-password", "--no-block",
                                "restart", "NetworkManager.service"],
            "browser_restart": ["systemctl", "--user", "--no-ask-password", "restart",
                                settings.browser_unit],
            "reboot": ["systemctl", "--no-ask-password", "reboot"],
        }

    def manager_failed(self):
        try:
            result = subprocess.run(
                ["systemctl", "show", "--all", "NetworkManager.service",
                 "-p", "LoadState", "-p", "ActiveState", "-p", "Job"],
                capture_output=True, text=True, timeout=2, check=True,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        fields = result.stdout.splitlines()
        return {"LoadState=loaded", "ActiveState=failed", "Job="}.issubset(fields)

    def driver_event(self, now):
        data = kernel_health.sample(self.interface, now)
        if data["status"] != "current":
            return None
        try:
            state = subprocess.check_output(["systemctl", "show", "--all", "NetworkManager.service",
                "-p", "LoadState", "-p", "ActiveState", "-p", "Job"], timeout=2, text=True)
        except (OSError, subprocess.SubprocessError):
            return None
        if {"LoadState=loaded", "ActiveState=active", "Job="}.issubset(state.splitlines()):
            return data["event"]
        return None

    def execute(self, action):
        try:
            result = subprocess.run(self.commands[action], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    timeout=20)
        except subprocess.TimeoutExpired:
            return "timeout"
        except OSError:
            return "unavailable"
        if action == "reconnect" and result.returncode in (4, 8):
            return "activation_failed"
        return "requested" if result.returncode == 0 else "rejected"


@dataclass(frozen=True)
class Request:
    action: str
    reason: str
    observation: float
    expires: float


class Ledger:
    maintenance_state = None
    def __init__(self, path, boot_id, actions, clock=boot_time):
        self.path, self.boot_id, self.actions, self.clock = path, boot_id, actions, clock

    def apply(self, request=None, *, clear_network=None, clear_browser=None, time_valid=False):
        # Dieselbe exklusive Sperre kann auch das Wartungswerkzeug während Updates halten.
        fd = os.open(self.path, os.O_RDWR | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "r+b") as lock:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Keine reguläre Recovery-Datenbank")
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.maintenance_state is not None:
                phase = json.loads(self.maintenance_state.read_text()).get("phase")
                if phase not in ("confirmed", "restored"):
                    return "Wiederherstellung durch Wartung gesperrt"
            uri = self.path.resolve().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=0)) as db:
                db.execute("PRAGMA synchronous=FULL")
                with db:
                    if clear_network is not None:
                        db.execute("UPDATE events SET active=0 WHERE boot=? AND tick<? AND active=1 AND "
                                   "action IN ('reconnect','network_restart','reboot')",
                                   (self.boot_id, clear_network))
                    if clear_browser is not None:
                        db.execute("UPDATE events SET active=0 WHERE boot=? AND tick<? AND active=1 "
                                   "AND action LIKE 'browser_%'", (self.boot_id, clear_browser))
                if request is None:
                    return None
                tick = self.clock()
                if not request.observation <= tick < request.expires:
                    return "Messung abgelaufen"
                row = db.execute("SELECT boot,base,latest FROM timeline WHERE id=1").fetchone()
                if not row or not all(isinstance(v, (int, float)) and math.isfinite(v)
                                      and v >= 0 for v in row[1:]):
                    raise ValueError("Zeitachse beschädigt")
                previous_boot, base, latest = row
                # Nur belegte Laufzeit zählt. Stromlose Zeit kann kein Budget freigeben.
                if previous_boot != self.boot_id:
                    base = latest
                logical = base + tick
                if logical < latest:
                    raise ValueError("Widersprüchliche Bootzeit")
                action = request.action
                active = {name: (stamp, outcome, reason) for name, stamp, outcome, reason in db.execute(
                    "SELECT action,tick,outcome,reason FROM events WHERE boot=? AND active=1 ORDER BY id",
                    (self.boot_id,))}
                if action == "reboot" and "network_restart" not in active:
                    action = "network_restart"
                if action == "network_restart" and "reconnect" not in active:
                    action = "reconnect"
                if action in active and action != "browser_restart":
                    return "Maßnahme für diese Störung verbraucht"
                prerequisite = {"network_restart": "reconnect", "reboot": "network_restart"}.get(action)
                if prerequisite:
                    prior = active.get(prerequisite)
                    allowed = {"requested", "activation_failed"} if prerequisite == "reconnect" else {"requested"}
                    if not prior or prior[1] not in allowed or request.observation <= prior[0]:
                        return "Frische Bestätigung nach milderer Maßnahme fehlt"
                    if action == "reboot" and prior[2] != request.reason:
                        return "Frische Bestätigung derselben lokalen Ursache fehlt"
                if action == "reboot" and not time_valid:
                    return "Systemzeit nicht verifiziert"
                if action in ("reboot", "browser_restart"):
                    window, limit, spacing = (86400, 3, 3600) if action == "reboot" else (600, 2, 30)
                    count, last = db.execute(
                        "SELECT count(*),max(logical) FROM events WHERE action=? AND logical>?",
                        (action, logical - window)).fetchone()
                    if count >= limit or (last is not None and logical - last < spacing):
                        return "Neustartbudget gesperrt"
                with db:
                    # Dieselbe Transaktion reserviert den Neustart und einen Zustellplatz.
                    # CREATE IF NOT EXISTS übernimmt auch Datenbanken älterer Laborstände.
                    db.execute("CREATE TABLE IF NOT EXISTS reboot_notices (id INTEGER PRIMARY KEY)")
                    if action == "reboot" and db.execute("SELECT COUNT(*) FROM reboot_notices").fetchone()[0] >= 16:
                        return "Neustart gesperrt: Zustellung ausstehender Meldungen erforderlich"
                    db.execute("UPDATE timeline SET boot=?,base=?,latest=? WHERE id=1",
                               (self.boot_id, base, logical))
                    event = db.execute("INSERT INTO events(boot,tick,logical,action,reason,outcome,active)"
                                       " VALUES (?,?,?,?,?,'reserved',1)",
                                       (self.boot_id, tick, logical, action, request.reason)).lastrowid
                    if action == "reboot":
                        db.execute("INSERT INTO reboot_notices(id) VALUES (?)", (event,))
                    db.execute("DELETE FROM events WHERE logical<=? AND id<? AND "
                               "id NOT IN (SELECT id FROM reboot_notices) AND "
                               "(boot<>? OR active=0 OR action='browser_restart')",
                               (logical - 86400, event - 100, self.boot_id))
                outcome = self.actions.execute(action)
                with db:
                    db.execute("UPDATE events SET outcome=?,tick=? WHERE id=?",
                               (outcome, self.clock(), event))
                return f"{action}: {outcome}"


class Recovery:
    def __init__(self, settings, ledger, max_age, stable_for):
        self.settings, self.ledger = settings, ledger
        self.max_age, self.stable_for = max_age, stable_for
        self.local_since = self.local_reason = self.local_last = None
        self.net_good = None
        self.cleared_net = self.cleared_browser = False
        self.last_net_sample = self.last_browser_sample = None
        self.browser_fault = None
        self.browser_at = None
        self.last_step = None

    def network(self, checks, now, observed=None):
        local = None
        for key, reason in (("wlan", "not_associated"), ("ip_address", "ipv4_missing"),
                            ("gateway", "gateway_default_route_missing")):
            signal = checks.get(key, {})
            stamp = signal.get("measured_at")
            if (stamp is not None and 0 <= now - stamp < self.max_age and signal.get("confirmed")
                    and signal.get("reason") == reason):
                local = signal
                break
        driver = None
        gateway = checks.get("gateway", {})
        wlan = checks.get("wlan", {})
        if observed is not None and observed == getattr(self, "last_driver_check", None):
            driver = self.last_driver
        elif local or gateway.get("confirmed") or wlan.get("reason") == "wlan_probe_error":
            driver = self.ledger.actions.driver_event(now)
            if type(driver) not in (int, float) or not 0 <= now - driver < self.max_age:
                driver = None
            self.last_driver_check, self.last_driver = observed, driver
        if local is None and driver is not None and observed is not None:
            local = dict(reason="local_transport_failure", measured_at=observed, failure_since=0)
        if local is None:
            self.local_since = self.local_reason = self.local_last = self.last_net_sample = None
            return None
        reason, stamp, since = local["reason"], local["measured_at"], local["failure_since"]
        if since is None or not 0 <= since <= stamp:
            return None
        if self.last_net_sample == (reason, stamp):
            return None
        self.last_net_sample = reason, stamp
        failed = driver is not None or self.ledger.actions.manager_failed()
        proof = reason + ("+brcmfmac_sdio" if driver is not None else "+network_manager_failed") if failed else reason
        if (not failed or proof != self.local_reason or self.local_last is None
                or not 0 < stamp - self.local_last < self.max_age):
            self.local_since = None
        if failed and self.local_since is None:
            self.local_since = stamp
        self.local_reason, self.local_last = proof, stamp
        duration = stamp - max(since, self.local_since) if failed else 0
        if duration >= self.settings.reboot_after:
            action = "reboot"
        elif duration >= self.settings.service_after:
            action = "network_restart"
        elif (duration if reason == "local_transport_failure" else stamp - since) >= self.settings.reconnect_after and (failed or reason == "not_associated"):
            action = "reconnect"
        else:
            return None
        observation = min(stamp, driver) if driver is not None else stamp
        return Request(action, proof, observation, observation + self.max_age)

    def step(self, net, browser, valid, now):
        if self.last_step is not None and now - self.last_step >= self.max_age:
            self.net_good = self.browser_fault = self.browser_at = None
        self.last_step = now
        fresh = net and 0 <= now - net["observed_at"] < self.max_age
        checks = net["checks"] if fresh else {}
        local_up = all(checks.get(key, {}).get("status") == "up"
                       for key in ("wlan", "ip_address", "gateway"))
        if not local_up:
            self.net_good = None
            self.cleared_net = False
        elif self.net_good is None:
            self.net_good = now
        clear_net = self.net_good if (not self.cleared_net and self.net_good is not None
                                      and now - self.net_good >= self.stable_for) else None
        request = self.network(checks, now, net["observed_at"] if fresh else None)
        clear_browser = None
        if not fresh or net["phase"] != "healthy" or browser is None or not 0 <= now-browser[0] < 3:
            self.browser_fault = self.browser_at = None
        elif browser[0] != self.last_browser_sample:
            stamp, fault = browser
            self.last_browser_sample = stamp
            if fault == "healthy":
                if not self.cleared_browser:
                    clear_browser = stamp
            else:
                self.cleared_browser = False
            if fault in ("browser_missing", "browser_stopped", "browser_unresponsive", "renderer_stopped"):
                if self.browser_fault == fault and self.browser_at is not None and stamp-self.browser_at < 3:
                    request = Request("browser_restart", fault, stamp, stamp + 3)
            elif fault in ("clock_stale", "photo_trial_failed") and valid:
                request = Request("browser_restart", fault, stamp, stamp + 3)
            self.browser_fault, self.browser_at = fault, stamp
        if not request and clear_net is None and clear_browser is None:
            return None
        result = self.ledger.apply(request, clear_network=clear_net, clear_browser=clear_browser,
                                   time_valid=valid)
        self.cleared_net |= clear_net is not None
        self.cleared_browser |= clear_browser is not None
        return result


class RecoveryPoll:
    action_names = {"reconnect": "WLAN-Verbindung", "network_restart": "Netzwerkdienst-Neustart",
                    "browser_restart": "Chromium-Neustart",
                    "reboot": "Systemneustart"}
    outcome_names = {"requested": "angefordert", "activation_failed": "Aktivierung gescheitert",
                     "timeout": "Zeitlimit erreicht", "unavailable": "Werkzeug nicht verfügbar",
                     "rejected": "Aufruf abgewiesen"}

    def __init__(self, settings, network):
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        actions = SystemActions(settings, network.interface)
        self.engine = Recovery(settings, Ledger(settings.state_file, boot, actions),
                               network.timing.max_age, network.timing.stable_for)
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.next_at = 0
        self.message = None

    def tick(self, net, browser, valid, now):
        if self.pending is not None and self.pending.done():
            try:
                message = self.pending.result()
            except BlockingIOError:
                message = "Wiederherstellung durch laufende Aktion oder Wartung gesperrt"
            except (OSError, sqlite3.Error, ValueError):
                message = "Wiederherstellung gesperrt: Betriebsdaten nicht verfügbar"
            if message:
                action, _, outcome = message.partition(": ")
                if action in self.action_names:
                    message = f"{self.action_names[action]} – {self.outcome_names[outcome]}"
            if message and message != self.message:
                self.message = message
                print(message, flush=True)
            self.pending = None
        if self.pending is None and now >= self.next_at:
            self.pending = self.pool.submit(self.engine.step, net, browser, valid, now)
            self.next_at = now + 0.5
        return self.message

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)


def hardware_status(root=Path("/sys/class/watchdog")):
    devices = []
    for path in sorted(root.glob("watchdog[0-9]*")):
        item = {"device": path.name}
        for field in ("identity", "state", "nowayout", "timeout", "bootstatus"):
            try:
                item[field] = (path / field).read_text().strip()
            except OSError:
                item[field] = None
        devices.append(item)
    return devices


def main():
    parser = argparse.ArgumentParser(description="Wiederherstellungsdaten und Hardware-Watchdog")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--init", type=Path, metavar="DB")
    group.add_argument("--hardware-status", action="store_true")
    args = parser.parse_args()
    if args.init:
        initialize(args.init)
    else:
        try:
            runtime = subprocess.check_output(
                ["systemctl", "show", "-p", "RuntimeWatchdogUSec", "--value"],
                text=True, timeout=2, stderr=subprocess.DEVNULL,
            ).strip()
        except (OSError, subprocess.SubprocessError):
            runtime = None
        print(json.dumps({"devices": hardware_status(), "systemd_runtime_watchdog": runtime}))


if __name__ == "__main__":
    main()
