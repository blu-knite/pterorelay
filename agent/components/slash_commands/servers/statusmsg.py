"""Live status embed commands."""

import discord
from discord import app_commands
from utils import config_store as m_config
from utils import access as m_access
from utils import text as m_text
from handlers import client as m_client
from handlers import status as m_status


@app_commands.command(name="setstatusmsg", description="Create a live status embed for a server in this channel")
@app_commands.describe(server_id="Select a server")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def setstatusmsg(interaction: discord.Interaction, server_id: str):
    # Default permissions can be changed by the Discord server; the server itself must be visible here.
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    await interaction.response.defer()
    config = m_config.load_config()
    name = m_access.configured_servers().get(server_id, server_id)
    embed = await m_status.build_status_embed(server_id, name, config, locale=m_text.interaction_locale(interaction))
    msg = await interaction.channel.send(embed=embed)
    async with m_config.edit_config() as latest:
        latest["status_messages"][server_id] = {
            "channel_id": str(interaction.channel_id),
            "message_id": str(msg.id),
        }
    await interaction.followup.send(
        embed=m_text.simple_embed(f"✅ Live status for **{name}** is set! It updates every 30s.", discord.Color.green()),
        ephemeral=True
    )


@app_commands.command(name="removestatusmsg", description="Remove the live status embed for a server")
@app_commands.describe(server_id="Select a server")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def removestatusmsg(interaction: discord.Interaction, server_id: str):
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    await interaction.response.defer()
    config = m_config.load_config()
    name = m_access.configured_servers().get(server_id, server_id)
    if server_id not in config["status_messages"]:
        return await interaction.followup.send(embed=m_text.simple_embed(f"ℹ️ **{name}** has no live status embed.", discord.Color.yellow()))
    async with m_config.edit_config() as latest:
        info = latest["status_messages"].pop(server_id, None)
    if not info:
        return await interaction.followup.send(embed=m_text.simple_embed(f"ℹ️ **{name}** has no live status embed.", discord.Color.yellow()))
    try:
        ch = m_client.bot.get_channel(int(info["channel_id"]))
        if ch:
            msg = await ch.fetch_message(int(info["message_id"]))
            await msg.delete()
    except Exception:
        pass
    await interaction.followup.send(embed=m_text.simple_embed(f"✅ Live status for **{name}** removed.", discord.Color.orange()))


COMMANDS = [setstatusmsg, removestatusmsg]
