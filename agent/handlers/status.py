"""Server status, power actions and live status embeds."""

import logging
import discord
from discord.ext import tasks
import aiohttp
import asyncio
import time
from collections import defaultdict
from datetime import datetime, timezone
from i18n import translate
from agent_client import DiscordActor
from adapters.engine import Dialect, parse_status

from utils import state as m_state
from utils import config_store as m_config
from utils import panel_api as m_panel
from utils import uptime as m_uptime
from utils import access as m_access
from utils import text as m_text
from handlers import client as m_client
from handlers import game_chat as m_chat
from handlers import console as m_console

logger = logging.getLogger("ptero-bot")


STATUS_CACHE: dict[str, tuple[float, dict]] = {}


POWER_LOCKS: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)


# ─── Live Status Embed builder ────────────────────────────────────────────────
STATUS_QUERY_CACHE: dict[str, tuple[float, tuple[int, int | None] | None]] = {}


STATUS_QUERY_SECONDS = 15.0


def status_dialect(server_id: str) -> Dialect | None:
    """The game preset of a server with a status command, whether or not chat relay is on."""
    for binding in m_state.AGENT_BINDINGS.get(server_id, []):
        dialect = m_chat.binding_dialect(binding)
        if dialect is not None and dialect.status_query is not None:
            return dialect
    return None


def reply_lines(before: list[str], after: list[str]) -> list[str]:
    """The console lines printed after the snapshot taken before a command was sent.

    When the snapshot's last line is no longer in the window, nothing can be told apart from
    older output, so no reply is assumed.
    """
    if not before:
        return after
    anchor = before[-1]
    for index in range(len(after) - 1, -1, -1):
        if after[index] == anchor:
            return after[index + 1:]
    return []


def exact_count_text(exact: tuple[int, int | None]) -> str:
    count, maximum = exact
    return f"{count}/{maximum}" if maximum else str(count)


async def query_server_status(server_id: str, actor: DiscordActor) -> tuple[int, int | None] | None:
    """Ask the game for its player count with its status command and read the reply from the console.

    Works without chat relay. The command is sent as the requesting user, so the panel's console
    permission applies; when the command is refused or the game does not answer, this returns
    None and callers show the tracked player list instead.
    """
    dialect = status_dialect(server_id)
    if dialect is None or cached_state(server_id) != "running":
        return None
    now = time.monotonic()
    cached = STATUS_QUERY_CACHE.get(server_id)
    if cached is not None and now - cached[0] < STATUS_QUERY_SECONDS:
        return cached[1]
    command, _pattern, timeout = dialect.status_query
    session = await m_panel.get_http_session()
    uuid = m_panel.server_uuid(server_id)
    try:
        before = await m_state.AGENT_CLIENT.logs(session, uuid)
        await m_state.AGENT_CLIENT.command(session, uuid, command, actor)
    except Exception:
        logger.info("Status query for %s was not sent", server_id, exc_info=True)
        STATUS_QUERY_CACHE[server_id] = (now, None)
        return None
    result = None
    deadline = now + timeout
    while True:
        await asyncio.sleep(0.5)
        try:
            after = await m_state.AGENT_CLIENT.logs(session, uuid)
        except Exception:
            after = []
        result = parse_status(dialect, reply_lines(before, after))
        if result is not None or time.monotonic() >= deadline:
            break
    STATUS_QUERY_CACHE[server_id] = (time.monotonic(), result)
    return result


async def build_status_embed(
    server_id: str, name: str, config: dict, status_data: dict | None = None,
    locale: str = m_state.DEFAULT_LOCALE, actor: DiscordActor | None = None,
) -> discord.Embed:
    try:
        status = status_data or await m_panel.get_server_status(server_id)
        state = status["current_state"]
        res = status["resources"]
        uptime_secs = m_uptime.get_current_uptime(config, server_id)

        embed = discord.Embed(title=f"{m_text.status_emoji(state)} {name}", color=m_text.status_color(state))
        embed.add_field(name=f"📊 {translate('status.state', locale)}", value=state.upper(), inline=True)
        embed.add_field(name="💻 CPU", value=f"{res['cpu_absolute']:.1f}%", inline=True)
        embed.add_field(name="🧠 RAM", value=f"{res['memory_bytes'] / 1024 / 1024:.0f} MB", inline=True)
        embed.add_field(name="💾 Disk", value=f"{res['disk_bytes'] / 1024 / 1024:.0f} MB", inline=True)
        rx = res['network_rx_bytes'] / 1024
        tx = res['network_tx_bytes'] / 1024
        embed.add_field(name=f"🌐 {translate('status.network', locale)}", value=f"{rx:.0f} / {tx:.0f} KB", inline=True)
        embed.add_field(name=f"⏱️ {translate('status.uptime', locale)}", value=m_uptime.format_uptime(uptime_secs), inline=True)
        relays = m_chat.chat_bindings(server_id)
        chat_channel = relays[0]["chat_channel_id"] if relays else None
        relay_active = server_id in m_console.CONSOLE_RELAY_ACTIVE
        relay_state = translate("status.connected" if relay_active else "status.disconnected", locale)
        embed.add_field(
            name=f"💬 {translate('status.chat_bridge', locale)}",
            value=f"{relay_state}\n{f'<#{chat_channel}>' if chat_channel else translate('status.channel_missing', locale)}",
            inline=True,
        )

        exact = await query_server_status(server_id, actor) if actor is not None and state == "running" else None
        tracker = m_console.tracked_players(server_id)
        if exact is not None and state == "running":
            names = tracker.names if tracker is not None else []
            count = exact_count_text(exact)
            known_empty = exact[0] == 0 or (tracker is not None and tracker.known)
            player_list = ", ".join(names) or ("—" if known_empty else translate("info.players_unknown", locale))
            embed.add_field(
                name=f"👥 {translate('status.players', locale)} ({count})",
                value=player_list if len(player_list) <= 1024 else player_list[:1020] + "...",
                inline=False,
            )
        elif tracker is not None and state == "running":
            names = tracker.names
            if tracker.known:
                count = str(len(names))
            elif names:
                count = translate("status.players_partial", locale, {"count": len(names)})
            else:
                count = "?"
            player_list = ", ".join(names) or ("—" if tracker.known else translate("info.players_unknown", locale))
            embed.add_field(
                name=f"👥 {translate('status.players', locale)} ({count})",
                value=player_list if len(player_list) <= 1024 else player_list[:1020] + "...",
                inline=False,
            )

        embed.set_footer(text=translate("status.updated", locale))
        embed.timestamp = datetime.now(timezone.utc)
        return embed
    except aiohttp.ClientResponseError as exc:
        logger.exception("Could not build the status for server %s", server_id)
        embed = discord.Embed(
            title=f"⚠️ {name}",
            description=translate("status.error", locale, {"message": m_text.error_msg(exc, locale)}),
            color=discord.Color.dark_gray(),
        )
        embed.timestamp = datetime.now(timezone.utc)
        return embed
    except Exception:
        logger.exception("Could not build the status for server %s", server_id)
        embed = discord.Embed(title=f"⚠️ {name}", description=translate("server.unreachable", locale), color=discord.Color.dark_gray())
        embed.timestamp = datetime.now(timezone.utc)
        return embed


# ─── Background tasks ────────────────────────────────────────────────────────
async def fetch_and_cache_status(server_id: str) -> tuple[str, dict | Exception]:
    try:
        status = await m_panel.get_server_status(server_id)
        STATUS_CACHE[server_id] = (datetime.now(timezone.utc).timestamp(), status)
        return server_id, status
    except Exception as exc:
        return server_id, exc


@tasks.loop(seconds=30)
async def poll_server_statuses():
    """Updates the state and uptime of all servers, even without a live embed."""
    server_ids = list(m_access.configured_servers())
    if not server_ids:
        return
    results = await asyncio.gather(*(fetch_and_cache_status(sid) for sid in server_ids))
    transitions: list[tuple[str, str, str]] = []
    async with m_config.CONFIG_LOCK:
        config = m_config.load_config()
        changed = False
        for server_id, result in results:
            if isinstance(result, Exception):
                logger.warning("Polling server %s failed: %s", server_id, result)
                continue
            if server_id not in m_access.configured_servers():
                continue
            new_state = result["current_state"]
            had_state = server_id in config["uptime_data"]
            old_state = config["uptime_data"].get(server_id, {}).get("state", "offline")
            if old_state != new_state:
                m_uptime.update_uptime(config, server_id, new_state)
                changed = True
                if had_state:
                    transitions.append((server_id, old_state, new_state))
        if changed:
            m_config.save_config(config)
    await asyncio.gather(*(notify_state_transition(*transition) for transition in transitions))


async def notify_state_transition(server_id: str, old_state: str, new_state: str) -> None:
    name = m_access.configured_servers().get(server_id, server_id)
    for binding in m_state.AGENT_BINDINGS.get(server_id, []):
        guild = m_state.AGENT_GUILDS.get(str(binding.get("guild_id"))) or {}
        # The panel resolves the server's own channel and falls back to the Discord server's;
        # panels from before per-server channels do not send the field at all.
        if "notification_channel_id" in binding:
            channel_id = binding["notification_channel_id"]
        else:
            channel_id = guild.get("notification_channel_id")
        channel = m_client.bot.get_channel(int(channel_id)) if channel_id else None
        if isinstance(channel, discord.TextChannel):
            try:
                await channel.send(
                    translate(
                        "notification.state_changed",
                        guild.get("locale", m_state.DEFAULT_LOCALE),
                        {"server": name, "old": old_state.upper(), "new": new_state.upper()},
                    ),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except (discord.Forbidden, discord.NotFound, discord.HTTPException):
                logger.exception("Could not deliver state notification for %s", server_id)


@tasks.loop(seconds=30)
async def update_status_messages():
    config = m_config.load_config()
    missing: list[str] = []

    async def update_one(server_id: str, msg_info: dict) -> None:
        try:
            channel = m_client.bot.get_channel(int(msg_info["channel_id"]))
            if not channel:
                return
            message = await channel.fetch_message(int(msg_info["message_id"]))
            name = m_access.configured_servers().get(server_id, server_id)
            cached = STATUS_CACHE.get(server_id)
            fresh = cached and datetime.now(timezone.utc).timestamp() - cached[0] < 90
            status = cached[1] if fresh else None
            embed = await build_status_embed(server_id, name, config, status)
            await message.edit(embed=embed)
        except discord.NotFound:
            missing.append(server_id)
        except Exception:
            logger.exception("Could not update the live status for server %s", server_id)

    # Servers unlinked since the embed was created keep their last state until removed.
    targets = [(server_id, info) for server_id, info in config["status_messages"].items() if server_id in m_state.AGENT_SERVER_UUIDS]
    await asyncio.gather(*(update_one(server_id, msg_info) for server_id, msg_info in targets))
    if missing:
        async with m_config.CONFIG_LOCK:
            latest = m_config.load_config()
            for server_id in missing:
                latest["status_messages"].pop(server_id, None)
            m_config.save_config(latest)


async def execute_power_and_wait(
    server_id: str, action: str, actor: DiscordActor, timeout: int = 60
) -> tuple[bool, str]:
    """Sends a power signal and waits for the server to reach its final state."""
    async with POWER_LOCKS[server_id]:
        before = (await m_panel.get_server_status(server_id))["current_state"]
        if (action == "start" and before == "running") or (action == "stop" and before == "offline"):
            return True, before
        await m_panel.send_power_action(server_id, action, actor)
        target = "offline" if action == "stop" else "running"
        transition_seen = action != "restart"
        deadline = asyncio.get_running_loop().time() + timeout
        last_state = before
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(2)
            status = await m_panel.get_server_status(server_id)
            last_state = status["current_state"]
            STATUS_CACHE[server_id] = (datetime.now(timezone.utc).timestamp(), status)
            if action == "restart" and last_state != "running":
                transition_seen = True
            if last_state == target and transition_seen:
                return True, last_state
        return False, last_state


STATUS_FRESH_SECONDS = 90


def cached_state(server_id: str) -> str | None:
    """The last polled state, or None when it is unknown or stale."""
    cached = STATUS_CACHE.get(server_id)
    if not cached or datetime.now(timezone.utc).timestamp() - cached[0] > STATUS_FRESH_SECONDS:
        return None
    return cached[1].get("current_state")
