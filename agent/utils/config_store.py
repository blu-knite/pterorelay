"""Reads and writes config.json."""

import json
import os
import asyncio
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path


# ─── Config ────────────────────────────────────────────────────────────────
CONFIG_FILE = os.getenv("CONFIG_FILE", "config.json")


CONFIG_LOCK = asyncio.Lock()


# Local state of the agent: recorded uptime and live status embeds. Server bindings and
# channel settings come from the panel.
DEFAULT_CONFIG = {
    "status_messages": {},
    "uptime_data": {},
}


def load_config():
    path = Path(CONFIG_FILE)
    if not path.exists():
        save_config(DEFAULT_CONFIG.copy())
    try:
        with path.open("r", encoding="utf-8") as f:
            config = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Could not read the configuration: {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise RuntimeError(f"The configuration must be a JSON object: {path}")
    # Older agents also stored server and channel settings here; those now come from the panel.
    return {key: config.get(key, default.copy()) for key, default in DEFAULT_CONFIG.items()}


def save_config(config):
    path = Path(CONFIG_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


@asynccontextmanager
async def edit_config():
    """Serializes the whole read-modify-write cycle of the configuration."""
    async with CONFIG_LOCK:
        config = load_config()
        yield config
        save_config(config)
