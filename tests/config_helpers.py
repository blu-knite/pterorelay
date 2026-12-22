"""Test helper: a temporary config.json, so tests never touch the real one."""

import os

# Importing bot.py syncs the agent's .env and config.json. Tests must not rewrite files in the repo.
os.environ.setdefault("PTERORELAY_SKIP_ENV_SYNC", "1")

import json
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from utils import config_store as m_config


@contextmanager
def temp_config(data=None):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "config.json"
        path.write_text(json.dumps(data or {}), encoding="utf-8")
        with patch.object(m_config, "CONFIG_FILE", str(path)):
            yield path


def isolate_config(test_case):
    """Point CONFIG_FILE at a temporary file for the rest of one test."""
    directory = tempfile.TemporaryDirectory()
    test_case.addCleanup(directory.cleanup)
    patcher = patch.object(m_config, "CONFIG_FILE", str(Path(directory.name) / "config.json"))
    patcher.start()
    test_case.addCleanup(patcher.stop)


def install_default_config():
    """Point CONFIG_FILE at a temporary file for the whole test run (call once per test module)."""
    import atexit
    directory = tempfile.TemporaryDirectory()
    atexit.register(directory.cleanup)
    patch.object(m_config, "CONFIG_FILE", str(Path(directory.name) / "config.json")).start()
