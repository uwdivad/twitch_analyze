"""Pydantic models for OCR feed captures.

A *capture* reads one region of a live stream at a steady rate for a set time and logs
every sample (unlike a watch, which saves text only when it changes). Player names in
the text are looked up on the streaming platforms while it runs. See
``app/services/ocr_capture.py``.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.chat import utc_now
from app.models.ocr import LiveStatus, OcrPreview, OcrRegion, OcrSnapshotRequest

# starting: resolving the stream; waiting: no match on screen (frames are dropped);
# reading: sampling; completed: ran its time or the stream ended; stopped: by the user.
CaptureStatus = Literal["starting", "waiting", "reading", "completed", "stopped", "failed"]
ACTIVE_CAPTURE_STATUSES = frozenset({"starting", "waiting", "reading"})

# same_line: names on the same feed line as the streamer; all: every name read.
LiveSearchMode = Literal["same_line", "all", "off"]
# "" until the step is asked for.
CaptureAgentStatus = Literal["", "pending", "completed", "skipped", "failed"]


def default_gate_region() -> OcrRegion:
    # Where the standard Warzone layout prints the match ID: the bottom-left corner.
    return OcrRegion(x=0.0, y=0.955, w=0.16, h=0.045)


class MatchGate(BaseModel):
    """Only read while a match is on: a long number (the match ID) shows in ``region``."""

    region: OcrRegion = Field(default_factory=default_gate_region)
    # How long a run of digits counts as the match ID.
    min_digits: int = Field(default=15, ge=4, le=40)
    # Look for the number this often, not on every frame.
    interval_seconds: int = Field(default=10, ge=1, le=600)
    # After a check misses it the next frames are checked too; this many misses in a
    # row mean the match is over.
    misses: int = Field(default=3, ge=1, le=20)


class CreateOcrCaptureRequest(OcrSnapshotRequest):
    region: OcrRegion
    minutes: int = Field(default=5, ge=1, le=1440)
    interval_seconds: int = Field(default=1, ge=1, le=60)
    # None reads every frame.
    gate: MatchGate | None = None
    # The streamer's in-game name when it differs from the channel name.
    streamer_name: str = Field(default="", max_length=50)
    live_search: LiveSearchMode = "same_line"
    # Look a name up once it has been read in this many samples.
    live_min_samples: int = Field(default=2, ge=1, le=20)
    # Free text for the optional agent step ("Warzone kill feed and squad list").
    hint: str = Field(default="", max_length=500)
    # Clip an account found while capturing when it is live in the scanned channel's category.
    auto_clip: bool = False


class OcrCapturePreviewRequest(OcrSnapshotRequest):
    region: OcrRegion
    gate: MatchGate | None = None


class OcrCapturePreview(BaseModel):
    """One frame: what OCR reads in the region, and the match number in the gate."""

    region: OcrPreview
    gate_checked: bool = False
    match_id: str = ""


class OcrCaptureSample(BaseModel):
    n: int
    at: datetime
    ocr_seconds: float = 0.0
    confidence: float = 0.0
    lines: list[str] = Field(default_factory=list)
    match: str = ""


class CaptureLogEntry(BaseModel):
    """One row of the capture log: a sample, or a note (match on/off, a lookup result)."""

    kind: Literal["sample", "note"]
    at: datetime
    text: str = ""
    n: int = 0
    ocr_seconds: float = 0.0
    confidence: float = 0.0
    lines: list[str] = Field(default_factory=list)
    match: str = ""


class AccountMatch(BaseModel):
    platform: str
    # exact: the name is a channel handle; search: the closest search hit.
    how: Literal["exact", "search"] = "exact"
    status: LiveStatus
    # Auto clip: the clip job started for this account ("" when none), and why or why not.
    clip_job_id: str = ""
    clip_note: str = ""


class NameLookup(BaseModel):
    name: str
    # "name first" / "streamer first" for names on the streamer's line, else "".
    order: str = ""
    line: str = ""
    at: datetime = Field(default_factory=utc_now)
    # live: looked up while the capture ran; search: by the search step afterwards.
    source: Literal["live", "search"] = "live"
    accounts: list[AccountMatch] = Field(default_factory=list)


class OcrCapture(BaseModel):
    capture_id: str
    platform: str = "twitch"
    channel_login: str
    region: OcrRegion
    minutes: int
    interval_seconds: int = 1
    gate: MatchGate | None = None
    streamer_name: str = ""
    live_search: LiveSearchMode = "same_line"
    live_min_samples: int = 2
    hint: str = ""
    auto_clip: bool = False

    status: CaptureStatus = "starting"
    detail: str = ""
    error: str = ""
    started_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None

    sample_count: int = 0
    # Frames dropped without OCR because no match was on screen.
    skipped_frames: int = 0
    gate_checks: int = 0
    match_id: str = ""
    names_looked_up: int = 0
    live_found: int = 0
    clips_started: int = 0
    # The scanned channel's category when it was last checked for an auto clip.
    category: str = ""

    lookups: list[NameLookup] = Field(default_factory=list)
    search_running: bool = False
    agent_status: CaptureAgentStatus = ""
    agent_summary: str = ""
    agent_checks: list[LiveStatus] = Field(default_factory=list)
    agent_model: str = ""
    agent_error: str = ""


class OcrCaptureDetail(BaseModel):
    capture: OcrCapture
    # Newest last.
    log: list[CaptureLogEntry] = Field(default_factory=list)


class OcrCaptureFrame(BaseModel):
    """The frame the capture scanned last, with what was read in it (the live view)."""

    # Counts every frame taken from the stream, so the client can tell a new one.
    seq: int
    at: datetime
    # True when the frame was dropped without OCR because no match was on screen.
    skipped: bool = False
    # Sample number, 0 for a skipped frame.
    n: int = 0
    confidence: float = 0.0
    lines: list[str] = Field(default_factory=list)
    match: str = ""
    # ``data:image/jpeg;base64,...``: exactly the pixels OCR was given (for a skipped
    # frame, the rectangle holding the region and the match number).
    image: str


class CaptureLine(BaseModel):
    text: str
    first_seen: datetime
    samples: int


class CaptureName(BaseModel):
    name: str
    tag: str = ""
    samples: int
    # How many of the reads carried a [clan] tag.
    tagged: int = 0
    first_seen: datetime
    # on screen: present most of the time (the squad list); feed: came and went.
    kind: Literal["on screen", "feed"] = "feed"
    game_word: bool = False
    spellings: list[str] = Field(default_factory=list)


class SameLineName(BaseModel):
    name: str
    samples: int
    first_seen: datetime
    order: str = ""
    line: str = ""
    kind: Literal["on screen", "feed"] = "feed"
    game_word: bool = False


class OcrCaptureAnalysis(BaseModel):
    sample_count: int = 0
    computed_at: datetime = Field(default_factory=utc_now)
    # Spellings recognised as the streamer's own name (left out of ``names``).
    streamer_spellings: list[str] = Field(default_factory=list)
    lines: list[CaptureLine] = Field(default_factory=list)
    names: list[CaptureName] = Field(default_factory=list)
    same_line: list[SameLineName] = Field(default_factory=list)


class CaptureSearchRequest(BaseModel):
    # True: only names read on the same line as the streamer.
    only_same_line: bool = True
    # Also look up names that are always on screen (squad mates).
    include_on_screen: bool = True
    max_names: int = Field(default=25, ge=1, le=100)
