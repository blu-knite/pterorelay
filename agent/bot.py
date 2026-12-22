"""PteroRelay agent entry point: loads settings, the Discord client, handlers and components."""

import logging
import os

from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger("ptero-bot")

from handlers import slash_commands as slash_components
from utils.context import ComponentContext
from handlers import client as m_client
from handlers import events as m_events  # noqa: F401 (registers Discord handlers)
from handlers import game_chat as m_chat  # noqa: F401 (registers Discord handlers)
from utils import state as m_state
from utils import panel_api as m_panel
from utils import access as m_access
from utils import text as m_text
from handlers import console as m_console
from handlers import status as m_status
from handlers import heartbeat as m_heartbeat


if m_console.CONSOLE_MODE not in ("auto", "websocket", "poll"):
    logger.warning("Unknown CONSOLE_MODE %r; using auto", m_console.CONSOLE_MODE)
    m_console.CONSOLE_MODE = "auto"


for background_task in (
    m_status.poll_server_statuses, m_status.update_status_messages, m_heartbeat.update_bot_presence, m_heartbeat.update_health_marker,
    m_heartbeat.sync_agent_heartbeat, m_console.relay_console_events,
):
    @background_task.before_loop
    async def wait_for_ready():
        await m_client.bot.wait_until_ready()


# ─── Components ──────────────────────────────────────────────────────────────
# Commands in components/ are built from this context; they never import bot.py.
COMPONENT_CONTEXT = ComponentContext(
    logger=logger,
    agent_client=lambda: m_state.AGENT_CLIENT,
    get_http_session=m_panel.get_http_session,
    server_uuid=m_panel.server_uuid,
    has_server_access=m_access.has_server_access,
    server_autocomplete=m_access.server_autocomplete,
    tr=m_text.tr,
    simple_embed=m_text.simple_embed,
)


COMPONENT_COMMANDS = slash_components.load(m_client.bot.tree, COMPONENT_CONTEXT, logger)


def validate_environment() -> str:
    """The agent needs its Discord token and its credentials from Admin → PteroRelay."""
    required = {
        "DISCORD_TOKEN": os.getenv("DISCORD_TOKEN"), "PANEL_PUBLIC_URL": m_state.PANEL_PUBLIC_URL,
        "PTERORELAY_AGENT_ID": m_state.PTERORELAY_AGENT_ID, "PTERORELAY_AGENT_SECRET": m_state.PTERORELAY_AGENT_SECRET,
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            f"Missing required environment variables: {', '.join(missing)}. "
            "Deploy the agent from Admin → PteroRelay, which fills them in."
        )
    if not m_state.PANEL_PUBLIC_URL.startswith(("http://", "https://")):
        raise RuntimeError("PANEL_PUBLIC_URL must start with https://")
    return os.environ["DISCORD_TOKEN"]


if __name__ == "__main__":
    try:
        # logging.basicConfig above already handles discord.py's loggers; its own handler would duplicate every line.
        m_client.bot.run(validate_environment(), log_handler=None)
    except RuntimeError as exc:
        logger.critical("Startup failed: %s", exc)
        raise SystemExit(2) from exc
