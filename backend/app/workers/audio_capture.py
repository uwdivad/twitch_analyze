import asyncio
import logging
import os
import subprocess
import threading
from collections import deque
from collections.abc import AsyncIterator, Set
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from openai import OpenAI

from app.core.config import get_settings
from app.core.logging_setup import configure_logging
from app.models.chat import TranscriptSegment
from app.storage.kafka import KafkaJsonProducer
from app.workers.batch_consumer import install_stop_signals

logger = logging.getLogger(__name__)

# ffmpeg names each chunk after its start time; parse_chunk_started_at reads it back.
CHUNK_TIMESTAMP_FORMAT = "%Y%m%dT%H%M%SZ"


@dataclass(frozen=True)
class AudioChunk:
    channel_login: str
    path: Path
    started_at: datetime
    ended_at: datetime


def build_streamlink_command(channel_login: str) -> list[str]:
    return ["streamlink", "--stdout", f"https://twitch.tv/{channel_login}", "best"]


def build_ffmpeg_command(output_pattern: Path, segment_seconds: int) -> list[str]:
    return [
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
        str(segment_seconds),
        "-reset_timestamps",
        "1",
        "-strftime",
        "1",
        str(output_pattern),
    ]


def parse_chunk_started_at(path: Path) -> datetime | None:
    try:
        return datetime.strptime(path.stem, CHUNK_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError:
        return None


# How long a stopped process gets to exit before it is killed, and how long ffmpeg
# gets to finish the last chunk once streamlink has stopped feeding it.
PROCESS_STOP_GRACE_SECONDS = 5
STDERR_TAIL_LINES = 50
# The longest stderr "line" kept in one piece; longer output is split.
STDERR_MAX_LINE_BYTES = 65536
# How often a running pipeline is checked for an exited process.
EXIT_POLL_SECONDS = 0.25


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    """Blocking: terminate a process, then kill it if it ignores that."""
    if process.poll() is not None:
        return
    with suppress(OSError):
        process.terminate()
    try:
        process.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        with suppress(OSError):
            process.kill()
        process.wait()


def _tail_stderr(process: subprocess.Popen[bytes]) -> tuple[threading.Thread | None, deque[str]]:
    """Read a process's stderr on a thread, keeping only the last lines.

    Verbose tools (streamlink/ffmpeg) can fill the ~64KB OS pipe buffer and deadlock
    the capture if stderr is never read while the process runs.
    """
    lines: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
    stderr = process.stderr
    if stderr is None:
        return None, lines

    def drain() -> None:
        try:
            for raw_line in iter(lambda: stderr.readline(STDERR_MAX_LINE_BYTES), b""):
                lines.append(raw_line.decode("utf-8", errors="replace").rstrip("\r\n"))
        except (OSError, ValueError):
            logger.debug("stderr drain failed", exc_info=True)

    thread = threading.Thread(target=drain, name="audio-capture-stderr", daemon=True)
    thread.start()
    return thread, lines


@dataclass
class CapturePipeline:
    """A running ``streamlink | ffmpeg`` pair."""

    streamlink: subprocess.Popen[bytes]
    ffmpeg: subprocess.Popen[bytes]
    _stderr_threads: list[threading.Thread] = field(default_factory=list)
    streamlink_stderr: deque[str] = field(default_factory=deque)
    ffmpeg_stderr: deque[str] = field(default_factory=deque)

    @classmethod
    def start(cls, streamlink_command: list[str], ffmpeg_command: list[str], env: dict[str, str]) -> "CapturePipeline":
        """Blocking: start both processes with streamlink's stdout piped into ffmpeg.

        If ffmpeg cannot be started, the streamlink process already running is stopped.
        """
        streamlink = subprocess.Popen(
            streamlink_command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )
        try:
            ffmpeg = subprocess.Popen(
                ffmpeg_command,
                stdin=streamlink.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=env,
            )
        except BaseException:
            _stop_process(streamlink)
            for pipe in (streamlink.stdout, streamlink.stderr):
                if pipe is not None:
                    pipe.close()
            raise
        # ffmpeg has its own handle on the pipe. Closing ours means streamlink gets a
        # broken pipe (and exits) if ffmpeg dies.
        if streamlink.stdout is not None:
            streamlink.stdout.close()

        pipeline = cls(streamlink=streamlink, ffmpeg=ffmpeg)
        for process, attribute in ((streamlink, "streamlink_stderr"), (ffmpeg, "ffmpeg_stderr")):
            thread, lines = _tail_stderr(process)
            setattr(pipeline, attribute, lines)
            if thread is not None:
                pipeline._stderr_threads.append(thread)
        return pipeline

    def exited(self) -> bool:
        return self.streamlink.poll() is not None or self.ffmpeg.poll() is not None

    async def wait_exit(self, timeout: float) -> bool:
        """Wait up to ``timeout`` seconds; True as soon as either process has exited."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not self.exited():
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(EXIT_POLL_SECONDS, remaining))
        return True

    def stop(self) -> None:
        """Blocking: stop both processes and finish reading their stderr.

        streamlink goes first so ffmpeg sees the end of its input and closes the chunk
        it is writing; ffmpeg is only terminated if it does not finish on its own.
        """
        _stop_process(self.streamlink)
        with suppress(subprocess.TimeoutExpired):
            self.ffmpeg.wait(timeout=PROCESS_STOP_GRACE_SECONDS)
        _stop_process(self.ffmpeg)
        for thread in self._stderr_threads:
            thread.join(timeout=2)
        for process in (self.streamlink, self.ffmpeg):
            if process.stderr is not None:
                with suppress(OSError):
                    process.stderr.close()


class AudioCaptureWorker:
    def __init__(self) -> None:
        settings = get_settings()
        self._settings = settings
        self._stop = asyncio.Event()
        self._producer = KafkaJsonProducer(settings.kafka_bootstrap_servers, settings.kafka_transcript_topic)
        self._openai = OpenAI(api_key=settings.openai_api_key) if settings.openai_api_key else None

    async def run(self) -> None:
        if not self._settings.enable_audio_capture:
            logger.info("Audio capture is disabled")
            return
        if not self._settings.audio_channel_logins:
            logger.warning("Audio capture enabled but no channels are configured")
            return
        if self._openai is None:
            logger.error("Audio capture requires OPENAI_API_KEY for transcription")
            return

        await self._producer.start()
        tasks = [
            asyncio.create_task(self._run_channel(channel_login))
            for channel_login in self._settings.audio_channel_logins
        ]
        try:
            await self._stop.wait()
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task
            await self._producer.stop()

    def stop(self) -> None:
        self._stop.set()

    async def _run_channel(self, channel_login: str) -> None:
        backoff_seconds = 5
        processed: set[Path] = set()
        channel_dir = Path(self._settings.audio_chunk_dir) / channel_login
        channel_dir.mkdir(parents=True, exist_ok=True)

        while not self._stop.is_set():
            try:
                await self._capture_until_exit(channel_login, channel_dir, processed)
                # Keep chunk processing/cleanup inside the protected retry loop so a
                # transient Kafka publish error cannot silently kill this channel's task.
                await self._process_chunks(channel_login, channel_dir, processed)
                await self._cleanup_expired_chunks(channel_dir, processed)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Audio capture failed for %s", channel_login)

            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff_seconds)
            except TimeoutError:
                pass

    async def _capture_until_exit(self, channel_login: str, channel_dir: Path, processed: set[Path]) -> None:
        """Capture until streamlink or ffmpeg exits or the worker is stopped,
        transcribing finished chunks as they appear."""
        async with self._capture_pipeline(channel_login, channel_dir) as pipeline:
            logger.info("Started audio capture for %s", channel_login)
            while not self._stop.is_set():
                exited = await pipeline.wait_exit(2)
                await self._process_chunks(channel_login, channel_dir, processed)
                await self._cleanup_expired_chunks(channel_dir, processed)
                if exited:
                    break

    async def capture_channel_for_duration(self, channel_login: str, duration_seconds: int) -> int:
        if self._openai is None:
            raise RuntimeError("OPENAI_API_KEY is required for transcription")

        await self._producer.start()
        processed: set[Path] = set()
        channel_dir = Path(self._settings.audio_chunk_dir) / channel_login
        channel_dir.mkdir(parents=True, exist_ok=True)
        before = set(channel_dir.glob("*.wav"))
        try:
            await self._capture_for_duration(channel_login, channel_dir, processed, before, duration_seconds)
            # ffmpeg has stopped, so the last (partial) chunk is complete too.
            await self._process_chunks(channel_login, channel_dir, processed, skip=before, require_ready=False)
        finally:
            await self._producer.stop()
            await self._cleanup_expired_chunks(channel_dir, processed)
        return len(processed)

    async def _capture_for_duration(
        self,
        channel_login: str,
        channel_dir: Path,
        processed: set[Path],
        existing: set[Path],
        duration_seconds: int,
    ) -> None:
        """Like ``_capture_until_exit`` but also ends after ``duration_seconds``,
        and leaves the ``existing`` chunks of earlier captures alone."""
        async with self._capture_pipeline(channel_login, channel_dir) as pipeline:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + duration_seconds
            logger.info("Started timed audio capture for %s (%ss)", channel_login, duration_seconds)
            while not self._stop.is_set():
                remaining = deadline - loop.time()
                if remaining <= 0:
                    break
                exited = await pipeline.wait_exit(min(2, remaining))
                await self._process_chunks(channel_login, channel_dir, processed, skip=existing)
                if exited:
                    break

    @asynccontextmanager
    async def _capture_pipeline(
        self,
        channel_login: str,
        channel_dir: Path,
    ) -> AsyncIterator[CapturePipeline]:
        """Run ``streamlink | ffmpeg``, which writes timestamped WAV chunks into ``channel_dir``.

        Both run through the blocking ``subprocess`` API (in threads), not asyncio
        subprocesses: uvicorn's Windows event loop has no subprocess support, and timed
        transcription runs inside the API process.

        Leaving the block stops both processes. A process that had already exited on
        its own with a non-zero code is logged with the tail of its stderr.
        """
        output_pattern = channel_dir / f"{CHUNK_TIMESTAMP_FORMAT}.wav"
        # TZ: ffmpeg's -strftime uses local time, and chunk names are read back as UTC.
        # "UTC0" is the form both POSIX and the Windows C runtime accept.
        env = dict(os.environ)
        env["TZ"] = "UTC0"
        pipeline = await asyncio.to_thread(
            CapturePipeline.start,
            build_streamlink_command(channel_login),
            build_ffmpeg_command(output_pattern, self._settings.audio_segment_seconds),
            env,
        )
        streamlink_exit: int | None = None
        ffmpeg_exit: int | None = None
        try:
            yield pipeline
        finally:
            # Exit codes from before the stop: a process we terminate ourselves is not a failure.
            streamlink_exit = pipeline.streamlink.poll()
            ffmpeg_exit = pipeline.ffmpeg.poll()
            await asyncio.to_thread(pipeline.stop)

        if streamlink_exit not in (0, None):
            detail = "\n".join(pipeline.streamlink_stderr).strip()
            logger.warning("Streamlink exited for %s with %s: %s", channel_login, streamlink_exit, detail)
        if ffmpeg_exit not in (0, None):
            detail = "\n".join(pipeline.ffmpeg_stderr).strip()
            logger.warning("FFmpeg exited for %s with %s: %s", channel_login, ffmpeg_exit, detail)

    async def _process_chunks(
        self,
        channel_login: str,
        channel_dir: Path,
        processed: set[Path],
        *,
        skip: Set[Path] = frozenset(),
        require_ready: bool = True,
    ) -> None:
        """Transcribe and publish every chunk not in ``processed`` or ``skip``, oldest first.

        ``require_ready`` leaves out a chunk ffmpeg may still be writing; turn it off
        only once ffmpeg has stopped.
        """
        for path in sorted(channel_dir.glob("*.wav")):
            if path in skip or path in processed:
                continue
            if require_ready and not self._is_ready(path):
                continue
            started_at = parse_chunk_started_at(path)
            if started_at is None:
                processed.add(path)
                logger.warning("Skipping audio chunk with unexpected filename: %s", path)
                continue
            chunk = AudioChunk(
                channel_login=channel_login,
                path=path,
                started_at=started_at,
                ended_at=started_at + timedelta(seconds=self._settings.audio_segment_seconds),
            )
            await self._transcribe_and_publish(chunk)
            processed.add(path)

    def _is_ready(self, path: Path) -> bool:
        try:
            stat = path.stat()
        except FileNotFoundError:
            return False
        if stat.st_size == 0:
            return False
        age_seconds = datetime.now(UTC).timestamp() - stat.st_mtime
        return age_seconds >= 2

    async def _transcribe_and_publish(self, chunk: AudioChunk) -> None:
        assert self._openai is not None
        status = "transcribed"
        text = ""
        error = ""
        try:
            text = await asyncio.to_thread(self._transcribe_file, chunk.path)
        except Exception as exc:
            status = "failed"
            error = str(exc)
            logger.exception("Failed to transcribe %s", chunk.path)

        segment = TranscriptSegment(
            segment_id=str(uuid4()),
            channel_login=chunk.channel_login,
            session_id=f"{chunk.channel_login}:{chunk.started_at.date().isoformat()}",
            segment_started_at=chunk.started_at,
            segment_ended_at=chunk.ended_at,
            audio_path=str(chunk.path),
            transcript_text=text,
            model=self._settings.openai_transcription_model,
            status=status,
            error=error,
        )
        await self._producer.publish(segment)

    def _transcribe_file(self, path: Path) -> str:
        assert self._openai is not None
        with path.open("rb") as audio_file:
            transcription = self._openai.audio.transcriptions.create(
                model=self._settings.openai_transcription_model,
                file=audio_file,
            )
        return str(getattr(transcription, "text", "")).strip()

    async def _cleanup_expired_chunks(self, channel_dir: Path, processed: set[Path]) -> None:
        cutoff = datetime.now(UTC).timestamp() - (self._settings.audio_retention_minutes * 60)
        for path in channel_dir.glob("*.wav"):
            try:
                mtime = path.stat().st_mtime
            except FileNotFoundError:
                continue
            if mtime > cutoff:
                continue
            with suppress(FileNotFoundError):
                path.unlink()
            processed.discard(path)


async def main() -> None:
    configure_logging(get_settings(), "audio-capture")
    worker = AudioCaptureWorker()
    install_stop_signals(asyncio.get_running_loop(), worker.stop)
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
