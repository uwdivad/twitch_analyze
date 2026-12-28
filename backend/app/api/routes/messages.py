"""Chat messages: recent history (ClickHouse, falling back to the live buffer) and direct insert."""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.routes.deps import get_clickhouse, get_hub, require_api_key
from app.models.chat import ChatMessage, InsertResult
from app.storage.clickhouse import ClickHouseRepository
from app.storage.realtime import RealtimeHub

router = APIRouter()
logger = logging.getLogger(__name__)

# Maximum number of ChatMessage entries accepted in a single POST /api/messages call.
MAX_MESSAGE_BATCH_SIZE = 500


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
