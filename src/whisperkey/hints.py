"""Text for the voice-command dialog.

The silence that ends a dictation and the place the text goes both come from
settings, so the closing paragraph is built from them instead of being written
once in the dialog. Kept out of the tkinter module so it can be tested.
"""

from __future__ import annotations


def seconds(value: float) -> str:
    """2.5 -> "2.5", 3.0 -> "3", 0.75 -> "0.8"."""
    text = f"{float(value):.1f}".rstrip("0").rstrip(".")
    return text or "0"


def command_footer(silence: float, target: str) -> str:
    """The paragraph under the command list."""
    ends = f"{seconds(silence)} s of silence also finishes a dictation."
    if (target or "").strip():
        where = "The text is typed into the AI session that answered last, in the background."
    else:
        where = "The text is pasted into the window that has focus."
    return (f"{ends} {where} Change any phrase in Settings → Voice commands; "
            "this list is in the tray panel.")
