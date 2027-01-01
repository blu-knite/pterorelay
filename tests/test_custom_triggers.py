import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from handlers import client as m_client
from handlers import console as m_console
from handlers import game_chat as m_chat
from utils import access as m_access
from utils import state as m_state
from config_helpers import isolate_config, temp_config
from adapters.engine import MAX_CUSTOM_TRIGGERS, dialect_for, parse_line
from adapters.registry import get_preset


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

    def test_legacy_destination_is_ignored_and_output_format_is_preserved(self):
        d = dialect([trigger(pattern="re:boss", format="bogus", destination="elsewhere", color="red", cooldown=99999, priority="x")])
        event = parse_line(d, "boss")
        self.assertEqual((event.custom_format, event.custom_color, event.custom_cooldown),
                         ("embed", None, 3600))
        d = dialect([trigger(pattern="re:boss", format="webhook", destination="notification", color="#112233")])
        event = parse_line(d, "boss")
        self.assertEqual((event.custom_format, event.custom_color, event.custom_id),
                         ("webhook", "#112233", "t"))
        self.assertFalse(hasattr(event, "custom_destination"))

    def test_trigger_count_is_limited(self):
        many = [trigger(id=f"t{index}", pattern=f"re:^x{index}$") for index in range(MAX_CUSTOM_TRIGGERS + 10)]
        self.assertEqual(len(dialect(many).custom_triggers), MAX_CUSTOM_TRIGGERS)
        self.assertEqual(len(dialect_for(get_preset("generic"), {"in": {"custom_triggers": {"id": "x"}}}).custom_triggers), 0)

    def test_builtin_events_win_over_custom_triggers(self):
        d = dialect([trigger(pattern="re:hi")], game="minecraft-java")
        self.assertEqual(parse_line(d, "[12:00:02] [Server thread/INFO]: <Steve> hi").kind, "chat")


def fake_binding(d, **extra):
    channels = {"chat": "10", "join": "10", "leave": "10", "death": "10",
                "advancement": "10", "broadcast": "10", "server_ready": "10", "server_stop": "10",
                "server_status": "10", "t": "10"}
    return {"id": "b1", "dialect": d, "event_channels": channels, "guild_id": "g1", **extra}


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def relay(self, d, lines):
        deliver = AsyncMock()
        with (
            patch.object(m_console, "PLAYER_TRACKERS", {}),
            patch.object(m_chat, "deliver_game_event", deliver),
        ):
            delivered, _ = await m_console.relay_console_lines("abcd1234", [fake_binding(d)], lines)
        return delivered, deliver

    async def test_identical_messages_within_the_window_are_posted_once(self):
        d = dialect([trigger(pattern="re:^map (.+)$")])
        with patch.object(m_chat, "CUSTOM_TRIGGER_LAST_SENT", {}), patch.object(m_chat, "CUSTOM_TRIGGER_LAST_TEXT", {}):
            delivered, _ = await self.relay(d, ["map dust", "map dust", "map aztec"])
        self.assertEqual(delivered, 2)

    async def test_identical_message_is_posted_again_after_the_window(self):
        d = dialect([trigger(pattern="re:^map (.+)$")])
        with patch.object(m_chat, "CUSTOM_TRIGGER_LAST_SENT", {}), patch.object(m_chat, "CUSTOM_TRIGGER_LAST_TEXT", {}) as seen:
            await self.relay(d, ["map dust"])
            key = next(iter(seen))
            seen[key] = (seen[key][0], seen[key][1] - m_chat.CUSTOM_DEDUPE_SECONDS - 1)
            delivered, _ = await self.relay(d, ["map dust"])
        self.assertEqual(delivered, 1)

    async def test_cooldown_drops_different_messages_too(self):
        d = dialect([trigger(pattern="re:^map (.+)$", cooldown=60)])
        with patch.object(m_chat, "CUSTOM_TRIGGER_LAST_SENT", {}), patch.object(m_chat, "CUSTOM_TRIGGER_LAST_TEXT", {}):
            delivered, _ = await self.relay(d, ["map dust", "map aztec"])
        self.assertEqual(delivered, 1)


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.chat = MagicMock(spec=discord.TextChannel)
        self.chat.send = AsyncMock()
        self.notify = MagicMock(spec=discord.TextChannel)
        self.notify.send = AsyncMock()
        self.relay = SimpleNamespace(post_event=AsyncMock(), post_custom=AsyncMock(), post_embed=AsyncMock(),
                                     post_plain=AsyncMock(), post_bot=AsyncMock(), post_chat_text=AsyncMock(), post_chat=AsyncMock())
        channels = {10: self.chat, 20: self.notify}
        isolate_config(self)
        self.patches = [
            patch.object(m_client.bot, "get_channel", side_effect=lambda channel_id: channels.get(channel_id)),
            patch.object(m_access, "configured_servers", return_value={"abcd1234": "My Server"}),
            patch.object(m_state, "AGENT_GUILDS", {"g1": {"locale": "en"}}),
            patch.object(m_chat, "CHAT_RELAY", self.relay),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    async def deliver(self, binding_extra=None, pattern="re:^boss (.+)$", line="boss Ender", **fields):
        d = dialect([trigger(pattern=pattern, message="{1} on {server}", **fields)])
        event = parse_line(d, line)
        # These tests send through the webhook; a custom event without a sender choice is sent by the bot.
        senders = {"T": {"mode": "webhook"}, **(binding_extra or {}).pop("event_senders", {})}
        await m_chat.deliver_game_event("abcd1234", fake_binding(d, event_senders=senders, **(binding_extra or {})), event)

    async def test_embed_goes_to_the_chat_channel_with_the_server_name(self):
        await self.deliver(color="#112233")
        channel, embed = self.relay.post_embed.await_args.args
        self.assertIs(channel, self.chat)
        self.assertEqual((embed.description, embed.colour.value), ("Ender on My Server", 0x112233))

    async def test_custom_trigger_uses_its_own_channel_id(self):
        await self.deliver(event_channels={"t": "20"}, color="#112233")
        channel, embed = self.relay.post_embed.await_args.args
        self.assertIs(channel, self.notify)
        self.assertEqual(embed.description, "Ender on My Server")

    async def test_embed_fields_fill_from_the_line_and_skip_missing_values(self):
        await self.deliver(
            pattern="re:^boss (?P<reporter>\\S+) (?P<reporter_steamid>\\S+) (?P<map>\\S+)$",
            line="boss Ender STEAM_0:1:2 de_dust2",
            embed_style={"fields": [
                {"name": "Map", "value": "{map}", "inline": True},
                {"name": "Reporter", "value": "**{reporter}**\\n{reporter_steamid}", "inline": False},
                {"name": "Server IP", "value": "{server_ip}", "inline": False},
            ]},
        )
        _, embed = self.relay.post_embed.await_args.args
        self.assertEqual([field.name for field in embed.fields], ["Map", "Reporter"])
        self.assertEqual(embed.fields[0].value, "de_dust2")
        self.assertTrue(embed.fields[0].inline)
        self.assertEqual(embed.fields[1].value, "**Ender**\nSTEAM_0:1:2")

    async def test_built_in_event_can_be_sent_by_webhook_with_name_and_icon(self):
        binding = fake_binding(dialect([]), event_senders={
            "join": {"mode": "webhook", "name": "{server} Bot", "icon": "https://img.example/bot.png"}})
        event = SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None, kind="join", player="Ender", message=None)
        await m_chat.deliver_game_event("abcd1234", binding, event)
        self.assertEqual(self.relay.post_embed.await_args.kwargs["username"], "My Server Bot")
        self.assertEqual(self.relay.post_embed.await_args.kwargs["avatar_url"], "https://img.example/bot.png")

    async def test_game_chat_can_use_a_named_webhook_with_name_and_icon(self):
        self.relay.post_chat_text = AsyncMock()
        binding = fake_binding(dialect([]), chat_in_options={
            "sender": "named", "name": "CS 1.6 Chat", "icon": "https://img.example/cs.png"})
        await m_chat.deliver_game_event("abcd1234", binding,
                                        SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None,
                                                        kind="chat", player="Ender", message="hi", rank=None))
        kwargs = self.relay.post_chat_text.await_args.kwargs
        self.assertEqual((kwargs["username"], kwargs["avatar_url"]), ("CS 1.6 Chat", "https://img.example/cs.png"))
        self.assertEqual(self.relay.post_chat_text.await_args.args[2], "**Ender:** hi")

    async def test_named_webhook_defaults_to_the_player_in_the_text(self):
        from handlers.game_chat import chat_in_options
        options = chat_in_options({"chat_in_options": {"sender": "named", "name": "  X  ", "icon": ""}})
        self.assertEqual((options["sender"], options["template"], options["name"], options["icon"]),
                         ("named", "**{player}:** {message}", "X", None))

    async def test_game_chat_can_be_sent_by_the_bot(self):
        self.relay.post_bot = AsyncMock()
        self.relay.post_chat = AsyncMock()
        binding = fake_binding(dialect([]), chat_in_options={"sender": "bot"})
        await m_chat.deliver_game_event("abcd1234", binding,
                                        SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None, kind="chat", player="Ender", message="hi", rank=None))
        self.assertEqual(self.relay.post_bot.await_args.kwargs["text"], "**Ender:** hi")
        self.relay.post_chat.assert_not_awaited()

    async def test_game_chat_defaults_to_the_player_identity_and_plain_text(self):
        self.relay.post_chat = AsyncMock()
        event = SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None, kind="chat", player="Ender", message="hi", rank=None)
        await m_chat.deliver_game_event("abcd1234", fake_binding(dialect([])), event)
        self.relay.post_chat.assert_awaited_once()

    async def test_game_chat_can_be_an_embed_with_a_colour_and_title(self):
        self.relay.post_chat = AsyncMock()
        binding = fake_binding(dialect([]), chat_in_options={"format": "embed", "title": "Chat", "color": "#112233"})
        await m_chat.deliver_game_event("abcd1234", binding,
                                        SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None, kind="chat", player="Ender", message="hi *there*", rank=None))
        _, embed = self.relay.post_embed.await_args.args
        self.assertEqual(embed.title, "Chat")
        self.assertEqual(embed.colour.value, 0x112233)
        self.assertEqual(embed.description, "hi \\*there\\*")
        self.relay.post_chat.assert_not_awaited()

    async def test_game_chat_template_is_applied_with_escaped_values(self):
        self.relay.post_chat_text = AsyncMock()
        binding = fake_binding(dialect([]), chat_in_options={"template": "**{player}:** {message}"})
        await m_chat.deliver_game_event("abcd1234", binding,
                                        SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None, kind="chat", player="Ender", message="*bold*", rank=None))
        args = self.relay.post_chat_text.await_args.args
        self.assertEqual(args[2], "**Ender:** \\*bold\\*")

    async def test_chat_template_without_the_message_falls_back_to_the_default(self):
        from handlers.game_chat import chat_in_options
        self.assertEqual(chat_in_options({"chat_in_options": {"template": "{player} said"}})["template"], "{message}")

    async def test_built_in_event_is_sent_as_the_bot_by_default(self):
        binding = fake_binding(dialect([]))
        event = SimpleNamespace(custom_format=None, custom_captures=None, custom_name=None, kind="join", player="Ender", message=None)
        await m_chat.deliver_game_event("abcd1234", binding, event)
        self.relay.post_event.assert_awaited_once()
        self.relay.post_embed.assert_not_awaited()

    async def test_embed_style_and_webhook_identity_are_rendered(self):
        await self.deliver(pattern="re:^boss (?P<player>.+)$",
            color="#112233",
            embed_style={"title": "Boss: {message}", "footer": "on {server}", "thumbnail": "https://img.example/{player}.png"},
            webhook={"name": "{player} the Boss", "icon": "https://img.example/{player}.png"},
        )
        _, embed = self.relay.post_embed.await_args.args
        self.assertEqual(embed.title, "Boss: Ender on My Server")
        self.assertEqual(embed.footer.text, "on My Server")
        self.assertEqual(embed.thumbnail.url, "https://img.example/Ender.png")
        self.assertEqual(self.relay.post_embed.await_args.kwargs["username"], "Ender the Boss")
        self.assertEqual(self.relay.post_embed.await_args.kwargs["avatar_url"], "https://img.example/Ender.png")

    async def test_plain_text_is_sent_without_mentions(self):
        await self.deliver(format="plain", event_senders={"T": {"mode": "bot"}})
        self.assertEqual(self.relay.post_bot.await_args.kwargs["text"], "Ender on My Server")

    async def test_webhook_format_posts_as_the_trigger_name(self):
        await self.deliver(format="webhook")
        self.relay.post_custom.assert_awaited_once_with(self.chat, "T", "Ender on My Server", avatar_url=None)

    async def test_event_channel_setting_routes_the_event(self):
        with temp_config({"servers": {"abcd1234": {"event_channels": {"T": "20"}}}}):
            await self.deliver()
        self.assertIs(self.relay.post_embed.await_args.args[0], self.notify)

    async def test_event_without_its_own_channel_uses_the_chat_channel(self):
        with temp_config({"servers": {"abcd1234": {"event_channels": {"other": "20"}}}}):
            await self.deliver()
        self.assertIs(self.relay.post_embed.await_args.args[0], self.chat)


if __name__ == "__main__":
    unittest.main()
