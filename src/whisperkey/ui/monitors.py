"""Work areas in Windows virtual desktop coordinates."""

import ctypes
import ntpath
from ctypes import wintypes as wt


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", wt.RECT),
        ("rcWork", wt.RECT),
        ("dwFlags", wt.DWORD),
    ]


_user32 = ctypes.WinDLL("user32")
_user32.GetForegroundWindow.restype = wt.HWND
_user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
_user32.GetWindowThreadProcessId.restype = wt.DWORD
_user32.MonitorFromWindow.argtypes = (wt.HWND, wt.DWORD)
_user32.MonitorFromWindow.restype = wt.HMONITOR
_user32.MonitorFromPoint.argtypes = (wt.POINT, wt.DWORD)
_user32.MonitorFromPoint.restype = wt.HMONITOR
_user32.GetMonitorInfoW.argtypes = (wt.HMONITOR, ctypes.POINTER(_MonitorInfo))
_user32.GetMonitorInfoW.restype = wt.BOOL
_kernel32 = ctypes.WinDLL("kernel32")
_kernel32.OpenProcess.argtypes = (wt.DWORD, wt.BOOL, wt.DWORD)
_kernel32.OpenProcess.restype = wt.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = (
    wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD),
)
_kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
_kernel32.CloseHandle.argtypes = (wt.HANDLE,)
_kernel32.CloseHandle.restype = wt.BOOL
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _work_area(monitor):
    info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
    if monitor and _user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        r = info.rcWork
        return r.left, r.top, r.right, r.bottom
    # The display can disappear between monitor selection and lookup.
    return 0, 0, _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)


def foreground_area():
    hwnd = _user32.GetForegroundWindow()
    return _work_area(_user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST))


def pointer_area(x: int, y: int):
    return _work_area(_user32.MonitorFromPoint(wt.POINT(x, y), MONITOR_DEFAULTTONEAREST))


def foreground_process() -> str | None:
    """The program of the window in front, or None if Windows does not tell."""
    pid = wt.DWORD()
    _user32.GetWindowThreadProcessId(_user32.GetForegroundWindow(), ctypes.byref(pid))
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return None
    size = wt.DWORD(32768)
    path = ctypes.create_unicode_buffer(size.value)
    ok = _kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
    _kernel32.CloseHandle(handle)
    return ntpath.basename(path.value) if ok else None
