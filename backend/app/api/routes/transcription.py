"""Timed audio transcription jobs (asyncio tasks in the API process)."""

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.routes.deps import _prune_finished_jobs, current_settings, require_api_key, require_feature
from app.models.chat import StartTranscriptionRequest, TranscriptionJob
from app.workers.audio_capture import AudioCaptureWorker

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post(
    "/api/transcriptions/start",
    response_model=TranscriptionJob,
    dependencies=[Depends(require_api_key), Depends(require_feature("enable_transcription", "Transcription"))],
)
async def start_transcription(request: Request, payload: StartTranscriptionRequest) -> TranscriptionJob:
    settings = current_settings()
    if not settings.openai_api_key:
        raise HTTPException(status_code=503, detail="OPENAI_API_KEY is required for transcription")

    jobs: dict[str, TranscriptionJob] = request.app.state.transcription_jobs
    tasks: dict[str, asyncio.Task] = request.app.state.transcription_tasks
    if len(tasks) >= settings.transcription_max_concurrent_jobs:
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
    jobs[job.job_id] = job

    async def run_job() -> None:
        worker = AudioCaptureWorker()
        try:
            processed = await worker.capture_channel_for_duration(channel_login, duration_seconds)
        except Exception as exc:
            # Full exception detail (paths, stderr, traceback) stays in server logs only;
            # the job record exposed via the API gets a sanitized generic message.
            logger.exception("Timed transcription job failed")
            jobs[job.job_id] = job.model_copy(
                update={"status": "failed", "detail": f"Transcription failed ({type(exc).__name__})"}
            )
        else:
            jobs[job.job_id] = job.model_copy(
                update={"status": "completed", "detail": f"Transcribed {processed} audio chunks"}
            )
        finally:
            _prune_finished_jobs(jobs)

    task = asyncio.create_task(run_job())
    tasks[job.job_id] = task
    task.add_done_callback(lambda _: tasks.pop(job.job_id, None))
    return job


@router.get("/api/transcriptions/jobs/{job_id}", response_model=TranscriptionJob)
async def transcription_job(request: Request, job_id: str) -> TranscriptionJob:
    job = request.app.state.transcription_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Transcription job not found")
    return job
