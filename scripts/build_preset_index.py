"""Validate the community game setups in presets/ and write presets/index.json.

    python scripts/build_preset_index.py           # validate and write the index
    python scripts/build_preset_index.py --check   # validate and fail if the index is out of date

Each presets/<id>.json is a setup in the panel's Export setup format plus a name,
description, author and status. The panel lists index.json in Browse presets and
fetches the files from jsDelivr.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import regex

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from adapters.engine import (  # noqa: E402
    CUSTOM_DESTINATIONS, CUSTOM_FORMATS, MAX_CUSTOM_TRIGGERS, _compile_all, pattern_sources,
)
from adapters.registry import presets as builtin_presets  # noqa: E402

PRESET_DIR = ROOT / "presets"
INDEX_NAME = "index.json"
ID_RE = re.compile(r"^[a-z0-9-]{1,64}$")
COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
STATUSES = ("verified", "likely", "unverified")
EVENT_KEYS = {"join", "leave", "death", "advancement", "broadcast", "server"}
FEATURES = {"chat_out", "colors_out", "chat_in", "join_leave", "death", "advancements", "server_messages", "server_status"}
PATTERN_KEYS = {"chat", "broadcast", "join", "leave", "advancement", "death", "server_ready", "server_stop"}
# Same limits as the panel's integration form, so an imported setup can be saved.
LIMITS = {"name": 100, "description": 1000, "author": 100}
MAX_PATTERN_LENGTH = 500


def _check_pattern(value: object, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, str) or len(value) > MAX_PATTERN_LENGTH:
        return [f"{where} must be a string of at most {MAX_PATTERN_LENGTH} characters"]
    if value.strip() in ("", "auto"):
        return []
    errors = []
    for source in pattern_sources(value.strip()):
        try:
            regex.compile(source)
        except regex.error as error:
            errors.append(f"{where} does not compile: {error}")
    return errors


CUSTOM_TRIGGER_KEYS = {"id", "name", "enabled", "pattern", "message", "format", "destination", "color", "cooldown", "priority"}


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_custom_triggers(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_CUSTOM_TRIGGERS:
        return [f"overrides.in.custom_triggers must be a list of at most {MAX_CUSTOM_TRIGGERS} triggers"]
    errors, seen = [], set()
    for number, item in enumerate(value, 1):
        where = f"custom trigger {number}"
        if not isinstance(item, dict):
            errors.append(f"{where} must be an object")
            continue
        if set(item) - CUSTOM_TRIGGER_KEYS:
            errors.append(f"{where} has unknown fields: {', '.join(sorted(set(item) - CUSTOM_TRIGGER_KEYS))}")
        trigger_id = item.get("id")
        if not isinstance(trigger_id, str) or not ID_RE.match(trigger_id):
            errors.append(f"{where}: id must be lowercase letters, digits and dashes (at most 64)")
        elif trigger_id in seen:
            errors.append(f"{where}: id {trigger_id!r} is used twice")
        else:
            seen.add(trigger_id)
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            errors.append(f"{where}: name is required (at most 80 characters)")
        pattern = item.get("pattern")
        if not isinstance(pattern, str) or not pattern.strip():
            errors.append(f"{where}: pattern is required")
        else:
            errors += _check_pattern(pattern, f"{where} pattern")
            if len(pattern_sources(pattern.strip())) != 1:
                errors.append(f"{where}: use a single pattern, without || alternatives")
        message = item.get("message")
        if message is not None and (not isinstance(message, str) or len(message) > 1800):
            errors.append(f"{where}: message must be a string of at most 1800 characters")
        if item.get("format") not in (None, *CUSTOM_FORMATS):
            errors.append(f"{where}: format must be one of {', '.join(CUSTOM_FORMATS)}")
        if item.get("destination") not in (None, *CUSTOM_DESTINATIONS):
            errors.append(f"{where}: destination must be one of {', '.join(CUSTOM_DESTINATIONS)}")
        color = item.get("color")
        if color is not None and not (isinstance(color, str) and COLOR_RE.match(color)):
            errors.append(f"{where}: color must be #RRGGBB")
        cooldown = item.get("cooldown")
        if cooldown is not None and not (_number(cooldown) and 0 <= cooldown <= 3600):
            errors.append(f"{where}: cooldown must be 0 to 3600 seconds")
        priority = item.get("priority")
        if priority is not None and not (isinstance(priority, int) and not isinstance(priority, bool) and -100 <= priority <= 100):
            errors.append(f"{where}: priority must be a whole number from -100 to 100")
        if item.get("enabled") is not None and not isinstance(item["enabled"], bool):
            errors.append(f"{where}: enabled must be true or false")
    return errors


def _check_status(value: object) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, dict):
        return ["in.status must be an object with command, pattern and timeout"]
    errors = []
    unknown = set(value) - {"command", "pattern", "timeout"}
    if unknown:
        errors.append(f"status has unknown fields: {', '.join(sorted(unknown))}")
    command = value.get("command")
    if not isinstance(command, str) or not command.strip() or len(command) > 100 or "\n" in command or "\r" in command:
        errors.append("status.command must be one line of at most 100 characters")
    pattern = value.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        errors.append("status.pattern is required")
    else:
        errors += _check_pattern(pattern, "status.pattern")
        if len(pattern_sources(pattern.strip())) != 1:
            errors.append("status.pattern must be a single pattern")
        elif not any("count" in compiled.groupindex for compiled in _compile_all(pattern)):
            errors.append("status.pattern needs a named group (?P<count>...) for the player count")
    timeout = value.get("timeout", 3)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 10:
        errors.append("status.timeout must be 1 to 10 seconds")
    return errors


def _check_overrides(overrides: object) -> list[str]:
    if overrides is None:
        return []
    if not isinstance(overrides, dict) or not set(overrides) <= {"out", "in", "avatar_url"}:
        return ["overrides may only contain out, in and avatar_url"]
    errors = []
    inbound = overrides.get("in") or {}
    if not isinstance(inbound, dict):
        return ["overrides.in must be an object"]
    errors += _check_pattern(inbound.get("line_prefix"), "line_prefix")
    patterns = inbound.get("patterns") or {}
    if not isinstance(patterns, dict) or not set(patterns) <= PATTERN_KEYS:
        errors.append(f"overrides.in.patterns may only contain {', '.join(sorted(PATTERN_KEYS))}")
    else:
        for key, value in patterns.items():
            errors += _check_pattern(value, f"{key} pattern")
    ignore = inbound.get("ignore") or []
    if not isinstance(ignore, list) or len(ignore) > 20:
        errors.append("overrides.in.ignore must be a list of at most 20 patterns")
    else:
        for item in ignore:
            errors += _check_pattern(item, "ignore pattern")
    errors += _check_custom_triggers(inbound.get("custom_triggers"))
    errors += _check_status(inbound.get("status"))
    if "out" in overrides and not isinstance(overrides["out"], dict):
        errors.append("overrides.out must be an object")
    avatar = overrides.get("avatar_url")
    if avatar is not None and (not isinstance(avatar, str) or not avatar.startswith("https://")):
        errors.append("avatar_url must start with https://")
    return errors


def validate(path: Path, games: set[str]) -> list[str]:
    """Problems with one setup file; an empty list means it is valid."""
    if not ID_RE.match(path.stem):
        return ["the file name must be lowercase letters, digits and dashes (at most 64) plus .json"]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return [f"invalid JSON: {error}"]
    if not isinstance(data, dict):
        return ["the file must contain a JSON object"]
    errors = []
    if data.get("format") != "pterorelay-game" or data.get("version") != 1:
        errors.append('format must be "pterorelay-game" and version 1 (use Export setup in the panel)')
    if data.get("game") not in games:
        errors.append(f"game must be one of the built-in presets: {', '.join(sorted(games))}")
    for key, limit in LIMITS.items():
        value = data.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            errors.append(f"{key} is required (at most {limit} characters)")
    if data.get("status") not in STATUSES:
        errors.append(f"status must be one of {', '.join(STATUSES)}")
    colors = data.get("event_colors")
    if colors is not None and (not isinstance(colors, dict) or not set(colors) <= EVENT_KEYS
                               or not all(isinstance(value, str) and COLOR_RE.match(value) for value in colors.values())):
        errors.append("event_colors must map event names to #RRGGBB colours")
    disabled = data.get("disabled_features", [])
    if not isinstance(disabled, list) or not all(isinstance(item, str) and item in FEATURES for item in disabled):
        errors.append(f"disabled_features may only contain {', '.join(sorted(FEATURES))}")
    errors += _check_overrides(data.get("overrides"))
    return errors


def build_index(directory: Path = PRESET_DIR) -> dict:
    """Validate every setup and return the index; raises ValueError listing all problems."""
    # "generic" (Custom in the panel) is allowed: it is how setups for games without a preset are shared.
    games = set(builtin_presets())
    problems, entries = [], []
    for path in sorted(directory.glob("*.json")):
        if path.name == INDEX_NAME:
            continue
        errors = validate(path, games)
        if errors:
            problems += [f"{path.name}: {error}" for error in errors]
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        entries.append({
            "id": path.stem, "file": path.name, "name": data["name"].strip(), "game": data["game"],
            "description": data["description"].strip(), "author": data["author"].strip(), "status": data["status"],
        })
    if problems:
        raise ValueError("\n".join(problems))
    return {"version": 1, "presets": entries}


def render(index: dict) -> str:
    return json.dumps(index, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str]) -> int:
    try:
        index = build_index()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    target = PRESET_DIR / INDEX_NAME
    text = render(index)
    if "--check" in argv:
        current = target.read_text(encoding="utf-8") if target.exists() else ""
        if current.replace("\r\n", "\n") != text:
            print(f"{target.relative_to(ROOT)} is out of date; run python scripts/build_preset_index.py", file=sys.stderr)
            return 1
        print(f"{len(index['presets'])} presets valid, index up to date")
        return 0
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print(f"Wrote {target.relative_to(ROOT)} with {len(index['presets'])} presets")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
