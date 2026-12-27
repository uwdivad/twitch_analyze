"""Player names in OCR'd feed text: what counts as a name, and what a capture adds up to.

Pure functions (no I/O) used by the feed capture (``app/services/ocr_capture.py``):

- ``names_in`` / ``streamer_pairs``: name-like tokens in one OCR line, and the names
  that share a line with the streamer's own name (a kill-feed line such as
  ``metaphor dongy``).
- ``NameTracker``: fed every sample while a capture runs; says which names have now
  been read often enough to look up.
- ``analyze``: the after-the-fact view of a whole capture: distinct lines over time,
  candidate names, and names on the streamer's line.

OCR misreads a character now and then, so names and lines are compared by similarity
(``difflib.SequenceMatcher``), never by equality.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher

from app.models.ocr_capture import (
    CaptureLine,
    CaptureName,
    OcrCaptureAnalysis,
    OcrCaptureSample,
    SameLineName,
)

__all__ = [
    "IGNORE_WORDS",
    "NameTracker",
    "TrackedName",
    "alike",
    "analyze",
    "is_streamer",
    "longest_digit_run",
    "names_in",
    "recurring_lines",
    "streamer_pairs",
]

# How alike two reads must be to count as the same name.
NAME_SIMILARITY = 0.82
# Skip lines with more names than this: a feed line is short, chat and adverts are not.
MAX_LINE_NAMES = 3

# Lines over time
LINE_SIMILARITY = 0.8  # how alike two reads must be to count as the same line
LINE_GAP_SECONDS = 30  # a line unseen for this long is treated as a new occurrence
LINE_MIN_SAMPLES = 2  # ignore lines read only once (usually noise)
LINE_MAX_SHARE = 0.3  # hide lines present in more than this share of all samples

# Parsed names
MIN_NAME_SAMPLES = 3  # a name must be read in at least this many samples
LOOSE_SIMILARITY = 0.7  # looser match used only against a name read DOMINANCE times more often
DOMINANCE = 5
ALWAYS_ON_SHARE = 0.3  # names in more than this share of samples are "on screen" (squad list)
MIN_LINE_SAMPLES = 2  # a streamer-line pairing must be read in at least this many samples

# Words the game prints that are usually not player names. They are never dropped from
# the analysis (a player can be called "Danger" or "Bounty" too), only marked and
# sorted last; lookups made while a capture runs skip them.
IGNORE_WORDS = frozenset(
    {
        "squad", "wiped", "sent", "gulag", "killed", "enemy", "danger", "auto", "toggle", "toggl", "mute", "close",
        "report", "player", "loading", "previous", "play", "redeploy", "voice", "lobby", "totals", "total", "warzone",
        "hold", "flash", "grenade", "bolt", "action", "request", "requesting", "ammo", "armor", "plate", "plates",
        "cash", "contract", "bounty", "loadout", "buy", "station", "down", "downed", "revive", "reviving", "team",
        "eliminated", "elimination", "kills", "kill", "assist", "victory", "match", "circle", "closing", "gas",
        "details", "private", "hide", "summary", "season", "redeployment", "deploy", "cursor", "move", "zoom",
        "drone", "intercept", "reward", "dismiss", "spectating", "thanks", "prestige", "source", "active", "counter",
        "the", "and", "you", "your", "for", "with", "from", "has", "have", "was", "are", "press", "open", "left",
    }
)  # fmt: skip

# A name is an optional [clan] tag followed by 3-25 handle characters, not glued to more of the same.
_NAME = re.compile(r"(?<![\w.\-])(\[[^\[\]]{1,8}\])?\s?([A-Za-z0-9_][\w.\-]{2,24})(?![\w.\-])", re.ASCII)
# A clan tag in front of a name, also when OCR lost its opening bracket ("Gen.G]adrian").
_TAG = re.compile(r"\[?[^\s\[\]]{1,8}\](?=\w)")
_DIGITS = re.compile(r"\d+")


def longest_digit_run(lines: list[str]) -> str:
    """The longest run of digits in the text, ignoring spaces OCR put inside it."""
    return max(_DIGITS.findall("".join(lines).replace(" ", "")), key=len, default="")


def names_in(line: str) -> list[tuple[str, str]]:
    """``(tag, name)`` for every name-like token in one OCR line."""
    found: list[tuple[str, str]] = []
    for tag, name in _NAME.findall(line):
        name = name.strip(".-")
        if sum(ch.isalpha() for ch in name) < 3:
            continue
        if not tag and len(name) < 4:
            continue
        found.append((tag or "", name))
    return found


def alike(a: str, b: str, threshold: float = NAME_SIMILARITY) -> bool:
    if abs(len(a) - len(b)) > 3:
        return False
    matcher = SequenceMatcher(None, a, b)
    return matcher.quick_ratio() >= threshold and matcher.ratio() >= threshold


def is_streamer(name: str, streamer: str) -> bool:
    """Is this read the streamer's own name, allowing for misreads and glued-on text."""
    a, b = name.lower(), streamer.lower()
    if not b:
        return False
    longest = SequenceMatcher(None, a, b).find_longest_match(0, len(a), 0, len(b)).size
    return alike(a, b) or longest >= max(4, 0.8 * len(b))


def _glued_after_streamer(name: str, streamer: str) -> str:
    """What follows the streamer's name inside one token ("adriansurfanimal" -> "surfanimal"), else ""."""
    a, b = name.lower(), streamer.lower()
    match = SequenceMatcher(None, a, b).find_longest_match(0, len(a), 0, len(b))
    rest = name[match.a + match.size :].strip("._-")
    return rest if len(rest) >= 4 and sum(ch.isalpha() for ch in rest) >= 3 else ""


def streamer_pairs(line: str, streamer: str) -> list[tuple[str, str]]:
    """``(name, order)`` for every other name on a feed line that also holds the streamer's name.

    ``order`` is ``"name first"`` or ``"streamer first"``. In a kill feed the killer is
    on the left, so it hints at who killed whom.
    """
    tokens = [name for _tag, name in names_in(_TAG.sub(" ", line))]
    at = next((index for index, name in enumerate(tokens) if is_streamer(name, streamer)), None)
    if at is None or len(tokens) > MAX_LINE_NAMES:
        return []
    others = [
        (name, "name first" if index < at else "streamer first")
        for index, name in enumerate(tokens)
        if index != at and not is_streamer(name, streamer)
    ]
    glued = _glued_after_streamer(tokens[at], streamer)
    if glued and not is_streamer(glued, streamer):
        others.append((glued, "streamer first"))
    return others


# ---------------------------------------------------------------------------
# While a capture runs
# ---------------------------------------------------------------------------


@dataclass
class TrackedName:
    spellings: Counter[str] = field(default_factory=Counter)
    samples: set[int] = field(default_factory=set)
    order: str = ""
    line: str = ""
    # Set once the name has been handed out for lookup: the most-read spelling then.
    name: str = ""


class NameTracker:
    """Collects names sample by sample; hands each one out once, when read often enough."""

    def __init__(
        self,
        *,
        streamer: str,
        mode: str = "same_line",
        min_samples: int = 2,
        max_names: int = 100,
        skip_game_words: bool = True,
    ) -> None:
        self._streamer = streamer
        self._mode = mode
        self._min_samples = max(1, min_samples)
        self._max_names = max_names
        self._skip_game_words = skip_game_words
        self.names: list[TrackedName] = []

    @property
    def started(self) -> int:
        return sum(1 for entry in self.names if entry.name)

    def feed(self, sample_number: int, lines: list[str]) -> list[TrackedName]:
        """Names that this sample made ready for lookup."""
        if self._mode == "off":
            return []
        ready: list[TrackedName] = []
        for line in lines:
            if self._mode == "all":
                found = [(name, "") for _tag, name in names_in(line) if not is_streamer(name, self._streamer)]
            else:
                found = streamer_pairs(line, self._streamer)
            for name, order in found:
                if self._skip_game_words and name.lower() in IGNORE_WORDS:
                    continue
                entry = next(
                    (
                        known
                        for known in self.names
                        if any(alike(name.lower(), spelling.lower()) for spelling in known.spellings)
                    ),
                    None,
                )
                if entry is None:
                    entry = TrackedName(order=order, line=line)
                    self.names.append(entry)
                entry.spellings[name] += 1
                entry.samples.add(sample_number)
                if not entry.name and len(entry.samples) >= self._min_samples and self.started < self._max_names:
                    entry.name = entry.spellings.most_common(1)[0][0]
                    ready.append(entry)
        return ready


# ---------------------------------------------------------------------------
# After (or during) a capture: the whole-capture view
# ---------------------------------------------------------------------------


def _line_tracks(samples: list[OcrCaptureSample]) -> list[CaptureLine]:
    tracks: list[dict] = []
    for sample in samples:
        for text in sample.lines:
            if len(text.strip()) < 4:
                continue
            lowered = text.lower()
            track = next(
                (
                    candidate
                    for candidate in reversed(tracks)
                    if (sample.at - candidate["last"]).total_seconds() <= LINE_GAP_SECONDS
                    and SequenceMatcher(None, lowered, candidate["text"].lower()).ratio() >= LINE_SIMILARITY
                ),
                None,
            )
            if track is None:
                track = {"first": sample.at, "last": sample.at, "variants": Counter(), "samples": set(), "text": text}
                tracks.append(track)
            track["last"] = sample.at
            track["variants"][text] += 1
            track["samples"].add(sample.n)
            track["text"] = track["variants"].most_common(1)[0][0]
    ceiling = LINE_MAX_SHARE * max(1, len(samples))
    shown = [track for track in tracks if LINE_MIN_SAMPLES <= len(track["samples"]) <= ceiling]
    return [
        CaptureLine(text=track["text"], first_seen=track["first"], samples=len(track["samples"]))
        for track in sorted(shown, key=lambda track: track["first"])
    ]


def _damaged_copy(name: str, of: str) -> bool:
    """A looser match ("1xnked" -> "Flxnked"), or ``of`` with something stuck to it."""
    a, b = name.lower(), of.lower()
    if len(b) >= 5 and b in a:
        return True
    return abs(len(a) - len(b)) <= 3 and SequenceMatcher(None, a, b).ratio() >= LOOSE_SIMILARITY


def _name_groups(samples: list[OcrCaptureSample]) -> list[dict]:
    # Every spelling that was read, the samples it was read in and how often it carried a clan tag.
    spellings: dict[str, dict] = {}
    for sample in samples:
        for line in sample.lines:
            for tag, name in names_in(line):
                entry = spellings.setdefault(name, {"samples": set(), "tags": Counter(), "first": sample.at})
                entry["samples"].add(sample.n)
                if tag:
                    entry["tags"][tag] += 1

    # Merge spellings that are nearly the same; the most-read spelling names the group.
    groups: list[dict] = []
    for name, entry in sorted(spellings.items(), key=lambda item: -len(item[1]["samples"])):
        group = next((known for known in groups if alike(name.lower(), known["name"].lower())), None)
        if group is None:
            group = {"name": name, "samples": set(), "tags": Counter(), "first": entry["first"], "spellings": Counter()}
            groups.append(group)
        group["samples"] |= entry["samples"]
        group["tags"] += entry["tags"]
        group["first"] = min(group["first"], entry["first"])
        group["spellings"][name] = len(entry["samples"])

    # Fold leftovers into a far more frequent name they are a damaged copy of.
    merged: list[dict] = []
    for group in groups:  # already ordered most-read first
        parent = next(
            (
                known
                for known in merged
                if len(known["samples"]) >= DOMINANCE * len(group["samples"])
                and _damaged_copy(group["name"], known["name"])
            ),
            None,
        )
        if parent is None:
            merged.append(group)
            continue
        parent["samples"] |= group["samples"]
        parent["tags"] += group["tags"]
        parent["spellings"] += group["spellings"]
        parent["first"] = min(parent["first"], group["first"])
    return merged


def _same_line(samples: list[OcrCaptureSample], streamer: str, candidates: list[CaptureName]) -> list[SameLineName]:
    paired: dict[str, dict] = {}
    for sample in samples:
        for line in sample.lines:
            for name, order in streamer_pairs(line, streamer):
                entry = paired.setdefault(
                    name, {"samples": set(), "order": Counter(), "first": sample.at, "lines": Counter()}
                )
                entry["samples"].add(sample.n)
                entry["order"][order] += 1
                entry["lines"][line] += 1

    groups: list[dict] = []
    for name, entry in sorted(paired.items(), key=lambda item: -len(item[1]["samples"])):
        group = next((known for known in groups if alike(name.lower(), known["name"].lower())), None)
        if group is None:
            group = {"name": name, "samples": set(), "order": Counter(), "first": entry["first"], "lines": Counter()}
            groups.append(group)
        group["samples"] |= entry["samples"]
        group["order"] += entry["order"]
        group["lines"] += entry["lines"]
        group["first"] = min(group["first"], entry["first"])

    rows: list[SameLineName] = []
    for group in groups:
        if len(group["samples"]) < MIN_LINE_SAMPLES:
            continue
        # Use the parse step's spelling where it knows the name.
        known = next(
            (
                candidate
                for candidate in candidates
                if alike(group["name"].lower(), candidate.name.lower()) or group["name"] in candidate.spellings
            ),
            None,
        )
        name = known.name if known else group["name"]
        rows.append(
            SameLineName(
                name=name,
                samples=len(group["samples"]),
                first_seen=group["first"],
                order=group["order"].most_common(1)[0][0],
                line=group["lines"].most_common(1)[0][0],
                kind=known.kind if known else "feed",
                game_word=name.lower() in IGNORE_WORDS,
            )
        )
    rows.sort(key=lambda row: (row.game_word, -row.samples))
    return rows


def recurring_lines(samples: list[OcrCaptureSample], max_chars: int) -> list[str]:
    """Whole lines that recurred, most-read first, up to ``max_chars``: the text for the agent."""
    counts = Counter(line for sample in samples for line in set(sample.lines) if len(line.strip()) >= 4)
    lines: list[str] = []
    used = 0
    for line, count in counts.most_common():
        if count < MIN_NAME_SAMPLES or used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    return lines


def analyze(samples: list[OcrCaptureSample], streamer: str, computed_at: datetime) -> OcrCaptureAnalysis:
    """Distinct lines, candidate names and streamer-line names of a capture so far."""
    total = max(1, len(samples))
    candidates: list[CaptureName] = []
    streamer_spellings: list[str] = []
    for group in _name_groups(samples):
        if len(group["samples"]) < MIN_NAME_SAMPLES:
            continue
        if is_streamer(group["name"], streamer):
            streamer_spellings.append(group["name"])
            continue
        candidates.append(
            CaptureName(
                name=group["name"],
                tag=group["tags"].most_common(1)[0][0] if group["tags"] else "",
                samples=len(group["samples"]),
                tagged=sum(group["tags"].values()),
                first_seen=group["first"],
                kind="on screen" if len(group["samples"]) > ALWAYS_ON_SHARE * total else "feed",
                game_word=group["name"].lower() in IGNORE_WORDS,
                spellings=[spelling for spelling, _count in group["spellings"].most_common(4)],
            )
        )
    # Names read with a clan tag are the most likely to be players, so they come first;
    # game words go last.
    candidates.sort(key=lambda candidate: (candidate.game_word, candidate.tagged == 0, -candidate.samples))
    return OcrCaptureAnalysis(
        sample_count=len(samples),
        computed_at=computed_at,
        streamer_spellings=streamer_spellings,
        lines=_line_tracks(samples),
        names=candidates,
        same_line=_same_line(samples, streamer, candidates),
    )
