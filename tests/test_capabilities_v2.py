import json
import unittest

from adapters.engine import dialect_for
from adapters.event_model import to_legacy
from adapters.registry import PRESET_DIR

import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)

SOURCE_V2 = {
    "version": 2, "id": "source", "name": "Source", "out": {"template": "say {line}"}, "in": {},
    "events": {
        "chat": {"pattern": "^\"(?P<player>.{1,64}?)<\\d+><[^>]*><[^>]*>\" say(?:_team)? \"(?P<message>.*)\"$"},
        "join": {"pattern": "^\"(?P<player>.{1,64}?)<\\d+><(?!BOT>)[^>]*><[^>]*>\" entered the game$"},
        "leave": {"pattern": "^\"(?P<player>.{1,64}?)<\\d+><(?!BOT>)[^>]*><[^>]*>\" disconnected"},
        "broadcast": {"pattern": "^\"Console<0><Console><Console>\" say \"(?P<message>.*)\"$"},
    },
}


class CapabilityTests(unittest.TestCase):
    def test_source_v2_shows_every_module_its_events_need(self):
        caps = dialect_for(to_legacy(SOURCE_V2)).capabilities
        self.assertEqual(caps, {"chat_out", "chat_in", "join_leave", "server_messages"})

    def test_cs16_shows_chat_and_join_leave_although_they_are_custom_triggers(self):
        data = json.loads((PRESET_DIR / "counter-strike-1-6.json").read_text(encoding="utf-8"))
        caps = dialect_for(to_legacy(data)).capabilities
        for capability in ("chat_out", "chat_in", "join_leave"):
            self.assertIn(capability, caps)

    def test_cs16_chat_stays_on_the_built_in_chat_path(self):
        legacy = to_legacy(json.loads((PRESET_DIR / "counter-strike-1-6.json").read_text(encoding="utf-8")))
        self.assertIn("chat", legacy["in"]["patterns"])
        ids = [trigger["id"] for trigger in legacy["in"]["custom_triggers"]]
        self.assertNotIn("chat", ids)


if __name__ == "__main__":
    unittest.main()
