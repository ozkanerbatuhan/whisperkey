"""Clipboard and pasting.

Win32 directly instead of pyperclip: when the clipboard is locked by another
process we can retry and report the outcome instead of swallowing the error.
"""

from __future__ import annotations

import ctypes
import time

CF_BITMAP = 2
CF_METAFILEPICT = 3
CF_PALETTE = 9
CF_UNICODETEXT = 13
CF_ENHMETAFILE = 14
CF_OWNERDISPLAY = 0x80
CF_DSPBITMAP = 0x82
CF_DSPMETAFILEPICT = 0x83
CF_DSPENHMETAFILE = 0x8E
GMEM_MOVEABLE = 0x0002
HWND_MESSAGE = -3

_u32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi = ctypes.windll.gdi32
_ole = ctypes.windll.ole32
_k32 = ctypes.windll.kernel32
_k32.GlobalAlloc.restype = ctypes.c_void_p
_k32.GlobalLock.restype = ctypes.c_void_p
_k32.GlobalLock.argtypes = [ctypes.c_void_p]
_k32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_k32.GlobalFree.argtypes = [ctypes.c_void_p]
_k32.GlobalFree.restype = ctypes.c_void_p
_u32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
_u32.SetClipboardData.restype = ctypes.c_void_p
_u32.GetClipboardData.restype = ctypes.c_void_p
_u32.GetClipboardOwner.restype = ctypes.c_void_p
_u32.RegisterClipboardFormatW.argtypes = [ctypes.c_wchar_p]
_u32.RegisterClipboardFormatW.restype = ctypes.c_uint
_u32.OpenClipboard.argtypes = [ctypes.c_void_p]
_u32.CreateWindowExW.argtypes = [
    ctypes.c_ulong, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_ulong,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
]
_u32.CreateWindowExW.restype = ctypes.c_void_p
_u32.DestroyWindow.argtypes = [ctypes.c_void_p]
_ole.OleDuplicateData.argtypes = [ctypes.c_void_p, ctypes.c_ushort, ctypes.c_uint]
_ole.OleDuplicateData.restype = ctypes.c_void_p
_gdi.DeleteObject.argtypes = [ctypes.c_void_p]
_gdi.DeleteEnhMetaFile.argtypes = [ctypes.c_void_p]

_DISPLAY_FORMATS = {CF_DSPBITMAP: CF_BITMAP, CF_DSPENHMETAFILE: CF_ENHMETAFILE}


def _open_clipboard(tries: int = 10, *, owner: int | None = None) -> bool:
    for _ in range(tries):
        if _u32.OpenClipboard(owner):
            return True
        time.sleep(0.02)
    return False


def get_text() -> str | None:
    if not _open_clipboard():
        return None
    try:
        handle = _u32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _k32.GlobalLock(ctypes.c_void_p(handle))
        if not ptr:
            return None
        try:
            return ctypes.c_wchar_p(ptr).value
        finally:
            _k32.GlobalUnlock(ctypes.c_void_p(handle))
    finally:
        _u32.CloseClipboard()


def _snapshot_open(snapshot: dict[int, int]) -> None:
    """Copy every format that can be copied. A format that cannot be copied must
    not stop the paste: the dictated text matters more than the old clipboard."""
    skipped = []
    fmt = 0
    while True:
        ctypes.set_last_error(0)
        fmt = _u32.EnumClipboardFormats(fmt)
        if not fmt:
            if ctypes.get_last_error():
                print("[warning] could not read all clipboard formats")
            break
        duplicate = None
        # These formats use owner-managed handles or nested metafile resources.
        if fmt not in (CF_OWNERDISPLAY, CF_METAFILEPICT, CF_DSPMETAFILEPICT) and not 0x200 <= fmt <= 0x3FF:
            handle = _u32.GetClipboardData(fmt)
            duplicate = handle and _ole.OleDuplicateData(handle, _DISPLAY_FORMATS.get(fmt, fmt), 0)
        if duplicate:
            snapshot[fmt] = duplicate
        else:
            skipped.append(fmt)
    if CF_ENHMETAFILE in snapshot and CF_METAFILEPICT in skipped:
        skipped.remove(CF_METAFILEPICT)  # Windows makes it from the enhanced metafile.
    if skipped:
        print(f"[warning] clipboard formats {skipped} will not be restored after the paste")


def _put_snapshot_open(snapshot: dict[int, int]) -> None:
    for fmt, handle in list(snapshot.items()):
        if _u32.SetClipboardData(fmt, ctypes.c_void_p(handle)):
            del snapshot[fmt]  # The clipboard now owns this handle.
    if snapshot:
        print("[warning] could not restore all clipboard formats")


def _free_snapshot(snapshot: dict[int, int]) -> None:
    for fmt, handle in snapshot.items():
        original_format = _DISPLAY_FORMATS.get(fmt, fmt)
        ptr = ctypes.c_void_p(handle)
        if original_format in (CF_BITMAP, CF_PALETTE):
            _gdi.DeleteObject(ptr)
        elif original_format == CF_ENHMETAFILE:
            _gdi.DeleteEnhMetaFile(ptr)
        else:
            _k32.GlobalFree(ptr)


def _restore_snapshot(snapshot: dict[int, int], owner: int) -> None:
    if not _open_clipboard(owner=owner):
        print("[warning] clipboard is locked; could not restore its previous contents")
        return
    try:
        # A new copy during the paste delay belongs to the user.
        if _u32.GetClipboardOwner() != owner:
            return
        if _u32.EmptyClipboard():
            _put_snapshot_open(snapshot)
        else:
            print("[warning] could not restore the previous clipboard contents")
    finally:
        _u32.CloseClipboard()


# Registered formats that keep a copy out of Windows clipboard history
# (Win+V) and the cloud clipboard. Each carries a DWORD 0: for the two
# Can* formats 0 is the documented "no", and the Exclude* format excludes
# by its presence alone. All three, because monitors check different ones.
_HISTORY_EXCLUSION_FORMATS = (
    "ExcludeClipboardContentFromMonitorProcessing",
    "CanIncludeInClipboardHistory",
    "CanUploadToCloudClipboard",
)


def _exclude_from_history_open() -> None:
    """Mark the clipboard contents already set as not for history or cloud.

    Best effort: a format that cannot be set must not stop the paste, the
    dictated text matters more than keeping it out of Win+V.
    """
    for name in _HISTORY_EXCLUSION_FORMATS:
        fmt = _u32.RegisterClipboardFormatW(name)
        handle = fmt and _k32.GlobalAlloc(GMEM_MOVEABLE, ctypes.sizeof(ctypes.c_uint32))
        if not handle:
            print(f"[warning] could not keep the paste out of clipboard history ({name})")
            continue
        owned_by_clipboard = False
        try:
            ptr = _k32.GlobalLock(ctypes.c_void_p(handle))
            if ptr:
                try:
                    zero = ctypes.c_uint32(0)
                    ctypes.memmove(ptr, ctypes.byref(zero), ctypes.sizeof(zero))
                finally:
                    _k32.GlobalUnlock(ctypes.c_void_p(handle))
                owned_by_clipboard = bool(
                    _u32.SetClipboardData(fmt, ctypes.c_void_p(handle))
                )
            if not owned_by_clipboard:
                print(f"[warning] could not keep the paste out of clipboard history ({name})")
        finally:
            if not owned_by_clipboard:
                _k32.GlobalFree(ctypes.c_void_p(handle))


def _set_text_open(
    text: str, snapshot: dict[int, int] | None = None, *, exclude_from_history: bool = False
) -> bool:
    buf = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(buf)
    handle = _k32.GlobalAlloc(GMEM_MOVEABLE, size)
    if not handle:
        return False
    owned_by_clipboard = False
    try:
        ptr = _k32.GlobalLock(ctypes.c_void_p(handle))
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, ctypes.byref(buf), size)
        finally:
            _k32.GlobalUnlock(ctypes.c_void_p(handle))
        if not _u32.EmptyClipboard():
            return False
        owned_by_clipboard = bool(_u32.SetClipboardData(CF_UNICODETEXT, ctypes.c_void_p(handle)))
        if not owned_by_clipboard and snapshot is not None:
            _put_snapshot_open(snapshot)
        elif owned_by_clipboard and exclude_from_history:
            # Same clipboard session as the text, so the history and cloud
            # monitors see the exclusion marks when the clipboard closes.
            _exclude_from_history_open()
        return owned_by_clipboard
    finally:
        if not owned_by_clipboard:
            _k32.GlobalFree(ctypes.c_void_p(handle))


def set_text(text: str) -> bool:
    if not _open_clipboard():
        return False
    try:
        return _set_text_open(text)
    finally:
        _u32.CloseClipboard()


def _release_modifiers(*shortcuts: str) -> None:
    """A key still held down breaks the paste (e.g. Ctrl held during Ctrl+V)."""
    import keyboard

    from .hotkeys import split_hotkey

    modifiers = ["ctrl", "shift", "alt"]
    main_keys = []
    for shortcut in shortcuts:
        mods, main = split_hotkey(shortcut)
        modifiers.extend(mods)
        if main:
            main_keys.append(main)

    for key in dict.fromkeys(modifiers + main_keys):
        try:
            keyboard.release(key)
        except Exception:
            pass


def paste(
    text: str, paste_keys: str = "ctrl+v", restore: bool = True, *,
    hotkey: str = "f9", lang_key: str = "f10", repaste_key: str = "f8",
) -> bool:
    """Put the text on the clipboard and paste it into the focused window."""
    import keyboard

    # Reject invalid shortcuts before changing the clipboard or starting key replay.
    keyboard.parse_hotkey(paste_keys)
    snapshot: dict[int, int] = {}
    owner = None
    restore_pending = False
    try:
        if restore:
            # The hidden window lets us distinguish our temporary clipboard from
            # a new copy even when Windows synthesizes formats on CloseClipboard.
            owner = _u32.CreateWindowExW(
                0, "STATIC", None, 0, 0, 0, 0, 0, HWND_MESSAGE, None, None, None,
            )
            if not owner:
                raise RuntimeError("could not create a clipboard owner; clipboard left unchanged")
            if not _open_clipboard(owner=owner):
                return False
            try:
                _snapshot_open(snapshot)
                # The text is only borrowing the clipboard until the restore,
                # so it must not land in clipboard history or the cloud
                # clipboard on the way through. A deliberate copy (copy_only,
                # or paste without restore) stays an ordinary copy.
                if not _set_text_open(text, snapshot, exclude_from_history=True):
                    return False
                restore_pending = True
            finally:
                _u32.CloseClipboard()
        elif not set_text(text):
            return False

        _release_modifiers(repaste_key, hotkey, lang_key)
        time.sleep(0.05)
        keyboard.send(paste_keys)
        if restore:
            time.sleep(0.35)  # restoring too early would paste the old text
        return True
    finally:
        try:
            if restore_pending:
                _restore_snapshot(snapshot, owner)
        finally:
            _free_snapshot(snapshot)
            if owner:
                _u32.DestroyWindow(owner)


def copy_only(text: str) -> bool:
    return set_text(text)
