from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api import routes
from app.ingestion.media_tools import ToolFailure
from app.models.ocr import OcrPreview, OcrRegion
from app.models.ocr_capture import (
    CaptureSearchRequest,
    CreateOcrCaptureRequest,
    MatchGate,
    OcrCapture,
    OcrCaptureAnalysis,
    OcrCaptureDetail,
    OcrCapturePreview,
    OcrCapturePreviewRequest,
)
from app.services.ocr_capture import CaptureBusyError, CaptureLimitError, CaptureTooLongError

REGION = OcrRegion(x=0.0, y=0.5, w=0.3, h=0.3)


def _capture(capture_id: str = "c1") -> OcrCapture:
    return OcrCapture(
        capture_id=capture_id,
        channel_login="metaphor",
        region=REGION,
        minutes=5,
        started_at=datetime(2026, 12, 24, 19, 20, 28, tzinfo=UTC),
    )


class FakeCaptures:
    def __init__(self) -> None:
        self.captures: dict[str, OcrCapture] = {"c1": _capture()}
        self.failure: Exception | None = None
        self.calls: list[tuple] = []

    def _maybe_fail(self) -> None:
        if self.failure:
            raise self.failure

    def list(self):
        return list(self.captures.values())

    def get(self, capture_id):
        return self.captures.get(capture_id)

    def create(self, request, channel_login):
        self._maybe_fail()
        self.calls.append(("create", request, channel_login))
        return _capture("new")

    async def preview(self, platform, channel_login, region, gate):
        self._maybe_fail()
        return OcrCapturePreview(region=OcrPreview(text="a", confidence=0.9, lines=["a"]), gate_checked=gate is not None)

    async def detail(self, capture_id, limit):
        self.calls.append(("detail", capture_id, limit))
        return OcrCaptureDetail(capture=self.captures[capture_id])

    async def analysis(self, capture_id):
        return OcrCaptureAnalysis(sample_count=7)

    async def frame(self, capture_id):
        self._maybe_fail()
        return None

    async def log_text(self, capture_id):
        return "19:20:29 #1 ocr=0.05s conf=0.00 | \n"

    async def stop_capture(self, capture_id):
        self.calls.append(("stop", capture_id))
        return self.captures[capture_id]

    def start_search(self, capture_id, request):
        self._maybe_fail()
        self.calls.append(("search", capture_id, request))
        return self.captures[capture_id]

    def start_agent(self, capture_id):
        self._maybe_fail()
        self.calls.append(("agent", capture_id))
        return self.captures[capture_id]

    async def delete(self, capture_id):
        self.calls.append(("delete", capture_id))


def _parse_ok(value: str) -> str:
    return value.lower()


def _parse_bad(value: str) -> str:
    raise ValueError("bad channel")


def test_capture_manager_dependency_answers_503_when_not_started() -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(ocr_captures=None)))
    with pytest.raises(HTTPException) as exc:
        routes.get_ocr_capture_manager(request)
    assert exc.value.status_code == 503


def test_capture_mutations_are_gated_by_feature_flag_and_api_key() -> None:
    by_route = {(route.path, method): route for route in routes.router.routes for method in getattr(route, "methods", ())}
    for key in [
        ("/api/ocr/captures", "POST"),
        ("/api/ocr/captures/preview", "POST"),
        ("/api/ocr/captures/{capture_id}/search", "POST"),
        ("/api/ocr/captures/{capture_id}/agent", "POST"),
    ]:
        dependencies = [dependency.dependency for dependency in by_route[key].dependencies]
        assert routes.require_api_key in dependencies, key
        assert routes._OCR_FEATURE in dependencies, key
    # Stopping and deleting stay possible while the feature is off; reads are open.
    for key in [("/api/ocr/captures/{capture_id}/stop", "POST"), ("/api/ocr/captures/{capture_id}", "DELETE")]:
        dependencies = [dependency.dependency for dependency in by_route[key].dependencies]
        assert dependencies == [routes.require_api_key], key
    for key in [
        ("/api/ocr/captures", "GET"),
        ("/api/ocr/captures/{capture_id}", "GET"),
        ("/api/ocr/captures/{capture_id}/analysis", "GET"),
        ("/api/ocr/captures/{capture_id}/frame", "GET"),
        ("/api/ocr/captures/{capture_id}/log", "GET"),
    ]:
        assert by_route[key].dependencies == [], key


@pytest.mark.anyio
async def test_create_capture_and_its_errors() -> None:
    manager = FakeCaptures()
    payload = CreateOcrCaptureRequest(channel="Metaphor", region=REGION, gate=MatchGate())
    created = await routes.create_ocr_capture(payload=payload, manager=manager, parse_channel=_parse_ok)
    assert created.capture_id == "new"
    assert manager.calls == [("create", payload, "metaphor")]

    with pytest.raises(HTTPException) as exc:
        await routes.create_ocr_capture(payload=payload, manager=manager, parse_channel=_parse_bad)
    assert exc.value.status_code == 400

    manager.failure = CaptureTooLongError("Captures are limited to 10 minutes")
    with pytest.raises(HTTPException) as exc:
        await routes.create_ocr_capture(payload=payload, manager=manager, parse_channel=_parse_ok)
    assert (exc.value.status_code, exc.value.detail) == (400, "Captures are limited to 10 minutes")

    manager.failure = CaptureLimitError("Too many captures are running")
    with pytest.raises(HTTPException) as exc:
        await routes.create_ocr_capture(payload=payload, manager=manager, parse_channel=_parse_ok)
    assert exc.value.status_code == 429


@pytest.mark.anyio
async def test_preview_and_tool_failure() -> None:
    manager = FakeCaptures()
    payload = OcrCapturePreviewRequest(channel="Metaphor", region=REGION, gate=MatchGate())
    preview = await routes.ocr_capture_preview(payload=payload, manager=manager, parse_channel=_parse_ok)
    assert preview.gate_checked and preview.region.lines == ["a"]

    manager.failure = ToolFailure("Could not resolve the live stream: No playable streams found")
    with pytest.raises(HTTPException) as exc:
        await routes.ocr_capture_preview(payload=payload, manager=manager, parse_channel=_parse_ok)
    assert exc.value.status_code == 502


@pytest.mark.anyio
async def test_reads_and_log_download() -> None:
    manager = FakeCaptures()
    assert [capture.capture_id for capture in await routes.ocr_captures(limit=50, manager=manager)] == ["c1"]
    detail = await routes.ocr_capture(capture_id="c1", log_limit=20, manager=manager)
    assert detail.capture.capture_id == "c1"
    assert manager.calls == [("detail", "c1", 20)]
    assert (await routes.ocr_capture_analysis(capture_id="c1", manager=manager)).sample_count == 7

    assert await routes.ocr_capture_frame(capture_id="c1", manager=manager) is None
    with pytest.raises(HTTPException) as exc:
        await routes.ocr_capture_frame(capture_id="nope", manager=manager)
    assert exc.value.status_code == 404

    response = await routes.ocr_capture_log(capture_id="c1", manager=manager)
    assert response.media_type.startswith("text/plain")
    started = manager.captures["c1"].started_at.astimezone()
    assert response.headers["content-disposition"] == f'attachment; filename="metaphor_{started:%Y%m%d_%H%M%S}.txt"'
    assert response.body.startswith(b"19:20:29 #1")

    for call in (
        routes.ocr_capture(capture_id="nope", log_limit=20, manager=manager),
        routes.ocr_capture_analysis(capture_id="nope", manager=manager),
        routes.ocr_capture_log(capture_id="nope", manager=manager),
    ):
        with pytest.raises(HTTPException) as exc:
            await call
        assert exc.value.status_code == 404


@pytest.mark.anyio
async def test_stop_search_agent_and_delete() -> None:
    manager = FakeCaptures()
    await routes.stop_ocr_capture(capture_id="c1", manager=manager)
    search = CaptureSearchRequest(only_same_line=False, max_names=5)
    await routes.search_ocr_capture(capture_id="c1", payload=search, manager=manager)
    await routes.run_ocr_capture_agent(capture_id="c1", manager=manager)
    response = await routes.delete_ocr_capture(capture_id="c1", manager=manager)
    assert response.status_code == 204
    assert manager.calls == [("stop", "c1"), ("search", "c1", search), ("agent", "c1"), ("delete", "c1")]

    manager.failure = CaptureBusyError("A search is already running for this capture")
    with pytest.raises(HTTPException) as exc:
        await routes.search_ocr_capture(capture_id="c1", payload=search, manager=manager)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        await routes.run_ocr_capture_agent(capture_id="c1", manager=manager)
    assert exc.value.status_code == 409

    with pytest.raises(HTTPException) as exc:
        await routes.stop_ocr_capture(capture_id="nope", manager=manager)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await routes.delete_ocr_capture(capture_id="nope", manager=manager)
    assert exc.value.status_code == 404
