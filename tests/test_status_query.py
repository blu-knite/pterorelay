import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import discord


from components.slash_commands.general import info as m_info
from handlers import console as m_console
from handlers import game_chat as m_chat
from handlers import status as m_status
from utils import panel_api as m_panel
from utils import state as m_state
import asyncio
from adapters.engine import STATUS_MAX_TIMEOUT, dialect_for, parse_status
from adapters.registry import get_preset, resolve
from test_chat_relay import binding

MC_PREFIX = "[12:00:00] [Server thread/INFO]: "
MC_LIST = MC_PREFIX + "There are 2 of a max of 20 players online: Steve, Alex"
SRC_STATUS = 'L 12/16/2026 - 18:00:00: players : 3 humans, 0 bots (12/0 max) (not hibernating)'
ACTOR = MagicMock()


class ParseTests(unittest.TestCase):
    def test_minecraft_list_reply_gives_count_and_max(self):
        self.assertEqual(parse_status(resolve("minecraft-java"), [MC_LIST]), (2, 20))

    def test_source_status_gives_count_without_a_maximum(self):
        self.assertEqual(parse_status(resolve("source"), [SRC_STATUS]), (3, None))

    def test_newest_reply_wins(self):
        old = MC_PREFIX + "There are 1 of a max of 20 players online: Steve"
        self.assertEqual(parse_status(resolve("minecraft-java"), [old, MC_LIST]), (2, 20))

    def test_player_chat_that_quotes_the_reply_is_not_a_reply(self):
        chat = 'L 12/16/2026 - 18:00:01: "Steve<2><STEAM_0:1:1><TERRORIST>" say "players : 9 humans"'
        self.assertIsNone(parse_status(resolve("source"), [chat]))

    def test_generic_preset_has_no_status_query(self):
        self.assertIsNone(parse_status(resolve("generic"), [MC_LIST]))

    def test_built_in_status_queries_are_usable(self):
        for game in ("minecraft-java", "minecraft-bedrock", "source"):
            with self.subTest(game):
                self.assertIsNotNone(resolve(game).status_query)

    def test_invalid_status_query_is_disabled_safely(self):
        invalid = [
            {"command": "list", "pattern": "re:^There are (\\d+)", "timeout": 3},
            {"command": "a\nb", "pattern": "re:(?P<count>\\d+)"},
        ]
        for config in invalid:
            with self.subTest(config=config):
                dialect = dialect_for(get_preset("generic"), {"in": {"status": config}})
                self.assertIsNone(dialect.status_query)

    def test_status_query_timeout_is_capped_at_the_safety_limit(self):
        dialect = dialect_for(
            get_preset("generic"),
            {"in": {"status": {"command": "list", "pattern": "re:(?P<count>\\d+)", "timeout": 60}}},
        )
        self.assertIsNotNone(dialect.status_query)
        self.assertEqual(dialect.status_query[2], STATUS_MAX_TIMEOUT)


class ReplyLinesTests(unittest.TestCase):
    def test_lines_after_the_snapshot_anchor(self):
        self.assertEqual(m_status.reply_lines(["a", "b"], ["a", "b", "x", "reply"]), ["x", "reply"])

    def test_no_snapshot_means_every_line(self):
        self.assertEqual(m_status.reply_lines([], ["x"]), ["x"])

    def test_missing_anchor_means_no_reply_is_assumed(self):
        self.assertEqual(m_status.reply_lines(["gone"], ["x", "older reply"]), [])


class QueryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = MagicMock()
        self.client.logs = AsyncMock(side_effect=[["old"], ["old", "reply"]])
        self.client.command = AsyncMock()
        self.patches = [
            patch.object(m_state, "AGENT_CLIENT", self.client),
            patch.object(m_panel, "get_http_session", AsyncMock()),
            patch.object(m_panel, "server_uuid", return_value="uuid"),
            patch.object(m_status, "cached_state", return_value="running"),
            patch.object(m_status, "status_dialect", return_value=resolve("minecraft-java")),
            patch.object(m_status, "STATUS_QUERY_CACHE", {}),
            patch.object(asyncio, "sleep", AsyncMock()),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    async def test_sends_the_command_and_reads_the_reply(self):
        self.client.logs = AsyncMock(side_effect=[["old"], ["old", MC_LIST]])
        self.assertEqual(await m_status.query_server_status("abcd1234", ACTOR), (2, 20))
        self.client.command.assert_awaited_once_with(unittest.mock.ANY, "uuid", "list", ACTOR)

    async def test_results_are_cached_for_a_short_time(self):
        self.client.logs = AsyncMock(side_effect=[["old"], ["old", MC_LIST]])
        await m_status.query_server_status("abcd1234", ACTOR)
        self.assertEqual(await m_status.query_server_status("abcd1234", ACTOR), (2, 20))
        self.client.command.assert_awaited_once()

    async def test_refused_command_falls_back_without_raising(self):
        self.client.command = AsyncMock(side_effect=RuntimeError("forbidden"))
        self.assertIsNone(await m_status.query_server_status("abcd1234", ACTOR))

    async def test_silent_game_times_out_to_none(self):
        self.client.logs = AsyncMock(return_value=["old"])
        self.assertIsNone(await m_status.query_server_status("abcd1234", ACTOR))

    async def test_stopped_server_is_not_queried(self):
        with patch.object(m_status, "cached_state", return_value="offline"):
            self.assertIsNone(await m_status.query_server_status("abcd1234", ACTOR))
        self.client.command.assert_not_awaited()


class EmbedTests(unittest.IsolatedAsyncioTestCase):
    def field(self, embed):
        return next(f for f in embed.fields if f.name.startswith("👥"))

    async def test_status_shows_exact_count_and_max_without_chat_relay(self):
        with (
            patch.object(m_status, "query_server_status", AsyncMock(return_value=(2, 20))),
            patch.object(m_console, "tracked_players", return_value=None),
            patch.object(m_chat, "chat_bindings", return_value=[]),
        ):
            embed = await m_status.build_status_embed(
                "abcd1234", "My", {"uptime_data": {}}, status_data={"current_state": "running", "resources": {
                    "cpu_absolute": 1.0, "memory_bytes": 0, "disk_bytes": 0, "network_rx_bytes": 0, "network_tx_bytes": 0}},
                actor=ACTOR)
        self.assertIn("(2/20)", self.field(embed).name)

    def test_info_shows_exact_count_and_nobody_when_zero(self):
        embed = m_info.info_embed("My", "running", [], False, None, 0, "en", exact=(0, 20))
        self.assertIn("(0/20)", self.field_info(embed).name)
        self.assertEqual(self.field_info(embed).value, "—")

    def test_info_without_exact_keeps_the_tracked_behaviour(self):
        embed = m_info.info_embed("My", "running", ["Steve"], True, None, 0, "en")
        self.assertIn("(1)", self.field_info(embed).name)

    def field_info(self, embed):
        return next(f for f in embed.fields if "Players" in f.name or "Igralci" in f.name or "👥" in f.name)

    def test_exact_count_text(self):
        self.assertEqual(m_status.exact_count_text((3, None)), "3")
        self.assertEqual(m_status.exact_count_text((2, 20)), "2/20")


if __name__ == "__main__":
    unittest.main()
