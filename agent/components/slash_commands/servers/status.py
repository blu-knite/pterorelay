"""/status and /uptime commands."""

import discord
from discord import app_commands
from datetime import datetime, timezone
from utils import config_store as m_config
from utils import panel_api as m_panel
from utils import uptime as m_uptime
from utils import access as m_access
from utils import text as m_text
from handlers import console as m_console
from handlers import status as m_status
from handlers import heartbeat as m_heartbeat


@app_commands.command(name="status", description="Show server status, or all servers without a choice")
@app_commands.describe(server_id="Select a server (leave empty to list all)")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
async def status_cmd(interaction: discord.Interaction, server_id: str | None = None):
    if server_id is None:
        locale = m_text.interaction_locale(interaction)
        servers = sorted(
            ((sid, name) for sid, name in m_access.configured_servers().items() if m_access.has_server_access(interaction, sid)),
            key=lambda item: item[1].lower(),
        )
        if not servers:
            return await interaction.response.send_message(
                embed=m_text.simple_embed(f"ℹ️ {m_text.tr(interaction, 'status.overview_empty')}", discord.Color.yellow()), ephemeral=True)
        lines = m_text.status_overview_lines(
            [(name, m_status.cached_state(sid), m_heartbeat.player_count(sid), sid in m_console.CONSOLE_RELAY_ACTIVE) for sid, name in servers], locale)
        description = ""
        for line in lines:
            if len(description) + len(line) + 1 > 3900:
                description += "\n…"
                break
            description += line + "\n"
        embed = discord.Embed(title=f"🖥️ {m_text.tr(interaction, 'status.overview_title')}", description=description.strip(),
                              color=discord.Color.blurple())
        return await interaction.response.send_message(embed=embed)
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    await interaction.response.defer()
    name = m_access.configured_servers().get(server_id, server_id)
    embed = await m_status.build_status_embed(
        server_id, name, m_config.load_config(), locale=m_text.interaction_locale(interaction),
        actor=m_panel.discord_actor(interaction) if interaction.guild_id is not None else None,
    )
    await interaction.followup.send(embed=embed)


@app_commands.command(name="uptime", description="Show the recorded server uptime")
@app_commands.describe(server_id="Select a server")
@app_commands.autocomplete(server_id=m_access.server_autocomplete)
async def uptime_cmd(interaction: discord.Interaction, server_id: str):
    if not m_access.has_server_access(interaction, server_id):
        return await interaction.response.send_message(embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)
    await interaction.response.defer()
    name = m_access.configured_servers().get(server_id, server_id)
    config = m_config.load_config()
    total = m_uptime.get_current_uptime(config, server_id)
    state = config["uptime_data"].get(server_id, {}).get("state", "unknown")
    last_start = config["uptime_data"].get(server_id, {}).get("last_start")

    embed = discord.Embed(title=f"⏱️ {m_text.tr(interaction, 'uptime.title', name=name)}", color=discord.Color.teal())
    embed.add_field(name=f"📊 {m_text.tr(interaction, 'uptime.current')}", value=f"{m_text.status_emoji(state)} {state.upper()}", inline=True)
    embed.add_field(name=f"⏱️ {m_text.tr(interaction, 'status.uptime')}", value=m_uptime.format_uptime(total), inline=True)
    if last_start:
        dt = datetime.fromtimestamp(last_start, tz=timezone.utc)
        embed.add_field(name=f"🕐 {m_text.tr(interaction, 'uptime.last_start')}", value=discord.utils.format_dt(dt, style="R"), inline=True)
    embed.set_footer(text="Pterodactyl Bot")
    await interaction.followup.send(embed=embed)


COMMANDS = [status_cmd, uptime_cmd]
