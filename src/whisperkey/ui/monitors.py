"""Work areas in Windows virtual desktop coordinates."""

import ctypes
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
_user32.MonitorFromWindow.argtypes = (wt.HWND, wt.DWORD)
_user32.MonitorFromWindow.restype = wt.HMONITOR
_user32.MonitorFromPoint.argtypes = (wt.POINT, wt.DWORD)
_user32.MonitorFromPoint.restype = wt.HMONITOR
_user32.GetMonitorInfoW.argtypes = (wt.HMONITOR, ctypes.POINTER(_MonitorInfo))
_user32.GetMonitorInfoW.restype = wt.BOOL
MONITOR_DEFAULTTONEAREST = 2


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
