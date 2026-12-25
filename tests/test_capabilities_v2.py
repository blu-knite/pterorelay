import json
from types import SimpleNamespace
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

    def test_cs16_chat_is_a_custom_event_like_every_other(self):
        legacy = to_legacy(json.loads((PRESET_DIR / "counter-strike-1-6.json").read_text(encoding="utf-8")))
        self.assertNotIn("chat", legacy["in"]["patterns"])
        self.assertIn("chat", [trigger["id"] for trigger in legacy["in"]["custom_triggers"]])


class EventCardTests(unittest.TestCase):
    def test_catalog_lists_every_event_with_its_format(self):
        from adapters.registry import catalog
        cs = next(item for item in catalog() if item["id"] == "counter-strike-1-6")
        events = {event["id"]: event for event in cs["events"]}
        self.assertTrue(events["calladmin"]["embed"])
        self.assertEqual([field["name"] for field in events["calladmin"]["embed_style"]["fields"]],
                         ["Map", "Server IP", "Reporter"])
        self.assertFalse(events["join"]["embed"])
        self.assertIn("admin_chat", events)

    def test_a_switch_stops_only_its_own_event(self):
        from adapters.engine import parse_line
        from handlers.game_chat import event_enabled
        dialect = dialect_for(to_legacy(json.loads((PRESET_DIR / "counter-strike-1-6.json").read_text(encoding="utf-8"))))
        slap = parse_line(dialect, '[plmenu.amxx] Cmd: "Ada<3><STEAM_1:0:1><CT>" slap with 10 damage "Bob<4><STEAM_1:0:2><T>"')
        join = parse_line(dialect, '"Bob<4><STEAM_1:0:2><T>" entered the game')
        binding = {"disabled_features": ["slap"]}
        self.assertFalse(event_enabled(binding, slap))
        self.assertTrue(event_enabled(binding, join))


class EventOverrideTests(unittest.TestCase):
    def test_override_changes_an_embed_event_style_only(self):
        from adapters.registry import resolve
        overrides = {"events": {"calladmin": {"embed_style": {
            "title": "Edited", "color": "#123456", "footer": "x",
            "fields": [{"name": "Map", "value": "{map}", "inline": True}]}}}}
        dialect = resolve("counter-strike-1-6", overrides)
        config = next(cfg for cfg, _ in dialect.custom_triggers if cfg["id"] == "calladmin")
        self.assertEqual(config["color"], "#123456")
        self.assertEqual(config["embed_style"]["title"], "Edited")
        self.assertEqual(config["embed_style"]["fields"], [{"name": "Map", "value": "{map}", "inline": True}])

    def test_override_of_a_built_in_event_moves_it_to_an_embed_without_double_posting(self):
        from adapters.registry import resolve
        dialect = resolve("source", {"events": {"join": {"embed_style": {"title": "Joined", "color": "#00FF00"}}}})
        kinds = {kind for kind, _ in dialect.patterns}
        self.assertNotIn("join", kinds)
        config = next(cfg for cfg, _ in dialect.custom_triggers if cfg["id"] == "join")
        self.assertEqual((config["format"], config["color"], config["embed_style"]["title"]), ("embed", "#00FF00", "Joined"))
        self.assertIsNotNone(config.get("message"))

    def test_chat_is_not_overridden_here(self):
        from adapters.registry import resolve
        dialect = resolve("source", {"events": {"chat": {"embed_style": {"title": "x"}}}})
        chat = next(config for config, _ in dialect.custom_triggers if config["id"] == "chat")
        self.assertEqual(chat["format"], "plain")


class ChatPatternTests(unittest.TestCase):
    CS_LINE = '[Chat] &x03[DEV][OWNER] &x04~INFIT ^| blu_knite &x01: &x03hiwurhgo'

    def cs_dialect(self, overrides=None):
        from adapters.registry import resolve
        return resolve("counter-strike-1-6", overrides)

    def test_cs16_chat_is_read_with_colour_codes_removed(self):
        from adapters.engine import parse_line
        event = parse_line(self.cs_dialect(), self.CS_LINE)
        self.assertEqual((event.kind, event.player, event.custom_captures["message"]),
                         ("chat", "[DEV][OWNER] ~INFIT ^| blu_knite", "hiwurhgo"))

    def test_cs16_team_chat_is_not_logged(self):
        from adapters.engine import parse_line
        for team in ("Terrorist", "Counter-Terrorist", "Spectator"):
            with self.subTest(team=team):
                self.assertIsNone(parse_line(self.cs_dialect(), f"[Chat] ({team}) &x03Ada &x01: &x03ok"))

    def test_panel_chat_pattern_replaces_the_preset_pattern(self):
        from adapters.engine import parse_line
        dialect = self.cs_dialect({"chat_pattern": r"^CHAT (?P<player>\S+) (?P<message>.*)$"})
        event = parse_line(dialect, "CHAT Ada hello there")
        self.assertEqual((event.player, event.custom_captures["message"]), ("Ada", "hello there"))

    def test_an_invalid_panel_chat_pattern_falls_back_to_the_preset(self):
        from adapters.engine import parse_line
        for bad in ("^no groups$", "^(?P<player>(unclosed$"):
            with self.subTest(pattern=bad):
                event = parse_line(self.cs_dialect({"chat_pattern": bad}), self.CS_LINE)
                self.assertEqual(event.custom_captures["message"], "hiwurhgo")


class EmbedEverywhereTests(unittest.TestCase):
    def test_outgoing_template_accepts_username_and_content(self):
        from adapters.formatters import render
        chat = SimpleNamespace(author="Ada", message="hi", role=None, role_color=None)
        out = {"template": "amx_rawsay !an[{label}] {username}: {content}", "label": "Discord", "style": "plain", "escape": "none"}
        self.assertEqual(render(out, chat), "amx_rawsay !an[Discord] Ada: hi")

    def test_embed_options_are_kept_for_every_event(self):
        from adapters.registry import with_event_overrides
        style = {"author_name": "TargetCS", "author_icon": "https://img.example/a.png",
                 "footer_icon": "https://img.example/f.png", "footer": "footer", "title": "T"}
        resolved = with_event_overrides(get_preset_raw("counter-strike-1-6"),
                                        {"events": {"calladmin": {"embed_style": style}}})
        trigger = next(item for item in resolved["in"]["custom_triggers"] if item["id"] == "calladmin")
        self.assertEqual(trigger["embed_style"]["author_name"], "TargetCS")
        self.assertEqual(trigger["embed_style"]["footer_icon"], "https://img.example/f.png")

    def test_chat_options_keep_the_shared_embed_options(self):
        from handlers.game_chat import chat_in_options
        options = chat_in_options({"chat_in_options": {"format": "embed", "author_name": "Chat",
                                                       "footer_icon": "https://img.example/f.png",
                                                       "fields": [{"name": "Map", "value": "{map}", "inline": True}]}})
        self.assertEqual((options["author_name"], options["footer_icon"]), ("Chat", "https://img.example/f.png"))
        self.assertEqual(options["fields"][0]["name"], "Map")


def get_preset_raw(preset_id):
    return \
        to_legacy(json.loads((PRESET_DIR / f"{preset_id}.json").read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
