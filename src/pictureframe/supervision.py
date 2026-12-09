"""Fortschrittsüberwachung für Netzwerk-Kindprozess und grafische Hauptschleife."""

import json
import os
import select
import socket
import subprocess
import threading

from .network_watchdog import boot_time
from .network_state import Check, Status


def valid_report(data):
    if not isinstance(data, dict) or data.get("phase") not in (
            "unknown", "suspect", "degraded", "offline", "recovering", "healthy"):
        return False
    causes, checks = data.get("causes"), data.get("checks")
    if (type(data.get("offline_requested")) is not bool or not isinstance(causes, list)
            or not isinstance(checks, dict) or set(checks) != set(Check)
            or any(key not in checks for key in causes)):
        return False
    for key, check in checks.items():
        if (not isinstance(check, dict) or check.get("status") not in tuple(Status)
                or not isinstance(check.get("reason"), str)
                or check.get("confirmed") is not (key in causes)):
            return False
        measured, since = check.get("measured_at"), check.get("failure_since")
        if measured is not None or since is not None:
            if any(type(t) not in (int, float) for t in (since, measured)):
                return False
            if not 0 <= since <= measured <= data["observed_at"]:
                return False
    return True


class NetworkFeed:
    def __init__(self, argv, max_age):
        self.argv = argv
        self.max_age = max_age
        self.latest = None
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, name="netzaufsicht", daemon=True)
        self.thread.start()

    def read(self, child):
        deadline = boot_time() + self.max_age
        buffer = b""
        while not self.stop.is_set() and boot_time() < deadline:
            if not select.select([child.stdout], [], [], 0.25)[0]:
                continue
            block = os.read(child.stdout.fileno(), 8192)
            if not block:
                return
            buffer += block
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                if len(line) > 32768:
                    raise ValueError("Überlange Statusmeldung")
                data = json.loads(line)
                now = boot_time()
                stamp = data["observed_at"]
                if (type(stamp) not in (int, float) or not 0 <= stamp <= now
                        or not 0 <= now - stamp < self.max_age or not valid_report(data)):
                    continue
                self.latest = data
                deadline = stamp + self.max_age
            if len(buffer) > 32768:
                raise ValueError("Unvollständige Statusmeldung")

    def run(self):
        delay = 1
        while not self.stop.is_set():
            started = boot_time()
            try:
                with subprocess.Popen(self.argv, stdout=subprocess.PIPE) as child:
                    try:
                        self.read(child)
                    finally:
                        if child.poll() is None:
                            child.kill()
            except (OSError, KeyError, TypeError, ValueError, RecursionError):
                pass
            self.latest = None
            if boot_time() - started >= max(60, self.max_age * 2):
                delay = 1
            self.stop.wait(delay)
            delay = min(delay * 2, 60)

    def close(self):
        self.stop.set()
        self.thread.join(timeout=3)


class ServiceHeartbeat:
    def __init__(self, address):
        self.address = "\0" + address[1:] if address and address.startswith("@") else address
        self.next_at = 0
        self.ready = False

    def rendered(self):
        now = boot_time()
        if self.address and now >= self.next_at:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
                sock.setblocking(False)
                try:
                    sock.sendto(b"WATCHDOG=1" if self.ready else b"READY=1\nWATCHDOG=1", self.address)
                except OSError:
                    return
            self.ready = True
            self.next_at = now + 1
