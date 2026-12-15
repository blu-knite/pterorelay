import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

import bot
from adapters.engine import MAX_CUSTOM_TRIGGERS, dialect_for, parse_line
from adapters.registry import get_preset, presets
from scripts.build_preset_index import PRESET_DIR, _check_overrides, validate


def dialect(triggers, game="generic"):
    return dialect_for(get_preset(game), {"in": {"custom_triggers": triggers}})


def trigger(**fields):
    return {"id": "t", "name": "T", "pattern": "re:^boss (.+) spawned$", "message": "{1}", **fields}


class EngineTests(unittest.TestCase):
    def test_numbered_and_named_captures_and_server_placeholder(self):
        d = dialect([trigger(pattern="re:^Round (?P<n>[0-9]+) on (.+)$", message="Round {n} ({1}) on {2} at {server}")])
        event = parse_line(d, "Round 3 on dust")
        self.assertEqual(event.kind, "custom")
        self.assertEqual(event.message, "Round 3 (3) on dust at {server}")
        self.assertEqual((event.custom_id, event.custom_name), ("t", "T"))

    def test_template_patterns_work_like_other_patterns(self):
        d = dialect([trigger(pattern="Changing map to {message}", message="Map: {message}")])
        self.assertEqual(parse_line(d, "Changing map to dust").message, "Map: dust")

    def test_unknown_placeholders_are_left_alone(self):
        d = dialect([trigger(message="{1} {nope}")])
        self.assertEqual(parse_line(d, "boss Ender spawned").message, "Ender {nope}")

    def test_captured_text_cannot_inject_markdown(self):
        d = dialect([trigger(message="**{1}**")])
        event = parse_line(d, "boss [free](http://evil.example) *x* de_dust2 spawned")
        self.assertEqual(event.message, "**\\[free\\]\\(http://evil.example\\) \\*x\\* de\\_dust2**")

    def test_priority_wins_over_order_and_equal_priority_keeps_order(self):
        low = trigger(id="low", pattern="re:boss", message="low")
        high = trigger(id="high", pattern="re:spawned", message="high", priority=10)
        also = trigger(id="also", pattern="re:boss", message="also")
        self.assertEqual(parse_line(dialect([low, high]), "boss spawned").custom_id, "high")
        self.assertEqual(parse_line(dialect([low, also]), "boss spawned").custom_id, "low")

    def test_disabled_and_invalid_triggers_are_skipped(self):
        d = dialect([
            trigger(id="off", enabled=False, pattern="re:boss"),
            trigger(id="bad", pattern="re:(unclosed"),
            trigger(id="two", pattern="a||b"),
            trigger(id="ok", pattern="re:boss", message="ok"),
        ])
        self.assertEqual([config["id"] for config, _ in d.custom_triggers], ["ok"])

    def test_option_values_fall_back_to_safe_defaults(self):
        d = dialect([trigger(pattern="re:boss", format="bogus", destination="elsewhere", color="red", cooldown=99999, priority="x")])
        event = parse_line(d, "boss")
        self.assertEqual((event.custom_format, event.custom_destination, event.custom_color, event.custom_cooldown),
                         ("embed", "chat", None, 3600))
        d = dialect([trigger(pattern="re:boss", format="webhook", destination="notification", color="#112233")])
        event = parse_line(d, "boss")
        self.assertEqual((event.custom_format, event.custom_destination, event.custom_color),
                         ("webhook", "notification", "#112233"))

    def test_trigger_count_is_limited(self):
        many = [trigger(id=f"t{index}", pattern=f"re:^x{index}$") for index in range(MAX_CUSTOM_TRIGGERS + 10)]
        self.assertEqual(len(dialect(many).custom_triggers), MAX_CUSTOM_TRIGGERS)
        self.assertEqual(len(dialect_for(get_preset("generic"), {"in": {"custom_triggers": {"id": "x"}}}).custom_triggers), 0)

    def test_builtin_events_win_over_custom_triggers(self):
        d = dialect([trigger(pattern="re:hi")], game="minecraft-java")
        self.assertEqual(parse_line(d, "[12:00:02] [Server thread/INFO]: <Steve> hi").kind, "chat")


def fake_binding(d, **extra):
    return {"id": "b1", "dialect": d, "chat_channel_id": "10", "guild_id": "g1", **extra}


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def relay(self, d, lines):
        deliver = AsyncMock()
        with (
            patch.object(bot, "PLAYER_TRACKERS", {}),
            patch.object(bot, "deliver_game_event", deliver),
        ):
            delivered, _ = await bot.relay_console_lines("abcd1234", [fake_binding(d)], lines)
        return delivered, deliver

    async def test_identical_messages_within_the_window_are_posted_once(self):
        d = dialect([trigger(pattern="re:^map (.+)$")])
        with patch.object(bot, "CUSTOM_TRIGGER_LAST_SENT", {}), patch.object(bot, "CUSTOM_TRIGGER_LAST_TEXT", {}):
            delivered, _ = await self.relay(d, ["map dust", "map dust", "map aztec"])
        self.assertEqual(delivered, 2)

    async def test_identical_message_is_posted_again_after_the_window(self):
        d = dialect([trigger(pattern="re:^map (.+)$")])
        with patch.object(bot, "CUSTOM_TRIGGER_LAST_SENT", {}), patch.object(bot, "CUSTOM_TRIGGER_LAST_TEXT", {}) as seen:
            await self.relay(d, ["map dust"])
            key = next(iter(seen))
            seen[key] = (seen[key][0], seen[key][1] - bot.CUSTOM_DEDUPE_SECONDS - 1)
            delivered, _ = await self.relay(d, ["map dust"])
        self.assertEqual(delivered, 1)

    async def test_cooldown_drops_different_messages_too(self):
        d = dialect([trigger(pattern="re:^map (.+)$", cooldown=60)])
        with patch.object(bot, "CUSTOM_TRIGGER_LAST_SENT", {}), patch.object(bot, "CUSTOM_TRIGGER_LAST_TEXT", {}):
            delivered, _ = await self.relay(d, ["map dust", "map aztec"])
        self.assertEqual(delivered, 1)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.chat = MagicMock(spec=discord.TextChannel)
        self.chat.send = AsyncMock()
        self.notify = MagicMock(spec=discord.TextChannel)
        self.notify.send = AsyncMock()
        self.relay = SimpleNamespace(post_event=AsyncMock(), post_custom=AsyncMock())
        channels = {10: self.chat, 20: self.notify}
        self.patches = [
            patch.object(bot.bot, "get_channel", side_effect=lambda channel_id: channels.get(channel_id)),
            patch.object(bot, "configured_servers", return_value={"abcd1234": "My Server"}),
            patch.object(bot, "AGENT_GUILDS", {"g1": {"locale": "en"}}),
            patch.object(bot, "CHAT_RELAY", self.relay),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    async def deliver(self, binding_extra=None, **fields):
        d = dialect([trigger(pattern="re:^boss (.+)$", message="{1} on {server}", **fields)])
        event = parse_line(d, "boss Ender")
        await bot.deliver_game_event("abcd1234", fake_binding(d, **(binding_extra or {})), event)

    async def test_embed_goes_to_the_chat_channel_with_the_server_name(self):
        await self.deliver(color="#112233")
        self.relay.post_event.assert_awaited_once_with(self.chat, "Ender on My Server", 0x112233)

    async def test_plain_text_is_sent_without_mentions(self):
        await self.deliver(format="plain")
        self.assertEqual(self.chat.send.await_args.args, ("Ender on My Server",))
        self.assertEqual(self.chat.send.await_args.kwargs["allowed_mentions"].everyone, False)

    async def test_webhook_format_posts_as_the_trigger_name(self):
        await self.deliver(format="webhook")
        self.relay.post_custom.assert_awaited_once_with(self.chat, "T", "Ender on My Server")

    async def test_notification_destination_uses_the_notification_channel(self):
        await self.deliver(binding_extra={"notification_channel_id": "20"}, destination="notification")
        self.relay.post_event.assert_awaited_once()
        self.assertIs(self.relay.post_event.await_args.args[0], self.notify)

    async def test_notification_destination_falls_back_to_the_chat_channel(self):
        await self.deliver(destination="notification")
        self.assertIs(self.relay.post_event.await_args.args[0], self.chat)


class ValidatorTests(unittest.TestCase):
    def errors(self, triggers):
        return _check_overrides({"in": {"custom_triggers": triggers}})

    def good(self, **fields):
        return {"id": "round-start", "name": "Round", "pattern": "re:Round (\\d+)", "message": "{1}", **fields}

    def test_valid_triggers_pass(self):
        self.assertEqual(self.errors([self.good(format="webhook", destination="notification", color="#AABBCC", cooldown=5, priority=-3, enabled=True)]), [])

    def test_problems_are_reported(self):
        cases = {
            "unknown fields": self.good(colour="#fff"),
            "used twice": None,
            "does not compile": self.good(pattern="re:(x"),
            "single pattern": self.good(pattern="a||b"),
            "format must be": self.good(format="rich"),
            "destination must be": self.good(destination="dm"),
            "color must be": self.good(color="blue"),
            "cooldown must be": self.good(cooldown=-1),
            "priority must be": self.good(priority=1.5),
            "id must be": self.good(id="Bad Id"),
        }
        for expected, item in cases.items():
            triggers = [self.good(), self.good()] if item is None else [item]
            with self.subTest(expected):
                self.assertTrue(any(expected in error for error in self.errors(triggers)), self.errors(triggers))

    def test_not_a_list_is_rejected(self):
        self.assertTrue(self.errors({"id": "x"}))


class PackTests(unittest.TestCase):
    PACK = PRESET_DIR / "counter-strike-round-events.json"

    def test_pack_is_valid(self):
        self.assertEqual(validate(self.PACK, set(presets())), [])

    def test_pack_renders_the_expected_messages(self):
        overrides = json.loads(self.PACK.read_text(encoding="utf-8"))["overrides"]
        d = dialect_for(get_preset("source"), overrides)
        prefix = "L 12/16/2026 - 18:22:49: "
        steve = '"Steve<2><STEAM_0:1:1234><TERRORIST>"'
        expected = {
            'Started map "de_dust2" (CRC "-123")': ("map-change", "🗺️ Map changed to **de\\_dust2** on {server}"),
            'World triggered "Round_Start"': ("round-start", "🏁 A new round has started on {server}"),
            'Team "CT" triggered "CTs_Win" (CT "5") (T "3")': ("ct-win", "🔵 Counter-Terrorists win the round"),
            'Team "TERRORIST" triggered "Terrorists_Win" (CT "5") (T "4")': ("t-win", "🟠 Terrorists win the round"),
            f"{steve} triggered \"Planted_The_Bomb\"": ("bomb-planted", "💣 **Steve** planted the bomb"),
            f"{steve} triggered \"Defused_The_Bomb\"": ("bomb-defused", "🛠️ **Steve** defused the bomb"),
            'Team "TERRORIST" triggered "Target_Bombed" (CT "5") (T "3")': ("bomb-exploded", "💥 The bomb exploded"),
        }
        for line, (trigger_id, message) in expected.items():
            with self.subTest(trigger_id):
                event = parse_line(d, prefix + line)
                self.assertEqual((event.custom_id, event.message), (trigger_id, message))
        self.assertEqual(parse_line(d, prefix + f'{steve} say "hi"').kind, "chat")


if __name__ == "__main__":
    unittest.main()
