import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


from components.slash_commands.general import info as m_info
from handlers import console as m_console
from handlers import game_chat as m_chat
from handlers import status as m_status
from utils import panel_api as m_panel
from utils import state as m_state
from adapters.console import PlayerTracker
from adapters.engine import GameEvent
from i18n import translate
from adapters.registry import resolve
from test_chat_relay import binding

JOIN = "[12:00:01] [Server thread/INFO]: {} joined the game"
LEAVE = "[12:00:02] [Server thread/INFO]: {} left the game"
STATUS = {"current_state": "running", "resources": {
    "cpu_absolute": 1.0, "memory_bytes": 0, "disk_bytes": 0, "network_rx_bytes": 0, "network_tx_bytes": 0}}


from config_helpers import install_default_config

install_default_config()


def players_field(embed):
    return next(field for field in embed.fields if "Players" in field.name or "Igralci" in field.name)


class TrackerStateTests(unittest.TestCase):
    def test_player_list_is_hidden_while_the_console_is_not_read(self):
        tracker = PlayerTracker()
        tracker.apply(GameEvent("join", "Steve"))
        bindings = patch.object(m_chat, "chat_bindings", return_value=[binding()])
        with bindings, patch.object(m_console, "PLAYER_TRACKERS", {"abcd1234": tracker}), patch.object(m_console, "CONSOLE_RELAY_ACTIVE", set()):
            self.assertIsNone(m_console.tracked_players("abcd1234"))
        with bindings, patch.object(m_console, "PLAYER_TRACKERS", {"abcd1234": tracker}), patch.object(m_console, "CONSOLE_RELAY_ACTIVE", {"abcd1234"}):
            self.assertIs(m_console.tracked_players("abcd1234"), tracker)

    def test_forget_console_clears_every_piece_of_state(self):
        tailers, active, trackers = {"s": object()}, {"s"}, {"s": PlayerTracker()}
        with patch.object(m_console, "CONSOLE_TAILERS", tailers), patch.object(m_console, "CONSOLE_RELAY_ACTIVE", active), \
                patch.object(m_console, "PLAYER_TRACKERS", trackers):
            m_console.forget_console("s")
        self.assertEqual((tailers, active, trackers), ({}, set(), {}))

    def test_backlog_applies_joins_and_leaves_in_order(self):
        tracker = PlayerTracker()
        dialect = resolve("minecraft-java")
        m_console.track_backlog(dialect, [
            "[12:00:00] [Server thread/INFO]: Done (3.2s)! For help, type \"help\"",
            JOIN.format("Steve"), JOIN.format("Alex"), LEAVE.format("Alex"), "[12:00:03] [Server thread/INFO]: <Steve> hi",
        ], tracker)
        self.assertEqual(tracker.names, ["Steve"])
        self.assertTrue(tracker.known)


class FirstPollTests(unittest.IsolatedAsyncioTestCase):
    async def test_players_online_before_the_agent_started_are_counted_and_not_posted(self):
        client = SimpleNamespace(logs=AsyncMock(return_value=[JOIN.format("Steve"), "[12:00:05] [Server thread/INFO]: <Steve> hi"]))
        deliver = AsyncMock()
        tracker_map, tailers = {}, {}
        with (
            patch.object(m_state, "AGENT_CLIENT", client),
            patch.object(m_state, "AGENT_SERVER_UUIDS", {"abcd1234": "uuid"}),
            patch.object(m_panel, "get_http_session", AsyncMock()),
            patch.object(m_console, "CONSOLE_TAILERS", tailers),
            patch.object(m_console, "PLAYER_TRACKERS", tracker_map),
            patch.object(m_status, "STATUS_CACHE", {}),
            patch.object(m_console, "CONSOLE_RELAY_ACTIVE", set()),
            patch.object(m_chat, "deliver_game_event", deliver),
        ):
            await m_console.relay_server_console("abcd1234", [binding()])
        deliver.assert_not_awaited()
        self.assertEqual(tracker_map["abcd1234"].names, ["Steve"])


class EmbedTests(unittest.IsolatedAsyncioTestCase):
    def info(self, players, known):
        return m_info.info_embed("My", "running", players, known, None, 0, "en")

    def test_info_shows_unknown_instead_of_zero(self):
        self.assertEqual(players_field(self.info([], False)).value, translate("info.players_unknown", "en"))
        self.assertIn("(?)", players_field(self.info([], False)).name)

    def test_info_says_nobody_when_the_list_is_known_to_be_empty(self):
        self.assertEqual(players_field(self.info([], True)).value, translate("info.players_none", "en"))
        self.assertIn("(0)", players_field(self.info([], True)).name)

    def test_info_counts_known_players(self):
        self.assertIn("(1)", players_field(self.info(["Steve"], True)).name)

    async def test_status_shows_unknown_when_nothing_is_known(self):
        with (
            patch.object(m_console, "PLAYER_TRACKERS", {"abcd1234": PlayerTracker()}),
            patch.object(m_console, "CONSOLE_RELAY_ACTIVE", {"abcd1234"}),
            patch.object(m_chat, "chat_bindings", return_value=[binding()]),
        ):
            embed = await m_status.build_status_embed("abcd1234", "My", {"uptime_data": {}}, status_data=STATUS)
        field = next(f for f in embed.fields if "(?)" in f.name)
        self.assertEqual(field.value, translate("info.players_unknown", "en"))


if __name__ == "__main__":
    unittest.main()
