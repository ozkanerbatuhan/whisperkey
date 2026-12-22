"""Calculate absolute Tk geometry from a monitor's usable rectangle."""

Area = tuple[int, int, int, int]
MARGIN = 12


def _geometry(width, height, x, y):
    # A bare minus in Tk measures from the opposite edge. Keep the leading
    # plus even for negative virtual desktop coordinates.
    return f"{width}x{height}+{x}+{y}"


def overlay_geometry(area: Area, width: int, height: int, offset: int) -> str:
    left, top, right, bottom = area
    x = left + max(0, (right - left - width) // 2)
    y = max(top, bottom - height - offset)
    return _geometry(width, height, x, y)


def panel_geometry(area: Area, width: int, height: int, px: int, py: int) -> str:
    left, top, right, bottom = area
    # Give up the margin before pushing a panel off a small screen.
    mx = min(MARGIN, max(0, (right - left - width) // 2))
    my = min(MARGIN, max(0, (bottom - top - height) // 2))
    x = max(left + mx, min(px - width // 2, right - width - mx))
    y = py - height - MARGIN
    if y < top + my:
        y = py + MARGIN
    y = max(top + my, min(y, bottom - height - my))
    return _geometry(width, height, x, y)
