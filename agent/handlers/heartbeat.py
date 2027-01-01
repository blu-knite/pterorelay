"""Presence, health marker and agent heartbeat."""

import logging
import discord
from discord.ext import tasks
import aiohttp
import os
import asyncio
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from adapters.registry import catalog as adapter_catalog
from adapters.registry import resolve as resolve_adapter

from utils import state as m_state
from utils import panel_api as m_panel
from utils import access as m_access
from utils import channels as m_channels
from utils import config_store as m_config
from handlers import client as m_client
from handlers import game_chat as m_chat
from handlers import console as m_console
from handlers import status as m_status

logger = logging.getLogger("ptero-bot")


HEALTH_FILE = Path(os.getenv("HEALTH_FILE", "/tmp/ptero-bot-health"))


def player_count(server_id: str) -> int | None:
    tracker = m_console.tracked_players(server_id)
    return len(tracker.names) if tracker is not None and tracker.known else None


def presence_text(server_ids: list[str], states: dict[str, str | None], players: dict[str, int | None]) -> str:
    """One line for every Discord server the bot is in, so it names no servers: other
    customers of the same panel would see them."""
    if not server_ids:
        return "🔧 no servers"
    online = sum(1 for sid in server_ids if states.get(sid) == "running")
    text = f"{len(server_ids)} server{'s' if len(server_ids) != 1 else ''} · {online} online"
    counts = [players[sid] for sid in server_ids if states.get(sid) == "running" and players.get(sid) is not None]
    if counts:
        total = sum(counts)
        text += f" · {total} player{'s' if total != 1 else ''}"
    return text


@tasks.loop(seconds=60)
async def update_bot_presence():
    server_ids = list(m_access.configured_servers())
    states = {sid: m_status.cached_state(sid) for sid in server_ids}
    text = presence_text(server_ids, states, {sid: player_count(sid) for sid in server_ids})
    healthy = server_ids and all(state is not None for state in states.values())
    await m_client.bot.change_presence(
        status=discord.Status.online if healthy else discord.Status.idle,
        activity=discord.Activity(type=discord.ActivityType.watching, name=text),
    )


@tasks.loop(seconds=30)
async def update_health_marker():
    if m_client.bot.is_ready():
        HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
        HEALTH_FILE.touch()


HEARTBEAT_FAILURES = 0


def bot_info() -> dict:
    return {
        "id": str(m_client.bot.user.id) if m_client.bot.user else None,
        "name": str(m_client.bot.user)[:100] if m_client.bot.user else None,
        "application_id": str(m_client.bot.application_id) if m_client.bot.application_id else None,
        # Login fails without the privileged intent, so a running bot has it.
        "message_content": bool(m_client.bot.intents.message_content),
        "guild_count": len(m_client.bot.guilds),
        "latency_ms": int(m_client.bot.latency * 1000) if m_client.bot.latency == m_client.bot.latency and m_client.bot.latency != float("inf") else None,
    }


def collect_diagnostics() -> dict:
    """Problems the panel shows in Admin → PteroRelay, so nobody has to read the agent log."""
    problems: list[dict] = []

    def add(kind: str, server_id: str | None, message: str, guild: str | None = None, diagnostic_key: str | None = None) -> None:
        key = (kind, server_id or "", message)
        since = m_chat.PROBLEM_SINCE.setdefault(key, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        severity = "warning" if kind == "setup" else "error"
        problems.append({
            "kind": kind, "severity": severity,
            "server": m_state.AGENT_SERVER_UUIDS.get(server_id or "") or server_id,
            "guild": guild, "message": message[:300], "since": since,
            **({"key": diagnostic_key} if diagnostic_key else {}),
        })

    for server_id, problem in m_console.CONSOLE_RELAY_PROBLEMS.items():
        add("console", server_id, f"Reading the console failed: {problem}")
    for server_id, problem in m_chat.CHAT_OUT_PROBLEMS.items():
        add("chat_out", server_id, problem)
    for (server_id, event_id), problem in m_chat.EVENT_OUTPUT_PROBLEMS.items():
        add("event_output", server_id, problem, diagnostic_key=f"event_output:{event_id}")
    for server_id, bindings in m_state.AGENT_BINDINGS.items():
        for binding in bindings:
            if not binding.get("chat_enabled"):
                continue
            guild = binding.get("discord_guild_id")
            chat_channel = m_channels.event_channel_id(server_id, m_channels.CHAT_EVENT, binding)
            if not chat_channel:
                add("setup", server_id, "Chat is enabled but no chat channel or integration channel is set.", guild)
                continue
            if binding.get("dialect") is None:
                add("setup", server_id, "Chat is enabled but no game is selected.", guild)
            channel = m_client.bot.get_channel(int(chat_channel))
            if not isinstance(channel, discord.TextChannel):
                add("channel", server_id, f"The chat channel {chat_channel} does not exist or the bot cannot see it.", guild)
                continue
            permissions = channel.permissions_for(channel.guild.me)
            if not (permissions.view_channel and permissions.send_messages):
                add("channel", server_id, f"The bot cannot send messages in #{channel.name}.", guild)
            elif not permissions.manage_webhooks:
                add("channel", server_id, f"The bot lacks Manage Webhooks in #{channel.name}; game chat is posted by the bot instead of under player names.", guild)
    current = {(p["kind"], next((sid for sid, uuid in m_state.AGENT_SERVER_UUIDS.items() if uuid == p["server"]), p["server"] or ""), p["message"]) for p in problems}
    for key in list(m_chat.PROBLEM_SINCE):
        if key not in current:
            m_chat.PROBLEM_SINCE.pop(key, None)
    websocket = sum(1 for stream in m_console.CONSOLE_STREAMS.values() if stream.live)
    return {
        "problems": problems[:100], "relayed": len(m_console.CONSOLE_RELAY_TARGETS),
        "live": len(m_console.CONSOLE_RELAY_ACTIVE), "websocket": websocket,
    }


@tasks.loop(seconds=30)
async def sync_agent_heartbeat():
    global HEARTBEAT_FAILURES
    if not m_client.bot.is_ready():
        return
    session = await m_panel.get_http_session()
    guilds = [{
        "id": str(guild.id),
        "name": guild.name,
        "channels": [
            {
                "id": str(channel.id), "name": channel.name[:100], "position": channel.position,
                "can_send": channel.permissions_for(guild.me).send_messages and channel.permissions_for(guild.me).view_channel,
                "can_webhook": channel.permissions_for(guild.me).manage_webhooks,
            }
            for channel in guild.text_channels[:500]
        ],
    } for guild in m_client.bot.guilds]
    try:
        await m_state.AGENT_CLIENT.heartbeat(
            session, guilds, adapter_catalog(), m_state.SELF_SERVER_UUID or None,
            bot=bot_info(), diagnostics=collect_diagnostics(),
        )
        remote = await m_state.AGENT_CLIENT.config(session)
        guild_ids = {str(guild["id"]): str(guild["discord_id"]) for guild in remote.get("guilds", [])}
        m_state.AGENT_GUILDS = {str(guild["id"]): dict(guild) for guild in remote.get("guilds", [])}
        bindings: dict[str, list[dict]] = defaultdict(list)
        uuids: dict[str, str] = {}
        names: dict[str, str] = {}
        for binding in remote.get("servers", []):
            if m_state.SELF_SERVER_UUID and str(binding.get("uuid", "")).lower() == m_state.SELF_SERVER_UUID:
                continue
            identifier = m_panel.normalize_server_identifier(str(binding["identifier"]))
            normalized = dict(binding)
            normalized["discord_guild_id"] = str(
                binding.get("guild_discord_id") or guild_ids.get(str(binding.get("guild_id")), "")
            )
            normalized["dialect"] = resolve_adapter(binding.get("game_adapter"), binding.get("adapter_config"))
            bindings[identifier].append(normalized)
            uuids[identifier] = str(binding["uuid"])
            names[identifier] = str(binding["name"])
        m_state.AGENT_BINDINGS = dict(bindings)
        m_state.AGENT_SERVER_UUIDS = uuids
        m_state.AGENT_SERVER_NAMES = names
        await m_config.import_legacy_settings(bindings)
        if HEARTBEAT_FAILURES:
            logger.info("PteroRelay agent heartbeat recovered after %d failed attempt(s)", HEARTBEAT_FAILURES)
        HEARTBEAT_FAILURES = 0
    except (aiohttp.ClientConnectionError, asyncio.TimeoutError) as exc:
        # Network blips are retried every 30 s; only a persistent outage is an error.
        HEARTBEAT_FAILURES += 1
        log = logger.error if HEARTBEAT_FAILURES >= 3 else logger.warning
        log("PteroRelay agent heartbeat failed (%d in a row): %s: %s", HEARTBEAT_FAILURES, type(exc).__name__, exc)
    except Exception:
        HEARTBEAT_FAILURES += 1
        logger.exception("PteroRelay agent heartbeat failed")
