"""Lokale Vollbildanzeige für die bestehende Desktop-Sitzung."""

import argparse
import json
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from .display_monitor import MESSAGES, DisplayMonitor, DisplayPoll
from .display_probe import DisplayConfig
from .clock_overlay import ClockOverlay
from . import mqtt_status, time_anchor
from .supervision import NetworkFeed, ServiceHeartbeat
from .network_config import NetworkConfig
from .network_watchdog import boot_time
from .recovery import RecoveryPoll, Settings

SYNC_MARKER = Path("/run/systemd/timesync/synchronized")
CAUSES = {
    "wlan": "WLAN-Verbindung unterbrochen",
    "ip_address": "IPv4-Adresse fehlt",
    "gateway": "Gateway nicht erreichbar",
    "dns": "Namensauflösung gestört",
    "internet": "Internetverbindung unterbrochen",
    "home_assistant": "Home Assistant nicht erreichbar",
}


class ClockValidity:
    def __init__(self, initial_error, drift_ppm, max_age=3600, max_error=2, cache=None, boot_id=None):
        self.max_age, self.max_error = max_age, max_error
        self.cache, self.boot_id = cache, boot_id
        self.initial_error = initial_error
        self.drift_ppm = drift_ppm
        self.initialized = False
        self.seen = None
        self.previous = None
        self.anchor = None

    def valid(self, utc, boot, marker):
        previous = self.previous
        self.previous = (utc, boot)
        if not self.initialized:
            self.initialized = True
            self.seen = marker
            if self.cache is not None:
                self.anchor = time_anchor.restore(self.cache, self.boot_id, marker, utc, boot)
            if self.anchor is None:
                return False
        changed = marker is not None and marker != self.seen
        if changed:
            self.seen = marker
        if previous is not None:
            utc_delta, boot_delta = utc - previous[0], boot - previous[1]
            if utc_delta < 0 or boot_delta < 0 or abs(utc_delta - boot_delta) >= 2:
                self.anchor = None
                return False
        if marker is None or self.initial_error is None or self.drift_ppm is None:
            self.anchor = None
            return False
        if changed and 0 <= utc - marker <= 2:
            self.anchor = (marker, boot - (utc - marker))
        if self.anchor is None:
            return False
        anchor_utc, anchor_boot = self.anchor
        age = boot - anchor_boot
        deviation = abs(utc - anchor_utc - age)
        if deviation >= 2:
            self.anchor = None
            return False
        if 0 <= age < self.max_age and self.initial_error + age * self.drift_ppm / 1e6 + deviation < self.max_error:
            return True
        self.anchor = None
        return False


def synchronization_stamp():
    try:
        return SYNC_MARKER.stat().st_mtime
    except OSError:
        return None


def display_state(snapshot, now, max_age, visible):
    if snapshot is None or not 0 <= now - snapshot["observed_at"] < max_age:
        return True, "Netzwerkstatus nicht verfügbar", "Warte auf den Netzwerk-Watchdog"
    phase = snapshot["phase"]
    if phase == "healthy" and not snapshot["offline_requested"]:
        return False, "", ""
    causes = " · ".join(CAUSES[code] for code in CAUSES if code in snapshot["causes"])
    if phase == "recovering":
        return visible, "Verbindungen wieder erreichbar", "Stabilität wird geprüft"
    if phase == "unknown":
        return True, "Netzwerkstatus unklar", "Warte auf eindeutige Prüfergebnisse"
    return (visible or snapshot["offline_requested"], causes or "Verbindungsstörung",
            "Verbindungen werden erneut geprüft")


class OfflineWindow:
    def __init__(self, root, tk):
        self.root = root
        self.visible = False
        self.labels = []
        self.content = None
        self.box_layout = None
        root.withdraw()
        root.configure(background="#101720", cursor="none")
        root.geometry(f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0")
        root.attributes("-fullscreen", True)
        root.attributes("-topmost", True)
        layout = tk.Frame(root, background="#101720")
        layout.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.94)
        for color in ("#ffffff", "#dce6f0", "#ffcb81", "#dce6f0"):
            label = tk.Label(layout, foreground=color, background="#101720", justify="center")
            label.pack(fill="x")
            self.labels.append(label)
        root.bind("<Configure>", self.resize)
        self.size = None
        self.resize()

    def resize(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        width, height = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        if self.visible and event is not None and event.width > 200 and event.height > 150:
            width, height = event.width, event.height
        if self.size == (width, height):
            return
        self.size = (width, height)
        unit = min(width / 800, height / 480)
        for index, (label, size) in enumerate(zip(self.labels, (114, 30, 25, 21), strict=True)):
            label.configure(font=("DejaVu Sans", -max(10, int(unit * size)), "bold"),
                            wraplength=int(width * 0.88), pady=int(unit * (12 if index == 2 else 4)))

    def render(self, visible, clock, date, cause, recovery):
        if visible:
            content = (clock or "––:––:––", date or "Systemzeit nicht verifiziert", cause, recovery)
            if content != self.content:
                for label, message in zip(self.labels, content, strict=True):
                    label.configure(text=message)
                self.content = content
            if not self.visible:
                self.visible = True
                self.root.deiconify()
                self.root.lift()
        elif self.visible:
            self.root.withdraw()
            self.visible = False

    def digit_boxes(self):
        from tkinter.font import Font
        label = self.labels[0]
        layout = (label.winfo_rootx(), label.winfo_rooty(), label.winfo_width(),
                  label.winfo_height(), label.cget("font"))
        if self.box_layout == layout:
            return self.boxes
        text = "00:00:00"  # Tabellarische Ziffern, alle Positionen werden bei der Kalibrierung geprüft.
        font = Font(root=label, font=layout[-1])
        left = label.winfo_rootx() + (label.winfo_width() - font.measure(text)) // 2
        height = font.metrics("linespace")
        top = label.winfo_rooty() + (label.winfo_height() - height) // 2
        self.box_layout = layout
        self.boxes = [[left + font.measure(text[:i]), top, font.measure(text[i]), height]
                      for i in (0, 1, 3, 4, 6, 7)]
        return self.boxes


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lokale Pictureframe-Ersatzanzeige")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--display-monitor", type=Path, help="TOML zur Überwachung des Kiosks")
    parser.add_argument("--recovery", type=Path, help="Automatische Maßnahmen mit dieser TOML aktivieren")
    parser.add_argument("--mqtt", type=Path, help="MQTT-Diagnose mit dieser TOML aktivieren")
    parser.add_argument("--check-config", action="store_true")
    parser.add_argument("--status-file", type=Path)
    parser.add_argument("--maintenance-state", type=Path)
    parser.add_argument("--initial-error", type=float, help="Obergrenze in Sekunden nach Abgleich")
    parser.add_argument("--drift-ppm", type=float, help="Gemessene konservative Driftobergrenze")
    parser.add_argument("--clock-max-age", type=int, default=3600)
    parser.add_argument("--clock-max-error", type=float, default=2)
    args = parser.parse_args(argv)
    if not 1 <= args.clock_max_age <= 86400 or not 0 < args.clock_max_error <= 30:
        parser.error("Zeitgrenzen außerhalb des Messbereichs")
    values = (args.initial_error, args.drift_ppm)
    if any(value is not None for value in values):
        if not all(value is not None and math.isfinite(value) and value >= 0 for value in values):
            parser.error("Zeitfehler und Drift als endliche, nichtnegative Werte gemeinsam angeben")
        if args.initial_error >= 2 or args.drift_ppm == 0:
            parser.error("Zeitfehler muss unter 2 s und Drift größer als 0 sein")
    try:
        config = NetworkConfig.load(args.config)
        recovery_settings = Settings.load(args.recovery) if args.recovery else None
        mqtt_settings = mqtt_status.Settings.load(args.mqtt) if args.mqtt else None
        display_config = DisplayConfig.load(args.display_monitor) if args.display_monitor else None
        if display_config:
            display_config.glyphs()
            if display_config.fallback_glyph_file or args.check_config:
                display_config.glyphs(fallback=True)
        import tkinter as tk
        if args.check_config:
            if display_config:
                import Xlib
                if display_config.clock_overlay is None:
                    parser.error("Freigabeprofil benötigt die kalibrierte lokale Kioskuhr")
            if mqtt_settings:
                import paho.mqtt.client
            return 0
    except (OSError, ValueError, ImportError, KeyError, TypeError):
        parser.error("Lesbare Konfiguration, gegebenenfalls Ziffernmasken und Python-Tk erforderlich")
    try:
        root = tk.Tk()
    except tk.TclError:
        parser.error("Keine nutzbare grafische Sitzung gefunden")
    window = OfflineWindow(root, tk)
    overlay = ClockOverlay(root, tk, display_config) if display_config and display_config.clock_overlay else None
    publisher = None
    if mqtt_settings:
        try:
            import paho.mqtt.client as mqtt
            publisher = mqtt_status.Publisher(
                mqtt_settings, recovery_settings.state_file if recovery_settings else None, mqtt, config.interface,
            )
        except (ImportError, OSError, ValueError, AttributeError) as error:
            print(f"MQTT konnte nicht gestartet werden ({type(error).__name__})", flush=True)
    validity = ClockValidity(*values, args.clock_max_age, args.clock_max_error,
                             time_anchor.ANCHOR, time_anchor.BOOT.read_text().strip())
    heartbeat = ServiceHeartbeat(os.environ.pop("NOTIFY_SOCKET", None))
    feed = NetworkFeed([sys.executable, "-m", "pictureframe.network_watchdog", "--config",
                        str(args.config), "--heartbeat"], config.timing.max_age)
    display_poll = None
    if display_config:
        display_poll = DisplayPoll(args.display_monitor, DisplayMonitor(
            display_config.photo_deadline * (1 + display_config.max_identical_intervals),
            display_config.photo_delta, config.timing.stable_for, display_config.repair_photo_stall,
        ))
    network_visible = False
    repair = RecoveryPoll(recovery_settings, config) if recovery_settings else None
    if repair:
        repair.engine.ledger.maintenance_state = args.maintenance_state
    fallback_seen = False
    next_report = 0
    last_transition = None
    if args.status_file:
        commit = (Path(__file__).resolve().parents[2] / "COMMIT").read_text().strip()
        boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def update():
        nonlocal overlay
        nonlocal network_visible, fallback_seen, next_report, last_transition
        utc, boot = time.time(), boot_time()
        valid = validity.valid(utc, boot, synchronization_stamp())
        snapshot = feed.latest
        network_visible, cause, recovery = display_state(
            snapshot, boot, config.timing.max_age, network_visible,
        )
        visible = network_visible
        if display_poll:
            display_poll.tick(boot, network_visible, valid)
            monitor = display_poll.monitor
            if not visible and monitor.mode == "covered":
                visible = True
                cause = MESSAGES[monitor.fault]
                recovery = "Warte auf einen stabilen und prüfbaren Kiosk"
        if display_poll and overlay:
            overlay = overlay.repair(display_poll.monitor.recovery_sample)
        if repair:
            sample = display_poll.monitor.recovery_sample if display_poll else None
            if overlay and sample and sample[1] == "clock_stale":
                sample = (sample[0], "native_clock_stale")
            message = repair.tick(snapshot, sample, valid, boot)
            if visible and message:
                recovery = f"{recovery} · {message}"
        if not valid and not visible:
            visible, cause, recovery = True, "Systemzeit nicht verifiziert", "Warte auf Zeitabgleich"
        fallback_proven = True
        if display_poll and display_config.fallback_glyph_file:
            boxes = (window.digit_boxes() if visible and valid and window.visible and window.content
                     and window.content[0][0].isdigit() and root.winfo_viewable() else None)
            fallback_proven = display_poll.fallback(boot, visible and valid, boxes)
            if not fallback_proven:
                recovery = "Ersatzuhr nicht bestätigt · Sichtprüfung erforderlich"
        trial = bool(display_poll and display_poll.fallback_trial)
        if trial:
            recovery = "Ersatzuhr wird sichtbar geprüft"
        if publisher:
            fresh = snapshot and 0 <= boot - snapshot["observed_at"] < config.timing.max_age
            fault = ("fallback_clock_unverified" if not fallback_proven or trial else
                     monitor.fault if display_poll and not network_visible else None)
            publisher.sample(boot, snapshot if fresh else None, visible, fault, valid)
        local = datetime.fromtimestamp(utc) if valid else None
        window.render(visible, local.strftime("%H:%M:%S") if local and fallback_proven else None,
                      local.strftime("%d.%m.%Y") if local and fallback_proven else None, cause, recovery)
        if overlay:
            pattern = "%H%M" if len(display_config.digits) == 4 else "%H%M%S"
            overlay.render(local.strftime(pattern) if local and not visible else None)
        if args.status_file:
            transition = (visible, cause, valid, snapshot["phase"] if snapshot else "unknown", fallback_proven, trial)
            if transition != last_transition:
                print(json.dumps({"ersatzanzeige": visible, "ursache": cause, "zeit_gueltig": valid,
                                  "netzphase": transition[3], "schutzflaeche": not fallback_proven},
                                 ensure_ascii=False), flush=True)
                next_report = 0
                last_transition = transition
        if args.status_file and boot >= next_report:
            next_report = boot + 1
            fallback_seen |= visible and bool(root.winfo_viewable())
            sample = monitor.recovery_sample if display_poll else None
            state = {"pid": os.getpid(), "commit": commit, "boot": boot_id, "tick": boot,
                     "time_valid": valid, "fallback_seen": fallback_seen, "guard_required": not fallback_proven,
                     "trial_until": display_poll.trial_until if trial else None,
                     "photo_at": monitor.last_photo_change if display_poll else None,
                     "display": sample[1] if sample and not visible and 0 <= boot-sample[0] < 3 else "covered",
                     "network": snapshot["phase"] if snapshot and 0 <= boot-snapshot["observed_at"] < config.timing.max_age else "unknown",
                     "network_tick": snapshot["observed_at"] if snapshot else 0,
                     "causes": snapshot["causes"] if snapshot else [], "recovery": repair.message if repair else None}
            tmp = args.status_file.with_suffix(".tmp")
            try:
                tmp.write_text(json.dumps(state))
                tmp.replace(args.status_file)
            except OSError:
                pass  # Fehlende oder alte Messwerte lassen die externe Prüfung ablaufen.
        root.after_idle(heartbeat.rendered)
        root.after(250, update)

    if not args.status_file:
        root.bind("<Escape>", lambda _: root.destroy())
    try:
        update()
        root.mainloop()
    finally:
        if publisher:
            publisher.close()
        if repair:
            repair.close()
        if display_poll:
            display_poll.close()
        feed.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
