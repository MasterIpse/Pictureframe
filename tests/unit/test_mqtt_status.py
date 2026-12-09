import os
import queue
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

from pictureframe import mqtt_status as status
from pictureframe.recovery import Ledger, Request, initialize


class HistoryTests(unittest.TestCase):
    def test_reserved_reboot_is_imported_after_restart_only_once(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "recovery.sqlite"
            initialize(path)
            now = 0

            class Actions:
                def execute(self, action):
                    if action == "reboot":
                        raise RuntimeError("Testabbruch bei Neustart")
                    return "requested"

            ledger = Ledger(path, "boot", Actions(), clock=lambda: now)
            for now, action in ((30, "reconnect"), (120, "network_restart")):
                ledger.apply(Request(action, "local", now, now + 5), time_valid=True)
            now = 300
            with self.assertRaises(RuntimeError):
                ledger.apply(Request("reboot", "local", now, now + 5), time_valid=True)
            mqtt_path = Path(root) / "mqtt.sqlite"
            history = status.History(mqtt_path)
            try:
                self.assertEqual(status.read_recovery(path, history, "lab"), "reboot / reserved")
                event_id, payload = history.pending()
                self.assertIn('"kind": "reboot"', payload)
                history.ack(event_id)
            finally:
                history.db.close()
            history = status.History(mqtt_path)
            try:
                status.read_recovery(path, history, "lab")
                self.assertIsNone(history.pending())
            finally:
                history.db.close()

    def test_persistent_counters_and_bounded_priority_queue(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "mqtt.sqlite"
            history = status.History(path)
            for value in (True, True, None, False, True):
                counts = history.observe({"wlan": value})
            self.assertEqual(counts["errors_wlan"], 2)
            with history.db:
                history.put("critical", "reboot", reason="local")
                for event in range(100):
                    history.put(str(event), "prolonged_fault")
            history.db.close()
            history = status.History(path)
            self.addCleanup(history.db.close)
            self.assertEqual(history.pending()[0], "critical")
            self.assertEqual(history.get("dropped"), 52)
            history.ack("critical")
            self.assertEqual(history.pending()[0], "52")
            self.assertEqual(history.observe({})["errors_wlan"], 2)


@unittest.skipUnless(os.environ.get("PICTUREFRAME_TEST_MOSQUITTO"), "Lokaler Testbroker erforderlich")
class BrokerTests(unittest.TestCase):
    def test_discovery_birth_broker_restart_and_application_ack(self):
        import paho.mqtt.client as mqtt
        with tempfile.TemporaryDirectory() as root, patch.object(status, "INTERVAL", 0.1):
            root = Path(root)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            conf = root / "broker.conf"
            conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
            version = root / "VERSION"
            version.write_text("test-1\n")
            settings = status.Settings("lab", "127.0.0.1", root / "state.sqlite", version,
                                       port=port, tls=False)
            messages = queue.Queue()
            events = queue.Queue()
            observer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
            subscribed = threading.Event()
            observer.on_connect = lambda client, *args: client.subscribe("#")
            observer.on_subscribe = lambda *_: subscribed.set()
            observer.on_message = lambda _, __, message: (
                events if message.topic == settings.base + "/event" else messages).put(message)
            observer.connect_async("127.0.0.1", port, 5)
            observer.loop_start()
            brokers = []
            publisher = None
            drawing = threading.Event()
            drawing.set()
            shutdown = threading.Event()
            def draw():
                while not shutdown.wait(0.04):
                    if drawing.is_set():
                        publisher.sample(status.boot_time(), None, True, None, True)

            def broker():
                process = subprocess.Popen([os.environ["PICTUREFRAME_TEST_MOSQUITTO"], "-c", str(conf)],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                brokers.append(process)
                return process

            def receive(topic, payload=None):
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    msg = messages.get(timeout=max(0.01, deadline - time.monotonic()))
                    if msg.topic == topic and (payload is None or payload in msg.payload):
                        return msg
                self.fail(f"Keine MQTT-Nachricht auf {topic}")

            try:
                first = broker()
                self.assertTrue(subscribed.wait(5))
                history = status.History(settings.state_file)
                with history.db:
                    history.put("event-1", "reboot", reason="local")
                history.db.close()
                publisher = status.Publisher(settings, None, mqtt)
                drawing_thread = threading.Thread(target=draw, daemon=True)
                drawing_thread.start()
                publisher.sample(status.boot_time(), None, True, None, True)
                discovery = "homeassistant/sensor/lab/phase/config"
                receive(discovery)
                receive(settings.base + "/state", b"test-1")
                self.assertIn(b"event-1", events.get(timeout=10).payload)
                observer.publish("homeassistant/status", "online", qos=1).wait_for_publish(2)
                receive(discovery)
                with closing(sqlite3.connect(settings.state_file)) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM outbox").fetchone()[0], 1)
                observer.publish(settings.base + "/ack", "event-1", qos=1).wait_for_publish(2)
                receive(settings.base + "/state", b'"pending": 0')
                first.terminate()
                first.wait(timeout=3)
                broker()
                receive(discovery)
                drawing.clear()
                shutdown.set()
                drawing_thread.join(timeout=1)
                publisher.sample(status.boot_time() - status.STALE, None, True, None, True)
                receive(settings.base + "/availability", b"offline")
                publisher.sample(status.boot_time(), None, True, None, True)
                receive(settings.base + "/availability", b"online")
                publisher.close()
                receive(settings.base + "/availability", b"offline")
            finally:
                shutdown.set()
                if publisher:
                    publisher.close()
                observer.disconnect()
                observer.loop_stop()
                for process in brokers:
                    if process.poll() is None:
                        process.terminate()
                    process.wait(timeout=3)
