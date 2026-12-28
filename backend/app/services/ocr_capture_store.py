"""The files behind OCR feed captures (``app/services/ocr_capture.py``).

Per capture, in ``<ocr_data_dir>/captures``:

- ``<id>.json``: the ``OcrCapture`` with its lookups, rewritten whole on every save;
- ``<id>.jsonl``: the log, one ``CaptureLogEntry`` per line (samples and notes), only
  ever appended to.

Writing never raises: a full disk must not stop a capture, so a failed write is logged
and dropped. Everything here blocks; callers move the large reads to a thread.
"""

from __future__ import annotations

import logging
from contextlib import suppress
from pathlib import Path

from app.core.json import dumps, loads
from app.models.ocr_capture import CaptureLogEntry, OcrCapture, OcrCaptureSample
from app.services.ocr_watch import _write_json_atomic

logger = logging.getLogger(__name__)

__all__ = ["CAPTURES_DIR", "CaptureStore", "format_log", "samples_of"]

CAPTURES_DIR = "captures"


def format_log(entries: list[CaptureLogEntry]) -> str:
    """The capture log as text: one line per sample, ``#`` lines for notes."""
    rows: list[str] = []
    for entry in entries:
        stamp = entry.at.astimezone().strftime("%H:%M:%S")
        if entry.kind == "note":
            rows.append(f"# {stamp} {entry.text}")
        else:
            rows.append(
                f"{stamp} #{entry.n} ocr={entry.ocr_seconds:.2f}s conf={entry.confidence:.2f} | "
                + " / ".join(entry.lines)
            )
    return "\n".join(rows) + ("\n" if rows else "")


def samples_of(entries: list[CaptureLogEntry]) -> list[OcrCaptureSample]:
    """The samples among the log entries, in log order."""
    return [
        OcrCaptureSample(
            n=entry.n,
            at=entry.at,
            ocr_seconds=entry.ocr_seconds,
            confidence=entry.confidence,
            lines=entry.lines,
            match=entry.match,
        )
        for entry in entries
        if entry.kind == "sample"
    ]


class CaptureStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def _capture_path(self, capture_id: str) -> Path:
        return self.directory / f"{capture_id}.json"

    def _log_path(self, capture_id: str) -> Path:
        return self.directory / f"{capture_id}.jsonl"

    def load_captures(self) -> list[OcrCapture]:
        """Every saved capture, as it was last saved; unreadable files are skipped."""
        if not self.directory.is_dir():
            return []
        captures: list[OcrCapture] = []
        for path in sorted(self.directory.glob("*.json")):
            try:
                captures.append(OcrCapture.model_validate(loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                logger.warning("Skipping unreadable OCR capture file %s", path, exc_info=True)
        return captures

    def save(self, capture: OcrCapture) -> None:
        try:
            _write_json_atomic(self._capture_path(capture.capture_id), capture.model_dump(mode="json"))
        except OSError:
            logger.warning("Failed to save OCR capture %s", capture.capture_id, exc_info=True)

    def append_log(self, capture_id: str, entry: CaptureLogEntry) -> None:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with open(self._log_path(capture_id), "a", encoding="utf-8") as handle:
                handle.write(dumps(entry.model_dump(mode="json")) + "\n")
        except OSError:
            logger.warning("Failed to write the OCR capture log for %s", capture_id, exc_info=True)

    def read_log(self, capture_id: str) -> list[CaptureLogEntry]:
        """The whole log, oldest first; empty when the capture has no log file."""
        entries: list[CaptureLogEntry] = []
        try:
            with open(self._log_path(capture_id), encoding="utf-8") as handle:
                for row in handle:
                    if not row.strip():
                        continue
                    try:
                        entries.append(CaptureLogEntry.model_validate(loads(row)))
                    except ValueError:
                        continue  # a half-written last line after a crash
        except FileNotFoundError:
            pass
        return entries

    def delete(self, capture_id: str) -> None:
        for path in (self._capture_path(capture_id), self._log_path(capture_id)):
            with suppress(OSError):
                path.unlink(missing_ok=True)
