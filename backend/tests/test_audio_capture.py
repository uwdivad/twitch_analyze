import asyncio
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.workers import audio_capture
from app.workers.audio_capture import (
    AudioCaptureWorker,
    AudioChunk,
    build_ffmpeg_command,
    build_streamlink_command,
    parse_chunk_started_at,
)


def test_build_streamlink_command_uses_channel_url_and_stdout() -> None:
    command = build_streamlink_command("example")

    assert command == ["streamlink", "--stdout", "https://twitch.tv/example", "best"]


def test_build_ffmpeg_command_extracts_segmented_mono_audio() -> None:
    command = build_ffmpeg_command(Path("/tmp/audio/%Y%m%dT%H%M%SZ.wav"), 30)

    assert command == [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-i",
        "pipe:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "segment",
        "-segment_time",
        "30",
        "-reset_timestamps",
        "1",
        "-strftime",
        "1",
        str(Path("/tmp/audio/%Y%m%dT%H%M%SZ.wav")),
    ]


def test_parse_chunk_started_at_reads_utc_filename() -> None:
    started_at = parse_chunk_started_at(Path("/tmp/audio/20260507T153000Z.wav"))

    assert started_at == datetime(2026, 5, 7, 15, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    "name",
    ["chunk-0001.wav", "20260507T153000.wav", "20261307T153000Z.wav", "2026-05-07T15:30:00Z.wav", ".wav"],
)
def test_parse_chunk_started_at_returns_none_for_bad_filename(name: str) -> None:
    assert parse_chunk_started_at(Path("/tmp/audio") / name) is None


class RecordingProducer:
    def __init__(self) -> None:
        self.published: list[Any] = []

    async def publish(self, segment: Any) -> None:
        self.published.append(segment)


def _audio_worker(transcribe) -> tuple[AudioCaptureWorker, RecordingProducer]:
    worker = AudioCaptureWorker.__new__(AudioCaptureWorker)
    worker._settings = SimpleNamespace(openai_transcription_model="gpt-4o-mini-transcribe")
    worker._openai = object()  # only checked for presence; _transcribe_file is faked
    producer = RecordingProducer()
    worker._producer = producer
    worker._transcribe_file = transcribe  # type: ignore[method-assign]
    return worker, producer


def _chunk() -> AudioChunk:
    return AudioChunk(
        channel_login="example",
        path=Path("/tmp/audio/example/20260507T153000Z.wav"),
        started_at=datetime(2026, 5, 7, 15, 30, tzinfo=UTC),
        ended_at=datetime(2026, 5, 7, 15, 30, 30, tzinfo=UTC),
    )


@pytest.mark.anyio
async def test_transcribe_and_publish_publishes_failed_segment_when_transcription_raises() -> None:
    def failing_transcribe(path: Path) -> str:
        raise RuntimeError("audio file is corrupt")

    worker, producer = _audio_worker(failing_transcribe)

    await worker._transcribe_and_publish(_chunk())

    assert len(producer.published) == 1
    segment = producer.published[0]
    assert segment.status == "failed"
    assert segment.error == "audio file is corrupt"
    assert segment.transcript_text == ""
    assert segment.channel_login == "example"
    assert segment.session_id == "example:2026-05-07"
    assert segment.audio_path == str(Path("/tmp/audio/example/20260507T153000Z.wav"))
    assert segment.model == "gpt-4o-mini-transcribe"


@pytest.mark.anyio
async def test_transcribe_and_publish_publishes_transcribed_segment() -> None:
    calls: list[Path] = []

    def transcribe(path: Path) -> str:
        calls.append(path)
        return "hello chat"

    worker, producer = _audio_worker(transcribe)

    await worker._transcribe_and_publish(_chunk())

    assert calls == [_chunk().path]
    segment = producer.published[0]
    assert segment.status == "transcribed"
    assert segment.error == ""
    assert segment.transcript_text == "hello chat"
    assert segment.segment_started_at == datetime(2026, 5, 7, 15, 30, tzinfo=UTC)
    assert segment.segment_ended_at == datetime(2026, 5, 7, 15, 30, 30, tzinfo=UTC)


# -- capture pipeline (real child processes standing in for streamlink and ffmpeg) --

FAKE_STREAMLINK = "import sys; sys.stdout.buffer.write(b'audio-bytes'); sys.stdout.flush()"
# Copies stdin into the chunk file named by the last argument, like ffmpeg's segmenter.
FAKE_FFMPEG = "import sys; open(sys.argv[-1], 'wb').write(sys.stdin.buffer.read())"
FAKE_ENDLESS_STREAMLINK = "import time; time.sleep(60)"


def _pipeline_worker(tmp_path: Path, transcribe=lambda path: "hello") -> tuple[AudioCaptureWorker, RecordingProducer]:
    worker, producer = _audio_worker(transcribe)
    worker._settings = SimpleNamespace(
        openai_transcription_model="gpt-4o-mini-transcribe",
        audio_segment_seconds=30,
        audio_retention_minutes=60,
        audio_chunk_dir=str(tmp_path),
    )
    worker._stop = asyncio.Event()
    return worker, producer


@pytest.mark.anyio
async def test_capture_pipeline_pipes_streamlink_into_ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    chunk = tmp_path / "20260507T153000Z.wav"
    monkeypatch.setattr(audio_capture, "build_streamlink_command", lambda channel: [sys.executable, "-c", FAKE_STREAMLINK])
    monkeypatch.setattr(
        audio_capture, "build_ffmpeg_command", lambda pattern, seconds: [sys.executable, "-c", FAKE_FFMPEG, str(chunk)]
    )
    worker, _ = _pipeline_worker(tmp_path)

    async with worker._capture_pipeline("example", tmp_path) as pipeline:
        assert await pipeline.wait_exit(20) is True

    assert chunk.read_bytes() == b"audio-bytes"
    assert pipeline.streamlink.returncode == 0
    assert pipeline.ffmpeg.returncode == 0


@pytest.mark.anyio
async def test_capture_pipeline_stops_streamlink_when_ffmpeg_cannot_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def recording_popen(*args: Any, **kwargs: Any) -> subprocess.Popen[bytes]:
        process = real_popen(*args, **kwargs)
        started.append(process)
        return process

    monkeypatch.setattr(audio_capture.subprocess, "Popen", recording_popen)
    monkeypatch.setattr(
        audio_capture, "build_streamlink_command", lambda channel: [sys.executable, "-c", FAKE_ENDLESS_STREAMLINK]
    )
    monkeypatch.setattr(
        audio_capture, "build_ffmpeg_command", lambda pattern, seconds: [str(tmp_path / "no-such-ffmpeg")]
    )
    worker, _ = _pipeline_worker(tmp_path)

    with pytest.raises(OSError):
        async with worker._capture_pipeline("example", tmp_path):
            pytest.fail("the pipeline must not start without ffmpeg")

    assert len(started) == 1  # streamlink only
    assert started[0].poll() is not None  # and it was stopped, not left running


@pytest.mark.anyio
async def test_capture_pipeline_stop_ends_running_processes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        audio_capture, "build_streamlink_command", lambda channel: [sys.executable, "-c", FAKE_ENDLESS_STREAMLINK]
    )
    monkeypatch.setattr(
        audio_capture,
        "build_ffmpeg_command",
        lambda pattern, seconds: [sys.executable, "-c", FAKE_FFMPEG, str(tmp_path / "20260507T153000Z.wav")],
    )
    worker, _ = _pipeline_worker(tmp_path)

    async with worker._capture_pipeline("example", tmp_path) as pipeline:
        assert await pipeline.wait_exit(0.3) is False

    assert pipeline.streamlink.poll() is not None
    assert pipeline.ffmpeg.poll() is not None


@pytest.mark.anyio
async def test_timed_capture_transcribes_the_chunk_written_by_the_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    channel_dir = tmp_path / "example"
    chunk = channel_dir / "20260507T153000Z.wav"
    monkeypatch.setattr(audio_capture, "build_streamlink_command", lambda channel: [sys.executable, "-c", FAKE_STREAMLINK])
    monkeypatch.setattr(
        audio_capture, "build_ffmpeg_command", lambda pattern, seconds: [sys.executable, "-c", FAKE_FFMPEG, str(chunk)]
    )
    transcribed: list[Path] = []

    def transcribe(path: Path) -> str:
        transcribed.append(path)
        return "hello chat"

    worker, producer = _pipeline_worker(tmp_path, transcribe)

    async def no_op() -> None:
        return None

    producer.start = no_op  # type: ignore[attr-defined]
    producer.stop = no_op  # type: ignore[attr-defined]

    processed = await worker.capture_channel_for_duration("example", 20)

    assert processed == 1
    assert transcribed == [chunk]
    assert [segment.transcript_text for segment in producer.published] == ["hello chat"]
