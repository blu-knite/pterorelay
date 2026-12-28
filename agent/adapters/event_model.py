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
                # Preserve the canonical structure through the legacy engine adapter. Runtime
                # delivery can then use one renderer without reconstructing output from old keys.
                "output": normalize_event_output(name, event),
            })
    inbound["patterns"] = dict(inbound.get("patterns") or {})
    inbound["custom_triggers"] = custom
    out["in"] = inbound
    return out


def _dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _merge(base: dict, override: dict) -> dict:
    """Deep-merge dictionaries; explicit canonical values, including empty strings, win."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def normalize_event_output(
    event_id: str,
    preset_event: object = None,
    binding: object = None,
) -> dict:
    """Normalize preset and panel-era output settings to the shared output contract.

    Precedence is legacy preset defaults < legacy panel overrides < canonical event.output.
    The function is intentionally read-only and safe to call on every heartbeat/event.
    """
    preset = _dict(preset_event)
    binding = _dict(binding)
    adapter_config = _dict(binding.get("adapter_config"))
    panel_events = _dict(adapter_config.get("events"))
    panel_event = _dict(panel_events.get(event_id))

    output: dict = {}
    legacy_style = _dict(preset.get("embed_style"))
    legacy_webhook = _dict(preset.get("webhook"))
    legacy_format = preset.get("format")
    if legacy_format not in ("plain", "embed"):
        legacy_format = "embed" if preset.get("embed") else "plain"

    preset_message = preset.get("message")
    if isinstance(preset_message, str):
        output["message"] = {"content": preset_message}
    output["format"] = legacy_format

    embed: dict = {}
    for source, target in (
        ("color", "color"), ("title", "title"), ("footer", "footer"),
        ("thumbnail", "thumbnail"), ("fields", "fields"),
    ):
        value = legacy_style.get(source)
        if value not in (None, ""):
            if target == "footer" and isinstance(value, str):
                embed[target] = {"text": value}
            else:
                embed[target] = value
    if embed and legacy_format == "embed":
        output["embed"] = embed

    if legacy_webhook:
        output["sender"] = {
            "mode": "webhook",
            **({"name": legacy_webhook["name"]} if legacy_webhook.get("name") else {}),
            **({"avatar_url": legacy_webhook.get("icon") or legacy_webhook.get("avatar_url")}
               if legacy_webhook.get("icon") or legacy_webhook.get("avatar_url") else {}),
        }

    # Legacy panel event styling was stored independently from the preset.
    panel_style = _dict(panel_event.get("embed_style"))
    if not panel_style:
        panel_style = _dict(panel_event.get("embed"))
    if panel_style:
        panel_embed = {}
        for key in ("color", "title", "url", "description", "fields", "thumbnail", "image", "author", "footer", "timestamp"):
            if key in panel_style:
                value = panel_style[key]
                if key == "footer" and isinstance(value, str):
                    value = {"text": value}
                panel_embed[key] = value
        if panel_embed:
            output["format"] = "embed"
            output["embed"] = _merge(_dict(output.get("embed")), panel_embed)

    # The dedicated sender table historically overrode the sender in a preset.
    senders = _dict(binding.get("event_senders"))
    panel_sender = _dict(senders.get(event_id))
    if panel_sender:
        mode = panel_sender.get("mode")
        if mode == "webhook":
            output["sender"] = {
                "mode": "webhook",
                **({"name": panel_sender["name"]} if panel_sender.get("name") else {}),
                **({"avatar_url": panel_sender.get("icon") or panel_sender.get("avatar_url")}
                   if panel_sender.get("icon") or panel_sender.get("avatar_url") else {}),
            }
        elif mode == "bot":
            output["sender"] = {"mode": "bot"}

    # Chat had a separate configuration object with a third "named" sender option.
    if event_id == "chat":
        chat = _dict(binding.get("chat_in_options"))
        if chat:
            chat_format = chat.get("format")
            if chat_format in ("plain", "embed"):
                output["format"] = chat_format
            template = chat.get("template")
            if isinstance(template, str) and template:
                output["message"] = {"content": template}
            sender_mode = chat.get("sender")
            if sender_mode in ("webhook", "named"):
                output["sender"] = {
                    "mode": "webhook",
                    **({"name": chat["name"]} if chat.get("name") else {}),
                    **({"avatar_url": chat.get("icon")} if chat.get("icon") else {}),
                }
            elif sender_mode == "bot":
                output["sender"] = {"mode": "bot"}
            if output["format"] == "embed":
                chat_embed = {}
                if chat.get("title"):
                    chat_embed["title"] = chat["title"]
                if chat.get("color"):
                    chat_embed["color"] = chat["color"]
                if chat_embed:
                    output["embed"] = _merge(_dict(output.get("embed")), chat_embed)

    # Old per-event colour pickers are the final legacy fallback.
    colors = _dict(binding.get("event_colors"))
    color_key = {"server_ready": "server", "server_stop": "server"}.get(event_id, event_id)
    if "color" not in _dict(output.get("embed")) and colors.get(color_key):
        output["format"] = "embed" if output["format"] == "embed" else output["format"]
        if output["format"] == "embed":
            output["embed"] = _merge(_dict(output.get("embed")), {"color": colors[color_key]})

    # Canonical event output wins over all legacy sources, property by property.
    canonical = _dict(panel_event.get("output"))
    if not canonical:
        canonical = _dict(preset.get("output"))
    output = _merge(output, canonical)
    if isinstance(canonical.get("sender"), dict):
        # Sender mode is a discriminated setting: switching webhook -> bot must clear old identity.
        output["sender"] = dict(canonical["sender"])

    # Emit a stable minimal object. Do not invent an embed when the effective format is plain.
    if output.get("format") not in ("plain", "embed"):
        output["format"] = "plain"
    if output["format"] == "plain":
        output.pop("embed", None)
    else:
        output.setdefault("embed", {})
    sender = _dict(output.get("sender"))
    if sender.get("mode") not in ("bot", "webhook"):
        output["sender"] = {"mode": "bot"}
    return {"format": output["format"], **({"message": _dict(output.get("message"))} if isinstance(output.get("message"), dict) else {}),
            **({"embed": _dict(output.get("embed"))} if output["format"] == "embed" else {}),
            "sender": output["sender"]}
