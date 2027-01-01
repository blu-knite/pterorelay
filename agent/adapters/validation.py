"""Load-time checks for built-in game presets.

check_preset(data) returns a list of problems; an empty list means the preset is valid.
The schema catches wrong shapes and typos in keys. The regex checks mirror what the engine
compiles, so a broken pattern is reported with its exact location instead of being skipped
without a trace. The engine still loads a preset that has problems and drops only the broken
patterns, so one typo does not disable a whole game.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

import regex
from jsonschema import Draft202012Validator

from adapters.engine import MAX_PATTERN_LENGTH, pattern_sources
from adapters.event_model import is_v2, to_legacy

SCHEMA_PATH = Path(__file__).with_name("preset.schema.json")
SCHEMA_V2_PATH = Path(__file__).with_name("preset.v2.schema.json")
PATTERN_KINDS = ("chat", "broadcast", "join", "leave", "advancement", "death", "server_ready", "server_stop")
KNOWN_TOKENS = {"player", "message", "rank", "*"}
PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))


@lru_cache(maxsize=1)
def _validator_v2() -> Draft202012Validator:
    schema = json.loads(SCHEMA_V2_PATH.read_text(encoding="utf-8"))
    output_schema = json.loads(
        SCHEMA_V2_PATH.with_name("event-output.schema.json").read_text(encoding="utf-8")
    )
    schema_defs = schema.setdefault("$defs", {})
    schema_defs.update({
        key: value for key, value in output_schema["$defs"].items() if key != "output"
    })
    schema_defs["event_output"] = output_schema["$defs"]["output"]
    schema_text = json.dumps(schema).replace(
        "event-output.schema.json#/$defs/output", "#/$defs/event_output"
    )
    return Draft202012Validator(json.loads(schema_text))


def _is_regex(text: str) -> bool:
    return text.startswith("re:") or text.startswith("^")


def _check_text(where: str, text: object, problems: list[str], *, templates: bool = True) -> None:
    """Problems with one pattern: length, unknown placeholders, and whether it compiles."""
    if not isinstance(text, str) or not text.strip():
        return
    text = text.strip()
    if len(text) > MAX_PATTERN_LENGTH:
        problems.append(f"{where}: longer than {MAX_PATTERN_LENGTH} characters")
        return
    if templates and not _is_regex(text):
        for found in PLACEHOLDER_RE.finditer(text):
            if found.group(1) not in KNOWN_TOKENS:
                problems.append(f"{where}: unknown placeholder {{{found.group(1)}}}")
    for source in pattern_sources(text):
        try:
            regex.compile(source)
        except regex.error as error:
            problems.append(f"{where}: invalid pattern ({error})")


def _regex_problems(data: dict) -> list[str]:
    problems: list[str] = []
    inbound = data.get("in")
    if not isinstance(inbound, dict):
        return problems
    line_prefix = inbound.get("line_prefix")
    if line_prefix != "auto":
        _check_text("in.line_prefix", line_prefix, problems, templates=False)
    patterns = inbound.get("patterns") or {}
    if isinstance(patterns, dict):
        for kind in PATTERN_KINDS:
            _check_text(f"in.patterns.{kind}", patterns.get(kind), problems)
    for index, text in enumerate(inbound.get("ignore") or []):
        _check_text(f"in.ignore[{index}]", text, problems, templates=False)
    seen: set[str] = set()
    for index, trigger in enumerate(inbound.get("custom_triggers") or []):
        if not isinstance(trigger, dict):
            continue
        trigger_id = str(trigger.get("id") or "")
        if trigger_id in seen:
            problems.append(f"in.custom_triggers[{index}]: duplicate id {trigger_id!r}")
        seen.add(trigger_id)
        text = trigger.get("pattern")
        _check_text(f"in.custom_triggers[{index}].pattern", text, problems)
        if isinstance(text, str) and not _is_regex(text.strip()) and len(pattern_sources(text.strip())) != 1:
            problems.append(f"in.custom_triggers[{index}].pattern: custom triggers take one pattern, not '||' alternatives")
    status = inbound.get("status")
    if isinstance(status, dict):
        text = status.get("pattern")
        _check_text("in.status.pattern", text, problems, templates=False)
        if isinstance(text, str) and not _is_regex(text.strip()):
            problems.append("in.status.pattern: must be a regex (start with ^ or re:) with a named group 'count'")
        elif isinstance(text, str) and text.strip():
            try:
                if "count" not in regex.compile(text.strip()).groupindex:
                    problems.append("in.status.pattern: missing named group 'count'")
            except regex.error:
                pass  # already reported above
    return problems


def check_preset(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["preset must be a JSON object"]
    validator = _validator_v2() if is_v2(data) else _validator()
    problems = [
        f"{'/'.join(map(str, error.path)) or '<root>'}: {error.message}"
        for error in sorted(validator.iter_errors(data), key=lambda error: list(error.path))
    ]
    if is_v2(data):
        for name, event in (data.get("events") or {}).items():
            if isinstance(event, dict) and event.get("embed_style") and not event.get("embed"):
                problems.append(f"events/{name}: embed_style needs \"embed\": true")
    problems.extend(_regex_problems(to_legacy(data)))
    return problems


def check_file(path: Path) -> list[str]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        return [f"invalid JSON at line {error.lineno}: {error.msg}"]
    return check_preset(data)
