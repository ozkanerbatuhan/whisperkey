"""Exercise tray tooltip updates without loading GUI or Windows dependencies."""

import importlib.util
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


class FakeIcon:
    def __init__(self):
        self._title = "old state"

    @property
    def title(self):
        return self._title

    @title.setter
    def title(self, value):
        # NOTIFYICONDATAW.szTip has 128 UTF-16 units, including the terminator.
        if len(value.encode("utf-16-le")) // 2 > 127:
            raise ValueError("tooltip too long")
        self._title = value


@pytest.fixture
def tray(monkeypatch):
    monkeypatch.setitem(sys.modules, "PIL", Mock())
    monkeypatch.setitem(sys.modules, "pystray", Mock())
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/ui/tray.py"
    spec = importlib.util.spec_from_file_location("whisperkey.ui._test_tray", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    instance = module.Tray.__new__(module.Tray)
    instance._icon = FakeIcon()
    return instance


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ready", "whisperkey - ready"),
        ("first\r\nsecond\nthird\rfourth", "whisperkey - first second third fourth"),
        ("x" * 114, "whisperkey - " + "x" * 114),
        ("x" * 115, "whisperkey - " + "x" * 113 + "\u2026"),
        ("transcription failed: " + "x" * 300,
         "whisperkey - transcription failed: " + "x" * 91 + "\u2026"),
        ("\U0001f600" * 57, "whisperkey - " + "\U0001f600" * 57),
        ("\U0001f600" * 58, "whisperkey - " + "\U0001f600" * 56 + "\u2026"),
    ],
)
def test_set_tooltip_updates_the_icon(tray, text, expected):
    tray.set_tooltip(text)
    assert tray._icon.title == expected
