import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import json
import os
import tempfile
import unittest
from pathlib import Path

from agent.utils.env_sync import ENV_ONLY_KEYS, SYNCED_KEYS, sync_environment


class EnvironmentSyncTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = self.root / "agent" / ".env"
        self.config = self.root / "data" / "config.json"
        self.env.parent.mkdir(parents=True)

    def tearDown(self):
        self.temp.cleanup()

    def test_initial_config_is_written_to_env_and_config_is_preserved(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"status_messages": {"1": "2"}, "uptime_data": {}}))
        result = sync_environment(self.env, self.config, {"LOG_LEVEL": "DEBUG"})
        self.assertEqual(result["LOG_LEVEL"], "DEBUG")
        self.assertIn('LOG_LEVEL="DEBUG"', self.env.read_text())
        saved = json.loads(self.config.read_text())
        self.assertEqual(saved["status_messages"], {"1": "2"})
        self.assertEqual(saved["environment"]["LOG_LEVEL"], "DEBUG")

    def test_precedence_process_then_env_then_config(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text(json.dumps({"environment": {
            "LOG_LEVEL": "WARNING", "DEFAULT_LOCALE": "sl"
        }}))
        self.env.write_text('LOG_LEVEL="INFO"\nPANEL_PUBLIC_URL="https://env.example"\n')
        result = sync_environment(self.env, self.config, {
            "LOG_LEVEL": "DEBUG", "PANEL_PUBLIC_URL": "https://process.example"
        })
        self.assertEqual(result["LOG_LEVEL"], "DEBUG")
        self.assertEqual(result["PANEL_PUBLIC_URL"], "https://process.example")
        self.assertEqual(result["DEFAULT_LOCALE"], "sl")

    def test_unknown_keys_are_not_synchronized(self):
        result = sync_environment(self.env, self.config, {
            "DISCORD_TOKEN": "token", "UNRELATED_SECRET": "do-not-copy"
        })
        self.assertEqual(set(result), {"DISCORD_TOKEN"})
        self.assertNotIn("UNRELATED_SECRET", self.env.read_text())
        self.assertNotIn("UNRELATED_SECRET", self.config.read_text())

    def test_round_trip_special_characters(self):
        value = 'token with spaces # "quoted"'
        sync_environment(self.env, self.config, {"DISCORD_TOKEN": value})
        result = sync_environment(self.env, self.config, {})
        self.assertEqual(result["DISCORD_TOKEN"], value)

    def test_all_runtime_environment_keys_are_supported(self):
        expected = {
            "DISCORD_TOKEN", "PANEL_PUBLIC_URL", "PTERORELAY_AGENT_ID",
            "PTERORELAY_AGENT_SECRET", "DEFAULT_LOCALE", "LOG_LEVEL",
            "API_CONCURRENCY", "CONSOLE_POLL_SECONDS", "CONSOLE_MODE",
            "RELAY_BOT_IDS", "ENABLE_DEBUG_COMMANDS", "HEALTH_FILE",
            "AUTO_UPDATE", "ALLOW_INSECURE_PANEL",
        }
        self.assertEqual(set(SYNCED_KEYS), expected)
        self.assertIn("P_SERVER_UUID", ENV_ONLY_KEYS)

    def test_pterodactyl_server_uuid_is_not_persisted(self):
        result = sync_environment(self.env, self.config, {"P_SERVER_UUID": "runtime-server-id"})
        self.assertNotIn("P_SERVER_UUID", result)
        stored = json.loads(self.config.read_text())
        self.assertNotIn("P_SERVER_UUID", stored["environment"])
        self.assertNotIn("P_SERVER_UUID=", self.env.read_text())

    def test_config_file_from_env_selects_path_but_is_not_mirrored(self):
        selected = self.root / "persistent" / "agent-config.json"
        self.env.write_text(f'CONFIG_FILE="{selected}"\nENABLE_DEBUG_COMMANDS="true"\n')
        result = sync_environment(self.env, process_env={})
        self.assertTrue(selected.exists())
        stored = json.loads(selected.read_text())
        self.assertNotIn("CONFIG_FILE", stored["environment"])
        self.assertEqual(stored["environment"]["ENABLE_DEBUG_COMMANDS"], "true")
        self.assertIn(f'CONFIG_FILE="{selected}"', self.env.read_text())


if __name__ == "__main__":
    unittest.main()
