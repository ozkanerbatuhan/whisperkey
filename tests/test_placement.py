import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.ui.placement import overlay_geometry, panel_geometry  # noqa: E402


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
