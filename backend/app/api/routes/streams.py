"""Streamer live status (Twitch / Kick / YouTube)."""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.routes.deps import get_stream_status_service, require_feature
from app.core.config import Settings, get_settings
from app.models.streams import StreamStatusResponse
from app.services.stream_status import StreamStatusService

router = APIRouter()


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
