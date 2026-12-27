"""Exercise tray tooltip updates without loading GUI or Windows dependencies."""

import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.history import History  # noqa: E402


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


def test_recent_submenu_copies_the_chosen_transcript(monkeypatch):
    # pystray only accepts the icon and the item. A default argument counts
    # as a third parameter and the menu would fail to build.
    class MenuItem:
        def __init__(self, text, action, **_kwargs):
            self.text = text
            self.action = action
            if action is not None and hasattr(action, "__code__"):
                assert action.__code__.co_argcount <= 2

        def activate(self):
            self.action(None, self)

    class Menu:
        SEPARATOR = MenuItem("-", None)

        def __init__(self, *items):
            self._items = items

    monkeypatch.setitem(sys.modules, "PIL", Mock())
    monkeypatch.setitem(sys.modules, "pystray", SimpleNamespace(
        Icon=Mock(), Menu=Menu, MenuItem=MenuItem))
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/ui/tray.py"
    spec = importlib.util.spec_from_file_location("whisperkey.ui._test_tray_recent", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    copied = []
    history = History(10)
    history.add("full transcript\nsecond line", datetime(2026, 12, 24, 15, 7))
    history.add("R&D and Q&A", datetime(2026, 12, 24, 15, 8))
    app =SimpleNamespace(
        history=history,
        cfg=SimpleNamespace(history_size=10),
        copy_recent=copied.append,
        clear_history=history.clear,
    )
    instance = module.Tray.__new__(module.Tray)
    instance.app = app
    rows = list(instance._recent_items())

    # Windows drops a single & from a menu label, so the row doubles it.
    assert rows[0].text == "R&&D and Q&&A  15:08"
    assert rows[1].text == "full transcript second line  15:07"
    rows[0].activate()
    rows[1].activate()
    assert copied == ["R&D and Q&A", "full transcript\nsecond line"]
    rows[-1].activate()
    assert history.entries() == ()


@pytest.fixture
def menu_tray(monkeypatch):
    class MenuItem:
        def __init__(self, text, action, **kwargs):
            self.text = text
            self.action = action
            self.kwargs = kwargs
            if action is not None and hasattr(action, "__code__"):
                assert action.__code__.co_argcount <= 2

        def activate(self):
            self.action(None, self)

    class Menu:
        SEPARATOR = MenuItem("-", None)

        def __init__(self, *items):
            self._items = items

        @property
        def items(self):
            if len(self._items) == 1 and callable(self._items[0]):
                return self._items[0]()
            return self._items

    monkeypatch.setitem(sys.modules, "PIL", Mock())
    monkeypatch.setitem(sys.modules, "pystray", SimpleNamespace(
        Icon=Mock(), Menu=Menu, MenuItem=MenuItem))
    path = Path(__file__).resolve().parents[1] / "src/whisperkey/ui/tray.py"
    spec = importlib.util.spec_from_file_location("whisperkey.ui._test_tray_menu", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    return module.Tray.__new__(module.Tray)


def test_language_menu_follows_settings_without_rebuilding_the_tray(menu_tray):
    cfg = SimpleNamespace(language="tr")
    selected = []
    menu_tray.app = SimpleNamespace(cfg=cfg, set_language=selected.append)
    menu = menu_tray._menu()
    languages = next(item.action for item in menu.items if item.text == "Language")

    common = [row.text for row in languages.items]
    for code, label in (("uk", "uk"), ("vi", "vi"), ("tr", "Turkish")):
        cfg.language = code
        rows = list(languages.items)
        checked = [row for row in rows if row.kwargs["checked"](row)]
        assert [row.text for row in checked] == [label]
        assert [row.text for row in rows] == common + ([] if code == "tr" else [code])
        checked[0].activate()
        assert selected[-1] == code


def test_retry_row_is_visible_only_while_a_recording_is_waiting(menu_tray):
    waiting = {"on": False}
    clicks = []
    app = SimpleNamespace(
        cfg=SimpleNamespace(language="en", keep_warm=False, history_size=0),
        history=History(0),
        has_retry=lambda: waiting["on"],
        retry_last=lambda: clicks.append("retry"),
        status_line=lambda: "ready",
    )
    menu_tray.app = app
    row = next(item for item in menu_tray._menu().items if item.text == "Try the last recording again")
    assert row.kwargs["visible"](row) is False
    waiting["on"] = True
    assert row.kwargs["visible"](row) is True
    row.activate()
    assert clicks == ["retry"]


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
