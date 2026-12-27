"""Start whisperkey when the user signs in to Windows.

The registry is the only copy of this choice. It is not stored in config.json.
"""

from __future__ import annotations

import os
import subprocess
import sys
from ntpath import basename as basename_windows
from ntpath import dirname as dirname_windows
from ntpath import join as join_windows
from ntpath import split as split_windows

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "whisperkey"


def _registry():
    import winreg

    return winreg


def launch_command(executable: str | None = None, *, isfile=os.path.isfile) -> str:
    """The command Windows runs at sign-in, quoted the way CreateProcess expects.

    A clone runs whisperkey-silent.bat, which puts src on PYTHONPATH and starts
    pythonw.exe without a console. A pip install uses ``pythonw.exe`` beside the
    running interpreter, which keeps the console closed the same way.
    """
    bat = _clone_launcher(isfile)
    if bat is not None:
        # A clone started with pip install -r requirements.txt does not install
        # the package, so "-m whisperkey" fails unless PYTHONPATH points at src.
        # whisperkey-silent.bat sets that and starts pythonw without a console.
        return subprocess.list2cmdline([bat])
    exe = executable or sys.executable
    # ntpath, so "C:\Program Files\python.exe" is still split when a test runs
    # on another system. Windows itself accepts the path this builds.
    folder, name = split_windows(exe)
    if name.lower() in {"python.exe", "python3.exe"}:
        silent = join_windows(folder, "pythonw.exe")
        if isfile(silent):
            exe = silent
    return subprocess.list2cmdline([exe, "-m", "whisperkey"])


def _clone_launcher(isfile) -> str | None:
    """whisperkey-silent.bat when this module runs from <clone>/src/whisperkey."""
    package_dir = dirname_windows(__file__)
    src_dir = dirname_windows(package_dir)
    if basename_windows(src_dir).lower() != "src":
        return None
    root = dirname_windows(src_dir)
    bat = join_windows(root, "whisperkey-silent.bat")
    # ntpath.join adds a backslash; a path written with forward slashes keeps them
    # so the check also works when the tests run on another system.
    if "/" in root and "\\" not in root:
        bat = bat.replace("\\", "/")
    return bat if isfile(bat) else None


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
