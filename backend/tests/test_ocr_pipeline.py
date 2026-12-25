"""Frame grab commands, OCR line grouping, the Kafka consumer and ClickHouse rows."""

import asyncio
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.json import dumps, loads
from app.ingestion import frame_grab
from app.ingestion.frame_grab import build_frame_command, crop_filter, grab_frame, live_page_url, resolve_live_url
from app.ingestion.media_tools import ToolFailure
from app.models.ocr import LiveStatus, OcrReading, OcrRegion
from app.services.ocr_engine import _fragments, group_lines, normalize_text
from app.storage.clickhouse import OCR_READING_COLUMNS, ClickHouseRepository
from app.workers import ocr_consumer
from app.workers.ocr_consumer import OcrConsumerWorker, ocr_reading_from_record

REGION = OcrRegion(x=0.25, y=0.5, w=0.5, h=0.125)


# ---------------------------------------------------------------------------
# Region + frame grab
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"x": 0.8, "y": 0.1, "w": 0.3, "h": 0.1},  # past the right edge
        {"x": 0.1, "y": 0.95, "w": 0.2, "h": 0.1},  # past the bottom
        {"x": 0.1, "y": 0.1, "w": 0.001, "h": 0.1},  # too small
        {"x": -0.1, "y": 0.1, "w": 0.2, "h": 0.1},
        {"x": 0.1, "y": 0.1, "w": 0.0, "h": 0.1},
    ],
)
def test_region_must_be_inside_the_frame(values: dict) -> None:
    with pytest.raises(ValueError):
        OcrRegion(**values)


def test_frame_command_crops_region_or_returns_full_jpeg() -> None:
    assert crop_filter(REGION) == "crop=iw*0.50000:ih*0.12500:iw*0.25000:ih*0.50000"

    cropped = build_frame_command("https://cdn.example/live.m3u8", REGION)
    assert cropped[0] == "ffmpeg"
    assert cropped[cropped.index("-i") + 1] == "https://cdn.example/live.m3u8"
    assert cropped[cropped.index("-live_start_index") + 1] == "-1"
    assert cropped.index("-live_start_index") < cropped.index("-i")
    assert cropped[cropped.index("-vf") + 1] == crop_filter(REGION)
    assert cropped[cropped.index("-frames:v") + 1] == "1"
    assert cropped[cropped.index("-c:v") + 1] == "png"
    assert cropped[-3:] == ["-f", "image2pipe", "pipe:1"]

    full = build_frame_command("https://cdn.example/live.m3u8", None)
    assert "-vf" not in full
    assert full[full.index("-c:v") + 1] == "mjpeg"


def test_live_page_url() -> None:
    assert live_page_url("twitch", "xqc") == "https://twitch.tv/xqc"
    with pytest.raises(ToolFailure):
        live_page_url("kick", "xqc")


def _python_command(code: str) -> list[str]:
    return [sys.executable, "-c", code]


@pytest.mark.anyio
async def test_grab_frame_returns_stdout_bytes_and_surfaces_errors(monkeypatch) -> None:
    ok = "import sys; sys.stdout.buffer.write(b'\\x89PNG-bytes')"
    monkeypatch.setattr(frame_grab, "build_frame_command", lambda url, region: _python_command(ok))
    assert await grab_frame("https://cdn.example/live.m3u8", REGION, 30) == b"\x89PNG-bytes"

    bad = "import sys; print('HTTP error 403 Forbidden', file=sys.stderr); sys.exit(1)"
    monkeypatch.setattr(frame_grab, "build_frame_command", lambda url, region: _python_command(bad))
    with pytest.raises(ToolFailure) as exc:
        await grab_frame("https://cdn.example/live.m3u8", REGION, 30)
    assert str(exc.value) == "Could not grab a frame: HTTP error 403 Forbidden"

    empty = "pass"
    monkeypatch.setattr(frame_grab, "build_frame_command", lambda url, region: _python_command(empty))
    with pytest.raises(ToolFailure, match="Could not grab a frame"):
        await grab_frame("https://cdn.example/live.m3u8", REGION, 30)


@pytest.mark.anyio
async def test_resolve_live_url_reports_offline_channels(monkeypatch) -> None:
    ok = "print('https://cdn.example/live.m3u8')"
    monkeypatch.setattr(frame_grab, "build_live_url_command", lambda url, quality: _python_command(ok))
    assert await resolve_live_url("https://twitch.tv/xqc", "best", 30) == "https://cdn.example/live.m3u8"

    offline = "import sys; print('error: No playable streams found on this URL: https://twitch.tv/xqc'); sys.exit(1)"
    monkeypatch.setattr(frame_grab, "build_live_url_command", lambda url, quality: _python_command(offline))
    with pytest.raises(ToolFailure, match="Could not resolve the live stream: error: No playable streams found"):
        await resolve_live_url("https://twitch.tv/xqc", "best", 30)


# ---------------------------------------------------------------------------
# OCR text assembly
# ---------------------------------------------------------------------------


def test_group_lines_orders_words_left_to_right_within_rows() -> None:
    fragments = [
        ("NOW", 200.0, 92.0, 50.0),
        ("xQc", 300.0, 38.0, 58.0),
        ("shroud", 10.0, 36.0, 59.0),
        ("LIVE", 20.0, 90.0, 50.0),
        ("vs", 190.0, 40.0, 40.0),
        ("  ", 0.0, 0.0, 10.0),
    ]
    assert group_lines(fragments) == ["shroud vs xQc", "LIVE NOW"]
    assert group_lines([]) == []


def test_fragments_reads_rapidocr_output_shape() -> None:
    output = SimpleNamespace(
        txts=("shroud", "LIVE"),
        scores=(0.99, 0.5),
        boxes=[
            [[10.0, 7.0], [180.0, 8.0], [180.0, 67.0], [10.0, 66.0]],
            [[20.0, 70.0], [100.0, 70.0], [100.0, 110.0], [20.0, 110.0]],
        ],
    )
    fragments, scores = _fragments(output)
    assert fragments == [("shroud", 10.0, 37.0, 60.0), ("LIVE", 20.0, 90.0, 40.0)]
    assert scores == [0.99, 0.5]
    assert _fragments(SimpleNamespace(txts=None, scores=None, boxes=None)) == ([], [])


def test_normalize_text() -> None:
    assert normalize_text("  Shroud \n VS\txQc ") == "shroud vs xqc"
    assert normalize_text(" \n ") == ""


# ---------------------------------------------------------------------------
# Kafka consumer + ClickHouse rows
# ---------------------------------------------------------------------------


def _reading(**overrides: Any) -> OcrReading:
    values = {
        "reading_id": "reading-1",
        "watch_id": "watch-1",
        "platform": "twitch",
        "channel_login": "example",
        "session_id": "example:2026-12-22",
        "captured_at": datetime(2026, 12, 22, 10, 0, tzinfo=UTC),
        "text": "shroud vs xQc",
        "confidence": 0.97,
        "region": REGION,
        "agent_status": "completed",
        "agent_summary": "shroud is live",
        "live_checks": [LiveStatus(platform="twitch", handle="shroud", found=True, is_live=True, viewers=12)],
        "model": "test-model",
        "updated_at": datetime(2026, 12, 22, 10, 0, 5, tzinfo=UTC),
    }
    return OcrReading(**{**values, **overrides})


def _record(payload: bytes, offset: int = 1) -> SimpleNamespace:
    return SimpleNamespace(topic="twitch.stream.ocr", partition=0, offset=offset, value=payload)


def test_ocr_reading_from_record_round_trips_and_skips_invalid() -> None:
    reading = _reading()
    parsed = ocr_reading_from_record(_record(dumps(reading.model_dump(mode="json")).encode()))
    assert parsed == reading
    assert ocr_reading_from_record(_record(b'{"reading_id":"bad"}')) is None
    assert ocr_reading_from_record(_record(b"not json")) is None


class LoopRepo:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.inserted: list[list[OcrReading]] = []

    async def ensure_ocr_schema(self) -> None:
        self.events.append("ensure")

    async def insert_ocr_readings(self, readings: list[OcrReading]) -> None:
        self.events.append("insert")
        self.inserted.append(list(readings))


class LoopConsumer:
    def __init__(self, worker: OcrConsumerWorker, events: list[str], batches: list[list[Any]]) -> None:
        self._worker = worker
        self.events = events
        self._batches = list(batches)

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        self.events.append("consumer_stop")

    async def getmany(self, timeout_ms: int, max_records: int) -> dict[str, list[Any]]:
        await asyncio.sleep(0)
        self.events.append("getmany")
        records = self._batches.pop(0) if self._batches else []
        return {"tp": records} if records else {}

    async def commit(self) -> None:
        self.events.append("commit")
        self._worker.stop()


@pytest.mark.anyio
async def test_ocr_consumer_inserts_both_versions_then_commits(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []
    repo = LoopRepo(events)
    worker = OcrConsumerWorker.__new__(OcrConsumerWorker)
    worker._settings = SimpleNamespace(
        clickhouse_host="localhost",
        clickhouse_port=8123,
        clickhouse_username="default",
        clickhouse_password="",
        clickhouse_database="twitch_analyze",
    )
    worker._batch_size = 10
    worker._flush_interval_seconds = 0.0
    worker._stop = asyncio.Event()
    worker._repo = None

    async def fake_connect(cls: Any, **kwargs: Any) -> LoopRepo:
        return repo

    monkeypatch.setattr(ocr_consumer.ClickHouseRepository, "connect", classmethod(fake_connect))
    pending = _reading(agent_status="pending", live_checks=[], updated_at=datetime(2026, 12, 22, 10, 0, tzinfo=UTC))
    finished = _reading()
    worker._consumer = LoopConsumer(
        worker,
        events,
        [[_record(dumps(pending.model_dump(mode="json")).encode(), 1), _record(dumps(finished.model_dump(mode="json")).encode(), 2)]],
    )

    await asyncio.wait_for(worker.run(), timeout=5)

    assert events == ["ensure", "getmany", "insert", "commit", "consumer_stop"]
    assert [reading.agent_status for reading in repo.inserted[0]] == ["pending", "completed"]


class RecordingClient:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self.inserts: list[tuple[str, list[tuple[Any, ...]], list[str]]] = []
        self.commands: list[str] = []
        self.queries: list[tuple[str, dict[str, Any]]] = []
        self.rows = rows or []

    def insert(self, table: str, rows: list[tuple[Any, ...]], column_names: list[str]) -> None:
        self.inserts.append((table, rows, column_names))

    def command(self, query: str) -> None:
        self.commands.append(query)

    def query(self, query: str, params: dict[str, Any]) -> SimpleNamespace:
        self.queries.append((query, params))
        return SimpleNamespace(result_rows=self.rows)


def _repo(client: RecordingClient) -> ClickHouseRepository:
    repo = ClickHouseRepository.__new__(ClickHouseRepository)
    repo._database = "twitch_analyze"
    repo._lock = asyncio.Lock()
    repo._client = client
    return repo


@pytest.mark.anyio
async def test_ocr_readings_storage_round_trip() -> None:
    client = RecordingClient()
    repo = _repo(client)
    reading = _reading()

    await repo.ensure_ocr_schema()
    await repo.insert_ocr_readings([reading])
    await repo.insert_ocr_readings([])  # empty batches are not sent

    assert "CREATE TABLE IF NOT EXISTS stream_ocr_readings" in client.commands[0]
    assert "ReplacingMergeTree(updated_at)" in client.commands[0]
    assert len(client.inserts) == 1
    table, rows, columns = client.inserts[0]
    assert table == "stream_ocr_readings"
    assert columns == list(OCR_READING_COLUMNS)
    row = dict(zip(columns, rows[0], strict=True))
    assert row["reading_id"] == "reading-1"
    assert loads(row["region"]) == {"x": 0.25, "y": 0.5, "w": 0.5, "h": 0.125}
    assert loads(row["live_checks"])[0]["handle"] == "shroud"
    assert row["updated_at"] == datetime(2026, 12, 22, 10, 0, 5, tzinfo=UTC)

    # Reading back: ClickHouse returns naive UTC datetimes.
    stored = tuple(value.replace(tzinfo=None) if isinstance(value, datetime) else value for value in rows[0])
    reader = _repo(RecordingClient(rows=[stored]))
    result = await reader.ocr_readings("watch-1", limit=10)
    assert len(result) == 1
    assert result[0].model_dump(exclude={"confidence"}) == reading.model_dump(exclude={"confidence"})
    assert result[0].confidence == pytest.approx(0.97)
    query, params = reader._client.queries[0]
    assert "LIMIT 1 BY reading_id" in query and "watch_id = %(watch_id)s" in query
    assert params == {"limit": 10, "watch_id": "watch-1"}

    await reader.ocr_readings(None, limit=5)
    assert "WHERE" not in reader._client.queries[1][0]
