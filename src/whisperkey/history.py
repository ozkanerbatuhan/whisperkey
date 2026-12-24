"""The last few transcripts, kept for the tray.

The list is process memory only: nothing here opens a file. The worker adds
a line while the tray thread reads the menu, so every access takes the lock.
"""

from __future__ import annotations

import threading
from datetime import datetime

# A menu row is one line. The time sits after this preview.
_PREVIEW = 40


class Entry:
    def __init__(self, text: str, when: datetime):
        self.text = text
        self.when = when

    def menu_text(self, width: int = _PREVIEW) -> str:
        # Newlines would split a tray row. The click still copies `text` whole.
        flat = " ".join(self.text.split())
        if len(flat) > width:
            flat = flat[: width - 1] + "…"
        return f"{flat}  {self.when.strftime('%H:%M')}"


class History:
    def __init__(self, limit: int = 10):
        self._limit = limit
        self._items: list[Entry] = []
        self._lock = threading.Lock()

    def add(self, text: str, when: datetime | None = None) -> None:
        # A blank dictation is not a transcript. Edge space alone does not
        # make the same words a second entry.
        if not text or not text.strip():
            return
        with self._lock:
            if self._limit <= 0:
                return
            if self._items and self._items[0].text.strip() == text.strip():
                return
            self._items.insert(0, Entry(text, when or datetime.now()))
            del self._items[self._limit :]

    def entries(self) -> tuple[Entry, ...]:
        with self._lock:
            return tuple(self._items)

    def set_limit(self, limit: int) -> None:
        # 0 is the off switch. Drop what no longer fits; do not invent rows.
        if limit < 0:
            limit = 0
        with self._lock:
            self._limit = limit
            if limit == 0:
                self._items.clear()
            elif len(self._items) > limit:
                del self._items[limit:]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
