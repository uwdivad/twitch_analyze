"""A steady feed of cropped frames from a live stream, for OCR feed captures.

``frame_grab`` starts one ffmpeg per sample, which suits a watch that looks every ten
seconds. A capture samples every second, so here one ffmpeg stays connected to the
stream and writes a cropped PNG to its stdout every ``interval_seconds`` of stream
time; ``FrameStream.read`` hands them out one at a time. ffmpeg blocks on the pipe
while the reader is busy, so a slow reader falls behind live rather than piling
frames up in memory.

The process runs through the blocking ``subprocess`` API with reads in worker threads
(see ``media_tools``: uvicorn's Windows selector loop has no asyncio subprocesses).
"""

from __future__ import annotations

import asyncio
import io
import struct
import subprocess
from typing import IO, Protocol

from app.ingestion.frame_grab import crop_filter
from app.ingestion.media_tools import ToolFailure, kill
from app.models.ocr import OcrRegion

__all__ = [
    "Box",
    "FfmpegFrameStream",
    "FrameStream",
    "build_stream_command",
    "crop_image",
    "open_frame_stream",
    "read_png",
    "to_jpeg",
    "union",
    "within",
]

# (x, y, w, h) as fractions of some image; unlike ``OcrRegion`` it is not validated,
# because a region expressed inside another can land a hair outside 0..1.
Box = tuple[float, float, float, float]

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# A cropped frame is far below this; a larger chunk means the pipe is out of step.
_MAX_CHUNK_BYTES = 64 * 1024 * 1024


class FrameStream(Protocol):
    async def read(self, timeout_seconds: float) -> bytes: ...

    async def close(self) -> None: ...


def union(a: OcrRegion, b: OcrRegion) -> OcrRegion:
    """The smallest region that holds both."""
    x0, y0 = min(a.x, b.x), min(a.y, b.y)
    x1, y1 = min(1.0, max(a.x + a.w, b.x + b.w)), min(1.0, max(a.y + a.h, b.y + b.h))
    return OcrRegion(x=x0, y=y0, w=x1 - x0, h=y1 - y0)


def within(inner: OcrRegion, outer: OcrRegion) -> Box:
    """``inner`` (fractions of the frame) as fractions of ``outer``."""
    return ((inner.x - outer.x) / outer.w, (inner.y - outer.y) / outer.h, inner.w / outer.w, inner.h / outer.h)


def crop_image(image: bytes, box: Box) -> bytes:
    """Blocking: the part of an encoded image inside ``box``, as PNG bytes."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ToolFailure("Pillow is not installed on the backend host") from exc
    with Image.open(io.BytesIO(image)) as opened:
        picture = opened.convert("RGB")
    width, height = picture.size
    x, y, w, h = box
    left, top = max(0, round(x * width)), max(0, round(y * height))
    right, bottom = min(width, round((x + w) * width)), min(height, round((y + h) * height))
    buffer = io.BytesIO()
    picture.crop((left, top, max(left + 1, right), max(top + 1, bottom))).save(buffer, "PNG", compress_level=1)
    return buffer.getvalue()


def to_jpeg(image: bytes) -> bytes:
    """Blocking: an encoded image as a JPEG, small enough to send to the dashboard every second."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise ToolFailure("Pillow is not installed on the backend host") from exc
    with Image.open(io.BytesIO(image)) as opened:
        picture = opened.convert("RGB")
    buffer = io.BytesIO()
    picture.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def build_stream_command(stream_url: str, region: OcrRegion, interval_seconds: int) -> list[str]:
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        # Start at the newest segment of the live playlist instead of 3 back.
        "-live_start_index",
        "-1",
        "-i",
        stream_url,
        "-an",
        "-vf",
        f"fps=1/{max(1, int(interval_seconds))},{crop_filter(region)}",
        "-c:v",
        "png",
        "-f",
        "image2pipe",
        "pipe:1",
    ]


def _read_exact(pipe: IO[bytes], count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = pipe.read(count - len(data))
        if not chunk:
            raise ToolFailure("ffmpeg stopped sending frames (stream ended or connection lost)")
        data += chunk
    return data


def read_png(pipe: IO[bytes]) -> bytes:
    """Blocking: one PNG from a stream of concatenated PNGs (signature, then chunks up to IEND)."""
    data = _read_exact(pipe, 8)
    if data != _PNG_SIGNATURE:
        raise ToolFailure("ffmpeg sent something that is not a PNG frame")
    while True:
        head = _read_exact(pipe, 8)
        length, kind = struct.unpack(">I4s", head)
        if length > _MAX_CHUNK_BYTES:
            raise ToolFailure("ffmpeg sent a malformed PNG frame")
        data += head + _read_exact(pipe, length + 4)
        if kind == b"IEND":
            return data


class FfmpegFrameStream:
    def __init__(self, process: subprocess.Popen[bytes]) -> None:
        self._process = process

    async def read(self, timeout_seconds: float) -> bytes:
        """The next frame. Raises ``ToolFailure`` when the stream ends or stalls."""
        assert self._process.stdout is not None
        try:
            return await asyncio.wait_for(asyncio.to_thread(read_png, self._process.stdout), timeout_seconds)
        except TimeoutError as exc:
            # Killing ffmpeg closes the pipe, which ends the reader thread.
            kill(self._process)
            raise ToolFailure("Timed out waiting for a frame from the stream") from exc

    async def close(self) -> None:
        kill(self._process)
        await asyncio.to_thread(self._process.wait)
        if self._process.stdout is not None:
            self._process.stdout.close()


def _spawn(command: list[str]) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except FileNotFoundError as exc:
        raise ToolFailure("ffmpeg is not installed on the backend host") from exc


async def open_frame_stream(stream_url: str, region: OcrRegion, interval_seconds: int) -> FrameStream:
    command = build_stream_command(stream_url, region, interval_seconds)
    return FfmpegFrameStream(await asyncio.to_thread(_spawn, command))
