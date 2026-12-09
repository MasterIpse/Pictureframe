"""Externe X11-Probe. Gibt ausschließlich kompakte Messwerte aus."""

import argparse
import json
import os
import re
import secrets
import select
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DisplayConfig:
    window_class: str
    photo: list[int]
    digits: list[list[int]]
    glyph_file: Path
    photo_deadline: float
    max_identical_intervals: int = 0
    repair_photo_stall: bool = False
    photo_delta: float = 12
    threshold: int = 170
    dark_digits: bool = False
    clock_overlay: dict | None = None
    fallback_glyph_file: Path | None = None

    @classmethod
    def load(cls, path):
        with path.open("rb") as source:
            values = tomllib.load(source)
        values["glyph_file"] = path.parent / values["glyph_file"]
        if "fallback_glyph_file" in values:
            values["fallback_glyph_file"] = path.parent / values["fallback_glyph_file"]
        config = cls(**values)
        if (type(config.max_identical_intervals) is not int or not 0 <= config.max_identical_intervals <= 20
                or type(config.repair_photo_stall) is not bool):
            raise ValueError("Ungültige Fotofolge")
        if not config.window_class or len(config.digits) not in (4, 6):
            raise ValueError("WM_CLASS und vier oder sechs Ziffernrechtecke erforderlich")
        for box in [config.photo, *config.digits]:
            if (len(box) != 4 or any(type(n) is not int for n in box)
                    or min(box[:2]) < 0 or min(box[2:]) < 8 or max(box) > 8192
                    or box[2] * box[3] > 4_194_304):
                raise ValueError("Ungültiges Pixelrechteck")
        if not 3 <= config.photo_deadline <= 3600 or not 1 <= config.photo_delta <= 255:
            raise ValueError("Ungültiger Fotowechsel-Grenzwert")
        if not 1 <= config.threshold <= 254:
            raise ValueError("Ungültiger Helligkeitsschwellwert")
        style = config.clock_overlay
        if style is not None:
            if (not isinstance(style, dict) or type(style.get("pixels")) is not int
                    or not 8 <= style["pixels"] <= 512 or not isinstance(style.get("font_family"), str)
                    or not all(re.fullmatch(r"#[a-fA-F0-9]{6}", style.get(key, ""))
                               for key in ("foreground", "background"))
                    or len({tuple(box[1:]) for box in config.digits}) != 1
                    or any(a[0]+a[2] > b[0] for a, b in zip(config.digits, config.digits[1:]))):
                raise ValueError("Ungültiger Stil oder uneinheitliche Ziffernfelder")
        return config

    def glyphs(self, *, fallback=False):
        path = self.fallback_glyph_file if fallback else self.glyph_file
        if path is None:
            raise ValueError("Kalibrierdatei fehlt")
        values = json.loads(path.read_text())
        if set(values) != set("0123456789") or any(
            not isinstance(mask, str) or len(mask) != 96 or set(mask) - {"0", "1"}
            or len(set(mask)) < 2 for mask in values.values()
        ) or any(recognize(mask, values) != digit for digit, mask in values.items()):
            raise ValueError("Zehn unterscheidbare Ziffernmasken erforderlich")
        return values


def process_state(pid):
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return "browser_missing"
    state = stat.rsplit(")", 1)[1].split()[0]
    if state in ("T", "t"):
        return "browser_stopped"
    if state in ("Z", "X", "x"):
        return "browser_missing"
    return "ready"


def renderers_stopped(pid, proc=Path("/proc")):
    # Nur Nachfahren des durch das X-Fenster identifizierten Browsers zählen.
    children = {}
    states = {}
    for task in proc.glob("[0-9]*"):
        try:
            fields = (task / "stat").read_text().rsplit(")", 1)[1].split()
            child = int(task.name)
            children.setdefault(int(fields[1]), []).append(child)
            states[child] = fields[0]
        except (OSError, ValueError, IndexError):
            continue
    pending, family = [pid], set()
    renderers = []
    while pending:
        parent = pending.pop()
        if parent in family:
            continue
        family.add(parent)
        pending.extend(children.get(parent, ()))
        if parent == pid:
            continue
        try:
            with (proc / str(parent) / "cmdline").open("rb") as stream:
                args = stream.read(16384).replace(b"\0", b" ").split()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        if b"--type=renderer" in args:
            renderers.append(states[parent])
    return bool(renderers) and all(state in ("T", "t") for state in renderers)


def recognize(mask, glyphs):
    ranked = sorted((sum(a != b for a, b in zip(mask, template, strict=True)), digit)
                    for digit, template in glyphs.items())
    if ranked[0][0] > 14 or ranked[1][0] - ranked[0][0] < 4:
        return "?"
    return ranked[0][1]


class X11Probe:
    def __init__(self):
        from Xlib import X, Xatom, display, protocol

        self.X, self.Xatom, self.protocol = X, Xatom, protocol
        self.connection = display.Display()
        self.screen = self.connection.screen()
        self.root = self.screen.root

    def windows(self, window_class):
        prop = self.root.get_full_property(self.connection.intern_atom("_NET_CLIENT_LIST"),
                                           self.Xatom.WINDOW)
        windows = (self.connection.create_resource_object("window", xid) for xid in prop.value
                   ) if prop is not None else self.root.query_tree().children
        return [window for window in windows if window_class in (window.get_wm_class() or ())]

    def browser(self, window_class):
        windows = self.windows(window_class)
        if len(windows) != 1:
            return "browser_missing" if not windows else "browser_ambiguous"
        window = windows[0]
        pid = window.get_full_property(self.connection.intern_atom("_NET_WM_PID"),
                                       self.Xatom.CARDINAL)
        if pid is None or len(pid.value) != 1 or pid.value[0] <= 0:
            return "browser_unverified"
        state = process_state(pid.value[0])
        if state != "ready":
            return state
        ping = self.connection.intern_atom("_NET_WM_PING")
        protocols = self.connection.intern_atom("WM_PROTOCOLS")
        if ping not in (window.get_wm_protocols() or ()):
            return "browser_unverified"
        self.root.change_attributes(event_mask=self.X.SubstructureNotifyMask)
        token = secrets.randbits(32)
        payload = [ping, token, window.id, 0, 0]
        window.send_event(self.protocol.event.ClientMessage(
            window=window, client_type=protocols, data=(32, payload)))
        self.connection.flush()
        deadline = time.monotonic() + 0.65
        while (remaining := deadline - time.monotonic()) > 0:
            if not self.connection.pending_events():
                select.select([self.connection], [], [], remaining)
                if not self.connection.pending_events():
                    continue
            event = self.connection.next_event()
            if (event.type == self.X.ClientMessage and event.client_type == protocols
                    and list(event.data[1]) == payload):
                return "ready"
        return "browser_unresponsive"

    def sample(self, box, columns, rows):
        x, y, width, height = box
        if x + width > self.screen.width_in_pixels or y + height > self.screen.height_in_pixels:
            raise ValueError("Messbereich liegt außerhalb des Bildschirms")
        little = self.connection.display.info.image_byte_order == self.X.LSBFirst
        colors = []
        def capture(top, count):
            region = self.root.get_image(x, top, width, count, self.X.ZPixmap, 0xFFFFFF)
            if region.depth != 24 or len(region.data) != width * count * 4:
                raise ValueError("X11-Aufnahme benötigt 24-Bit-TrueColor")
            return region.data

        # Kleine Ziffern in einem Request lesen, große Fotos in den tatsächlichen Messzeilen.
        entire = capture(y, height) if width * height <= 16384 else None
        for row in range(rows):
            line = (2 * row + 1) * height // (2 * rows)
            data = entire if entire is not None else capture(y + line, 1)
            start = width * line if entire is not None else 0
            for col in range(columns):
                index = 4 * (start + (2 * col + 1) * width // (2 * columns))
                pixel = data[index:index + 4]
                colors.extend(pixel[:3] if little else pixel[1:])
        return colors

    def masks(self, config):
        return self.digit_masks(config.digits, config.threshold, config.dark_digits)

    def digit_masks(self, boxes, threshold=170, dark=False):
        masks = []
        for box in boxes:
            pixels = self.sample(box, 8, 12)
            masks.append("".join(
                "1" if (sum(pixels[index:index + 3]) >= 3 * threshold)
                != dark else "0" for index in range(0, len(pixels), 3)
            ))
        return masks


def main(argv=None):
    parser = argparse.ArgumentParser(description="Lesende X11-Probe für Pictureframe")
    parser.add_argument("--config", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    parser.add_argument("--check-renderers", action="store_true")
    modes.add_argument("--browser-only", action="store_true")
    modes.add_argument("--fallback-boxes", help="Sechs sichtbare Ziffernrechtecke der Ersatzanzeige")
    modes.add_argument("--learn", help="Aktuell sichtbare Uhrziffern ohne Trennzeichen")
    args = parser.parse_args(argv)
    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        parser.error("Die Ausgaberücklesung benötigt eine X11-Sitzung")
    config = DisplayConfig.load(args.config)
    probe = X11Probe()
    if args.fallback_boxes:
        boxes = json.loads(args.fallback_boxes)
        if len(boxes) != 6 or any(len(b) != 4 or any(type(n) is not int for n in b)
                                   or min(b[:2]) < 0 or not 1 <= min(b[2:]) <= max(b[2:]) <= 1024 for b in boxes):
            parser.error("Ungültige Ersatzuhrausschnitte")
        glyphs = config.glyphs(fallback=True)
        start = time.time()
        digits = "".join(recognize(mask, glyphs) for mask in probe.digit_masks(boxes))
        print(json.dumps({"clock": digits, "clock_from": start, "clock_to": time.time()}))
        return
    if args.learn is not None:
        if len(args.learn) != len(config.digits) or set(args.learn) - set("0123456789"):
            parser.error("Ziffern müssen zu allen konfigurierten Rechtecken passen")
        # Nur die normalisierten Ziffernmasken ausgeben. Keine Bilddateien speichern.
        print(json.dumps(dict(zip(args.learn, probe.masks(config), strict=True))))
        return
    report = {"browser": probe.browser(config.window_class)}
    if args.check_renderers and report["browser"] == "ready":
        windows = probe.windows(config.window_class)
        if len(windows) == 1:
            pid = windows[0].get_full_property(probe.connection.intern_atom("_NET_WM_PID"), probe.Xatom.CARDINAL)
            if pid and renderers_stopped(pid.value[0]):
                report["browser"] = "renderer_stopped"
    if report["browser"] == "ready" and not args.browser_only:
        report["photo"] = probe.sample(config.photo, 16, 12)
        glyphs = config.glyphs()
        report["clock_from"] = time.time()
        masks = probe.masks(config)
        report["clock_to"] = time.time()
        report["clock"] = "".join(recognize(mask, glyphs) for mask in masks)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
