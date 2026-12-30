import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.ui.placement import (  # noqa: E402
    overlay_geometry,
    panel_geometry,
    place_dialog,
    scroll_delta,
    settings_geometry,
)


@pytest.mark.parametrize("area, expected", [
    ((0, 0, 1920, 1040), "360x40+780+910"),
    ((1920, 100, 3200, 780), "360x40+2380+650"),
    ((-1920, 0, 0, 1040), "360x40+-1140+910"),
    ((-640, -1080, 1280, -48), "360x40+140+-178"),
])
def test_overlay_centers_above_work_area_bottom(area, expected):
    assert overlay_geometry(area, 360, 40, 90) == expected


def test_large_overlay_offset_stops_at_work_area_top():
    assert overlay_geometry((0, 48, 1280, 720), 360, 40, 900) == "360x40+460+48"


@pytest.mark.parametrize("area, expected", [
    ((0, 0, 1920, 1080), "1159x730+372+103"),
    ((0, 0, 1024, 600), "1008x561+0+0"),
    ((-1024, 48, 0, 600), "1008x513+-1024+48"),
    # Enough room for just the vertical or horizontal bar.
    ((1280, -720, 2646, 0), "1174x681+1368+-720"),
    ((0, 0, 1024, 980), "1008x745+0+65"),
])
def test_settings_leave_room_for_the_title_bar_and_frame(area, expected):
    assert settings_geometry(area, 1159, 730, border=8, title=31, bars=(15, 15)) == expected


@pytest.mark.parametrize("start, size, expected", [
    (-10, 40, -14), (25, 40, 0), (56, 40, 0), (70, 40, 14),
    (0, 98, -1), (5, 100, 5), (30, 150, 30),
])
def test_scroll_only_as_far_as_needed_to_show_the_focused_field(start, size, expected):
    assert scroll_delta(start, size, visible=100) == expected


@pytest.mark.parametrize("area, pointer, expected", [
    # Bottom taskbar on the right-hand monitor.
    ((1920, 0, 3840, 1040), (3839, 1070), "300x400+3528+628"),
    # Top taskbar on the left-hand monitor.
    ((-1920, 48, 0, 1080), (-1910, 15), "300x400+-1908+60"),
    # Side taskbar, with enough room to open above the pointer.
    ((64, 0, 1920, 1080), (20, 600), "300x400+76+188"),
    # Monitor above the primary, away from both horizontal edges.
    ((0, -1080, 1920, -40), (800, -20), "300x400+650+-452"),
    # A small work area leaves less space than the usual margin.
    ((0, 0, 310, 406), (305, 405), "300x400+5+3"),
])
def test_panel_stays_in_pointers_work_area(area, pointer, expected):
    assert panel_geometry(area, 300, 400, *pointer) == expected


@pytest.fixture
def load_ui(monkeypatch):
    # Exercise the real geometry and event handlers without creating a Tk window.
    tk = Mock()
    tk.font.families.return_value = []
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setitem(sys.modules, "tkinter.font", tk.font)

    def load(name):
        path = Path(__file__).resolve().parents[1] / "src/whisperkey/ui" / f"{name}.py"
        spec = importlib.util.spec_from_file_location(f"whisperkey.ui._test_{name}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    return load


def test_scaled_settings_scroll_the_form_but_keep_the_footer_fixed(load_ui, monkeypatch):
    for name in ("whisperkey.audio", "whisperkey.ui.keyfield", "whisperkey.ui.vocabulary"):
        monkeypatch.setitem(sys.modules, name, Mock())
    module = load_ui("settings")
    module.foreground_area = lambda: (0, 0, 1920, 1080)
    module.dark_titlebar = Mock()
    module.SettingsWindow._build = Mock()
    root = Mock()
    root.winfo_pixels.return_value = 144
    win = module.tk.Toplevel.return_value
    win.winfo_x.return_value = win.winfo_y.return_value = 0
    win.winfo_rootx.return_value = 12
    win.winfo_rooty.return_value = 47
    win.winfo_reqwidth.return_value = 1740
    win.winfo_reqheight.return_value = 1095
    bar = module.ttk.Scrollbar.return_value
    bar.winfo_reqwidth.return_value = bar.winfo_reqheight.return_value = 23

    def frame(parent, **kwargs):
        widget = Mock(master=parent)
        w, h = (1674, 1005) if parent is module.tk.Canvas.return_value else (300, 60)
        widget.winfo_reqwidth.return_value = w
        widget.winfo_reqheight.return_value = h
        return widget

    module.tk.Frame.side_effect = frame
    settings = module.SettingsWindow(root, Mock())
    # Only the vertical bar is needed. Tk already measured it and the form in pixels.
    win.geometry.assert_called_with("1763x1021+66+0")
    assert settings.canvas.configure.call_args.kwargs["scrollregion"] == (0, 0, 1674, 1005)
    assert settings.foot.master is win
    win.minsize.assert_called_once_with(366, 180)


@pytest.mark.parametrize("dpi, expected", [
    (96, "360x56+-1140+894"),
    (120, "450x70+-1185+858"),
    (144, "540x84+-1230+821"),
    (192, "720x112+-1320+748"),
])
def test_overlay_scales_drawing_and_seek_together(load_ui, dpi, expected):
    module = load_ui("overlay")
    module.foreground_area = lambda: (-1920, 0, 0, 1040)
    root = Mock()
    root.winfo_pixels.return_value = dpi
    overlay = module.Overlay(root)
    overlay.win.geometry.assert_called_once_with(expected)
    scale = dpi / 96
    canvas = module.tk.Canvas
    assert canvas.call_args.kwargs["width"] == 360 * scale
    assert canvas.call_args.kwargs["height"] == 56 * scale

    overlay._visible = True
    for fraction in (0.25, 0.5):
        overlay.show_reading("Reading", fraction, [(0, 1, "test")], 1.0, True)
    assert overlay.canvas.scale.call_args_list == [
        call(tag, 0, 0, scale, scale) for tag in ("all", "rd", "seg", "seg")
    ]
    overlay.on_seek = Mock()
    for x, fraction in [(23, 0), (184.5, 0.5), (343, 1)]:
        overlay._click_seek(SimpleNamespace(x=x * scale))
        overlay.on_seek.assert_called_with(fraction)


@pytest.mark.parametrize("dpi, margin", [(96, 12), (120, 15), (144, 18), (192, 24)])
def test_panel_scales_only_the_margin_around_measured_pixels(load_ui, dpi, margin):
    module = load_ui("panel")
    module.pointer_area = Mock(return_value=(-1920, 48, 0, 1080))
    root = Mock()
    root.winfo_pixels.return_value = dpi
    root.winfo_pointerxy.return_value = (-1910, 15)
    panel = module.Panel(root, SimpleNamespace(cfg=SimpleNamespace(language_cycle=["en"])))
    panel.win.winfo_reqwidth.return_value = 460
    panel.win.winfo_reqheight.return_value = 600
    panel._place()
    module.pointer_area.assert_called_once_with(-1910, 15)
    panel.win.geometry.assert_called_once_with(f"460x600+{-1920 + margin}+{48 + margin}")


@pytest.mark.parametrize("dpi", [96, 120, 144, 192])
def test_first_start_uses_measured_size_and_avoids_taskbar(monkeypatch, dpi):
    monkeypatch.setattr("whisperkey.platform.pointer_area", lambda x, y: (0, 0, 1920, 1000))
    win, body = Mock(), Mock()
    win.winfo_pixels.return_value = dpi
    win.winfo_screenwidth.return_value = 1920
    win.winfo_screenheight.return_value = 1080
    win.winfo_x.return_value = win.winfo_y.return_value = 0
    win.winfo_rootx.return_value = 8
    win.winfo_rooty.return_value = 32
    w, h = 6 * dpi, 5 * dpi
    win.winfo_width.return_value = body.winfo_reqwidth.return_value = w
    win.winfo_height.return_value = body.winfo_reqheight.return_value = h
    place_dialog(win, body)
    y = 0 if dpi == 192 else (1080 - h) // 3
    win.geometry.assert_called_once_with(f"+{(1920 - w) // 2}+{y}")


def test_oversized_dialog_keeps_the_full_content_scrollable(monkeypatch):
    tk = Mock()
    monkeypatch.setitem(sys.modules, "tkinter", tk)
    monkeypatch.setattr("whisperkey.platform.pointer_area", lambda x, y: (0, 40, 1920, 1080))
    win, body = Mock(), MagicMock()
    win.winfo_pixels.return_value = 192
    win.winfo_screenwidth.return_value = 1920
    win.winfo_screenheight.return_value = 1080
    win.winfo_x.return_value = win.winfo_y.return_value = 0
    win.winfo_rootx.return_value = 16
    win.winfo_rooty.return_value = 60
    body.winfo_reqwidth.return_value = 2300
    body.winfo_reqheight.return_value = 1450
    win.winfo_width.return_value = 1888
    win.winfo_height.return_value = 964
    bar = tk.ttk.Scrollbar.return_value
    bar.winfo_reqwidth.return_value = bar.winfo_reqheight.return_value = 24
    place_dialog(win, body)
    win.maxsize.assert_called_once_with(1888, 964)
    win.geometry.assert_called_once_with("+0+40")
    assert tk.Canvas.call_args.kwargs["scrollregion"] == (0, 0, 2300, 1450)
    assert bar.pack.call_count == 2
