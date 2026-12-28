"""The live feed: Server-Sent Events fanned out by RealtimeHub (no Kafka or ClickHouse on this path)."""

import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.routes.deps import get_hub
from app.storage.realtime import RealtimeHub

router = APIRouter()

# Seconds of silence before a comment line is sent to keep the connection open.
KEEP_ALIVE_SECONDS = 15


@router.get("/api/messages/stream")
async def message_stream(request: Request, hub: RealtimeHub = Depends(get_hub)) -> StreamingResponse:
    queue = await hub.subscribe()

    async def event_source():
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=KEEP_ALIVE_SECONDS)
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
