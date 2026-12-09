"""Bootgebundener, vom Anzeigekonto nur lesbarer timesyncd-Beleg."""
import json
from pathlib import Path
import time

ANCHOR = Path("/run/pictureframe-clock/anchor.json")
BOOT = Path("/proc/sys/kernel/random/boot_id")
MARKER = Path("/run/systemd/timesync/synchronized")


def stamp():
    try:
        return MARKER.stat().st_mtime
    except OSError:
        return None


def restore(path, boot_id, marker, utc, boot):
    try:
        with path.open() as stream:
            data = json.loads(stream.read(1024))
        start = data["tick"]
        if (marker is not None and data["boot"] == boot_id and data["marker"] == marker
                and type(start) in (float, int) and 0 <= start <= boot
                and abs((utc-marker) - (boot-start)) < 2):
            return marker, start
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def main():
    boot_id = BOOT.read_text().strip()
    previous = None
    seen = stamp()
    while True:
        marker = stamp()
        boot, utc = time.clock_gettime(time.CLOCK_BOOTTIME), time.time()
        jump = previous and (utc < previous[0] or abs(utc-previous[0] - (boot-previous[1])) >= 2)
        if marker is None or jump:
            ANCHOR.unlink(missing_ok=True)
        elif marker != seen and 0 <= utc-marker <= 2:
            pending = ANCHOR.with_suffix(".tmp")
            pending.write_text(json.dumps(dict(boot=boot_id, marker=marker, tick=boot-(utc-marker))))
            pending.replace(ANCHOR)
        seen = marker
        previous = utc, boot
        time.sleep(0.5)


if __name__ == "__main__":
    main()
