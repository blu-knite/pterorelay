"""Try custom triggers against console lines without a running server.

Usage:
    python scripts/test_trigger.py --game source --pack presets/counter-strike-round-events.json \
        'L 12/16/2026 - 18:22:49: World triggered "Round_Start"'
    python scripts/test_trigger.py --game generic --triggers my-triggers.json < console.log

``--pack`` takes a setup file (the *Export setup* format, as in presets/); ``--triggers`` takes a JSON
array of triggers. Lines come from the arguments, or from standard input when there are none.
Prints what the agent would do with each line, so patterns can be checked before they go live.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from adapters.engine import dialect_for, parse_line  # noqa: E402
from adapters.registry import get_preset  # noqa: E402


def load_overrides(args: argparse.Namespace) -> dict:
    overrides: dict = {}
    if args.pack:
        overrides = json.loads(Path(args.pack).read_text(encoding="utf-8")).get("overrides") or {}
    if args.triggers:
        triggers = json.loads(Path(args.triggers).read_text(encoding="utf-8"))
        overrides = {**overrides, "in": {**(overrides.get("in") or {}), "custom_triggers": triggers}}
    return overrides


def describe(event, server: str) -> str:
    if event is None:
        return "no event"
    if event.kind != "custom":
        return f"built-in event: {event.kind} (a built-in event wins over custom triggers)"
    text = (event.message or "").replace("{server}", server)
    details = f"format={event.custom_format} destination={event.custom_destination} cooldown={event.custom_cooldown:g}s"
    return f"custom trigger {event.custom_id!r}: {details}\n    -> {text}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--game", default="generic", help="built-in game preset to start from (default: generic)")
    parser.add_argument("--pack", help="setup file with overrides.in.custom_triggers")
    parser.add_argument("--triggers", help="JSON file holding an array of triggers")
    parser.add_argument("--server", default="My Server", help="name used for {server}")
    parser.add_argument("lines", nargs="*", help="console lines; standard input is read when empty")
    args = parser.parse_args(argv)
    preset = get_preset(args.game)
    if preset is None:
        print(f"Unknown game preset {args.game!r}", file=sys.stderr)
        return 2
    dialect = dialect_for(preset, load_overrides(args))
    print(f"{len(dialect.custom_triggers)} custom trigger(s) active in the {dialect.name} setup\n")
    lines = args.lines or [line.rstrip("\n") for line in sys.stdin]
    for line in lines:
        print(f"{line}\n  {describe(parse_line(dialect, line), args.server)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
