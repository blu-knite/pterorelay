"""Shared text, colors and small embed helpers."""

import discord
import aiohttp
from i18n import normalize_locale, translate
from utils import state as m_state


# ─── Helpers ─────────────────────────────────────────────────────────────────
def status_emoji(state):
    return {"running": "🟢", "offline": "🔴", "starting": "🟡", "stopping": "🟠"}.get(state, "⚪")


def status_color(state):
    return {"running": discord.Color.green(), "offline": discord.Color.red()}.get(state, discord.Color.orange())


def simple_embed(message, color=discord.Color.blue()):
    return discord.Embed(description=message, color=color).set_footer(text="Pterodactyl Bot")


def interaction_locale(interaction: discord.Interaction) -> str:
    return normalize_locale(getattr(interaction, "locale", None), m_state.DEFAULT_LOCALE)


def tr(interaction: discord.Interaction, key: str, **values: object) -> str:
    return translate(key, interaction_locale(interaction), values)


def error_msg(e: aiohttp.ClientResponseError, locale: str = m_state.DEFAULT_LOCALE):
    if e.status == 404:
        return translate("server.not_found", locale)
    if e.status == 401:
        return translate("error.unauthorized", locale)
    if e.status == 403:
        return translate("error.forbidden", locale)
    if e.status == 429:
        return translate("error.rate_limited", locale)
    return str(e.message)


def status_overview_lines(entries: list[tuple[str, str | None, int | None, bool]], locale: str) -> list[str]:
    """One line per server: state, name, players and whether chat is relayed."""
    lines = []
    for name, state, players, relayed in entries:
        parts = [f"{status_emoji(state)} **{discord.utils.escape_markdown(name)}**",
                 translate(f"status.state_{state}", locale) if state in ("running", "offline", "starting", "stopping")
                 else translate("status.state_unknown", locale)]
        if players is not None and state == "running":
            parts.append(f"👥 {players}")
        if relayed:
            parts.append(f"💬 {translate('status.chat_bridge', locale)}")
        lines.append(" · ".join(parts))
    return lines
