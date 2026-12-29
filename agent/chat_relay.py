"""Discord side of the game chat relay: message formatting and webhooks."""

from __future__ import annotations

import logging
import re

import discord

from adapters.formatters import sanitize

logger = logging.getLogger("ptero-bot.chat")
WEBHOOK_NAME = "PteroRelay"
CUSTOM_EMOJI_RE = re.compile(r"<a?:(\w{1,32}):\d{1,20}>")
FORBIDDEN_WEBHOOK_NAMES = re.compile(r"discord|clyde|everyone|here", re.IGNORECASE)
DEFAULT_EVENT_COLORS = {
    "join": 0x57F287, "leave": 0xED4245, "death": 0x4F545C,
    "advancement": 0xFEE75C, "broadcast": 0xEB459E, "server": 0x5865F2,
}


def discord_message_text(message: discord.Message) -> str:
    """Plain single-line text of a Discord message for the game console."""
    text = CUSTOM_EMOJI_RE.sub(r":\1:", message.clean_content)
    text = discord.utils.remove_markdown(text)
    extras = ["[attachment]"] * len(message.attachments) + ["[sticker]"] * len(message.stickers)
    return sanitize(" ".join(part for part in [text, *extras] if part), 1000)


def webhook_username(player: str, rank: str | None = None) -> str:
    name = sanitize(f"[{rank}] {player}" if rank else player, 80)
    name = FORBIDDEN_WEBHOOK_NAMES.sub("•", name).strip()
    return name or "Player"


def parse_hex(value: object) -> int | None:
    if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return int(value[1:], 16)
    return None


def event_color(kind: str, colors: dict | None) -> int:
    key = "server" if kind in ("server_ready", "server_stop") else kind
    return parse_hex((colors or {}).get(key)) or DEFAULT_EVENT_COLORS.get(key, DEFAULT_EVENT_COLORS["server"])


class ChatRelay:
    """Posts game chat through a channel webhook, falling back to bot messages."""

    def __init__(self, client: discord.Client) -> None:
        self.client = client
        self.webhooks: dict[int, discord.Webhook | None] = {}

    async def webhook_for(self, channel: discord.TextChannel) -> discord.Webhook | None:
        if channel.id in self.webhooks:
            return self.webhooks[channel.id]
        webhook = None
        if channel.permissions_for(channel.guild.me).manage_webhooks:
            try:
                existing = await channel.webhooks()
                webhook = next(
                    (item for item in existing if item.name == WEBHOOK_NAME and item.user and item.user.id == self.client.user.id),
                    None,
                ) or await channel.create_webhook(name=WEBHOOK_NAME, reason="PteroRelay game chat relay")
            except (discord.Forbidden, discord.HTTPException):
                logger.warning("Could not prepare a chat webhook in #%s", channel.name)
        self.webhooks[channel.id] = webhook
        return webhook

    async def post_chat(
        self, channel: discord.TextChannel, player: str, message: str, *, rank: str | None = None, avatar_url: str | None = None
    ) -> None:
        # Game chat is plain text: escape markdown so players cannot post masked links or headings.
        content = discord.utils.escape_markdown(sanitize(message, 1800))
        if not content:
            return
        webhook = await self.webhook_for(channel)
        if webhook is not None:
            try:
                await webhook.send(
                    content, username=webhook_username(player, rank), avatar_url=avatar_url,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            except discord.NotFound:
                self.webhooks.pop(channel.id, None)
            except discord.HTTPException:
                logger.warning("Webhook delivery failed in #%s; falling back to a bot message", channel.name)
        await channel.send(
            f"**{discord.utils.escape_markdown(webhook_username(player, rank))}**: {content}",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def post_bot(
        self, channel: discord.TextChannel, *, text: str | None = None,
        embed: discord.Embed | None = None, content_limit: int = 1800,
    ) -> None:
        """Send as the bot itself, not through the webhook."""
        content = sanitize(text, content_limit) if text else None
        if content or embed is not None:
            await channel.send(content, embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def post_chat_text(
        self, channel: discord.TextChannel, player: str, text: str, *, rank: str | None = None,
        avatar_url: str | None = None, username: str | None = None,
    ) -> None:
        """Game chat with its template already applied. The caller escaped the player's values.

        ``username`` is a fixed name (from the panel); without it the player's name is used.
        """
        content = sanitize(text, 1800)
        if content:
            await self._send_as(channel, content=content, username=username or webhook_username(player, rank), avatar_url=avatar_url)

    async def _send_as(
        self, channel: discord.TextChannel, *, content: str | None = None, embed: discord.Embed | None = None,
        username: str | None = None, avatar_url: str | None = None,
    ) -> None:
        """Send through the channel webhook (with a name and icon when given), else as the bot."""
        webhook = await self.webhook_for(channel)
        if webhook is not None:
            try:
                await webhook.send(
                    content, embed=embed, username=username, avatar_url=avatar_url,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                return
            except discord.NotFound:
                self.webhooks.pop(channel.id, None)
            except discord.HTTPException:
                logger.warning("Webhook delivery failed in #%s; falling back to a bot message", channel.name)
        if content is not None and username:
            content = f"**{discord.utils.escape_markdown(username)}**: {content}"
        await channel.send(content, embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def post_custom(
        self, channel: discord.TextChannel, name: str, text: str, *, avatar_url: str | None = None,
    ) -> None:
        """A custom trigger message sent as ``name`` (and the icon, when given) through the channel webhook."""
        content = sanitize(text, 1800)
        if not content:
            return
        await self._send_as(channel, content=content, username=webhook_username(name), avatar_url=avatar_url)

    async def post_plain(
        self, channel: discord.TextChannel, text: str, *, username: str | None = None,
        avatar_url: str | None = None, content_limit: int = 1800,
    ) -> None:
        content = sanitize(text, content_limit)
        if content:
            await self._send_as(channel, content=content, username=username, avatar_url=avatar_url)

    async def post_embed(
        self, channel: discord.TextChannel, embed: discord.Embed, *, text: str | None = None,
        username: str | None = None, avatar_url: str | None = None, content_limit: int = 1800,
    ) -> None:
        """Send an embed with optional accompanying message content."""
        content = sanitize(text, content_limit) if text else None
        await self._send_as(channel, content=content, embed=embed, username=username, avatar_url=avatar_url)

    async def post_event(self, channel: discord.TextChannel, text: str, color: int) -> None:
        await channel.send(
            embed=discord.Embed(description=text, color=color),
            allowed_mentions=discord.AllowedMentions.none(),
        )
