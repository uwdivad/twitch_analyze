from datetime import UTC, datetime, timedelta

from app.models.ocr_capture import OcrCaptureSample
from app.services.ocr_names import (
    NameTracker,
    alike,
    analyze,
    is_streamer,
    longest_digit_run,
    names_in,
    recurring_lines,
    streamer_pairs,
)

START = datetime(2026, 12, 24, 19, 0, tzinfo=UTC)


def _samples(rows: list[list[str]]) -> list[OcrCaptureSample]:
    return [
        OcrCaptureSample(n=index + 1, at=START + timedelta(seconds=index), lines=lines)
        for index, lines in enumerate(rows)
    ]


def test_longest_digit_run_ignores_spaces_inside_the_number() -> None:
    assert longest_digit_run(["16320755 13642862816058", "v1.2"]) == "1632075513642862816058"
    assert longest_digit_run(["no digits"]) == ""
    assert longest_digit_run([]) == ""


def test_names_in_reads_tags_and_drops_short_or_numeric_tokens() -> None:
    assert names_in("[RMCY]H-Art Metaphor") == [("[RMCY]", "H-Art"), ("", "Metaphor")]
    # Untagged names need four characters; any name needs three letters.
    assert names_in("abc 116m 2500 [L]Bob") == [("[L]", "Bob")]
    assert names_in("Metaphor lowkeyy_md.") == [("", "Metaphor"), ("", "lowkeyy_md")]


def test_alike_and_is_streamer_tolerate_misreads() -> None:
    assert alike("rwvon_", "rwvnn_")
    # One wrong character in five is below the bar: short names must match more closely.
    assert not alike("rwvon", "rwvnn")
    assert not alike("rwvon", "pavar")
    assert not alike("abc", "abcdefgh")
    assert is_streamer("Metapnor", "metaphor")
    assert is_streamer("letaphor", "metaphor")
    assert is_streamer("MetaphorRwVon", "metaphor")  # glued: holds the whole name
    assert not is_streamer("RwVon", "metaphor")
    assert not is_streamer("anything", "")


def test_streamer_pairs_gives_the_other_names_and_their_side() -> None:
    assert streamer_pairs("Metaphor RwVon_", "metaphor") == [("RwVon_", "streamer first")]
    assert streamer_pairs("[L]Robert Metaphor", "metaphor") == [("Robert", "name first")]
    # The tag is stripped even when OCR lost its opening bracket.
    assert streamer_pairs("Metaphor Gen.G]adrian", "metaphor") == [("adrian", "streamer first")]
    # A name glued to the streamer's.
    assert streamer_pairs("MetaphorSurfAnimal", "metaphor") == [("SurfAnimal", "streamer first")]
    # No streamer on the line, or too many names for a feed line.
    assert streamer_pairs("Batman killed Robin", "metaphor") == []
    assert streamer_pairs("Metaphor alpha bravo charlie", "metaphor") == []


def test_tracker_hands_a_name_out_once_with_its_most_read_spelling() -> None:
    tracker = NameTracker(streamer="metaphor", mode="same_line", min_samples=2)
    assert tracker.feed(1, ["Metaphor RwVon_"]) == []
    ready = tracker.feed(2, ["Metaphor RwVon_", "Enemy Wiped"])
    assert [(entry.name, entry.order, entry.line) for entry in ready] == [
        ("RwVon_", "streamer first", "Metaphor RwVon_")
    ]
    # A misread of the same name joins the entry and is not handed out again.
    assert tracker.feed(3, ["Metaphor RwVnn_"]) == []
    assert tracker.started == 1
    assert tracker.names[0].spellings == {"RwVon_": 2, "RwVnn_": 1}


def test_tracker_modes_game_words_and_cap() -> None:
    off = NameTracker(streamer="metaphor", mode="off", min_samples=1)
    assert off.feed(1, ["Metaphor RwVon_"]) == []

    everything = NameTracker(streamer="metaphor", mode="all", min_samples=1)
    ready = everything.feed(1, ["Batman Bounty", "Metaphor"])
    # Game words are not worth a lookup, and the streamer is never looked up.
    assert [entry.name for entry in ready] == ["Batman"]

    capped = NameTracker(streamer="metaphor", mode="all", min_samples=1, max_names=1)
    assert [entry.name for entry in capped.feed(1, ["Batman Robin"])] == ["Batman"]
    assert capped.feed(2, ["Robin Joker"]) == []


def test_analyze_groups_lines_names_and_streamer_pairs() -> None:
    rows: list[list[str]] = []
    rows += [["Metaphor [RMCY]H-Art", "SQUADMATE"]] * 3
    rows += [["Metaphor [RMCY]H-Art.", "SQUADMATE"]]  # near-identical read of the same line
    rows += [["SQUADMATE"]] * 8
    rows += [["Dongy Metaphor", "SQUADMATE"]] * 3
    rows += [["once only"]]
    analysis = analyze(_samples(rows), "metaphor", START)

    assert analysis.sample_count == 16
    assert analysis.streamer_spellings == ["Metaphor"]

    by_name = {name.name: name for name in analysis.names}
    assert by_name["H-Art"].tag == "[RMCY]"
    assert by_name["H-Art"].samples == 4
    assert by_name["H-Art"].kind == "feed"
    assert by_name["SQUADMATE"].kind == "on screen"
    assert by_name["Dongy"].samples == 3
    # Tagged names first.
    assert analysis.names[0].name == "H-Art"
    assert "once" not in by_name and "only" not in by_name

    lines = {line.text: line.samples for line in analysis.lines}
    assert lines == {"Metaphor [RMCY]H-Art": 4, "Dongy Metaphor": 3}  # the always-on line is hidden

    same_line = {row.name: row for row in analysis.same_line}
    assert same_line["H-Art"].order == "streamer first"
    assert same_line["H-Art"].line == "Metaphor [RMCY]H-Art"
    assert same_line["Dongy"].order == "name first"
    assert "SQUADMATE" not in same_line


def test_analyze_folds_damaged_copies_into_a_dominant_name() -> None:
    rows = [["Flxnked"]] * 10 + [["1xnked"]] * 2 + [["filler"]] * 40
    analysis = analyze(_samples(rows), "metaphor", START)
    flxnked = next(name for name in analysis.names if name.name == "Flxnked")
    assert flxnked.samples == 12
    assert "1xnked" in flxnked.spellings


def test_recurring_lines_orders_by_count_and_respects_the_limit() -> None:
    rows = [["Metaphor RwVon_", "abc"]] * 5 + [["Enemy Wiped"]] * 3 + [["seen twice"]] * 2
    samples = _samples(rows)
    assert recurring_lines(samples, 2000) == ["Metaphor RwVon_", "Enemy Wiped"]
    assert recurring_lines(samples, 20) == ["Metaphor RwVon_"]
    assert recurring_lines([], 2000) == []
