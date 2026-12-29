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


def panel_geometry(area: Area, width: int, height: int, px: int, py: int,
                   margin: int = MARGIN) -> str:
    left, top, right, bottom = area
    # Give up the margin before pushing a panel off a small screen.
    mx = min(margin, max(0, (right - left - width) // 2))
    my = min(margin, max(0, (bottom - top - height) // 2))
    x = max(left + mx, min(px - width // 2, right - width - mx))
    y = py - height - margin
    if y < top + my:
        y = py + margin
    y = max(top + my, min(y, bottom - height - my))
    return _geometry(width, height, x, y)


def place_dialog(win, body) -> None:
    """Keep the primary-screen position, allowing for a scaled dialog's frame."""
    from ..platform import pointer_area

    win.update_idletasks()
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    scaled = win.winfo_pixels("1i") > 96
    if scaled:
        # Tk sizes the client area but positions the outside of the title bar.
        left, top, right, bottom = pointer_area(0, 0)
        border = win.winfo_rootx() - win.winfo_x()
        right -= 2 * border
        bottom -= win.winfo_rooty() - win.winfo_y() + border
        if body.winfo_reqwidth() > right - left or body.winfo_reqheight() > bottom - top:
            _scroll_dialog(win, body, right - left, bottom - top)

    w, h = win.winfo_width(), win.winfo_height()
    x, y = (sw - w) // 2, (sh - h) // 3
    if scaled:
        x = max(left, min(x, right - w))
        y = max(top, min(y, bottom - h))
    win.geometry(f"+{x}+{y}")


def _scroll_dialog(win, body, width: int, height: int) -> None:
    """Keep controls reachable when scaling makes the content exceed the work area."""
    import tkinter as tk
    from tkinter import ttk

    w, h = body.winfo_reqwidth(), body.winfo_reqheight()
    body.pack_forget()
    view = tk.Canvas(win, width=w, height=h, highlightthickness=0, bd=0, bg=body["bg"],
                     scrollregion=(0, 0, w, h))
    view.create_window(0, 0, window=body, anchor="nw")
    body.lift()
    body.bind("<Configure>", lambda e: view.configure(scrollregion=view.bbox("all")))
    ybar = ttk.Scrollbar(win, orient="vertical", command=view.yview)
    xbar = ttk.Scrollbar(win, orient="horizontal", command=view.xview)
    if h + xbar.winfo_reqheight() > height:
        ybar.pack(side="right", fill="y")
        view.configure(yscrollcommand=ybar.set)
    if w + ybar.winfo_reqwidth() > width:
        xbar.pack(side="bottom", fill="x")
        view.configure(xscrollcommand=xbar.set)
    view.pack(fill="both", expand=True)
    win.maxsize(width, height)
    win.update_idletasks()
