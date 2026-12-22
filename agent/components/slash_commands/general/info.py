"""/info command."""

import logging
import discord
from discord import app_commands
import aiohttp
import asyncio
from datetime import datetime, timezone
from i18n import translate

from utils import config_store as m_config
from utils import panel_api as m_panel
from utils import uptime as m_uptime
from utils import access as m_access
from utils import text as m_text
from handlers import console as m_console
from handlers import status as m_status

logger = logging.getLogger("ptero-bot")


def info_view(mods_url: str | None, locale: str) -> discord.ui.View | None:
    """A link button to the mod download page, when one is set."""
    if not mods_url:
        return None
    view = discord.ui.View(timeout=None)
    view.add_item(discord.ui.Button(label=translate("info.mods_download", locale), url=mods_url, emoji="📦"))
    return view


def info_embed(name: str, state: str | None, players: list[str] | None, known: bool,
               address: str | None, uptime_seconds: float, locale: str, mods_url: str | None = None,
               version: str | None = None, exact: tuple[int, int | None] | None = None) -> discord.Embed:
    """Shareable summary of one server: state, players, address, mods and uptime."""
    state_key = state if state in ("running", "offline", "starting", "stopping") else "unknown"
    embed = discord.Embed(
        title=f"{m_text.status_emoji(state)} {translate('info.title', locale, {'name': name})}",
        color=m_text.status_color(state),
    )
    embed.add_field(name=f"📊 {translate('status.state', locale)}",
                    value=translate(f"status.state_{state_key}", locale), inline=True)

    if state != "running":
        players_name, players_value = translate("info.players", locale), "—"
    elif exact is not None:
        players_name = f"{translate('info.players', locale)} ({m_status.exact_count_text(exact)})"
        listed = ", ".join(discord.utils.escape_markdown(p) for p in (players or []))
        players_value = listed or ("—" if exact[0] == 0 else translate("info.players_unknown", locale))
        if len(players_value) > 1024:
            players_value = players_value[:1020] + "..."
    elif players is None:
        players_name, players_value = translate("info.players", locale), translate("info.players_unknown", locale)
    else:
        if known:
            count = str(len(players))
        elif players:
            count = translate("status.players_partial", locale, {"count": len(players)})
        else:
            count = "?"
        players_name = f"{translate('info.players', locale)} ({count})"
        listed = ", ".join(discord.utils.escape_markdown(p) for p in players)
        if not known and not players:
            players_value = translate("info.players_unknown", locale)
        else:
            players_value = listed or translate("info.players_none", locale)
        if len(players_value) > 1024:
            players_value = players_value[:1020] + "..."
    embed.add_field(name=f"👥 {players_name}", value=players_value, inline=True)

    embed.add_field(name=f"⏱️ {translate('info.uptime', locale)}", value=m_uptime.format_uptime(uptime_seconds), inline=True)
    clean = (address or "").replace("`", "").strip()
    embed.add_field(name=f"🌐 {translate('info.address', locale)}",
                    value=f"`{clean[:200]}`" if clean else translate("info.address_missing", locale), inline=False)
    if mods_url:
        embed.add_field(name=f"📦 {translate('info.mods', locale)}",
                        value=f"[{translate('info.mods_download', locale)}]({mods_url})", inline=False)
    embed.set_footer(text="Pterodactyl Bot")
    return embed


@app_commands.command(name="info", description="Show a server's state, players, address and uptime")
@app_commands.describe(server="Select a server (defaults to this channel's game server)")
@app_commands.autocomplete(server=m_access.server_autocomplete)
async def info_cmd(interaction: discord.Interaction, server: str | None = None):
    locale = m_text.interaction_locale(interaction)
    in_channel = m_access.command_channel_server(interaction.guild_id, interaction.channel_id)
    if server is None:
        visible = sorted(
            ((sid, name) for sid, name in m_access.configured_servers().items() if m_access.has_server_access(interaction, sid)),
            key=lambda item: item[1].lower(),
        )
        server = m_access.info_server_for(interaction.guild_id, interaction.channel_id, [sid for sid, _ in visible])
        if server is None:
            if not visible:
                message = f"ℹ️ {m_text.tr(interaction, 'info.no_servers')}"
            else:
                names = ", ".join(f"**{discord.utils.escape_markdown(name)}**" for _, name in visible[:10])
                message = f"ℹ️ {m_text.tr(interaction, 'info.pick_server', servers=names + (', …' if len(visible) > 10 else ''))}"
            return await interaction.response.send_message(
                embed=m_text.simple_embed(message, discord.Color.yellow()), ephemeral=True)
    if not (m_access.has_server_access(interaction, server) or server == in_channel):
        return await interaction.response.send_message(
            embed=m_text.simple_embed(f"❌ {m_text.tr(interaction, 'access.denied')}", discord.Color.red()), ephemeral=True)

    name = m_access.configured_servers().get(server, server)
    state = m_status.cached_state(server)
    deferred = False
    if state is None:
        await interaction.response.defer()
        deferred = True
        error = None
        try:
            status = await m_panel.get_server_status(server)
            m_status.STATUS_CACHE[server] = (datetime.now(timezone.utc).timestamp(), status)
            state = status.get("current_state")
        except aiohttp.ClientResponseError as exc:
            error = translate("status.error", locale, {"message": m_text.error_msg(exc, locale)})
        except (aiohttp.ClientError, asyncio.TimeoutError):
            error = translate("server.unreachable", locale)
        if error is not None:
            logger.warning("/info could not fetch the status of %s: %s", server, error)
            # The deferred reply is public; replace it with a private error.
            try:
                await interaction.delete_original_response()
            except discord.HTTPException:
                pass
            return await interaction.followup.send(
                embed=m_text.simple_embed(f"⚠️ {error}", discord.Color.dark_gray()), ephemeral=True)

    tracker = m_console.tracked_players(server)
    players = list(tracker.names) if tracker is not None else None
    known = bool(tracker is not None and tracker.known)
    exact = None
    if deferred and state == "running" and interaction.guild_id is not None:
        exact = await m_status.query_server_status(server, m_panel.discord_actor(interaction))
    mods_url = m_access.server_mods_url(server, interaction.guild_id)
    embed = info_embed(name, state, players, known, m_access.server_address(server, interaction.guild_id),
                       m_uptime.get_current_uptime(m_config.load_config(), server), locale, mods_url, exact=exact)
    view = info_view(mods_url, locale)
    extra = {"view": view} if view is not None else {}
    if deferred:
        await interaction.followup.send(embed=embed, **extra)
    else:
        await interaction.response.send_message(embed=embed, **extra)


COMMANDS = [info_cmd]
