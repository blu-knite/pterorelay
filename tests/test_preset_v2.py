import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import json
import unittest

from adapters import validation
from adapters.engine import dialect_for, merge_custom_triggers, parse_line
from adapters.event_model import normalize_event_output, to_legacy
from adapters.registry import PRESET_DIR, catalog, event_list, presets, with_event_overrides

PRESETS = sorted(PRESET_DIR.glob("*.json"))


def base_v2(events):
    return {"version": 2, "id": "demo", "name": "Demo", "out": {}, "in": {}, "events": events}


def canon(data):
    data = {k: v for k, v in data.items() if k != "version"}
    inbound = dict(data.get("in") or {})
    inbound.setdefault("patterns", {})
    inbound.setdefault("custom_triggers", [])
    data["in"] = inbound
    return data


class MigrationTests(unittest.TestCase):
    def test_custom_trigger_overrides_can_remove_preset_triggers(self):
        base = [
            {"id": "keep", "name": "keep", "enabled": True, "pattern": "^KEEP$"},
            {"id": "remove", "name": "remove", "enabled": True, "pattern": "^REMOVE$"},
        ]
        overrides = [
            {"id": "remove", "remove": True},
            {"id": "keep", "message": "Updated"},
            {"id": "new", "name": "new", "enabled": True, "pattern": "^NEW$"},
        ]

        merged = merge_custom_triggers(base, overrides)

        self.assertEqual([item["id"] for item in merged], ["keep", "new"])
        self.assertEqual(merged[0]["message"], "Updated")

    def test_dialect_omits_removed_preset_custom_triggers(self):
        preset = {
            "id": "demo", "name": "Demo", "out": {},
            "in": {"custom_triggers": [
                {"id": "keep", "name": "keep", "enabled": True, "pattern": "^KEEP$"},
                {"id": "remove", "name": "remove", "enabled": True, "pattern": "^REMOVE$"},
            ]},
        }
        dialect = dialect_for(preset, {"in": {"custom_triggers": [{"id": "remove", "remove": True}]}})

        self.assertEqual([item["id"] for item, _ in dialect.custom_triggers], ["keep"])

    def test_every_migrated_preset_is_version_2(self):
        for path in PRESETS:
            with self.subTest(preset=path.name):
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")).get("version"), 2)

    def test_migration_keeps_the_engine_input_unchanged(self):
        # The pre-migration presets are in git history; this checks the migrated files only.
        for path in PRESETS:
            with self.subTest(preset=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                legacy = to_legacy(data)
                self.assertNotIn("events", legacy)
                self.assertIsInstance(legacy["in"]["custom_triggers"], list)
                self.assertIsInstance(legacy["in"]["patterns"], dict)

    def test_engine_receives_version_1_shape_from_registry(self):
        for preset in presets().values():
            self.assertNotIn("version", preset)
            self.assertNotIn("events", preset)


    def test_catalog_keeps_version_2_events_out_of_advanced_custom_triggers(self):
        for adapter in catalog():
            event_ids = {event["id"] for event in adapter["events"]}
            trigger_ids = {
                trigger["id"]
                for trigger in adapter["defaults"].get("in", {}).get("custom_triggers", [])
                if isinstance(trigger, dict) and trigger.get("id")
            }
            with self.subTest(adapter=adapter["id"]):
                self.assertFalse(event_ids & trigger_ids)
        cs16 = next(item for item in catalog() if item["id"] == "counter-strike-1-6")
        calladmin = next(item for item in cs16["events"] if item["id"] == "calladmin")
        self.assertTrue(calladmin["pattern"].startswith("^"))

    def test_explicit_custom_trigger_output_is_marked_as_panel_override(self):
        preset = to_legacy(base_v2({"calladmin": {
            "pattern": r"^PRESET (?P<details>.+)$",
            "embed": True,
            "message": "{details}",
        }}))
        custom_output = {
            "format": "embed",
            "message": {"content": None},
            "embed": {"title": "Custom CallAdmin", "fields": [
                {"name": "Reporter", "value": "{reporterid}", "inline": True},
            ]},
            "sender": {"mode": "bot"},
        }
        overrides = {"in": {"custom_triggers": [{
            "id": "calladmin",
            "name": "calladmin",
            "enabled": True,
            "pattern": r"^CUSTOM (?P<reporterid>STEAM_[0-5]:[01]:\d+)$",
            "output": custom_output,
        }]}}
        dialect = dialect_for(preset, overrides)
        event = parse_line(dialect, "CUSTOM STEAM_0:1:123")
        self.assertIsNotNone(event)
        self.assertTrue(event.custom_output_override)
        self.assertEqual(event.custom_output, custom_output)

    def test_panel_event_pattern_override_updates_the_runtime_trigger(self):
        preset = to_legacy(base_v2({"join": {"pattern": "^JOIN (?P<player>\\w+)$"}}))
        overrides = {"events": {"join": {"pattern": "^ENTER (?P<player>\\w+)$"}}}
        dialect = dialect_for(preset, with_event_overrides(preset, overrides))
        self.assertIsNone(parse_line(dialect, "JOIN Alice"))
        event = parse_line(dialect, "ENTER Alice")
        self.assertIsNotNone(event)
        self.assertEqual(event.player, "Alice")

    def test_panel_catalog_exposes_full_canonical_event_output(self):
        output = {
            "format": "embed",
            "message": {"content": "{player} joined"},
            "embed": {
                "title": "Welcome",
                "description": "{player} joined",
                "image": "https://example.com/banner.png",
            },
            "sender": {
                "mode": "webhook",
                "name": "{player}",
                "avatar_url": "https://example.com/{player}.png",
            },
        }
        events = event_list(base_v2({"join": {
            "pattern": "^JOIN (?P<player>.+)$",
            "output": output,
        }}))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], "join")
        self.assertTrue(events[0]["embed"])
        self.assertEqual(events[0]["message"], "{player} joined")
        self.assertEqual(events[0]["webhook"], {
            "name": "{player}", "icon": "https://example.com/{player}.png",
        })
        self.assertEqual(events[0]["output"], output)


class EventTests(unittest.TestCase):
    def test_plain_core_event_is_a_plain_custom_trigger(self):
        legacy = to_legacy(base_v2({"join": {"pattern": "^join$"}}))
        self.assertNotIn("join", legacy["in"]["patterns"])
        trigger = legacy["in"]["custom_triggers"][0]
        self.assertEqual((trigger["id"], trigger["name"], trigger["format"]), ("join", "join", "plain"))
    def test_customised_core_event_becomes_a_custom_trigger(self):
        legacy = to_legacy(base_v2({"join": {"pattern": "^j$", "embed": True,
                                             "embed_style": {"color": "#57F287"}}}))
        self.assertNotIn("join", legacy["in"]["patterns"])
        trigger = legacy["in"]["custom_triggers"][0]
        self.assertEqual((trigger["id"], trigger["format"], trigger["color"]), ("join", "embed", "#57F287"))
        self.assertEqual(trigger["message"], "{player} joined the server")

    def test_new_event_kick_is_matched_by_the_engine(self):
        data = base_v2({"kick": {"pattern": "^\"(?P<player>.{1,64}?)<\\d+>\" kicked"}})
        dialect = dialect_for(to_legacy(data))
        (config, regex), = dialect.custom_triggers
        self.assertEqual(config["id"], "kick")
        self.assertTrue(regex.search('"Alice<3>" kicked'))

    def test_disabled_event_is_dropped(self):
        legacy = to_legacy(base_v2({"ban": {"pattern": "^x$", "enabled": False}}))
        self.assertEqual(legacy["in"]["custom_triggers"], [])
        self.assertNotIn("ban", legacy["in"]["patterns"])

    def test_embed_style_without_embed_is_rejected(self):
        problems = validation.check_preset(base_v2({"join": {"pattern": "^j$",
                                                             "embed_style": {"color": "#57F287"}}}))
        self.assertTrue(any("embed_style needs" in problem for problem in problems))

    def test_event_names_must_be_lowercase_identifiers(self):
        problems = validation.check_preset(base_v2({"Kick!": {"pattern": "^x$"}}))
        self.assertTrue(problems)

    def test_webhook_name_and_icon_are_accepted(self):
        data = base_v2({"chat": {"pattern": "^c$", "webhook": {"name": "{player}", "icon": "{avatar}"}}})
        self.assertEqual(validation.check_preset(data), [])

    def test_destination_is_no_longer_a_preset_option(self):
        problems = validation.check_preset(base_v2({"join": {"pattern": "^j$", "destination": "chat"}}))
        self.assertTrue(any("destination" in problem for problem in problems))

    def test_embed_style_and_webhook_reach_the_engine(self):
        data = base_v2({"kick": {
            "pattern": "^\"(?P<player>.{1,64}?)<\\d+>\" kicked",
            "embed": True,
            "message": "{player} was kicked",
            "embed_style": {"title": "Kick", "color": "#FF0000", "footer": "{server}"},
            "webhook": {"name": "{player} (moderator)", "icon": "https://img.example/{player}.png"},
        }})
        legacy = to_legacy(data)
        trigger = legacy["in"]["custom_triggers"][0]
        self.assertEqual(trigger["embed_style"], {"title": "Kick", "footer": "{server}"})
        self.assertEqual(trigger["webhook"]["name"], "{player} (moderator)")
        self.assertEqual(trigger["color"], "#FF0000")
        self.assertNotIn("destination", trigger)

    def test_engine_takes_the_player_from_a_named_capture(self):
        data = base_v2({"kick": {"pattern": "^\"(?P<player>.{1,64}?)<\\d+>\" kicked", "embed": True,
                                 "message": "{player} was kicked"}})
        dialect = dialect_for(to_legacy(data))
        event = parse_line(dialect, '"Alice<3>" kicked')
        self.assertEqual((event.kind, event.player, event.message), ("custom", "Alice", "Alice was kicked"))
        self.assertEqual(event.custom_style, {})

    def test_embed_fields_are_accepted_and_limited(self):
        field = {"name": "Map", "value": "{map}", "inline": True}
        self.assertEqual(validation.check_preset(base_v2({"chat": {"pattern": "^c$", "embed": True,
            "embed_style": {"fields": [field] * 25}}})), [])
        self.assertTrue(validation.check_preset(base_v2({"chat": {"pattern": "^c$", "embed": True,
            "embed_style": {"fields": [field] * 26}}})))
        self.assertTrue(validation.check_preset(base_v2({"chat": {"pattern": "^c$", "embed": True,
            "embed_style": {"fields": [{"value": "x"}]}}})))

    def test_embed_fields_reach_the_engine_and_keep_captures(self):
        data = base_v2({"calladmin": {"pattern": "^\\[call\\] (?P<map>\\S+)$", "embed": True,
            "message": "{map}", "embed_style": {"fields": [{"name": "Map", "value": "{map}", "inline": False}]}}})
        event = parse_line(dialect_for(to_legacy(data)), "[call] de_dust2")
        self.assertEqual(event.custom_style["fields"], [{"name": "Map", "value": "{map}", "inline": False}])
        self.assertEqual(event.custom_captures, {"map": "de_dust2"})

    def test_counter_strike_1_6_call_admin_has_its_fields(self):
        data = json.loads((PRESET_DIR / "counter-strike-1-6.json").read_text(encoding="utf-8"))
        names = [field["name"] for field in data["events"]["calladmin"]["embed_style"]["fields"]]
        self.assertEqual(names, ["Map", "Server IP", "Reporter"])


    def test_canonical_output_survives_preset_conversion_and_engine_parse(self):
        output = {
            "format": "embed",
            "message": {"content": "{player} was kicked"},
            "embed": {
                "color": "#FF0000",
                "author": {"name": "Moderation"},
                "title": "Player kicked",
                "description": "{player} was kicked",
                "fields": [{"name": "Reason", "value": "{reason}", "inline": False}],
                "thumbnail": "https://example.com/thumb.png",
                "image": "https://example.com/banner.png",
                "footer": {"text": "TargetCS", "icon_url": "https://example.com/footer.png"},
                "timestamp": True,
            },
            "sender": {"mode": "webhook", "name": "TargetCS", "avatar_url": "https://example.com/avatar.png"},
        }
        data = base_v2({"kick": {
            "pattern": r"^KICK (?P<player>\w+) (?P<reason>.+)$",
            "output": output,
        }})
        self.assertEqual(validation.check_preset(data), [])
        legacy = to_legacy(data)
        trigger = legacy["in"]["custom_triggers"][0]
        self.assertEqual(trigger["output"], output)
        event = parse_line(dialect_for(legacy), "KICK Alice griefing")
        self.assertEqual(event.custom_output, output)
        self.assertEqual(event.custom_captures, {"player": "Alice", "reason": "griefing"})

    def test_legacy_v2_event_gets_canonical_output_during_conversion(self):
        legacy = to_legacy(base_v2({"join": {
            "pattern": "^JOIN (?P<player>\w+)$",
            "embed": True,
            "message": "{player} joined",
            "embed_style": {"color": "#57F287", "title": "Joined"},
            "webhook": {"name": "TargetCS"},
        }}))
        output = legacy["in"]["custom_triggers"][0]["output"]
        self.assertEqual(output["format"], "embed")
        self.assertEqual(output["message"]["content"], "{player} joined")
        self.assertEqual(output["embed"]["title"], "Joined")
        self.assertEqual(output["embed"]["color"], "#57F287")
        self.assertEqual(output["sender"]["name"], "TargetCS")

    def test_unified_output_normalizes_legacy_preset_embed_and_webhook(self):
        output = normalize_event_output("kick", {
            "format": "embed",
            "message": "{player} was kicked",
            "embed_style": {"title": "Kick", "color": "#FF0000", "footer": "TargetCS"},
            "webhook": {"name": "{player}", "icon": "https://example.com/{player}.png"},
        })
        self.assertEqual(output["format"], "embed")
        self.assertEqual(output["message"]["content"], "{player} was kicked")
        self.assertEqual(output["embed"]["footer"], {"text": "TargetCS"})
        self.assertEqual(output["sender"], {
            "mode": "webhook", "name": "{player}", "avatar_url": "https://example.com/{player}.png"
        })

    def test_panel_sender_overrides_legacy_preset_sender(self):
        output = normalize_event_output("join", {
            "format": "embed", "webhook": {"name": "Preset"},
            "embed_style": {"title": "Joined"},
        }, {"event_senders": {"join": {"mode": "bot"}}})
        self.assertEqual(output["sender"], {"mode": "bot"})
        self.assertEqual(output["embed"]["title"], "Joined")

    def test_chat_legacy_options_normalize_to_shared_output(self):
        output = normalize_event_output("chat", binding={
            "chat_in_options": {
                "format": "embed", "sender": "named", "template": "**{player}:** {message}",
                "title": "Game chat", "color": "#5865F2", "name": "TargetCS", "icon": "https://example.com/a.png",
            }
        })
        self.assertEqual(output["format"], "embed")
        self.assertEqual(output["message"]["content"], "**{player}:** {message}")
        self.assertEqual(output["embed"]["title"], "Game chat")
        self.assertEqual(output["embed"]["color"], "#5865F2")
        self.assertEqual(output["sender"], {
            "mode": "webhook", "name": "TargetCS", "avatar_url": "https://example.com/a.png"
        })

    def test_canonical_output_overrides_legacy_values_per_property(self):
        output = normalize_event_output("join", {
            "format": "embed", "message": "legacy",
            "embed_style": {"title": "Legacy", "color": "#FF0000"},
            "webhook": {"name": "Legacy sender"},
        }, {
            "adapter_config": {"events": {"join": {"output": {
                "format": "embed", "message": {"content": "canonical"},
                "embed": {"title": "Canonical"}, "sender": {"mode": "bot"},
            }}}}
        })
        self.assertEqual(output["message"]["content"], "canonical")
        self.assertEqual(output["embed"]["title"], "Canonical")
        self.assertEqual(output["embed"]["color"], "#FF0000")
        self.assertEqual(output["sender"], {"mode": "bot"})

    def test_normalization_does_not_mutate_input_and_is_stable(self):
        source = {"format": "embed", "embed_style": {"title": "Join"}}
        binding = {"event_senders": {"join": {"mode": "webhook", "name": "TargetCS"}}}
        first = normalize_event_output("join", source, binding)
        second = normalize_event_output("join", source, binding)
        self.assertEqual(first, second)
        self.assertNotIn("output", source)

    def test_version_1_presets_still_pass_through_unchanged(self):
        legacy = {"id": "old", "name": "Old", "out": {}, "in": {"patterns": {"join": "^j$"}}}
        self.assertIs(to_legacy(legacy), legacy)


if __name__ == "__main__":
    unittest.main()
