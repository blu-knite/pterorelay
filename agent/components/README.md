# Components

Each folder under `components/` is one kind of Discord interaction. Slash commands live in
`components/slash_commands/<category>/<name>.py`, one module per related group of commands.
Shared Discord UI (buttons, selects, views) lives in `components/views/`.

A slash command module can define either of these:

    COMMANDS = [start, stop, restart]          # app_commands objects built at import time

or, when the command needs the runtime context:

    def build(ctx) -> app_commands.Command:    # ctx is utils.context.ComponentContext

and may define:

    def enabled(ctx) -> bool:                  # default True; False skips the module

Components use `utils/`, `handlers/` and `m_*` aliases for shared code. They must not import
`bot.py`, which is the entry point and runs as `__main__`. A module that raises while loading is
logged and skipped; the other components still load.
