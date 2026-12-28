"""VOD chat-replay analysis: start a job, read stored analyses and activity, export, AI labels."""

import asyncio
import logging
import math
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.api.routes.deps import (
    _prune_finished_jobs,
    get_clickhouse,
    get_vod_label_service,
    get_vod_reference_parser,
    get_vod_service,
    require_api_key,
    require_feature,
)
from app.core.config import Settings, get_settings
from app.models.vod import (
    ACTIVE_VOD_STATUSES,
    AnalyzeVodRequest,
    VodActivity,
    VodAnalysis,
    VodAnalysisJob,
    VodAnalysisResponse,
)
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

router = APIRouter()
logger = logging.getLogger(__name__)

# Maximum number of finished VOD analysis jobs kept in memory.
MAX_FINISHED_VOD_JOBS = 50
# Upper bound on buckets returned by the VOD activity endpoint when a caller picks a small bucket.
MAX_VOD_ACTIVITY_BUCKETS = 3600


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
