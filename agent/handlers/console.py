"""Reads each server's console and relays its lines."""

import logging
from discord.ext import tasks
import aiohttp
import os
import asyncio
import time
from agent_client import ConsoleUnavailable
from adapters.console import ConsoleTailer, PlayerTracker
from adapters.engine import Dialect, parse_line, parse_status
from wings_console import ConsoleStream

from utils import state as m_state
from utils import panel_api as m_panel
from handlers import game_chat as m_chat
from handlers import status as m_status

logger = logging.getLogger("ptero-bot")


CONSOLE_POLL_SECONDS = max(2.0, float(os.getenv("CONSOLE_POLL_SECONDS", "3")))


CONSOLE_MAX_EVENTS_PER_POLL = 25


CONSOLE_TAILERS: dict[str, ConsoleTailer] = {}


PLAYER_TRACKERS: dict[str, PlayerTracker] = {}


CONSOLE_RELAY_ACTIVE: set[str] = set()


CONSOLE_RELAY_PROBLEMS: dict[str, str] = {}


CONSOLE_RELAY_TARGETS: set[str] = set()


# auto: Wings websocket, polling while it is down; websocket: never poll; poll: never stream.
CONSOLE_MODE = os.getenv("CONSOLE_MODE", "auto").strip().lower()
if CONSOLE_MODE not in ("auto", "websocket", "poll"):
    logger.warning("Unknown CONSOLE_MODE %r; using auto", CONSOLE_MODE)
    CONSOLE_MODE = "auto"


CONSOLE_STREAMS: dict[str, ConsoleStream] = {}


CONSOLE_STREAM_BUDGETS: dict[str, list] = {}


WS_SESSION: aiohttp.ClientSession | None = None


async def relay_console_lines(
    server_id: str, bindings: list[dict], lines: list[str], limit: int = CONSOLE_MAX_EVENTS_PER_POLL
) -> tuple[int, bool]:
    """Parse console lines, polled or streamed, and deliver their events.

    Returns how many events were delivered and whether events above ``limit`` were skipped.
    """
    status_dialects = [binding["dialect"] for binding in bindings if binding["dialect"].status_query is not None]
    if status_dialects:
        # Replies to our own status queries are not chat or events, so they stay out of the relay.
        lines = [line for line in lines if not any(parse_status(d, [line]) is not None for d in status_dialects)]
    tracker = PLAYER_TRACKERS.setdefault(server_id, PlayerTracker())
    delivered = 0
    skipped = False
    for line in lines:
        for index, binding in enumerate(bindings):
            event = parse_line(binding["dialect"], line)
            logger.debug("Console %s line %r -> %s", server_id, line[:300], event.kind if event else "no match")
            if event is None:
                continue
            if index == 0:
                tracker.apply(event)
            if not tracker.plausible(event):
                logger.debug("Console %s line dropped: %s is not online, so it is not a /say", server_id, event.player)
                continue
            if event.kind != "custom" and not m_chat.feature_enabled(binding, m_chat.EVENT_FEATURES.get(event.kind, event.kind)):
                continue
            if event.kind == "custom":
                key = (server_id, str(binding.get("id", "")), event.custom_id or "")
                now = time.monotonic()
                last_text, last_at = m_chat.CUSTOM_TRIGGER_LAST_TEXT.get(key, ("", float("-inf")))
                if event.message == last_text and now - last_at < m_chat.CUSTOM_DEDUPE_SECONDS:
                    continue
                if event.custom_cooldown and now - m_chat.CUSTOM_TRIGGER_LAST_SENT.get(key, float("-inf")) < event.custom_cooldown:
                    continue
                m_chat.CUSTOM_TRIGGER_LAST_SENT[key] = now
                m_chat.CUSTOM_TRIGGER_LAST_TEXT[key] = (event.message or "", now)
            if delivered >= limit:
                skipped = True
                continue
            delivered += 1
            try:
                await m_chat.deliver_game_event(server_id, binding, event)
            except Exception:
                logger.exception("Could not relay a %s event for %s", event.kind, server_id)
    return delivered, skipped


def track_backlog(dialect: Dialect, lines: list[str], tracker: PlayerTracker) -> None:
    """Apply a console backlog's join, leave and start/stop events without delivering them.

    The first poll after the agent starts only sets the baseline, so without this the players
    who joined before that were never counted.
    """
    for line in lines:
        event = parse_line(dialect, line)
        if event is not None:
            tracker.apply(event)


async def relay_server_console(
    server_id: str, bindings: list[dict], fetched: list[str] | Exception | None = None
) -> None:
    """Relay new polled console lines; ``fetched`` holds this poll's batch result when there is one."""
    cached = m_status.STATUS_CACHE.get(server_id)
    tracker = PLAYER_TRACKERS.setdefault(server_id, PlayerTracker())
    tailer = CONSOLE_TAILERS.setdefault(server_id, ConsoleTailer())
    if cached and cached[1].get("current_state") == "offline":
        tracker.reset()
        tailer.restart()
        CONSOLE_RELAY_ACTIVE.discard(server_id)
        return
    if isinstance(fetched, Exception):
        raise fetched
    lines = fetched if fetched is not None else await m_state.AGENT_CLIENT.logs(await m_panel.get_http_session(), m_state.AGENT_SERVER_UUIDS[server_id])
    if server_id not in CONSOLE_RELAY_ACTIVE or server_id in CONSOLE_RELAY_PROBLEMS:
        logger.info("Console relay for %s is reading the console (%d lines)", server_id, len(lines))
        CONSOLE_RELAY_PROBLEMS.pop(server_id, None)
    CONSOLE_RELAY_ACTIVE.add(server_id)
    baseline = tailer.previous is None
    new_lines = tailer.feed(lines)
    if baseline and bindings:
        track_backlog(bindings[0]["dialect"], lines, tracker)
    if new_lines:
        logger.debug("Console relay %s: %d new line(s)", server_id, len(new_lines))
    _, skipped = await relay_console_lines(server_id, bindings, new_lines)
    if skipped:
        logger.warning("Console relay for %s skipped events above %s per poll", server_id, CONSOLE_MAX_EVENTS_PER_POLL)


def console_relay_targets() -> dict[str, list[dict]]:
    """Servers whose console is relayed, with the bindings that read it."""
    return {
        server_id: bindings for server_id in list(m_state.AGENT_BINDINGS)
        if (bindings := [b for b in m_chat.chat_bindings(server_id) if b["dialect"].reads_console])
    }


async def get_ws_session() -> aiohttp.ClientSession:
    # Separate from the API session: its total timeout would cut every websocket after 15 s.
    global WS_SESSION
    if WS_SESSION is None or WS_SESSION.closed:
        WS_SESSION = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, sock_connect=15))
    return WS_SESSION


async def relay_streamed_lines(server_id: str, lines: list[str]) -> None:
    bindings = console_relay_targets().get(server_id)
    if not bindings:
        return
    # The event budget of one poll per poll interval, so a flooding console cannot flood Discord.
    now = time.monotonic()
    budget = CONSOLE_STREAM_BUDGETS.get(server_id)
    if budget is None or now - budget[0] >= CONSOLE_POLL_SECONDS:
        budget = CONSOLE_STREAM_BUDGETS[server_id] = [now, 0, False]
    delivered, skipped = await relay_console_lines(server_id, bindings, lines, CONSOLE_MAX_EVENTS_PER_POLL - budget[1])
    budget[1] += delivered
    if skipped and not budget[2]:
        budget[2] = True
        logger.warning(
            "Console relay for %s skipped events above %s per %g s", server_id, CONSOLE_MAX_EVENTS_PER_POLL, CONSOLE_POLL_SECONDS,
        )


def console_stream_changed(server_id: str, live: bool, reason: str | None) -> None:
    if live:
        CONSOLE_RELAY_ACTIVE.add(server_id)
        CONSOLE_RELAY_PROBLEMS.pop(server_id, None)
        # If the stream drops, polling starts from a fresh baseline instead of re-posting
        # what the stream already delivered.
        CONSOLE_TAILERS.pop(server_id, None)
        logger.info("Console relay for %s uses the Wings websocket", server_id)
        return
    CONSOLE_RELAY_ACTIVE.discard(server_id)
    if reason != "stopped":
        logger.info(
            "Console relay for %s lost the Wings websocket (%s); %s", server_id, reason,
            "polling the console until it reconnects" if CONSOLE_MODE == "auto" else "reconnecting",
        )


def make_console_stream(server_id: str) -> ConsoleStream:
    async def credentials() -> dict:
        return await m_state.AGENT_CLIENT.websocket(await m_panel.get_http_session(), m_state.AGENT_SERVER_UUIDS[server_id])

    return ConsoleStream(
        server_id, credentials, lambda lines: relay_streamed_lines(server_id, lines),
        session=get_ws_session, origin=m_state.PANEL_PUBLIC_URL,
        on_live=lambda live, reason: console_stream_changed(server_id, live, reason),
    )


async def sync_console_streams(targets: dict[str, list[dict]]) -> None:
    """One Wings console websocket per relayed server."""
    for server_id in list(CONSOLE_STREAMS):
        if CONSOLE_MODE == "poll" or server_id not in targets or server_id not in m_state.AGENT_SERVER_UUIDS:
            CONSOLE_STREAM_BUDGETS.pop(server_id, None)
            await CONSOLE_STREAMS.pop(server_id).stop()
    if CONSOLE_MODE == "poll":
        return
    for server_id in targets:
        if server_id not in CONSOLE_STREAMS and server_id in m_state.AGENT_SERVER_UUIDS:
            stream = CONSOLE_STREAMS[server_id] = make_console_stream(server_id)
            stream.start()


async def stop_console_streams() -> None:
    global WS_SESSION
    streams = list(CONSOLE_STREAMS.values())
    CONSOLE_STREAMS.clear()
    await asyncio.gather(*(stream.stop() for stream in streams), return_exceptions=True)
    if WS_SESSION is not None and not WS_SESSION.closed:
        await WS_SESSION.close()
    WS_SESSION = None


def console_streamed(server_id: str) -> bool:
    """Whether the websocket covers the server, so polling must not read it as well."""
    if CONSOLE_MODE == "websocket":
        return True
    stream = CONSOLE_STREAMS.get(server_id)
    return stream is not None and stream.live


def forget_console(server_id: str) -> None:
    """The console is no longer read: drop the tailer, the active flag and the player list."""
    CONSOLE_TAILERS.pop(server_id, None)
    CONSOLE_RELAY_ACTIVE.discard(server_id)
    PLAYER_TRACKERS.pop(server_id, None)


@tasks.loop(seconds=CONSOLE_POLL_SECONDS)
async def relay_console_events():
    """Keeps a console websocket per relayed server and polls the consoles no websocket covers."""
    targets = console_relay_targets()
    for server_id in (set(CONSOLE_TAILERS) | CONSOLE_RELAY_ACTIVE | set(PLAYER_TRACKERS)) - set(targets):
        forget_console(server_id)
    semaphore = asyncio.Semaphore(m_panel.API_CONCURRENCY)

    global CONSOLE_RELAY_TARGETS
    if set(targets) != CONSOLE_RELAY_TARGETS:
        logger.info("Console relay servers: %s", ", ".join(sorted(targets)) or "none")
        enabled = {sid for sid in m_state.AGENT_BINDINGS if any(b.get("chat_enabled") for b in m_state.AGENT_BINDINGS[sid])}
        for server_id in sorted(enabled - set(targets)):
            logger.info(
                "Console relay for %s is off: chat is enabled but no chat channel or console-reading game is set",
                server_id,
            )
        CONSOLE_RELAY_TARGETS = set(targets)

    await sync_console_streams(targets)
    polled: dict[str, list[dict]] = {}
    for server_id, bindings in targets.items():
        if not console_streamed(server_id):
            polled[server_id] = bindings
            continue
        CONSOLE_TAILERS.pop(server_id, None)
        if (m_status.STATUS_CACHE.get(server_id) or (0, {}))[1].get("current_state") == "offline":
            PLAYER_TRACKERS.setdefault(server_id, PlayerTracker()).reset()

    fetched = await fetch_console_batches(list(polled))

    async def run(server_id: str, bindings: list[dict]) -> None:
        async with semaphore:
            try:
                await relay_server_console(server_id, bindings, fetched.get(server_id))
            except (aiohttp.ClientError, asyncio.TimeoutError, KeyError, ConsoleUnavailable) as exc:
                CONSOLE_RELAY_ACTIVE.discard(server_id)
                problem = f"{type(exc).__name__}: {exc}"
                if CONSOLE_RELAY_PROBLEMS.get(server_id) != problem:
                    logger.warning("Console relay for %s failed: %s", server_id, problem)
                CONSOLE_RELAY_PROBLEMS[server_id] = problem
            except Exception:
                # An escaping exception would stop the task loop for every server.
                CONSOLE_RELAY_ACTIVE.discard(server_id)
                logger.exception("Console relay for %s crashed", server_id)

    await asyncio.gather(*(run(server_id, bindings) for server_id, bindings in polled.items()))


CONSOLE_BATCH_SIZE = 25


CONSOLE_BATCH_SUPPORTED = True


async def fetch_console_batches(server_ids: list[str]) -> dict[str, list[str] | Exception]:
    """Read all running relayed consoles in as few requests as possible.

    Servers missing from the result (offline, or an older panel without the batch
    endpoint) are read one by one by relay_server_console.
    """
    global CONSOLE_BATCH_SUPPORTED
    wanted = [
        server_id for server_id in server_ids
        if server_id in m_state.AGENT_SERVER_UUIDS
        and (m_status.STATUS_CACHE.get(server_id) or (0, {}))[1].get("current_state") != "offline"
    ]
    results: dict[str, list[str] | Exception] = {}
    if not CONSOLE_BATCH_SUPPORTED or not wanted:
        return results
    session = await m_panel.get_http_session()
    for start in range(0, len(wanted), CONSOLE_BATCH_SIZE):
        chunk = wanted[start:start + CONSOLE_BATCH_SIZE]
        try:
            by_uuid = await m_state.AGENT_CLIENT.logs_batch(session, [m_state.AGENT_SERVER_UUIDS[sid] for sid in chunk])
        except aiohttp.ClientResponseError as exc:
            if exc.status in (404, 405):
                CONSOLE_BATCH_SUPPORTED = False  # older panel: fall back to one request per server
                logger.info("The panel has no batched console endpoint; reading consoles one by one")
                return {}
            results.update({sid: exc for sid in chunk})
            continue
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            results.update({sid: exc for sid in chunk})
            continue
        results.update({sid: by_uuid[m_state.AGENT_SERVER_UUIDS[sid]] for sid in chunk})
    return results


def tracked_players(server_id: str) -> PlayerTracker | None:
    """Players seen in the console, when a join/leave capable adapter is active."""
    if not any("join_leave" in b["dialect"].capabilities for b in m_chat.chat_bindings(server_id)):
        return None
    if server_id not in CONSOLE_RELAY_ACTIVE:
        return None
    return PLAYER_TRACKERS.get(server_id)
