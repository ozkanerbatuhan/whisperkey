"""Operating system services used by WhisperKey."""

from .windows import (
    beep,
    dark_titlebar,
    enable_cuda_dlls,
    enable_dpi_awareness,
    foreground_area,
    foreground_process,
    get_clipboard,
    hide_overlay,
    overlay_style,
    paste,
    play_wav,
    pointer_area,
    send_keys,
    set_clipboard,
    show_overlay,
)

__all__ = [
    "beep",
    "dark_titlebar",
    "enable_cuda_dlls",
    "enable_dpi_awareness",
    "foreground_area",
    "foreground_process",
    "get_clipboard",
    "hide_overlay",
    "overlay_style",
    "paste",
    "play_wav",
    "pointer_area",
    "send_keys",
    "set_clipboard",
    "show_overlay",
]
