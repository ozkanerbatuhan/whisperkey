"""Visual language: a measuring instrument in an anodized body.

The colors come from device vernacular - graphite shell, amber phosphor
meter, signal red. Nothing decorative: every color encodes a state.
"""

# body
KEY = "#FF00FF"          # transparency key - never visible on screen
SHELL = "#171A1F"
RAIL = "#2A2F37"
WELL = "#20252C"         # meter well

# text
INK = "#C8CDD4"
INK_DIM = "#6E7681"

# state
LIVE = "#E8552B"         # recording
AMBER = "#FFB000"        # level / working
DONE = "#4FB477"
FAIL = "#E8552B"
IDLE_TICK = "#262B33"

# Keyboard focus ring for Settings controls. Tk draws the ring only when
# highlightthickness is not 0, and it does not redraw a control that has no
# ring. The ring is in the background color until the control has the focus, so
# it is invisible when unfocused. It still adds one pixel on each side of the
# control, so rows may move by 2 px; that is not yet checked on Windows.
FOCUS_RING = dict(highlightthickness=1, highlightbackground=SHELL, highlightcolor=AMBER)

# Positive font sizes are points. Tk already scales them with the system DPI.
FONT_UI = ("Segoe UI", 10)
FONT_UI_SEMI = ("Segoe UI Semibold", 10)
FONT_MONO = ("Cascadia Mono", 9)
FONT_MONO_FALLBACK = ("Consolas", 9)

WIDTH = 360
HEIGHT = 56
RADIUS = 10
TICKS = 34
CLIP_ZONE = 4            # this many trailing ticks warn about clipping


class Pixels:
    """Convert 96 DPI layout distances to the pixels used by Tk and Win32."""

    def __init__(self, widget):
        # Tk's floating-point pixels per inch can be slightly off (e.g. 143.86).
        self.scale = widget.winfo_pixels("1i") / 96

    def __call__(self, value: int) -> int:
        return round(value * self.scale)
