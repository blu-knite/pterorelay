"""/start, /stop and /restart commands."""

import discord
from discord import app_commands
import aiohttp
from utils import panel_api as m_panel
from utils import access as m_access
from utils import text as m_text
from handlers import status as m_status
from components.views import confirm as m_confirm


@app_commands.command(name="start", description="Start a Pterodactyl server")
@app_commands.describe(server_id="Select a server")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
async def start(interaction: discord.Interaction, server_id: str):
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    await interaction.response.defer()
    name = m_access.configured_servers().get(server_id, server_id)
    try:
        status = await m_panel.get_server_status(server_id)
        if status["current_state"] == "running":
            return await interaction.followup.send(embed=m_text.simple_embed(f"🟢 {m_text.tr(interaction, 'power.running', name=name)}", discord.Color.yellow()))
        success, state = await m_status.execute_power_and_wait(
            server_id, "start", actor=m_panel.discord_actor(interaction)
        )
        if success:
            await interaction.followup.send(embed=m_text.simple_embed(f"✅ {m_text.tr(interaction, 'power.started', name=name)}", discord.Color.green()))
        else:
            await interaction.followup.send(embed=m_text.simple_embed(
                f"⚠️ {m_text.tr(interaction, 'power.timeout', state=state.upper())}", discord.Color.yellow()
            ))
    except aiohttp.ClientResponseError as e:
        await interaction.followup.send(embed=m_text.simple_embed(f"❌ {m_text.error_msg(e, m_text.interaction_locale(interaction))}", discord.Color.red()))


@app_commands.command(name="stop", description="Stop a Pterodactyl server")
@app_commands.describe(server_id="Select a server")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
async def stop(interaction: discord.Interaction, server_id: str):
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    name = m_access.configured_servers().get(server_id, server_id)
    try:
        status = await m_panel.get_server_status(server_id)
        if status["current_state"] == "offline":
            return await interaction.response.send_message(embed=m_text.simple_embed(f"🔴 {m_text.tr(interaction, 'power.offline', name=name)}", discord.Color.yellow()))
    except aiohttp.ClientResponseError as e:
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.error_msg(e, m_text.interaction_locale(interaction))}", discord.Color.red()))
    embed = discord.Embed(title=f"🛑 {m_text.tr(interaction, 'power.confirm_stop_title')}", description=m_text.tr(interaction, "power.confirm_stop", name=name), color=discord.Color.orange())
    await interaction.response.send_message(
        embed=embed, view=m_confirm.ConfirmView("stop", server_id, name, interaction.user.id, m_text.interaction_locale(interaction))
    )


@app_commands.command(name="restart", description="Restart a Pterodactyl server")
@app_commands.describe(server_id="Select a server")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
async def restart(interaction: discord.Interaction, server_id: str):
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    name = m_access.configured_servers().get(server_id, server_id)
    embed = discord.Embed(title=f"🔄 {m_text.tr(interaction, 'power.confirm_restart_title')}", description=m_text.tr(interaction, "power.confirm_restart", name=name), color=discord.Color.blue())
    await interaction.response.send_message(
        embed=embed, view=m_confirm.ConfirmView("restart", server_id, name, interaction.user.id, m_text.interaction_locale(interaction))
    )


COMMANDS = [start, stop, restart]
