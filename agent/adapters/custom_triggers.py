"""Convert custom console triggers into preset events, and back.

Custom triggers are the list the agent shows under "custom console triggers". A preset edited
directly on the agent may use that list; converting it here turns it into the version 2 `events`
map. A trigger that does not match the expected format stops the conversion with a message that
names the trigger, so nothing is saved half-converted.

Run as a script to convert a preset file in place:  python custom_triggers.py <preset.json>
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from adapters import validation

FORMATS = ("plain", "embed", "webhook")
ID_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
KNOWN_KEYS = {"id", "name", "enabled", "pattern", "message", "format", "color", "embed_style", "webhook", "cooldown", "priority", "output"}
STYLE_KEYS = ("title", "footer", "thumbnail", "fields")


class TriggerError(ValueError):
    pass


def _empty(value: object) -> bool:
    return value in (None, "", [], {})


def triggers_to_events(triggers: list) -> dict:
    if not isinstance(triggers, list):
        raise TriggerError("custom triggers must be a list")
    events: dict[str, dict] = {}
    for index, trigger in enumerate(triggers):
        where = f"custom trigger {index + 1}"
        if not isinstance(trigger, dict):
            raise TriggerError(f"{where}: must be an object")
        unknown = set(trigger) - KNOWN_KEYS
        if unknown:
            raise TriggerError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}")
        trigger_id = trigger.get("id")
        if not isinstance(trigger_id, str) or not ID_RE.match(trigger_id):
            raise TriggerError(f"{where}: id must be lowercase letters, digits and underscores, starting with a letter")
        where = f"custom trigger {trigger_id!r}"
        if trigger_id in events:
            raise TriggerError(f"{where}: duplicate id")
        pattern = trigger.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            raise TriggerError(f"{where}: pattern is required")
        canonical = trigger.get("output")
        if not _empty(canonical):
            if not isinstance(canonical, dict):
                raise TriggerError(f"{where}: output must be an object")
            fmt = canonical.get("format")
            if fmt not in ("plain", "embed"):
                raise TriggerError(f"{where}: output.format must be plain or embed")
            event = {"pattern": pattern, "embed": fmt == "embed", "output": canonical}
            if trigger.get("enabled") is False:
                event["enabled"] = False
            message = (canonical.get("message") or {}).get("content")
            if not isinstance(message, str) and fmt == "embed":
                message = (canonical.get("embed") or {}).get("description")
            if isinstance(message, str):
                event["message"] = message
            events[trigger_id] = event
            continue

        fmt = trigger.get("format", "plain")
        if fmt not in FORMATS:
            raise TriggerError(f"{where}: format must be one of {', '.join(FORMATS)}")
        style = trigger.get("embed_style") if not _empty(trigger.get("embed_style")) else {}
        if not isinstance(style, dict):
            raise TriggerError(f"{where}: embed_style must be an object")
        if fmt != "embed" and (style or not _empty(trigger.get("color"))):
            raise TriggerError(f"{where}: embed_style and color need format \"embed\"")
        webhook = trigger.get("webhook") if not _empty(trigger.get("webhook")) else {}
        if not isinstance(webhook, dict):
            raise TriggerError(f"{where}: webhook must be an object")
        event: dict = {"pattern": pattern, "embed": fmt == "embed"}
        if trigger.get("enabled") is False:
            event["enabled"] = False
        if not _empty(trigger.get("message")):
            event["message"] = trigger["message"]
        if fmt == "embed":
            embed_style = {key: style[key] for key in STYLE_KEYS if key in style and not _empty(style[key])}
            if not _empty(trigger.get("color")):
                embed_style["color"] = trigger["color"]
            if embed_style:
                event["embed_style"] = embed_style
        if fmt == "webhook":
            # Version 2 has no separate webhook format: a webhook trigger is a plain message sent
            # under a name (and icon). Without a webhook block, the trigger's name is the name.
            webhook = webhook or {"name": trigger.get("name") or trigger_id}
        if webhook:
            event["webhook"] = webhook
        events[trigger_id] = event
    return events


def _events_into_preset(data: dict) -> dict:
    """Move in.custom_triggers into the events map. Returns the changed preset."""
    inbound = dict(data.get("in") or {})
    triggers = inbound.pop("custom_triggers", None)
    if triggers is None:
        return data
    converted = triggers_to_events(triggers)
    events = dict(data.get("events") or {})
    clashes = sorted(set(events) & set(converted))
    if clashes:
        raise TriggerError(f"events already define: {', '.join(clashes)}")
    return {**data, "in": inbound, "events": {**events, **converted}}


def convert_preset_file(path: Path) -> list[str]:
    """Convert custom triggers in a version 2 preset file in place. Returns the problems left, if any."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("version") != 2:
        raise TriggerError("only version 2 presets are converted")
    updated = _events_into_preset(data)
    problems = validation.check_preset(updated)
    if problems:
        return problems
    Path(path).write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return []


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: custom_triggers.py <preset.json>")
    try:
        found = convert_preset_file(Path(sys.argv[1]))
    except TriggerError as error:
        sys.exit(f"not converted: {error}")
    if found:
        sys.exit("not converted:\n  " + "\n  ".join(found))
    print("converted to events")
