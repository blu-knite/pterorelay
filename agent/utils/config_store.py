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
    # Mirrored agent environment settings; secrets are stored with restrictive file permissions.
    "environment": {},
    "uptime_data": {},
    # Per server: {"address": ..., "mods_url": ..., "event_channels": {event: channel id}}
    "servers": {},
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
    # A key with the wrong type (a hand-edited or older file) falls back to its default, and
    # server entries that are not objects are dropped.
    loaded = {
        key: config[key] if isinstance(config.get(key), dict) else default.copy()
        for key, default in DEFAULT_CONFIG.items()
        # Keep the environment section opt-in for existing config files. New files
        # are created from DEFAULT_CONFIG and therefore still include the section.
        if key != "environment" or "environment" in config
    }
    loaded["servers"] = {sid: entry for sid, entry in loaded["servers"].items() if isinstance(entry, dict)}
    return loaded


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


def server_settings(config: dict, server_id: str) -> dict:
    """The stored settings of one server, with defaults for anything not set."""
    servers = config.get("servers")
    stored = (servers.get(server_id) if isinstance(servers, dict) else None) or {}
    channels = stored.get("event_channels") if isinstance(stored.get("event_channels"), dict) else {}
    return {
        "address": str(stored.get("address") or "").strip() or None,
        "mods_url": str(stored.get("mods_url") or "").strip() or None,
        "event_channels": {str(k): str(v) for k, v in channels.items() if v},
    }


# panel binding field -> (config field, event key for channel fields or None for text fields)
_LEGACY_FIELDS = (
    ("legacy_address", "address", None),
    ("legacy_mods_url", "mods_url", None),
    ("legacy_chat_channel_id", "event_channels", "chat"),
    ("legacy_notification_channel_id", "event_channels", "server_status"),
)


def _pending_legacy(config: dict, bindings_by_server: dict) -> list[tuple[str, str, str | None, str]]:
    servers = config.get("servers") or {}
    pending = []
    for server_id, bindings in bindings_by_server.items():
        stored = servers.get(server_id) or {}
        for binding in bindings:
            for field, target, event in _LEGACY_FIELDS:
                value = binding.get(field)
                if not value:
                    continue
                if event is None and not stored.get(target):
                    pending.append((server_id, target, None, str(value).strip()))
                elif event is not None and not (stored.get("event_channels") or {}).get(event):
                    pending.append((server_id, target, event, str(value)))
    return pending


async def import_legacy_settings(bindings_by_server: dict) -> None:
    """Copy address, mods link and channels from panel bindings into config.json, once.

    A value already stored in config.json always wins, so edits made later are never overwritten.
    """
    try:
        if not _pending_legacy(load_config(), bindings_by_server):
            return
    except RuntimeError:
        return
    async with edit_config() as config:
        for server_id, target, event, value in _pending_legacy(config, bindings_by_server):
            entry = config.setdefault("servers", {}).setdefault(server_id, {})
            if event is None:
                entry.setdefault(target, value)
            else:
                entry.setdefault("event_channels", {}).setdefault(event, value)


@asynccontextmanager
async def edit_config():
    """Serializes the whole read-modify-write cycle of the configuration."""
    async with CONFIG_LOCK:
        config = load_config()
        yield config
        save_config(config)
