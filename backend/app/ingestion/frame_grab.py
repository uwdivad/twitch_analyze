"""Grab single video frames from a live stream for OCR.

``streamlink --stream-url`` resolves the live HLS playlist (it owns the playback-token
dance), then each sample is one short ffmpeg run that decodes a single frame from the
newest segment, optionally cropped to a region. Sampling this way downloads about one
segment per sample instead of holding the whole stream open.
"""

from __future__ import annotations

import asyncio

from app.ingestion.media_tools import ToolFailure, resolve_stream_url, run_tool, stderr_detail
from app.models.ocr import OcrRegion

__all__ = [
    "build_frame_command",
    "build_live_url_command",
    "crop_filter",
    "grab_frame",
    "live_input_args",
    "live_page_url",
    "resolve_live_url",
]


def live_page_url(platform: str, channel_login: str) -> str:
    if platform == "twitch":
        return f"https://twitch.tv/{channel_login}"
    raise ToolFailure(f"Unsupported platform: {platform}")


def build_live_url_command(page_url: str, quality: str = "best") -> list[str]:
    return ["streamlink", "--stream-url", page_url, quality]


def crop_filter(region: OcrRegion) -> str:
    """ffmpeg crop expression for a fractional region (resolution independent)."""
    return f"crop=iw*{region.w:.5f}:ih*{region.h:.5f}:iw*{region.x:.5f}:ih*{region.y:.5f}"


def live_input_args(stream_url: str) -> list[str]:
    """The start of every ffmpeg command here: quiet, no stdin, reading the live playlist."""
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
    ]


def build_frame_command(stream_url: str, region: OcrRegion | None = None) -> list[str]:
    """One frame to stdout: PNG of the cropped region, or a JPEG of the full frame."""
    command = [*live_input_args(stream_url), "-frames:v", "1", "-an"]
    if region is not None:
        command += ["-vf", crop_filter(region), "-c:v", "png"]
    else:
        command += ["-c:v", "mjpeg", "-q:v", "4"]
    command += ["-f", "image2pipe", "pipe:1"]
    return command


async def resolve_live_url(page_url: str, quality: str, timeout_seconds: float) -> str:
    return await resolve_stream_url(build_live_url_command(page_url, quality), timeout_seconds, what="live stream")


async def grab_frame(stream_url: str, region: OcrRegion | None, timeout_seconds: float) -> bytes:
    """Image bytes of one frame; raises ``ToolFailure`` when ffmpeg yields nothing."""
    command = build_frame_command(stream_url, region)
    completed = await asyncio.to_thread(run_tool, command, timeout_seconds, tool="ffmpeg")
    if completed.returncode != 0 or not completed.stdout:
        raise ToolFailure(f"Could not grab a frame: {stderr_detail(completed, 'ffmpeg')}")
    return completed.stdout
