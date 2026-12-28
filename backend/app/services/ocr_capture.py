"""OCR feed captures: read one region of a live stream at a steady rate and log every sample.

A watch (``ocr_watch.py``) saves text when it changes. A capture is the tool for a
feed that scrolls, such as a kill feed: for a set number of minutes it reads the
region every ``interval_seconds``, keeps every sample, and looks up the player names
it reads while it runs.

One capture (an asyncio task in the API process):

1. resolve the live HLS URL and keep one ffmpeg connected (``frame_stream``); it sends
   the smallest rectangle that holds both the region and the match gate;
2. match gate (optional): the region is only read while a match is on, that is while a
   long number (the match ID) shows in the gate region. The number is looked for every
   ``gate.interval_seconds``; after a miss during a match the next frames are checked
   too, and ``gate.misses`` misses in a row pause the capture. Frames between checks
   are dropped without OCR while paused;
3. OCR the region and log the sample;
4. names (``ocr_names``): a name read in ``live_min_samples`` samples is looked up
   once on every lookup platform, exact handle first and then the platform's search.

Afterwards (or while it runs) ``analysis`` gives the whole-capture view, ``start_search``
looks up the names it found, and ``start_agent`` hands the recurring lines to the
lookup agent.

Storage (``ocr_capture_store.py``): ``<ocr_data_dir>/captures/<id>.jsonl`` is the log
(samples and notes) and ``<id>.json`` the capture with its lookups; finished captures
are listed from there at startup. Each lookup is also published once to the OCR Kafka
topic as an ``OcrReading`` (the feed line plus the live checks), so it reaches
ClickHouse and the Readings list like a watch reading. The per-second samples stay in
the log file.

The OCR text is untrusted: names only ever reach the read-only ``LiveStatusSource``
lookups, which validate every handle (``clean_handle``).
"""

from __future__ import annotations

import asyncio
import base64
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

from app.core.config import Settings
from app.ingestion.frame_grab import grab_frame, live_page_url, resolve_live_url
from app.ingestion.frame_stream import Box, FrameStream, crop_image, open_frame_stream, to_jpeg, union, within
from app.ingestion.live_status import LiveStatusSource
from app.ingestion.media_tools import MAX_ERROR_CHARS, ToolFailure
from app.models.ocr import LiveStatus, OcrPreview, OcrReading, OcrRegion
from app.models.ocr_capture import (
    ACTIVE_CAPTURE_STATUSES,
    AccountMatch,
    CaptureLogEntry,
    CaptureSearchRequest,
    CreateOcrCaptureRequest,
    MatchGate,
    NameLookup,
    OcrCapture,
    OcrCaptureAnalysis,
    OcrCaptureDetail,
    OcrCaptureFrame,
    OcrCapturePreview,
    OcrCaptureSample,
)
from app.services.ocr_agent import MAX_TEXT_CHARS, AgentOutcome, LiveLookupAgent, build_live_sources
from app.services.ocr_capture_store import CAPTURES_DIR, CaptureStore, format_log, samples_of
from app.services.ocr_engine import OcrEngine
from app.services.ocr_names import NameTracker, TrackedName, analyze, longest_digit_run, recurring_lines
from app.services.ocr_watch import Publisher, cancel_and_wait

logger = logging.getLogger(__name__)

__all__ = [
    "CaptureBusyError",
    "CaptureLimitError",
    "CaptureTooLongError",
    "OcrCaptureManager",
    "format_log",
    "state_label",
]

LOG_TAIL_ENTRIES = 200
# How close a search hit must be to the name to be accepted.
MATCH_SIMILARITY = 0.85
# One misread digit is still the same match.
SAME_MATCH_SIMILARITY = 0.8
# A few lookups at a time, to stay polite to the platforms.
LOOKUP_SLOTS = 4
# Auto clip: platforms the clip service can clip, and how long the scanned channel's
# category is trusted before it is checked again.
CLIP_PLATFORMS = frozenset({"twitch"})
CATEGORY_TTL_SECONDS = 60.0
# Start no more lookups after this many names in one capture.
LIVE_MAX_NAMES = 100
ONE_OFF_SAMPLE_SLOTS = 2
# Consecutive failed (re)connects before a capture gives up on the stream.
MAX_RECONNECTS = 3
RECONNECT_DELAY_SECONDS = 5.0

ResolveFn = Callable[[str, str, float], Awaitable[str]]
GrabFn = Callable[[str, OcrRegion | None, float], Awaitable[bytes]]
OpenStreamFn = Callable[[str, OcrRegion, int], Awaitable[FrameStream]]
CropFn = Callable[[bytes, Box], bytes]
SourcesFactory = Callable[[Settings], dict[str, LiveStatusSource]]
AgentFactory = Callable[[Settings], LiveLookupAgent]


class CaptureLimitError(Exception):
    """Too many captures are running."""


class CaptureTooLongError(ValueError):
    """The request asks for a longer capture than the settings allow."""


class CaptureBusyError(Exception):
    """The step is already running for this capture, or the capture is still starting."""


class _Halted(Exception):
    """The capture must end early for a reason that is not a failure; the message is the detail."""


def state_label(status: LiveStatus) -> str:
    if status.is_live:
        return "LIVE" + (f" {status.viewers}" if status.viewers is not None else "")
    if status.found:
        return "offline"
    return f"error: {status.error}" if status.error else "no channel"


def _box(region: OcrRegion) -> Box:
    return (region.x, region.y, region.w, region.h)


def _order_suffix(lookup: NameLookup) -> str:
    return f" ({lookup.order})" if lookup.order else ""


def _names_to_search(analysis: OcrCaptureAnalysis, request: CaptureSearchRequest) -> list[tuple[str, str, str]]:
    """``(name, order, line)`` for every name the search step may look up, best first."""
    if request.only_same_line:
        return [(row.name, row.order, row.line) for row in analysis.same_line]
    return [(row.name, "", "") for row in analysis.names if request.include_on_screen or row.kind == "feed"]


@dataclass
class _Frame:
    """The frame scanned last and what was read in it; memory only, for the live view."""

    seq: int
    image: bytes
    at: datetime
    skipped: bool = False
    n: int = 0
    confidence: float = 0.0
    lines: list[str] = field(default_factory=list)
    match: str = ""


@dataclass
class _Run:
    capture: OcrCapture
    frame: _Frame | None = None
    # Frames taken from the stream so far, read or skipped; the newest frame's ``seq``.
    frames_taken: int = 0
    # (seq, data URL) of the frame last encoded for the dashboard.
    frame_view: tuple[int, str] | None = None
    # Held in memory while the capture runs; read back from the log file afterwards.
    samples: list[OcrCaptureSample] | None = None
    log: deque[CaptureLogEntry] | None = None
    task: asyncio.Task | None = None
    side_tasks: set[asyncio.Task] = field(default_factory=set)
    # time.monotonic() of the last check of the scanned channel's category.
    category_at: float | None = None
    category_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    analysis: OcrCaptureAnalysis | None = None
    analysis_lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class _Connection:
    """One capture's ffmpeg connection to the stream, reopened after a failure."""

    # The part of the frame ffmpeg is asked for.
    sent: OcrRegion
    stream: FrameStream | None = None
    # Failed attempts in a row.
    failures: int = 0

    async def close(self) -> None:
        if self.stream is not None:
            await self.stream.close()
            self.stream = None


@dataclass
class _GateState:
    """The match gate of one running capture: when to look for the number, and whether a match is on."""

    config: MatchGate
    # The gate region inside the frames ffmpeg sends.
    box: Box
    # Frames between checks.
    every: int
    since_check: int
    active: bool = False
    misses: int = 0

    @classmethod
    def start(cls, gate: MatchGate, sent: OcrRegion, interval_seconds: int) -> _GateState:
        every = max(1, round(gate.interval_seconds / interval_seconds))
        # since_check starts at a full interval so the first frame is checked.
        return cls(config=gate, box=within(gate.region, sent), every=every, since_check=every)

    def check_due(self) -> bool:
        """Count one frame; True when the number must be looked for in it.

        Checks run on the gate's own interval; after a miss during a match, every frame
        is checked until the number is back or ``gate.misses`` in a row say the match is over.
        """
        self.since_check += 1
        if self.since_check >= self.every or (self.active and self.misses):
            self.since_check = 0
            return True
        return False


class OcrCaptureManager:
    def __init__(
        self,
        *,
        settings_provider: Callable[[], Settings],
        engine: OcrEngine,
        agent_factory: AgentFactory,
        data_dir: Path,
        publisher: Publisher | None = None,
        remember: Callable[[OcrReading], None] | None = None,
        sources_factory: SourcesFactory = build_live_sources,
        resolve: ResolveFn | None = None,
        grab: GrabFn | None = None,
        open_stream: OpenStreamFn | None = None,
        crop: CropFn | None = None,
        encode: Callable[[bytes], bytes] | None = None,
        # (platform, channel login, origin) -> clip job id; None turns auto clip off.
        clip: Callable[[str, str, str], str] | None = None,
        sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._settings = settings_provider
        self._engine = engine
        self._agent_factory = agent_factory
        self._store = CaptureStore(data_dir / CAPTURES_DIR)
        self._publisher = publisher
        self._remember = remember
        self._sources_factory = sources_factory
        self._resolve = resolve or resolve_live_url
        self._grab = grab or grab_frame
        self._open_stream = open_stream or open_frame_stream
        self._crop = crop or crop_image
        self._encode = encode or to_jpeg
        self._clip = clip
        self._sleep = sleep or asyncio.sleep
        self._runs: dict[str, _Run] = {}
        self._lookup_slots = asyncio.Semaphore(LOOKUP_SLOTS)
        self._sample_slots = asyncio.Semaphore(ONE_OFF_SAMPLE_SLOTS)

    # -- lifecycle ------------------------------------------------------------

    async def start(self) -> None:
        """List the captures saved by earlier runs of the API."""
        for capture in self._store.load_captures():
            interrupted = capture.status in ACTIVE_CAPTURE_STATUSES
            if interrupted:
                capture.status = "stopped"
                capture.detail = "Interrupted by a backend restart"
                capture.finished_at = capture.finished_at or capture.updated_at
            # Nothing that was running in the old process is running now.
            if interrupted or capture.search_running or capture.agent_status == "pending":
                capture.search_running = False
                if capture.agent_status == "pending":
                    capture.agent_status = ""
                self._persist(capture)
            self._runs[capture.capture_id] = _Run(capture=capture)
        if self._runs:
            logger.info("Loaded %s OCR capture(s) from %s", len(self._runs), self._store.directory)

    async def stop(self) -> None:
        for capture_id in list(self._runs):
            await self._cancel(self._runs[capture_id])

    # -- queries --------------------------------------------------------------

    def list(self) -> list[OcrCapture]:
        captures = [run.capture for run in self._runs.values()]
        return sorted(captures, key=lambda capture: capture.started_at, reverse=True)

    def get(self, capture_id: str) -> OcrCapture | None:
        run = self._runs.get(capture_id)
        return run.capture if run else None

    async def detail(self, capture_id: str, limit: int = LOG_TAIL_ENTRIES) -> OcrCaptureDetail:
        run = self._runs[capture_id]
        if run.log is None:
            run.log = deque((await self._entries(run))[-LOG_TAIL_ENTRIES:], maxlen=LOG_TAIL_ENTRIES)
        return OcrCaptureDetail(capture=run.capture, log=list(run.log)[-limit:])

    async def frame(self, capture_id: str) -> OcrCaptureFrame | None:
        """The frame scanned last with the text read in it, or None before the first frame.

        Kept in memory only: a capture loaded after a restart has none. The JPEG is
        made here, on request, so a capture nobody is looking at pays nothing for it.
        """
        run = self._runs[capture_id]
        frame = run.frame
        if frame is None:
            return None
        if run.frame_view is None or run.frame_view[0] != frame.seq:
            jpeg = await asyncio.to_thread(self._encode, frame.image)
            run.frame_view = (frame.seq, "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"))
        return OcrCaptureFrame(
            seq=frame.seq,
            at=frame.at,
            skipped=frame.skipped,
            n=frame.n,
            confidence=frame.confidence,
            lines=frame.lines,
            match=frame.match,
            image=run.frame_view[1],
        )

    async def log_text(self, capture_id: str) -> str:
        entries = await self._entries(self._runs[capture_id])
        return await asyncio.to_thread(format_log, entries)

    async def analysis(self, capture_id: str) -> OcrCaptureAnalysis:
        """Lines over time, candidate names and streamer-line names of the capture so far."""
        run = self._runs[capture_id]
        async with run.analysis_lock:
            samples = await self._samples(run)
            if run.analysis is None or run.analysis.sample_count != len(samples):
                streamer = run.capture.streamer_name or run.capture.channel_login
                # Similarity matching over thousands of samples takes seconds: keep it off the loop.
                run.analysis = await asyncio.to_thread(analyze, samples, streamer, datetime.now(UTC))
            return run.analysis

    # -- one-off preview ------------------------------------------------------

    async def preview(
        self, platform: str, channel_login: str, region: OcrRegion, gate: MatchGate | None
    ) -> OcrCapturePreview:
        """One frame: what the capture would read in the region, and whether a match is on."""
        settings = self._settings()
        async with self._sample_slots:
            url = await self._stream_url(platform, channel_login, settings)
            frame = await self._grab(url, None, settings.ocr_frame_timeout_seconds)
            result = await self._engine.read(await self._cropped(frame, _box(region)))
            match_id = ""
            if gate is not None:
                match_id = await self._match_id(await self._cropped(frame, _box(gate.region)), gate.min_digits)
        return OcrCapturePreview(
            region=OcrPreview(text=result.text, confidence=result.confidence, lines=result.lines),
            gate_checked=gate is not None,
            match_id=match_id,
        )

    # -- create / stop / delete -----------------------------------------------

    def create(self, request: CreateOcrCaptureRequest, channel_login: str) -> OcrCapture:
        settings = self._settings()
        if request.minutes > settings.ocr_capture_max_minutes:
            raise CaptureTooLongError(f"Captures are limited to {settings.ocr_capture_max_minutes} minutes")
        active = sum(1 for run in self._runs.values() if run.capture.status in ACTIVE_CAPTURE_STATUSES)
        if active >= settings.ocr_capture_max_concurrent:
            raise CaptureLimitError("Too many captures are running")
        capture = OcrCapture(
            capture_id=str(uuid4()),
            platform=request.platform,
            channel_login=channel_login,
            region=request.region,
            minutes=request.minutes,
            interval_seconds=request.interval_seconds,
            gate=request.gate,
            streamer_name=request.streamer_name.strip(),
            live_search=request.live_search,
            live_min_samples=request.live_min_samples,
            hint=request.hint.strip(),
            auto_clip=request.auto_clip,
            detail="Connecting to the stream",
        )
        run = _Run(capture=capture, samples=[], log=deque(maxlen=LOG_TAIL_ENTRIES))
        self._runs[capture.capture_id] = run
        self._persist(capture)
        run.task = asyncio.create_task(self._run(run), name=f"ocr-capture-{capture.capture_id}")
        return capture

    async def stop_capture(self, capture_id: str) -> OcrCapture:
        """Stop a running capture; what it read so far is kept."""
        run = self._runs[capture_id]
        if run.task is not None and not run.task.done():
            await cancel_and_wait([run.task])
        return run.capture

    async def delete(self, capture_id: str) -> None:
        run = self._runs.pop(capture_id, None)
        if run is None:
            return
        await self._cancel(run)
        self._store.delete(capture_id)

    # -- the capture task -----------------------------------------------------

    async def _run(self, run: _Run) -> None:
        """Run the capture to its end and record how it ended."""
        capture = run.capture
        try:
            await self._capture(run)
        except asyncio.CancelledError:
            self._finish(run, "stopped", "Stopped")
            await self._cancel_side_tasks(run)
            raise
        except _Halted as exc:
            self._finish(run, "stopped", str(exc))
        except ToolFailure as exc:
            message = str(exc)[:MAX_ERROR_CHARS]
            if capture.sample_count or capture.skipped_frames:
                # Frames did arrive, so the stream was live and then went away.
                self._finish(run, "completed", "Stream ended")
            else:
                self._finish(run, "failed", "Could not read the stream", message)
        except Exception as exc:
            logger.exception("OCR capture %s (%s) failed", capture.capture_id, capture.channel_login)
            # Full detail stays in server logs; the capture gets a sanitized error.
            self._finish(run, "failed", "Capture failed", type(exc).__name__)
        else:
            self._finish(run, "completed", "Finished")
        # Let lookups that are still running report.
        pending = [task for task in run.side_tasks if not task.done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    def _set(self, run: _Run, status: str, detail: str) -> None:
        capture = run.capture
        capture.status = status  # type: ignore[assignment]
        capture.detail = detail
        capture.updated_at = datetime.now(UTC)

    def _finish(self, run: _Run, status: str, detail: str, error: str = "") -> None:
        capture = run.capture
        self._set(run, status, detail)
        capture.error = error
        capture.finished_at = capture.updated_at
        skipped = f", {capture.skipped_frames} frames skipped with no match on screen" if capture.gate else ""
        self._note(run, f"{detail}: {capture.sample_count} samples{skipped}")
        # The log file has every sample; drop the in-memory copy.
        run.samples = None
        self._persist(capture)

    async def _capture(self, run: _Run) -> None:
        """The frame loop: take a frame, pass it through the match gate, read it, track names.

        Returns when the capture's time is up; raises ``ToolFailure`` when the stream
        is gone and ``_Halted`` when Stream OCR is turned off.
        """
        capture = run.capture
        # ffmpeg sends the smallest rectangle that holds both the region and the gate.
        sent = union(capture.region, capture.gate.region) if capture.gate else capture.region
        gate = _GateState.start(capture.gate, sent, capture.interval_seconds) if capture.gate else None
        # Where the region is inside the frames ffmpeg sends; None when they are the region.
        region_box = within(capture.region, sent) if gate is not None and sent != capture.region else None
        tracker = NameTracker(
            streamer=capture.streamer_name or capture.channel_login,
            mode=capture.live_search,
            min_samples=capture.live_min_samples,
            max_names=LIVE_MAX_NAMES,
        )
        connection = _Connection(sent=sent)
        deadline = time.monotonic() + capture.minutes * 60
        try:
            while time.monotonic() < deadline:
                settings = self._settings()
                if not settings.enable_ocr:
                    raise _Halted("Stopped: Stream OCR was turned off in Settings")
                image = await self._next_frame(run, connection, settings)
                if image is None:
                    continue
                if connection.failures or capture.status == "starting":
                    connection.failures = 0
                    self._mark_connected(run, gate)

                if gate is not None:
                    if gate.check_due():
                        await self._check_gate(run, gate, image)
                    if not gate.active:
                        self._skip_frame(run, image)
                        continue
                    if region_box:
                        image = await self._cropped(image, region_box)

                sample = await self._read_sample(run, image)
                for entry in tracker.feed(sample.n, sample.lines):
                    # Lookups run in the background; the capture keeps sampling.
                    self._spawn(run, self._live_lookup(run, entry, sample.confidence), f"ocr-lookup-{entry.name}")
        finally:
            await connection.close()

    async def _next_frame(self, run: _Run, connection: _Connection, settings: Settings) -> bytes | None:
        """The next frame from the stream, connecting first when there is no connection.

        None after a failed attempt that will be retried (the reconnect delay has then
        been slept); the ``ToolFailure`` is raised once more than ``MAX_RECONNECTS``
        attempts in a row have failed.
        """
        capture = run.capture
        try:
            if connection.stream is None:
                url = await self._stream_url(capture.platform, capture.channel_login, settings)
                connection.stream = await self._open_stream(url, connection.sent, capture.interval_seconds)
            return await connection.stream.read(settings.ocr_frame_timeout_seconds + capture.interval_seconds)
        except ToolFailure as exc:
            await connection.close()
            connection.failures += 1
            if connection.failures > MAX_RECONNECTS:
                raise
            if capture.sample_count or capture.skipped_frames:
                self._note(run, f"stream interrupted ({str(exc)[:MAX_ERROR_CHARS]}), reconnecting")
            await self._sleep(RECONNECT_DELAY_SECONDS)
            return None

    def _mark_connected(self, run: _Run, gate: _GateState | None) -> None:
        """Set the status after the first frame of a (re)connection."""
        if gate is not None and not gate.active:
            self._set(run, "waiting", "Waiting for a match")
            if not run.capture.skipped_frames:
                self._note(run, "waiting for a match (no match number on screen yet)")
        else:
            self._set(run, "reading", "Reading")

    async def _match_id(self, gate_image: bytes, min_digits: int) -> str:
        """The match number in the gate image, or "" when there is none (no match on screen)."""
        result = await self._engine.read(gate_image)
        longest = longest_digit_run(result.lines)
        return longest if len(longest) >= min_digits else ""

    async def _check_gate(self, run: _Run, gate: _GateState, image: bytes) -> None:
        """Look for the match number in ``image`` and start, keep or pause the match accordingly."""
        capture = run.capture
        capture.gate_checks += 1
        seen = await self._match_id(await self._cropped(image, gate.box), gate.config.min_digits)
        if not seen:
            gate.misses += 1
            if gate.active and gate.misses >= gate.config.misses:
                gate.active = False
                self._note(run, f"match {capture.match_id} off screen, paused")
                self._set(run, "waiting", "Waiting for a match")
            return
        gate.misses = 0
        same = SequenceMatcher(None, seen, capture.match_id).ratio() >= SAME_MATCH_SIMILARITY
        if not gate.active or not same:
            self._note(run, f"match {seen} on screen, reading")
            gate.active, capture.match_id = True, seen
            self._set(run, "reading", "Reading")

    def _show(self, run: _Run, image: bytes, at: datetime, sample: OcrCaptureSample | None) -> None:
        """Keep the frame for the live view; ``sample`` is None for a frame dropped without OCR."""
        run.frames_taken += 1
        if sample is None:
            run.frame = _Frame(seq=run.frames_taken, image=image, at=at, skipped=True)
        else:
            run.frame = _Frame(
                seq=run.frames_taken,
                image=image,
                at=at,
                n=sample.n,
                confidence=sample.confidence,
                lines=sample.lines,
                match=sample.match,
            )

    def _skip_frame(self, run: _Run, image: bytes) -> None:
        """Count a frame dropped without OCR because no match is on screen."""
        capture = run.capture
        capture.skipped_frames += 1
        capture.updated_at = datetime.now(UTC)
        self._show(run, image, capture.updated_at, None)

    async def _read_sample(self, run: _Run, image: bytes) -> OcrCaptureSample:
        """OCR the region image and log what was read as the capture's next sample."""
        capture = run.capture
        started = time.monotonic()
        result = await self._engine.read(image)
        assert run.samples is not None
        sample = OcrCaptureSample(
            n=len(run.samples) + 1,
            at=datetime.now(UTC),
            ocr_seconds=round(time.monotonic() - started, 3),
            confidence=result.confidence,
            lines=list(result.lines),
            match=capture.match_id,
        )
        run.samples.append(sample)
        self._show(run, image, sample.at, sample)
        capture.sample_count = sample.n
        capture.updated_at = sample.at
        self._append(run, CaptureLogEntry(kind="sample", text="", **sample.model_dump()))
        return sample

    # -- account lookups ------------------------------------------------------

    async def _live_lookup(self, run: _Run, entry: TrackedName, confidence: float) -> None:
        """Look up a name the running capture read often enough, then record, clip and publish."""
        try:
            lookup = await self._lookup(entry.name, entry.order, entry.line, "live")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("OCR capture lookup failed for a name")
            self._note(run, f"lookup {entry.name} failed: {type(exc).__name__}")
            return
        if run.capture.capture_id not in self._runs:
            return
        self._record(run, lookup)
        if run.capture.auto_clip:
            try:
                await self._auto_clip(run, lookup)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("OCR capture auto clip failed for a name")
                self._note(run, f"clip for {lookup.name} failed: {type(exc).__name__}")
        self._persist(run.capture)
        await self._publish(run, lookup, confidence)

    async def _lookup(self, name: str, order: str, line: str, source: str) -> NameLookup:
        sources = self._sources_factory(self._settings())
        accounts = await asyncio.gather(*(self._find_account(platform, name) for platform in sources.values()))
        return NameLookup(name=name, order=order, line=line, source=source, accounts=list(accounts))  # type: ignore[arg-type]

    async def _find_account(self, source: LiveStatusSource, name: str) -> AccountMatch:
        """Exact handle first; if there is no such channel, the platform's search (where it has one)."""
        async with self._lookup_slots:
            status = await source.check(name)
            how = "exact"
            if not status.found:
                lowered = name.lower()
                for hit in await source.search(name):
                    close = max(
                        SequenceMatcher(None, lowered, value.lower()).ratio()
                        for value in (hit.handle, hit.display_name or hit.handle)
                    )
                    if hit.found and close >= MATCH_SIMILARITY:
                        # Search results can lag, so confirm the live state with a direct check.
                        status, how = await source.check(hit.handle), "search"
                        break
        return AccountMatch(platform=source.platform, how=how, status=status)  # type: ignore[arg-type]

    def _record(self, run: _Run, lookup: NameLookup) -> None:
        """Add the lookup to the capture and note its result in the log."""
        capture = run.capture
        capture.lookups.append(lookup)
        capture.names_looked_up = len(capture.lookups)
        capture.live_found = sum(
            1 for known in capture.lookups if any(account.status.is_live for account in known.accounts)
        )
        states = ", ".join(
            f"{account.platform} {state_label(account.status)}"
            + (f" {account.status.url}" if account.status.found else "")
            for account in lookup.accounts
        )
        self._note(run, f"lookup {lookup.name}{_order_suffix(lookup)}: {states}")

    def _lookup_reading(self, capture: OcrCapture, lookup: NameLookup, confidence: float) -> OcrReading:
        """A lookup as an ``OcrReading``: the feed line, with the lookup results as its live checks."""
        how = "looked up while capturing" if lookup.source == "live" else "looked up by the search step"
        return OcrReading(
            reading_id=str(uuid4()),
            watch_id=capture.capture_id,
            platform=capture.platform,
            channel_login=capture.channel_login,
            session_id=f"{capture.channel_login}:{lookup.at.date().isoformat()}",
            captured_at=lookup.at,
            text=lookup.line or lookup.name,
            confidence=confidence,
            region=capture.region,
            agent_status="completed",
            agent_summary=f"Feed capture: {lookup.name}{_order_suffix(lookup)}, {how} by name.",
            live_checks=[account.status for account in lookup.accounts],
            updated_at=lookup.at,
        )

    async def _publish(self, run: _Run, lookup: NameLookup, confidence: float) -> None:
        """One ``OcrReading`` per lookup, to the recent buffer and through Kafka."""
        reading = self._lookup_reading(run.capture, lookup, confidence)
        if self._remember is not None:
            self._remember(reading)
        if self._publisher is None:
            return
        try:
            await self._publisher.publish(reading)
        except Exception:
            # A Kafka failure must not stop the capture; the lookup is in the capture file.
            logger.exception("Failed to publish OCR capture lookup %s to Kafka", reading.reading_id)

    # -- auto clip ------------------------------------------------------------

    async def _own_category(self, run: _Run) -> str:
        """The scanned channel's category, checked at most once per ``CATEGORY_TTL_SECONDS``."""
        capture = run.capture
        async with run.category_lock:
            now = time.monotonic()
            if run.category_at is None or now - run.category_at >= CATEGORY_TTL_SECONDS:
                source = self._sources_factory(self._settings()).get(capture.platform)
                status = await source.check(capture.channel_login) if source is not None else None
                capture.category = status.category.strip() if status is not None and status.is_live else ""
                run.category_at = now
        return capture.category

    async def _auto_clip(self, run: _Run, lookup: NameLookup) -> None:
        """Clip each account of ``lookup`` that is live in the scanned channel's category."""
        capture = run.capture
        live = [account for account in lookup.accounts if account.status.is_live]
        if not live or self._clip is None:
            return
        category = await self._own_category(run)
        for account in live:
            status = account.status
            if account.platform not in CLIP_PLATFORMS:
                account.clip_note = f"not clipped: {account.platform} clips are not supported"
            elif account.platform == capture.platform and status.handle.lower() == capture.channel_login.lower():
                account.clip_note = "not clipped: the scanned channel itself"
            elif not category:
                account.clip_note = f"not clipped: {capture.channel_login}'s category is unknown"
            elif status.category.strip().lower() != category.lower():
                account.clip_note = f"not clipped: streaming {status.category or 'no category'}, not {category}"
            else:
                origin = f"{lookup.name} seen in {capture.channel_login}'s stream ({category})"
                account.clip_job_id = self._clip(account.platform, status.handle, origin)
                account.clip_note = f"clipped: also live in {category}"
                capture.clips_started += 1
            self._note(run, f"clip {account.platform} {status.handle}: {account.clip_note}")

    # -- search step ----------------------------------------------------------

    def start_search(self, capture_id: str, request: CaptureSearchRequest) -> OcrCapture:
        """Look up the names the capture found (in the background); results join ``lookups``."""
        run = self._runs[capture_id]
        if run.capture.search_running:
            raise CaptureBusyError("A search is already running for this capture")
        run.capture.search_running = True
        self._spawn(run, self._search(run, request), f"ocr-capture-search-{capture_id}")
        return run.capture

    async def _search(self, run: _Run, request: CaptureSearchRequest) -> None:
        capture = run.capture
        try:
            wanted = _names_to_search(await self.analysis(capture.capture_id), request)
            known = {lookup.name.lower() for lookup in capture.lookups}
            todo = [item for item in wanted[: request.max_names] if item[0].lower() not in known]
            lookups = await asyncio.gather(*(self._lookup(name, order, line, "search") for name, order, line in todo))
            if capture.capture_id not in self._runs:
                return
            for lookup in lookups:
                self._record(run, lookup)
            found = sum(1 for lookup in lookups for account in lookup.accounts if account.status.found)
            live = sum(1 for lookup in lookups for account in lookup.accounts if account.status.is_live)
            skipped = min(len(wanted), request.max_names) - len(todo)
            self._note(
                run,
                f"search: {len(todo)} names looked up ({skipped} already known), "
                f"{found} channels found, {live} live",
            )
            for lookup in lookups:
                await self._publish(run, lookup, 0.0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("OCR capture search failed for %s", capture.capture_id)
            self._note(run, f"search failed: {type(exc).__name__}")
        finally:
            capture.search_running = False
            capture.updated_at = datetime.now(UTC)
            if capture.capture_id in self._runs:
                self._persist(capture)

    # -- agent step -----------------------------------------------------------

    def start_agent(self, capture_id: str) -> OcrCapture:
        """Hand the recurring lines to the lookup agent (in the background)."""
        run = self._runs[capture_id]
        if run.capture.agent_status == "pending":
            raise CaptureBusyError("The agent is already running for this capture")
        capture = run.capture
        capture.agent_status = "pending"
        capture.agent_summary, capture.agent_checks, capture.agent_error = "", [], ""
        self._spawn(run, self._agent(run), f"ocr-capture-agent-{capture_id}")
        return capture

    async def _agent(self, run: _Run) -> None:
        capture = run.capture
        # What the capture is left with if the task is cancelled mid-run.
        outcome = AgentOutcome(status="failed", error="CancelledError")
        try:
            lines = recurring_lines(await self._samples(run), MAX_TEXT_CHARS)
            if not lines:
                outcome = AgentOutcome(status="skipped", summary="No recurring lines to send yet.")
            else:
                agent = self._agent_factory(self._settings())
                outcome = await agent.run("\n".join(lines), capture.hint, capture.channel_login)
                self._note(run, f"agent {outcome.status}: {len(lines)} lines sent, {len(outcome.checks)} checks")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("OCR capture agent failed for %s", capture.capture_id)
            outcome = AgentOutcome(status="failed", error=type(exc).__name__)
        finally:
            capture.agent_status = outcome.status if outcome.status != "pending" else "failed"
            capture.agent_summary = outcome.summary
            capture.agent_checks = outcome.checks
            capture.agent_model = outcome.model
            capture.agent_error = outcome.error
            capture.updated_at = datetime.now(UTC)
            if capture.capture_id in self._runs:
                self._persist(capture)

    # -- stream and image helpers ---------------------------------------------

    async def _stream_url(self, platform: str, channel_login: str, settings: Settings) -> str:
        return await self._resolve(
            live_page_url(platform, channel_login),
            settings.ocr_capture_stream_quality,
            settings.ocr_resolve_timeout_seconds,
        )

    async def _cropped(self, image: bytes, box: Box) -> bytes:
        return await asyncio.to_thread(self._crop, image, box)

    # -- storage --------------------------------------------------------------

    def _persist(self, capture: OcrCapture) -> None:
        self._store.save(capture)

    def _append(self, run: _Run, entry: CaptureLogEntry) -> None:
        if run.log is not None:
            run.log.append(entry)
        self._store.append_log(run.capture.capture_id, entry)

    def _note(self, run: _Run, text: str) -> None:
        self._append(run, CaptureLogEntry(kind="note", at=datetime.now(UTC), text=text))

    async def _entries(self, run: _Run) -> list[CaptureLogEntry]:
        return await asyncio.to_thread(self._store.read_log, run.capture.capture_id)

    async def _samples(self, run: _Run) -> list[OcrCaptureSample]:
        if run.samples is not None:
            return list(run.samples)
        return samples_of(await self._entries(run))

    # -- background tasks -----------------------------------------------------

    def _spawn(self, run: _Run, coroutine: Awaitable[None], name: str) -> None:
        """Run a lookup, search or agent step beside the capture, tied to its run."""
        task = asyncio.ensure_future(coroutine)
        task.set_name(name)
        run.side_tasks.add(task)
        task.add_done_callback(run.side_tasks.discard)

    async def _cancel_side_tasks(self, run: _Run) -> None:
        await cancel_and_wait([task for task in run.side_tasks if not task.done()])

    async def _cancel(self, run: _Run) -> None:
        tasks = [task for task in (run.task, *run.side_tasks) if task is not None and not task.done()]
        await cancel_and_wait(tasks)
