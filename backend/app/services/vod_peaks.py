"""Pure chat-peak math for VOD analysis: bucket sizing, peak detection, heuristic labels.

No I/O here. ``app.services.vod_analysis`` feeds these functions the per-bucket message
counts it reads back from ClickHouse and re-exports the public names.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from app.models.chat import TopItem

BUCKET_CHOICES: tuple[int, ...] = (5, 10, 15, 30, 60, 120, 300)

# Scales a median absolute deviation to a standard deviation (normal distribution).
MAD_TO_SIGMA = 1.4826
# A peak's extent grows on each side while activity stays above this share of the
# way from the baseline up to the peak, for at most MAX_EXTENT_SECONDS per side.
EXTENT_LEVEL = 0.35
MAX_EXTENT_SECONDS = 120

STOPWORDS: frozenset[str] = frozenset(
    {
        # Chat filler.
        "lol", "lmao", "lmfao", "rofl", "omg", "bro", "bruh", "haha", "hahaha", "xd", "wtf", "yeah",
        "yes", "yep", "nah", "nope", "ok", "okay", "guys", "chat", "just", "like", "really", "gonna",
        "wanna", "dont", "cant", "wont", "didnt", "doesnt", "isnt", "thats", "whats", "its", "im",
        "ive", "youre", "hes", "shes", "theyre", "got", "get", "going", "one", "now", "yo", "hey",
        # Common English stopwords.
        "the", "and", "for", "are", "but", "not", "you", "your", "yours", "all", "any", "can", "had",
        "her", "was", "our", "out", "has", "have", "him", "his", "how", "man", "new", "old", "see",
        "two", "way", "who", "did", "let", "put", "say", "she", "too", "use", "that", "this", "with",
        "from", "they", "them", "then", "than", "there", "their", "what", "when", "where", "which",
        "will", "would", "could", "should", "been", "being", "were", "into", "onto", "over", "about",
        "after", "again", "also", "because", "before", "both", "each", "here", "more", "most", "much",
        "only", "other", "some", "such", "very", "why", "off", "own", "same", "these", "those",
        "through", "under", "until", "while", "does", "doing", "himself", "herself", "itself",
        "myself", "ourselves", "themselves", "whom", "whose", "don", "still", "even", "well",
        "back", "know", "think", "make", "made", "want", "need",
    }
)


def choose_bucket_seconds(duration_seconds: int, max_buckets: int) -> int:
    """Smallest standard bucket size that keeps the bucket count within ``max_buckets``."""
    duration = max(int(duration_seconds), 0)
    limit = max(int(max_buckets), 1)
    for choice in BUCKET_CHOICES:
        if math.ceil(duration / choice) <= limit:
            return choice
    return BUCKET_CHOICES[-1]


# ---------------------------------------------------------------------------
# Peak detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PeakCandidate:
    index: int
    start_index: int
    end_index: int  # exclusive
    peak_count: int
    baseline: float
    score: float


def moving_average(values: Sequence[float], window: int = 3) -> list[float]:
    """Centered moving average, truncated at the edges."""
    half = window // 2
    n = len(values)
    out: list[float] = []
    for i in range(n):
        chunk = values[max(0, i - half) : min(n, i + half + 1)]
        out.append(sum(chunk) / len(chunk))
    return out


# The rolling statistics re-sort their window at every step (O(n * window log window)).
# That is fine here: n is capped by the VOD bucket limit (a few thousand).
def rolling_median(values: Sequence[float], window: int) -> list[float]:
    half = window // 2
    n = len(values)
    return [statistics.median(values[max(0, i - half) : min(n, i + half + 1)]) for i in range(n)]


def rolling_mad(values: Sequence[float], medians: Sequence[float], window: int) -> list[float]:
    """Median absolute deviation around the rolling median, same window."""
    half = window // 2
    n = len(values)
    out: list[float] = []
    for i in range(n):
        center = medians[i]
        chunk = values[max(0, i - half) : min(n, i + half + 1)]
        out.append(statistics.median(abs(value - center) for value in chunk))
    return out


def _robust_z_scores(smoothed: Sequence[float], base: Sequence[float], mad: Sequence[float]) -> list[float]:
    """Distance above the rolling median in units of a robust sigma.

    Sigma is the largest of the MAD estimate, the Poisson noise of the baseline
    (sqrt) and 1, so quiet or perfectly flat stretches do not produce huge scores.
    """
    scores: list[float] = []
    for value, center, deviation in zip(smoothed, base, mad):
        sigma = max(MAD_TO_SIGMA * deviation, math.sqrt(max(center, 0.0)), 1.0)
        scores.append((value - center) / sigma)
    return scores


def _local_maxima(
    smoothed: Sequence[float], base: Sequence[float], z: Sequence[float], min_score: float
) -> list[int]:
    """Buckets that score high enough, clear the baseline and top both neighbours."""
    n = len(smoothed)
    maxima: list[int] = []
    for i in range(n):
        if z[i] < min_score or smoothed[i] < max(3.0, 1.5 * base[i]):
            continue
        # ">=" on the left and ">" on the right picks the last bucket of a plateau once.
        left_ok = i == 0 or smoothed[i] >= smoothed[i - 1]
        right_ok = i == n - 1 or smoothed[i] > smoothed[i + 1]
        if left_ok and right_ok:
            maxima.append(i)
    return maxima


def _strongest_spaced(candidates: Sequence[int], z: Sequence[float], *, gap: int, max_peaks: int) -> list[int]:
    """Up to ``max_peaks`` candidates, best score first, each at least ``gap`` buckets apart.

    Returned sorted by bucket index.
    """
    accepted: list[int] = []
    for i in sorted(candidates, key=lambda idx: (-z[idx], idx)):
        if all(abs(i - other) >= gap for other in accepted):
            accepted.append(i)
            if len(accepted) >= max_peaks:
                break
    accepted.sort()
    return accepted


def _peak_extent(
    i: int,
    smoothed: Sequence[float],
    base: Sequence[float],
    accepted: set[int],
    max_extent: int,
) -> tuple[int, int]:
    """Bucket range ``[start, end)`` around accepted peak ``i``."""
    n = len(smoothed)
    level = base[i] + EXTENT_LEVEL * (smoothed[i] - base[i])
    # Always include the 3-bucket smoothing footprint i-1..i+1: at coarse buckets
    # max_extent can be 0, and the smoothed maximum can sit one bucket off the raw
    # burst. Accepted peaks are >= 2 apart, so the footprint never contains another.
    start = max(i - 1, 0)
    while i - start < max_extent and start - 1 >= 0 and start - 1 not in accepted and smoothed[start - 1] >= level:
        start -= 1
    end = min(i + 2, n)
    # Stop before the next peak's footprint (end + 1 accepted) too, so the caller's clamp
    # to the previous extent cannot strip the next peak of the bucket its raw burst may
    # sit in.
    while (
        end - 1 - i < max_extent
        and end < n
        and end not in accepted
        and end + 1 not in accepted
        and smoothed[end] >= level
    ):
        end += 1
    return start, end


def detect_peaks(
    counts: Sequence[int],
    bucket_seconds: int,
    *,
    max_peaks: int = 12,
    min_score: float = 3.0,
    min_gap_seconds: int = 90,
    baseline_window_seconds: int = 600,
) -> list[PeakCandidate]:
    """Find chat-activity peaks with a robust rolling z-score.

    Steps: smooth the counts (3-point moving average), score each bucket against a
    rolling median/MAD baseline, keep the local maxima that score at least
    ``min_score``, take the strongest ones that are ``min_gap_seconds`` apart, then
    grow each into an extent.

    Returns candidates sorted by bucket index. ``index`` is the raw-count maximum
    inside the detected extent (the smoothed maximum can sit one bucket off on
    plateaus produced by the 3-point moving average).
    """
    n = len(counts)
    if n < 5 or max(counts) <= 0 or max_peaks <= 0:
        return []
    b = max(int(bucket_seconds), 1)

    smoothed = moving_average([float(value) for value in counts], 3)
    # "| 1" makes the window odd, so it is centered on its bucket.
    window = max(15, round(baseline_window_seconds / b)) | 1
    base = rolling_median(smoothed, window)
    z = _robust_z_scores(smoothed, base, rolling_mad(smoothed, base, window))

    accepted = _strongest_spaced(
        _local_maxima(smoothed, base, z, min_score),
        z,
        gap=max(2, round(min_gap_seconds / b)),
        max_peaks=max_peaks,
    )
    accepted_set = set(accepted)

    max_extent = round(MAX_EXTENT_SECONDS / b)
    results: list[PeakCandidate] = []
    previous_end = 0
    for i in accepted:
        start, end = _peak_extent(i, smoothed, base, accepted_set, max_extent)
        start = max(start, previous_end)
        previous_end = end
        # Candidate moves to the raw-count argmax of its extent (which contains the
        # footprint), so peak_seconds points at the actual burst.
        window_counts = counts[start:end]
        peak_count = max(window_counts)
        index = start + list(window_counts).index(peak_count)
        results.append(
            PeakCandidate(
                index=index,
                start_index=start,
                end_index=end,
                peak_count=int(peak_count),
                baseline=float(base[i]),
                score=float(z[i]),
            )
        )
    return results


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


def _format_rate(messages_per_second: float) -> str:
    if messages_per_second < 10:
        return f"{messages_per_second:.1f} msg/s"
    return f"{round(messages_per_second)} msg/s"


def _is_number(value: str) -> bool:
    try:
        float(value)
    except ValueError:
        return False
    return True


def build_peak_label(
    top_emotes: Sequence[TopItem],
    top_tokens: Sequence[TopItem],
    messages_per_second: float,
    *,
    max_terms: int = 2,
) -> str:
    """Heuristic label such as ``"KEKW · LUL · 42 msg/s"``.

    Emotes used at least twice come first; remaining slots go to the top words that
    are not numbers, stopwords, or emote names.
    """
    terms: list[str] = []
    seen: set[str] = set()
    for item in top_emotes:
        if len(terms) >= max_terms:
            break
        value = item.value.strip()
        if item.count >= 2 and value and value.lower() not in seen:
            terms.append(value)
            seen.add(value.lower())
    emote_names = {item.value.strip().lower() for item in top_emotes}
    for item in top_tokens:
        if len(terms) >= max_terms:
            break
        value = item.value.strip()
        lowered = value.lower()
        if len(value) < 3 or lowered.isnumeric() or _is_number(lowered):
            continue
        if lowered in STOPWORDS or lowered in emote_names or lowered in seen:
            continue
        terms.append(value)
        seen.add(lowered)
    return " · ".join([*terms, _format_rate(messages_per_second)])


def format_offset(seconds: int) -> str:
    seconds = max(int(seconds), 0)
    return f"{seconds // 3600}:{(seconds % 3600) // 60:02d}:{seconds % 60:02d}"
