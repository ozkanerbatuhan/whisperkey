"""Windows-specific windowing, sound, monitor and CUDA DLL helpers.

Native imports and DLL lookups stay lazy so importing this module does not
touch Windows DLLs, winsound, Tk, audio, keyboard, or CUDA libraries.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
from pathlib import Path

GWL_EXSTYLE = -20
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
SWP_FRAMECHANGED = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED


def enable_dpi_awareness() -> None:
    """Use system DPI so Windows doesn't stretch Tk's 96 DPI bitmap."""
    try:
        # A host that already chose an awareness mode keeps it (E_ACCESSDENIED).
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except (AttributeError, OSError):
        # Before Windows 8.1 the equivalent call lived in user32.
        with contextlib.suppress(AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()


def get_clipboard() -> str | None:
    from .paster import get_text

    return get_text()


def set_clipboard(text: str) -> bool:
    from .paster import set_text

    return set_text(text)


def paste(text: str, paste_keys: str = "ctrl+v", restore: bool = True, **shortcuts: str) -> bool:
    from .paster import paste as paste_text

    return paste_text(text, paste_keys, restore, **shortcuts)


def send_keys(shortcut: str) -> None:
    from . import keyboard

    keyboard.send(shortcut)


def _hwnd(window) -> int:
    window.update_idletasks()
    wid = window.winfo_id()
    get_parent = ctypes.windll.user32.GetParent
    get_parent.argtypes = [ctypes.c_void_p]
    get_parent.restype = ctypes.c_void_p
    return get_parent(wid) or wid


def _apply_overlay_style(u32, hwnd: int) -> None:
    # 32-bit Windows exports only the non-Ptr variants.
    get_long = getattr(u32, "GetWindowLongPtrW", u32.GetWindowLongW)
    set_long = getattr(u32, "SetWindowLongPtrW", u32.SetWindowLongW)
    get_long.restype = set_long.restype = ctypes.c_ssize_t
    set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    handle = ctypes.c_void_p(hwnd)
    style = get_long(handle, GWL_EXSTYLE)
    set_long(handle, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST)


def overlay_style(window) -> None:
    u32 = ctypes.windll.user32
    _apply_overlay_style(u32, _hwnd(window))


def show_overlay(window) -> None:
    u32 = ctypes.windll.user32
    hwnd = _hwnd(window)
    _apply_overlay_style(u32, hwnd)
    u32.ShowWindow(ctypes.c_void_p(hwnd), SW_SHOWNOACTIVATE)


def hide_overlay(window) -> None:
    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(_hwnd(window)), SW_HIDE)


def dark_titlebar(window) -> None:
    """Dark title bar; otherwise a light strip sits on top of a dark body."""
    with contextlib.suppress(Exception):
        hwnd = _hwnd(window)
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            DWMWA_USE_IMMERSIVE_DARK_MODE,
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        # DWM only repaints once it is told the frame changed
        ctypes.windll.user32.SetWindowPos(
            ctypes.c_void_p(hwnd), None, 0, 0, 0, 0, SWP_FRAMECHANGED
        )


def play_wav(data: bytes) -> None:
    import winsound

    winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_NODEFAULT)


def beep(frequency: int, duration: int) -> None:
    import winsound

    winsound.Beep(frequency, duration)


def enable_cuda_dlls() -> None:
    """Put the pip-installed cuBLAS/cuDNN DLLs where CTranslate2 can see them.

    Without them CUDA silently fails to start and we fall back to the CPU with
    no visible reason why.
    """
    try:
        import nvidia
    except ImportError:
        return
    # nvidia is a namespace package: no __file__, but it has __path__
    bins = [p for root in nvidia.__path__ for p in Path(root).glob("*/bin")]
    add_dll_directory = getattr(os, "add_dll_directory", None)
    for path in bins:
        if add_dll_directory is not None:
            try:
                add_dll_directory(str(path))
            except OSError:
                pass
    if bins:
        os.environ["PATH"] = os.pathsep.join(
            [str(p) for p in bins] + [os.environ.get("PATH", "")]
        )


def foreground_area() -> tuple[int, int, int, int]:
    from .monitors import foreground_area as _foreground_area

    return _foreground_area()


def pointer_area(x: int, y: int) -> tuple[int, int, int, int]:
    from .monitors import pointer_area as _pointer_area

    return _pointer_area(x, y)


def foreground_process() -> str | None:
    from .monitors import foreground_process as _foreground_process

    return _foreground_process()
