"""Live dashboard analytics. Every endpoint fails soft: empty or zero when ClickHouse errors."""

import logging

from fastapi import APIRouter, Depends, Query

from app.api.routes.deps import get_clickhouse
from app.models.chat import MessageTotal, TopItem, VolumePoint
from app.storage.clickhouse import ClickHouseRepository

router = APIRouter()
logger = logging.getLogger(__name__)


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
