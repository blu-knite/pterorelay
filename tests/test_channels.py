import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import json
import unittest
from unittest.mock import patch

from config_helpers import temp_config
from handlers import game_chat as m_chat
from utils import channels as m_channels
from utils import config_store as m_config
from utils import state as m_state


class EventChannelTests(unittest.TestCase):
    def test_panel_channel_overrides_local_per_event_channel(self):
        binding = {"chat_channel_id": "10", "event_channels": {"kick": "55"}}
        with temp_config({"servers": {"s1": {"event_channels": {"kick": "20", "join": "30"}}}}):
            self.assertEqual(m_channels.event_channel_id("s1", "kick", binding), "55")
            self.assertEqual(m_channels.event_channel_id("s1", "join", binding), "30")

    def test_events_without_an_explicit_channel_do_not_use_shared_defaults(self):
        with temp_config({}):
            self.assertIsNone(m_channels.event_channel_id("s1", "death", {"chat_channel_id": 10}))
            self.assertIsNone(m_channels.event_channel_id("s1", "server_status", {
                "notification_channel_id": "30", "chat_channel_id": "10",
            }))

    def test_empty_panel_channel_map_blocks_stale_local_channel_settings(self):
        with temp_config({"servers": {"s1": {"event_channels": {"chat": "99"}}}}):
            self.assertIsNone(m_channels.event_channel_id("s1", "chat", {"event_channels": None}))
            self.assertIsNone(m_channels.event_channel_id("s1", "chat", {"event_channels": {}}))

    def test_local_event_channel_is_used_when_panel_has_no_override(self):
        with temp_config({"servers": {"s1": {"event_channels": {"leave": "40"}}}}):
            self.assertEqual(m_channels.event_channel_id("s1", "leave", {}), "40")

    def test_panel_event_channel_wins_over_local_event_channel(self):
        binding = {"event_channels": {"server_status": "55"}}
        with temp_config({"servers": {"s1": {"event_channels": {"server_status": "30"}}}}):
            self.assertEqual(m_channels.event_channel_id("s1", "server_status", binding), "55")

    def test_server_start_and_stop_have_independent_channels(self):
        binding = {"event_channels": {"server_ready": "55", "server_stop": "66"}}
        with temp_config({}):
            self.assertEqual(m_channels.event_channel_id("s1", "server_ready", binding), "55")
            self.assertEqual(m_channels.event_channel_id("s1", "server_stop", binding), "66")

    def test_a_configured_status_channel_wins(self):
        with temp_config({"servers": {"s1": {"event_channels": {"server_status": "50"}}}}):
            self.assertEqual(m_channels.event_channel_id("s1", "server_status", {"notification_channel_id": "30"}), "50")

    def test_chat_routes_by_the_chat_event_channel(self):
        dialect = object()
        binding = {"discord_guild_id": "1", "chat_enabled": True, "chat_channel_id": "10", "dialect": dialect}
        bindings = {"s1": [binding]}
        with temp_config({"servers": {"s1": {"event_channels": {"chat": "20"}}}}), \
                patch.object(m_state, "AGENT_BINDINGS", bindings), \
                patch.object(m_chat, "binding_dialect", return_value=dialect):
            self.assertEqual([t[0] for t in m_chat.chat_targets(1, 20)], ["s1"])
            self.assertEqual(m_chat.chat_targets(1, 10), [])


class LegacyImportTests(unittest.IsolatedAsyncioTestCase):
    BINDINGS = {"s1": [{"discord_guild_id": "1", "legacy_address": "mc:25565",
                        "legacy_mods_url": "https://example.com/mods"}]}

    async def test_panel_values_are_copied_into_the_config_once(self):
        with temp_config({}) as path:
            await m_config.import_legacy_settings(self.BINDINGS)
            stored = json.loads(path.read_text(encoding="utf-8"))["servers"]["s1"]
            self.assertEqual(stored["address"], "mc:25565")
            self.assertEqual(stored["mods_url"], "https://example.com/mods")
            self.assertNotIn("event_channels", stored)

    async def test_values_already_in_the_config_are_never_overwritten(self):
        with temp_config({"servers": {"s1": {"address": "edited:1", "event_channels": {"chat": "99"}}}}) as path:
            await m_config.import_legacy_settings(self.BINDINGS)
            stored = json.loads(path.read_text(encoding="utf-8"))["servers"]["s1"]
            self.assertEqual(stored["address"], "edited:1")
            self.assertEqual(stored["event_channels"]["chat"], "99")
            self.assertNotIn("server_status", stored["event_channels"])

    async def test_nothing_to_import_does_not_rewrite_the_file(self):
        with temp_config({"servers": {"s1": {"address": "a", "mods_url": "https://x.example", "event_channels": {"chat": "1", "server_status": "2"}}}}) as path:
            before = path.read_text(encoding="utf-8")
            await m_config.import_legacy_settings(self.BINDINGS)
            self.assertEqual(path.read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
