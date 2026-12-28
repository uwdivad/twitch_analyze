"""Shared route dependencies: auth, feature guards, app-state getters and job pruning."""

import secrets
from collections.abc import Callable
from typing import Any

from fastapi import Depends, Header, HTTPException, Request

from app.core.config import Settings, get_settings
from app.ingestion.live_vod import TwitchLiveVodSource, parse_channel_reference
from app.ingestion.vod_replay import TwitchGqlClient, parse_vod_reference
from app.models.chat import TranscriptionJob
from app.models.clips import ClipJob
from app.models.vod import VodAnalysisJob
from app.services.clips import ClipService
from app.services.ocr_capture import OcrCaptureManager
from app.services.ocr_watch import OcrWatchManager
from app.services.stream_status import StreamStatusService
from app.services.summaries import SummaryService
from app.services.vod_analysis import VodAnalysisService, VodLabelService
from app.storage.clickhouse import ClickHouseRepository
from app.storage.realtime import RealtimeHub

# Maximum number of finished (non-running) transcription jobs kept in memory.
MAX_FINISHED_TRANSCRIPTION_JOBS = 50


# ---------------------------------------------------------------------------
# Auth and feature guards
# ---------------------------------------------------------------------------


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    settings: Settings = Depends(get_settings),
) -> None:
    """Optional API auth: enforced only when API_AUTH_TOKEN is configured."""
    token = settings.api_auth_token
    if not token:
        return
    provided = x_api_key or ""
    if not secrets.compare_digest(provided.encode("utf-8"), token.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def require_feature(flag: str, label: str) -> Callable[..., None]:
    """Route dependency rejecting requests while a feature flag is turned off."""

    def dependency(settings: Settings = Depends(get_settings)) -> None:
        if not getattr(settings, flag):
            raise HTTPException(status_code=403, detail=f"Feature turned off in Settings: {label}")

    return dependency


# One guard object shared by the OCR watch and OCR capture routes.
_OCR_FEATURE = require_feature("enable_ocr", "Stream OCR")


def current_settings() -> Settings:
    """Settings for route code that calls ``get_settings()`` itself instead of using ``Depends``.

    Resolved through the ``app.api.routes`` package at call time, so replacing
    ``app.api.routes.get_settings`` (as the tests do) still reaches every route module.
    """
    from app.api import routes

    return routes.get_settings()


# ---------------------------------------------------------------------------
# Job bookkeeping
# ---------------------------------------------------------------------------


def _prune_finished_jobs(
    jobs: dict[str, TranscriptionJob] | dict[str, VodAnalysisJob] | dict[str, ClipJob],
    max_finished: int = MAX_FINISHED_TRANSCRIPTION_JOBS,
    active_statuses: frozenset[str] = frozenset({"running"}),
    finished_statuses: frozenset[str] | None = None,
) -> None:
    """Keep at most `max_finished` finished jobs, evicting the oldest first.

    A job counts as finished when its status is not active, or, if
    ``finished_statuses`` is given, only when its status is one of those.
    """
    if finished_statuses is None:
        finished = [job_id for job_id, job in jobs.items() if job.status not in active_statuses]
    else:
        finished = [job_id for job_id, job in jobs.items() if job.status in finished_statuses]
    excess = len(finished) - max_finished
    if excess <= 0:
        return
    for job_id in finished[:excess]:
        jobs.pop(job_id, None)


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def get_clickhouse(request: Request) -> ClickHouseRepository:
    return request.app.state.clickhouse


def get_hub(request: Request) -> RealtimeHub:
    return request.app.state.realtime_hub


# ---------------------------------------------------------------------------
# Services
# ---------------------------------------------------------------------------


def get_summary_service(
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
    settings: Settings = Depends(get_settings),
) -> SummaryService:
    return SummaryService(
        clickhouse=clickhouse,
        api_key=settings.openai_api_key,
        model=settings.openai_summary_model,
        max_messages=settings.openai_summary_max_messages,
        timeout_seconds=settings.openai_timeout_seconds,
    )


def _default_parse_vod_reference(value: str) -> str:
    return parse_vod_reference(value)


def get_vod_reference_parser() -> Callable[[str], str]:
    return _default_parse_vod_reference


def _gql_client_factory(settings: Settings) -> Callable[[], Any]:
    def factory() -> Any:
        return TwitchGqlClient(
            url=settings.twitch_gql_url,
            client_id=settings.twitch_gql_client_id,
            comments_query_hash=settings.twitch_gql_comments_query_hash,
            max_retries=settings.vod_fetch_max_retries,
            page_delay_seconds=settings.vod_fetch_page_delay_seconds,
        )

    return factory


def get_vod_service(
    request: Request,
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
    settings: Settings = Depends(get_settings),
) -> VodAnalysisService:
    # The shared producer's flush() lets the service wait until every replayed
    # comment is acknowledged by Kafka before it waits for the consumer.
    return VodAnalysisService(
        clickhouse=clickhouse,
        kafka=request.app.state.kafka,
        gql_factory=_gql_client_factory(settings),
        settings=settings,
        jobs=request.app.state.vod_jobs,
    )


def get_vod_label_service(
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
    settings: Settings = Depends(get_settings),
) -> VodLabelService:
    return VodLabelService(
        clickhouse=clickhouse,
        api_key=settings.openai_api_key,
        model=settings.openai_vod_label_model or settings.openai_summary_model,
        timeout_seconds=settings.openai_timeout_seconds,
    )


def get_clip_service(request: Request, settings: Settings = Depends(get_settings)) -> ClipService:
    return ClipService(
        settings=settings,
        jobs=request.app.state.clip_jobs,
        sources={"twitch": TwitchLiveVodSource(_gql_client_factory(settings))},
    )


def get_stream_status_service(request: Request) -> StreamStatusService:
    return request.app.state.stream_status


def get_ocr_manager(request: Request) -> OcrWatchManager:
    manager = getattr(request.app.state, "ocr", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Stream OCR is not available")
    return manager


def get_ocr_capture_manager(request: Request) -> OcrCaptureManager:
    manager = getattr(request.app.state, "ocr_captures", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="OCR feed captures are not available")
    return manager


# ---------------------------------------------------------------------------
# Channel references
# ---------------------------------------------------------------------------


def _default_parse_channel_reference(value: str) -> str:
    return parse_channel_reference(value)


def get_channel_reference_parser() -> Callable[[str], str]:
    return _default_parse_channel_reference


def parse_channel_or_400(parse_channel: Callable[[str], str], value: str) -> str:
    try:
        return parse_channel(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid channel name or Twitch channel URL") from exc
