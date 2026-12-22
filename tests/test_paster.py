"""Tests for Win32 clipboard memory handling in paster.set_text()."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey import paster  # noqa: E402


def _make_win32_mocks(lock_ptr=0x2000, set_result=0x1000):
    u32 = MagicMock()
    k32 = MagicMock()
    u32.OpenClipboard.return_value = 1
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
