from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import routes
from app.core.config import Settings
from app.ingestion.media_tools import ToolFailure
from app.models.ocr import (
    CreateOcrWatchRequest,
    OcrPreviewRequest,
    OcrReading,
    OcrRegion,
    OcrSnapshotRequest,
    OcrWatch,
    OcrWatchState,
    UpdateOcrWatchRequest,
)
from app.services.ocr_engine import OcrResult
from app.services.ocr_watch import WatchLimitError

REGION = OcrRegion(x=0.1, y=0.1, w=0.5, h=0.2)


def _state(watch_id: str = "w1", **watch) -> OcrWatchState:
    return OcrWatchState(watch=OcrWatch(watch_id=watch_id, channel_login="example", region=REGION, **watch))


def _reading(reading_id: str, minute: int, status: str = "completed") -> OcrReading:
    captured = datetime(2026, 12, 22, 10, minute, tzinfo=UTC)
    return OcrReading(
        reading_id=reading_id,
        watch_id="w1",
        platform="twitch",
        channel_login="example",
        session_id="example:2026-12-22",
        captured_at=captured,
        text=reading_id,
        region=REGION,
        agent_status=status,
        updated_at=captured,
    )


class FakeManager:
    def __init__(self) -> None:
        self.states: dict[str, OcrWatchState] = {}
        self.created: list[dict] = []
        self.updated: list[tuple[str, dict]] = []
        self.deleted: list[str] = []
        self.recent_readings: list[OcrReading] = []
        self.failure: Exception | None = None

    def list(self):
        return list(self.states.values())

    def get(self, watch_id):
        return self.states.get(watch_id)

    def create(self, **kwargs):
        if self.failure:
            raise self.failure
        self.created.append(kwargs)
        state = _state("new", interval_seconds=kwargs["interval_seconds"], hint=kwargs["hint"])
        self.states["new"] = state
        return state

    async def update(self, watch_id, changes):
        self.updated.append((watch_id, changes))
        return self.states[watch_id]

    async def delete(self, watch_id):
        self.deleted.append(watch_id)

    def recent(self, watch_id=None, limit=50):
        return self.recent_readings[:limit]

    async def snapshot(self, platform, channel_login):
        if self.failure:
            raise self.failure
        return b"\xff\xd8jpeg"

    async def preview(self, platform, channel_login, region):
        if self.failure:
            raise self.failure
        return OcrResult(text="shroud", confidence=0.9, lines=["shroud"])


def _parse_ok(value: str) -> str:
    return value.lower()


def _parse_bad(value: str) -> str:
    raise ValueError("bad channel")


def test_get_ocr_manager_answers_503_when_not_started() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ocr=None)))
    with pytest.raises(HTTPException) as exc:
        routes.get_ocr_manager(request)
    assert exc.value.status_code == 503
    manager = FakeManager()
    assert routes.get_ocr_manager(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ocr=manager)))) is manager


def test_ocr_mutations_are_gated_by_feature_flag_and_api_key() -> None:
    by_route = {(route.path, method): route for route in routes.router.routes for method in getattr(route, "methods", ())}
    guarded = [
        ("/api/ocr/snapshot", "POST"),
        ("/api/ocr/preview", "POST"),
        ("/api/ocr/watches", "POST"),
        ("/api/ocr/watches/{watch_id}", "PATCH"),
    ]
    for key in guarded:
        dependencies = [dependency.dependency for dependency in by_route[key].dependencies]
        assert routes.require_api_key in dependencies, key
        assert routes._OCR_FEATURE in dependencies, key
    delete = [dependency.dependency for dependency in by_route[("/api/ocr/watches/{watch_id}", "DELETE")].dependencies]
    assert routes.require_api_key in delete
    # Reads stay available so stored readings remain viewable while the feature is off.
    assert by_route[("/api/ocr/readings", "GET")].dependencies == []

    with pytest.raises(HTTPException) as exc:
        routes._OCR_FEATURE(settings=Settings(_env_file=None, enable_ocr=False))
    assert exc.value.status_code == 403


@pytest.mark.anyio
async def test_snapshot_and_preview() -> None:
    manager = FakeManager()
    response = await routes.ocr_snapshot(
        payload=OcrSnapshotRequest(channel="Example"), manager=manager, parse_channel=_parse_ok
    )
    assert response.media_type == "image/jpeg"
    assert response.body == b"\xff\xd8jpeg"

    preview = await routes.ocr_preview(
        payload=OcrPreviewRequest(channel="Example", region=REGION), manager=manager, parse_channel=_parse_ok
    )
    assert (preview.text, preview.confidence, preview.lines) == ("shroud", 0.9, ["shroud"])

    with pytest.raises(HTTPException) as exc:
        await routes.ocr_snapshot(payload=OcrSnapshotRequest(channel="bad one"), manager=manager, parse_channel=_parse_bad)
    assert exc.value.status_code == 400

    manager.failure = ToolFailure("Could not resolve the live stream: No playable streams found")
    with pytest.raises(HTTPException) as exc:
        await routes.ocr_preview(
            payload=OcrPreviewRequest(channel="Example", region=REGION), manager=manager, parse_channel=_parse_ok
        )
    assert exc.value.status_code == 502
    assert "No playable streams" in exc.value.detail


@pytest.mark.anyio
async def test_create_watch_uses_default_interval_and_enforces_limit() -> None:
    manager = FakeManager()
    settings = Settings(_env_file=None, ocr_default_interval_seconds=15)

    state = await routes.create_ocr_watch(
        payload=CreateOcrWatchRequest(channel="Example", region=REGION, hint="  opponent  "),
        settings=settings,
        manager=manager,
        parse_channel=_parse_ok,
    )
    assert state.watch.interval_seconds == 15
    assert manager.created[0] == {
        "platform": "twitch",
        "channel_login": "example",
        "region": REGION,
        "interval_seconds": 15,
        "hint": "opponent",
    }

    await routes.create_ocr_watch(
        payload=CreateOcrWatchRequest(channel="Example", region=REGION, interval_seconds=3),
        settings=settings,
        manager=manager,
        parse_channel=_parse_ok,
    )
    assert manager.created[1]["interval_seconds"] == 3

    manager.failure = WatchLimitError("Too many OCR watches")
    with pytest.raises(HTTPException) as exc:
        await routes.create_ocr_watch(
            payload=CreateOcrWatchRequest(channel="Example", region=REGION),
            settings=settings,
            manager=manager,
            parse_channel=_parse_ok,
        )
    assert exc.value.status_code == 429


@pytest.mark.anyio
async def test_update_and_delete_watch() -> None:
    manager = FakeManager()
    manager.states["w1"] = _state("w1")

    await routes.update_ocr_watch(
        watch_id="w1", payload=UpdateOcrWatchRequest(enabled=False, hint=" new "), manager=manager
    )
    assert manager.updated == [("w1", {"hint": "new", "enabled": False})]

    with pytest.raises(HTTPException) as exc:
        await routes.update_ocr_watch(watch_id="nope", payload=UpdateOcrWatchRequest(enabled=True), manager=manager)
    assert exc.value.status_code == 404

    response = await routes.delete_ocr_watch(watch_id="w1", manager=manager)
    assert response.status_code == 204
    assert manager.deleted == ["w1"]
    with pytest.raises(HTTPException) as exc:
        await routes.delete_ocr_watch(watch_id="nope", manager=manager)
    assert exc.value.status_code == 404


class FakeClickHouse:
    def __init__(self, rows=None, fail: bool = False) -> None:
        self.rows = rows or []
        self.fail = fail

    async def ocr_readings(self, watch_id, limit):
        if self.fail:
            raise RuntimeError("clickhouse down")
        return self.rows


@pytest.mark.anyio
async def test_readings_merge_stored_with_recent_and_fail_soft() -> None:
    manager = FakeManager()
    manager.recent_readings = [_reading("b", 2), _reading("c", 3, "pending")]

    merged = await routes.ocr_readings(
        watch_id="w1", limit=50, manager=manager, clickhouse=FakeClickHouse([_reading("a", 1), _reading("b", 2)])
    )
    assert [reading.reading_id for reading in merged] == ["c", "b", "a"]

    fallback = await routes.ocr_readings(watch_id=None, limit=50, manager=manager, clickhouse=FakeClickHouse(fail=True))
    assert [reading.reading_id for reading in fallback] == ["c", "b"]
