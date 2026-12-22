# Components

Each folder under `components/` is one kind of Discord interaction. Each module in a category
folder is one command.

    components/slash_commands/<category>/<name>.py

A slash command module must define:

    def build(ctx) -> app_commands.Command:   # ctx is utils.context.ComponentContext

and may define:

    def enabled(ctx) -> bool:                 # default True; False skips the module

Use `build(ctx)` to create the command inside a function so each command gets its own closure.
Components must not import `bot.py`; take what you need from `ctx`. A module that raises while
loading is logged and skipped.
