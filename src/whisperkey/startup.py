"""Start whisperkey when the user signs in to Windows.

The registry is the only copy of this choice. It is not stored in config.json.
"""

from __future__ import annotations

import os
import subprocess
import sys
from ntpath import join as join_windows
from ntpath import split as split_windows

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "whisperkey"


def _registry():
    import winreg

    return winreg


def launch_command(executable: str | None = None, *, isfile=os.path.isfile) -> str:
    """The command Windows runs at sign-in, quoted the way CreateProcess expects.

    ``pythonw.exe`` beside the running interpreter keeps the console closed,
    the same way whisperkey-silent.bat does. A cloned checkout and a pip
    install both work because the path is the interpreter that is running now.
    """
    exe = executable or sys.executable
    # ntpath, so "C:\Program Files\python.exe" is still split when a test runs
    # on another system. Windows itself accepts the path this builds.
    folder, name = split_windows(exe)
    if name.lower() in {"python.exe", "python3.exe"}:
        silent = join_windows(folder, "pythonw.exe")
        if isfile(silent):
            exe = silent
    return subprocess.list2cmdline([exe, "-m", "whisperkey"])


def enabled(registry=None) -> bool:
    """True when the per-user Run key has a whisperkey value."""
    reg = registry or _registry()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _typ = reg.QueryValueEx(key, VALUE_NAME)
    except (FileNotFoundError, OSError):
        return False
    return bool(str(value).strip())


def set_enabled(on: bool, *, registry=None, executable: str | None = None, isfile=os.path.isfile) -> None:
    """Create or remove the Run value. Off when the value is already missing is a no-op."""
    reg = registry or _registry()
    if on:
        with reg.CreateKeyEx(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE) as key:
            reg.SetValueEx(
                key, VALUE_NAME, 0, reg.REG_SZ,
                launch_command(executable, isfile=isfile),
            )
        return
    try:
        key = reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE)
    except FileNotFoundError:
        return
    with key:
        try:
            reg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
