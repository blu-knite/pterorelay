"""The Discord client instance."""

import discord
from discord.ext import commands
from utils import panel_api as m_panel


# ─── Bot Setup ───────────────────────────────────────────────────────────────
intents = discord.Intents.default()


intents.message_content = True


class PteroBot(commands.Bot):
    async def close(self) -> None:
        if m_panel.HTTP_SESSION and not m_panel.HTTP_SESSION.closed:
            await m_panel.HTTP_SESSION.close()
        m_panel.HTTP_SESSION = None
        from handlers import console as m_console  # imported here: console -> game_chat -> client
        await m_console.stop_console_streams()
        await super().close()


# The agent never reads cached messages; discord.py would otherwise keep the last 1000 in memory.
bot = PteroBot(command_prefix="!", intents=intents, max_messages=None)
