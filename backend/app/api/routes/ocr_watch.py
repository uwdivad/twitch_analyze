"""Stream OCR watches: region picker helpers, watch CRUD and the readings list."""

import logging
from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.routes.deps import (
    _OCR_FEATURE,
    get_channel_reference_parser,
    get_clickhouse,
    get_ocr_manager,
    parse_channel_or_400,
    require_api_key,
)
from app.core.config import Settings, get_settings
from app.ingestion.media_tools import ToolFailure
from app.models.ocr import (
    CreateOcrWatchRequest,
    OcrPreview,
    OcrPreviewRequest,
    OcrReading,
    OcrSnapshotRequest,
    OcrWatchState,
    UpdateOcrWatchRequest,
)
from app.services.ocr_watch import OcrWatchManager, WatchLimitError, merge_readings
from app.storage.clickhouse import ClickHouseRepository

router = APIRouter()
logger = logging.getLogger(__name__)


def _require_watch(manager: OcrWatchManager, watch_id: str) -> None:
    if manager.get(watch_id) is None:
        raise HTTPException(status_code=404, detail="Watch not found")


@router.post("/api/ocr/snapshot", dependencies=[Depends(require_api_key), Depends(_OCR_FEATURE)])
async def ocr_snapshot(
    payload: OcrSnapshotRequest,
    manager: OcrWatchManager = Depends(get_ocr_manager),
    parse_channel: Callable[[str], str] = Depends(get_channel_reference_parser),
) -> Response:
    """Full-frame JPEG of the live stream, for drawing the watch region."""
    channel_login = parse_channel_or_400(parse_channel, payload.channel)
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
    channel_login = parse_channel_or_400(parse_channel, payload.channel)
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
    channel_login = parse_channel_or_400(parse_channel, payload.channel)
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
    _require_watch(manager, watch_id)
    changes = payload.model_dump(exclude_none=True)
    if "hint" in changes:
        changes["hint"] = changes["hint"].strip()
    return await manager.update(watch_id, changes)


# Deleting stays possible while the feature is off, so a watch can always be removed.
@router.delete("/api/ocr/watches/{watch_id}", status_code=204, dependencies=[Depends(require_api_key)])
async def delete_ocr_watch(watch_id: str, manager: OcrWatchManager = Depends(get_ocr_manager)) -> Response:
    _require_watch(manager, watch_id)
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
