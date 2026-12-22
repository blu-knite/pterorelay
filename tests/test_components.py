import config_helpers  # noqa: F401 (keeps the repo's .env and config.json untouched)
import os
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
from zipfile import ZipFile

from handlers import slash_commands
from scripts.build_agent_bundle import build
from utils.context import ComponentContext

RELAYLOGS = slash_commands.COMPONENTS / "debug" / "relaylogs.py"


async def autocomplete(interaction, current):
    return []


def make_ctx(client=None, access=True):
    return ComponentContext(
        logger=logging.getLogger("test"),
        agent_client=lambda: client,
        get_http_session=AsyncMock(return_value="session"),
        server_uuid=lambda server: f"uuid-{server}",
        has_server_access=lambda interaction, server: access,
        server_autocomplete=autocomplete,
        tr=lambda interaction, key, **values: key,
        simple_embed=lambda message, color=None: message,
    )


def make_interaction():
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def load_relaylogs(ctx):
    module = slash_commands._import(RELAYLOGS)
    return module, module.build(ctx)


class LoaderTests(unittest.TestCase):
    def test_discovery_finds_components_and_skips_package_files(self):
        names = {path.stem for path in slash_commands.discover()}
        self.assertIn("relaylogs", names)
        self.assertNotIn("__init__", names)

    def test_debug_component_is_off_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENABLE_DEBUG_COMMANDS", None)
            tree = MagicMock()
            registered = slash_commands.load(tree, make_ctx())
            self.assertNotIn("relaylogs", registered)
            self.assertFalse(any(call.args[0].name == "relaylogs" for call in tree.add_command.call_args_list))

    def test_debug_component_registers_when_enabled(self):
        with patch.dict(os.environ, {"ENABLE_DEBUG_COMMANDS": "true"}):
            tree = MagicMock()
            registered = slash_commands.load(tree, make_ctx())
            self.assertIn("relaylogs", registered)
            self.assertTrue(any(call.args[0].name == "relaylogs" for call in tree.add_command.call_args_list))

    def test_components_keep_their_own_behaviour_and_broken_ones_are_skipped(self):
        def component(name, value):
            return (f"from discord import app_commands\n"
                    f"def build(ctx):\n"
                    f"    @app_commands.command(name='{name}', description='d')\n"
                    f"    async def cmd(interaction):\n"
                    f"        return '{value}'\n"
                    f"    return cmd\n")

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "slash"
            (root / "misc").mkdir(parents=True)
            (root / "misc" / "alpha.py").write_text(component("alpha", "A"))
            (root / "misc" / "beta.py").write_text(component("beta", "B"))
            (root / "misc" / "broken.py").write_text("raise RuntimeError('nope')\n")
            tree = MagicMock()
            with self.assertLogs("test-loader", level="ERROR") as logs:
                registered = slash_commands.load(tree, make_ctx(), logging.getLogger("test-loader"), root=root)
            self.assertEqual(registered, ["alpha", "beta"])
            self.assertTrue(any("misc/broken" in line for line in logs.output))
            commands = {call.args[0].name: call.args[0] for call in tree.add_command.call_args_list}
            import asyncio
            self.assertEqual(asyncio.run(commands["alpha"].callback(None)), "A")
            self.assertEqual(asyncio.run(commands["beta"].callback(None)), "B")


class RelayLogsTests(unittest.IsolatedAsyncioTestCase):
    async def test_shows_only_the_requested_last_lines_ephemerally(self):
        client = MagicMock()
        client.logs = AsyncMock(return_value=["line-a", "line-b", "line-c", "line-d"])
        _, command = load_relaylogs(make_ctx(client=client))
        interaction = make_interaction()
        await command.callback(interaction, server="aaaa1111", lines=2)
        client.logs.assert_awaited_once_with("session", "uuid-aaaa1111")
        text = interaction.followup.send.call_args.args[0]
        self.assertIn("line-c", text)
        self.assertIn("line-d", text)
        self.assertNotIn("line-b", text)
        self.assertTrue(interaction.followup.send.call_args.kwargs["ephemeral"])

    async def test_output_stays_within_discord_limit_and_keeps_newest_lines(self):
        client = MagicMock()
        client.logs = AsyncMock(return_value=[f"{i:03d} " + "x" * 300 for i in range(10)])
        _, command = load_relaylogs(make_ctx(client=client))
        interaction = make_interaction()
        await command.callback(interaction, server="aaaa1111", lines=10)
        text = interaction.followup.send.call_args.args[0]
        self.assertLessEqual(len(text), 2000)
        self.assertIn("009", text)

    async def test_denied_without_server_access(self):
        client = MagicMock()
        client.logs = AsyncMock()
        _, command = load_relaylogs(make_ctx(client=client, access=False))
        interaction = make_interaction()
        await command.callback(interaction, server="aaaa1111", lines=5)
        client.logs.assert_not_awaited()
        interaction.response.send_message.assert_awaited_once()

    async def test_reports_read_failure_instead_of_crashing(self):
        client = MagicMock()
        client.logs = AsyncMock(side_effect=RuntimeError("wings offline"))
        _, command = load_relaylogs(make_ctx(client=client))
        interaction = make_interaction()
        await command.callback(interaction, server="aaaa1111", lines=5)
        self.assertIn("wings offline", interaction.followup.send.call_args.args[0])

    async def test_reports_unconfigured_agent(self):
        _, command = load_relaylogs(make_ctx(client=None))
        interaction = make_interaction()
        await command.callback(interaction, server="aaaa1111", lines=5)
        interaction.response.send_message.assert_awaited_once()


class BundleTests(unittest.TestCase):
    def test_bundle_ships_the_component_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "agent.zip"
            build(output)
            names = set(ZipFile(output).namelist())
        for expected in ("handlers/slash_commands.py", "components/slash_commands/debug/relaylogs.py",
                         "utils/context.py", "adapters/validation.py"):
            self.assertIn(expected, names)


if __name__ == "__main__":
    unittest.main()
