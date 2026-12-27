import sys
import types
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _load_tray(monkeypatch):
    pil = types.ModuleType("PIL")
    image = types.ModuleType("PIL.Image")
    image.new = lambda *a, **k: object()
    draw = types.ModuleType("PIL.ImageDraw")
    draw.Draw = lambda *a, **k: SimpleNamespace(rounded_rectangle=lambda *a, **k: None)
    pil.Image = image
    pil.ImageDraw = draw

    pystray = types.ModuleType("pystray")

    class FakeMenu:
        SEPARATOR = object()

        def __init__(self, *items):
            self.items = items

    class FakeMenuItem:
        def __init__(self, text, action=None, **kw):
            self.text = text
            self.action = action
            self.checked = kw.get("checked")
            self.radio = kw.get("radio", False)

    class FakeIcon:
        def __init__(self, *a, menu=None, **kw):
            self.menu = menu

    pystray.Icon = FakeIcon
    pystray.Menu = FakeMenu
    pystray.MenuItem = FakeMenuItem

    monkeypatch.setitem(sys.modules, "PIL", pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", image)
    monkeypatch.setitem(sys.modules, "PIL.ImageDraw", draw)
    monkeypatch.setitem(sys.modules, "pystray", pystray)
    sys.modules.pop("whisperkey.ui.tray", None)

    from whisperkey.ui.tray import Tray

    return Tray


def test_tray_language_menu_includes_and_checks_current_language(monkeypatch):
    Tray = _load_tray(monkeypatch)
    app = SimpleNamespace(cfg=SimpleNamespace(language="tr"))
    tray = Tray(app)

    items = list(tray._language_items())
    checked = [it.text for it in items if it.checked(it)]
    assert checked == ["Turkish"]

    # Language outside the 16-entry short list appears and is checked.
    app.cfg.language = "uk"
    items = list(tray._language_items())
    checked = [it.text for it in items if it.checked(it)]
    assert checked == ["UK"]
    assert len(items) == 17

    # Switching back in Settings updates the menu dynamically without restart.
    app.cfg.language = "vi"
    items = list(tray._language_items())
    assert [it.text for it in items if it.checked(it)] == ["VI"]
    app.cfg.language = "en"
    items = list(tray._language_items())
    assert [it.text for it in items if it.checked(it)] == ["English"]
    assert len(items) == 16
