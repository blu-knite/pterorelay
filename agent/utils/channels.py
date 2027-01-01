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
    # A panel binding is authoritative, including an explicitly empty event_channels map.
    # This prevents stale local config values from resurrecting a channel the user cleared.
    if "event_channels" in binding:
        panel = binding.get("event_channels")
        if isinstance(panel, dict) and panel.get(event):
            return str(panel[event])
        # Compatibility for older panel agents that still send server_status as one key.
        if event in ("server_ready", "server_stop") and isinstance(panel, dict) and panel.get(STATUS_EVENT):
            return str(panel[STATUS_EVENT])
        return None
    # Standalone agents without a panel binding can still use local per-server event settings.
    configured = configured_channel(server_id, event)
    if configured:
        return str(configured)
    if event in ("server_ready", "server_stop"):
        legacy = configured_channel(server_id, STATUS_EVENT)
        return str(legacy) if legacy else None
    return None
