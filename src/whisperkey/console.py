"""Type into another program's console without touching focus.

Hands-free dictation should land in the AI session that asked for it, even
while you work in another window. Windows lets a process attach to another
console and write key events straight into its input queue
(`WriteConsoleInputW`) - the window is not activated, the real keyboard and
mouse are not involved. It works for classic consoles and for Windows
Terminal tabs (ConPTY) alike.

The target's process id comes from a small JSON file that the assistant's
hook writes after every answer (see `tools/save_last_answer.py`).
"""

from __future__ import annotations

import ctypes
import json
import math
import struct
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = w.HANDLE
_lock = threading.Lock()                # one helper at a time

KEY_EVENT = 1
VK_RETURN = 0x0D
GENERIC_RW = 0xC0000000
OPEN_EXISTING = 3


class _KEY_EVENT_RECORD(ctypes.Structure):
    _fields_ = [("bKeyDown", w.BOOL), ("wRepeatCount", w.WORD), ("wVirtualKeyCode", w.WORD),
                ("wVirtualScanCode", w.WORD), ("UnicodeChar", w.WCHAR),
                ("dwControlKeyState", w.DWORD)]


class _EVENT(ctypes.Union):
    _fields_ = [("KeyEvent", _KEY_EVENT_RECORD), ("pad", ctypes.c_byte * 16)]


class _INPUT_RECORD(ctypes.Structure):
    _fields_ = [("EventType", w.WORD), ("Event", _EVENT)]


def _units(text: str) -> list[str]:
    """Split `text` into UTF-16 code units, the size the console key event holds.

    A character outside the Basic Multilingual Plane (an emoji) becomes two
    units, a surrogate pair; writing it as one character would raise TypeError.
    """
    data = text.encode("utf-16-le", "surrogatepass")
    return [chr(u) for u in struct.unpack(f"<{len(data) // 2}H", data)]


def _keys(text: str, enter: bool):
    keys = [(0, ch) for ch in _units(text)]
    if enter:
        keys.append((VK_RETURN, "\r"))
    return keys


def _records(keys):
    out = []
    for vk, ch in keys:
        for down in (True, False):
            rec = _INPUT_RECORD()
            rec.EventType = KEY_EVENT
            rec.Event.KeyEvent = _KEY_EVENT_RECORD(down, 1, vk, 0, ch, 0)
            out.append(rec)
    return out


ENTER_DELAY = 0.3   # s between the text and Enter


def type_into(pid: int, text: str, enter: bool = False) -> bool:
    """Write `text` (and optionally Enter) into the console of process `pid`.

    Enter goes in a second write after a pause: input that arrives in one
    burst looks like a paste to a terminal app (Claude Code included), and an
    Enter inside a paste becomes a new line instead of "send".
    """
    # one line: a newline would submit half the message in a chat prompt
    text = " ".join(text.split())
    if text and not _write(pid, _keys(text, False)):
        return False
    if not enter:
        return bool(text)
    if text:
        time.sleep(ENTER_DELAY)
    return _write(pid, _keys("", True))


def _write(pid: int, keys) -> bool:
    """Run the attach and write in a helper process and report whether it worked.

    AttachConsole needs FreeConsole first, and the process cannot get its
    original console back afterwards: print() would then fail on an invalid
    handle. The helper is this file run as a script, so only it changes
    consoles. CREATE_NO_WINDOW keeps it from opening a window when whisperkey
    runs under pythonw.exe.
    """
    if not keys:
        return False
    payload = json.dumps([list(k) for k in keys])   # ASCII only: no encoding surprises
    with _lock:
        try:
            done = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), str(pid)],
                input=payload, capture_output=True, text=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError):
            return False
    return done.returncode == 0


def _write_in_console(pid: int, keys) -> bool:
    """Runs in the helper process only: attach to `pid`'s console and write."""
    _k32.FreeConsole()
    if not _k32.AttachConsole(pid):
        return False
    try:
        handle = _k32.CreateFileW("CONIN$", GENERIC_RW, 3, None, OPEN_EXISTING, 0, None)
        if not handle or handle == w.HANDLE(-1).value:
            return False
        try:
            recs = _records(keys)
            arr = (_INPUT_RECORD * len(recs))(*recs)
            written = w.DWORD()
            ok = _k32.WriteConsoleInputW(handle, arr, len(recs), ctypes.byref(written))
            return bool(ok) and written.value == len(recs)
        finally:
            _k32.CloseHandle(handle)
    finally:
        _k32.FreeConsole()


if __name__ == "__main__":
    # helper entry point: python console.py PID, keys as JSON on stdin
    _keys_in = [tuple(k) for k in json.loads(sys.stdin.read())]
    sys.exit(0 if _write_in_console(int(sys.argv[1]), _keys_in) else 1)


def target(path: str, max_age: float = 12 * 3600) -> int | None:
    """Process id of the last session that answered, if it is recent and alive."""
    try:
        data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
        pid = int(data["pid"])
        timestamp = float(data["time"])
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None
    if not math.isfinite(timestamp) or time.time() - timestamp > max_age:
        return None
    return pid if _alive(pid) else None


def _alive(pid: int) -> bool:
    handle = _k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = w.DWORD()
        _k32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259                    # STILL_ACTIVE
    finally:
        _k32.CloseHandle(handle)
