"""Preset format version 2: one `events` map, and conversion to the engine's current shape.

Each event has a pattern and may set `enabled`, `embed`, `message`, `destination`, `embed_style`
and `webhook`. An event that sets none of the extras keeps the built-in path the engine already
runs (in.patterns). An event with extras, or an event the engine has no built-in for (kick, ban,
gag, ...), becomes a custom trigger, which the engine already renders. Which Discord channel an
event posts to is set in the agent's settings, not in the preset.
"""
from __future__ import annotations

from adapters.engine import EVENT_KINDS

# Text used when an event has no message of its own. Core events without extras never use these.
DEFAULT_MESSAGES = {
    "chat": "{message}",
    "join": "{player} joined the server",
    "leave": "{player} left the server",
    "death": "{player} died",
    "advancement": "{player} earned an advancement",
    "broadcast": "{message}",
    "server_ready": "Server is online",
    "server_stop": "Server stopped",
    "kick": "{player} was kicked",
    "ban": "{player} was banned",
    "gag": "{player} was gagged",
}


def is_v2(data: object) -> bool:
    return isinstance(data, dict) and data.get("version") == 2


def _has_extras(event: dict) -> bool:
    return bool(event.get("embed")) or event.get("message") is not None or bool(event.get("webhook"))


def to_legacy(data: dict) -> dict:
    """Return the preset in the shape the engine reads. Version 1 presets are returned unchanged."""
    if not is_v2(data):
        return data
    out = {key: value for key, value in data.items() if key not in ("version", "events")}
    inbound = dict(data.get("in") or {})
    patterns = dict(inbound.get("patterns") or {})
    custom = list(inbound.get("custom_triggers") or [])
    for name, event in (data.get("events") or {}).items():
        if not isinstance(event, dict) or event.get("enabled", True) is False:
            continue
        pattern = event.get("pattern")
        if not isinstance(pattern, str):
            continue
        style = event.get("embed_style") or {}
        if name in EVENT_KINDS and (name == "chat" and not event.get("embed") or not _has_extras(event)):
            patterns[name] = pattern
            continue
        embed = bool(event.get("embed"))
        custom.append({
            "id": name,
            "name": name,
            "enabled": True,
            "pattern": pattern,
            "message": event.get("message") or DEFAULT_MESSAGES.get(name, "{line}"),
            "format": "embed" if embed else "plain",
            "color": style.get("color") if embed else None,
            "embed_style": {key: value for key, value in style.items() if key != "color"},
            "webhook": event.get("webhook") or {},
        })
    inbound["patterns"] = patterns
    inbound["custom_triggers"] = custom
    out["in"] = inbound
    return out
