"""/link command."""

import discord
from discord import app_commands
import aiohttp
import asyncio
from utils import state as m_state
from utils import panel_api as m_panel
from utils import text as m_text


@app_commands.command(name="link", description="Create a code to link a Pterodactyl server to this Discord server")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def link_cmd(interaction: discord.Interaction):
    """Only members with Manage Server may let a panel server join this Discord server."""
    permissions = getattr(interaction.user, "guild_permissions", None)
    if interaction.guild_id is None or not (permissions and permissions.manage_guild):
        return await interaction.response.send_message(
            "❌ Only members with the Manage Server permission can create link codes.", ephemeral=True
        )
    await interaction.response.defer(ephemeral=True)
    try:
        data = await m_state.AGENT_CLIENT.link_code(await m_panel.get_http_session(), str(interaction.guild_id), str(interaction.user.id))
    except aiohttp.ClientResponseError as exc:
        message = "The panel does not know this Discord server yet; try again in a minute." if exc.status == 404 else m_text.error_msg(exc)
        return await interaction.followup.send(f"❌ {message}", ephemeral=True)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return await interaction.followup.send("❌ The panel is unreachable.", ephemeral=True)
    await interaction.followup.send(
        f"🔗 Link code: **`{data['code']}`** (valid for 15 minutes, single use).\n"
        "Give it to the server owner: in the panel, open the server → **Discord** → **Link with a code**.",
        ephemeral=True,
    )


COMMANDS = [link_cmd]
