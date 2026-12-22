"""/console command."""

import logging
import discord
from discord import app_commands
import aiohttp
import asyncio

from utils import panel_api as m_panel
from utils import access as m_access
from utils import text as m_text

logger = logging.getLogger("ptero-bot")


@app_commands.command(name="console", description="Send an authorized command to the game server console")
@app_commands.describe(server_id="Select a server", command="A single console command")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
async def console_cmd(interaction: discord.Interaction, server_id: str, command: str):
    # The panel independently checks the configured command channel.
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(
            embed=m_text.simple_embed(m_text.tr(interaction, "access.denied"), discord.Color.red()), ephemeral=True
        )
    await interaction.response.defer(ephemeral=True)
    try:
        await m_panel.send_console_command(server_id, command, m_panel.discord_actor(interaction))
        await interaction.followup.send(
            embed=m_text.simple_embed("✅ Command accepted by the server.", discord.Color.green()), ephemeral=True
        )
    except ValueError as exc:
        await interaction.followup.send(embed=m_text.simple_embed(f"❌ {exc}", discord.Color.red()), ephemeral=True)
    except (aiohttp.ClientError, asyncio.TimeoutError, PermissionError) as exc:
        logger.warning("Console command failed for %s: %s", server_id, exc)
        await interaction.followup.send(
            embed=m_text.simple_embed("❌ The console command was rejected.", discord.Color.red()), ephemeral=True
        )


COMMANDS = [console_cmd]
