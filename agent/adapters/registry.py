"""Built-in game presets and the catalogue reported to the panel."""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

import regex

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
    """Turn the panel's overrides into what the engine merges.

    ``events``: an override replaces an event's embed style (title, colour, footer, thumbnail,
    fields). An event the preset runs as a custom trigger keeps its pattern and message. A built-in
    event becomes a custom trigger with its pattern, and its built-in pattern is switched off so it
    is not posted twice.

    ``chat_pattern``: replaces the chat pattern. It must capture ``player`` and ``message`` and must
    compile; otherwise the preset's pattern is kept.
    """
    if not isinstance(overrides, dict):
        return overrides
    has_events = isinstance(overrides.get("events"), dict)
    chat_pattern = overrides.get("chat_pattern")
    if not has_events and chat_pattern is None:
        return overrides
    rest = {key: value for key, value in overrides.items() if key not in ("events", "chat_pattern")}
    inbound = dict(rest.get("in") or {})
    patterns = dict(inbound.get("patterns") or {})
    triggers = list(inbound.get("custom_triggers") or [])
    preset_inbound = preset.get("in") or {}
    preset_patterns = preset_inbound.get("patterns") or {}
    preset_triggers = {item.get("id") for item in preset_inbound.get("custom_triggers") or [] if isinstance(item, dict)}
    for event_id, change in (overrides.get("events") or {}).items() if has_events else ():
        if not isinstance(event_id, str) or event_id == "chat" or not isinstance(change, dict):
            continue
        style = change.get("embed_style")
        pattern = change.get("pattern")
        has_pattern = isinstance(pattern, str) and bool(pattern.strip())
        has_style = isinstance(style, dict) and bool(style)
        if not has_pattern and not has_style:
            continue
        trigger = {"id": event_id, "name": event_id}
        if has_pattern:
            trigger["pattern"] = pattern.strip()
        if has_style:
            trigger.update({
                "format": "embed",
                "embed_style": {
                    key: style[key]
                    for key in ("title", "footer", "footer_icon", "thumbnail", "author_name", "author_icon", "fields")
                    if style.get(key)
                },
                "color": style.get("color") or None,
            })
        if event_id not in preset_triggers:
            if event_id not in preset_patterns:
                continue
            trigger.setdefault("pattern", preset_patterns[event_id])
            trigger.setdefault("message", DEFAULT_MESSAGES.get(event_id, "{line}"))
            patterns[event_id] = None  # the built-in path must not post this event as well
        triggers.append(trigger)
    if isinstance(chat_pattern, str) and _valid_chat_pattern(chat_pattern.strip()):
        if "chat" in preset_triggers:
            triggers.append({"id": "chat", "name": "chat", "pattern": chat_pattern.strip()})  # merged by id
        else:
            patterns["chat"] = chat_pattern.strip()
    inbound["patterns"] = patterns
    inbound["custom_triggers"] = triggers
    return {**rest, "in": inbound}


def _valid_chat_pattern(text: str) -> bool:
    if not text or "(?P<player>" not in text or "(?P<message>" not in text or len(text) > 500:
        return False
    try:
        regex.compile(text)
    except regex.error:
        return False
    return True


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
        output = event.get("output") if isinstance(event.get("output"), dict) else None
        message = output.get("message") if output and isinstance(output.get("message"), dict) else {}
        sender = output.get("sender") if output and isinstance(output.get("sender"), dict) else {}
        webhook = (
            {"name": sender.get("name"), "icon": sender.get("avatar_url")}
            if sender.get("mode") == "webhook"
            else event.get("webhook") if isinstance(event.get("webhook"), dict) and event.get("webhook")
            else None
        )
        events.append({
            "id": event_id,
            "pattern": event.get("pattern"),
            "enabled": event.get("enabled", True) is not False,
            "embed": output.get("format") == "embed" if output else bool(event.get("embed")),
            "message": message.get("content") if output else event.get("message") or None,
            "embed_style": style or None,
            "webhook": webhook,
            **({"output": output} if output else {}),
        })
    return events


def catalog() -> list[dict]:
    """Adapter descriptions the panel uses to render its integration settings."""
    items = []
    for preset in sorted(presets().values(), key=lambda item: (item.get("order", 500), item["id"])):
        dialect = dialect_for(preset)
        event_items = _EVENT_LISTS.get(preset["id"], [])
        event_ids = {event["id"] for event in event_items}
        defaults = {key: preset[key] for key in ("out", "in", "avatar_url") if key in preset}
        # Version-2 events are converted to runtime custom triggers internally. They are
        # represented by the event cards in the panel, not duplicated in Advanced → Custom
        # console triggers. User-created custom triggers remain in this list.
        if isinstance(defaults.get("in"), dict) and event_ids:
            defaults["in"] = dict(defaults["in"])
            defaults["in"]["custom_triggers"] = [
                trigger for trigger in defaults["in"].get("custom_triggers", [])
                if not isinstance(trigger, dict) or trigger.get("id") not in event_ids
            ]
        items.append({
            "id": preset["id"],
            "name": preset.get("name", preset["id"]),
            "notes": preset.get("notes", ""),
            # verified: checked against real console output; likely: matches documentation or
            # other parsers; unverified: best effort, check it with the panel's line tester.
            "status": preset.get("status", "unverified"),
            "capabilities": sorted(dialect.capabilities),
            "defaults": defaults,
            "match": match_keywords(preset),
            "events": event_items,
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
