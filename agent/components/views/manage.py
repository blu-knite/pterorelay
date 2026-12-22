"""The interactive server control panel."""

import logging
import discord
import aiohttp
import asyncio
from i18n import normalize_locale, translate

from utils import state as m_state
from utils import config_store as m_config
from utils import panel_api as m_panel
from utils import access as m_access
from utils import text as m_text
from handlers import status as m_status

logger = logging.getLogger("ptero-bot")


class ManageServerSelect(discord.ui.Select):
    def __init__(self, servers: list[tuple[str, str]], selected: str, locale: str = m_state.DEFAULT_LOCALE):
        options = [
            discord.SelectOption(label=name[:100], value=sid, default=sid == selected)
            for sid, name in servers[:25]
        ]
        super().__init__(placeholder=translate("common.select_server", locale), options=options)

    async def callback(self, interaction: discord.Interaction):
        view: ServerManageView = self.view  # type: ignore[assignment]
        view.server_id = self.values[0]
        view.refresh_select()
        await interaction.response.defer()
        await view.render(interaction)


class ServerManageView(discord.ui.View):
    def __init__(self, requester_id: int, servers: list[tuple[str, str]], locale: str = m_state.DEFAULT_LOCALE):
        super().__init__(timeout=180)
        self.requester_id = requester_id
        self.locale = normalize_locale(locale, m_state.DEFAULT_LOCALE)
        labels = {"refresh_button": "button.refresh", "settings_button": "button.settings"}
        for name, key in labels.items():
            getattr(self, name).label = translate(key, self.locale)
        self.servers = servers[:25]
        self.server_id: str | None = self.servers[0][0] if self.servers else None
        self.refresh_select()

    def refresh_select(self) -> None:
        for child in list(self.children):
            if isinstance(child, ManageServerSelect):
                self.remove_item(child)
        if self.servers and self.server_id:
            self.add_item(ManageServerSelect(self.servers, self.server_id, self.locale))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id:
            await interaction.response.send_message(f"❌ {translate('manage.not_owner', self.locale)}", ephemeral=True)
            return False
        if self.server_id is None:
            return False
        if not m_access.has_server_access(interaction, self.server_id):
            await interaction.response.send_message(f"❌ {translate('access.denied', self.locale)}", ephemeral=True)
            return False
        return True

    async def render(self, interaction: discord.Interaction) -> None:
        config = m_config.load_config()
        if self.server_id is None or self.server_id not in m_access.configured_servers():
            embed = discord.Embed(
                title=f"🖥️ {translate('manage.title', self.locale)}",
                description=translate("manage.empty", self.locale),
                color=discord.Color.blue(),
            )
            return await interaction.edit_original_response(embed=embed, view=self)
        name = m_access.configured_servers().get(self.server_id, self.server_id)
        embed = await m_status.build_status_embed(self.server_id, name, config, locale=self.locale)
        await interaction.edit_original_response(embed=embed, view=self)

    async def run_power(self, interaction: discord.Interaction, action: str) -> None:
        if self.server_id is None:
            return await interaction.response.send_message(f"❌ {translate('manage.add_first', self.locale)}", ephemeral=True)
        await interaction.response.defer()
        try:
            success, state = await m_status.execute_power_and_wait(
                self.server_id, action, actor=m_panel.discord_actor(interaction)
            )
            name = m_access.configured_servers().get(self.server_id, self.server_id)
            embed = await m_status.build_status_embed(self.server_id, name, m_config.load_config(), locale=self.locale)
            embed.description = (
                f"✅ {translate('manage.action_done', self.locale, {'action': action})}"
                if success else f"⚠️ {translate('manage.action_timeout', self.locale, {'state': state.upper()})}"
            )
            await interaction.edit_original_response(embed=embed, view=self)
        except aiohttp.ClientResponseError as exc:
            await interaction.edit_original_response(embed=m_text.simple_embed(f"❌ {m_text.error_msg(exc, self.locale)}", discord.Color.red()), view=self)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.warning("Power action %s for %s failed: %s", action, self.server_id, exc)
            await interaction.edit_original_response(
                embed=m_text.simple_embed(f"❌ {translate('error.panel', self.locale)}", discord.Color.red()), view=self
            )

    @discord.ui.button(label="Start", emoji="▶️", style=discord.ButtonStyle.success, row=1)
    async def start_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.run_power(interaction, "start")

    @discord.ui.button(label="Stop", emoji="⏹️", style=discord.ButtonStyle.danger, row=1)
    async def stop_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.run_power(interaction, "stop")

    @discord.ui.button(label="Restart", emoji="🔄", style=discord.ButtonStyle.primary, row=1)
    async def restart_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.run_power(interaction, "restart")

    @discord.ui.button(label="Refresh", emoji="📊", style=discord.ButtonStyle.secondary, row=1)
    async def refresh_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        await self.render(interaction)

    @discord.ui.button(label="Settings", emoji="⚙️", style=discord.ButtonStyle.secondary, row=1)
    async def settings_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.server_id is None:
            return await interaction.response.send_message(
                f"❌ {translate('manage.add_first', self.locale)}", ephemeral=True
            )
        if not m_state.PANEL_PUBLIC_URL:
            return await interaction.response.send_message(
                translate("settings.unavailable", self.locale), ephemeral=True
            )
        view = discord.ui.View()
        view.add_item(discord.ui.Button(
            label=translate("settings.open", self.locale),
            url=f"{m_state.PANEL_PUBLIC_URL}/server/{self.server_id}/discord",
        ))
        await interaction.response.send_message(
            translate("settings.description", self.locale), view=view, ephemeral=True
        )
