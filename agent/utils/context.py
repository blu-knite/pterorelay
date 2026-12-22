"""What bot.py hands to components.

Components never import bot.py: bot.py runs as __main__, so importing it again would start a
second bot. Instead bot.py builds one ComponentContext from its own functions and passes it in.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class ComponentContext:
    logger: Any
    agent_client: Callable[[], Any]            # returns the AgentClient, or None when unset
    get_http_session: Callable[[], Any]        # async: shared aiohttp session
    server_uuid: Callable[[str], str]          # server id -> Pterodactyl UUID
    has_server_access: Callable[[Any, str], bool]
    server_autocomplete: Callable[..., Any]
    tr: Callable[..., str]                     # localised text for an interaction
    simple_embed: Callable[..., Any]
