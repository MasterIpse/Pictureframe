"""MQTT-Diagnose und persistente Benachrichtigungsereignisse."""

import json
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import tomllib
import uuid
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from . import kernel_health
from .network_watchdog import boot_time


CHECKS = ("wlan", "ip_address", "gateway", "dns", "internet", "home_assistant")
INTERVAL = 5
STALE = 25
FIELDS = {
    "cpu_temperature": ("CPU-Temperatur", "°C"), "kernel_status": "Kernelmessung",
    "kernel_fault": "Letzter SDIO-Treiberfehler",
    "phase": "Netzwerkzustand", "display": "Anzeigezustand", "clock": "Zeitgültigkeit",
    "version": "Installierte Version", "sequence": "Überwachungssequenz",
    "last_action": "Letzte Wiederherstellungsmaßnahme",
    "load": ("Systemlast (1 min)", None), "ram": ("Verfügbarer RAM", "MiB"),
    "disk": ("Freier Speicher für Betriebsdaten", "MiB"),
    "throttle": "Raspberry-Pi-Drosselungsstatus",
    "cpu": ("CPU-Auslastung", "%"), "rx_errors": ("WLAN-Empfangsfehler", "Fehler"),
    "tx_errors": ("WLAN-Sendefehler", "Fehler"), "watchdog": "Netzwerküberwachung",
    "dropped": ("Verworfene Benachrichtigungen", "Ereignisse"),
    "pending": ("Ausstehende Benachrichtigungen", "Ereignisse"),
    **{key: label for key, label in zip(
        CHECKS, ("WLAN", "IPv4", "Gateway", "DNS", "Internet", "Home Assistant"), strict=True)},
    **{f"errors_{key}": (f"Störungszähler {key}", "Störungen") for key in (*CHECKS, "display", "clock")},
}


@dataclass(frozen=True)
class Settings:
    device_id: str
    host: str
    state_file: Path
    version_file: Path
    name: str = "Pictureframe"
    port: int = 8883
    tls: bool = True
    username: str | None = None
    password_file: Path | None = None
    ca_file: Path | None = None
    discovery_prefix: str = "homeassistant"
    birth_topic: str = "homeassistant/status"

    @classmethod
    def load(cls, path):
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        for key in ("state_file", "version_file", "password_file", "ca_file"):
            if key in data:
                data[key] = path.parent / data[key]
        options = cls(**data)
        if not re.fullmatch(r"[a-z0-9_-]{1,48}", options.device_id):
            raise ValueError("Ungültige MQTT-Geräte-ID")
        for topic in (options.discovery_prefix, options.birth_topic):
            if not topic or any(char in topic for char in "+#\0") or topic.strip("/") != topic:
                raise ValueError("Ungültiges MQTT-Topic")
        if (type(options.tls) is not bool or type(options.port) is not int
                or not 1 <= options.port <= 65535):
            raise ValueError("Ungültige MQTT-Verbindungsparameter")
        if options.password_file and not (options.username and options.tls):
            raise ValueError("MQTT-Passwort erfordert Benutzername und TLS")
        return options

    @property
    def base(self):
        return f"pictureframe/{self.device_id}"


def discovery(settings, version):
    for key, field in FIELDS.items():
        name, unit = field if isinstance(field, tuple) else (field, None)
        config = {
            "unique_id": f"pictureframe_{settings.device_id}_{key}", "name": name,
            "state_topic": settings.base + "/state",
            "availability_topic": settings.base + "/availability",
            "value_template": "{{ value_json." + key + " }}",
            "entity_category": "diagnostic", "expire_after": STALE,
            "device": {"identifiers": [settings.base], "name": settings.name,
                       "manufacturer": "Pictureframe", "sw_version": version},
        }
        if unit:
            config["unit_of_measurement"] = unit
        if key.startswith("errors_") or key in ("dropped", "rx_errors", "tx_errors"):
            config["state_class"] = "total_increasing"
        elif key in ("load", "ram", "disk", "pending", "cpu"):
            config["state_class"] = "measurement"
        yield f"{settings.discovery_prefix}/sensor/{settings.device_id}/{key}/config", config


class History:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS counters (key TEXT PRIMARY KEY, bad INTEGER, total INTEGER);
            CREATE TABLE IF NOT EXISTS outbox (id TEXT UNIQUE, kind TEXT, payload TEXT);
            CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value INTEGER);
        """)

    def put(self, event_id, kind, **data):
        # Behält 16 Plätze für Neustartmeldungen frei. Verwirft bei Überlauf die älteste
        # gewöhnliche Meldung zuerst. Der Verlustzähler bleibt über Boots erhalten.
        db = self.db
        count, ordinary = db.execute(
            "SELECT count(*), coalesce(sum(kind<>'reboot'),0) FROM outbox").fetchone()
        if count >= 64 or (kind != "reboot" and ordinary >= 48):
            if kind == "reboot" and not ordinary:
                return False
            self.save("dropped", self.get("dropped") + 1)
            if kind != "reboot" and not ordinary:
                return False
            db.execute("DELETE FROM outbox WHERE rowid=(SELECT rowid FROM outbox "
                       "ORDER BY kind='reboot', rowid LIMIT 1)")
        payload = {"id": event_id, "kind": kind, **data}
        db.execute("INSERT INTO outbox VALUES (?,?,?)", (event_id, kind, json.dumps(payload)))
        return True

    def get(self, key):
        row = self.db.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return row[0] if row else 0

    def save(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, value))

    def observe(self, results):
        with self.db:
            for key, bad in results.items():
                if bad is None:
                    continue
                previous, total = self.db.execute(
                    "SELECT bad,total FROM counters WHERE key=?", (key,)).fetchone() or (0, 0)
                if previous != bad:
                    self.db.execute("INSERT OR REPLACE INTO counters VALUES (?,?,?)",
                                    (key, int(bad), total + int(bad)))
        return {f"errors_{key}": total for key, total in self.db.execute("SELECT key,total FROM counters")}

    def ack(self, event_id):
        with self.db:
            self.db.execute("DELETE FROM outbox WHERE id=?", (event_id,))

    def pending(self):
        return self.db.execute("SELECT id,payload FROM outbox ORDER BY kind='reboot' DESC, rowid LIMIT 1").fetchone()


def read_recovery(path, history, device_id):
    if path is None:
        return "deaktiviert"
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
            events = db.execute("SELECT id,boot,action,reason FROM events WHERE action='reboot' "
                                "AND id>? ORDER BY id LIMIT 64", (history.get("reboot_cursor"),)).fetchall()
            last = db.execute("SELECT action,outcome FROM events ORDER BY id DESC LIMIT 1").fetchone()
        with history.db:
            for number, boot, action, reason in events:
                if not history.put(f"{device_id}-{boot}-{number}", action, reason=reason):
                    break
                history.save("reboot_cursor", number)
        # Erst nach dem Commit darf die Reservierung im Recovery-Journal freigegeben werden.
        cursor = history.get("reboot_cursor")
        if cursor:
            uri = path.resolve().as_uri() + "?mode=rw"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db, db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reboot_notices'").fetchone():
                    db.execute("DELETE FROM reboot_notices WHERE id<=?", (cursor,))
        return " / ".join(last) if last else "keine"
    except sqlite3.Error:
        return "unbekannt"


def metrics(path):
    result = dict.fromkeys(("load", "ram", "disk"))
    try:
        result["load"] = float(Path("/proc/loadavg").read_text().split()[0])
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                result["ram"] = int(line.split()[1]) // 1024
                break
        result["disk"] = shutil.disk_usage(path.parent).free // (1024 * 1024)
    except OSError:
        pass
    return result


def cpu_sample(previous, counters):
    ticks = [int(value) for value in counters.split()[1:9]]
    total, idle = sum(ticks), sum(ticks[3:5])
    percent = None
    if previous:
        elapsed, waiting = total - previous[0], idle - previous[1]
        if elapsed > 0 and 0 <= waiting <= elapsed:
            percent = round(100 * (elapsed - waiting) / elapsed, 1)
    return (total, idle), percent


class Publisher:
    def __init__(self, settings, recovery_path, mqtt, interface="wlan0"):
        self.settings = settings
        self.recovery_path = recovery_path
        self.latest = None
        self.stop = threading.Event()
        self.connected = threading.Event()
        self.birth = 0
        self.discovered_birth = None
        self.acks = deque(maxlen=64)
        self.last_sent = None
        self.availability = None
        self.availability_birth = None
        self.throttle = None
        self.next_hardware = 0
        self.cpu_ticks = None
        self.interface = interface
        self.base = settings.base
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.base.replace("/", "-"))
        self.client.max_queued_messages_set(64)
        self.client.reconnect_delay_set(1, 30)
        self.client.will_set(self.base + "/availability", "offline", qos=1, retain=True)
        if settings.tls:
            self.client.tls_set(ca_certs=str(settings.ca_file) if settings.ca_file else None)
        if settings.username:
            password = settings.password_file.read_text().rstrip("\r\n") if settings.password_file else None
            self.client.username_pw_set(settings.username, password)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = lambda *_: self.connected.clear()
        self.client.on_message = self.on_message
        self.thread = threading.Thread(target=self.run, name="mqtt-status", daemon=True)
        self.thread.start()

    def on_connect(self, client, userdata, flags, reason, properties):
        if not reason.is_failure:
            client.subscribe([(self.settings.birth_topic, 1), (self.base + "/ack", 1)])
            self.birth = boot_time()
            self.connected.set()

    def on_message(self, client, userdata, message):
        if message.topic == self.settings.birth_topic and message.payload == b"online":
            self.birth = boot_time()
        elif message.topic == self.base + "/ack" and not message.retain and len(message.payload) <= 128:
            self.acks.append(message.payload.decode("ascii", errors="replace"))

    def sample(self, now, checks, visible, fault, time_valid):
        # Ein Platz für den neuesten Zustand, ohne Netzwerk- oder Disk-I/O im GUI-Thread.
        self.latest = now, checks, visible, fault, time_valid

    def publish(self, topic, value, *, qos=0, retain=False):
        return self.client.publish(topic, json.dumps(value, ensure_ascii=False)
                                   if not isinstance(value, str) else value, qos=qos, retain=retain)

    def run(self):
        client = self.client
        client.connect_async(self.settings.host, self.settings.port, keepalive=15)
        client.loop_start()
        history = None
        try:
            while not self.stop.is_set():
                try:
                    if history is None:
                        history = History(self.settings.state_file)
                    self.cycle(history)
                except (OSError, sqlite3.Error) as error:
                    if not getattr(self, "storage_failed", False):
                        print(f"MQTT-Diagnose gestört ({type(error).__name__})", flush=True)
                    self.storage_failed = True
                    if self.connected.is_set():
                        self.publish(self.base + "/availability", "offline", qos=1, retain=True)
                        self.availability = "offline"
                else:
                    self.storage_failed = False
                self.stop.wait(INTERVAL)
        finally:
            if history:
                history.db.close()
            if self.connected.is_set():
                info = self.publish(self.base + "/availability", "offline", qos=1, retain=True)
                try:
                    info.wait_for_publish(timeout=1)
                except (RuntimeError, ValueError):
                    pass
            client.disconnect()
            client.loop_stop()

    def cycle(self, history):
        now = boot_time()
        while self.acks:
            ack = self.acks.popleft()
            if self.last_sent and ack == self.last_sent[0]:
                history.ack(ack)
        action = read_recovery(self.recovery_path, history, self.settings.device_id)
        state = self.collect(history, now, action)
        if not self.connected.is_set():
            return
        birth = self.birth
        if state is not None and state["sequence"] <= int(birth * 1000):
            state = None
        refresh = self.discovered_birth != birth
        if refresh and state is not None:
            for topic, config in discovery(self.settings, state["version"]):
                if self.publish(topic, config, qos=1, retain=True).rc != 0:
                    break
            else:
                self.discovered_birth = birth
        availability = "online" if state else "offline"
        if self.availability_birth != birth or availability != self.availability:
            if self.publish(self.base + "/availability", availability, qos=1, retain=True).rc == 0:
                self.availability = availability
                self.availability_birth = birth
        if state is not None:
            self.publish(self.base + "/state", state)
        event = history.pending()
        if event and (self.last_sent is None or event[0] != self.last_sent[0]
                      or now - self.last_sent[1] >= 15):
            info = self.publish(self.base + "/event", event[1], qos=1)
            if info.rc == 0:
                self.last_sent = event[0], now

    def collect(self, history, now, action):
        sample = self.latest
        if sample is None or not 0 <= now - sample[0] < STALE:
            self.incident = None
            return None
        stamp, network, visible, fault, valid = sample
        checks = network["checks"] if network else {}
        causes = [key for key, data in checks.items() if key in CHECKS and data["confirmed"]]
        errors = {key: (True if key in causes else False if checks.get(key, {}).get("status") == "up"
                        else None) for key in CHECKS}
        errors.update(display=True if fault else False if visible is False else None, clock=not valid)
        counters = history.observe(errors)
        # Begrenzt auf genau eine Meldung je zusammenhängender Störung.
        incident = getattr(self, "incident", None)
        phase = network["phase"] if network else "unbekannt"
        if causes or fault or not valid or network is None:
            if incident is None:
                self.incident = (stamp, False)
            elif not incident[1] and stamp - incident[0] >= 300 and not history.get("incident_sent"):
                with history.db:
                    history.put(f"{self.settings.device_id}-{uuid.uuid4()}", "prolonged_fault",
                                causes=causes if network else ["watchdog_unavailable"],
                                display=fault, time_valid=valid, reported_at=int(time.time()) if valid else None)
                    history.save("incident_sent", 1)
                self.incident = (incident[0], True)
        elif phase == "healthy":
            self.incident = None
            if history.get("incident_sent"):
                with history.db:
                    history.save("incident_sent", 0)
        else:
            self.incident = None
        if now >= self.next_hardware:
            self.next_hardware = now + 60
            try:
                raw = subprocess.check_output(["vcgencmd", "get_throttled"], text=True,
                                              timeout=1, stderr=subprocess.DEVNULL).strip()
                self.throttle = (raw.removeprefix("throttled=")
                                 if re.fullmatch(r"throttled=0x[0-9a-f]+", raw) else None)
            except (OSError, subprocess.SubprocessError):
                self.throttle = None
        try:
            with self.settings.version_file.open() as stream:
                version = stream.read(128).strip() or "unbekannt"
        except OSError:
            version = "unbekannt"
        driver = kernel_health.sample(self.interface, now)
        hardware = {"cpu": None, "cpu_temperature": kernel_health.temperature(),
                    "kernel_status": driver["status"], "kernel_fault": driver["kind"]}
        try:
            with Path("/proc/stat").open() as stream:
                self.cpu_ticks, hardware["cpu"] = cpu_sample(self.cpu_ticks, stream.readline())
        except (OSError, ValueError):
            self.cpu_ticks = None
        for key in ("rx_errors", "tx_errors"):
            try:
                hardware[key] = int((Path("/sys/class/net") / self.interface / "statistics" / key).read_text())
            except (OSError, ValueError):
                hardware[key] = None
        return {"phase": phase, "display": fault or ("Ersatzanzeige" if visible else "Kiosk"),
                "clock": "gültig" if valid else "ungeprüft", "version": version,
                "sequence": int(stamp * 1000), "last_action": action,
                "throttle": self.throttle, **hardware, "watchdog": "aktuell" if network else "ausgefallen",
                "dropped": history.get("dropped"),
                "pending": history.db.execute("SELECT count(*) FROM outbox").fetchone()[0],
                **{key: checks.get(key, {}).get("reason", "unbekannt") for key in CHECKS},
                **{f"errors_{key}": 0 for key in (*CHECKS, "display", "clock")}, **counters,
                **metrics(self.settings.state_file)}

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)
