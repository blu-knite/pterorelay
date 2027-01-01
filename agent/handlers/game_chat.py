"""Relays Discord messages and game events in both directions."""

import discord
import aiohttp
import os
import asyncio
import logging
import re
import urllib.parse
from datetime import datetime, timezone
from i18n import translate
from agent_client import DiscordActor
from adapters.engine import ChatOut, Dialect, render_outgoing
from adapters.engine import _embed_style
from adapters.event_model import normalize_event_output
from chat_relay import ChatRelay, discord_message_text, event_color, parse_hex, webhook_username

from utils import channels as m_channels
from utils import state as m_state
from utils import panel_api as m_panel
from utils import access as m_access
from handlers import client as m_client

logger = logging.getLogger("ptero-bot")


# Bots are never relayed into games, except these IDs (the soak test checker, see soak/README.md).
RELAY_BOT_IDS = {int(part) for part in re.findall(r"\d{1,20}", os.getenv("RELAY_BOT_IDS", ""))}


CHAT_RELAY = ChatRelay(m_client.bot)


CUSTOM_TRIGGER_LAST_SENT: dict[tuple[str, str, str], float] = {}


# Console lines are sometimes echoed twice (polling overlap, plugin double logging): the same
# rendered message from one trigger within this many seconds is posted once.
CUSTOM_TRIGGER_LAST_TEXT: dict[tuple[str, str, str], tuple[str, float]] = {}


CUSTOM_DEDUPE_SECONDS = 3.0


def binding_dialect(binding: dict) -> Dialect | None:
    return binding.get("dialect")


# Which colour picker a built-in event posts with.
BUILTIN_COLOR = {
    "join": "join", "leave": "leave", "death": "death", "advancement": "advancement",
    "broadcast": "broadcast", "server_ready": "server", "server_stop": "server",
}

EVENT_FEATURES = {
    "chat": "chat_in", "join": "join_leave", "leave": "join_leave", "death": "death",
    "advancement": "advancements", "broadcast": "server_messages",
    "server_ready": "server_status", "server_stop": "server_status",
}


def feature_enabled(binding: dict | None, feature: str) -> bool:
    """Features are on unless switched off for the binding in the panel."""
    return binding is None or feature not in (binding.get("disabled_features") or [])


def event_enabled(binding: dict | None, event) -> bool:
    """An event runs when its own switch is on, and its legacy feature (join/leave, ...) is on too."""
    name = event.custom_name or event.kind
    return feature_enabled(binding, name) and feature_enabled(binding, EVENT_FEATURES.get(name, name))


def chat_bindings(server_id: str) -> list[dict]:
    """Agent bindings of a server that relay chat into a configured channel."""
    return [
        binding for binding in m_state.AGENT_BINDINGS.get(server_id, [])
        if binding.get("chat_enabled") and m_channels.event_channel_id(server_id, m_channels.CHAT_EVENT, binding)
        and binding_dialect(binding)
    ]


def chat_targets(guild_id: int, channel_id: int) -> list[tuple[str, dict, Dialect]]:
    """Servers whose chat is linked to a Discord channel: (server_id, binding, dialect)."""
    return [
        (server_id, binding, binding["dialect"])
        for server_id in m_state.AGENT_BINDINGS for binding in chat_bindings(server_id)
        if binding.get("discord_guild_id") == str(guild_id)
        and str(m_channels.event_channel_id(server_id, m_channels.CHAT_EVENT, binding)) == str(channel_id)
    ]


@m_client.bot.event
async def on_message(message: discord.Message):
    if message.webhook_id or not message.guild or (message.author.bot and message.author.id not in RELAY_BOT_IDS):
        return
    targets = chat_targets(message.guild.id, message.channel.id)
    if not targets:
        return
    text = discord_message_text(message)
    if not text:
        return
    failed = False
    for server_id, binding, dialect in targets:
        if not feature_enabled(binding, "chat_out"):
            continue
        commands = render_outgoing(dialect, ChatOut(message.author.display_name, text, None, None))
        if not commands:
            logger.debug("Chat to %s dropped: adapter %s cannot send chat", server_id, dialect.id)
            continue
        try:
            actor = DiscordActor(str(message.guild.id), str(message.author.id), str(message.channel.id))
            await m_state.AGENT_CLIENT.chat(await m_panel.get_http_session(), m_state.AGENT_SERVER_UUIDS[server_id], commands, actor)
        except (aiohttp.ClientError, asyncio.TimeoutError, KeyError) as exc:
            failed = True
            CHAT_OUT_PROBLEMS[server_id] = f"Discord to game chat failed: {type(exc).__name__}: {exc}"[:300]
            logger.warning("Chat relay to %s failed: %s", server_id, exc)
        else:
            CHAT_OUT_PROBLEMS.pop(server_id, None)
    if failed:
        try:
            await message.add_reaction("⚠️")
        except discord.HTTPException:
            pass


_TEMPLATE_FIELD = re.compile(r"\{(player|server|message|rank)\}")


def build_embed(style: dict, description: str, colour: int, values: dict, url_values: dict,
                field_values: dict) -> discord.Embed:
    """A Discord embed from the shared options: author, title, description, colour, footer, thumbnail, fields."""
    embed = discord.Embed(description=description, color=colour)
    if author := _render(style.get("author_name"), values):
        embed.set_author(name=author[:256], icon_url=_render(style.get("author_icon"), url_values))
    if title := _render(style.get("title"), values):
        embed.title = title[:256]
    if footer := _render(style.get("footer"), values):
        embed.set_footer(text=footer[:2048], icon_url=_render(style.get("footer_icon"), url_values))
    if thumbnail := _render(style.get("thumbnail"), url_values):
        embed.set_thumbnail(url=thumbnail)
    for field in style.get("fields") or []:
        name = _fill(field.get("name"), field_values)
        value = _fill(field.get("value"), field_values)
        if name and value:
            embed.add_field(name=name, value=value, inline=bool(field.get("inline")))
    return embed


def chat_in_options(binding: dict) -> dict:
    """How game chat is posted to Discord: plain or embed, and the message template (must keep {message})."""
    stored = binding.get("chat_in_options")
    stored = stored if isinstance(stored, dict) else {}
    template = stored.get("template")
    sender = stored.get("sender") if stored.get("sender") in ("webhook", "bot", "named") else "webhook"
    template = template[:500] if isinstance(template, str) and "{message}" in template else "{message}"
    if sender in ("bot", "named") and template == "{message}":
        template = "**{player}:** {message}"  # a fixed identity needs the player's name in the text
    return {
        **_embed_style(stored),
        "format": stored.get("format") if stored.get("format") in ("plain", "embed") else "plain",
        "sender": sender,
        "template": template,
        "color": stored.get("color") or None,
        "name": (stored.get("name") or "").strip()[:80] or None,
        "icon": (stored.get("icon") or "").strip()[:500] or None,
    }


def _render(template: object, values: dict) -> str | None:
    """Fill {player}, {server} and {message} in a webhook or embed template; None when empty."""
    if not isinstance(template, str) or not template:
        return None
    return _TEMPLATE_FIELD.sub(lambda found: str(values.get(found.group(1), "")), template).strip() or None


def _render_url(template: object, values: dict) -> str | None:
    """Render URL templates while percent-encoding every substituted value."""
    if not isinstance(template, str) or not template:
        return None

    def replace(found):
        value = values.get(found.group(1))
        return urllib.parse.quote(str(value), safe="") if value not in (None, "") else ""

    return re.sub(r"\{(\w+)\}", replace, template).strip() or None


def _fill(template: object, values: dict) -> str | None:
    """Fill every {name} in a field template; None when any name has no value (the field is skipped)."""
    if not isinstance(template, str) or not template:
        return None
    missing = []

    def replace(found):
        key = found.group(1)
        if key not in values or values[key] in (None, ""):
            missing.append(key)
            return ""
        return str(values[key])

    text = re.sub(r"\{(\w+)\}", replace, template)
    if missing:
        return None
    text = text.replace("\\n", "\n").strip()  # presets write a line break as backslash-n
    return text or None


def event_sender(binding: dict, key: str) -> dict | None:
    """The webhook identity set in the panel for this event, or None when it is sent as the bot."""
    senders = binding.get("event_senders")
    entry = senders.get(key) if isinstance(senders, dict) else None
    return entry if isinstance(entry, dict) and entry.get("mode") == "webhook" else None


def _render_canonical_output(output: dict, event, server_name: str, binding: dict) -> tuple[str | None, discord.Embed | None, str | None, str | None, bool]:
    """Render the canonical event output; webhook identity is independent of embed metadata."""
    output_format = output.get("format")
    if output_format not in ("plain", "embed"):
        return None, None, None, None, False

    raw_captures = getattr(event, "custom_captures", None)
    captures = raw_captures if isinstance(raw_captures, dict) else {}
    values = {
        **captures,
        "player": getattr(event, "player", None) or captures.get("player") or "",
        "server": server_name,
        "message": captures.get("message") or getattr(event, "message", None) or "",
        "rank": getattr(event, "rank", None) or captures.get("rank") or "",
        "line": getattr(event, "raw", None) or "",
    }
    url_values = values
    sender = output.get("sender") if isinstance(output.get("sender"), dict) else {}
    webhook = sender.get("mode") == "webhook"
    username = (_render(sender.get("name"), values) or None) if webhook else None
    avatar = _render_url(sender.get("avatar_url"), url_values) if webhook else None

    if output_format == "plain":
        message = output.get("message") if isinstance(output.get("message"), dict) else {}
        content = _fill(message.get("content"), values)
        return content, None, username, avatar, webhook

    config = output.get("embed") if isinstance(output.get("embed"), dict) else {}
    color = parse_hex(config.get("color")) or event_color(event.kind, binding.get("event_colors"))
    description = _fill(config.get("description"), values)
    embed = discord.Embed(
        title=_fill(config.get("title"), values),
        url=_render_url(config.get("url"), url_values),
        description=description if description else None,
        color=color,
    )
    author = config.get("author") if isinstance(config.get("author"), dict) else {}
    author_name = _fill(author.get("name"), values)
    if author_name:
        embed.set_author(
            name=author_name,
            url=_render_url(author.get("url"), url_values),
            icon_url=_render_url(author.get("icon_url"), url_values),
        )
    for field in config.get("fields") or []:
        if not isinstance(field, dict):
            continue
        name, value = _fill(field.get("name"), values), _fill(field.get("value"), values)
        if name and value:
            # Keep the rendered value intact so Discord-limit validation can report
            # the actual configuration error instead of silently changing the output.
            embed.add_field(name=name, value=value, inline=bool(field.get("inline")))
    thumbnail = _render_url(config.get("thumbnail"), url_values)
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)
    image = _render_url(config.get("image"), url_values)
    if image:
        embed.set_image(url=image)
    footer = config.get("footer") if isinstance(config.get("footer"), dict) else {}
    footer_text = _fill(footer.get("text"), values)
    if footer_text:
        embed.set_footer(text=footer_text, icon_url=_render_url(footer.get("icon_url"), url_values))
    if config.get("timestamp") is True:
        embed.timestamp = datetime.now(timezone.utc)
    message = output.get("message") if isinstance(output.get("message"), dict) else {}
    content = _fill(message.get("content"), values)
    return content, embed, username, avatar, webhook


def _canonical_output_error(content: str | None, embed: discord.Embed | None, username: str | None) -> str | None:
    """Return a useful validation error before Discord rejects an oversized payload."""
    if content is not None and len(content) > 2000:
        return f"message content is {len(content)} characters (maximum 2000)"
    if username is not None and len(username) > 80:
        return f"webhook username is {len(username)} characters (maximum 80)"
    if embed is None:
        return None

    checks = (
        ("title", embed.title, 256),
        ("description", embed.description, 4096),
        ("author name", embed.author.name if embed.author else None, 256),
        ("footer text", embed.footer.text if embed.footer else None, 2048),
    )
    for label, value, limit in checks:
        if value is not None and len(value) > limit:
            return f"embed {label} is {len(value)} characters (maximum {limit})"
    if len(embed.fields) > 25:
        return f"embed has {len(embed.fields)} fields (maximum 25)"
    for index, field in enumerate(embed.fields, 1):
        if len(field.name) > 256:
            return f"embed field {index} name is {len(field.name)} characters (maximum 256)"
        if len(field.value) > 1024:
            return f"embed field {index} value is {len(field.value)} characters (maximum 1024)"

    total = sum(len(value or "") for _, value, _ in checks)
    total += sum(len(field.name) + len(field.value) for field in embed.fields)
    if total > 6000:
        return f"embed contains {total} text characters (maximum 6000)"
    return None


async def _deliver_canonical_output(
    channel: discord.TextChannel, output: dict, event, server_name: str, binding: dict,
    server_id: str, event_id: str,
) -> bool:
    """Validate and deliver one canonical output; invalid payloads become panel diagnostics."""
    content, embed, username, avatar, webhook = _render_canonical_output(output, event, server_name, binding)
    if output.get("format") not in ("plain", "embed"):
        return False
    problem = _canonical_output_error(content, embed, username)
    problem_key = (server_id, event_id)
    if problem:
        EVENT_OUTPUT_PROBLEMS[problem_key] = f"Event {event_id}: {problem}"
        logger.warning("Canonical output for event %s on %s rejected: %s", event_id, server_id, problem)
        return True
    try:
        if embed is not None:
            if webhook:
                await CHAT_RELAY.post_embed(
                    channel, embed, text=content, username=username, avatar_url=avatar, content_limit=2000,
                )
            else:
                await CHAT_RELAY.post_bot(channel, text=content, embed=embed, content_limit=2000)
        elif content:
            if webhook:
                await CHAT_RELAY.post_plain(
                    channel, content, username=username, avatar_url=avatar, content_limit=2000,
                )
            else:
                await CHAT_RELAY.post_bot(channel, text=content, content_limit=2000)
    except (discord.HTTPException, aiohttp.ClientError, asyncio.TimeoutError) as exc:
        detail = f"Discord delivery failed ({type(exc).__name__}): {exc}"
        EVENT_OUTPUT_PROBLEMS[problem_key] = f"Event {event_id}: {detail}"[:300]
        logger.warning(
            "Canonical output for event %s on %s could not be delivered: %s",
            event_id, server_id, detail,
        )
        return True
    EVENT_OUTPUT_PROBLEMS.pop(problem_key, None)
    return True


async def deliver_game_event(server_id: str, binding: dict, event) -> None:
    key = event.custom_name or event.kind
    # Custom triggers route by their stable trigger ID, not their display/event name.
    channel_key = event.custom_id or ("server_status" if key in ("server_ready", "server_stop") else key)
    channel_id = m_channels.event_channel_id(server_id, channel_key, binding)
    channel = m_client.bot.get_channel(int(channel_id)) if channel_id else None
    if not isinstance(channel, discord.TextChannel):
        logger.warning("Game event %s for %s dropped: channel %s unavailable", key, server_id, channel_id)
        return
    dialect: Dialect = binding["dialect"]
    guild = m_state.AGENT_GUILDS.get(str(binding.get("guild_id")), {})
    locale = guild.get("locale", m_state.DEFAULT_LOCALE)
    player = discord.utils.escape_markdown(event.player or "?")
    server_name = m_access.configured_servers().get(server_id, server_id)
    sender_key = "server_status" if event.kind in ("server_ready", "server_stop") else event.kind
    if isinstance(getattr(event, "custom_output", None), dict):
        # An explicitly configured trigger output is more specific than a same-ID
        # built-in event output. Inherited preset output keeps normal panel precedence.
        output_binding = {} if getattr(event, "custom_output_override", False) else binding
        output = normalize_event_output(key, {"output": event.custom_output}, output_binding)
        if await _deliver_canonical_output(channel, output, event, server_name, binding, server_id, key):
            return
    # Canonical panel event outputs apply to every native adapter event, not only chat.
    # Without this, join/leave/death/broadcast events keep using the preset renderer even
    # though the panel saved and the agent received their canonical output overrides.
    panel_events = (binding.get("adapter_config") or {}).get("events", {})
    panel_event = panel_events.get(key, {}) if isinstance(panel_events, dict) else {}
    if isinstance(panel_event, dict) and isinstance(panel_event.get("output"), dict):
        output = normalize_event_output(key, {}, binding)
        if await _deliver_canonical_output(channel, output, event, server_name, binding, server_id, sender_key):
            return
    if event.custom_format is not None and event.kind != "chat":
        text = (event.message or "").replace("{server}", server_name)
        hook = event.custom_webhook or {}
        style = event.custom_style or {}
        # The panel's sender wins. Otherwise a preset identity means webhook, and no identity means the bot.
        senders = binding.get("event_senders") if isinstance(binding.get("event_senders"), dict) else {}
        panel = senders.get(key) if isinstance(senders.get(key), dict) else {}
        mode = panel.get("mode") or ("webhook" if hook else "bot")
        # Names are shown as they are; URLs get the player's name percent-encoded.
        values = {"player": event.player or "", "server": server_name, "message": text}
        url_values = {**values, "player": urllib.parse.quote(values["player"], safe="")}
        username = (_render(panel.get("name") or hook.get("name"), values) or "")[:80] or None
        avatar = _render(panel.get("icon") or hook.get("icon"), url_values)
        if event.custom_format == "embed":
            colour = (
                parse_hex((binding.get("event_colors") or {}).get(BUILTIN_COLOR.get(key, "")))
                or parse_hex(event.custom_color)
                or event_color("server", binding.get("event_colors"))
            )
            embed = build_embed(style, text[:4000], colour, values, url_values, {**(event.custom_captures or {}), **values})
            if mode == "bot":
                await CHAT_RELAY.post_bot(channel, embed=embed)
            else:
                await CHAT_RELAY.post_embed(channel, embed, username=username, avatar_url=avatar)
        elif mode == "bot":
            await CHAT_RELAY.post_bot(channel, text=text)
        elif event.custom_format == "webhook":
            await CHAT_RELAY.post_custom(channel, username or event.custom_name or "Event", text, avatar_url=avatar)
        elif username or avatar:
            await CHAT_RELAY.post_plain(channel, text, username=username, avatar_url=avatar)
        else:
            await CHAT_RELAY.post_bot(channel, text=text)
        return
    if event.kind == "chat":
        # A custom chat event keeps the raw message; its rendered preset text is not used.
        chat_text = ((event.custom_captures or {}).get("message") if event.custom_format is not None else event.message) or ""
        avatar = (
            dialect.avatar_url.replace("{player}", urllib.parse.quote(event.player, safe=""))
            if dialect.avatar_url and event.player else None
        )
        options = chat_in_options(binding)
        if options["sender"] != "webhook" or options["format"] == "embed" or options["template"] != "{message}":
            values = {
                "player": discord.utils.escape_markdown(event.player or ""),
                "message": discord.utils.escape_markdown(chat_text),
                "server": discord.utils.escape_markdown(m_access.configured_servers().get(server_id, server_id)),
                "rank": discord.utils.escape_markdown(event.rank or ""),
            }
            text = (_render(options["template"], values) or "")[:4000]
            if not text:
                return
            bot = options["sender"] == "bot"
            named = options["sender"] == "named"
            # A named webhook uses the typed name and icon; the player's name stays in the text.
            named_name = (_render(options["name"], values) or None) if named else None
            named_icon = _render(options["icon"], {**values, "player": urllib.parse.quote(values["player"], safe="")}) if named else None
            if options["format"] == "embed":
                color = parse_hex(options["color"]) or event_color("chat", binding.get("event_colors"))
                chat_urls = {**values, "player": urllib.parse.quote(values["player"], safe="")}
                embed = build_embed(options, text, color, values, chat_urls, values)
                if bot:
                    await CHAT_RELAY.post_bot(channel, embed=embed)
                elif named:
                    await CHAT_RELAY.post_embed(channel, embed, username=named_name, avatar_url=named_icon)
                else:
                    await CHAT_RELAY.post_embed(channel, embed, username=webhook_username(event.player, event.rank), avatar_url=avatar)
            elif bot:
                await CHAT_RELAY.post_bot(channel, text=text)
            elif named:
                await CHAT_RELAY.post_chat_text(channel, event.player, text, rank=event.rank, avatar_url=named_icon, username=named_name)
            else:
                await CHAT_RELAY.post_chat_text(channel, event.player, text, rank=event.rank, avatar_url=avatar)
            return
        await CHAT_RELAY.post_chat(channel, event.player, chat_text, rank=event.rank, avatar_url=avatar)
        return
    if event.kind in ("server_ready", "server_stop"):
        text = translate(f"chat.{event.kind}", locale, {"server": m_access.configured_servers().get(server_id, server_id)})
    elif event.kind == "broadcast":
        text = translate(
            "chat.broadcast_player" if event.player else "chat.broadcast", locale,
            {"player": player, "message": discord.utils.escape_markdown(event.message or "")},
        )
    elif event.kind == "advancement":
        text = translate("chat.advancement", locale, {"player": player, "message": discord.utils.escape_markdown(event.message or "")})
    elif event.kind == "death":
        message = discord.utils.escape_markdown(event.message or "")
        text = translate("chat.death" if message else "chat.death_plain", locale, {"player": player, "message": message})
    else:
        text = translate(f"chat.{event.kind}", locale, {"player": player})
    # Preserve the original event embed path when no output customization exists.
    # Explicit canonical output, sender, or color settings opt into the shared renderer.
    adapter_events = (binding.get("adapter_config") or {}).get("events", {})
    configured_event = adapter_events.get(sender_key, {}) if isinstance(adapter_events, dict) else {}
    configured_output = configured_event.get("output") if isinstance(configured_event, dict) else None
    sender_settings = binding.get("event_senders") if isinstance(binding.get("event_senders"), dict) else {}
    configured_sender = sender_settings.get(sender_key)
    configured_colors = binding.get("event_colors") or {}
    color_key = BUILTIN_COLOR.get(event.kind, "server")
    if not isinstance(configured_output, dict) and not isinstance(configured_sender, dict) and color_key not in configured_colors:
        await CHAT_RELAY.post_event(channel, text, event_color(event.kind, configured_colors))
        return

    # Keep the localized legacy text as the fallback description so existing presets
    # retain their current wording while panel output overrides can replace any field.
    color = event_color(event.kind, configured_colors)
    default_output = {
        "format": "embed",
        "message": {"content": text},
        "embed": {"color": f"#{color:06X}", "description": text},
    }
    output = normalize_event_output(sender_key, default_output, binding)
    if output.get("format") == "embed":
        embed_config = output.setdefault("embed", {})
        embed_config.setdefault("description", text)
    else:
        message_config = output.setdefault("message", {})
        message_config.setdefault("content", text)
    await _deliver_canonical_output(channel, output, event, server_name, binding, server_id, sender_key)


# Canonical output validation failures, keyed by server and event for panel diagnostics.
EVENT_OUTPUT_PROBLEMS: dict[tuple[str, str], str] = {}


# Latest Discord → game failure per server, reported to the panel until a message gets through.
CHAT_OUT_PROBLEMS: dict[str, str] = {}


PROBLEM_SINCE: dict[tuple[str, str, str], str] = {}
