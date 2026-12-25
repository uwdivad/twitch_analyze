"""Pydantic models for the stream OCR watch feature.

A *watch* samples one rectangular region of a live stream's video, OCRs it, and hands
changed text to an LLM agent that checks which channels named in it are live.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.models.chat import utc_now

# Only Twitch streams can be watched today; lookups cover more platforms.
OcrWatchPlatform = Literal["twitch"]
LookupPlatform = Literal["twitch", "kick", "youtube"]
LOOKUP_PLATFORMS: tuple[str, ...] = ("twitch", "kick", "youtube")

AgentStatus = Literal["pending", "completed", "skipped", "failed"]
# starting: no sample yet; watching: sampling fine; offline: channel is not live;
# error: last sample failed (retrying); paused: disabled by the user.
OcrWatchStatus = Literal["starting", "watching", "offline", "error", "paused"]


class OcrRegion(BaseModel):
    """A rectangle as fractions (0..1) of the video frame, origin top-left."""

    x: float = Field(ge=0.0, le=1.0)
    y: float = Field(ge=0.0, le=1.0)
    w: float = Field(gt=0.0, le=1.0)
    h: float = Field(gt=0.0, le=1.0)

    @model_validator(mode="after")
    def _inside_frame(self) -> "OcrRegion":
        # Small tolerance for float noise from the browser's drag math.
        if self.x + self.w > 1.0001 or self.y + self.h > 1.0001:
            raise ValueError("region must lie inside the frame")
        if self.w < 0.01 or self.h < 0.01:
            raise ValueError("region is too small")
        return self


class OcrWatch(BaseModel):
    watch_id: str
    platform: OcrWatchPlatform = "twitch"
    channel_login: str
    region: OcrRegion
    interval_seconds: int = Field(default=10, ge=2, le=3600)
    # Free text telling the agent what the region shows ("the opponent's name").
    hint: str = Field(default="", max_length=500)
    enabled: bool = True
    created_at: datetime = Field(default_factory=utc_now)


class OcrWatchState(BaseModel):
    """A watch plus what its loop is doing right now."""

    watch: OcrWatch
    status: OcrWatchStatus = "starting"
    detail: str = ""
    error: str = ""
    last_text: str = ""
    last_confidence: float = 0.0
    last_sample_at: datetime | None = None
    reading_count: int = 0


class LiveStatus(BaseModel):
    """Result of one live-status lookup; ``error`` is set when the lookup failed."""

    platform: str
    handle: str
    display_name: str = ""
    found: bool = False
    is_live: bool = False
    title: str = ""
    category: str = ""
    viewers: int | None = None
    url: str = ""
    error: str = ""


class OcrReading(BaseModel):
    reading_id: str
    watch_id: str
    platform: str
    channel_login: str
    # Daily bucket ``<login>:<date>``, same fallback rule as transcript segments.
    session_id: str
    captured_at: datetime
    text: str
    confidence: float = 0.0
    region: OcrRegion
    agent_status: AgentStatus = "pending"
    agent_summary: str = ""
    live_checks: list[LiveStatus] = Field(default_factory=list)
    model: str = ""
    error: str = ""
    # Version column: the reading is published twice (pending, then with the agent
    # outcome) and ReplacingMergeTree keeps the newest.
    updated_at: datetime = Field(default_factory=utc_now)


class OcrSnapshotRequest(BaseModel):
    channel: str = Field(min_length=1, max_length=256)
    platform: OcrWatchPlatform = "twitch"


class OcrPreviewRequest(OcrSnapshotRequest):
    region: OcrRegion


class OcrPreview(BaseModel):
    text: str
    confidence: float
    lines: list[str] = Field(default_factory=list)


class CreateOcrWatchRequest(OcrSnapshotRequest):
    region: OcrRegion
    interval_seconds: int | None = Field(default=None, ge=2, le=3600)
    hint: str = Field(default="", max_length=500)


class UpdateOcrWatchRequest(BaseModel):
    region: OcrRegion | None = None
    interval_seconds: int | None = Field(default=None, ge=2, le=3600)
    hint: str | None = Field(default=None, max_length=500)
    enabled: bool | None = None
