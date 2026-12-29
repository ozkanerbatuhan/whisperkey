"""Every Settings control that takes the Tab focus draws a focus ring.

tkinter draws the ring only when highlightthickness is not 0, and a control
drawn without a ring does not show the focus at all. The window needs tkinter,
which CI does not install, so this reads settings.py as source instead.
"""

from __future__ import annotations

import ast
from pathlib import Path

from whisperkey.ui import theme

SETTINGS = Path(__file__).resolve().parents[1] / "src" / "whisperkey" / "ui" / "settings.py"
# tk widgets in settings.py that take the Tab focus
FOCUSABLE = {"Button", "Checkbutton", "Entry", "Scale"}


def _has_ring(call: ast.Call) -> bool:
    for kw in call.keywords:
        if kw.arg is None and ast.unparse(kw.value) == "T.FOCUS_RING":
            return True
        if kw.arg == "highlightthickness":
            return isinstance(kw.value, ast.Constant) and kw.value.value != 0
    return False


def test_focusable_controls_have_a_ring():
    tree = ast.parse(SETTINGS.read_text(encoding="utf-8"))
    missing = []
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        if call.func.attr in FOCUSABLE and not _has_ring(call):
            missing.append(f"{call.func.attr} at settings.py:{call.lineno}")
    assert not missing, "no focus ring on: " + ", ".join(missing)


def test_focus_ring_is_visible_only_with_focus():
    ring = theme.FOCUS_RING
    assert ring["highlightthickness"] >= 1
    assert ring["highlightcolor"] != ring["highlightbackground"]
    # WCAG-style contrast between the focused ring and the background behind it
    assert _contrast(ring["highlightcolor"], ring["highlightbackground"]) >= 3


def _luminance(hex_color: str) -> float:
    channels = []
    for i in (1, 3, 5):
        c = int(hex_color[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)
