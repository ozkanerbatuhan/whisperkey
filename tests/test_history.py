"""Dictation history stays in memory: newest first, capped, no blank or repeat rows."""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.history import History  # noqa: E402


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 12, 24, hour, minute)


def test_add_is_newest_first_and_drops_the_oldest():
    history = History(limit=2)
    history.add("one", at(9, 0))
    history.add("two", at(9, 1))
    history.add("three", at(9, 2))
    assert [entry.text for entry in history.entries()] == ["three", "two"]


def test_empty_and_the_same_line_twice_are_skipped():
    history = History(limit=10)
    history.add("  ", at(9, 0))
    history.add("", at(9, 1))
    history.add("hello", at(9, 2))
    history.add("  hello  ", at(9, 3))
    history.add("other", at(9, 4))
    history.add("hello", at(9, 5))
    assert [(entry.text, entry.when) for entry in history.entries()] == [
        ("hello", at(9, 5)),
        ("other", at(9, 4)),
        ("hello", at(9, 2)),
    ]


def test_zero_limit_keeps_nothing_and_a_smaller_limit_drops_the_tail():
    history = History(limit=0)
    history.add("gone", at(9, 0))
    assert history.entries() == ()

    history.set_limit(3)
    for n in range(5):
        history.add(f"line {n}", at(10, n))
    history.set_limit(2)
    assert [entry.text for entry in history.entries()] == ["line 4", "line 3"]
    history.set_limit(0)
    assert history.entries() == ()


def test_clear_drops_every_entry():
    history = History(limit=10)
    history.add("kept", at(9, 0))
    history.clear()
    assert history.entries() == ()


def test_menu_text_keeps_about_forty_characters_and_the_time():
    history = History(limit=1)
    history.add("alpha " * 20, at(15, 7))
    label = history.entries()[0].menu_text()
    assert label.endswith("  15:07")
    preview = label[: -len("  15:07")]
    assert len(preview) == 40
    assert preview.endswith("…")


def test_menu_text_collapses_newlines():
    # A tray row is one line; the copied text keeps its breaks.
    history = History(limit=1)
    history.add("first\nsecond", at(8, 5))
    assert history.entries()[0].menu_text() == "first second  08:05"
    assert history.entries()[0].text == "first\nsecond"
