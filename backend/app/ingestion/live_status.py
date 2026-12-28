"""Is a channel live right now? One ``LiveStatusSource`` per streaming platform.

Used by the OCR lookup agent (``app/services/ocr_agent.py``) and by OCR feed captures
(``app/services/ocr_capture.py``). A source can ``check`` one handle and ``search`` for
a name. Every source answers with a ``LiveStatus`` and never raises: a failed lookup
comes back with ``error`` set, so one blocked platform cannot fail the whole agent run.
Handles arrive from an LLM, or straight from OCR, reading untrusted on-screen text, so
each ``check`` validates them against the platform's handle syntax (``clean_handle``)
before building a URL or query.

Not to be confused with ``app/services/stream_status.py``, which answers the same
question for the Streams dashboard: one name looked up on all three platforms at once,
with a short cache, its own models (``app/models/streams.py``) and no search. The two
are kept separate on purpose.

None of these endpoints is an official "is live" API:

- Twitch: the web GQL API (same client as chat replay and clips).
- Kick: the site's public ``/api/v2/channels/<slug>`` JSON (may be blocked by Cloudflare).
- YouTube: the channel's ``/live`` page; channel *search* needs ``YOUTUBE_API_KEY``
  (Data API ``search.list``).
"""

from __future__ import annotations

import html
import logging
import re
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol
from urllib.parse import quote, urlencode, urlparse

import aiohttp

from app.core.json import loads
from app.models.ocr import LiveStatus

logger = logging.getLogger(__name__)

__all__ = [
    "KickLiveStatusSource",
    "LiveStatusSource",
    "TwitchLiveStatusSource",
    "YouTubeLiveStatusSource",
    "clean_handle",
    "kick_status_from_json",
    "twitch_search_from_gql",
    "twitch_status_from_gql",
    "youtube_search_from_json",
    "youtube_status_from_html",
]

REQUEST_TIMEOUT_SECONDS = 20
MAX_SEARCH_RESULTS = 5
MAX_ERROR_CHARS = 200
# Kick and YouTube serve their pages to browsers; a bare client UA gets blocked sooner.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)

TWITCH_USER_QUERY = (
    "query($login: String!) { user(login: $login) { id login displayName "
    "stream { id title viewersCount createdAt game { name } } } }"
)
TWITCH_SEARCH_QUERY = (
    'query($q: String!) { searchFor(userQuery: $q, platform: "web", options: {targets: [{index: CHANNEL}]}) '
    "{ channels { edges { item { ... on User { id login displayName "
    "stream { id title viewersCount game { name } } } } } } } }"
)

_TWITCH_LOGIN_RE = re.compile(r"^[a-z0-9_]{1,25}$")
_KICK_SLUG_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
_YOUTUBE_HANDLE_RE = re.compile(r"^[A-Za-z0-9._-]{3,30}$")
_YOUTUBE_CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{22}$")

_HOSTS = {
    "twitch": ("twitch.tv",),
    "kick": ("kick.com",),
    "youtube": ("youtube.com",),
}

# (status, body text)
HttpGet = Callable[[str, dict[str, str]], Awaitable[tuple[int, str]]]
GqlFactory = Callable[[], AbstractAsyncContextManager[Any]]


class LiveStatusSource(Protocol):
    platform: str

    async def check(self, handle: str) -> LiveStatus: ...

    async def search(self, query: str) -> list[LiveStatus]: ...


# ---------------------------------------------------------------------------
# Handle parsing
# ---------------------------------------------------------------------------


def clean_handle(platform: str, value: str) -> str:
    """Return a validated handle from a bare name, ``@name`` or a channel URL.

    Raises ``ValueError`` for anything that is not a plausible handle on the platform.
    """
    candidate = (value or "").strip()
    if not candidate:
        raise ValueError("empty handle")
    if "/" in candidate:
        to_parse = candidate if "://" in candidate else f"https://{candidate}"
        parsed = urlparse(to_parse)
        host = (parsed.hostname or "").lower()
        if not any(host == allowed or host.endswith(f".{allowed}") for allowed in _HOSTS.get(platform, ())):
            raise ValueError(f"not a {platform} channel reference")
        parts = [part for part in parsed.path.split("/") if part]
        if platform == "youtube" and len(parts) >= 2 and parts[0] == "channel":
            parts = [parts[1]]
        if not parts:
            raise ValueError("no channel in URL")
        candidate = parts[0]
    candidate = candidate.lstrip("@")
    if platform == "twitch":
        candidate = candidate.lower()
        ok = bool(_TWITCH_LOGIN_RE.match(candidate))
    elif platform == "kick":
        candidate = candidate.lower()
        ok = bool(_KICK_SLUG_RE.match(candidate))
    elif platform == "youtube":
        ok = bool(_YOUTUBE_CHANNEL_ID_RE.match(candidate) or _YOUTUBE_HANDLE_RE.match(candidate))
    else:
        raise ValueError(f"unsupported platform: {platform}")
    if not ok:
        raise ValueError(f"invalid {platform} handle")
    return candidate


def _failed(platform: str, handle: str, error: str) -> LiveStatus:
    return LiveStatus(platform=platform, handle=handle[:100], error=error[:MAX_ERROR_CHARS])


def _int_or_none(value: Any) -> int | None:
    try:
        return int(str(value).replace(",", "").replace(".", "").strip())
    except (TypeError, ValueError):
        return None


async def http_get(url: str, headers: dict[str, str]) -> tuple[int, str]:
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_SECONDS)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, headers=headers) as response:
            return response.status, await response.text(errors="replace")


# ---------------------------------------------------------------------------
# Twitch
# ---------------------------------------------------------------------------


def _twitch_user_status(user: dict[str, Any], fallback_handle: str) -> LiveStatus:
    login = str(user.get("login") or fallback_handle)
    stream = user.get("stream") if isinstance(user.get("stream"), dict) else None
    game = (stream or {}).get("game") or {}
    return LiveStatus(
        platform="twitch",
        handle=login,
        display_name=str(user.get("displayName") or login),
        found=True,
        is_live=stream is not None,
        title=str((stream or {}).get("title") or ""),
        category=str(game.get("name") or "") if isinstance(game, dict) else "",
        viewers=_int_or_none((stream or {}).get("viewersCount")) if stream else None,
        url=f"https://www.twitch.tv/{login}",
    )


def twitch_status_from_gql(payload: dict[str, Any], handle: str) -> LiveStatus:
    user = ((payload or {}).get("data") or {}).get("user")
    if not isinstance(user, dict):
        return LiveStatus(platform="twitch", handle=handle, url=f"https://www.twitch.tv/{handle}")
    return _twitch_user_status(user, handle)


def twitch_search_from_gql(payload: dict[str, Any], limit: int = MAX_SEARCH_RESULTS) -> list[LiveStatus]:
    search = ((payload or {}).get("data") or {}).get("searchFor") or {}
    edges = ((search.get("channels") or {}).get("edges")) or []
    results: list[LiveStatus] = []
    for edge in edges:
        item = (edge or {}).get("item") if isinstance(edge, dict) else None
        if isinstance(item, dict) and item.get("login"):
            results.append(_twitch_user_status(item, str(item["login"])))
        if len(results) >= limit:
            break
    return results


class TwitchLiveStatusSource:
    platform = "twitch"

    def __init__(self, gql_factory: GqlFactory) -> None:
        self._gql_factory = gql_factory

    async def check(self, handle: str) -> LiveStatus:
        try:
            login = clean_handle("twitch", handle)
        except ValueError as exc:
            return _failed("twitch", handle, str(exc))
        try:
            async with self._gql_factory() as gql:
                payload = await gql.query(TWITCH_USER_QUERY, {"login": login})
        except Exception as exc:
            logger.warning("Twitch live lookup failed for %s", login, exc_info=True)
            return _failed("twitch", login, f"lookup failed: {type(exc).__name__}")
        return twitch_status_from_gql(payload, login)

    async def search(self, query: str) -> list[LiveStatus]:
        text = (query or "").strip()[:100]
        if not text:
            return []
        try:
            async with self._gql_factory() as gql:
                payload = await gql.query(TWITCH_SEARCH_QUERY, {"q": text})
        except Exception as exc:
            logger.warning("Twitch channel search failed", exc_info=True)
            return [_failed("twitch", text, f"search failed: {type(exc).__name__}")]
        return twitch_search_from_gql(payload)


# ---------------------------------------------------------------------------
# Kick
# ---------------------------------------------------------------------------


def kick_status_from_json(payload: dict[str, Any], handle: str) -> LiveStatus:
    slug = str(payload.get("slug") or handle)
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    livestream = payload.get("livestream") if isinstance(payload.get("livestream"), dict) else None
    is_live = bool(livestream and livestream.get("is_live", True))
    categories = (livestream or {}).get("categories") or []
    category = ""
    if categories and isinstance(categories[0], dict):
        category = str(categories[0].get("name") or "")
    return LiveStatus(
        platform="kick",
        handle=slug,
        display_name=str(user.get("username") or slug),
        found=True,
        is_live=is_live,
        title=str((livestream or {}).get("session_title") or "") if is_live else "",
        category=category if is_live else "",
        viewers=_int_or_none((livestream or {}).get("viewer_count")) if is_live else None,
        url=f"https://kick.com/{slug}",
    )


class KickLiveStatusSource:
    platform = "kick"

    def __init__(self, fetch: HttpGet | None = None, base_url: str = "https://kick.com") -> None:
        self._fetch = fetch or http_get
        self._base_url = base_url.rstrip("/")

    async def check(self, handle: str) -> LiveStatus:
        try:
            slug = clean_handle("kick", handle)
        except ValueError as exc:
            return _failed("kick", handle, str(exc))
        # Kick slugs use dashes where usernames have underscores.
        candidates = [slug] + ([slug.replace("_", "-")] if "_" in slug else [])
        headers = {"User-Agent": BROWSER_USER_AGENT, "Accept": "application/json"}
        status = 0
        for candidate in candidates:
            try:
                status, body = await self._fetch(f"{self._base_url}/api/v2/channels/{quote(candidate)}", headers)
            except Exception as exc:
                logger.warning("Kick live lookup failed for %s", candidate, exc_info=True)
                return _failed("kick", slug, f"lookup failed: {type(exc).__name__}")
            if status == 404:
                continue
            if status != 200:
                # Typically a Cloudflare challenge (403) rather than a real answer.
                return _failed("kick", slug, f"Kick answered HTTP {status}")
            try:
                payload = loads(body)
            except ValueError:
                return _failed("kick", slug, "Kick returned a non-JSON page")
            if not isinstance(payload, dict):
                return _failed("kick", slug, "Kick returned an unexpected response")
            return kick_status_from_json(payload, candidate)
        return LiveStatus(platform="kick", handle=slug, url=f"https://kick.com/{slug}")

    async def search(self, query: str) -> list[LiveStatus]:
        # Kick has no public channel search; the agent must guess the slug and check it.
        return []


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

_YT_CANONICAL_RE = re.compile(r'<link rel="canonical" href="([^"]+)"')
_YT_TITLE_RE = re.compile(r"<title>([^<]*)</title>")
_YT_OWNER_RE = re.compile(r'"ownerChannelName":"((?:[^"\\]|\\.)*)"')
_YT_VIEWERS_RE = re.compile(r'"viewCount":\{"runs":\[\{"text":"([\d.,\s]+)"')


def _youtube_channel_url(handle: str) -> str:
    if _YOUTUBE_CHANNEL_ID_RE.match(handle):
        return f"https://www.youtube.com/channel/{handle}"
    return f"https://www.youtube.com/@{handle}"


def _unescape_json_string(value: str) -> str:
    try:
        return str(loads(f'"{value}"'))
    except ValueError:
        return value


def youtube_status_from_html(html_text: str, handle: str) -> LiveStatus:
    """Read the channel ``/live`` page: it is the watch page of the live video when the
    channel is live, and the plain channel page otherwise."""
    canonical = _YT_CANONICAL_RE.search(html_text)
    canonical_url = html.unescape(canonical.group(1)) if canonical else ""
    is_watch_page = "/watch?v=" in canonical_url
    is_live = is_watch_page and '"isLiveNow":true' in html_text
    title_match = _YT_TITLE_RE.search(html_text)
    page_title = html.unescape(title_match.group(1)) if title_match else ""
    page_title = page_title.removesuffix(" - YouTube").strip()
    owner = _YT_OWNER_RE.search(html_text)
    display_name = _unescape_json_string(owner.group(1)) if owner else ("" if is_watch_page else page_title)
    viewers = None
    if is_live:
        viewers_match = _YT_VIEWERS_RE.search(html_text)
        viewers = _int_or_none(viewers_match.group(1)) if viewers_match else None
    return LiveStatus(
        platform="youtube",
        handle=handle,
        display_name=display_name or handle,
        found=True,
        is_live=is_live,
        title=page_title if is_live else "",
        viewers=viewers,
        url=canonical_url if is_live else _youtube_channel_url(handle),
    )


def youtube_search_from_json(payload: dict[str, Any], limit: int = MAX_SEARCH_RESULTS) -> list[LiveStatus]:
    """Channels from a Data API ``search.list?type=channel`` response.

    ``handle`` is the channel id (search results carry no @handle); ``check`` accepts it.
    """
    results: list[LiveStatus] = []
    for item in (payload or {}).get("items") or []:
        if not isinstance(item, dict):
            continue
        snippet = item.get("snippet") or {}
        channel_id = str((item.get("id") or {}).get("channelId") or snippet.get("channelId") or "")
        if not _YOUTUBE_CHANNEL_ID_RE.match(channel_id):
            continue
        results.append(
            LiveStatus(
                platform="youtube",
                handle=channel_id,
                display_name=str(snippet.get("channelTitle") or snippet.get("title") or channel_id),
                found=True,
                is_live=snippet.get("liveBroadcastContent") == "live",
                url=f"https://www.youtube.com/channel/{channel_id}",
            )
        )
        if len(results) >= limit:
            break
    return results


class YouTubeLiveStatusSource:
    platform = "youtube"

    def __init__(self, api_key: str = "", fetch: HttpGet | None = None) -> None:
        self._api_key = api_key
        self._fetch = fetch or http_get

    async def check(self, handle: str) -> LiveStatus:
        try:
            cleaned = clean_handle("youtube", handle)
        except ValueError as exc:
            return _failed("youtube", handle, str(exc))
        headers = {
            "User-Agent": BROWSER_USER_AGENT,
            "Accept-Language": "en-US,en",
            # Skips the EU cookie-consent interstitial.
            "Cookie": "SOCS=CAI; CONSENT=YES+1",
        }
        try:
            status, body = await self._fetch(f"{_youtube_channel_url(cleaned)}/live", headers)
        except Exception as exc:
            logger.warning("YouTube live lookup failed for %s", cleaned, exc_info=True)
            return _failed("youtube", cleaned, f"lookup failed: {type(exc).__name__}")
        if status == 404:
            return LiveStatus(platform="youtube", handle=cleaned, url=_youtube_channel_url(cleaned))
        if status != 200:
            return _failed("youtube", cleaned, f"YouTube answered HTTP {status}")
        if not _YT_CANONICAL_RE.search(body):
            return _failed("youtube", cleaned, "YouTube returned an unexpected page (consent or bot check)")
        return youtube_status_from_html(body, cleaned)

    async def search(self, query: str) -> list[LiveStatus]:
        text = (query or "").strip()[:100]
        if not text or not self._api_key:
            return []
        params = urlencode(
            {"part": "snippet", "type": "channel", "q": text, "maxResults": MAX_SEARCH_RESULTS, "key": self._api_key}
        )
        try:
            status, body = await self._fetch(f"https://www.googleapis.com/youtube/v3/search?{params}", {})
            if status != 200:
                return [_failed("youtube", text, f"YouTube search answered HTTP {status}")]
            payload = loads(body)
        except Exception as exc:
            # Never log the exception text: the request URL carries the API key.
            logger.warning("YouTube channel search failed: %s", type(exc).__name__)
            return [_failed("youtube", text, f"search failed: {type(exc).__name__}")]
        return youtube_search_from_json(payload if isinstance(payload, dict) else {})
