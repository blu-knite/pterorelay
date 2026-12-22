"""Calls to the Pterodactyl panel and its agent API."""

import discord
import aiohttp
import os
import asyncio
import re
from agent_client import DiscordActor
from utils import state as m_state


API_CONCURRENCY = max(1, int(os.getenv("API_CONCURRENCY", "5")))


API_SEMAPHORE = asyncio.Semaphore(API_CONCURRENCY)


HTTP_SESSION: aiohttp.ClientSession | None = None


# ─── Panel API ──────────────────────────────────────────────────────────────
async def get_http_session() -> aiohttp.ClientSession:
    global HTTP_SESSION
    if HTTP_SESSION is None or HTTP_SESSION.closed:
        HTTP_SESSION = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    return HTTP_SESSION


def server_uuid(server_id: str) -> str:
    """The panel UUID of a linked server; unknown servers are refused before any request."""
    uuid = m_state.AGENT_SERVER_UUIDS.get(normalize_server_identifier(server_id))
    if uuid is None:
        raise PermissionError("This server is not linked to PteroRelay.")
    return uuid


async def get_server_status(server_id):
    return await m_state.AGENT_CLIENT.service_status(await get_http_session(), server_uuid(server_id))


async def send_power_action(server_id, action, actor: DiscordActor):
    await m_state.AGENT_CLIENT.power(await get_http_session(), server_uuid(server_id), action, actor)


async def send_console_command(server_id: str, command: str, actor: DiscordActor) -> None:
    command = command.strip()
    if not command or len(command) > 500 or "\n" in command or "\r" in command:
        raise ValueError("Command must contain 1–500 characters on one line.")
    await m_state.AGENT_CLIENT.command(await get_http_session(), server_uuid(server_id), command, actor)


def discord_actor(interaction: discord.Interaction) -> DiscordActor:
    if interaction.guild_id is None:
        raise PermissionError("This action is only available in a Discord server.")
    return DiscordActor(
        guild_id=str(interaction.guild_id),
        user_id=str(interaction.user.id),
        channel_id=str(interaction.channel_id or ""),
    )


SERVER_IDENTIFIER_RE = re.compile(r"^[0-9a-fA-F]{8}$")


SERVER_UUID_RE = re.compile(
    r"^(?P<identifier>[0-9a-fA-F]{8})-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def normalize_server_identifier(value: str) -> str:
    """Returns the Pterodactyl short identifier from an ID, UUID or panel URL."""
    candidate = value.strip().rstrip("/")
    if "/server/" in candidate:
        candidate = candidate.split("/server/", 1)[1].split("/", 1)[0]
    uuid_match = SERVER_UUID_RE.fullmatch(candidate)
    if uuid_match:
        return uuid_match.group("identifier").lower()
    if SERVER_IDENTIFIER_RE.fullmatch(candidate):
        return candidate.lower()
    raise ValueError(
        "The identifier must be an 8-character ID, a full UUID or a Pterodactyl server URL."
    )
