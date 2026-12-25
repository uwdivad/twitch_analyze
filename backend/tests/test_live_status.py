from contextlib import asynccontextmanager

import pytest

from app.core.json import dumps
from app.ingestion.live_status import (
    KickLiveStatusSource,
    TwitchLiveStatusSource,
    YouTubeLiveStatusSource,
    clean_handle,
    kick_status_from_json,
    twitch_search_from_gql,
    twitch_status_from_gql,
    youtube_search_from_json,
    youtube_status_from_html,
)

# ---------------------------------------------------------------------------
# Handles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("platform", "value", "expected"),
    [
        ("twitch", "  @Shroud ", "shroud"),
        ("twitch", "https://www.twitch.tv/xQc", "xqc"),
        ("kick", "kick.com/Adin-Ross", "adin-ross"),
        ("youtube", "@LofiGirl", "LofiGirl"),
        ("youtube", "https://www.youtube.com/@LofiGirl/live", "LofiGirl"),
        ("youtube", "https://www.youtube.com/channel/UCX6OQ3DkcsbYNE6H8uQQuVA", "UCX6OQ3DkcsbYNE6H8uQQuVA"),
    ],
)
def test_clean_handle_accepts_names_and_urls(platform: str, value: str, expected: str) -> None:
    assert clean_handle(platform, value) == expected


@pytest.mark.parametrize(
    ("platform", "value"),
    [
        ("twitch", ""),
        ("twitch", "has space"),
        ("twitch", "https://evil.example/shroud"),
        ("twitch", "a" * 26),
        ("kick", "../../api/admin"),
        ("kick", "name?x=1"),
        ("youtube", "ab"),
        ("youtube", "name&key=1"),
        ("facebook", "someone"),
    ],
)
def test_clean_handle_rejects_bad_input(platform: str, value: str) -> None:
    with pytest.raises(ValueError):
        clean_handle(platform, value)


# ---------------------------------------------------------------------------
# Twitch
# ---------------------------------------------------------------------------

LIVE_USER = {
    "id": "1",
    "login": "kaicenat",
    "displayName": "KaiCenat",
    "stream": {"id": "9", "title": "hello", "viewersCount": 23652, "game": {"name": "Just Chatting"}},
}


def test_twitch_status_from_gql_live_offline_and_missing() -> None:
    live = twitch_status_from_gql({"data": {"user": LIVE_USER}}, "kaicenat")
    assert (live.found, live.is_live, live.viewers, live.category) == (True, True, 23652, "Just Chatting")
    assert live.display_name == "KaiCenat"
    assert live.url == "https://www.twitch.tv/kaicenat"

    offline = twitch_status_from_gql({"data": {"user": {**LIVE_USER, "stream": None}}}, "kaicenat")
    assert (offline.found, offline.is_live, offline.viewers, offline.title) == (True, False, None, "")

    missing = twitch_status_from_gql({"data": {"user": None}}, "nobody")
    assert (missing.found, missing.is_live, missing.handle) == (False, False, "nobody")
    assert twitch_status_from_gql({}, "nobody").found is False


def test_twitch_search_from_gql_limits_and_skips_bad_edges() -> None:
    payload = {
        "data": {
            "searchFor": {
                "channels": {
                    "edges": [
                        {"item": {"login": "shroud", "displayName": "shroud", "stream": None}},
                        {"item": None},
                        {"item": {"login": "shrood", "displayName": "shrood", "stream": {"title": "24/7", "viewersCount": 64}}},
                        {"item": {"login": "third"}},
                    ]
                }
            }
        }
    }
    results = twitch_search_from_gql(payload, limit=2)
    assert [(result.handle, result.is_live) for result in results] == [("shroud", False), ("shrood", True)]
    assert twitch_search_from_gql({"data": {"searchFor": None}}) == []


class FakeGql:
    def __init__(self, payload=None, error: Exception | None = None) -> None:
        self.payload = payload
        self.error = error
        self.queries: list[dict] = []

    def factory(self):
        @asynccontextmanager
        async def manager():
            yield self

        return manager()

    async def query(self, query: str, variables: dict) -> dict:
        self.queries.append(variables)
        if self.error:
            raise self.error
        return self.payload


@pytest.mark.anyio
async def test_twitch_source_checks_validates_and_never_raises() -> None:
    gql = FakeGql({"data": {"user": LIVE_USER}})
    source = TwitchLiveStatusSource(gql.factory)

    assert (await source.check("@KaiCenat")).is_live is True
    assert gql.queries == [{"login": "kaicenat"}]

    invalid = await source.check("not a login!")
    assert invalid.error and not invalid.found
    assert len(gql.queries) == 1  # never sent

    failing = TwitchLiveStatusSource(FakeGql(error=RuntimeError("secret detail")).factory)
    failed = await failing.check("shroud")
    assert failed.error == "lookup failed: RuntimeError"
    assert (await failing.search("shroud"))[0].error == "search failed: RuntimeError"
    assert await failing.search("   ") == []


# ---------------------------------------------------------------------------
# Kick
# ---------------------------------------------------------------------------

KICK_LIVE = {
    "slug": "xqc",
    "user": {"username": "xQc"},
    "livestream": {
        "is_live": True,
        "session_title": "LIVE",
        "viewer_count": 10616,
        "categories": [{"name": "Just Chatting"}],
    },
}


def test_kick_status_from_json() -> None:
    live = kick_status_from_json(KICK_LIVE, "xqc")
    assert (live.found, live.is_live, live.viewers, live.category, live.display_name) == (
        True,
        True,
        10616,
        "Just Chatting",
        "xQc",
    )
    offline = kick_status_from_json({"slug": "adinross", "user": {"username": "AdinRoss"}, "livestream": None}, "adinross")
    assert (offline.found, offline.is_live, offline.viewers) == (True, False, None)
    assert offline.url == "https://kick.com/adinross"


class FakeHttp:
    def __init__(self, responses: dict[str, tuple[int, str]]) -> None:
        self.responses = responses
        self.urls: list[str] = []

    async def __call__(self, url: str, headers: dict[str, str]) -> tuple[int, str]:
        self.urls.append(url)
        for fragment, response in self.responses.items():
            if fragment in url:
                return response
        return 404, ""


@pytest.mark.anyio
async def test_kick_source_handles_live_missing_blocked_and_underscores() -> None:
    http = FakeHttp({"/channels/xqc": (200, dumps(KICK_LIVE))})
    source = KickLiveStatusSource(fetch=http)
    assert (await source.check("xQc")).is_live is True

    missing = await source.check("nobody_here")
    assert (missing.found, missing.error) == (False, "")
    # Underscore names are retried with the dashed slug.
    assert http.urls[-2:] == [
        "https://kick.com/api/v2/channels/nobody_here",
        "https://kick.com/api/v2/channels/nobody-here",
    ]

    blocked = await KickLiveStatusSource(fetch=FakeHttp({"/channels/": (403, "<html>challenge</html>")})).check("xqc")
    assert blocked.error == "Kick answered HTTP 403"
    not_json = await KickLiveStatusSource(fetch=FakeHttp({"/channels/": (200, "<html>")})).check("xqc")
    assert "non-JSON" in not_json.error

    async def boom(url: str, headers: dict[str, str]) -> tuple[int, str]:
        raise TimeoutError

    assert (await KickLiveStatusSource(fetch=boom).check("xqc")).error == "lookup failed: TimeoutError"
    assert (await source.check("bad/../slug")).error
    assert await source.search("anything") == []


# ---------------------------------------------------------------------------
# YouTube
# ---------------------------------------------------------------------------

YT_LIVE_PAGE = (
    "<html><head><title>christmas lofi radio &amp; chill - YouTube</title>"
    '<link rel="canonical" href="https://www.youtube.com/watch?v=4t4AQ15yj1M"></head><body>'
    '<script>{"ownerChannelName":"Lofi Girl","isLiveNow":true,'
    '"viewCount":{"runs":[{"text":"7,979"},{"text":" watching now"}]}}</script></body></html>'
)
YT_CHANNEL_PAGE = (
    "<html><head><title>MrBeast - YouTube</title>"
    '<link rel="canonical" href="https://www.youtube.com/channel/UCX6OQ3DkcsbYNE6H8uQQuVA"></head></html>'
)
YT_UPCOMING_PAGE = (
    "<html><head><title>Premiere soon - YouTube</title>"
    '<link rel="canonical" href="https://www.youtube.com/watch?v=abc"></head>'
    '<body>{"isUpcoming":true,"ownerChannelName":"Someone"}</body></html>'
)


def test_youtube_status_from_html() -> None:
    live = youtube_status_from_html(YT_LIVE_PAGE, "LofiGirl")
    assert (live.found, live.is_live, live.viewers) == (True, True, 7979)
    assert live.title == "christmas lofi radio & chill"
    assert live.display_name == "Lofi Girl"
    assert live.url == "https://www.youtube.com/watch?v=4t4AQ15yj1M"

    offline = youtube_status_from_html(YT_CHANNEL_PAGE, "MrBeast")
    assert (offline.found, offline.is_live, offline.display_name) == (True, False, "MrBeast")
    assert offline.url == "https://www.youtube.com/@MrBeast"

    # A scheduled stream's watch page is not "live now".
    assert youtube_status_from_html(YT_UPCOMING_PAGE, "Someone").is_live is False


@pytest.mark.anyio
async def test_youtube_source_check_paths() -> None:
    http = FakeHttp(
        {
            "/@LofiGirl/live": (200, YT_LIVE_PAGE),
            "/channel/UCX6OQ3DkcsbYNE6H8uQQuVA/live": (200, YT_CHANNEL_PAGE),
            "/@consent/live": (200, "<html>Before you continue</html>"),
            "/@limited/live": (429, ""),
        }
    )
    source = YouTubeLiveStatusSource(fetch=http)

    assert (await source.check("@LofiGirl")).is_live is True
    assert (await source.check("UCX6OQ3DkcsbYNE6H8uQQuVA")).is_live is False
    assert (await source.check("nobody123")).found is False
    assert "unexpected page" in (await source.check("consent")).error
    assert (await source.check("limited")).error == "YouTube answered HTTP 429"
    assert (await source.check("x")).error  # too short to be a handle


@pytest.mark.anyio
async def test_youtube_search_needs_api_key_and_parses_results() -> None:
    payload = {
        "items": [
            {
                "id": {"channelId": "UCX6OQ3DkcsbYNE6H8uQQuVA"},
                "snippet": {"channelTitle": "MrBeast", "liveBroadcastContent": "none"},
            },
            {"id": {"channelId": "not-an-id"}, "snippet": {}},
            {
                "id": {"channelId": "UCSJ4gkVC6NrvII8umztf0Ow"},
                "snippet": {"channelTitle": "Lofi Girl", "liveBroadcastContent": "live"},
            },
        ]
    }
    assert [(item.handle, item.is_live) for item in youtube_search_from_json(payload)] == [
        ("UCX6OQ3DkcsbYNE6H8uQQuVA", False),
        ("UCSJ4gkVC6NrvII8umztf0Ow", True),
    ]

    http = FakeHttp({"googleapis.com": (200, dumps(payload))})
    assert await YouTubeLiveStatusSource(fetch=http).search("mrbeast") == []
    assert http.urls == []  # no key, no request

    keyed = YouTubeLiveStatusSource(api_key="KEY", fetch=http)
    assert len(await keyed.search("mr beast")) == 2
    assert "q=mr+beast" in http.urls[0] and "key=KEY" in http.urls[0]

    denied = YouTubeLiveStatusSource(api_key="KEY", fetch=FakeHttp({"googleapis.com": (403, "quota")}))
    assert (await denied.search("x"))[0].error == "YouTube search answered HTTP 403"
