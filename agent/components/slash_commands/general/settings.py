"""/settings command."""

import discord
from discord import app_commands
from utils import state as m_state
from utils import text as m_text


@app_commands.command(name="settings", description="Open PteroRelay settings in the Pterodactyl panel")
async def settings_cmd(interaction: discord.Interaction):
    """Return an authenticated panel link; the URL itself never grants access."""
    if not m_state.PANEL_PUBLIC_URL:
        return await interaction.response.send_message(
            m_text.tr(interaction, "settings.unavailable"), ephemeral=True
        )
    view = discord.ui.View(timeout=60)
    view.add_item(discord.ui.Button(
        label=m_text.tr(interaction, "settings.open"),
        url=f"{m_state.PANEL_PUBLIC_URL}/account/pterorelay",
        emoji="⚙️",
    ))
    embed = discord.Embed(
        title=m_text.tr(interaction, "settings.title"),
        description=m_text.tr(interaction, "settings.description"),
        color=discord.Color.blurple(),
    )
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


COMMANDS = [settings_cmd]
