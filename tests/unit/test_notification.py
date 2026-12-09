import re
import unittest
from pathlib import Path

try:
    import yaml
    from jinja2.nativetypes import NativeEnvironment
except ImportError:
    yaml = None


@unittest.skipUnless(yaml, "PyYAML und Jinja für Blueprint-Prüfung erforderlich")
class NotificationTests(unittest.TestCase):
    def test_delivery_receipt_and_duplicate_ack(self):
        class Inputs(yaml.SafeLoader):
            pass

        Inputs.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
        blueprint = Path(__file__).resolve().parents[2] / "deploy/home-assistant/pictureframe-notification.yaml"
        plan = yaml.load(blueprint.read_text(), Loader=Inputs)
        self.assertEqual(plan["mode"], "queued")
        allowed, variables, branch, confirmed, ack = plan["actions"]
        env = NativeEnvironment()
        env.tests["match"] = lambda value, expression: bool(re.match(expression, value))
        saved = ""
        event = {"id": "lab-42", "kind": "reboot", "reason": "local"}
        context = dict(states=lambda _: saved, topic="pictureframe/lab/event", receipt="helper",
                       trigger={"payload_json": event})

        def render(text):
            return env.from_string(text).render(context)

        for kind in ("reboot", "prolonged_fault"):
            event.update(kind=kind, id="lab-" + kind, causes=["dns"], display=None, time_valid=True)
            self.assertTrue(render(allowed["value_template"]))
            context.update({name: render(expr) for name, expr in variables["variables"].items()})
            condition = branch["if"][0]["value_template"]
            self.assertTrue(render(condition))
            delivery, record = branch["then"]
            push, = delivery["then"]
            push_condition = delivery["if"][0]["value_template"]
            self.assertTrue(render(push_condition))
            context.update(outage_helper="outage", states=lambda key: "ok|100|400" if key=="outage" else saved)
            event["reported_at"] = 200
            self.assertEqual(render(push_condition), kind == "reboot")
            context.pop("outage_helper")

            self.assertEqual(render(push["data"]["data"]["tag"]), event["id"])
            self.assertTrue(render(push["data"]["message"]).strip())
            self.assertFalse(render(confirmed["value_template"]))
            saved = render(record["data"]["value"])
            context["saved"] = render(variables["variables"]["saved"])
            self.assertFalse(render(condition))
            self.assertTrue(render(confirmed["value_template"]))
            self.assertEqual(ack["action"], "mqtt.publish")
            self.assertEqual(render(ack["data"]["topic"]), "pictureframe/lab/ack")
            self.assertEqual(render(ack["data"]["payload"]), event["id"])
        event["id"] = "anderer-rahmen"
        self.assertFalse(render(allowed["value_template"]))

    def test_external_monitor_alarms_once_and_reports_recovery(self):
        class Inputs(yaml.SafeLoader):
            pass
        Inputs.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
        path = Path(__file__).resolve().parents[2] / "deploy/home-assistant/pictureframe-availability.yaml"
        plan = yaml.load(path.read_text(), Loader=Inputs)
        rules = plan["actions"][1]["choose"]
        jinja = NativeEnvironment()
        saved = ""
        notifications = []
        for stamp, fresh in [(100, False), (399, False), (400, False), (450, False),
                             (460, True), (470, True), (500, False), (510, True)]:
            parts = saved.split("|")
            ctx = dict(stamp=stamp, lost_at=stamp, fresh=fresh, seen=100, saved=parts, phase=parts[0])
            for rule in rules:
                if jinja.from_string(rule["conditions"]).render(ctx):
                    for step in rule["sequence"]:
                        if step["action"] == "notify_action":
                            notifications.append((stamp, step["data"]["message"]))
                        else:
                            saved = jinja.from_string(step["data"]["value"]).render(ctx)
                    break
        self.assertEqual([stamp for stamp, _ in notifications], [400,460])
        self.assertIn("wieder", notifications[-1][1])
