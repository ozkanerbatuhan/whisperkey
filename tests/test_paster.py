"""Tests for Win32 clipboard memory handling in paster.set_text()."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.platform import paster  # noqa: E402


def _make_win32_mocks(lock_ptr=0x2000, set_result=0x1000):
    u32 = MagicMock()
    k32 = MagicMock()
    u32.OpenClipboard.return_value = 1
    u32.CreateWindowExW.return_value = 0x1234
    u32.GetClipboardOwner.return_value = 0x1234
    u32.SetClipboardData.return_value = set_result
    k32.GlobalAlloc.return_value = 0x1000
    k32.GlobalLock.return_value = lock_ptr
    return u32, k32


def test_globalfree_signature_declared():
    assert paster._k32.GlobalFree.argtypes == [ctypes.c_void_p]
    assert paster._k32.GlobalFree.restype is ctypes.c_void_p


def test_set_text_success_does_not_free_handle(monkeypatch):
    u32, k32 = _make_win32_mocks(lock_ptr=0x2000, set_result=0x1000)
    memmove = MagicMock()
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster.ctypes, "memmove", memmove)

    assert paster.set_text("hello") is True
    memmove.assert_called_once()
    k32.GlobalUnlock.assert_called_once()
    k32.GlobalFree.assert_not_called()
    u32.CloseClipboard.assert_called_once()


def test_set_text_frees_handle_when_set_clipboard_data_fails(monkeypatch):
    u32, k32 = _make_win32_mocks(lock_ptr=0x2000, set_result=0)
    memmove = MagicMock()
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster.ctypes, "memmove", memmove)

    assert paster.set_text("hello") is False
    k32.GlobalUnlock.assert_called_once()
    k32.GlobalFree.assert_called_once()
    assert k32.GlobalFree.call_args.args[0].value == 0x1000
    u32.CloseClipboard.assert_called_once()


def test_set_text_returns_false_and_frees_handle_when_global_lock_fails(monkeypatch):
    u32, k32 = _make_win32_mocks(lock_ptr=0, set_result=0x1000)
    memmove = MagicMock()
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster.ctypes, "memmove", memmove)

    assert paster.set_text("hello") is False
    memmove.assert_not_called()
    k32.GlobalUnlock.assert_not_called()
    u32.SetClipboardData.assert_not_called()
    k32.GlobalFree.assert_called_once()
    assert k32.GlobalFree.call_args.args[0].value == 0x1000
    u32.CloseClipboard.assert_called_once()


def test_set_text_unlocks_and_frees_handle_when_memmove_raises(monkeypatch):
    u32, k32 = _make_win32_mocks(lock_ptr=0x2000, set_result=0x1000)
    memmove = MagicMock(side_effect=OSError("copy failed"))
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster.ctypes, "memmove", memmove)

    with pytest.raises(OSError, match="copy failed"):
        paster.set_text("hello")
    k32.GlobalUnlock.assert_called_once()
    k32.GlobalFree.assert_called_once()
    assert k32.GlobalFree.call_args.args[0].value == 0x1000
    u32.CloseClipboard.assert_called_once()


@pytest.mark.parametrize("shortcuts,expected", [
    ({}, ["ctrl", "shift", "alt", "f8", "f9", "f10"]),
    ({"hotkey": "ctrl+shift+f12", "lang_key": "windows+f4", "repaste_key": "alt+f6"},
     ["ctrl", "shift", "alt", "windows", "f6", "f12", "f4"]),
])
def test_paste_releases_shortcuts_before_sending(monkeypatch, shortcuts, expected):
    keyboard = MagicMock()
    monkeypatch.setitem(sys.modules, "keyboard", keyboard)
    monkeypatch.setattr(paster, "set_text", MagicMock(return_value=True))
    monkeypatch.setattr(paster, "time", MagicMock())

    assert paster.paste("hello", restore=False, **shortcuts)
    assert keyboard.mock_calls == (
        [call.parse_hotkey("ctrl+v")]
        + [call.release(key) for key in expected]
        + [call.send("ctrl+v")]
    )


def test_invalid_paste_shortcut_does_not_touch_clipboard(monkeypatch):
    keyboard = MagicMock()
    keyboard.parse_hotkey.side_effect = ValueError("unknown paste key")
    monkeypatch.setitem(sys.modules, "keyboard", keyboard)
    get_text = MagicMock()
    set_text = MagicMock()
    monkeypatch.setattr(paster, "get_text", get_text)
    monkeypatch.setattr(paster, "set_text", set_text)
    monkeypatch.setattr(paster, "time", MagicMock())

    with pytest.raises(ValueError, match="unknown paste key"):
        paster.paste("hello", "ctrl+vv")

    get_text.assert_not_called()
    set_text.assert_not_called()
    keyboard.send.assert_not_called()


def test_paste_restores_image_and_text_formats(monkeypatch):
    u32, _ = _make_win32_mocks()
    u32.EnumClipboardFormats.side_effect = [2, paster.CF_UNICODETEXT, 0]
    u32.GetClipboardData.side_effect = [0x6000, 0x7000]
    ole = MagicMock()
    ole.OleDuplicateData.side_effect = [0x8000, 0x9000]
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_ole", ole, raising=False)
    monkeypatch.setattr(paster, "_set_text_open", MagicMock(return_value=True), raising=False)
    monkeypatch.setattr(paster, "get_text", MagicMock(return_value=None))
    monkeypatch.setattr(paster, "set_text", MagicMock(return_value=True))
    monkeypatch.setitem(sys.modules, "keyboard", MagicMock())
    monkeypatch.setattr(paster, "time", MagicMock())

    assert paster.paste("dictated words")

    u32.DestroyWindow.assert_called_once_with(0x1234)
    assert [item.args[0] for item in u32.SetClipboardData.call_args_list] == [
        2, paster.CF_UNICODETEXT,
    ]
    assert [item.args[1].value for item in u32.SetClipboardData.call_args_list] == [
        0x8000, 0x9000,
    ]


def test_paste_keeps_a_new_copy_made_during_the_delay(monkeypatch):
    u32, k32 = _make_win32_mocks()
    u32.EnumClipboardFormats.side_effect = [paster.CF_UNICODETEXT, 0]
    u32.GetClipboardData.return_value = 0x6000
    u32.GetClipboardOwner.return_value = 0x2345
    ole = MagicMock()
    ole.OleDuplicateData.return_value = 0x8000
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster, "_ole", ole)
    monkeypatch.setattr(paster, "_set_text_open", MagicMock(return_value=True))
    monkeypatch.setitem(sys.modules, "keyboard", MagicMock())
    monkeypatch.setattr(paster, "time", MagicMock())

    assert paster.paste("dictated words")

    u32.EmptyClipboard.assert_not_called()
    u32.SetClipboardData.assert_not_called()
    assert k32.GlobalFree.call_args.args[0].value == 0x8000


@pytest.mark.parametrize("formats, copies, restored, warned", [
    # Excel and Word leave an enhanced metafile, Windows adds CF_METAFILEPICT to it.
    ([paster.CF_ENHMETAFILE, paster.CF_METAFILEPICT, paster.CF_UNICODETEXT], [0x8000, 0x9000],
     [paster.CF_ENHMETAFILE, paster.CF_UNICODETEXT], None),
    ([paster.CF_OWNERDISPLAY, 0x201, paster.CF_UNICODETEXT], [0x8000],
     [paster.CF_UNICODETEXT], [paster.CF_OWNERDISPLAY, 0x201]),
    ([49433, paster.CF_UNICODETEXT], [None, 0x8000], [paster.CF_UNICODETEXT], [49433]),
])
def test_a_format_that_cannot_be_copied_does_not_stop_the_paste(
    monkeypatch, capsys, formats, copies, restored, warned
):
    u32, k32 = _make_win32_mocks()
    u32.EnumClipboardFormats.side_effect = [*formats, 0]
    u32.GetClipboardData.return_value = 0x6000
    ole = MagicMock()
    ole.OleDuplicateData.side_effect = copies
    keyboard = MagicMock()
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster, "_ole", ole)
    monkeypatch.setattr(paster, "_set_text_open", MagicMock(return_value=True))
    monkeypatch.setitem(sys.modules, "keyboard", keyboard)
    monkeypatch.setattr(paster, "time", MagicMock())

    assert paster.paste("dictated words")

    keyboard.send.assert_called_once_with("ctrl+v")
    assert [item.args[0] for item in u32.SetClipboardData.call_args_list] == restored
    out = capsys.readouterr().out
    assert (f"clipboard formats {warned} will not be restored" in out) if warned else out == ""


def test_paste_restores_clipboard_when_key_sending_raises(monkeypatch):
    u32, _ = _make_win32_mocks()
    u32.EnumClipboardFormats.side_effect = [paster.CF_UNICODETEXT, 0]
    u32.GetClipboardData.return_value = 0x6000
    ole = MagicMock()
    ole.OleDuplicateData.return_value = 0x8000
    keyboard = MagicMock()
    keyboard.send.side_effect = ValueError("send failed")
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_ole", ole)
    monkeypatch.setattr(paster, "_set_text_open", MagicMock(return_value=True))
    monkeypatch.setitem(sys.modules, "keyboard", keyboard)
    monkeypatch.setattr(paster, "time", MagicMock())

    with pytest.raises(ValueError, match="send failed"):
        paster.paste("dictated words")

    assert u32.SetClipboardData.call_args.args[0] == paster.CF_UNICODETEXT
    assert u32.SetClipboardData.call_args.args[1].value == 0x8000


@pytest.mark.skipif(os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted",
                    reason="requires a disposable Windows clipboard")
@pytest.mark.parametrize("text", ["x", "İğüş 漢字", "\U0001F600", ""])
def test_native_text_round_trip_on_the_windows_runner(text):
    try:
        assert paster.set_text(text)
        assert paster.get_text() == text
    finally:
        assert paster._open_clipboard()
        try:
            assert paster._u32.EmptyClipboard()
        finally:
            paster._u32.CloseClipboard()


@pytest.mark.skipif(os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted",
                    reason="requires a disposable Windows clipboard")
def test_native_bitmap_survives_a_paste_on_the_windows_runner(monkeypatch):
    monkeypatch.setitem(sys.modules, "keyboard", MagicMock())
    monkeypatch.setattr(paster, "time", MagicMock())
    gdi = ctypes.windll.gdi32
    gdi.CreateBitmap.argtypes = [
        ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p,
    ]
    gdi.CreateBitmap.restype = ctypes.c_void_p
    bitmap = gdi.CreateBitmap(1, 1, 1, 1, None)
    assert bitmap

    try:
        assert paster._open_clipboard()
        try:
            assert paster._u32.EmptyClipboard()
            assert paster._u32.SetClipboardData(paster.CF_BITMAP, bitmap)
            bitmap = None  # owned by the clipboard
        finally:
            paster._u32.CloseClipboard()

        assert paster.paste("dictated words")
        assert paster._open_clipboard()
        try:
            assert paster._u32.GetClipboardData(paster.CF_BITMAP)
            assert not paster._u32.IsClipboardFormatAvailable(paster.CF_UNICODETEXT)
        finally:
            paster._u32.CloseClipboard()
    finally:
        if bitmap:
            gdi.DeleteObject(bitmap)
        if paster._open_clipboard():
            try:
                paster._u32.EmptyClipboard()
            finally:
                paster._u32.CloseClipboard()


_EXCLUSION_FORMATS = {
    "ExcludeClipboardContentFromMonitorProcessing": 0xC001,
    "CanIncludeInClipboardHistory": 0xC002,
    "CanUploadToCloudClipboard": 0xC003,
}


def _paste_with_real_set_text(monkeypatch, u32, k32):
    """paste() with the real _set_text_open over mocked Win32 calls."""
    u32.EnumClipboardFormats.side_effect = [paster.CF_UNICODETEXT, 0]
    u32.GetClipboardData.return_value = 0x6000
    u32.RegisterClipboardFormatW.side_effect = _EXCLUSION_FORMATS.__getitem__
    ole = MagicMock()
    ole.OleDuplicateData.return_value = 0x8000
    keyboard = MagicMock()
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster, "_ole", ole)
    monkeypatch.setitem(sys.modules, "keyboard", keyboard)
    monkeypatch.setattr(paster, "time", MagicMock())
    monkeypatch.setattr(paster.ctypes, "memmove", MagicMock())
    return keyboard


def test_paste_marks_the_temporary_text_out_of_clipboard_history(monkeypatch):
    u32, k32 = _make_win32_mocks()
    k32.GlobalAlloc.side_effect = [0x1000, 0x1001, 0x1002, 0x1003]
    keyboard = _paste_with_real_set_text(monkeypatch, u32, k32)

    assert paster.paste("dictated words")

    # All three exclusion formats ride along with the temporary text, in the
    # same clipboard session, before the previous contents are restored.
    assert [item.args[0] for item in u32.RegisterClipboardFormatW.call_args_list] == list(
        _EXCLUSION_FORMATS
    )
    assert [item.args[0] for item in u32.SetClipboardData.call_args_list] == [
        paster.CF_UNICODETEXT,
        *_EXCLUSION_FORMATS.values(),
        paster.CF_UNICODETEXT,  # the restored snapshot
    ]
    assert [item.args[1].value for item in u32.SetClipboardData.call_args_list] == [
        0x1000, 0x1001, 0x1002, 0x1003, 0x8000,
    ]
    # Each exclusion value is a 4-byte DWORD (0 = keep out / do not upload).
    assert k32.GlobalAlloc.call_args_list[1:] == [call(paster.GMEM_MOVEABLE, 4)] * 3
    keyboard.send.assert_called_once_with("ctrl+v")
    k32.GlobalFree.assert_not_called()


def test_an_exclusion_format_that_fails_does_not_stop_the_paste(monkeypatch, capsys):
    u32, k32 = _make_win32_mocks()
    k32.GlobalAlloc.side_effect = [0x1000, 0x1001, 0x1002, 0x1003]
    # Text lands, the first exclusion format is refused, the rest land,
    # then the snapshot is restored.
    u32.SetClipboardData.side_effect = [0x1000, 0, 0x1002, 0x1003, 0x8000]
    keyboard = _paste_with_real_set_text(monkeypatch, u32, k32)

    assert paster.paste("dictated words")

    keyboard.send.assert_called_once_with("ctrl+v")
    # The refused handle is still ours, so it is freed, not leaked.
    assert [item.args[0].value for item in k32.GlobalFree.call_args_list] == [0x1001]
    assert "clipboard history" in capsys.readouterr().out


def test_copy_only_does_not_mark_the_text_out_of_clipboard_history(monkeypatch):
    u32, k32 = _make_win32_mocks()
    monkeypatch.setattr(paster, "_u32", u32)
    monkeypatch.setattr(paster, "_k32", k32)
    monkeypatch.setattr(paster.ctypes, "memmove", MagicMock())

    assert paster.copy_only("keep me") is True

    # A deliberate copy stays an ordinary copy: history may keep it.
    u32.RegisterClipboardFormatW.assert_not_called()
    assert [item.args[0] for item in u32.SetClipboardData.call_args_list] == [
        paster.CF_UNICODETEXT
    ]
