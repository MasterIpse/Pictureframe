#!/usr/bin/python3 -I
"""Vorhandenen einfachen Pi-Kioskstarter in Sitzung und Browser aufteilen."""
import argparse
from pathlib import Path
import re
import tempfile


def split(script):
    lines = script.splitlines(keepends=True)
    wm = [i for i, line in enumerate(lines) if re.fullmatch(r"\s*openbox-session\s*&\s*", line)]
    browser = [i for i, line in enumerate(lines) if re.match(r"^\s*exec\s+(?:/usr/bin/)?chromium(?:-browser)?\s", line)]
    if len(wm) != 1 or len(browser) != 1 or wm[0] >= browser[0]:
        raise ValueError("Kioskstarter vor manueller Übernahme prüfen")
    if any(not re.match(r"^\s*(?:$|#|xset\s|unclutter\s)", line) for line in lines[:wm[0]]):
        raise ValueError("Zusätzliche Sitzungskommandos erfordern manuelle Übernahme")
    if any(not re.fullmatch(r"\s*(?:#.*|sleep\s+\d+)?\s*", line) for line in lines[wm[0]+1:browser[0]]):
        raise ValueError("Zusätzlicher Startbefehl nach Openbox")
    return {"session-init": "#!/bin/sh\nset -eu\n"+"".join(lines[:wm[0]]),
            "start-chromium": "#!/bin/sh\nset -eu\n"+"".join(lines[wm[0]+1:])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    scripts = split(args.source.read_text())
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.destination.parent) as tmp:
        stage = Path(tmp)/"session"
        stage.mkdir(mode=0o700)
        for name, content in scripts.items():
            path = stage/name
            path.write_text(content)
            path.chmod(0o700)
        if args.destination.exists():
            parser.error("Ziel existiert bereits")
        stage.rename(args.destination)


if __name__ == "__main__":
    main()
