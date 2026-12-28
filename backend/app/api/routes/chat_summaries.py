"""LLM chat summaries: the bounded context preview, stored summaries and generation."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.routes.deps import get_clickhouse, get_summary_service, require_api_key, require_feature
from app.models.chat import ChatSummary, GenerateSummaryRequest, InsertResult, SummaryContext
from app.services.summaries import SummaryService
from app.storage.clickhouse import ClickHouseRepository

router = APIRouter()
logger = logging.getLogger(__name__)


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
