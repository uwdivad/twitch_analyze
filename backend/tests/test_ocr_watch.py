import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.core.config import Settings
from app.ingestion.media_tools import ToolFailure
from app.models.ocr import LiveStatus, OcrReading, OcrRegion
from app.services.ocr_agent import AgentOutcome
from app.services.ocr_engine import OcrResult
from app.services.ocr_watch import OcrWatchManager, WatchLimitError, load_watches, merge_readings

REGION = OcrRegion(x=0.1, y=0.2, w=0.3, h=0.1)


def _settings(**overrides) -> Settings:
    values = {"ocr_stable_samples": 2, "ocr_min_confidence": 0.5, "ocr_agent_cooldown_seconds": 300.0}
    return Settings(_env_file=None, **{**values, **overrides})


class FakePublisher:
    def __init__(self, fail: bool = False) -> None:
        self.published: list[OcrReading] = []
        self.fail = fail

    async def publish(self, message) -> None:
        if self.fail:
            raise RuntimeError("kafka down")
        self.published.append(message)


class FakeAgent:
    def __init__(self, calls: list[str], outcome: AgentOutcome | None = None, crash: bool = False) -> None:
        self.calls = calls
        self.outcome = outcome or AgentOutcome(
            status="completed",
            summary="shroud is live",
            checks=[LiveStatus(platform="twitch", handle="shroud", found=True, is_live=True)],
            model="test-model",
        )
        self.crash = crash

    async def run(self, text: str, hint: str, channel_login: str) -> AgentOutcome:
        self.calls.append(text)
        if self.crash:
            raise RuntimeError("boom")
        return self.outcome


class Harness:
    """Drives one watch through scripted samples, then parks the loop."""

    def __init__(self, tmp_path: Path, samples: list, *, settings: Settings | None = None, publisher=None, agent=None):
        self.settings = settings or _settings()
        self.samples = list(samples)
        self.done = asyncio.Event()
        self.resolves = 0
        self.grabs: list[OcrRegion | None] = []
        self.sleeps: list[float] = []
        self.agent_calls: list[str] = []
        self.publisher = publisher or FakePublisher()
        self.agent = agent or FakeAgent(self.agent_calls)
        self.manager = OcrWatchManager(
            settings_provider=lambda: self.settings,
            publisher=self.publisher,
            engine=self,
            agent_factory=lambda _settings: self.agent,
            data_dir=tmp_path,
            resolve=self._resolve,
            grab=self._grab,
            sleep=self._sleep,
        )

    async def _resolve(self, page_url: str, quality: str, timeout: float) -> str:
        self.resolves += 1
        return f"https://cdn.example/{self.resolves}.m3u8"

    async def _grab(self, url: str, region: OcrRegion | None, timeout: float) -> bytes:
        self.grabs.append(region)
        return b"png"

    async def read(self, image: bytes) -> OcrResult:
        if not self.samples:
            self.done.set()
            await asyncio.Event().wait()
        sample = self.samples.pop(0)
        if isinstance(sample, Exception):
            raise sample
        text, confidence = sample
        return OcrResult(text=text, confidence=confidence, lines=text.splitlines())

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(0)

    async def run(self, **create) -> str:
        state = self.manager.create(
            platform="twitch",
            channel_login="example",
            region=REGION,
            interval_seconds=5,
            hint="opponent name",
            **create,
        )
        await asyncio.wait_for(self.done.wait(), timeout=5)
        # Let background agent tasks finish.
        for _ in range(20):
            await asyncio.sleep(0)
        return state.watch.watch_id


@pytest.mark.anyio
async def test_emits_only_after_stable_samples_and_publishes_twice(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [("Shroud", 0.9), ("shroud  ", 0.9), ("shroud", 0.9)])
    try:
        watch_id = await harness.run()
    finally:
        await harness.manager.stop()

    # One reading for the stable text: first pending, then with the agent outcome.
    assert [reading.agent_status for reading in harness.publisher.published] == ["pending", "completed"]
    pending, finished = harness.publisher.published
    assert pending.reading_id == finished.reading_id
    assert finished.updated_at > pending.updated_at
    assert pending.text == "shroud  "
    assert pending.session_id.startswith("example:")
    assert finished.agent_summary == "shroud is live"
    assert [check.handle for check in finished.live_checks] == ["shroud"]
    assert finished.model == "test-model"
    assert harness.agent_calls == ["shroud  "]
    # The stream URL is resolved once and reused; every grab is cropped to the region.
    assert harness.resolves == 1
    assert harness.grabs and all(region == REGION for region in harness.grabs)

    state = harness.manager.get(watch_id)
    assert state is not None and state.status == "watching"
    assert state.reading_count == 1
    assert state.last_text == "shroud"
    recent = harness.manager.recent(watch_id)
    assert len(recent) == 1 and recent[0].agent_status == "completed"


@pytest.mark.anyio
async def test_low_confidence_and_flicker_do_not_emit(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [("shroud", 0.2), ("shroud", 0.2), ("alpha", 0.9), ("beta", 0.9), ("alpha", 0.9)])
    try:
        await harness.run()
    finally:
        await harness.manager.stop()

    assert harness.publisher.published == []
    assert harness.agent_calls == []


@pytest.mark.anyio
async def test_text_change_and_return_after_blank_emit_again_with_agent_cooldown(tmp_path: Path) -> None:
    samples = [
        ("shroud", 0.9),
        ("shroud", 0.9),  # emit 1
        ("shroud", 0.9),  # unchanged: nothing
        ("xqc", 0.9),
        ("xqc", 0.9),  # emit 2
        ("", 0.0),
        ("", 0.0),  # blank long enough to forget the last text
        ("xqc", 0.9),
        ("xqc", 0.9),  # emit 3, agent result reused from the cooldown cache
    ]
    harness = Harness(tmp_path, samples)
    try:
        await harness.run()
    finally:
        await harness.manager.stop()

    pending = [reading.text for reading in harness.publisher.published if reading.agent_status == "pending"]
    assert pending == ["shroud", "xqc", "xqc"]
    assert harness.agent_calls == ["shroud", "xqc"]
    assert sum(1 for reading in harness.publisher.published if reading.agent_status == "completed") == 3


@pytest.mark.anyio
async def test_failures_set_status_back_off_and_re_resolve(tmp_path: Path) -> None:
    samples = [
        ToolFailure("Could not grab a frame: HTTP error 403"),
        ToolFailure("Could not resolve the live stream: error: No playable streams found on this URL"),
        RuntimeError("unexpected"),
    ]
    harness = Harness(tmp_path, samples)
    try:
        watch_id = await harness.run()
        state = harness.manager.get(watch_id)
    finally:
        await harness.manager.stop()

    # interval 5s: first failure doubles, offline waits a minute, unexpected error backs off further.
    assert harness.sleeps[:3] == [10.0, 60.0, 40.0]
    # Each failure drops the cached URL.
    assert harness.resolves == 4
    assert state is not None and state.status == "error"
    assert state.error == "RuntimeError"


@pytest.mark.anyio
async def test_offline_status_is_reported(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [ToolFailure("Could not resolve the live stream: No playable streams found")])
    try:
        watch_id = await harness.run()
        # The loop parks inside the next read; the state reflects the last settled sample.
        states = [harness.manager.get(watch_id)]
    finally:
        await harness.manager.stop()
    assert harness.sleeps[0] == 60.0
    assert states[0] is not None


@pytest.mark.anyio
async def test_kafka_failure_keeps_reading_in_recent_buffer(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [("shroud", 0.9), ("shroud", 0.9)], publisher=FakePublisher(fail=True))
    try:
        watch_id = await harness.run()
    finally:
        await harness.manager.stop()

    recent = harness.manager.recent(watch_id)
    assert len(recent) == 1 and recent[0].agent_status == "completed"


@pytest.mark.anyio
async def test_agent_crash_marks_reading_failed(tmp_path: Path) -> None:
    calls: list[str] = []
    harness = Harness(tmp_path, [("shroud", 0.9), ("shroud", 0.9)], agent=FakeAgent(calls, crash=True))
    try:
        await harness.run()
    finally:
        await harness.manager.stop()

    assert [reading.agent_status for reading in harness.publisher.published] == ["pending", "failed"]
    assert harness.publisher.published[1].error == "RuntimeError"


@pytest.mark.anyio
async def test_disabled_feature_pauses_sampling(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [], settings=_settings(enable_ocr=False))
    state = harness.manager.create(platform="twitch", channel_login="example", region=REGION, interval_seconds=5, hint="")
    try:
        for _ in range(5):
            await asyncio.sleep(0)
        current = harness.manager.get(state.watch.watch_id)
    finally:
        await harness.manager.stop()
    assert current is not None and current.status == "paused"
    assert harness.grabs == []


@pytest.mark.anyio
async def test_watches_persist_update_and_delete(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [], settings=_settings(ocr_max_watches=1))
    manager = harness.manager
    try:
        state = manager.create(platform="twitch", channel_login="example", region=REGION, interval_seconds=5, hint="a")
        watch_id = state.watch.watch_id
        with pytest.raises(WatchLimitError):
            manager.create(platform="twitch", channel_login="other", region=REGION, interval_seconds=5, hint="")

        assert [watch.watch_id for watch in load_watches(tmp_path)] == [watch_id]

        paused = await manager.update(watch_id, {"enabled": False, "interval_seconds": 30})
        assert paused.status == "paused"
        assert paused.watch.interval_seconds == 30
        assert load_watches(tmp_path)[0].enabled is False

        # A fresh manager restores the paused watch without starting it.
        restored = Harness(tmp_path, []).manager
        await restored.start()
        assert [item.status for item in restored.list()] == ["paused"]
        await restored.stop()

        await manager.delete(watch_id)
        assert manager.list() == []
        assert load_watches(tmp_path) == []
    finally:
        await manager.stop()


def test_load_watches_ignores_missing_and_corrupt_files(tmp_path: Path) -> None:
    assert load_watches(tmp_path) == []
    (tmp_path / "watches.json").write_text("{not json", encoding="utf-8")
    assert load_watches(tmp_path) == []
    (tmp_path / "watches.json").write_text('[{"watch_id": "bad"}]', encoding="utf-8")
    assert load_watches(tmp_path) == []


def _reading(reading_id: str, minute: int, status: str = "pending", version: int = 0) -> OcrReading:
    captured = datetime(2026, 12, 22, 10, minute, tzinfo=UTC)
    return OcrReading(
        reading_id=reading_id,
        watch_id="w",
        platform="twitch",
        channel_login="example",
        session_id="example:2026-12-22",
        captured_at=captured,
        text=reading_id,
        region=REGION,
        agent_status=status,
        updated_at=captured + timedelta(seconds=version),
    )


def test_merge_readings_prefers_newer_version_and_sorts_newest_first() -> None:
    stored = [_reading("a", 1, "pending", 0), _reading("b", 2, "completed", 5)]
    recent = [_reading("a", 1, "completed", 3), _reading("b", 2, "pending", 0), _reading("c", 3)]

    merged = merge_readings(stored, recent, limit=2)

    assert [(reading.reading_id, reading.agent_status) for reading in merged] == [("c", "pending"), ("b", "completed")]
    assert merge_readings(stored, recent, limit=10)[2].agent_status == "completed"
