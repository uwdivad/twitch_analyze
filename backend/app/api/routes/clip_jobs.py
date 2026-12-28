"""Clips: the tail of the live VOD, or the live playlist's buffer (mode "live")."""

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from app.api.routes.deps import (
    _prune_finished_jobs,
    get_channel_reference_parser,
    get_clip_service,
    parse_channel_or_400,
    require_api_key,
)
from app.core.config import Settings, get_settings
from app.models.clips import ACTIVE_CLIP_STATUSES, ClipJob, CreateClipRequest
from app.services.clips import ClipService

router = APIRouter()
logger = logging.getLogger(__name__)

# Maximum number of failed clip jobs kept in memory (completed ones are backed by files).
MAX_FAILED_CLIP_JOBS = 50


def _sorted_clip_jobs(jobs: dict[str, ClipJob]) -> list[ClipJob]:
    return sorted(jobs.values(), key=lambda job: job.started_at, reverse=True)


def _clip_job_or_404(request: Request, job_id: str) -> ClipJob:
    job = request.app.state.clip_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Clip not found")
    return job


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
    channel_login = parse_channel_or_400(parse_channel, payload.channel)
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
    return _clip_job_or_404(request, job_id)


@router.get("/api/clips/{job_id}/download")
async def download_clip(
    request: Request,
    job_id: str,
    service: ClipService = Depends(get_clip_service),
) -> FileResponse:
    job = _clip_job_or_404(request, job_id)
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
    _clip_job_or_404(request, job_id)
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
