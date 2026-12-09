"""Datensparsame Treibermessung. Nur der separate Leser benötigt Journalzugriff."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

REPORT = Path("/run/pictureframe-kernel/status.json")
BOOT = Path("/proc/sys/kernel/random/boot_id")
FAULT = re.compile(r"(error|fail|timeout|timed out|err -\d+|errno|(-84|-110|-5)\b)", re.I)


def classify(message, host):
    line = message.lower()
    if not FAULT.search(line):
        return None
    if "brcmf" in line and any(k in line for k in ("sdio", "sdiod", "backplane", "cmd53", "brcmf_sdiobus")):
        return "brcmfmac_sdio"
    if re.search(rf"\b{re.escape(host)}:", line) and ("cmd53" in line or "sdio" in line):
        return "sdio_transport"
    return None


def measure(interface, previous, sysfs=Path("/sys")):
    now = time.clock_gettime(time.CLOCK_BOOTTIME)
    data = dict(boot=BOOT.read_text().strip(), interface=interface, tick=now, event=None,
                kind=None, status="unavailable")
    device = sysfs / "class/net" / interface / "device"
    try:
        # Unadressierte brcmfmac-Zeilen nur bei eindeutiger SDIO-Zuordnung verwenden.
        driver = sysfs / "bus/sdio/drivers/brcmfmac"
        cards = {entry.name.rsplit(":", 1)[0] for entry in driver.glob("mmc*:*:*")}
        if device.exists():
            if (device / "driver").resolve(strict=True) != driver.resolve(strict=True):
                return data
            card = device.resolve(strict=True).name.rsplit(":", 1)[0]
            if cards != {card}:
                return data
        elif previous and previous.get("boot") == data["boot"] and not cards:
            card = previous.get("card", "")
        else:
            return data
        if not re.fullmatch(r"mmc\d+:\w+", card):
            return data
        data["card"] = card
        proc = subprocess.run(["journalctl", "-k", "-b", "--no-pager", "-n", "128",
                               "-o", "json", "--output-fields=MESSAGE"], timeout=2, capture_output=True)
        if proc.returncode or not proc.stdout.strip():
            data["status"] = "journal_unreadable"
            return data
        delta = time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()
        if abs(delta) > 1:
            return data  # Kernelstempel vor/nach Suspend nicht sicher vergleichbar.
        if previous and previous["boot"] == data["boot"]:
            data.update(event=previous["event"], kind=previous["kind"])
        for line in proc.stdout.splitlines():
            row = json.loads(line)
            if row.get("_BOOT_ID") != data["boot"].replace("-", "") or not isinstance(row.get("MESSAGE"), str):
                continue
            kind = classify(row["MESSAGE"], card.split(":")[0])
            if kind:
                event = int(row["__MONOTONIC_TIMESTAMP"]) / 1e6
                if 0 <= event <= now and (data["event"] is None or event >= data["event"]):
                    data.update(event=event, kind=kind)
        event = data["event"]
        data["status"] = "clear" if event is None else "current" if now-event < 18 else "historical"
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return data


def sample(interface, now, path=REPORT):
    try:
        with path.open("rb") as stream:
            data = json.loads(stream.read(2048))
        if (data["interface"] == interface and data["boot"] == BOOT.read_text().strip()
                and 0 <= now-data["tick"] < 15):
            if data["status"] == "current" and not 0 <= now-data["event"] < 18:
                data["status"] = "historical"
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return {"status": "unavailable", "event": None, "kind": None}


def temperature(path=Path("/sys/class/thermal/thermal_zone0/temp")):
    try:
        value = int(path.read_text()) / 1000
        return value if -40 <= value <= 150 else None
    except (ValueError, OSError):
        return None


if __name__ == "__main__":
    previous = None
    while True:
        previous = measure(sys.argv[1], previous)
        pending = REPORT.with_suffix(".tmp")
        pending.write_text(json.dumps(previous))
        os.replace(pending, REPORT)
        time.sleep(5)
