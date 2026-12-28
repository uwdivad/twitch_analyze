"""Stream OCR watches: sample a screen region, save changed text, run the lookup agent.

Loop for one watch (an asyncio task in the API process):

1. resolve the live HLS URL with streamlink (kept until a grab fails);
2. grab one cropped frame with ffmpeg and OCR it;
3. debounce: text must be confident and identical for ``ocr_stable_samples`` samples,
   and differ from the last text emitted;
4. emit an ``OcrReading`` (``agent_status="pending"``) to Kafka and the in-memory
   recent buffer, then run the lookup agent in the background and publish the same
   ``reading_id`` again with the outcome. ClickHouse keeps the newer version.

Watch definitions persist in ``<ocr_data_dir>/watches.json``. The recent buffer serves
the dashboard without waiting for Kafka/ClickHouse, the same split as the live chat
feed versus the durable history.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from collections import OrderedDict, deque
from collections.abc import Awaitable, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from pydantic import BaseModel

from app.core.config import Settings
from app.ingestion.frame_grab import grab_frame, live_page_url, resolve_live_url
from app.ingestion.media_tools import MAX_ERROR_CHARS, ToolFailure
from app.models.ocr import OcrReading, OcrRegion, OcrWatch, OcrWatchState
from app.services.ocr_agent import AgentOutcome, LiveLookupAgent
from app.services.ocr_engine import OcrEngine, OcrResult, normalize_text

logger = logging.getLogger(__name__)

__all__ = ["OcrWatchManager", "WatchLimitError", "load_watches", "merge_readings"]

RECENT_READINGS_PER_WATCH = 100
AGENT_CACHE_ENTRIES = 100
MAX_BACKOFF_SECONDS = 300.0
OFFLINE_RETRY_SECONDS = 60.0
DISABLED_POLL_SECONDS = 10.0
ONE_OFF_SAMPLE_SLOTS = 2
WATCHES_FILE = "watches.json"

ResolveFn = Callable[[str, str, float], Awaitable[str]]
GrabFn = Callable[[str, OcrRegion | None, float], Awaitable[bytes]]
AgentFactory = Callable[[Settings], LiveLookupAgent]


class Publisher(Protocol):
    async def publish(self, message: BaseModel) -> None: ...


class WatchLimitError(Exception):
    """The configured maximum number of watches already exists."""


def load_watches(data_dir: Path) -> list[OcrWatch]:
    path = data_dir / WATCHES_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        logger.warning("Ignoring unreadable OCR watches file %s", path, exc_info=True)
        return []
    watches: list[OcrWatch] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            watches.append(OcrWatch.model_validate(item))
        except ValueError:
            logger.warning("Skipping invalid OCR watch entry in %s", path, exc_info=True)
    return watches


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def merge_readings(stored: list[OcrReading], recent: list[OcrReading], limit: int) -> list[OcrReading]:
    """Newest-first union by ``reading_id``, keeping the newer version of each reading."""
    by_id: dict[str, OcrReading] = {}
    for reading in [*stored, *recent]:
        current = by_id.get(reading.reading_id)
        if current is None or reading.updated_at >= current.updated_at:
            by_id[reading.reading_id] = reading
    return sorted(by_id.values(), key=lambda reading: reading.captured_at, reverse=True)[:limit]


async def cancel_and_wait(tasks: Iterable[asyncio.Task]) -> None:
    """Cancel every task, then wait for each to end; whatever they raise is dropped."""
    tasks = list(tasks)
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(asyncio.CancelledError, Exception):
            await task


def _is_offline_error(message: str) -> bool:
    lowered = message.lower()
    return "no playable streams" in lowered or "offline" in lowered


def _backoff(interval: float, failures: int) -> float:
    """Seconds to wait after ``failures`` failed samples in a row: doubling, capped."""
    return min(interval * (2 ** min(failures, 6)), MAX_BACKOFF_SECONDS)


@dataclass
class _Debounce:
    """Decides which samples of one watch become readings.

    Text is emitted once it has been read ``stable_samples`` times in a row and differs
    from the text emitted last. After ``stable_samples`` blank samples in a row, the
    same text coming back counts as a new reading.
    """

    candidate: str = ""
    candidate_count: int = 0
    empty_count: int = 0
    last_emitted: str = ""

    def feed(self, key: str, stable_samples: int) -> bool:
        """Take one sample's normalized text ("" when blank or unconfident); True means emit it."""
        if not key:
            self.candidate, self.candidate_count = "", 0
            self.empty_count += 1
            if self.empty_count >= stable_samples:
                self.last_emitted = ""
            return False
        self.empty_count = 0
        if key == self.candidate:
            self.candidate_count += 1
        else:
            self.candidate, self.candidate_count = key, 1
        if self.candidate_count >= stable_samples and key != self.last_emitted:
            self.last_emitted = key
            return True
        return False


class OcrWatchManager:
    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings],
        publisher: Publisher,
        engine: OcrEngine,
        agent_factory: AgentFactory,
        data_dir: Path | None = None,
        resolve: ResolveFn | None = None,
        grab: GrabFn | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._settings = settings_provider
        self._publisher = publisher
        self._engine = engine
        self._agent_factory = agent_factory
        self._data_dir = data_dir or Path(settings_provider().ocr_data_dir)
        self._resolve = resolve or resolve_live_url
        self._grab = grab or grab_frame
        self._sleep = sleep or asyncio.sleep
        self._states: dict[str, OcrWatchState] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._agent_tasks: dict[str, set[asyncio.Task]] = {}
        self._recent: dict[str, deque[OcrReading]] = {}
        # Per watch: normalized text -> (monotonic time, outcome), for the agent cooldown.
        self._agent_cache: dict[str, OrderedDict[str, tuple[float, AgentOutcome]]] = {}
        # One-off snapshot/preview requests each spawn streamlink + ffmpeg; bound them.
        self._sample_slots = asyncio.Semaphore(ONE_OFF_SAMPLE_SLOTS)

    # -- lifecycle ------------------------------------------------------------

    async def start(self) -> None:
        for watch in load_watches(self._data_dir):
            self._states[watch.watch_id] = OcrWatchState(
                watch=watch, status="starting" if watch.enabled else "paused"
            )
            if watch.enabled:
                self._start_task(watch.watch_id)
        if self._states:
            logger.info("Loaded %s OCR watch(es) from %s", len(self._states), self._data_dir)

    async def stop(self) -> None:
        for watch_id in list(self._tasks):
            await self._stop_task(watch_id)

    def _start_task(self, watch_id: str) -> None:
        if watch_id in self._tasks:
            return
        self._tasks[watch_id] = asyncio.create_task(self._run_watch(watch_id), name=f"ocr-watch-{watch_id}")

    async def _stop_task(self, watch_id: str) -> None:
        tasks = [task for task in (self._tasks.pop(watch_id, None),) if task is not None]
        tasks += list(self._agent_tasks.pop(watch_id, set()))
        await cancel_and_wait(tasks)

    # -- CRUD -----------------------------------------------------------------

    def list(self) -> list[OcrWatchState]:
        return sorted(self._states.values(), key=lambda state: state.watch.created_at, reverse=True)

    def get(self, watch_id: str) -> OcrWatchState | None:
        return self._states.get(watch_id)

    def _persist(self) -> None:
        data = [state.watch.model_dump(mode="json") for state in self._states.values()]
        _write_json_atomic(self._data_dir / WATCHES_FILE, data)

    def create(self, *, platform: str, channel_login: str, region: OcrRegion, interval_seconds: int, hint: str) -> OcrWatchState:
        if len(self._states) >= self._settings().ocr_max_watches:
            raise WatchLimitError("Too many OCR watches")
        watch = OcrWatch(
            watch_id=str(uuid4()),
            platform=platform,  # type: ignore[arg-type]
            channel_login=channel_login,
            region=region,
            interval_seconds=interval_seconds,
            hint=hint,
        )
        state = OcrWatchState(watch=watch, detail="Starting")
        self._states[watch.watch_id] = state
        self._persist()
        self._start_task(watch.watch_id)
        return state

    async def update(self, watch_id: str, changes: dict[str, Any]) -> OcrWatchState:
        state = self._states[watch_id]
        watch = OcrWatch.model_validate({**state.watch.model_dump(), **changes})
        # Restart the loop so a new region/interval applies cleanly and the debounce resets.
        await self._stop_task(watch_id)
        state = state.model_copy(
            update={
                "watch": watch,
                "status": "starting" if watch.enabled else "paused",
                "detail": "Starting" if watch.enabled else "Paused",
                "error": "",
            }
        )
        self._states[watch_id] = state
        self._persist()
        if watch.enabled:
            self._start_task(watch_id)
        return state

    async def delete(self, watch_id: str) -> None:
        await self._stop_task(watch_id)
        self._states.pop(watch_id, None)
        self._recent.pop(watch_id, None)
        self._agent_cache.pop(watch_id, None)
        self._persist()

    def recent(self, watch_id: str | None = None, limit: int = 50) -> list[OcrReading]:
        if watch_id:
            readings = list(self._recent.get(watch_id, ()))
        else:
            readings = [reading for buffer in self._recent.values() for reading in buffer]
        return sorted(readings, key=lambda reading: reading.captured_at, reverse=True)[:limit]

    # -- one-off samples (region picker) --------------------------------------

    async def _stream_url(self, platform: str, channel_login: str, settings: Settings) -> str:
        return await self._resolve(
            live_page_url(platform, channel_login),
            settings.ocr_stream_quality,
            settings.ocr_resolve_timeout_seconds,
        )

    async def snapshot(self, platform: str, channel_login: str) -> bytes:
        """Full-frame JPEG of the live stream, for drawing the region."""
        settings = self._settings()
        async with self._sample_slots:
            url = await self._stream_url(platform, channel_login, settings)
            return await self._grab(url, None, settings.ocr_frame_timeout_seconds)

    async def preview(self, platform: str, channel_login: str, region: OcrRegion) -> OcrResult:
        """OCR one sample of the region without saving anything."""
        settings = self._settings()
        async with self._sample_slots:
            url = await self._stream_url(platform, channel_login, settings)
            image = await self._grab(url, region, settings.ocr_frame_timeout_seconds)
            return await self._engine.read(image)

    # -- watch loop -----------------------------------------------------------

    def _set_state(self, watch_id: str, **changes: Any) -> None:
        state = self._states.get(watch_id)
        if state is not None:
            self._states[watch_id] = state.model_copy(update=changes)

    async def _run_watch(self, watch_id: str) -> None:
        # Kept until a sample fails, then resolved again.
        stream_url: str | None = None
        debounce = _Debounce()
        failures = 0
        while True:
            state = self._states.get(watch_id)
            if state is None:
                return
            watch = state.watch
            settings = self._settings()
            delay = float(watch.interval_seconds)
            if not settings.enable_ocr:
                self._set_state(watch_id, status="paused", detail="Stream OCR is turned off in Settings", error="")
                await self._sleep(DISABLED_POLL_SECONDS)
                continue
            try:
                if stream_url is None:
                    stream_url = await self._stream_url(watch.platform, watch.channel_login, settings)
                image = await self._grab(stream_url, watch.region, settings.ocr_frame_timeout_seconds)
                result = await self._engine.read(image)
            except asyncio.CancelledError:
                raise
            except ToolFailure as exc:
                stream_url = None
                failures += 1
                message = str(exc)[:MAX_ERROR_CHARS]
                if _is_offline_error(message):
                    self._set_state(watch_id, status="offline", detail="Channel is not live", error="")
                    delay = max(delay, OFFLINE_RETRY_SECONDS)
                else:
                    logger.warning("OCR watch %s (%s) sample failed: %s", watch_id, watch.channel_login, message)
                    self._set_state(watch_id, status="error", detail="Sample failed; retrying", error=message)
                    delay = _backoff(delay, failures)
            except Exception as exc:
                stream_url = None
                failures += 1
                logger.exception("OCR watch %s (%s) sample failed", watch_id, watch.channel_login)
                # Full detail stays in server logs; the watch gets a sanitized error.
                self._set_state(watch_id, status="error", detail="Sample failed; retrying", error=type(exc).__name__)
                delay = _backoff(delay, failures)
            else:
                failures = 0
                captured_at = datetime.now(UTC)
                self._set_state(
                    watch_id,
                    status="watching",
                    detail="Watching",
                    error="",
                    last_text=result.text,
                    last_confidence=result.confidence,
                    last_sample_at=captured_at,
                )
                confident = result.confidence >= settings.ocr_min_confidence
                key = normalize_text(result.text) if confident else ""
                if debounce.feed(key, settings.ocr_stable_samples):
                    await self._emit(watch, result, key, captured_at)
            await self._sleep(delay)

    async def _publish(self, reading: OcrReading) -> None:
        try:
            await self._publisher.publish(reading)
        except Exception:
            # Same rule as chat ingestion: a Kafka failure must not stop the watch, and
            # the dashboard still gets the reading from the recent buffer.
            logger.exception("Failed to publish OCR reading %s to Kafka", reading.reading_id)

    def remember(self, reading: OcrReading) -> None:
        """Put a reading from elsewhere (a feed capture) into the recent buffer."""
        self._remember(reading)

    def _remember(self, reading: OcrReading) -> None:
        buffer = self._recent.setdefault(reading.watch_id, deque(maxlen=RECENT_READINGS_PER_WATCH))
        for index, existing in enumerate(buffer):
            if existing.reading_id == reading.reading_id:
                buffer[index] = reading
                return
        buffer.append(reading)

    async def _emit(self, watch: OcrWatch, result: OcrResult, key: str, captured_at: datetime) -> None:
        reading = OcrReading(
            reading_id=str(uuid4()),
            watch_id=watch.watch_id,
            platform=watch.platform,
            channel_login=watch.channel_login,
            session_id=f"{watch.channel_login}:{captured_at.date().isoformat()}",
            captured_at=captured_at,
            text=result.text,
            confidence=result.confidence,
            region=watch.region,
            updated_at=captured_at,
        )
        self._remember(reading)
        state = self._states.get(watch.watch_id)
        if state is not None:
            self._set_state(watch.watch_id, reading_count=state.reading_count + 1)
        await self._publish(reading)

        task = asyncio.create_task(self._run_agent(watch, reading, key), name=f"ocr-agent-{reading.reading_id}")
        tasks = self._agent_tasks.setdefault(watch.watch_id, set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def _agent_outcome(self, watch: OcrWatch, reading: OcrReading, key: str) -> AgentOutcome:
        """Run the lookup agent, or reuse its completed outcome for the same text within the cooldown."""
        settings = self._settings()
        cache = self._agent_cache.setdefault(watch.watch_id, OrderedDict())
        cached = cache.get(key)
        now = time.monotonic()
        if cached is not None and now - cached[0] < settings.ocr_agent_cooldown_seconds:
            return cached[1]
        try:
            outcome = await self._agent_factory(settings).run(reading.text, watch.hint, watch.channel_login)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("OCR agent crashed for reading %s", reading.reading_id)
            outcome = AgentOutcome(status="failed", error=type(exc).__name__)
        if outcome.status == "completed":
            cache[key] = (now, outcome)
            cache.move_to_end(key)
            while len(cache) > AGENT_CACHE_ENTRIES:
                cache.popitem(last=False)
        return outcome

    async def _run_agent(self, watch: OcrWatch, reading: OcrReading, key: str) -> None:
        """Publish ``reading`` a second time, same ``reading_id``, now with the agent outcome."""
        outcome = await self._agent_outcome(watch, reading, key)
        if watch.watch_id not in self._states:
            return
        finished = reading.model_copy(
            update={
                "agent_status": outcome.status,
                "agent_summary": outcome.summary,
                "live_checks": outcome.checks,
                "model": outcome.model,
                "error": outcome.error,
                # Must be newer than the pending row for ReplacingMergeTree to keep it.
                "updated_at": max(datetime.now(UTC), reading.updated_at + timedelta(milliseconds=1)),
            }
        )
        self._remember(finished)
        await self._publish(finished)
