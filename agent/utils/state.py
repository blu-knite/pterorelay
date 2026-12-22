"""Runtime state and settings shared by the agent."""

import os
from i18n import normalize_locale
from agent_client import AgentClient


PANEL_PUBLIC_URL = os.getenv("PANEL_PUBLIC_URL", "").rstrip("/")


DEFAULT_LOCALE = normalize_locale(os.getenv("DEFAULT_LOCALE", "en"))


PTERORELAY_AGENT_ID = os.getenv("PTERORELAY_AGENT_ID", "")


PTERORELAY_AGENT_SECRET = os.getenv("PTERORELAY_AGENT_SECRET", "")


AGENT_CLIENT = (
    AgentClient(PANEL_PUBLIC_URL, PTERORELAY_AGENT_ID, PTERORELAY_AGENT_SECRET)
    if PANEL_PUBLIC_URL and PTERORELAY_AGENT_ID and PTERORELAY_AGENT_SECRET else None
)


# Set by Wings when the agent runs as a Pterodactyl server; that server is never controlled.
SELF_SERVER_UUID = os.getenv("P_SERVER_UUID", "").strip().lower()


AGENT_BINDINGS: dict[str, list[dict]] = {}


AGENT_SERVER_UUIDS: dict[str, str] = {}


AGENT_SERVER_NAMES: dict[str, str] = {}


AGENT_GUILDS: dict[str, dict] = {}
