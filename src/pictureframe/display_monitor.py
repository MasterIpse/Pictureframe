"""Ausgabewächter und begrenzte sichtbare Wiederanlaufprüfung."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime


MESSAGES = {
    "renderer_stopped": "Chromium-Renderer angehalten",
    "browser_missing": "Chromium-Fenster fehlt",
    "browser_stopped": "Chromium-Prozess angehalten",
    "browser_unresponsive": "Chromium antwortet nicht",
    "browser_ambiguous": "Chromium-Fenster nicht eindeutig",
    "browser_unverified": "Chromium-Fenster nicht prüfbar",
    "photo_unconfirmed": "Bildwechsel nicht bestätigt",
    "clock_stale": "Angezeigte Uhr steht oder weicht ab",
    "clock_unreadable": "Angezeigte Uhr nicht lesbar",
    "time_unverified": "Systemzeit nicht verifiziert",
    "capture_unavailable": "Bildschirmausgabe nicht prüfbar",
    "network_covered": "Kioskausgabe nach Netzstörung wird geprüft",
}


class DisplayMonitor:
    def __init__(self, photo_deadline, photo_delta, stable_for=30, repair_photo_stall=False):
        self.photo_deadline = photo_deadline
        self.repair_photo_stall = repair_photo_stall
        self.photo_delta = photo_delta
        self.stable_for = stable_for
        self.mode = "visible"
        self.fault = None
        self.recovery_sample = None
        self.clear_visual()
        self.ready_since = None
        self.last_ready = None
        self.retry_after = 0
        self.backoff = stable_for

    def clear_visual(self):
        self.last_photo_change = None
        self.photo = None
        self.photo_at = None
        self.clock_bad_at = None
        self.clock_good = False

    def blocked(self, fault, now):
        if self.mode != "covered" or self.fault != fault:
            self.ready_since = None
        if self.mode == "trial":
            self.retry_after = now + self.backoff
            self.backoff = min(300, self.backoff * 2)
        self.mode = "covered"
        self.fault = fault
        self.clear_visual()

    def suspend(self):
        """Das Netzfenster verdeckt die zu messenden Pixel."""
        self.clear_visual()
        self.recovery_sample = None
        self.mode = "covered"
        self.fault = "network_covered"
        self.ready_since = None

    def observe(self, sample, now, clock_ok):
        was_trial = self.mode == "trial"
        was_visible = self.mode != "covered"
        self._observe(sample, now, clock_ok)
        if sample["browser"] != "ready":
            reason = sample["browser"]
        elif self.mode == "visible" and self.clock_good and sample.get("clock_matches"):
            reason = "healthy"
        elif was_visible and self.mode == "covered":
            reason = self.fault
        else:
            reason = None
        if reason == "photo_unconfirmed" and was_trial and self.repair_photo_stall:
            reason = "photo_trial_failed"
        self.recovery_sample = now, reason

    def _observe(self, sample, now, clock_ok):
        browser = sample["browser"]
        if browser != "ready":
            self.blocked(browser, now)
            return
        if not clock_ok:
            self.blocked("time_unverified", now)
            return
        if self.mode == "covered":
            if self.ready_since is None or self.last_ready is None or now - self.last_ready >= 3:
                self.ready_since = now
            self.last_ready = now
            if now - self.ready_since >= self.stable_for and now >= self.retry_after:
                self.mode = "trial"
                self.clear_visual()
            return
        if self.photo is None:
            self.photo, self.photo_at = sample["photo"], now
        distance = sum(abs(a - b) for a, b in zip(self.photo, sample["photo"], strict=True))
        changed = distance >= len(self.photo) * self.photo_delta
        if changed:
            self.last_photo_change = now
            self.photo, self.photo_at = sample["photo"], now
        elif now - self.photo_at >= self.photo_deadline:
            self.blocked("photo_unconfirmed", now)
            return
        if sample["clock_matches"]:
            self.clock_bad_at = None
            self.clock_good = True
        else:
            if self.clock_bad_at is None:
                self.clock_bad_at = now
            if now - self.clock_bad_at >= 2:
                self.blocked("clock_unreadable" if "?" in sample.get("clock", "") else "clock_stale", now)
                return
        if self.mode == "trial" and changed and self.clock_good and sample["clock_matches"]:
            self.mode = "visible"
            self.fault = None
            self.backoff = self.stable_for


def matches_clock(digits, captured_from, captured_to):
    pattern = "%H%M" if len(digits) == 4 else "%H%M%S"
    # Die Aufnahme kann mit einem Ziffernwechsel zusammenfallen.
    return digits in {datetime.fromtimestamp(value).strftime(pattern)
                      for value in (captured_from - 0.75, captured_from, captured_to)}


def probe(path, browser_only, fallback_boxes=None, check_renderers=False):
    argv = [sys.executable, "-m", "pictureframe.display_probe", "--config", str(path)]
    if check_renderers:
        argv.append("--check-renderers")
    if fallback_boxes:
        argv.extend(["--fallback-boxes", json.dumps(fallback_boxes)])
    elif browser_only:
        argv.append("--browser-only")
    try:
        child = subprocess.run(argv, capture_output=True, timeout=1.5, check=True)
        report = json.loads(child.stdout)
        if "clock" in report:
            report["clock_matches"] = matches_clock(
                report["clock"], report["clock_from"], report["clock_to"],
            )
        return report
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"browser": "capture_unavailable"}


class DisplayPoll:
    def __init__(self, path, monitor):
        self.path = path
        self.monitor = monitor
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.next_at = 0
        self.hidden = None
        self.generation = 0
        self.fallback_pending = None
        self.fallback_since = None
        self.fallback_next = 0
        self.fallback_failed = False
        self.fallback_trial = False
        self.trial_until = 0
        self.retry_at = 0
        self.retry_delay = 10
        self.trial_reading = None

    def fallback(self, now, checked, boxes):
        if not checked:
            self.fallback_since = None
            self.fallback_failed = self.fallback_trial = False
            self.retry_delay = 10
            if self.fallback_pending:
                self.fallback_pending.cancel()
                self.fallback_pending = None
            return True
        if self.fallback_since is None:
            self.fallback_since = now
        if self.fallback_failed and now >= self.retry_at:
            self.fallback_failed = False
            self.fallback_trial = True
            self.trial_until = now + 4
            self.trial_reading = None
        if self.fallback_pending and self.fallback_pending.done():
            result = self.fallback_pending.result()
            if result.get("clock_matches") and 0 <= now - self.fallback_start < 3:
                self.fallback_since = self.fallback_start
                if self.fallback_trial and now < self.trial_until:
                    digits = result.get("clock")
                    if self.trial_reading and digits and digits != self.trial_reading:
                        self.fallback_trial = False
                        self.retry_delay = 10
                    self.trial_reading = digits
            self.fallback_pending = None
        expired = now >= self.trial_until if self.fallback_trial else now - self.fallback_since >= 4
        if expired and not self.fallback_failed:
            self.fallback_failed = True
            self.fallback_trial = False
            self.retry_at = now + self.retry_delay
            self.retry_delay = min(300, self.retry_delay * 2)
            if self.fallback_pending:
                self.fallback_pending.cancel()
                self.fallback_pending = None
        if boxes and not self.fallback_failed and self.fallback_pending is None and now >= self.fallback_next:
            self.fallback_start, self.fallback_next = now, now + 1
            self.fallback_pending = self.pool.submit(probe, self.path, False, boxes)
        return not self.fallback_failed

    def tick(self, now, network_visible, clock_ok):
        # Eine Netzstörung hat Vorrang. Keine Pixel einer fremden Fläche auswerten.
        mode_before = self.monitor.mode
        if self.hidden != network_visible:
            self.hidden = network_visible
            self.generation += 1
            if network_visible:
                self.monitor.suspend()
        if self.pending is not None and self.pending.done():
            if (not network_visible and self.pending_generation == self.generation
                    and self.pending_mode == self.monitor.mode):
                if 0 <= now - self.started_at < 3:
                    self.monitor.observe(self.pending.result(), self.started_at, clock_ok)
                else:
                    self.monitor.blocked("capture_unavailable", now)
            self.pending = None
        if not network_visible and not clock_ok and self.monitor.mode != "covered":
            self.monitor.blocked("time_unverified", now)
        if self.monitor.mode != mode_before:
            return  # Tk bekommt zuerst Gelegenheit, das Fenster ein- oder auszublenden.
        if not network_visible and self.pending is None and now >= self.next_at:
            self.pending_generation = self.generation
            self.pending_mode = self.monitor.mode
            self.started_at = now
            self.pending = self.pool.submit(probe, self.path, self.monitor.mode == "covered", None,
                                            self.monitor.fault in ("photo_unconfirmed", "renderer_stopped"))
            self.next_at = now + 1

    def close(self):
        self.pool.shutdown(wait=True, cancel_futures=True)
