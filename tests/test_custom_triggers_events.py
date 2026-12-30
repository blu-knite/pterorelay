import json
import tempfile
import unittest
from pathlib import Path

from adapters import custom_triggers as m_triggers
from adapters import validation
from adapters.registry import PRESET_DIR

SAMPLE = [
    {"id": "chat", "name": "chat", "enabled": True,
     "pattern": "^\"(?P<player>[^\"<]+)<\\d+><(?!BOT>)[^>]*><[^>]*>\" say(?:_team)? \"(?P<message>.*)\"$",
     "message": "**{player}:** {message}", "format": "plain", "color": None, "embed_style": [], "webhook": []},
    {"id": "slap", "name": "slap", "enabled": True,
     "pattern": "^\\[plmenu\\.amxx\\]\\s+Cmd:\\s*\"(?P<admin>[^\"<]+)<\\d+><(?P<admin_steamid>[^>]*)><(?P<admin_team>[^>]*)>\"\\s+slap with (?P<damage>\\d+) damage\\s+\"(?P<target>[^\"<]+)<\\d+><(?P<target_steamid>[^>]*)><(?P<target_team>[^>]*)>\"$",
     "message": "**{admin}** slapped **{target}** for **{damage} damage**.", "format": "embed", "color": "#E6A23C",
     "embed_style": {"title": "Player Slapped", "footer": "Counter-Strike 1.6 | AMX Mod X"}, "webhook": []},
    {"id": "calladmin", "name": "calladmin", "enabled": True,
     "pattern": "^\\[call_admin\\.amxx\\]\\s+\\[CallAdmin\\]\\s+(?P<details>.*)$", "message": "{details}",
     "format": "embed", "color": "#16D900",
     "embed_style": {"title": "Call Admin Report", "footer": "CS:1.6 Admin System", "fields": [
         {"name": "Map", "value": "{map}", "inline": False},
         {"name": "Server IP", "value": "{server_ip}", "inline": False},
         {"name": "Reporter", "value": "**{reporter}**\\n{reporter_steamid}", "inline": False}]}, "webhook": []},
]


def wrap(events):
    return {"version": 2, "id": "demo", "name": "Demo", "out": {}, "in": {}, "events": events}


class ConversionTests(unittest.TestCase):
    def test_sample_triggers_match_the_shipped_cs16_events(self):
        shipped = json.loads((PRESET_DIR / "counter-strike-1-6.json").read_text(encoding="utf-8"))["events"]
        converted = m_triggers.triggers_to_events(SAMPLE)
        for key, event in converted.items():
            if key == "chat":
                continue  # the CS 1.6 chat pattern changed to the [Chat] format on purpose
            with self.subTest(event=key):
                expected = {k: v for k, v in shipped[key].items() if not (k == "enabled" and v is True)}
                self.assertEqual(event, expected)

    def test_plain_trigger_has_no_embed_style(self):
        event = m_triggers.triggers_to_events([SAMPLE[0]])["chat"]
        self.assertEqual(event, {"pattern": SAMPLE[0]["pattern"], "embed": False, "message": "**{player}:** {message}"})

    def test_webhook_trigger_becomes_a_plain_message_under_a_name(self):
        event = m_triggers.triggers_to_events([{"id": "notice", "name": "Notice", "pattern": "^n$",
                                                "format": "webhook", "message": "{line}"}])["notice"]
        self.assertFalse(event["embed"])
        self.assertEqual(event["webhook"], {"name": "Notice"})

    def test_converted_events_pass_the_schema_and_regex_checks(self):
        self.assertEqual(validation.check_preset(wrap(m_triggers.triggers_to_events(SAMPLE))), [])

    def test_bad_triggers_are_refused_with_the_trigger_named(self):
        cases = {
            "unknown key": [{"id": "a", "pattern": "^a$", "sound": "x"}],
            "bad id": [{"id": "Kick!", "pattern": "^a$"}],
            "bad format": [{"id": "a", "pattern": "^a$", "format": "fancy"}],
            "style on plain": [{"id": "a", "pattern": "^a$", "format": "plain", "embed_style": {"title": "x"}}],
            "duplicate": [{"id": "a", "pattern": "^a$"}, {"id": "a", "pattern": "^b$"}],
            "no pattern": [{"id": "a"}],
            "destination": [{"id": "a", "pattern": "^a$", "destination": "notification"}],
        }
        for label, triggers in cases.items():
            with self.subTest(case=label):
                with self.assertRaises(m_triggers.TriggerError) as raised:
                    m_triggers.triggers_to_events(triggers)
                self.assertIn("custom trigger", str(raised.exception))

    def test_a_preset_file_is_converted_in_place(self):
        preset = {"version": 2, "id": "demo", "name": "Demo", "out": {}, "in": {"custom_triggers": [SAMPLE[0]]},
                  "events": {}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "demo.json"
            path.write_text(json.dumps(preset), encoding="utf-8")
            self.assertEqual(m_triggers.convert_preset_file(path), [])
            data = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("custom_triggers", data["in"])
        self.assertIn("chat", data["events"])

    def test_canonical_output_is_preserved_when_converting_a_custom_trigger(self):
        output = {
            "format": "embed",
            "message": {"content": None},
            "embed": {
                "color": "#16D900",
                "title": "Call Admin Report",
                "footer": {"text": "{date}"},
                "fields": [{"name": "Map", "value": "{map}", "inline": True}],
            },
            "sender": {"mode": "bot"},
        }
        trigger = {
            "id": "calladmin", "name": "calladmin", "enabled": True,
            "pattern": "^\\\\[CallAdmin\\\\] (?P<details>.*)$",
            # Deliberately stale legacy values: canonical output must win.
            "message": "{details}", "format": "plain", "color": None,
            "embed_style": [], "webhook": [],
            "output": output,
        }
        event = m_triggers.triggers_to_events([trigger])["calladmin"]
        self.assertEqual(event["output"], output)
        self.assertEqual(validation.check_preset(wrap({"calladmin": event})), [])

    def test_version_1_files_are_not_converted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.json"
            path.write_text(json.dumps({"id": "old", "name": "Old", "out": {}, "in": {}}), encoding="utf-8")
            with self.assertRaises(m_triggers.TriggerError):
                m_triggers.convert_preset_file(path)


if __name__ == "__main__":
    unittest.main()
