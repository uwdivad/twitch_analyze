import asyncio
import logging
import math
import secrets
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from app.core import runtime_settings
from app.core.config import Settings, get_settings
from app.ingestion.live_vod import TwitchLiveVodSource, parse_channel_reference
from app.ingestion.vod_replay import TwitchGqlClient, parse_vod_reference
from app.models.chat import (
    ChannelInfo,
    ChatMessage,
    ChatSummary,
    GenerateSummaryRequest,
    InsertResult,
    MessageTotal,
    SummaryContext,
    TopItem,
    StartTranscriptionRequest,
    TranscriptionJob,
    VolumePoint,
)
from app.ingestion.media_tools import ToolFailure
from app.models.clips import ACTIVE_CLIP_STATUSES, ClipJob, CreateClipRequest
from app.models.ocr import (
    CreateOcrWatchRequest,
    OcrPreview,
    OcrPreviewRequest,
    OcrReading,
    OcrSnapshotRequest,
    OcrWatchState,
    UpdateOcrWatchRequest,
)
from app.models.ocr_capture import (
    CaptureSearchRequest,
    CreateOcrCaptureRequest,
    OcrCapture,
    OcrCaptureAnalysis,
    OcrCaptureDetail,
    OcrCaptureFrame,
    OcrCapturePreview,
    OcrCapturePreviewRequest,
)
from app.services.ocr_capture import (
    CaptureBusyError,
    CaptureLimitError,
    CaptureTooLongError,
    OcrCaptureManager,
)
from app.services.ocr_watch import OcrWatchManager, WatchLimitError, merge_readings
from app.models.vod import (
    ACTIVE_VOD_STATUSES,
    AnalyzeVodRequest,
    VodActivity,
    VodAnalysis,
    VodAnalysisJob,
    VodAnalysisResponse,
)
from app.models.settings import SettingsResponse, SettingsUpdate
from app.models.streams import StreamStatusResponse
from app.services.clips import ClipService
from app.services.stream_status import StreamStatusService
from app.services.summaries import SummaryService
from app.services.vod_analysis import (
    CATCHUP_ERROR_PREFIX,
    VodAnalysisService,
    VodLabelService,
    VodNoPeaksError,
    VodNotFoundError,
    vod_session_id,
)
from app.services.vod_export import VodExportFormat, build_vod_export, export_filename, vod_peaks_csv
from app.storage.clickhouse import ClickHouseRepository
from app.storage.realtime import RealtimeHub
from app.workers.audio_capture import AudioCaptureWorker

router = APIRouter()
logger = logging.getLogger(__name__)

# Maximum number of ChatMessage entries accepted in a single POST /api/messages call.
MAX_MESSAGE_BATCH_SIZE = 500
# Maximum number of finished (non-running) transcription jobs kept in memory.
MAX_FINISHED_TRANSCRIPTION_JOBS = 50
# Maximum number of finished VOD analysis jobs kept in memory.
MAX_FINISHED_VOD_JOBS = 50
# Maximum number of failed clip jobs kept in memory (completed ones are backed by files).
MAX_FAILED_CLIP_JOBS = 50
# Upper bound on buckets returned by the VOD activity endpoint when a caller picks a small bucket.
MAX_VOD_ACTIVITY_BUCKETS = 3600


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


def get_clickhouse(request: Request) -> ClickHouseRepository:
    return request.app.state.clickhouse


def get_hub(request: Request) -> RealtimeHub:
    return request.app.state.realtime_hub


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


def _default_parse_channel_reference(value: str) -> str:
    return parse_channel_reference(value)


def get_channel_reference_parser() -> Callable[[str], str]:
    return _default_parse_channel_reference


def get_clip_service(request: Request, settings: Settings = Depends(get_settings)) -> ClipService:
    return ClipService(
        settings=settings,
        jobs=request.app.state.clip_jobs,
        sources={"twitch": TwitchLiveVodSource(_gql_client_factory(settings))},
    )


def get_stream_status_service(request: Request) -> StreamStatusService:
    return request.app.state.stream_status


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def _settings_response(request: Request, **extra: Any) -> SettingsResponse:
    settings = get_settings()
    return SettingsResponse(
        groups=list(runtime_settings.GROUPS),
        settings=runtime_settings.describe(
            settings,
            overrides=runtime_settings.read_overrides(settings.settings_overrides_file),
            startup=getattr(request.app.state, "startup_settings", None),
            base=Settings(),
        ),
        features=runtime_settings.feature_flags(settings),
        overrides_file=settings.settings_overrides_file,
        **extra,
    )


@router.get("/api/features", response_model=dict[str, bool])
async def features(settings: Settings = Depends(get_settings)) -> dict[str, bool]:
    return runtime_settings.feature_flags(settings)


@router.get("/api/settings", response_model=SettingsResponse, dependencies=[Depends(require_api_key)])
async def read_settings(request: Request) -> SettingsResponse:
    return _settings_response(request)


@router.put("/api/settings", response_model=SettingsResponse, dependencies=[Depends(require_api_key)])
async def update_settings(request: Request, payload: SettingsUpdate) -> SettingsResponse:
    try:
        changed = runtime_settings.save_overrides(payload.values)
    except runtime_settings.SettingsUpdateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        logger.exception("Failed to write settings overrides")
        raise HTTPException(status_code=500, detail="Failed to save settings") from exc

    ingestion = getattr(request.app.state, "ingestion", None)
    restart_ingestion = ingestion is not None and bool(changed & runtime_settings.INGESTION_SETTINGS)
    if restart_ingestion:
        await ingestion.restart(get_settings())
    if changed:
        logger.info("Settings updated: %s", ", ".join(sorted(changed)))
    return _settings_response(request, changed=sorted(changed), ingestion_restarted=restart_ingestion)


@router.get("/api/channels", response_model=list[ChannelInfo])
async def channels(request: Request) -> list[ChannelInfo]:
    return list(request.app.state.channels.values())


@router.post(
    "/api/transcriptions/start",
    response_model=TranscriptionJob,
    dependencies=[Depends(require_api_key), Depends(require_feature("enable_transcription", "Transcription"))],
)
async def start_transcription(request: Request, payload: StartTranscriptionRequest) -> TranscriptionJob:
    settings = get_settings()
    if not settings.openai_api_key:
        raise HTTPException(status_code=503, detail="OPENAI_API_KEY is required for transcription")

    running_jobs = len(request.app.state.transcription_tasks)
    if running_jobs >= settings.transcription_max_concurrent_jobs:
        raise HTTPException(status_code=429, detail="Too many concurrent transcription jobs")

    channel_login = payload.channel.lower()
    duration_seconds = payload.duration_minutes * 60
    started_at = datetime.now(UTC)
    job = TranscriptionJob(
        job_id=str(uuid.uuid4()),
        channel_login=channel_login,
        duration_seconds=duration_seconds,
        status="running",
        started_at=started_at,
        ends_at=started_at + timedelta(seconds=duration_seconds),
    )
    request.app.state.transcription_jobs[job.job_id] = job

    async def run_job() -> None:
        worker = AudioCaptureWorker()
        try:
            processed = await worker.capture_channel_for_duration(channel_login, duration_seconds)
        except Exception as exc:
            # Full exception detail (paths, stderr, traceback) stays in server logs only;
            # the job record exposed via the API gets a sanitized generic message.
            logger.exception("Timed transcription job failed")
            request.app.state.transcription_jobs[job.job_id] = job.model_copy(
                update={"status": "failed", "detail": f"Transcription failed ({type(exc).__name__})"}
            )
        else:
            request.app.state.transcription_jobs[job.job_id] = job.model_copy(
                update={"status": "completed", "detail": f"Transcribed {processed} audio chunks"}
            )
        finally:
            _prune_finished_jobs(request.app.state.transcription_jobs)

    task = asyncio.create_task(run_job())
    request.app.state.transcription_tasks[job.job_id] = task
    task.add_done_callback(lambda _: request.app.state.transcription_tasks.pop(job.job_id, None))
    return job


@router.get("/api/transcriptions/jobs/{job_id}", response_model=TranscriptionJob)
async def transcription_job(request: Request, job_id: str) -> TranscriptionJob:
    job = request.app.state.transcription_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Transcription job not found")
    return job


# NOTE: /api/vods/analyze must be declared before /api/vods/{video_id} routes.
@router.post(
    "/api/vods/analyze",
    response_model=VodAnalysisResponse,
    status_code=202,
    dependencies=[Depends(require_api_key), Depends(require_feature("enable_vod_analysis", "VOD analysis"))],
)
async def analyze_vod(
    request: Request,
    payload: AnalyzeVodRequest,
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
    settings: Settings = Depends(get_settings),
    service: VodAnalysisService = Depends(get_vod_service),
    parse_reference: Callable[[str], str] = Depends(get_vod_reference_parser),
) -> VodAnalysisResponse:
    try:
        video_id = parse_reference(payload.video)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid Twitch VOD URL or video id") from exc

    jobs: dict[str, VodAnalysisJob] = request.app.state.vod_jobs
    tasks: dict[str, asyncio.Task] = request.app.state.vod_tasks

    # All awaits happen up front; everything below until the job is registered is
    # synchronous, so concurrent POSTs cannot interleave between the checks and insert.
    existing_analysis: VodAnalysis | None = None
    if not payload.force:
        try:
            existing_analysis = await clickhouse.get_vod_analysis(video_id)
        except Exception:
            logger.exception("Failed to load existing VOD analysis for %s", video_id)
            existing_analysis = None

    existing_job = jobs.get(video_id)
    if existing_job is not None and existing_job.status in ACTIVE_VOD_STATUSES:
        return VodAnalysisResponse(job=existing_job)

    if existing_analysis is not None and existing_analysis.status == "completed":
        return VodAnalysisResponse(analysis=existing_analysis)

    active = sum(1 for job in jobs.values() if job.status in ACTIVE_VOD_STATUSES)
    if active >= settings.vod_max_concurrent_jobs:
        raise HTTPException(status_code=429, detail="Too many concurrent VOD analysis jobs")

    # Skip the fetch only when the previous run finished fetching and merely timed out
    # waiting for the consumer; any other failure may have left truncated chat, so
    # re-fetch (ReplacingMergeTree + uniqExact make republishing safe).
    skip_fetch = (
        existing_analysis is not None
        and existing_analysis.status == "failed"
        and existing_analysis.error.startswith(CATCHUP_ERROR_PREFIX)
    )

    now = datetime.now(UTC)
    job = VodAnalysisJob(
        video_id=video_id,
        status="queued",
        started_at=now,
        updated_at=now,
        detail="Using stored chat replay" if skip_fetch else "Queued",
    )
    jobs[video_id] = job

    task = asyncio.create_task(service.run(video_id, skip_fetch=skip_fetch))
    tasks[video_id] = task

    def _on_done(finished: asyncio.Task) -> None:
        if tasks.get(video_id) is finished:
            tasks.pop(video_id, None)
        _prune_finished_jobs(jobs, MAX_FINISHED_VOD_JOBS, active_statuses=ACTIVE_VOD_STATUSES)

    task.add_done_callback(_on_done)
    return VodAnalysisResponse(job=job)


@router.get("/api/vods", response_model=list[VodAnalysis])
async def vod_analyses(
    limit: int = Query(default=20, ge=1, le=100),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> list[VodAnalysis]:
    try:
        return await clickhouse.recent_vod_analyses(limit=limit)
    except Exception:
        logger.exception("Failed to load VOD analyses from ClickHouse")
        return []


@router.get("/api/vods/{video_id}", response_model=VodAnalysisResponse)
async def vod_analysis(
    request: Request,
    video_id: str,
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> VodAnalysisResponse:
    job = request.app.state.vod_jobs.get(video_id)
    try:
        analysis = await clickhouse.get_vod_analysis(video_id)
    except Exception:
        logger.exception("Failed to load VOD analysis %s from ClickHouse", video_id)
        analysis = None
    if job is None and analysis is None:
        raise HTTPException(status_code=404, detail="VOD analysis not found")
    return VodAnalysisResponse(job=job, analysis=analysis)


async def _load_vod_analysis_or_404(clickhouse: ClickHouseRepository, video_id: str, what: str) -> VodAnalysis:
    try:
        analysis = await clickhouse.get_vod_analysis(video_id)
    except Exception as exc:
        logger.exception("Failed to load VOD analysis %s from ClickHouse", video_id)
        raise HTTPException(status_code=503, detail=f"{what} is temporarily unavailable") from exc
    if analysis is None:
        raise HTTPException(status_code=404, detail="VOD analysis not found")
    return analysis


async def _load_vod_activity(
    clickhouse: ClickHouseRepository, analysis: VodAnalysis, bucket_seconds: int | None
) -> VodActivity:
    duration = max(analysis.duration_seconds, 0)
    bucket = bucket_seconds or analysis.bucket_seconds or 60
    # Keep caller-chosen buckets from producing an unbounded response.
    bucket = max(bucket, math.ceil(duration / MAX_VOD_ACTIVITY_BUCKETS), 1)
    try:
        buckets = await clickhouse.vod_activity(
            session_id=vod_session_id(analysis.video_id),
            created_at=analysis.video_created_at,
            duration_seconds=duration,
            bucket_seconds=bucket,
        )
    except Exception:
        logger.exception("Failed to load VOD activity for %s from ClickHouse", analysis.video_id)
        buckets = []
    return VodActivity(video_id=analysis.video_id, bucket_seconds=bucket, duration_seconds=duration, buckets=buckets)


@router.get("/api/vods/{video_id}/activity", response_model=VodActivity)
async def vod_activity(
    video_id: str,
    bucket_seconds: int | None = Query(default=None, ge=1, le=3600),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> VodActivity:
    analysis = await _load_vod_analysis_or_404(clickhouse, video_id, "VOD activity")
    return await _load_vod_activity(clickhouse, analysis, bucket_seconds)


@router.get("/api/vods/{video_id}/export")
async def export_vod(
    video_id: str,
    format: VodExportFormat = Query(default="json"),
    bucket_seconds: int | None = Query(default=None, ge=1, le=3600),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> Response:
    """Download a stored analysis as a JSON bundle (analysis + activity) or a peaks CSV."""
    analysis = await _load_vod_analysis_or_404(clickhouse, video_id, "VOD export")
    if format == "csv":
        content = vod_peaks_csv(analysis)
        media_type = "text/csv; charset=utf-8"
    else:
        activity = await _load_vod_activity(clickhouse, analysis, bucket_seconds)
        content = build_vod_export(analysis, activity).model_dump_json(indent=2)
        media_type = "application/json"
    filename = export_filename(analysis, format)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/api/vods/{video_id}/label",
    response_model=VodAnalysis,
    dependencies=[Depends(require_api_key), Depends(require_feature("enable_vod_labels", "AI peak labels"))],
)
async def label_vod(
    video_id: str,
    service: VodLabelService = Depends(get_vod_label_service),
) -> VodAnalysis:
    try:
        return await service.label(video_id)
    except (VodNotFoundError, VodNoPeaksError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to label VOD peaks for %s", video_id)
        raise HTTPException(status_code=500, detail="Failed to label VOD peaks") from exc


# ---------------------------------------------------------------------------
# Clips: the tail of the live VOD, or the live playlist's buffer (mode "live")
# ---------------------------------------------------------------------------


def _sorted_clip_jobs(jobs: dict[str, ClipJob]) -> list[ClipJob]:
    return sorted(jobs.values(), key=lambda job: job.started_at, reverse=True)


@router.post(
    "/api/clips",
    response_model=ClipJob,
    status_code=202,
    dependencies=[Depends(require_api_key)],
)
async def create_clip(
    request: Request,
    payload: CreateClipRequest,
    settings: Settings = Depends(get_settings),
    service: ClipService = Depends(get_clip_service),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> ClipJob:
    try:
        channel_login = parse_channel(payload.channel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid channel name or Twitch channel URL") from exc
    if payload.mode == "vod" and payload.duration_minutes > settings.clip_max_duration_minutes:
        raise HTTPException(
            status_code=400,
            detail=f"Clips are limited to {settings.clip_max_duration_minutes} minutes",
        )

    jobs: dict[str, ClipJob] = request.app.state.clip_jobs
    tasks: dict[str, asyncio.Task] = request.app.state.clip_tasks
    active = sum(1 for job in jobs.values() if job.status in ACTIVE_CLIP_STATUSES)
    if active >= settings.clip_max_concurrent_jobs:
        raise HTTPException(status_code=429, detail="Too many concurrent clip jobs")

    now = datetime.now(UTC)
    job = ClipJob(
        job_id=str(uuid.uuid4()),
        platform=payload.platform,
        channel_login=channel_login,
        mode=payload.mode,
        requested_seconds=payload.duration_minutes * 60 if payload.mode == "vod" else 0,
        status="queued",
        started_at=now,
        updated_at=now,
        detail="Queued",
    )
    jobs[job.job_id] = job

    task = asyncio.create_task(service.run(job.job_id))
    tasks[job.job_id] = task

    def _on_done(finished: asyncio.Task) -> None:
        if tasks.get(job.job_id) is finished:
            tasks.pop(job.job_id, None)
        _prune_finished_jobs(jobs, MAX_FAILED_CLIP_JOBS, finished_statuses=frozenset({"failed"}))

    task.add_done_callback(_on_done)
    return job


@router.get("/api/clips", response_model=list[ClipJob])
async def clips(request: Request, limit: int = Query(default=50, ge=1, le=500)) -> list[ClipJob]:
    return _sorted_clip_jobs(request.app.state.clip_jobs)[:limit]


@router.get("/api/clips/{job_id}", response_model=ClipJob)
async def clip(request: Request, job_id: str) -> ClipJob:
    job = request.app.state.clip_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Clip not found")
    return job


@router.get("/api/clips/{job_id}/download")
async def download_clip(
    request: Request,
    job_id: str,
    service: ClipService = Depends(get_clip_service),
) -> FileResponse:
    job = request.app.state.clip_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Clip not found")
    if job.status != "completed":
        raise HTTPException(status_code=409, detail=f"Clip is not ready (status: {job.status})")
    path = service.video_path(job_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Clip file is missing on the server")
    return FileResponse(path, media_type="video/mp4", filename=job.file_name or f"{job_id}.mp4")


@router.delete("/api/clips/{job_id}", status_code=204, dependencies=[Depends(require_api_key)])
async def delete_clip(
    request: Request,
    job_id: str,
    service: ClipService = Depends(get_clip_service),
) -> Response:
    jobs: dict[str, ClipJob] = request.app.state.clip_jobs
    if job_id not in jobs:
        raise HTTPException(status_code=404, detail="Clip not found")
    task = request.app.state.clip_tasks.pop(job_id, None)
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.exception("Clip task %s raised while being cancelled", job_id)
    service.delete(job_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Stream OCR watches
# ---------------------------------------------------------------------------

_OCR_FEATURE = require_feature("enable_ocr", "Stream OCR")


def get_ocr_manager(request: Request) -> OcrWatchManager:
    manager = getattr(request.app.state, "ocr", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="Stream OCR is not available")
    return manager


def _parse_ocr_channel(parse_channel: Callable[[str], str], value: str) -> str:
    try:
        return parse_channel(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid channel name or Twitch channel URL") from exc


@router.post("/api/ocr/snapshot", dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)])
async def ocr_snapshot(
    payload: OcrSnapshotRequest,
    manager: OcrWatchManager = Depends(get_ocr_manager),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> Response:
    """Full-frame JPEG of the live stream, for drawing the watch region."""
    channel_login = _parse_ocr_channel(parse_channel, payload.channel)
    try:
        image = await manager.snapshot(payload.platform, channel_login)
    except ToolFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return Response(content=image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.post(
    "/api/ocr/preview",
    response_model=OcrPreview,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def ocr_preview(
    payload: OcrPreviewRequest,
    manager: OcrWatchManager = Depends(get_ocr_manager),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> OcrPreview:
    """OCR one sample of a region without saving anything (for tuning the region)."""
    channel_login = _parse_ocr_channel(parse_channel, payload.channel)
    try:
        result = await manager.preview(payload.platform, channel_login, payload.region)
    except ToolFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return OcrPreview(text=result.text, confidence=result.confidence, lines=result.lines)


@router.get("/api/ocr/watches", response_model=list[OcrWatchState])
async def ocr_watches(manager: OcrWatchManager = Depends(get_ocr_manager)) -> list[OcrWatchState]:
    return manager.list()


@router.post(
    "/api/ocr/watches",
    response_model=OcrWatchState,
    status_code=201,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def create_ocr_watch(
    payload: CreateOcrWatchRequest,
    settings: Settings = Depends(get_settings),
    manager: OcrWatchManager = Depends(get_ocr_manager),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> OcrWatchState:
    channel_login = _parse_ocr_channel(parse_channel, payload.channel)
    try:
        return manager.create(
            platform=payload.platform,
            channel_login=channel_login,
            region=payload.region,
            interval_seconds=payload.interval_seconds or settings.ocr_default_interval_seconds,
            hint=payload.hint.strip(),
        )
    except WatchLimitError as exc:
        raise HTTPException(status_code=429, detail="Too many OCR watches") from exc


@router.patch(
    "/api/ocr/watches/{watch_id}",
    response_model=OcrWatchState,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def update_ocr_watch(
    watch_id: str,
    payload: UpdateOcrWatchRequest,
    manager: OcrWatchManager = Depends(get_ocr_manager),
) -> OcrWatchState:
    if manager.get(watch_id) is None:
        raise HTTPException(status_code=404, detail="Watch not found")
    changes = payload.model_dump(exclude_none=True)
    if "hint" in changes:
        changes["hint"] = changes["hint"].strip()
    return await manager.update(watch_id, changes)


# Deleting stays possible while the feature is off, so a watch can always be removed.
@router.delete("/api/ocr/watches/{watch_id}", status_code=204, dependencies=[Depends(require_api_key)])
async def delete_ocr_watch(watch_id: str, manager: OcrWatchManager = Depends(get_ocr_manager)) -> Response:
    if manager.get(watch_id) is None:
        raise HTTPException(status_code=404, detail="Watch not found")
    await manager.delete(watch_id)
    return Response(status_code=204)


@router.get("/api/ocr/readings", response_model=list[OcrReading])
async def ocr_readings(
    watch_id: str | None = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=500),
    manager: OcrWatchManager = Depends(get_ocr_manager),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> list[OcrReading]:
    """Stored readings merged with the in-memory recent buffer.

    The buffer is ahead of ClickHouse by the Kafka/consumer delay, and is the whole
    answer when ClickHouse is unavailable (fail soft).
    """
    recent = manager.recent(watch_id, limit)
    try:
        stored = await clickhouse.ocr_readings(watch_id, limit)
    except Exception:
        logger.warning("Falling back to in-memory OCR readings", exc_info=True)
        stored = []
    return merge_readings(stored, recent, limit)


# ---------------------------------------------------------------------------
# OCR feed captures
# ---------------------------------------------------------------------------


def get_ocr_capture_manager(request: Request) -> OcrCaptureManager:
    manager = getattr(request.app.state, "ocr_captures", None)
    if manager is None:
        raise HTTPException(status_code=503, detail="OCR feed captures are not available")
    return manager


def _require_capture(manager: OcrCaptureManager, capture_id: str) -> None:
    if manager.get(capture_id) is None:
        raise HTTPException(status_code=404, detail="Capture not found")


@router.post(
    "/api/ocr/captures/preview",
    response_model=OcrCapturePreview,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def ocr_capture_preview(
    payload: OcrCapturePreviewRequest,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> OcrCapturePreview:
    """One frame: what a capture would read in the region, and the match number in the gate."""
    channel_login = _parse_ocr_channel(parse_channel, payload.channel)
    try:
        return await manager.preview(payload.platform, channel_login, payload.region, payload.gate)
    except ToolFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/ocr/captures", response_model=list[OcrCapture])
async def ocr_captures(
    limit: int = Query(default=50, ge=1, le=500),
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> list[OcrCapture]:
    return manager.list()[:limit]


@router.post(
    "/api/ocr/captures",
    response_model=OcrCapture,
    status_code=202,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def create_ocr_capture(
    payload: CreateOcrCaptureRequest,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> OcrCapture:
    channel_login = _parse_ocr_channel(parse_channel, payload.channel)
    try:
        return manager.create(payload, channel_login)
    except CaptureTooLongError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except CaptureLimitError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@router.get("/api/ocr/captures/{capture_id}", response_model=OcrCaptureDetail)
async def ocr_capture(
    capture_id: str,
    log_limit: int = Query(default=100, ge=0, le=200),
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> OcrCaptureDetail:
    """The capture with its lookups and the newest log rows (samples and notes)."""
    _require_capture(manager, capture_id)
    return await manager.detail(capture_id, log_limit)


@router.get("/api/ocr/captures/{capture_id}/analysis", response_model=OcrCaptureAnalysis)
async def ocr_capture_analysis(
    capture_id: str,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> OcrCaptureAnalysis:
    """Distinct lines over time, candidate names and names on the streamer's line."""
    _require_capture(manager, capture_id)
    return await manager.analysis(capture_id)


@router.get("/api/ocr/captures/{capture_id}/frame", response_model=OcrCaptureFrame | None)
async def ocr_capture_frame(
    capture_id: str,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> OcrCaptureFrame | None:
    """The frame scanned last and the text read in it (null before the first frame)."""
    _require_capture(manager, capture_id)
    try:
        return await manager.frame(capture_id)
    except ToolFailure as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.get("/api/ocr/captures/{capture_id}/log")
async def ocr_capture_log(
    capture_id: str,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> Response:
    """The whole capture log as a text file: one line per sample, ``#`` lines for notes."""
    _require_capture(manager, capture_id)
    capture = manager.get(capture_id)
    text = await manager.log_text(capture_id)
    # Server-local time, like the timestamps inside the log.
    started = capture.started_at.astimezone() if capture else None
    name = f"{capture.channel_login}_{started:%Y%m%d_%H%M%S}.txt" if capture else f"{capture_id}.txt"
    return Response(
        content=text,
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# Stopping and deleting stay possible while the feature is off.
@router.post(
    "/api/ocr/captures/{capture_id}/stop",
    response_model=OcrCapture,
    dependencies=[Depends(require_api_key)],
)
async def stop_ocr_capture(
    capture_id: str,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> OcrCapture:
    _require_capture(manager, capture_id)
    return await manager.stop_capture(capture_id)


@router.post(
    "/api/ocr/captures/{capture_id}/search",
    response_model=OcrCapture,
    status_code=202,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def search_ocr_capture(
    capture_id: str,
    payload: CaptureSearchRequest,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> OcrCapture:
    """Look up the names the capture found on the lookup platforms (runs in the background)."""
    _require_capture(manager, capture_id)
    try:
        return manager.start_search(capture_id, payload)
    except CaptureBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/api/ocr/captures/{capture_id}/agent",
    response_model=OcrCapture,
    status_code=202,
    dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)],
)
async def run_ocr_capture_agent(
    capture_id: str,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> OcrCapture:
    """Send the capture's recurring lines to the lookup agent (runs in the background)."""
    _require_capture(manager, capture_id)
    try:
        return manager.start_agent(capture_id)
    except CaptureBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.delete("/api/ocr/captures/{capture_id}", status_code=204, dependencies=[Depends(require_api_key)])
async def delete_ocr_capture(
    capture_id: str,
    manager: OcrCaptureManager = Depends(get_ocr_capture_manager),
) -> Response:
    _require_capture(manager, capture_id)
    await manager.delete(capture_id)
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# Streamer live status (Twitch / Kick / YouTube)
# ---------------------------------------------------------------------------


@router.get(
    "/api/streams/status",
    response_model=StreamStatusResponse,
    dependencies=[Depends(require_feature("enable_stream_status", "Streamer live status"))],
)
async def stream_status(
    name: str = Query(min_length=1, max_length=256),
    twitch: str | None = Query(default=None, max_length=256),
    kick: str | None = Query(default=None, max_length=256),
    youtube: str | None = Query(default=None, max_length=256),
    settings: Settings = Depends(get_settings),
    service: StreamStatusService = Depends(get_stream_status_service),
) -> StreamStatusResponse:
    """Is `name` live on each platform? Per-platform handles may be overridden.

    One platform failing (blocked, timed out) is reported in its own entry as
    `state="error"`; only an unusable name is a request error.
    """
    overrides = {
        platform: value.strip()
        for platform, value in (("twitch", twitch), ("kick", kick), ("youtube", youtube))
        if value and value.strip()
    }
    try:
        return await service.lookup(name, overrides, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/messages/recent", response_model=list[ChatMessage])
async def recent_messages(
    channel: str | None = None,
    session_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
    hub: RealtimeHub = Depends(get_hub),
) -> list[ChatMessage]:
    try:
        messages = await clickhouse.recent_messages(channel=channel, session_id=session_id, limit=limit)
        if messages:
            return messages
    except Exception:
        logger.exception("Failed to load recent messages from ClickHouse")
    return hub.recent(channel=channel, limit=limit)


@router.post("/api/messages", response_model=InsertResult, dependencies=[Depends(require_api_key)])
async def insert_messages(
    messages: list[ChatMessage],
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> InsertResult:
    if len(messages) > MAX_MESSAGE_BATCH_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"Too many messages in one request (max {MAX_MESSAGE_BATCH_SIZE})",
        )
    try:
        await clickhouse.insert_messages(messages)
        return InsertResult(inserted=len(messages))
    except Exception as exc:
        logger.exception("Failed to insert messages into ClickHouse")
        raise HTTPException(status_code=500, detail="Failed to insert messages") from exc


@router.get("/api/analytics/volume", response_model=list[VolumePoint])
async def volume(
    channel: str | None = None,
    session_id: str | None = None,
    limit: int = Query(default=120, ge=1, le=1440),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> list[VolumePoint]:
    try:
        return await clickhouse.volume_by_minute(channel=channel, session_id=session_id, limit=limit)
    except Exception:
        logger.exception("Failed to load volume analytics from ClickHouse")
        return []


@router.get("/api/analytics/volume-by-channel", response_model=dict[str, list[VolumePoint]])
async def volume_by_channel(
    limit: int = Query(default=120, ge=1, le=1440),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> dict[str, list[VolumePoint]]:
    try:
        return await clickhouse.volume_by_minute_for_channels(limit=limit)
    except Exception:
        logger.exception("Failed to load per-channel volume analytics from ClickHouse")
        return {}


@router.get("/api/analytics/message-total", response_model=MessageTotal)
async def message_total(
    channel: str | None = None,
    session_id: str | None = None,
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> MessageTotal:
    try:
        return MessageTotal(count=await clickhouse.message_total(channel=channel, session_id=session_id))
    except Exception:
        logger.exception("Failed to load message total from ClickHouse")
        return MessageTotal(count=0)


@router.get("/api/analytics/top-chatters", response_model=list[TopItem])
async def top_chatters(
    channel: str | None = None,
    session_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> list[TopItem]:
    try:
        return await clickhouse.top_chatters(channel=channel, session_id=session_id, limit=limit)
    except Exception:
        logger.exception("Failed to load top chatters from ClickHouse")
        return []


@router.get("/api/analytics/top-emotes", response_model=list[TopItem])
async def top_emotes(
    channel: str | None = None,
    session_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> list[TopItem]:
    try:
        return await clickhouse.top_emotes(channel=channel, session_id=session_id, limit=limit)
    except Exception:
        logger.exception("Failed to load top emotes from ClickHouse")
        return []


@router.get("/api/summaries/context", response_model=SummaryContext)
async def summary_context(
    channel: str,
    window_minutes: int = Query(default=60, ge=1, le=1440),
    max_messages: int = Query(default=100, ge=1, le=1000),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> SummaryContext:
    try:
        context = await clickhouse.summary_context(
            channel=channel,
            window_minutes=window_minutes,
            max_messages=max_messages,
        )
    except Exception as exc:
        logger.exception("Failed to load summary context from ClickHouse")
        raise HTTPException(status_code=503, detail="Summary context is temporarily unavailable") from exc
    if context is None:
        raise HTTPException(status_code=404, detail="No chat messages found for the requested summary window")
    return context


@router.get("/api/summaries", response_model=list[ChatSummary])
async def summaries(
    channel: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> list[ChatSummary]:
    try:
        return await clickhouse.recent_summaries(channel=channel, limit=limit)
    except Exception:
        logger.exception("Failed to load chat summaries from ClickHouse")
        return []


@router.post("/api/summaries", response_model=InsertResult, dependencies=[Depends(require_api_key)])
async def insert_summary(
    summary: ChatSummary,
    clickhouse: ClickHouseRepository = Depends(get_clickhouse),
) -> InsertResult:
    try:
        await clickhouse.insert_summary(summary)
        return InsertResult(inserted=1)
    except Exception as exc:
        logger.exception("Failed to insert chat summary into ClickHouse")
        raise HTTPException(status_code=500, detail="Failed to insert chat summary") from exc


@router.post(
    "/api/summaries/generate",
    response_model=ChatSummary,
    dependencies=[Depends(require_api_key), Depends(require_feature("enable_summaries", "Chat summaries"))],
)
async def generate_summary(
    request: GenerateSummaryRequest,
    service: SummaryService = Depends(get_summary_service),
) -> ChatSummary:
    try:
        return await service.generate(channel=request.channel, window_minutes=request.window_minutes)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to generate chat summary")
        raise HTTPException(status_code=500, detail="Failed to generate chat summary") from exc


@router.get("/api/messages/stream")
async def message_stream(request: Request, hub: RealtimeHub = Depends(get_hub)) -> StreamingResponse:
    queue = await hub.subscribe()

    async def event_source():
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=15)
                    if data is None:
                        # Sentinel: the hub dropped this subscriber (queue overflow).
                        # End the stream so the client's EventSource reconnects.
                        break
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            await hub.unsubscribe(queue)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
