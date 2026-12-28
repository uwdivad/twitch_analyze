"""Twitch IRC (WebSocket) chat ingestion, the default mode.

Reads public chat anonymously (``justinfan`` nick) or with a user token. Each tagged
``PRIVMSG`` line is normalized into a ``ChatMessage``; the raw line and its parsed
tags are kept in ``raw_event``.
"""

import asyncio
import hashlib
import logging
import random
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import aiohttp

from app.ingestion.twitch import DailySessionResolver
from app.models.chat import ChannelInfo, ChatMessage

logger = logging.getLogger(__name__)

TWITCH_IRC_WS = "wss://irc-ws.chat.twitch.tv:443"
IRC_PRIVMSG_RE = re.compile(r"^(?::(?P<prefix>\S+) )?PRIVMSG #(?P<channel>\S+) :(?P<message>.*)$")

# A connection that stayed up at least this long counts as "sustained" and resets backoff.
BACKOFF_RESET_SECONDS = 60.0


def parse_irc_tags(raw_tags: str) -> dict[str, str]:
    tags: dict[str, str] = {}
    if not raw_tags:
        return tags
    for item in raw_tags.split(";"):
        key, _, value = item.partition("=")
        tags[key] = _unescape_tag(value)
    return tags


def parse_badges(value: str) -> list[dict[str, str]]:
    if not value:
        return []
    badges: list[dict[str, str]] = []
    for badge in value.split(","):
        name, _, version = badge.partition("/")
        if name:
            badges.append({"set_id": name, "id": version})
    return badges


def parse_irc_timestamp(value: str | None) -> datetime:
    """``tmi-sent-ts`` (epoch milliseconds) as a UTC datetime.

    A missing, non-numeric or out-of-range value falls back to the current time, so
    one bad tag costs the message its exact timestamp, not the message itself.
    """
    if not value:
        return datetime.now(UTC)
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return datetime.now(UTC)


def emote_entry(emote_id: str, text: str, start: int, end: int) -> dict[str, Any]:
    """One ``ChatMessage.emotes`` item for sources that report emotes by position.

    ``start``/``end`` are an inclusive character range in the message text. Shared
    with the VOD chat replay so IRC and VOD rows carry the same shape.
    """
    return {
        "type": "emote",
        "text": text,
        "emote": {"id": emote_id},
        "position": {"start": start, "end": end},
    }


def parse_emotes(value: str, message_text: str) -> list[dict[str, Any]]:
    """Parse the IRC ``emotes`` tag (``<id>:<start>-<end>,<start>-<end>/<id>:...``).

    A range that is not two non-negative integers in order is skipped; the other
    emotes of the message are kept.
    """
    if not value:
        return []
    emotes: list[dict[str, Any]] = []
    for item in value.split("/"):
        emote_id, _, ranges = item.partition(":")
        for range_value in ranges.split(","):
            start_raw, _, end_raw = range_value.partition("-")
            # isdecimal also rules out signs: "-1" would index from the end of the text.
            if not (start_raw.isdecimal() and end_raw.isdecimal()):
                continue
            start = int(start_raw)
            end = int(end_raw)
            if end < start:
                continue
            emotes.append(emote_entry(emote_id, message_text[start : end + 1], start, end))
    return emotes


def parse_reply(tags: dict[str, str]) -> dict[str, str] | None:
    parent_id = tags.get("reply-parent-msg-id")
    if not parent_id:
        return None
    return {
        "parent_message_id": parent_id,
        "parent_user_id": tags.get("reply-parent-user-id", ""),
        "parent_user_login": tags.get("reply-parent-user-login", ""),
        "parent_display_name": tags.get("reply-parent-display-name", ""),
        "parent_message_body": tags.get("reply-parent-msg-body", ""),
        "thread_parent_message_id": tags.get("reply-thread-parent-msg-id", ""),
        "thread_parent_user_login": tags.get("reply-thread-parent-user-login", ""),
    }


class TwitchIrcClient:
    def __init__(
        self,
        channels: list[str],
        on_message: Callable[[ChatMessage], Awaitable[None]],
        on_status: Callable[[dict[str, Any]], Awaitable[None]],
        username: str = "",
        access_token: str = "",
    ) -> None:
        self._channels = [channel.lower().lstrip("#") for channel in channels]
        self._on_message = on_message
        self._on_status = on_status
        self._username = username.lower() if username else f"justinfan{random.randint(10000, 999999)}"
        self._access_token = access_token
        self._session_resolver = DailySessionResolver()
        self._stopped = asyncio.Event()

    async def run_forever(self) -> None:
        backoff_seconds = 2
        while not self._stopped.is_set():
            loop = asyncio.get_running_loop()
            attempt_started_at = loop.time()
            try:
                await self._connect_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Twitch IRC connection failed: %s", exc)
                await self._on_status({"state": "irc_error", "detail": str(exc)})
            if self._stopped.is_set():
                break
            if loop.time() - attempt_started_at >= BACKOFF_RESET_SECONDS:
                backoff_seconds = 2
            logger.info("Twitch IRC disconnected; reconnecting in %ss", backoff_seconds)
            # Back off on clean closes too (e.g. server rejecting bad OAuth), not just
            # exceptions, so a server-initiated close cannot become a zero-delay busy loop.
            await asyncio.sleep(backoff_seconds)
            backoff_seconds = min(backoff_seconds * 2, 60)

    async def stop(self) -> None:
        logger.info("Stopping Twitch IRC client")
        self._stopped.set()

    async def _connect_once(self) -> None:
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(TWITCH_IRC_WS, heartbeat=30) as ws:
                await self._authenticate(ws)
                await self._join_channels(ws)
                logger.info("Twitch IRC connected as %s; joined %s", self._username, ", ".join(self._channels) or "no channels")
                await self._on_status({"state": "irc_connected", "channels": self._channels, "username": self._username})

                async for ws_message in ws:
                    if ws_message.type == aiohttp.WSMsgType.TEXT:
                        await self._handle_raw_message(ws, ws_message.data)
                    elif ws_message.type in {aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR}:
                        break

    async def _authenticate(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        await ws.send_str("CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership")
        if self._access_token:
            token = self._access_token
            if not token.startswith("oauth:"):
                token = f"oauth:{token}"
            await ws.send_str(f"PASS {token}")
        else:
            await ws.send_str("PASS SCHMOOPIIE")
        await ws.send_str(f"NICK {self._username}")

    async def _join_channels(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        for channel in self._channels:
            await ws.send_str(f"JOIN #{channel}")
            await self._on_status(
                {
                    "state": "irc_joined",
                    "channel": ChannelInfo(
                        channel_id="",
                        channel_login=channel,
                        channel_display_name=channel,
                        status="irc_joined",
                    ).model_dump(),
                }
            )

    async def _handle_raw_message(self, ws: aiohttp.ClientWebSocketResponse, raw_data: str) -> None:
        for raw_line in raw_data.split("\r\n"):
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("PING "):
                await ws.send_str(line.replace("PING", "PONG", 1))
                continue
            try:
                message = self._normalize_privmsg(line)
            except Exception:
                # One line Twitch sent in an unexpected shape must not drop the connection.
                logger.warning("Skipping IRC line that could not be parsed: %.300s", line, exc_info=True)
                continue
            if message:
                await self._on_message(message)

    def _normalize_privmsg(self, line: str) -> ChatMessage | None:
        tags: dict[str, str] = {}
        body = line
        if line.startswith("@"):
            raw_tags, _, body = line.partition(" ")
            tags = parse_irc_tags(raw_tags[1:])

        match = IRC_PRIVMSG_RE.match(body)
        if not match:
            return None

        channel_login = match.group("channel").lower()
        message_text = match.group("message")
        event_ts = parse_irc_timestamp(tags.get("tmi-sent-ts"))
        channel_id = tags.get("room-id") or channel_login
        session_id, session_date = self._session_resolver.session_for(channel_id, event_ts)
        chatter_login = _login_from_prefix(match.group("prefix"))

        return ChatMessage(
            message_id=tags.get("id")
            or (
                f"irc:{channel_login}:{int(event_ts.timestamp() * 1000)}:"
                f"{hashlib.sha1(line.encode('utf-8')).hexdigest()}"
            ),
            eventsub_message_id="",
            channel_id=channel_id,
            channel_login=channel_login,
            channel_display_name=channel_login,
            session_id=session_id,
            session_date=session_date,
            chatter_user_id=tags.get("user-id", ""),
            chatter_login=chatter_login,
            chatter_display_name=tags.get("display-name") or chatter_login,
            message_text=message_text,
            message_fragments=[{"type": "text", "text": message_text}],
            badges=parse_badges(tags.get("badges", "")),
            emotes=parse_emotes(tags.get("emotes", ""), message_text),
            mentions=[],
            reply=parse_reply(tags),
            raw_event={"source": "twitch_irc", "line": line, "tags": tags},
            event_ts=event_ts,
        )


def _login_from_prefix(prefix: str | None) -> str:
    if not prefix:
        return ""
    login, _, _rest = prefix.partition("!")
    return login.lower()


_TAG_ESCAPES = {"s": " ", ":": ";", "\\": "\\", "r": "\r", "n": "\n"}


def _unescape_tag(value: str) -> str:
    # Single left-to-right scan per the IRCv3 message-tags spec: each backslash consumes
    # exactly the next character (unknown escapes yield that character verbatim; a lone
    # trailing backslash is dropped). Chained str.replace mishandles e.g. r"\\s".
    result: list[str] = []
    i = 0
    length = len(value)
    while i < length:
        char = value[i]
        if char == "\\":
            if i + 1 >= length:
                break
            next_char = value[i + 1]
            result.append(_TAG_ESCAPES.get(next_char, next_char))
            i += 2
        else:
            result.append(char)
            i += 1
    return "".join(result)
