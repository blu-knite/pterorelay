"""Which servers a Discord member may use, and the address and mod link shown by /info."""

import discord
from discord import app_commands
from utils import config_store as m_config
from utils import state as m_state


def configured_servers() -> dict[str, str]:
    """Linked servers (identifier -> name), from the panel."""
    return dict(m_state.AGENT_SERVER_NAMES)


def server_linked_to_guild(server_id: str, guild_id: object) -> bool:
    if not guild_id:
        return False
    return any(
        str(binding.get("discord_guild_id")) == str(guild_id)
        for binding in m_state.AGENT_BINDINGS.get(server_id, [])
    )


def has_server_access(interaction: discord.Interaction, server_id: str) -> bool:
    """Any member who can use a command in a Discord server the server is linked to.

    Who may run a command is decided by Discord permissions. There are no per-channel limits.
    """
    return server_linked_to_guild(server_id, interaction.guild_id)


async def server_autocomplete(interaction: discord.Interaction, current: str):
    return [
        app_commands.Choice(name=name, value=sid)
        for sid, name in configured_servers().items()
        if current.lower() in name.lower() and has_server_access(interaction, sid)
    ][:25]


def info_server_for(visible_server_ids: list[str]) -> str | None:
    """Server for /info without a choice: the only one this member can see, else None."""
    return visible_server_ids[0] if len(visible_server_ids) == 1 else None


def _server_config(server_id: str) -> dict:
    try:
        config = m_config.load_config()
    except RuntimeError:
        config = {}
    return m_config.server_settings(config, server_id)


def server_address(server_id: str) -> str | None:
    """The address set for this server in the bot settings."""
    return _server_config(server_id)["address"]


def https_mods_url(value: object) -> str | None:
    """The mod download link when it is a plain https URL, else None."""
    url = str(value or "").strip()
    if url.startswith("https://") and len(url) <= 500 and not any(c in url for c in " <>`"):
        return url
    return None


def server_mods_url(server_id: str) -> str | None:
    """The mod download link set for this server in the bot settings (https only)."""
    return https_mods_url(_server_config(server_id)["mods_url"])
