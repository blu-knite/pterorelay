"""Preset format version 2: one `events` map, converted to the engine's shape.

Every event runs the same way: its pattern is a custom trigger, and its options (embed or plain,
embed style, message, webhook identity) come from the preset. The panel can change the sender,
channel, switch and embed style of any event. Version 1 presets keep the built-in path.
"""
from __future__ import annotations

# Text used when an event has no message of its own.
DEFAULT_MESSAGES = {
    "chat": "{message}",
    "join": "{player} joined the server",
    "leave": "{player} left the server",
    "death": "{player} died",
    "advancement": "{player} earned {message}",
    "broadcast": "{message}",
    "server_ready": "Server is online",
    "server_stop": "Server stopped",
    "kick": "{player} was kicked",
    "ban": "{player} was banned",
    "gag": "{player} was gagged",
}


def is_v2(data: object) -> bool:
    return isinstance(data, dict) and data.get("version") == 2


def to_legacy(data: dict) -> dict:
    """Return the preset in the shape the engine reads. Version 1 presets are returned unchanged."""
    if not is_v2(data):
        return data
    out = {key: value for key, value in data.items() if key not in ("version", "events")}
    inbound = dict(data.get("in") or {})
    custom = list(inbound.get("custom_triggers") or [])
    # "chat" matches any "<name> text" line, so it is tried last; the other events keep their order.
    ordered = sorted((data.get("events") or {}).items(), key=lambda item: item[0] == "chat")
    for name, event in ordered:
        if not isinstance(event, dict) or event.get("enabled", True) is False:
            continue
        pattern = event.get("pattern")
        if not isinstance(pattern, str):
            continue
        style = event.get("embed_style") if isinstance(event.get("embed_style"), dict) else {}
        embed = bool(event.get("embed"))
        # A template may list alternatives with "||"; each one becomes its own trigger.
        parts = [part.strip() for part in pattern.split("||")] if not pattern.lstrip().startswith(("^", "re:")) else [pattern]
        for index, part in enumerate(parts):
            custom.append({
                "id": name if len(parts) == 1 else f"{name}#{index + 1}",
                "name": name, "enabled": True, "pattern": part,
                "message": event.get("message") or DEFAULT_MESSAGES.get(name, "{line}"),
                "format": "embed" if embed else "plain",
                "color": style.get("color") if embed else None,
                "embed_style": {key: value for key, value in style.items() if key != "color"},
                "webhook": event.get("webhook") or {},
            })
    inbound["patterns"] = dict(inbound.get("patterns") or {})
    inbound["custom_triggers"] = custom
    out["in"] = inbound
    return out
