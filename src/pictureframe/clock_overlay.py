"""Ortszeit im kalibrierten Uhrfeld des Kiosks und Kalibrierung der sichtbaren Ziffern."""

import argparse
import json
from pathlib import Path

from .display_probe import DisplayConfig, X11Probe, recognize


class ClockOverlay:
    def __init__(self, root, tk, config):
        self.root, self.tk, self.config = root, tk, config
        self.rebuilt_at = None
        boxes = config.digits
        style = config.clock_overlay
        left = min(x for x, _, _, _ in boxes)
        top = min(y for _, y, _, _ in boxes)
        width = max(x + w for x, _, w, _ in boxes) - left
        height = max(y + h for _, y, _, h in boxes) - top
        self.window = tk.Toplevel(root, takefocus=False)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        self.window.geometry(f"{width}x{height}+{left}+{top}")
        self.canvas = tk.Canvas(self.window, bg=style["background"], highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        text = dict(fill=style["foreground"], font=(style["font_family"], -style["pixels"]))
        self.digits = []
        for i, (x, y, w, h) in enumerate(boxes):
            self.digits.append(self.canvas.create_text(x-left+w/2, y-top+h/2, **text))
            if i in (1, 3) and i + 1 < len(boxes):
                center = (x + w + boxes[i+1][0]) / 2 - left
                self.canvas.create_text(center, y-top+h/2, text=":", **text)
        self.last = None

    def repair(self, evidence):
        if (not evidence or evidence[1] not in ("clock_stale", "clock_unreadable")
                or evidence[0] == self.rebuilt_at):
            return self
        self.window.destroy()
        overlay = ClockOverlay(self.root, self.tk, self.config)
        overlay.rebuilt_at = evidence[0]
        return overlay

    def render(self, digits):
        if self.last == digits:
            return
        if digits is None:
            self.window.withdraw()
        else:
            for item, value in zip(self.digits, digits, strict=True):
                self.canvas.itemconfigure(item, text=value)
            if self.last is None:
                self.window.deiconify()
                self.window.lift()
        self.last = digits


def calibrate(root, overlay, config):
    probe = X11Probe()
    try:
        glyphs = {}
        for digit in "0123456789":
            overlay.render(digit * len(config.digits))
            root.update()
            masks = probe.masks(config)
            if len(set(masks)) != 1 or len(set(masks[0])) != 2:
                raise ValueError("Ziffernfelder, Fensterlage, Kontrast oder Schriftgröße prüfen")
            glyphs[digit] = masks[0]
        if any(recognize(mask, glyphs) != digit for digit, mask in glyphs.items()):
            raise ValueError("Ziffern nicht eindeutig")
        return glyphs
    finally:
        probe.connection.close()


def main():
    import tkinter as tk
    parser = argparse.ArgumentParser(description="Kalibrierlauf am freigegebenen Testdisplay")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--fallback", action="store_true", help="Ersatzanzeige kalibrieren")
    args = parser.parse_args()
    config = DisplayConfig.load(args.config)
    if not config.clock_overlay:
        parser.error("clock_overlay fehlt")
    root = tk.Tk()
    root.withdraw()
    try:
        if args.fallback:
            print(json.dumps(calibrate_fallback(root, tk)))
        else:
            print(json.dumps(calibrate(root, ClockOverlay(root, tk, config), config)))
    finally:
        root.destroy()


def calibrate_fallback(root, tk):
    from .offline_display import OfflineWindow
    screen = OfflineWindow(root, tk)
    probe = X11Probe()
    try:
        glyphs = {}
        for digit in "0123456789":
            screen.render(True, ":".join([digit * 2] * 3), "Kalibrierung", "Test", "Test")
            root.update()
            masks = probe.digit_masks(screen.digit_boxes())
            glyphs[digit] = masks[0]
            if len(set(masks)) != 1:
                raise ValueError("Uneinheitliche Ziffern der Ersatzuhr")
        if any(recognize(mask, glyphs) != digit for digit, mask in glyphs.items()):
            raise ValueError("Ersatzanzeige nicht zuverlässig lesbar")
        return glyphs
    finally:
        probe.connection.close()


if __name__ == "__main__":
    main()
