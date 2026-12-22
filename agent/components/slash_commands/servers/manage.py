"""/server manage command group."""

import discord
from discord import app_commands
from utils import config_store as m_config
from utils import access as m_access
from utils import text as m_text
from handlers import status as m_status
from components.views import manage as m_manage_view


server_group = app_commands.Group(name="server", description="Manage Pterodactyl servers")


@server_group.command(name="manage", description="Open the interactive server control panel")
async def server_manage(interaction: discord.Interaction):
    servers = [(sid, name) for sid, name in m_access.configured_servers().items() if m_access.has_server_access(interaction, sid)]
    if not servers:
        return await interaction.response.send_message(f"❌ {m_text.tr(interaction, 'manage.empty')}", ephemeral=True)
    locale = m_text.interaction_locale(interaction)
    view = m_manage_view.ServerManageView(interaction.user.id, servers, locale)
    await interaction.response.defer(ephemeral=True)
    embed = await m_status.build_status_embed(view.server_id, servers[0][1], m_config.load_config(), locale=locale)
    await interaction.followup.send(embed=embed, view=view, ephemeral=True)


COMMANDS = [server_group]
