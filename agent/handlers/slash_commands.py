"""Loads slash commands from components/slash_commands/<category>/<name>.py.

A component module either defines COMMANDS (a list of app_commands objects, built at import time) or
build(ctx) (returns one command and gets the context). An optional module-level enabled(ctx) -> bool
turns a component off without deleting it. A component that
fails to import or register is logged and skipped; the other components still load.
"""
from __future__ import annotations

import importlib.util
import logging
from pathlib import Path

COMPONENTS = Path(__file__).resolve().parent.parent / "components" / "slash_commands"


def discover(root: Path = COMPONENTS) -> list[Path]:
    if not root.is_dir():
        return []
    return [
        file
        for category in sorted(root.iterdir())
        if category.is_dir() and not category.name.startswith(("_", "."))
        for file in sorted(category.glob("*.py"))
        if not file.name.startswith("_")
    ]


def _import(path: Path):
    # Each file gets its own module name, so two components can never share state by accident.
    name = f"components.slash_commands.{path.parent.name}.{path.stem}"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load(tree, ctx, logger: logging.Logger | None = None, root: Path = COMPONENTS) -> list[str]:
    """Register every enabled component on the command tree. Returns the registered command names."""
    logger = logger or logging.getLogger("ptero-bot")
    registered: list[str] = []
    for path in discover(root):
        label = f"{path.parent.name}/{path.stem}"
        try:
            module = _import(path)
            if hasattr(module, "enabled") and not module.enabled(ctx):
                logger.info("Component %s is disabled", label)
                continue
            if hasattr(module, "COMMANDS"):
                commands = list(module.COMMANDS)  # commands defined at import time (no context needed)
            else:
                commands = [module.build(ctx)]  # commands that need the context
            for command in commands:
                tree.add_command(command)
                registered.append(command.name)
        except Exception:
            logger.exception("Component %s failed to load and was skipped", label)
    logger.info("Loaded %d slash component(s): %s", len(registered), ", ".join(registered) or "none")
    return registered
