"""Which servers a Discord user or channel may use."""

import discord
from discord import app_commands
from utils import state as m_state


def configured_servers() -> dict[str, str]:
    """Linked servers (identifier -> name), from the panel."""
    return dict(m_state.AGENT_SERVER_NAMES)


def has_server_access(interaction: discord.Interaction, server_id: str) -> bool:
    """A server's commands are available only in its configured Discord command channel."""
    guild_id = str(interaction.guild_id or "")
    channel_id = str(interaction.channel_id or "")
    return bool(guild_id and channel_id) and any(
        binding.get("discord_guild_id") == guild_id
        and str(binding.get("command_channel_id") or "") == channel_id
        for binding in m_state.AGENT_BINDINGS.get(server_id, [])
    )


async def server_autocomplete(interaction: discord.Interaction, current: str):
    return [
        app_commands.Choice(name=name, value=sid)
        for sid, name in configured_servers().items()
        if current.lower() in name.lower() and has_server_access(interaction, sid)
    ][:25]


def command_channel_server(guild_id: object, channel_id: object) -> str | None:
    """The server bound to this exact Discord command channel."""
    if guild_id is None or channel_id is None:
        return None
    for server_id, bindings in m_state.AGENT_BINDINGS.items():
        for binding in bindings:
            if (binding.get("discord_guild_id") == str(guild_id)
                    and str(binding.get("command_channel_id") or "") == str(channel_id)):
                return server_id
    return None


def info_server_for(guild_id: object, channel_id: object, visible_server_ids: list[str]) -> str | None:
    """Server for /info without a choice: the one whose chat channel this is, else the only visible one."""
    in_channel = command_channel_server(guild_id, channel_id)
    if in_channel is not None:
        return in_channel
    return visible_server_ids[0] if len(visible_server_ids) == 1 else None


def server_address(server_id: str, guild_id: object) -> str | None:
    """The address set in the panel for this server, preferring this Discord server's binding."""
    bindings = m_state.AGENT_BINDINGS.get(server_id, [])
    ordered = sorted(bindings, key=lambda b: b.get("discord_guild_id") != str(guild_id))
    for binding in ordered:
        address = str(binding.get("address") or "").strip()
        if address:
            return address
    return None


def https_mods_url(value: object) -> str | None:
    """The mod download link when it is a plain https URL, else None."""
    url = str(value or "").strip()
    if url.startswith("https://") and len(url) <= 500 and not any(c in url for c in " <>`"):
        return url
    return None


def server_mods_url(server_id: str, guild_id: object) -> str | None:
    """The mod download link set in the panel (https only), preferring this Discord server's binding."""
    bindings = sorted(m_state.AGENT_BINDINGS.get(server_id, []), key=lambda b: b.get("discord_guild_id") != str(guild_id))
    for binding in bindings:
        url = https_mods_url(binding.get("mods_url"))
        if url:
            return url
    return None
