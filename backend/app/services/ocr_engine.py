"""Local OCR for cropped stream frames.

``RapidOcrEngine`` wraps RapidOCR (ONNX models, CPU). The package is imported on first
use so the API boots without it; everything else depends only on the ``OcrEngine``
protocol, which tests replace with a fake.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.ingestion.media_tools import ToolFailure

logger = logging.getLogger(__name__)

# Images whose short side is below this are upscaled to it before text detection.
DETECTION_MIN_SIDE = 160
MAX_INFERENCE_THREADS = 2


def _inference_threads() -> int:
    # Prefer the CPUs this process may run on (Linux) over the host's count.
    if hasattr(os, "sched_getaffinity"):
        available = len(os.sched_getaffinity(0))
    else:
        available = os.cpu_count() or 1
    return max(1, min(MAX_INFERENCE_THREADS, available))

__all__ = ["OcrEngine", "OcrResult", "RapidOcrEngine", "group_lines", "normalize_text"]

_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class OcrResult:
    text: str = ""
    # Mean recognition score of the detected fragments, 0..1 (0 when nothing was read).
    confidence: float = 0.0
    lines: list[str] = field(default_factory=list)


class OcrEngine(Protocol):
    async def read(self, image: bytes) -> OcrResult: ...


def normalize_text(text: str) -> str:
    """Comparison key for change detection: whitespace collapsed, case folded."""
    return _WHITESPACE_RE.sub(" ", text).strip().casefold()


def group_lines(fragments: list[tuple[str, float, float, float]]) -> list[str]:
    """Join detected fragments into reading-order lines.

    Each fragment is ``(text, x_left, y_center, height)``. The detector returns one
    box per word or phrase; fragments whose vertical centers are within half a box
    height of the line's first fragment belong to the same line.
    """
    lines: list[tuple[float, float, list[tuple[float, str]]]] = []  # (y_center, height, [(x, text)])
    for text, x_left, y_center, height in sorted(fragments, key=lambda item: (item[2], item[1])):
        if not text.strip():
            continue
        for index, (line_y, line_height, words) in enumerate(lines):
            if abs(y_center - line_y) <= max(line_height, height) / 2:
                words.append((x_left, text.strip()))
                lines[index] = (line_y, max(line_height, height), words)
                break
        else:
            lines.append((y_center, height, [(x_left, text.strip())]))
    return [" ".join(text for _x, text in sorted(words, key=lambda word: word[0])) for _y, _h, words in lines]


def _fragments(output: Any) -> tuple[list[tuple[str, float, float, float]], list[float]]:
    texts = getattr(output, "txts", None)
    if not texts:
        return [], []
    scores = list(getattr(output, "scores", None) or [])
    boxes = getattr(output, "boxes", None)
    fragments: list[tuple[str, float, float, float]] = []
    for index, text in enumerate(texts):
        x_left, y_center, height = 0.0, float(index), 0.5
        if boxes is not None and index < len(boxes):
            points = [(float(point[0]), float(point[1])) for point in boxes[index]]
            ys = [point[1] for point in points]
            x_left = min(point[0] for point in points)
            y_center = (min(ys) + max(ys)) / 2
            height = max(ys) - min(ys)
        fragments.append((str(text), x_left, y_center, height))
    return fragments, [float(score) for score in scores]


class RapidOcrEngine:
    def __init__(self) -> None:
        self._engine: Any = None
        # The ONNX sessions are shared; one frame at a time keeps CPU use bounded.
        self._lock = threading.Lock()

    def _read_sync(self, image: bytes) -> OcrResult:
        with self._lock:
            if self._engine is None:
                try:
                    from rapidocr import RapidOCR
                except ImportError as exc:
                    raise ToolFailure("The OCR engine (rapidocr) is not installed on the backend host") from exc
                # RapidOCR logs every model load at INFO and every empty detection at
                # WARNING (a blank region is normal here).
                # By default RapidOCR upscales every image until its short side
                # is 736 px, which turns a 166x54 crop into 2263x736: about 0.7 s
                # and 680 MB peak on one core, against 50 ms with a 160 px floor.
                self._engine = RapidOCR(
                    params={
                        "Global.log_level": "error",
                        "Det.limit_type": "min",
                        "Det.limit_side_len": DETECTION_MIN_SIDE,
                        # onnxruntime defaults to one spinning thread per host
                        # core, which thrashes when the process may use fewer
                        # (CPU-limited container, small VM).
                        "EngineConfig.onnxruntime.intra_op_num_threads": _inference_threads(),
                        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                    }
                )
                logger.info("RapidOCR engine loaded")
            output = self._engine(image)
        fragments, scores = _fragments(output)
        lines = group_lines(fragments)
        confidence = sum(scores) / len(scores) if scores else 0.0
        return OcrResult(text="\n".join(lines), confidence=round(confidence, 4), lines=lines)

    async def read(self, image: bytes) -> OcrResult:
        return await asyncio.to_thread(self._read_sync, image)
