"""Resolve the explicitly configured Discord channel for each event.

Panel event_channels take precedence over the agent's per-server event_channels. Events without
an assigned channel are not delivered; there are no shared chat or notification fallbacks.
"""

import logging

from utils import config_store as m_config


logger = logging.getLogger("ptero-bot")

STATUS_EVENT = "server_status"  # start, stop and crash messages
CHAT_EVENT = "chat"


def configured_channel(server_id: str, event: str) -> str | None:
    try:
        config = m_config.load_config()
    except RuntimeError as exc:
        logger.warning("Channel settings unavailable: %s", exc)
        return None
    return m_config.server_settings(config, server_id)["event_channels"].get(event)


def event_channel_id(server_id: str, event: str, binding: dict) -> str | None:
    """Return the explicitly selected channel for this event, or None when it has none."""
    panel = binding.get("event_channels")
    if isinstance(panel, dict) and panel.get(event):
        return str(panel[event])
    configured = configured_channel(server_id, event)
    return str(configured) if configured else None

    A channel set in the panel for this event wins; then the local settings; then the defaults.
    """
    panel = binding.get("event_channels")
    if isinstance(panel, dict) and panel.get(event):
        return str(panel[event])
    configured = configured_channel(server_id, event)
    if configured:
        return configured
    if event == STATUS_EVENT:
        if "notification_channel_id" in binding:  # the panel already resolved the server's value
            value = binding["notification_channel_id"]
            return str(value) if value else None
        guild = m_state.AGENT_GUILDS.get(str(binding.get("guild_id"))) or {}
        value = guild.get("notification_channel_id")
        return str(value) if value else None
    value = binding.get("chat_channel_id")
    return str(value) if value else None
