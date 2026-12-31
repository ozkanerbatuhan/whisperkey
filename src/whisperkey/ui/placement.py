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


def settings_geometry(area: Area, width: int, height: int, border: int, title: int,
                      bars: tuple[int, int]) -> str:
    # Tk sizes the client area but positions the whole window, including the frame.
    left, top, right, bottom = area
    room_x = max(1, right - left - 2 * border)
    room_y = max(1, bottom - top - title - border)
    # Where possible, make space for one bar without needing the other.
    if height > room_y:
        width += bars[0]
    if width > room_x:
        height += bars[1]
    w, h = min(width, room_x), min(height, room_y)
    return _geometry(w, h, left + (room_x - w) // 2, top + (room_y - h) // 3)


def scroll_delta(start: int, size: int, visible: int) -> int:
    # Keep a little space for focus outlines. For a field too big to fit,
    # show its start (the tab strip in the case of the whole notebook).
    if size >= visible:
        return start
    margin = min(4, (visible - size) // 2)
    if start < margin:
        return start - margin
    return max(0, start + size + margin - visible)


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
