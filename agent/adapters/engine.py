"""Generic console dialect engine.

A game adapter is declarative data (a *dialect*): how to recognise chat, join,
leave and death lines in the server console, and which console command
broadcasts a message in-game. Only Wings console I/O is used, so games that
cannot be modded are supported as long as their console exposes the events.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache

import regex

from adapters import formatters

logger = logging.getLogger("ptero-bot.adapters")
# User patterns run with the `regex` module and a time limit, so a catastrophically
# backtracking pattern (ReDoS) only fails that pattern instead of freezing the agent.
PATTERN_TIMEOUT = 0.05

# Which panel module an event belongs to. A version 2 event that the engine runs as a custom
# trigger still shows its module.
MODULE_OF_EVENT = {
    "chat": ("chat_in",), "join": ("join_leave",), "leave": ("join_leave",), "death": ("death",),
    "advancement": ("advancements",), "broadcast": ("server_messages",),
    "server_ready": ("server_status",), "server_stop": ("server_status",),
}
EVENT_KINDS = ("broadcast", "chat", "join", "leave", "advancement", "death", "server_ready", "server_stop")
# Custom triggers: what a trigger may post, and where. Captured game text is untrusted, so it is
# escaped before it goes into the template (a player called `[x](http://...)` stays plain text).
CUSTOM_FORMATS = ("embed", "plain", "webhook")
CUSTOM_DESTINATIONS = ("chat", "notification")
MAX_CUSTOM_TRIGGERS = 50
MARKUP_RE = re.compile(r"([\\*_~`|>\[\]()#])")
# Markup our own formatters put before the label (Terraria tags, Unity rich text, § codes).
LEADING_MARKUP_RE = re.compile(r"^(?:\[c/[0-9A-Fa-f]{6}:|<color=[^>]*>|§.)+")
MAX_PATTERN_LENGTH = 500
MAX_LINE_LENGTH = 1000
# OSC sequences (e.g. "ESC ]0;window title BEL", set by Terraria/TShock) come first, then CSI and others.
ANSI_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[@-_]")

# Patterns are written like the console line they match: "<{player}> {message}".
# Alternatives are separated by "||"; a pattern starting with "^" or "re:" is a regex.
TEMPLATE_TOKEN_RE = re.compile(r"\{(player|message|rank|\*)\}")
TEMPLATE_TOKENS = {
    "player": r"(?P<player>.+?)",
    "message": r"(?P<message>.+)",
    "rank": r"(?P<rank>.+?)",
    "*": r".*?",
}
# line_prefix "auto": common timestamp / log-level prefixes, the first match is removed.
AUTO_PREFIXES = (
    r"^\[[^\]]*\d{1,2}:\d{2}[^\]]*\](?:\s*\[[^\]]*\])*\s*:?\s*",  # [12:00:00] [Server thread/INFO]:
    r"^L \d{2}/\d{2}/\d{4} - \d{2}:\d{2}:\d{2}:\s*",  # Source engine
    r"^\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}[ T]\d{1,2}:\d{2}(?::\d{2})?(?:[.,:]\d+)?(?:Z|[+-]\d{2}:?\d{2})?:?\s*"
    r"(?:\[?(?:INFO|WARN(?:ING)?|ERROR|DEBUG)\]?:?\s*)?",  # 10/06/2026 12:00:00: / ISO dates
    r"^\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?:?\s*",  # bare time
)


@dataclass(frozen=True)
class ChatOut:
    """A Discord message to broadcast in-game."""

    author: str
    message: str
    role: str | None = None
    role_color: int | None = None


@dataclass(frozen=True)
class GameEvent:
    kind: str
    player: str | None = None
    message: str | None = None
    rank: str | None = None
    raw: str = ""
    custom_id: str | None = None
    custom_format: str | None = None  # set for custom triggers only
    custom_color: str | None = None
    custom_cooldown: float = 0
    custom_name: str | None = None
    custom_destination: str = "chat"
    custom_style: dict | None = None  # embed title, footer and thumbnail templates
    custom_webhook: dict | None = None  # webhook name and icon templates
    custom_captures: dict | None = None  # the named captures of the matching line
    custom_output: dict | None = None  # canonical Discord output carried from the preset
    custom_output_override: bool = False  # true only when the panel explicitly set this trigger output


@dataclass(frozen=True)
class Dialect:
    id: str
    name: str
    out: dict
    inbound: dict
    avatar_url: str | None
    patterns: tuple[tuple[str, regex.Pattern], ...] = field(default=(), compare=False)
    ignore: tuple[regex.Pattern, ...] = field(default=(), compare=False)
    line_prefixes: tuple[regex.Pattern, ...] = field(default=(), compare=False)
    custom_triggers: tuple[tuple[dict, regex.Pattern], ...] = field(default=(), compare=False)
    status_query: tuple | None = field(default=None, compare=False)
    strip_codes: regex.Pattern | None = field(default=None, compare=False)

    @property
    def capabilities(self) -> frozenset[str]:
        caps: set[str] = set()
        if self.out.get("template"):
            caps.add("chat_out")
            if self.out.get("style", "plain") in formatters.COLOR_STYLES:
                caps.add("colors_out")
        kinds = {kind for kind, _ in self.patterns}
        if "chat" in kinds:
            caps.add("chat_in")
        if {"join", "leave"} & kinds:
            caps.add("join_leave")
        if "death" in kinds:
            caps.add("death")
        if "broadcast" in kinds:
            caps.add("server_messages")
        if "advancement" in kinds:
            caps.add("advancements")
        if {"server_ready", "server_stop"} & kinds:
            caps.add("server_status")
        for config, _ in self.custom_triggers:
            caps.update(MODULE_OF_EVENT.get(config.get("name") or config.get("id"), ()))
        return frozenset(caps)

    @property
    def reads_console(self) -> bool:
        return bool(self.patterns or self.custom_triggers)


def deep_merge(base: dict, overrides: dict | None) -> dict:
    """Return ``base`` with ``overrides`` applied; ``None`` values remove keys."""
    merged = copy.deepcopy(base)
    for key, value in (overrides or {}).items():
        if value is None:
            merged.pop(key, None)
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def template_to_regex(template: str) -> str:
    """``<{player}> {message}`` -> ``^<(?P<player>.+?)>\\s+(?P<message>.+)$``."""

    def literal(text: str) -> str:
        return r"\s+".join(re.escape(chunk) for chunk in re.split(r"\s+", text))

    parts, position, used = [], 0, set()
    for match in TEMPLATE_TOKEN_RE.finditer(template):
        parts.append(literal(template[position:match.start()]))
        name = match.group(1)
        parts.append(r".+?" if name in used else TEMPLATE_TOKENS[name])
        if name != "*":
            used.add(name)
        position = match.end()
    parts.append(literal(template[position:]))
    return "^" + "".join(parts) + "$"


def pattern_sources(pattern: str) -> list[str]:
    """Regex source(s) for a pattern written as a template or a regex."""
    if pattern.startswith("re:"):
        return [pattern[3:]]
    if pattern.startswith("^"):
        return [pattern]
    return [template_to_regex(item.strip()) for item in pattern.split("||") if item.strip()]


def _compile_all(pattern: object) -> list[regex.Pattern]:
    if not isinstance(pattern, str) or not pattern.strip() or len(pattern) > MAX_PATTERN_LENGTH:
        return []
    compiled = []
    for source in pattern_sources(pattern.strip()):
        try:
            compiled.append(regex.compile(source))
        except regex.error:
            continue
    return compiled


def _embed_style(value: object) -> dict:
    """Embed title, footer, thumbnail and fields, sanitized; fields are {name, value, inline}."""
    style = _text_fields(value, ("title", "footer", "footer_icon", "thumbnail", "author_name", "author_icon"))
    fields = value.get("fields") if isinstance(value, dict) else None
    kept = []
    for item in (fields if isinstance(fields, list) else [])[:25]:
        if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("value"), str):
            kept.append({"name": item["name"][:256], "value": item["value"][:1024], "inline": bool(item.get("inline", False))})
    if kept:
        style["fields"] = kept
    return style


def _text_fields(value: object, keys: tuple[str, ...]) -> dict:
    """Keep only the named string templates, capped in length."""
    if not isinstance(value, dict):
        return {}
    return {key: value[key][:500] for key in keys if isinstance(value.get(key), str) and value[key].strip()}


def _trigger_list(value: object) -> list:
    return value[:MAX_CUSTOM_TRIGGERS] if isinstance(value, list) else []


def escape_markup(value: str) -> str:
    """Escape Discord markdown in text taken from the game console."""
    return MARKUP_RE.sub(r"\\\1", value)


STATUS_MAX_TIMEOUT = 10.0


def _status_query(data: object) -> tuple | None:
    """(command, count pattern, timeout) of a game's status command, or None when it is not usable."""
    if not isinstance(data, dict):
        return None
    command = data.get("command")
    if not isinstance(command, str) or not command.strip() or len(command) > 100 or "\n" in command or "\r" in command:
        return None
    patterns = _compile_all(data.get("pattern"))
    if not patterns or "count" not in patterns[0].groupindex:
        return None
    timeout = data.get("timeout", 3)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        timeout = 3
    return command.strip(), patterns[0], max(1.0, min(STATUS_MAX_TIMEOUT, float(timeout)))


def parse_status(dialect: Dialect, lines: list[str]) -> tuple[int, int | None] | None:
    """Player count (and maximum, when the game prints one) from a status command's reply.

    The newest matching line wins, so an older reply still in the console window is not used.
    """
    if dialect.status_query is None:
        return None
    pattern = dialect.status_query[1]
    for line in reversed(lines):
        match = _search(pattern, clean_line(dialect, line))
        if match is None or not match.group("count"):
            continue
        maximum = match.group("max") if "max" in pattern.groupindex else None
        return int(match.group("count")), (int(maximum) if maximum else None)
    return None


def _compile_optional(value: object) -> regex.Pattern | None:
    """A regex from the preset, or None when it is missing or invalid."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return regex.compile(value)
    except regex.error:
        return None


def _line_prefixes(value: object) -> tuple[regex.Pattern, ...]:
    if value == "auto":
        return tuple(regex.compile(source) for source in AUTO_PREFIXES)
    return tuple(_compile_all(value))


def _search(pattern: regex.Pattern, text: str):
    try:
        return pattern.search(text, timeout=PATTERN_TIMEOUT)
    except TimeoutError:
        logger.warning("Pattern %r took too long and was skipped; simplify it", pattern.pattern[:80])
        return None


def build_dialect(data: dict) -> Dialect:
    """Compile a merged preset/override document; invalid regexes are skipped."""
    inbound = data.get("in") or {}
    patterns = []
    raw_patterns = inbound.get("patterns") or {}
    for kind in EVENT_KINDS:
        patterns.extend((kind, compiled) for compiled in _compile_all(raw_patterns.get(kind)))
    ignore = tuple(compiled for item in inbound.get("ignore") or [] for compiled in _compile_all(item))
    custom_triggers = []
    for item in _trigger_list(inbound.get("custom_triggers")):
        if not isinstance(item, dict) or not item.get("enabled", True):
            continue
        trigger_id = str(item.get("id") or "")[:64]
        name = str(item.get("name") or trigger_id or "Custom event")[:80]
        source = str(item.get("pattern") or "").strip()
        if not trigger_id or not source or len(source) > MAX_PATTERN_LENGTH:
            continue
        sources = pattern_sources(source)
        if len(sources) != 1:
            continue
        try:
            compiled = regex.compile(sources[0])
        except regex.error:
            continue
        try:
            cooldown = float(item.get("cooldown") or 0)
        except (TypeError, ValueError):
            cooldown = 0
        try:
            priority = max(-100, min(100, int(item.get("priority") or 0)))
        except (TypeError, ValueError):
            priority = 0
        config = {
            "embed_style": _embed_style(item.get("embed_style")),
            "webhook": _text_fields(item.get("webhook"), ("name", "icon")),
            "output": copy.deepcopy(item.get("output")) if isinstance(item.get("output"), dict) else None,
            "output_override": bool(item.get("_panel_output_override")),
            "id": trigger_id, "name": name,
            "message": str(item.get("message") or "{line}")[:1800],
            "format": item.get("format") if item.get("format") in CUSTOM_FORMATS else "embed",
            "destination": item.get("destination") if item.get("destination") in CUSTOM_DESTINATIONS else "chat",
            "priority": priority,
            "color": item.get("color") if isinstance(item.get("color"), str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", item.get("color")) else None,
            "cooldown": max(0, min(3600, cooldown)),
        }
        custom_triggers.append((config, compiled))
    # Higher priority first; the sort is stable, so equal priorities keep their written order.
    custom_triggers.sort(key=lambda entry: -entry[0]["priority"])
    return Dialect(
        id=str(data.get("id", "generic")),
        name=str(data.get("name", data.get("id", "Generic"))),
        out=dict(data.get("out") or {}),
        inbound=dict(inbound),
        avatar_url=data.get("avatar_url") or None,
        patterns=tuple(patterns),
        ignore=ignore,
        line_prefixes=_line_prefixes(inbound.get("line_prefix")),
        strip_codes=_compile_optional(inbound.get("strip_codes")),
        custom_triggers=tuple(custom_triggers),
        status_query=_status_query(inbound.get("status")),
    )


@lru_cache(maxsize=256)
def _cached_dialect(serialized: str) -> Dialect:
    return build_dialect(json.loads(serialized))


def merge_custom_triggers(base: object, overrides: object) -> list:
    """Merge trigger overrides by id, including explicit removal tombstones.

    deep_merge would replace the whole list, so a panel override could not change one trigger.
    An override with ``remove: true`` removes the matching preset trigger.
    """
    order: list[str] = []
    by_id: dict[str, dict] = {}
    for item in base if isinstance(base, list) else []:
        if isinstance(item, dict) and item.get("id"):
            key = str(item["id"])
            if key not in by_id:
                order.append(key)
            by_id[key] = item
    for item in overrides if isinstance(overrides, list) else []:
        if isinstance(item, dict) and item.get("id"):
            key = str(item["id"])
            if item.get("remove") is True:
                by_id.pop(key, None)
                if key in order:
                    order.remove(key)
                continue
            if key in by_id:
                merged = {**by_id[key], **item}
                if "output" in item:
                    merged["_panel_output_override"] = True
                by_id[key] = merged
            else:
                order.append(key)
                by_id[key] = {
                    **item,
                    **({"_panel_output_override": True} if "output" in item else {}),
                }
    return [by_id[key] for key in order]


def dialect_for(preset: dict, overrides: dict | None = None) -> Dialect:
    overrides = overrides if isinstance(overrides, dict) else None
    merged = deep_merge(preset, overrides)
    override_triggers = ((overrides or {}).get("in") or {}).get("custom_triggers")
    if isinstance(override_triggers, list):
        merged.setdefault("in", {})["custom_triggers"] = merge_custom_triggers(
            ((preset.get("in") or {}).get("custom_triggers")), override_triggers,
        )
    return _cached_dialect(json.dumps(merged, sort_keys=True))


def clean_line(dialect: Dialect, line: str) -> str:
    # A carriage return moves the cursor back like a terminal does: consoles redraw their
    # input prompt (e.g. "> ....\r") before each line, so only the text after the last one counts.
    line = line[:MAX_LINE_LENGTH].rstrip("\r\n").rsplit("\r", 1)[-1]
    if dialect.inbound.get("strip_ansi", True):
        line = ANSI_RE.sub("", line)
    if dialect.strip_codes is not None:
        line = dialect.strip_codes.sub("", line)
    for prefix in dialect.line_prefixes:
        match = _search(prefix, line)
        stripped = line[:match.start()] + line[match.end():] if match else line
        if stripped != line:
            line = stripped
            break
    return line.strip()


def is_relay_echo(dialect: Dialect, message: str) -> bool:
    """True for a Discord message we relayed ourselves, printed back by the console."""
    tag = formatters.label(dialect.out)
    text = LEADING_MARKUP_RE.sub("", message)
    variants = {tag, tag.replace("[", "(").replace("]", ")")}
    return any(variant and text.startswith(variant) for variant in variants)


def parse_line(dialect: Dialect, line: str) -> GameEvent | None:
    """Turn one console line into a game event, or ``None`` when irrelevant."""
    cleaned = clean_line(dialect, line)
    if not cleaned or any(_search(pattern, cleaned) for pattern in dialect.ignore):
        return None
    for kind, pattern in dialect.patterns:
        match = _search(pattern, cleaned)
        if match is None:
            continue
        groups = match.groupdict()
        player = (groups.get("player") or "").strip() or None
        message = (groups.get("message") or "").strip() or None
        if (kind == "chat" and (not player or not message)) or (kind == "broadcast" and not message):
            continue
        if kind == "advancement" and not player:
            continue
        if kind in ("chat", "broadcast") and is_relay_echo(dialect, message):
            return None
        return GameEvent(kind, player, message, (groups.get("rank") or "").strip() or None, cleaned)
    for config, pattern in dialect.custom_triggers:
        match = _search(pattern, cleaned)
        if match is None:
            continue
        groups = match.groupdict()
        name = config.get("name") or config.get("id")
        raw_player = (groups.get("player") or "").strip() or None
        raw_message = (groups.get("message") or "").strip() or None
        if (name == "chat" and (not raw_player or not raw_message)) or (name == "broadcast" and not raw_message):
            continue
        if name == "advancement" and not raw_player:
            continue
        if name in ("chat", "broadcast") and raw_message and is_relay_echo(dialect, raw_message):
            return None
        values = {str(index + 1): escape_markup(value or "") for index, value in enumerate(match.groups())}
        values.update({key: escape_markup(value or "") for key, value in groups.items()})
        values.update({"line": escape_markup(cleaned), "server": "{server}"})
        template = config["message"]
        rendered = re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*|[0-9]+)\}", lambda found: values.get(found.group(1), found.group(0)), template)
        return GameEvent(
            (config.get("name") if config.get("name") in EVENT_KINDS else "custom"),
            player=(groups.get("player") or None), message=rendered, raw=cleaned, custom_id=config["id"],
            custom_captures={key: value for key, value in groups.items() if value is not None},
            custom_format=config["format"], custom_color=config["color"],
            custom_cooldown=config["cooldown"], custom_name=config["name"],
            custom_destination=config["destination"],
            custom_style=config["embed_style"], custom_webhook=config["webhook"],
            custom_output=copy.deepcopy(config["output"]) if isinstance(config.get("output"), dict) else None,
            custom_output_override=bool(config.get("output_override")),
        )
    return None


def render_outgoing(dialect: Dialect, chat: ChatOut) -> list[str]:
    """Render console command(s) that broadcast ``chat`` in-game."""
    if "chat_out" not in dialect.capabilities:
        return []
    command = formatters.render(dialect.out, chat)
    return [command] if command else []
