import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import json
import tempfile
import unittest
from pathlib import Path

from adapters import validation
from adapters.engine import dialect_for, merge_custom_triggers
from adapters.registry import PRESET_DIR, presets

BASE = {
    "id": "demo",
    "name": "Demo",
    "out": {"template": "say {line}"},
    "in": {"patterns": {"chat": "<{player}> {message}"}},
}


def trigger(**fields):
    return {"id": "t", "pattern": "re:^ok$", "message": "ok", **fields}


class ShippedPresetTests(unittest.TestCase):
    def test_every_built_in_preset_passes_validation(self):
        for path in sorted(PRESET_DIR.glob("*.json")):
            with self.subTest(preset=path.name):
                self.assertEqual(validation.check_file(path), [])

    def test_registry_loads_every_preset(self):
        self.assertIn("generic", presets())


class SchemaTests(unittest.TestCase):
    def test_valid_minimal_preset(self):
        self.assertEqual(validation.check_preset(BASE), [])

    def test_unknown_top_level_key_is_reported(self):
        problems = validation.check_preset({**BASE, "pattrns": {}})
        self.assertTrue(any("pattrns" in problem for problem in problems))

    def test_wrong_type_is_reported_with_its_path(self):
        problems = validation.check_preset({**BASE, "order": "ten"})
        self.assertTrue(any(problem.startswith("order:") for problem in problems))

    def test_bad_color_on_trigger_is_reported(self):
        data = {**BASE, "in": {"custom_triggers": [trigger(color="red")]}}
        self.assertTrue(any("color" in problem for problem in validation.check_preset(data)))

    def test_missing_required_key_is_reported(self):
        data = {key: value for key, value in BASE.items() if key != "out"}
        self.assertTrue(any("out" in problem for problem in validation.check_preset(data)))


class RegexCheckTests(unittest.TestCase):
    def check(self, inbound):
        return validation.check_preset({**BASE, "in": inbound})

    def test_bad_regex_is_reported_with_its_location(self):
        problems = self.check({"patterns": {"death": "^(unclosed"}})
        self.assertTrue(any(problem.startswith("in.patterns.death:") for problem in problems))

    def test_bad_ignore_regex_is_reported_with_index(self):
        problems = self.check({"ignore": ["ok", "^[bad"]})
        self.assertTrue(any(problem.startswith("in.ignore[1]:") for problem in problems))

    def test_unknown_placeholder_in_template_is_reported(self):
        problems = self.check({"patterns": {"leave": "{player} left {place}"}})
        self.assertTrue(any("{place}" in problem for problem in problems))

    def test_status_pattern_needs_count_group(self):
        problems = self.check({"status": {"command": "list", "pattern": "^players: (\\d+)"}})
        self.assertTrue(any("count" in problem for problem in problems))

    def test_custom_trigger_rejects_alternatives(self):
        problems = self.check({"custom_triggers": [trigger(pattern="a || b")]})
        self.assertTrue(any("'||'" in problem for problem in problems))

    def test_duplicate_trigger_ids_are_reported(self):
        problems = self.check({"custom_triggers": [trigger(), trigger()]})
        self.assertTrue(any("duplicate" in problem for problem in problems))


class TriggerMergeTests(unittest.TestCase):
    def test_override_updates_one_trigger_by_id(self):
        base = [trigger(id="a", message="A"), trigger(id="b", message="B")]
        merged = merge_custom_triggers(base, [trigger(id="a", message="A2")])
        self.assertEqual([item["id"] for item in merged], ["a", "b"])
        self.assertEqual(merged[0]["message"], "A2")
        self.assertEqual(merged[0]["pattern"], "re:^ok$")

    def test_new_override_id_is_appended(self):
        merged = merge_custom_triggers([trigger(id="a")], [trigger(id="c")])
        self.assertEqual([item["id"] for item in merged], ["a", "c"])

    def test_dialect_keeps_base_triggers_when_override_adds_one(self):
        preset = {**BASE, "in": {"custom_triggers": [trigger(id="a", message="A")]}}
        dialect = dialect_for(preset, {"in": {"custom_triggers": [trigger(id="b", message="B")]}})
        self.assertEqual({config["id"] for config, _ in dialect.custom_triggers}, {"a", "b"})


if __name__ == "__main__":
    unittest.main()
