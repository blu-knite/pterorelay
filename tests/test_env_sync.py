import json
import os
import tempfile
import unittest
from pathlib import Path

from agent.utils.env_sync import SYNCED_KEYS, sync_environment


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

    def test_only_known_keys_are_supported(self):
        self.assertIn("PTERORELAY_AGENT_SECRET", SYNCED_KEYS)


if __name__ == "__main__":
    unittest.main()
