"""OCR feed captures: preview, start/stop, detail, analysis, last frame, log download, lookups."""

from collections.abc import Callable

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.routes.deps import (
    _OCR_FEATURE,
    get_channel_reference_parser,
    get_ocr_capture_manager,
    parse_channel_or_400,
    require_api_key,
)
from app.ingestion.media_tools import ToolFailure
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

router = APIRouter()


def _require_capture(manager: OcrCaptureManager, capture_id: str) -> None:
    if manager.get(capture_id) is None:
        raise HTTPException(status_code=404, detail="Capture not found")


# NOTE: /api/ocr/captures/preview must be declared before the /api/ocr/captures/{capture_id} routes.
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
    channel_login = parse_channel_or_400(parse_channel, payload.channel)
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
    channel_login = parse_channel_or_400(parse_channel, payload.channel)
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
