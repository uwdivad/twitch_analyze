"""VOD chat-peak analysis: fetch -> Kafka -> ClickHouse catch-up -> peak detection -> labels.

The deterministic math (bucket sizing, peak detection, heuristic labels) lives in
``app.services.vod_peaks``. This module holds the two services around it:

- ``VodAnalysisService`` drives one VOD through the pipeline and records progress on
  an in-memory ``VodAnalysisJob``. Chat replay comments go through the normal Kafka
  topic and ClickHouse consumer worker; analysis then reads them back from ClickHouse.
- ``VodLabelService`` optionally asks OpenAI for short peak titles, mirroring
  ``SummaryService``.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from openai import OpenAI

from app.core.config import Settings
from app.core.metrics import CHAT_MESSAGES_INGESTED
from app.ingestion.vod_replay import normalize_comment
from app.models.chat import ChatMessage
from app.models.vod import VodAnalysis, VodAnalysisJob, VodMetadata, VodPeak, vod_session_id

# The pure peak math lives in vod_peaks; these names stay importable from here.
from app.services.vod_peaks import (  # noqa: F401
    BUCKET_CHOICES,
    STOPWORDS,
    PeakCandidate,
    build_peak_label,
    choose_bucket_seconds,
    detect_peaks,
    format_offset,
    moving_average,
    rolling_mad,
    rolling_median,
)

logger = logging.getLogger(__name__)

MAX_SAMPLE_MESSAGES = 20
FLUSH_EVERY_PAGES = 50
VOD_METRIC_SOURCE = "twitch_vod"
# Error prefix of the only failure after which the full chat replay is known to be in
# Kafka; a re-run may then skip the fetch (see routes.analyze_vod).
CATCHUP_ERROR_PREFIX = "ClickHouse consumer did not catch up"
# A stable stored count is accepted only when it is at least this share of the expected count.
STABLE_ACCEPT_RATIO = 0.98


# ---------------------------------------------------------------------------
# Collaborator protocols (tests use fakes)
# ---------------------------------------------------------------------------


class VodGqlClient(Protocol):
    async def fetch_video(self, video_id: str) -> VodMetadata: ...

    def iter_comment_pages(self, video_id: str) -> AsyncIterator[list[dict]]: ...


GqlFactory = Callable[[], AbstractAsyncContextManager[Any]]
NormalizeFn = Callable[[dict, VodMetadata], ChatMessage | None]
SleepFn = Callable[[float], Awaitable[Any]]


class _VodFailure(Exception):
    """Expected pipeline failure with a user-facing message."""

    def __init__(self, message: str, *, message_count: int = 0) -> None:
        super().__init__(message)
        # Stored on the failed analysis row (the fetched/expected count for catch-up failures).
        self.message_count = message_count


class VodNotFoundError(Exception):
    """No completed VOD analysis exists for the requested video."""


class VodNoPeaksError(Exception):
    """The completed VOD analysis has no peaks to label."""


def _default_normalize(node: dict, video: VodMetadata) -> ChatMessage | None:
    return normalize_comment(node, video)


def _sanitized_error(exc: Exception, *, fetching: bool) -> str:
    """Job/row error text for an unexpected exception."""
    if fetching and isinstance(exc, RuntimeError):
        # The GQL client raises RuntimeError with safe, user-meaningful text.
        return f"Twitch chat replay fetch failed: {str(exc)[:200]}"
    # Full detail stays in server logs; the job and stored row get a sanitized
    # error (same precedent as timed transcription jobs).
    return type(exc).__name__


def _analysis_row(
    video: VodMetadata,
    *,
    duration_seconds: int,
    bucket_seconds: int,
    message_count: int,
    unique_chatter_count: int,
    status: str,
    error: str = "",
    peaks: list[VodPeak] | None = None,
) -> VodAnalysis:
    """The ``vod_analyses`` row for ``video``, stamped with the current time."""
    now = datetime.now(UTC)
    return VodAnalysis(
        video_id=video.video_id,
        channel_id=video.channel_id,
        channel_login=video.channel_login,
        channel_display_name=video.channel_display_name,
        title=video.title,
        video_created_at=video.created_at,
        duration_seconds=duration_seconds,
        bucket_seconds=bucket_seconds,
        message_count=message_count,
        unique_chatter_count=unique_chatter_count,
        status=status,
        error=error,
        peaks=peaks or [],
        analyzed_at=now,
        updated_at=now,
    )


# ---------------------------------------------------------------------------
# Analysis pipeline
# ---------------------------------------------------------------------------


class VodAnalysisService:
    def __init__(
        self,
        *,
        clickhouse: Any,
        kafka: Any,
        gql_factory: GqlFactory,
        settings: Settings,
        jobs: dict[str, VodAnalysisJob],
        normalize: NormalizeFn | None = None,
        sleep: SleepFn | None = None,
    ) -> None:
        self._clickhouse = clickhouse
        self._kafka = kafka
        self._gql_factory = gql_factory
        self._settings = settings
        self._jobs = jobs
        self._normalize = normalize or _default_normalize
        self._sleep = sleep or asyncio.sleep

    # -- job bookkeeping ----------------------------------------------------

    def _update(self, video_id: str, **changes: Any) -> VodAnalysisJob:
        now = datetime.now(UTC)
        current = self._jobs.get(video_id)
        if current is None:
            current = VodAnalysisJob(video_id=video_id, status="queued", started_at=now, updated_at=now)
        updated = current.model_copy(update={**changes, "updated_at": now})
        self._jobs[video_id] = updated
        return updated

    async def _flush(self) -> None:
        result = self._kafka.flush()
        if inspect.isawaitable(result):
            await result

    # -- entry point --------------------------------------------------------

    async def run(self, video_id: str, *, skip_fetch: bool = False) -> None:
        """Run the whole pipeline for one VOD. Never raises (except on cancellation)."""
        # Both are read by the error handlers: without metadata no failed row can be
        # stored, and GQL errors are only shown to the user while fetching.
        video: VodMetadata | None = None
        fetching = True
        logger.info("VOD analysis for %s started%s", video_id, " (skipping fetch)" if skip_fetch else "")
        try:
            # Stage 1: metadata, then the chat replay into Kafka (unless it is already there).
            self._update(video_id, status="fetching", detail="Loading VOD metadata", error="")
            async with self._gql_factory() as gql:
                try:
                    video = await gql.fetch_video(video_id)
                except ValueError as exc:
                    raise _VodFailure("VOD not found or unavailable") from exc
                self._update(video_id, duration_seconds=video.duration_seconds)
                if skip_fetch:
                    expected = await self._previous_expected_count(video_id)
                else:
                    expected = await self._fetch_and_publish(gql, video)
            fetching = False

            # Stage 2: the consumer worker writes the comments to ClickHouse.
            session_id = vod_session_id(video_id)
            stored = await self._wait_for_catchup(video_id, session_id, expected=expected)

            # Stage 3: read the activity back from ClickHouse and store the analysis.
            self._update(video_id, status="analyzing", detail="Detecting chat peaks")
            analysis = await self._analyze(video)
            await self._clickhouse.upsert_vod_analysis(analysis)
            logger.info(
                "VOD analysis for %s completed: %s peaks from %s messages",
                video_id, len(analysis.peaks), analysis.message_count,
            )
            self._update(
                video_id,
                status="completed",
                stored_comments=stored,
                detail=f"{len(analysis.peaks)} peaks from {analysis.message_count} messages",
            )
        except asyncio.CancelledError:
            logger.info("VOD analysis for %s cancelled", video_id)
            self._update(video_id, status="failed", error="Cancelled", detail="Job cancelled")
            raise
        except _VodFailure as exc:
            logger.warning("VOD analysis for %s failed: %s", video_id, exc)
            await self._fail(video_id, video, str(exc), message_count=exc.message_count)
        except Exception as exc:
            logger.exception("VOD analysis for %s failed", video_id)
            await self._fail(video_id, video, _sanitized_error(exc, fetching=fetching))

    async def _previous_expected_count(self, video_id: str) -> int | None:
        """Expected row count for a skip-fetch re-run: the catch-up failure row's count."""
        try:
            previous = await self._clickhouse.get_vod_analysis(video_id)
        except Exception:
            logger.warning("Failed to load previous VOD analysis for %s", video_id, exc_info=True)
            previous = None
        if previous is not None and previous.message_count > 0:
            return previous.message_count
        return None

    async def _completed_analysis_exists(self, video_id: str) -> bool:
        try:
            existing = await self._clickhouse.get_vod_analysis(video_id)
        except Exception:
            logger.warning("Failed to check existing VOD analysis for %s", video_id, exc_info=True)
            return False
        return existing is not None and existing.status == "completed"

    async def _fail(self, video_id: str, video: VodMetadata | None, error: str, *, message_count: int = 0) -> None:
        self._update(video_id, status="failed", error=error, detail="Analysis failed")
        if video is None:
            return
        if await self._completed_analysis_exists(video_id):
            # A failed (e.g. forced) re-run must not hide a good stored analysis; the
            # failure is reported through the in-memory job only.
            return
        failed = _analysis_row(
            video,
            duration_seconds=video.duration_seconds,
            bucket_seconds=choose_bucket_seconds(video.duration_seconds, self._settings.vod_max_buckets),
            message_count=message_count,
            unique_chatter_count=0,
            status="failed",
            error=error,
        )
        try:
            await self._clickhouse.upsert_vod_analysis(failed)
        except Exception:
            logger.exception("Failed to store failed VOD analysis row for %s", video_id)

    # -- stage 1: fetch + publish ---------------------------------------------

    async def _fetch_and_publish(self, gql: VodGqlClient, video: VodMetadata) -> int:
        video_id = video.video_id
        max_comments = self._settings.vod_max_comments
        pages = 0
        fetched = 0
        last_offset = 0
        self._update(video_id, detail="Fetching chat replay")
        async for page in gql.iter_comment_pages(video_id):
            pages += 1
            for node in page:
                message = self._normalize(node, video)
                if message is None:
                    continue
                if fetched >= max_comments:
                    # Stop at the first comment over the limit, before publishing it, so
                    # an oversized VOD never puts more than the limit on the topic.
                    self._update(
                        video_id,
                        pages_fetched=pages,
                        fetched_comments=fetched,
                        last_offset_seconds=last_offset,
                    )
                    await self._flush()
                    raise _VodFailure(f"VOD has more than {max_comments} chat comments")
                await self._kafka.publish(message)
                CHAT_MESSAGES_INGESTED.labels(source=VOD_METRIC_SOURCE, channel=message.channel_login).inc()
                fetched += 1
                offset = int((message.event_ts - video.created_at).total_seconds())
                last_offset = max(last_offset, offset)
            self._update(
                video_id,
                pages_fetched=pages,
                fetched_comments=fetched,
                last_offset_seconds=last_offset,
            )
            if pages % FLUSH_EVERY_PAGES == 0:
                await self._flush()
        await self._flush()
        return fetched

    # -- stage 2: wait for the ClickHouse consumer ----------------------------

    async def _wait_for_catchup(self, video_id: str, session_id: str, *, expected: int | None) -> int:
        settings = self._settings
        self._update(video_id, status="ingesting", detail="Waiting for ClickHouse consumer")
        if expected is None:
            # Skip-fetch without a recorded expected count: whatever is stored is all we have.
            stored = await self._clickhouse.vod_message_count(session_id)
            self._update(video_id, stored_comments=stored)
            return stored

        poll_seconds = max(settings.vod_catchup_poll_seconds, 0.0)
        timeout = settings.vod_catchup_timeout_seconds
        started = time.monotonic()
        waited = 0.0
        last: int | None = None
        stable = 0
        while True:
            stored = await self._clickhouse.vod_message_count(session_id)
            self._update(video_id, stored_comments=stored)
            if stored >= expected:
                return stored
            if stored == last and stored > 0:
                stable += 1
            else:
                stable = 0
            last = stored
            if stable >= settings.vod_catchup_stable_polls and stored >= STABLE_ACCEPT_RATIO * expected:
                # ReplacingMergeTree dedup (or dropped duplicates) can leave slightly fewer
                # rows than fetched comments; accept a near-complete count once it stops
                # moving. A count stalled well below that is a stuck consumer: keep waiting.
                return stored
            if waited >= timeout or time.monotonic() - started >= timeout:
                raise _VodFailure(
                    f"{CATCHUP_ERROR_PREFIX} (stored {stored} of {expected})",
                    message_count=expected,
                )
            await self._sleep(poll_seconds)
            waited += poll_seconds

    # -- stage 3: analyze ----------------------------------------------------

    async def _analyze(self, video: VodMetadata) -> VodAnalysis:
        settings = self._settings
        session_id = vod_session_id(video.video_id)
        duration = max(video.duration_seconds, 0)
        bucket = choose_bucket_seconds(duration, settings.vod_max_buckets)
        buckets = await self._clickhouse.vod_activity(
            session_id=session_id,
            created_at=video.created_at,
            duration_seconds=duration,
            bucket_seconds=bucket,
        )
        counts = [item.message_count for item in buckets]
        candidates = detect_peaks(counts, bucket, max_peaks=settings.vod_max_peaks)

        peaks = [
            await self._describe_peak(peak_id, candidate, video, bucket=bucket, duration=duration)
            for peak_id, candidate in enumerate(candidates, start=1)
        ]

        # Whole-VOD totals come from the same query as a peak's context, with the
        # top lists and samples cut down to one row.
        total_count, total_unique, *_ = await self._clickhouse.vod_peak_context(
            session_id=session_id,
            window_start=video.created_at,
            window_end=video.created_at + timedelta(seconds=duration),
            top_limit=1,
            token_limit=1,
            sample_limit=1,
        )
        return _analysis_row(
            video,
            duration_seconds=duration,
            bucket_seconds=bucket,
            message_count=total_count,
            unique_chatter_count=total_unique,
            status="completed",
            peaks=peaks,
        )

    async def _describe_peak(
        self, peak_id: int, candidate: PeakCandidate, video: VodMetadata, *, bucket: int, duration: int
    ) -> VodPeak:
        """Turn a bucket-index candidate into a ``VodPeak`` with its chat context."""
        start_s = candidate.start_index * bucket
        end_s = candidate.end_index * bucket
        if duration > 0:
            # The last bucket can run past the end of the VOD.
            end_s = max(min(end_s, duration), start_s + 1)
        count, _unique, emotes, tokens, samples = await self._clickhouse.vod_peak_context(
            session_id=vod_session_id(video.video_id),
            window_start=video.created_at + timedelta(seconds=start_s),
            window_end=video.created_at + timedelta(seconds=end_s),
        )
        mps = candidate.peak_count / bucket
        return VodPeak(
            peak_id=peak_id,
            start_seconds=start_s,
            end_seconds=end_s,
            peak_seconds=candidate.index * bucket,
            message_count=count,
            peak_bucket_count=candidate.peak_count,
            messages_per_second=round(mps, 2),
            score=round(candidate.score, 2),
            baseline=round(candidate.baseline, 2),
            top_emotes=list(emotes),
            top_tokens=list(tokens),
            sample_messages=list(samples)[:MAX_SAMPLE_MESSAGES],
            label=build_peak_label(emotes, tokens, mps),
        )


# ---------------------------------------------------------------------------
# Optional AI peak titles
# ---------------------------------------------------------------------------

_FENCE_RE = re.compile(r"^\s*```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL)
MAX_TITLE_LENGTH = 80


def _parse_titles(text: str, valid_ids: set[int] | None = None) -> dict[int, str]:
    """Parse ``{"titles": [{"peak_id": 1, "title": "..."}]}``; returns {} on garbage."""
    if not text:
        return {}
    body = text.strip()
    match = _FENCE_RE.match(body)
    if match:
        body = match.group(1).strip()
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return {}
        try:
            payload = json.loads(body[start : end + 1])
        except ValueError:
            return {}
    if not isinstance(payload, dict) or not isinstance(payload.get("titles"), list):
        return {}
    titles: dict[int, str] = {}
    for item in payload["titles"]:
        if not isinstance(item, dict):
            continue
        peak_id = item.get("peak_id")
        title = item.get("title")
        if isinstance(peak_id, bool) or not isinstance(title, str):
            continue
        if isinstance(peak_id, str) and peak_id.strip().isdigit():
            peak_id = int(peak_id.strip())
        if not isinstance(peak_id, int):
            continue
        if valid_ids is not None and peak_id not in valid_ids:
            continue
        cleaned = " ".join(title.split())[:MAX_TITLE_LENGTH].strip()
        if cleaned:
            titles[peak_id] = cleaned
    return titles


class VodLabelService:
    def __init__(
        self,
        *,
        clickhouse: Any,
        api_key: str,
        model: str,
        timeout_seconds: float = 60.0,
    ) -> None:
        self._clickhouse = clickhouse
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds

    async def label(self, video_id: str) -> VodAnalysis:
        if not self._api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured")

        analysis = await self._clickhouse.get_vod_analysis(video_id)
        if analysis is None or analysis.status != "completed":
            raise VodNotFoundError("No completed analysis found for that VOD")
        if not analysis.peaks:
            raise VodNoPeaksError("The analysis has no peaks to label")

        text = await asyncio.to_thread(self._call_openai, analysis)
        titles = _parse_titles(text, {peak.peak_id for peak in analysis.peaks})
        if not titles:
            logger.warning("OpenAI returned no usable peak titles for VOD %s", video_id)
            return analysis

        peaks = [
            peak.model_copy(update={"title": titles[peak.peak_id]}) if peak.peak_id in titles else peak
            for peak in analysis.peaks
        ]
        updated = analysis.model_copy(
            update={"peaks": peaks, "label_model": self._model, "updated_at": datetime.now(UTC)}
        )
        # The OpenAI call can take a while; if the VOD was re-analyzed meanwhile, the
        # titles belong to stale peaks, so keep the newer row untouched.
        current = await self._clickhouse.get_vod_analysis(video_id)
        if current is None or current.analyzed_at != analysis.analyzed_at:
            logger.warning("VOD %s was re-analyzed while labeling; discarding peak titles", video_id)
            return current if current is not None else analysis
        await self._clickhouse.upsert_vod_analysis(updated)
        return updated

    def _call_openai(self, analysis: VodAnalysis) -> str:
        client = OpenAI(api_key=self._api_key, timeout=self._timeout_seconds)
        response = client.responses.create(
            model=self._model,
            input=[
                {
                    "role": "system",
                    "content": (
                        "You title chat-activity peaks from a Twitch VOD for a dashboard. "
                        "Be concise and concrete, and avoid inventing facts that are not supported by the provided chat data."
                    ),
                },
                {"role": "user", "content": self._prompt(analysis)},
            ],
        )
        return response.output_text

    def _prompt(self, analysis: VodAnalysis) -> str:
        sections: list[str] = []
        for peak in analysis.peaks:
            emotes = ", ".join(f"{item.value} ({item.count})" for item in peak.top_emotes) or "none"
            words = ", ".join(f"{item.value} ({item.count})" for item in peak.top_tokens) or "none"
            samples = "\n".join(f"  - {line}" for line in peak.sample_messages[:MAX_SAMPLE_MESSAGES]) or "  - (none)"
            sections.append(
                f"#{peak.peak_id} at {format_offset(peak.peak_seconds)}, "
                f"{peak.messages_per_second:g} msg/s\n"
                f"Emotes: {emotes}\n"
                f"Words: {words}\n"
                f"Sample messages:\n{samples}"
            )
        peaks_text = "\n\n".join(sections)
        return f"""
Give each chat peak below a short title (at most 6 words) describing what chat reacted to.
Base titles only on the emotes, words and messages shown; do not invent events, names or facts.

VOD: {analysis.title}
Channel: {analysis.channel_login}

{peaks_text}

Respond with JSON only, exactly in this shape:
{{"titles": [{{"peak_id": 1, "title": "..."}}]}}
""".strip()
