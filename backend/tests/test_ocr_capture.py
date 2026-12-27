import asyncio
import base64
import io
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.json import dumps
from app.ingestion.frame_stream import build_stream_command, crop_image, read_png, union, within
from app.ingestion.media_tools import ToolFailure
from app.models.ocr import LiveStatus, OcrRegion
from app.models.ocr_capture import CaptureSearchRequest, CreateOcrCaptureRequest, MatchGate, OcrCapture
from app.services.ocr_agent import AgentOutcome
from app.services.ocr_capture import (
    CaptureBusyError,
    CaptureLimitError,
    CaptureTooLongError,
    OcrCaptureManager,
)
from app.services.ocr_engine import OcrResult

REGION = OcrRegion(x=0.0, y=0.5, w=0.5, h=0.4)
GATE = MatchGate(region=OcrRegion(x=0.0, y=0.95, w=0.2, h=0.05), min_digits=15, interval_seconds=2, misses=2)
MATCH_ID = "163207551364286281"


class FakeStream:
    def __init__(self, frames: list[bytes], hold: bool = False) -> None:
        self.frames = list(frames)
        self.hold = hold
        self.closed = False

    async def read(self, timeout_seconds: float) -> bytes:
        if not self.frames:
            if self.hold:
                await asyncio.Event().wait()
            raise ToolFailure("ffmpeg stopped sending frames (stream ended or connection lost)")
        await asyncio.sleep(0)
        return self.frames.pop(0)

    async def close(self) -> None:
        self.closed = True


class FakeSource:
    def __init__(self, platform: str, channels: dict[str, LiveStatus], hits: list[LiveStatus] | None = None) -> None:
        self.platform = platform
        self.channels = channels
        self.hits = hits or []
        self.checked: list[str] = []

    async def check(self, handle: str) -> LiveStatus:
        self.checked.append(handle)
        return self.channels.get(handle.lower(), LiveStatus(platform=self.platform, handle=handle))

    async def search(self, query: str) -> list[LiveStatus]:
        return self.hits


class FakePublisher:
    def __init__(self) -> None:
        self.published = []

    async def publish(self, message) -> None:
        self.published.append(message)


class FakeAgent:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def run(self, text: str, hint: str, channel_login: str) -> AgentOutcome:
        self.calls.append((text, hint, channel_login))
        return AgentOutcome(
            status="completed",
            summary="rwvon is live",
            checks=[LiveStatus(platform="twitch", handle="rwvon", found=True, is_live=True)],
            model="test-model",
        )


class Harness:
    """A manager over scripted frames. A frame is its name; the engine reads by (frame, part)."""

    def __init__(self, tmp_path: Path, frames: list[bytes], reads: dict, *, hold: bool = False, **settings) -> None:
        self.settings = Settings(_env_file=None, **settings)
        self.frames = frames
        self.hold = hold
        self.reads = reads
        self.resolves = 0
        self.streams: list[FakeStream] = []
        self.opened: list[tuple[OcrRegion, int]] = []
        self.sleeps: list[float] = []
        self.encoded: list[bytes] = []
        self.remembered = []
        self.clips: list[tuple[str, str, str]] = []
        self.publisher = FakePublisher()
        self.agent = FakeAgent()
        rwvon = LiveStatus(
            platform="twitch", handle="rwvon", display_name="RwVon", found=True, is_live=True, viewers=42,
            url="https://www.twitch.tv/rwvon",
        )  # fmt: skip
        self.twitch = FakeSource("twitch", {"rwvon": rwvon}, hits=[rwvon])
        self.kick = FakeSource(
            "kick",
            {"rwvon_": LiveStatus(platform="kick", handle="rwvon_", found=True, url="https://kick.com/rwvon_")},
        )
        self.manager = self.build(tmp_path)

    def build(self, tmp_path: Path) -> OcrCaptureManager:
        return OcrCaptureManager(
            settings_provider=lambda: self.settings,
            engine=self,
            agent_factory=lambda _settings: self.agent,
            data_dir=tmp_path,
            publisher=self.publisher,
            remember=self.remembered.append,
            sources_factory=lambda _settings: {"twitch": self.twitch, "kick": self.kick},
            resolve=self._resolve,
            grab=self._grab,
            open_stream=self._open,
            crop=self._crop,
            encode=self._encode,
            clip=self._clip,
            sleep=self._sleep,
        )

    async def _resolve(self, page_url: str, quality: str, timeout: float) -> str:
        self.resolves += 1
        if self.resolves > 1:
            raise ToolFailure("Could not resolve the live stream: No playable streams found")
        return "https://cdn.example/live.m3u8"

    async def _grab(self, url: str, region: OcrRegion | None, timeout: float) -> bytes:
        return b"full"

    async def _open(self, url: str, region: OcrRegion, interval: int) -> FakeStream:
        self.opened.append((region, interval))
        stream = FakeStream(self.frames, self.hold)
        self.streams.append(stream)
        return stream

    def _crop(self, image: bytes, box) -> bytes:
        # The gate sits at the bottom of whatever image it is cut from.
        return image.split(b"|")[0] + (b"|gate" if box[1] > 0.6 else b"|region")

    def _clip(self, platform: str, login: str, origin: str) -> str:
        self.clips.append((platform, login, origin))
        return f"clip-{len(self.clips)}"

    def _encode(self, image: bytes) -> bytes:
        self.encoded.append(image)
        return b"jpeg:" + image

    async def read(self, image: bytes) -> OcrResult:
        lines = self.reads.get(image, [])
        return OcrResult(text="\n".join(lines), confidence=0.9 if lines else 0.0, lines=lines)

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        await asyncio.sleep(0)

    def request(self, **overrides) -> CreateOcrCaptureRequest:
        values = {"channel": "metaphor", "region": REGION, "minutes": 1, "gate": GATE, **overrides}
        return CreateOcrCaptureRequest(**values)

    async def run(self, **overrides) -> OcrCapture:
        capture = self.manager.create(self.request(**overrides), "metaphor")
        await asyncio.wait_for(self.manager._runs[capture.capture_id].task, timeout=5)
        return capture


def _gated_reads() -> dict:
    feed = ["Metaphor RwVon_"]
    return {
        b"f3|gate": [MATCH_ID],
        b"f3|region": feed,
        b"f4|region": feed,
        b"f5|region": ["Metaphor RwVnn_", "Enemy Wiped"],
    }


@pytest.mark.anyio
async def test_gated_capture_reads_only_during_a_match_and_looks_names_up(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [b"f1", b"f2", b"f3", b"f4", b"f5", b"f6"], _gated_reads())
    capture = await harness.run()

    # f1: checked, no number. f2: dropped unchecked. f3: number seen, read. f4: read.
    # f5: check misses once, still read. f6: second miss in a row, paused.
    assert capture.status == "completed"
    assert capture.detail == "Stream ended"
    assert (capture.sample_count, capture.skipped_frames, capture.gate_checks) == (3, 3, 4)
    assert capture.match_id == MATCH_ID
    assert capture.finished_at is not None

    # ffmpeg is asked for the rectangle holding both the region and the gate.
    sent, interval = harness.opened[0]
    assert interval == 1
    assert (sent.x, sent.y, round(sent.w, 4), round(sent.h, 4)) == (0.0, 0.5, 0.5, 0.5)
    assert harness.streams[0].closed
    # Three failed reconnects before giving up on the stream.
    assert harness.resolves == 4

    # RwVon_ was read in two samples: looked up once, exact handle first, then the search hit.
    assert [lookup.name for lookup in capture.lookups] == ["RwVon_"]
    lookup = capture.lookups[0]
    assert (lookup.order, lookup.line, lookup.source) == ("streamer first", "Metaphor RwVon_", "live")
    by_platform = {account.platform: account for account in lookup.accounts}
    assert by_platform["twitch"].how == "search"
    assert by_platform["twitch"].status.is_live
    assert harness.twitch.checked == ["RwVon_", "rwvon"]
    assert by_platform["kick"].how == "exact"
    assert by_platform["kick"].status.found and not by_platform["kick"].status.is_live
    assert (capture.names_looked_up, capture.live_found) == (1, 1)

    # The lookup goes through Kafka as a reading carrying the live checks.
    assert len(harness.publisher.published) == 1
    reading = harness.publisher.published[0]
    assert reading.watch_id == capture.capture_id
    assert reading.text == "Metaphor RwVon_"
    assert reading.agent_status == "completed"
    assert [check.handle for check in reading.live_checks] == ["rwvon", "rwvon_"]
    assert harness.remembered == [reading]

    text = await harness.manager.log_text(capture.capture_id)
    rows = text.splitlines()
    assert any(row.startswith("# ") and row.endswith("waiting for a match (no match number on screen yet)") for row in rows)
    assert any(row.endswith(f"match {MATCH_ID} on screen, reading") for row in rows)
    assert any(row.endswith(f"match {MATCH_ID} off screen, paused") for row in rows)
    assert any("#1 ocr=" in row and row.endswith("conf=0.90 | Metaphor RwVon_") for row in rows)
    assert any(row.endswith("| Metaphor RwVnn_ / Enemy Wiped") for row in rows)
    assert any("lookup RwVon_ (streamer first): twitch LIVE 42 https://www.twitch.tv/rwvon, kick offline" in row for row in rows)

    detail = await harness.manager.detail(capture.capture_id, 2)
    assert len(detail.log) == 2
    assert detail.log[-1].kind == "note"

    # The live view holds the last frame taken: f6, dropped because the match went off screen.
    frame = await harness.manager.frame(capture.capture_id)
    assert (frame.seq, frame.skipped, frame.n, frame.lines) == (6, True, 0, [])
    assert base64.b64decode(frame.image.removeprefix("data:image/jpeg;base64,")) == b"jpeg:f6"


@pytest.mark.anyio
async def test_ungated_capture_reads_every_frame_and_can_be_stopped(tmp_path: Path) -> None:
    reads = {b"f1": ["Metaphor Dongy"], b"f2": ["Metaphor Dongy"], b"f3": ["Metaphor Dongy"]}
    harness = Harness(tmp_path, [b"f1", b"f2", b"f3"], reads, hold=True)
    capture = harness.manager.create(harness.request(gate=None, live_search="off"), "metaphor")
    for _ in range(50):
        await asyncio.sleep(0)
        if capture.sample_count == 3:
            break
    assert capture.status == "reading"
    # No gate: the region itself is sent and nothing is cropped or skipped.
    assert harness.opened[0][0] == REGION
    assert (capture.sample_count, capture.skipped_frames, capture.gate_checks) == (3, 0, 0)

    # The live view pairs the frame OCR was given with the text read in it.
    frame = await harness.manager.frame(capture.capture_id)
    assert (frame.seq, frame.skipped, frame.n, frame.lines) == (3, False, 3, ["Metaphor Dongy"])
    assert base64.b64decode(frame.image.removeprefix("data:image/jpeg;base64,")) == b"jpeg:f3"
    # Asking again for the same frame does not encode it again.
    await harness.manager.frame(capture.capture_id)
    assert harness.encoded == [b"f3"]

    # The analysis is available while the capture runs.
    running = await harness.manager.analysis(capture.capture_id)
    assert [row.name for row in running.same_line] == ["Dongy"]

    stopped = await harness.manager.stop_capture(capture.capture_id)
    assert stopped.status == "stopped"
    assert stopped.lookups == []  # live search was off
    assert harness.streams[0].closed

    # After the capture the samples come back from the log file.
    analysis = await harness.manager.analysis(capture.capture_id)
    assert analysis.sample_count == 3
    assert [row.name for row in analysis.names] == ["Dongy"]


@pytest.mark.anyio
async def test_capture_fails_when_the_stream_cannot_be_read(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [], {})
    harness.resolves = 1  # every resolve fails
    capture = await harness.run()
    assert capture.status == "failed"
    assert await harness.manager.frame(capture.capture_id) is None
    assert "No playable streams" in capture.error
    assert harness.sleeps == [5.0, 5.0, 5.0]


@pytest.mark.anyio
async def test_capture_stops_when_the_feature_is_turned_off(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [b"f1"], {}, enable_ocr=False)
    capture = await harness.run(gate=None)
    assert capture.status == "stopped"
    assert "turned off" in capture.detail
    assert harness.opened == []


@pytest.mark.anyio
async def test_limits(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [], {}, hold=True, ocr_capture_max_concurrent=1, ocr_capture_max_minutes=10)
    with pytest.raises(CaptureTooLongError):
        harness.manager.create(harness.request(minutes=11), "metaphor")
    first = harness.manager.create(harness.request(), "metaphor")
    with pytest.raises(CaptureLimitError):
        harness.manager.create(harness.request(), "metaphor")
    await harness.manager.delete(first.capture_id)
    assert harness.manager.list() == []
    assert not list((tmp_path / "captures").glob("*"))


@pytest.mark.anyio
async def test_search_and_agent_steps(tmp_path: Path) -> None:
    feed = ["Metaphor RwVon_", "Batman Metaphor"]
    reads = {name: feed for name in (b"f1", b"f2", b"f3")}
    harness = Harness(tmp_path, [b"f1", b"f2", b"f3"], reads)
    capture = await harness.run(gate=None, live_search="off", hint="kill feed")
    assert capture.lookups == []
    run = harness.manager._runs[capture.capture_id]

    harness.manager.start_search(capture.capture_id, CaptureSearchRequest(only_same_line=True, max_names=1))
    assert capture.search_running
    with pytest.raises(CaptureBusyError):
        harness.manager.start_search(capture.capture_id, CaptureSearchRequest())
    await asyncio.gather(*run.side_tasks)
    assert not capture.search_running
    assert [(lookup.name, lookup.source) for lookup in capture.lookups] == [("RwVon_", "search")]

    # A second search skips the name already looked up and takes the next one.
    harness.manager.start_search(capture.capture_id, CaptureSearchRequest(only_same_line=True, max_names=2))
    await asyncio.gather(*run.side_tasks)
    assert [lookup.name for lookup in capture.lookups] == ["RwVon_", "Batman"]
    assert capture.lookups[1].order == "name first"
    assert len(harness.publisher.published) == 2

    harness.manager.start_agent(capture.capture_id)
    assert capture.agent_status == "pending"
    with pytest.raises(CaptureBusyError):
        harness.manager.start_agent(capture.capture_id)
    await asyncio.gather(*run.side_tasks)
    assert (capture.agent_status, capture.agent_summary, capture.agent_model) == (
        "completed",
        "rwvon is live",
        "test-model",
    )
    assert [check.handle for check in capture.agent_checks] == ["rwvon"]
    # The agent gets the recurring lines, most-read first, and the capture's hint.
    assert harness.agent.calls == [("Metaphor RwVon_\nBatman Metaphor", "kill feed", "metaphor")] or harness.agent.calls == [
        ("Batman Metaphor\nMetaphor RwVon_", "kill feed", "metaphor")
    ]


@pytest.mark.anyio
async def test_agent_is_skipped_without_recurring_lines(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [b"f1"], {b"f1": ["Metaphor RwVon_"]})
    capture = await harness.run(gate=None, live_search="off")
    harness.manager.start_agent(capture.capture_id)
    await asyncio.gather(*harness.manager._runs[capture.capture_id].side_tasks)
    assert capture.agent_status == "skipped"
    assert harness.agent.calls == []


@pytest.mark.anyio
async def test_saved_captures_are_listed_after_a_restart(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [b"f1", b"f2"], {b"f1": ["Metaphor Dongy"], b"f2": ["Metaphor Dongy"]})
    finished = await harness.run(gate=None)

    # A capture that was running when the process died.
    interrupted = finished.model_copy(update={"capture_id": "interrupted", "status": "reading", "finished_at": None})
    (tmp_path / "captures" / "interrupted.json").write_text(dumps(interrupted.model_dump(mode="json")), encoding="utf-8")
    (tmp_path / "captures" / "broken.json").write_text("{not json", encoding="utf-8")

    restarted = harness.build(tmp_path)
    await restarted.start()
    by_id = {capture.capture_id: capture for capture in restarted.list()}
    assert set(by_id) == {finished.capture_id, "interrupted"}
    assert by_id[finished.capture_id].status == "completed"
    assert by_id[finished.capture_id].lookups[0].name == "Dongy"
    assert by_id["interrupted"].status == "stopped"
    assert "restart" in by_id["interrupted"].detail

    detail = await restarted.detail(finished.capture_id)
    assert [entry.n for entry in detail.log if entry.kind == "sample"] == [1, 2]
    assert (await restarted.analysis(finished.capture_id)).sample_count == 2


@pytest.mark.anyio
async def test_preview_reads_the_region_and_the_gate_from_one_frame(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [], {b"full|region": ["Metaphor RwVon_"], b"full|gate": ["1632 0755 1364 2862 81"]})
    preview = await harness.manager.preview("twitch", "metaphor", REGION, GATE)
    assert preview.region.lines == ["Metaphor RwVon_"]
    assert (preview.gate_checked, preview.match_id) == (True, MATCH_ID)

    harness.reads[b"full|gate"] = ["12345"]  # too short to be a match number
    harness.resolves = 0
    preview = await harness.manager.preview("twitch", "metaphor", REGION, GATE)
    assert (preview.gate_checked, preview.match_id) == (True, "")
    harness.resolves = 0
    preview = await harness.manager.preview("twitch", "metaphor", REGION, None)
    assert (preview.gate_checked, preview.match_id) == (False, "")


# -- frame_stream helpers ------------------------------------------------------


def _png(color: tuple[int, int, int], size: tuple[int, int] = (20, 10)) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def test_read_png_splits_concatenated_frames() -> None:
    first, second = _png((255, 0, 0)), _png((0, 255, 0), (8, 8))
    pipe = io.BytesIO(first + second)
    assert read_png(pipe) == first
    assert read_png(pipe) == second
    with pytest.raises(ToolFailure):
        read_png(pipe)
    with pytest.raises(ToolFailure):
        read_png(io.BytesIO(b"not a png at all"))


def test_union_within_and_crop() -> None:
    sent = union(REGION, GATE.region)
    assert (sent.x, sent.y, round(sent.w, 4), round(sent.h, 4)) == (0.0, 0.5, 0.5, 0.5)
    box = within(GATE.region, sent)
    assert [round(value, 4) for value in box] == [0.0, 0.9, 0.4, 0.1]

    from PIL import Image

    cropped = Image.open(io.BytesIO(crop_image(_png((1, 2, 3), (100, 50)), (0.5, 0.0, 0.25, 1.0))))
    assert cropped.size == (25, 50)


def test_build_stream_command_samples_at_the_interval_and_crops() -> None:
    command = build_stream_command("https://cdn.example/live.m3u8", REGION, 2)
    assert command[0] == "ffmpeg"
    assert command[command.index("-vf") + 1].startswith("fps=1/2,crop=iw*0.50000:ih*0.40000:")
    assert command[-3:] == ["-f", "image2pipe", "pipe:1"]


def _live(handle: str, category: str, platform: str = "twitch") -> LiveStatus:
    return LiveStatus(platform=platform, handle=handle, found=True, is_live=True, category=category)


@pytest.mark.anyio
async def test_auto_clip_clips_an_account_live_in_the_same_category(tmp_path: Path) -> None:
    harness = Harness(tmp_path, [b"f1", b"f2", b"f3", b"f4", b"f5", b"f6"], _gated_reads())
    harness.twitch.channels = {"metaphor": _live("metaphor", "Call of Duty: Warzone"), "rwvon": _live("rwvon", "call of duty: warzone ")}
    harness.twitch.hits = [harness.twitch.channels["rwvon"]]
    harness.kick.channels = {"rwvon_": _live("rwvon_", "Call of Duty: Warzone", "kick")}

    capture = await harness.run(auto_clip=True)

    assert harness.clips == [("twitch", "rwvon", "RwVon_ seen in metaphor's stream (Call of Duty: Warzone)")]
    by_platform = {account.platform: account for account in capture.lookups[0].accounts}
    assert by_platform["twitch"].clip_job_id == "clip-1"
    assert by_platform["twitch"].clip_note == "clipped: also live in Call of Duty: Warzone"
    assert by_platform["kick"].clip_job_id == ""
    assert by_platform["kick"].clip_note == "not clipped: kick clips are not supported"
    assert (capture.clips_started, capture.category) == (1, "Call of Duty: Warzone")
    assert "clip twitch rwvon: clipped: also live in Call of Duty: Warzone" in await harness.manager.log_text(capture.capture_id)
    # Survives a restart with the capture.
    reloaded = harness.build(tmp_path)
    await reloaded.start()
    assert reloaded.get(capture.capture_id).lookups[0].accounts[0].clip_job_id == "clip-1"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("own", "theirs", "auto_clip", "note"),
    [
        ("Call of Duty: Warzone", "Fortnite", True, "not clipped: streaming Fortnite, not Call of Duty: Warzone"),
        ("", "Fortnite", True, "not clipped: metaphor's category is unknown"),
        ("Fortnite", "Fortnite", False, ""),
    ],
)
async def test_auto_clip_needs_the_same_category_and_the_option(tmp_path: Path, own, theirs, auto_clip, note) -> None:
    harness = Harness(tmp_path, [b"f1", b"f2", b"f3", b"f4", b"f5", b"f6"], _gated_reads())
    harness.twitch.channels = {"metaphor": _live("metaphor", own), "rwvon": _live("rwvon", theirs)}
    harness.twitch.hits = [harness.twitch.channels["rwvon"]]

    capture = await harness.run(auto_clip=auto_clip)

    assert harness.clips == []
    assert capture.clips_started == 0
    twitch = next(account for account in capture.lookups[0].accounts if account.platform == "twitch")
    assert (twitch.clip_job_id, twitch.clip_note) == ("", note)
