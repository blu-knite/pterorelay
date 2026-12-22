"""Which Discord channel each event posts to.

Every event can have its own channel, stored in config.json under servers.<id>.event_channels.
An event without one falls back to the binding's chat channel. Server status messages (start,
stop, crash) fall back to the notification channel, then to the Discord server's notification
channel.
"""

import logging

from utils import config_store as m_config
from utils import state as m_state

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
    """The channel id this event posts to for one Discord binding, or None.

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
