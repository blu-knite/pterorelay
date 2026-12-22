"""Discord lifecycle events."""

import logging

from handlers import client as m_client
from handlers import console as m_console
from handlers import status as m_status
from handlers import heartbeat as m_heartbeat

logger = logging.getLogger("ptero-bot")


# ─── Bot presence update ──────────────────────────────────────────────────────
_commands_synced = False


# ─── On Ready ─────────────────────────────────────────────────────────────────
@m_client.bot.event
async def on_ready():
    global _commands_synced
    logger.info("Bot logged in as %s (%s)", m_client.bot.user, m_client.bot.user.id)
    if not _commands_synced:
        synced = await m_client.bot.tree.sync()
        _commands_synced = True
        logger.info("Synced slash commands: %s", len(synced))
    if not m_status.poll_server_statuses.is_running():
        m_status.poll_server_statuses.start()
    if not m_status.update_status_messages.is_running():
        m_status.update_status_messages.start()
    if not m_heartbeat.update_bot_presence.is_running():
        m_heartbeat.update_bot_presence.start()
    if not m_heartbeat.update_health_marker.is_running():
        m_heartbeat.update_health_marker.start()
    if not m_heartbeat.sync_agent_heartbeat.is_running():
        m_heartbeat.sync_agent_heartbeat.start()
    if not m_console.relay_console_events.is_running():
        m_console.relay_console_events.start()
    logger.info("Heartbeat, console relay, live status, presence and healthcheck tasks started")
    # Pterodactyl's egg waits for this line to mark the agent server as running.
    logger.info("PteroRelay agent ready")


# Background loops wait for the Discord client to be ready before their first run.
for background_task in (
    m_status.poll_server_statuses, m_status.update_status_messages, m_heartbeat.update_bot_presence,
    m_heartbeat.update_health_marker, m_heartbeat.sync_agent_heartbeat, m_console.relay_console_events,
):
    @background_task.before_loop
    async def wait_for_ready():
        await m_client.bot.wait_until_ready()

