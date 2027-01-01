import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
from handlers import client as m_client
from handlers import console as m_console
from handlers import game_chat as m_chat
from handlers import heartbeat as m_heartbeat
from handlers import status as m_status
from utils import panel_api as m_panel
from utils import state as m_state
import aiohttp
import discord
from adapters.engine import GameEvent
from adapters.registry import resolve
from chat_relay import event_color, webhook_username

from config_helpers import install_default_config, temp_config

install_default_config()


def fake_message(content="hello", channel_id=555, guild_id=777):
    author = SimpleNamespace(id=42, bot=False, display_name="Ana")
    return SimpleNamespace(
        author=author, webhook_id=None, guild=SimpleNamespace(id=guild_id), channel=SimpleNamespace(id=channel_id),
        clean_content=content, attachments=[], stickers=[], add_reaction=AsyncMock(),
    )


def binding(**overrides):
    data = {
        "chat_enabled": True, "discord_guild_id": "777", "guild_id": 1,
        "dialect": resolve("minecraft-java"), "event_colors": None,
        "event_channels": {"chat": "555", "join": "555", "leave": "555", "death": "555",
                           "advancement": "555", "broadcast": "555", "server_ready": "555", "server_stop": "555"},
    }
    data.update(overrides)
    return data


class OnMessageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = SimpleNamespace(chat=AsyncMock(), logs=AsyncMock())
        self.patches = [
            patch.object(m_state, "AGENT_CLIENT", self.client),
            patch.object(m_state, "AGENT_SERVER_UUIDS", {"abcd1234": "abcd1234-0000-0000-0000-000000000000"}),
            patch.object(m_panel, "get_http_session", AsyncMock()),
        ]
        for item in self.patches:
            item.start()

    async def asyncTearDown(self):
        for item in reversed(self.patches):
            item.stop()

    async def test_message_in_linked_channel_is_sent_as_tellraw(self):
        with patch.object(m_state, "AGENT_BINDINGS", {"abcd1234": [binding()]}):
            await m_chat.on_message(fake_message("**hi** there"))
        self.client.chat.assert_awaited_once()
        _, uuid, commands, actor = self.client.chat.await_args.args
        self.assertEqual(uuid, "abcd1234-0000-0000-0000-000000000000")
        self.assertEqual(actor.guild_id, "777")
        components = json.loads(commands[0][len("tellraw @a "):])
        self.assertEqual(components[-1]["text"], ": hi there")

    async def test_other_channel_and_disabled_chat_are_ignored(self):
        for bindings in (
            [binding(event_channels={"chat": "999"})],
            [binding(chat_enabled=False)],
        ):
            with patch.object(m_state, "AGENT_BINDINGS", {"abcd1234": bindings}):
                await m_chat.on_message(fake_message())
        self.client.chat.assert_not_awaited()

    async def test_disabled_chat_out_feature_is_respected(self):
        with patch.object(m_state, "AGENT_BINDINGS", {"abcd1234": [binding(disabled_features=["chat_out"])]}):
            await m_chat.on_message(fake_message())
        self.client.chat.assert_not_awaited()

    async def test_bot_and_webhook_messages_are_ignored(self):
        message = fake_message()
        message.webhook_id = 1
        with patch.object(m_state, "AGENT_BINDINGS", {"abcd1234": [binding()]}):
            await m_chat.on_message(message)
        self.client.chat.assert_not_awaited()

    async def test_failure_adds_warning_reaction(self):
        self.client.chat.side_effect = aiohttp.ClientError("down")
        message = fake_message()
        with patch.object(m_state, "AGENT_BINDINGS", {"abcd1234": [binding()]}):
            await m_chat.on_message(message)
        message.add_reaction.assert_awaited_once_with("⚠️")


class ConsoleRelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_new_console_lines_are_parsed_and_delivered(self):
        client = SimpleNamespace(logs=AsyncMock(side_effect=[
            ["[12:00:00] [Server thread/INFO]: old line"],
            ["[12:00:00] [Server thread/INFO]: old line",
             "[12:00:01] [Server thread/INFO]: Steve joined the game",
             "[12:00:02] [Server thread/INFO]: <Steve> hi"],
        ]))
        deliver = AsyncMock()
        with (
            patch.object(m_state, "AGENT_CLIENT", client),
            patch.object(m_state, "AGENT_SERVER_UUIDS", {"abcd1234": "uuid"}),
            patch.object(m_panel, "get_http_session", AsyncMock()),
            patch.object(m_console, "CONSOLE_TAILERS", {}),
            patch.object(m_console, "PLAYER_TRACKERS", {}),
            patch.object(m_status, "STATUS_CACHE", {}),
            patch.object(m_chat, "deliver_game_event", deliver),
        ):
            await m_console.relay_server_console("abcd1234", [binding()])
            deliver.assert_not_awaited()
            await m_console.relay_server_console("abcd1234", [binding()])
            kinds = [call.args[2].kind for call in deliver.await_args_list]
            self.assertEqual(kinds, ["join", "chat"])
            self.assertEqual(m_console.PLAYER_TRACKERS["abcd1234"].names, ["Steve"])

    async def test_disabled_event_kinds_are_not_delivered_but_players_tracked(self):
        client = SimpleNamespace(logs=AsyncMock(side_effect=[
            [],
            ["[12:00:01] [Server thread/INFO]: Steve joined the game", "[12:00:02] [Server thread/INFO]: <Steve> hi"],
        ]))
        deliver = AsyncMock()
        with (
            patch.object(m_state, "AGENT_CLIENT", client),
            patch.object(m_state, "AGENT_SERVER_UUIDS", {"abcd1234": "uuid"}),
            patch.object(m_panel, "get_http_session", AsyncMock()),
            patch.object(m_console, "CONSOLE_TAILERS", {}),
            patch.object(m_console, "PLAYER_TRACKERS", {}),
            patch.object(m_status, "STATUS_CACHE", {}),
            patch.object(m_chat, "deliver_game_event", deliver),
        ):
            disabled = binding(disabled_features=["join_leave"])
            await m_console.relay_server_console("abcd1234", [disabled])
            await m_console.relay_server_console("abcd1234", [disabled])
            self.assertEqual(m_console.PLAYER_TRACKERS["abcd1234"].names, ["Steve"])
        self.assertEqual([call.args[2].kind for call in deliver.await_args_list], ["chat"])

    async def test_offline_server_is_not_polled(self):
        client = SimpleNamespace(logs=AsyncMock())
        with (
            patch.object(m_state, "AGENT_CLIENT", client),
            patch.object(m_status, "STATUS_CACHE", {"abcd1234": (0, {"current_state": "offline"})}),
            patch.object(m_console, "CONSOLE_TAILERS", {}),
            patch.object(m_console, "PLAYER_TRACKERS", {}),
        ):
            await m_console.relay_server_console("abcd1234", [binding()])
        client.logs.assert_not_awaited()

    async def test_server_lifecycle_events_use_independent_event_channels(self):
        channel = discord.TextChannel.__new__(discord.TextChannel)
        relay = SimpleNamespace(post_event=AsyncMock(), post_bot=AsyncMock(), post_chat_text=AsyncMock(), post_embed=AsyncMock(), post_plain=AsyncMock(), post_custom=AsyncMock())
        looked_up = []
        config = binding(
            event_channels={"server_ready": "999", "server_stop": "998"},
        )
        with (
            temp_config({}),
            patch.object(m_client.bot, "get_channel", lambda channel_id: looked_up.append(str(channel_id)) or channel),
            patch.object(m_chat, "CHAT_RELAY", relay),
        ):
            await m_chat.deliver_game_event("abcd1234", config, GameEvent("server_ready"))
            await m_chat.deliver_game_event("abcd1234", config, GameEvent("server_stop"))
        self.assertEqual(looked_up, ["999", "998"])
        self.assertEqual(relay.post_bot.await_count + relay.post_event.await_count, 2)

    async def test_chat_event_uses_webhook_identity(self):
        channel = discord.TextChannel.__new__(discord.TextChannel)
        relay = SimpleNamespace(post_chat=AsyncMock(), post_event=AsyncMock(), post_bot=AsyncMock(), post_chat_text=AsyncMock(), post_embed=AsyncMock(), post_plain=AsyncMock(), post_custom=AsyncMock())
        with (
            patch.object(m_client.bot, "get_channel", lambda _id: channel),
            patch.object(m_chat, "CHAT_RELAY", relay),
        ):
            await m_chat.deliver_game_event("abcd1234", binding(), GameEvent("chat", "Steve", "hi"))
            await m_chat.deliver_game_event("abcd1234", binding(), GameEvent("join", "Steve"))
            await m_chat.deliver_game_event("abcd1234", binding(), GameEvent("broadcast", None, "Restart *soon*"))
            await m_chat.deliver_game_event("abcd1234", binding(), GameEvent("advancement", "Steve", "Stone Age"))
        broadcast, advancement = relay.post_event.await_args_list[-2:]
        self.assertEqual(broadcast.args[1:], (r"📢 Restart \*soon\*", 0xEB459E))
        self.assertIn("Stone Age", advancement.args[1])
        self.assertEqual(advancement.args[2], 0xFEE75C)
        relay.post_chat.assert_awaited_once_with(
            channel, "Steve", "hi", rank=None, avatar_url="https://mc-heads.net/avatar/Steve/64"
        )
        text, color = relay.post_event.await_args_list[0].args[1:]
        self.assertIn("Steve", text)
        self.assertEqual(color, 0x57F287)


if __name__ == "__main__":
    unittest.main()


class HeartbeatLoggingTests(unittest.IsolatedAsyncioTestCase):
    async def test_network_blips_warn_and_only_repeated_failures_are_errors(self):
        client = SimpleNamespace(heartbeat=AsyncMock(side_effect=aiohttp.ClientOSError(104, "Connection reset by peer")))
        with (
            patch.object(m_state, "AGENT_CLIENT", client),
            patch.object(m_heartbeat, "HEARTBEAT_FAILURES", 0),
            patch.object(m_panel, "get_http_session", AsyncMock()),
            patch.object(m_client.bot, "is_ready", lambda: True),
            patch.object(type(m_client.bot), "guilds", new=[]),
            self.assertLogs("ptero-bot", level="WARNING") as logs,
        ):
            for _ in range(3):
                await m_heartbeat.sync_agent_heartbeat.coro()
        levels = [record.levelname for record in logs.records]
        self.assertEqual(levels, ["WARNING", "WARNING", "ERROR"])
        self.assertTrue(all(record.exc_info is None for record in logs.records))


class RelayHardeningTests(unittest.IsolatedAsyncioTestCase):
    async def test_game_chat_markdown_is_escaped(self):
        from chat_relay import ChatRelay

        relay = ChatRelay(SimpleNamespace(user=SimpleNamespace(id=1)))
        relay.webhook_for = AsyncMock(return_value=None)
        channel = SimpleNamespace(send=AsyncMock(), name="chat")
        await relay.post_chat(channel, "Steve", "[free nitro](https://evil.example) **bold**")
        content = channel.send.await_args.args[0]
        self.assertIn("\[free nitro](", content)  # an escaped "[" is no longer a masked link
        self.assertIn("\*\*bold\*\*", content)

    async def test_avatar_url_encodes_player_names(self):
        channel = discord.TextChannel.__new__(discord.TextChannel)
        relay = SimpleNamespace(post_chat=AsyncMock(), post_event=AsyncMock(), post_bot=AsyncMock(), post_chat_text=AsyncMock(), post_embed=AsyncMock(), post_plain=AsyncMock(), post_custom=AsyncMock())
        with patch.object(m_client.bot, "get_channel", lambda _id: channel), patch.object(m_chat, "CHAT_RELAY", relay):
            await m_chat.deliver_game_event("abcd1234", binding(), GameEvent("chat", "a/../b?x", "hi"))
        self.assertTrue(relay.post_chat.await_args.kwargs["avatar_url"].endswith("/avatar/a%2F..%2Fb%3Fx/64"))


class ConsoleBatchTests(unittest.IsolatedAsyncioTestCase):
    def patches(self, client):
        servers = {"aaaa0001": "uuid-1", "aaaa0002": "uuid-2", "aaaa0003": "uuid-3"}
        return [
            patch.object(m_state, "AGENT_CLIENT", client),
            patch.object(m_state, "AGENT_SERVER_UUIDS", servers),
            patch.object(m_state, "AGENT_BINDINGS", {sid: [binding()] for sid in servers}),
            patch.object(m_panel, "get_http_session", AsyncMock()),
            patch.object(m_console, "CONSOLE_TAILERS", {}),
            patch.object(m_console, "PLAYER_TRACKERS", {}),
            patch.object(m_status, "STATUS_CACHE", {}),
            patch.object(m_console, "CONSOLE_RELAY_TARGETS", set()),
            patch.object(m_console, "CONSOLE_BATCH_SUPPORTED", True),
            patch.object(m_console, "CONSOLE_MODE", "poll"),
        ]

    async def test_all_relayed_consoles_are_read_in_one_request(self):
        client = SimpleNamespace(
            logs_batch=AsyncMock(return_value={"uuid-1": ["a"], "uuid-2": ["b"], "uuid-3": ["c"]}),
            logs=AsyncMock(),
        )
        active = self.patches(client)
        for item in active:
            item.start()
        try:
            await m_console.relay_console_events.coro()
        finally:
            for item in reversed(active):
                item.stop()
        client.logs_batch.assert_awaited_once()
        self.assertEqual(sorted(client.logs_batch.await_args.args[1]), ["uuid-1", "uuid-2", "uuid-3"])
        client.logs.assert_not_awaited()

    async def test_older_panel_falls_back_to_one_request_per_server(self):
        not_found = aiohttp.ClientResponseError(SimpleNamespace(real_url="x"), (), status=404)
        client = SimpleNamespace(logs_batch=AsyncMock(side_effect=not_found), logs=AsyncMock(return_value=[]))
        active = self.patches(client)
        for item in active:
            item.start()
        try:
            await m_console.relay_console_events.coro()
            self.assertFalse(m_console.CONSOLE_BATCH_SUPPORTED)
        finally:
            for item in reversed(active):
                item.stop()
        self.assertEqual(client.logs.await_count, 3)


class DiagnosticsTests(unittest.TestCase):
    def test_problems_are_reported_with_server_uuid_and_kept_since(self):
        bindings = {
            "aaaa0001": [binding(event_channels={})],
            "aaaa0002": [binding(event_channels={"chat": "555"})],
        }
        with (
            patch.object(m_state, "AGENT_BINDINGS", bindings),
            patch.object(m_state, "AGENT_SERVER_UUIDS", {"aaaa0001": "uuid-1", "aaaa0002": "uuid-2"}),
            patch.object(m_console, "CONSOLE_RELAY_PROBLEMS", {"aaaa0002": "ConsoleUnavailable: offline"}),
            patch.object(m_chat, "CHAT_OUT_PROBLEMS", {}),
            patch.object(m_chat, "PROBLEM_SINCE", {}),
            patch.object(m_client.bot, "get_channel", lambda _id: None),
        ):
            first = m_heartbeat.collect_diagnostics()
            second = m_heartbeat.collect_diagnostics()
        kinds = {(p["kind"], p["server"]) for p in first["problems"]}
        self.assertEqual(kinds, {("setup", "uuid-1"), ("console", "uuid-2"), ("channel", "uuid-2")})
        self.assertEqual([p["since"] for p in first["problems"]], [p["since"] for p in second["problems"]])

    def test_event_output_failures_are_exposed_as_server_scoped_diagnostics(self):
        with (
            patch.object(m_state, "AGENT_BINDINGS", {}),
            patch.object(m_state, "AGENT_SERVER_UUIDS", {"srv-1": "uuid-1"}),
            patch.object(m_console, "CONSOLE_RELAY_PROBLEMS", {}),
            patch.object(m_chat, "CHAT_OUT_PROBLEMS", {}),
            patch.object(m_chat, "EVENT_OUTPUT_PROBLEMS", {("srv-1", "join"): "Event join: Discord delivery failed"}),
            patch.object(m_chat, "PROBLEM_SINCE", {}),
        ):
            first = m_heartbeat.collect_diagnostics()
            second = m_heartbeat.collect_diagnostics()

        problem = next(item for item in first["problems"] if item["kind"] == "event_output")
        self.assertEqual(problem["server"], "uuid-1")
        self.assertEqual(problem["key"], "event_output:join")
        self.assertEqual(problem["message"], "Event join: Discord delivery failed")
        self.assertEqual(problem["since"], second["problems"][0]["since"])

    def test_bot_info_reports_identity_and_intent(self):
        info = m_heartbeat.bot_info()
        self.assertIn("message_content", info)
        self.assertTrue(info["message_content"])
