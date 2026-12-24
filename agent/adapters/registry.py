"""Built-in game presets and the catalogue reported to the panel."""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

from adapters import validation
from adapters.event_model import DEFAULT_MESSAGES, to_legacy
from adapters.engine import Dialect, dialect_for

logger = logging.getLogger("ptero-bot.adapters")

PRESET_DIR = Path(__file__).with_name("presets")
DEFAULT_PRESET = "generic"


@lru_cache(maxsize=1)
def presets() -> dict[str, dict]:
    loaded: dict[str, dict] = {}
    for path in sorted(PRESET_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for problem in validation.check_preset(data):
            logger.warning("Preset %s: %s", path.name, problem)
        loaded[str(data["id"])] = to_legacy(data)  # the engine reads the version 1 shape
        _EVENT_LISTS[str(data["id"])] = event_list(data)
    return loaded


def get_preset(adapter_id: str | None) -> dict | None:
    return presets().get(adapter_id or "")


def with_event_overrides(preset: dict, overrides: dict | None) -> dict | None:
    """Turn the panel's embed overrides (``events``) into the overrides the engine merges.

    An override replaces an event's embed style (title, colour, footer, thumbnail, fields). An event
    the preset runs as a custom trigger keeps its pattern and message. A built-in event becomes a
    custom trigger with its pattern, and its built-in pattern is switched off so it is not posted twice.
    Chat keeps its own options (Game to Discord), so it is not overridden here.
    """
    if not isinstance(overrides, dict) or not isinstance(overrides.get("events"), dict):
        return overrides
    rest = {key: value for key, value in overrides.items() if key != "events"}
    inbound = dict(rest.get("in") or {})
    patterns = dict(inbound.get("patterns") or {})
    triggers = list(inbound.get("custom_triggers") or [])
    preset_inbound = preset.get("in") or {}
    preset_patterns = preset_inbound.get("patterns") or {}
    preset_triggers = {item.get("id") for item in preset_inbound.get("custom_triggers") or [] if isinstance(item, dict)}
    for event_id, change in overrides["events"].items():
        style = change.get("embed_style") if isinstance(change, dict) else None
        if not isinstance(event_id, str) or event_id == "chat" or not isinstance(style, dict):
            continue
        trigger = {
            "id": event_id, "name": event_id, "format": "embed",
            "embed_style": {key: style[key] for key in ("title", "footer", "thumbnail", "fields") if style.get(key)},
            "color": style.get("color") or None,
        }
        if event_id not in preset_triggers:
            if event_id not in preset_patterns:
                continue
            trigger["pattern"] = preset_patterns[event_id]
            trigger["message"] = DEFAULT_MESSAGES.get(event_id, "{line}")
            patterns[event_id] = None  # the built-in path must not post this event as well
        triggers.append(trigger)
    inbound["patterns"] = patterns
    inbound["custom_triggers"] = triggers
    return {**rest, "in": inbound}


def resolve(adapter_id: str | None, overrides: dict | None = None) -> Dialect | None:
    """Dialect for a binding, or ``None`` when no game integration is selected."""
    preset = get_preset(adapter_id)
    if preset is None:
        return None
    return dialect_for(preset, with_event_overrides(preset, overrides))


_EVENT_LISTS: dict[str, list[dict]] = {}


def event_list(preset: dict) -> list[dict]:
    """Every event of a version 2 preset, with the format the panel shows for it."""
    events = []
    for event_id, event in (preset.get("events") or {}).items():
        if not isinstance(event, dict):
            continue
        style = event.get("embed_style") if isinstance(event.get("embed_style"), dict) else None
        events.append({
            "id": event_id,
            "enabled": event.get("enabled", True) is not False,
            "embed": bool(event.get("embed")),
            "message": event.get("message") or None,
            "embed_style": style or None,
            "webhook": event.get("webhook") if isinstance(event.get("webhook"), dict) and event.get("webhook") else None,
        })
    return events


def catalog() -> list[dict]:
    """Adapter descriptions the panel uses to render its integration settings."""
    items = []
    for preset in sorted(presets().values(), key=lambda item: (item.get("order", 500), item["id"])):
        dialect = dialect_for(preset)
        items.append({
            "id": preset["id"],
            "name": preset.get("name", preset["id"]),
            "notes": preset.get("notes", ""),
            # verified: checked against real console output; likely: matches documentation or
            # other parsers; unverified: best effort, check it with the panel's line tester.
            "status": preset.get("status", "unverified"),
            "capabilities": sorted(dialect.capabilities),
            "defaults": {key: preset[key] for key in ("out", "in", "avatar_url") if key in preset},
            "match": match_keywords(preset),
            "events": _EVENT_LISTS.get(preset["id"], []),
        })
    return items


def match_keywords(preset: dict) -> dict:
    match = preset.get("match") or {}
    return {key: [str(word).lower() for word in match.get(key) or []] for key in ("eggs", "images")}


def _words(text: str | None) -> str:
    # "Counter-Strike: GO" and "ghcr.io/parkervcp/games:rust" become " counter strike go " and
    # " ghcr io parkervcp games rust ", so keywords only match whole words ("rust", not "trust").
    return " " + " ".join(re.findall(r"[a-z0-9]+", (text or "").lower())) + " "


def suggest(egg_name: str | None, image: str | None) -> str | None:
    """Preset that fits a server's egg or Docker image; the panel mirrors this in routes/server.php."""
    ordered = [item for item in catalog() if item["id"] != DEFAULT_PRESET]
    # Egg names are more telling than images (most Minecraft eggs share the generic Java image).
    for field, text in (("eggs", _words(egg_name)), ("images", _words(image))):
        for item in ordered:
            if any(_words(word) != "  " and _words(word) in text for word in item["match"][field]):
                return item["id"]
    return None
