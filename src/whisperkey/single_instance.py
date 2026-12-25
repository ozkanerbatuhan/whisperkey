"""One tray app at a time.

A named mutex disappears when its process ends, including after a crash.
A lock file would stay behind and block the next start.
"""

from __future__ import annotations

import sys

MUTEX_NAME = "Local\\whisperkey"
ERROR_ALREADY_EXISTS = 183


class _Open:
    """Holds the mutex handle for the life of the process.

    There is no ``__del__``. Collecting this object must not call
    ``CloseHandle``, or a second copy could start while this one is still up.
    """

    def __init__(self, handle=None, close=None):
        self._handle = handle
        self._close = close


def acquire(kernel=None):
    """Return a holder when this process may start, or None when one is already up.

    ``kernel`` is the Win32 caller. Tests pass a fake one. On other systems,
    and when the mutex cannot be created, a holder is still returned: refusing
    to start would lock the user out.
    """
    if kernel is None:
        if sys.platform != "win32":
            return _Open()
        import ctypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        kernel.CreateMutexW.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel.CloseHandle.restype = ctypes.c_int
        handle = kernel.CreateMutexW(None, False, MUTEX_NAME)
        # Read this immediately. A later GetLastError can belong to something else.
        error = ctypes.get_last_error()
    else:
        handle = kernel.CreateMutexW(None, False, MUTEX_NAME)
        error = kernel.last_error()
    if not handle:
        print(
            "[warning] could not create the single-instance mutex; starting anyway",
            file=sys.stderr,
        )
        return _Open()
    if error == ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(handle)
        return None
    return _Open(handle, kernel.CloseHandle)
