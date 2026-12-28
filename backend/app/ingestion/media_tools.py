"""Shared helpers for running streamlink/ffmpeg as blocking subprocesses.

The tools run through the blocking ``subprocess`` API in worker threads rather than
``asyncio.create_subprocess_exec``: uvicorn on Windows serves from a selector event
loop, which has no subprocess support (NotImplementedError), and this way the code
behaves the same on every platform and loop.
"""

from __future__ import annotations

import asyncio
import subprocess
from collections import deque
from contextlib import suppress

__all__ = [
    "MAX_ERROR_CHARS",
    "STDERR_TAIL_LINES",
    "ToolFailure",
    "kill",
    "last_line",
    "resolve_stream_url",
    "run_tool",
    "stderr_detail",
]

STDERR_TAIL_LINES = 30
# How much of a stderr/last-line tool message is surfaced to the user.
MAX_ERROR_CHARS = 200


class ToolFailure(Exception):
    """Expected failure with a message safe to show to the user."""


def last_line(lines: deque[str]) -> str:
    for line in reversed(lines):
        if line.strip():
            return line.strip()[:MAX_ERROR_CHARS]
    return ""


def kill(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        with suppress(OSError):
            process.kill()


def run_tool(args: list[str], timeout_seconds: float, *, tool: str) -> subprocess.CompletedProcess[bytes]:
    """Blocking helper: run a tool to completion, capturing stdout and stderr."""
    try:
        return subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ToolFailure(f"{tool} is not installed on the backend host") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolFailure(f"Timed out running {tool}") from exc


def stderr_detail(completed: subprocess.CompletedProcess[bytes], tool: str) -> str:
    """Last non-empty stderr line of a finished tool, or its exit code."""
    errors = deque(completed.stderr.decode("utf-8", errors="replace").splitlines(), maxlen=STDERR_TAIL_LINES)
    return last_line(errors) or f"{tool} exited with {completed.returncode}"


async def resolve_stream_url(command: list[str], timeout_seconds: float, *, what: str) -> str:
    """Run a ``streamlink --stream-url`` command and return the playlist URL it prints.

    ``what`` names the stream in error messages ("VOD stream", "live stream").
    """
    try:
        completed = await asyncio.to_thread(run_tool, command, timeout_seconds, tool="streamlink")
    except ToolFailure as exc:
        if "Timed out" in str(exc):
            raise ToolFailure(f"Timed out resolving the {what} URL") from exc
        raise
    output = completed.stdout.decode("utf-8", errors="replace")
    urls = [line.strip() for line in output.splitlines() if line.strip().startswith("http")]
    if completed.returncode != 0 or not urls:
        detail = stderr_detail(completed, "streamlink")
        if not completed.stderr.strip():
            # streamlink reports "error: No playable streams found" on stdout.
            lines = deque(output.splitlines(), maxlen=STDERR_TAIL_LINES)
            detail = last_line(lines) or detail
        raise ToolFailure(f"Could not resolve the {what}: {detail}")
    return urls[-1]
