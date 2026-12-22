"""Confirmation buttons for power actions."""

import discord
import aiohttp
from i18n import normalize_locale, translate
from utils import state as m_state
from utils import panel_api as m_panel
from utils import access as m_access
from utils import text as m_text
from handlers import status as m_status


# ─── Confirmation View ────────────────────────────────────────────────────────
class ConfirmView(discord.ui.View):
    def __init__(self, action: str, server_id: str, name: str, requester_id: int, locale: str = m_state.DEFAULT_LOCALE):
        super().__init__(timeout=30)
        self.action = action
        self.server_id = server_id
        self.name = name
        self.requester_id = requester_id
        self.locale = normalize_locale(locale, m_state.DEFAULT_LOCALE)
        self.confirm.label = translate("common.confirm", self.locale)
        self.cancel.label = translate("common.cancel", self.locale)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.requester_id or not m_access.has_server_access(interaction, self.server_id):
            await interaction.response.send_message(
                "❌ Only the user who ran the command and has access can use this button.",
                ephemeral=True,
            )
            return False
        return True

    async def _do_action(self, interaction: discord.Interaction, confirmed: bool):
        self.clear_items()
        if not confirmed:
            await interaction.response.edit_message(
                embed=m_text.simple_embed(f"❎ {translate('common.cancelled', self.locale)}", discord.Color.greyple()), view=self
            )
            return
        await interaction.response.edit_message(
            embed=m_text.simple_embed(f"⏳ {translate('power.executing', self.locale, {'action': self.action, 'name': self.name})}", discord.Color.blurple()), view=self
        )
        try:
            success, state = await m_status.execute_power_and_wait(
                self.server_id, self.action, actor=m_panel.discord_actor(interaction)
            )
            if success:
                message = f"✅ {translate('power.finished', self.locale, {'name': self.name, 'state': state.upper()})}"
                color = discord.Color.green()
            else:
                message = f"⚠️ {translate('power.timeout', self.locale, {'state': state.upper()})}"
                color = discord.Color.yellow()
            await interaction.edit_original_response(
                embed=m_text.simple_embed(message, color), view=self
            )
        except aiohttp.ClientResponseError as e:
            await interaction.edit_original_response(
                embed=m_text.simple_embed(f"❌ {m_text.error_msg(e, self.locale)}", discord.Color.red())
            )

    @discord.ui.button(label="✅ Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._do_action(interaction, True)

    @discord.ui.button(label="❌ Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._do_action(interaction, False)

    async def on_timeout(self):
        self.clear_items()
