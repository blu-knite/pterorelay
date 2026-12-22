"""TEMPORARY debugging: show the recent console lines the relay reads for one server.

Turned on only when ENABLE_DEBUG_COMMANDS=true. To remove it, delete this file, or leave the
env var off. Only members with Manage Server can run it, and the reply is ephemeral.
"""
from __future__ import annotations

import os

import discord
from discord import app_commands

MAX_CHARS = 1700  # leaves room for the header and code fence inside Discord's 2000-character limit


def enabled(ctx) -> bool:
    return os.getenv("ENABLE_DEBUG_COMMANDS", "false").strip().lower() in {"1", "true", "yes", "on"}


def _fenced(lines: list[str]) -> str:
    text = "\n".join(lines).replace("```", "'''")
    if len(text) > MAX_CHARS:
        text = "…" + text[-MAX_CHARS:]  # keep the newest lines
    return f"```\n{text}\n```"


def build(ctx) -> app_commands.Command:
    @app_commands.command(name="relaylogs", description="TEMPORARY debug: recent relay console lines for a server")
    @app_commands.describe(server="Select a server", lines="How many recent lines (1-200)")
    @app_commands.autocomplete(server=ctx.server_autocomplete)
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def relaylogs(interaction: discord.Interaction, server: str, lines: app_commands.Range[int, 1, 200] = 40):
        if not ctx.has_server_access(interaction, server):
            return await interaction.response.send_message(
                embed=ctx.simple_embed(ctx.tr(interaction, "access.denied"), discord.Color.red()), ephemeral=True,
            )
        client = ctx.agent_client()
        if client is None:
            return await interaction.response.send_message("The agent client is not configured.", ephemeral=True)

        await interaction.response.defer(ephemeral=True)
        try:
            session = await ctx.get_http_session()
            recent = await client.logs(session, ctx.server_uuid(server))
        except Exception as exc:  # a debug tool reports every failure instead of crashing the bot
            ctx.logger.warning("relaylogs failed for %s: %s", server, exc)
            return await interaction.followup.send(f"❌ Could not read the logs: {exc}", ephemeral=True)

        tail = recent[-lines:]
        if not tail:
            return await interaction.followup.send("No console lines are available for this server.", ephemeral=True)
        await interaction.followup.send(
            f"TEMPORARY debug: last {len(tail)} line(s) for `{server}`\n{_fenced(tail)}", ephemeral=True,
        )

    return relaylogs
