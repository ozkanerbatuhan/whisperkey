import ctypes
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))


def test_import_without_windows_libraries():
    # A fresh interpreter avoids modules already imported by other tests.
    subprocess.run([sys.executable, "-c", """
import ctypes
import sys

ctypes.windll = ctypes.WinDLL = None
sys.modules["winsound"] = sys.modules["keyboard"] = None
from whisperkey import hotkeys, platform, sounds

assert callable(platform.get_clipboard)
assert callable(platform.set_clipboard)
assert callable(platform.send_keys)
assert callable(platform.play_wav)
assert callable(platform.overlay_style)
"""], cwd=SRC, check=True)


def test_system_dpi_awareness_respects_an_existing_process_mode(monkeypatch):
    from whisperkey import platform

    dlls = Mock()
    dlls.shcore.SetProcessDpiAwareness.return_value = -2147024891  # E_ACCESSDENIED
    monkeypatch.setattr(ctypes, "windll", dlls, raising=False)
    platform.enable_dpi_awareness()
    dlls.shcore.SetProcessDpiAwareness.assert_called_once_with(1)
    dlls.user32.SetProcessDPIAware.assert_not_called()


def test_dpi_awareness_without_shcore(monkeypatch):
    from whisperkey import platform

    user32 = Mock()
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    platform.enable_dpi_awareness()
    user32.SetProcessDPIAware.assert_called_once_with()


def test_show_overlay_preserves_styles_and_does_not_activate(monkeypatch):
    from whisperkey import platform

    window = Mock()
    window.winfo_id.return_value = 23
    user32 = Mock()
    user32.GetParent.return_value = 42
    user32.GetWindowLongPtrW.return_value = 0x100
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)

    platform.show_overlay(window)
    hwnd, index, style = user32.SetWindowLongPtrW.call_args.args
    assert hwnd.value == 42
    assert index == -20
    assert style == 0x100 | 0x08000000 | 0x80 | 0x08  # existing | NOACTIVATE | TOOLWINDOW | TOPMOST
    assert user32.ShowWindow.call_args.args[1] == 4  # SW_SHOWNOACTIVATE
    platform.hide_overlay(window)
    assert user32.ShowWindow.call_args.args[1] == 0  # SW_HIDE


def test_keyboard_and_clipboard_delegate_without_real_input(monkeypatch):
    from whisperkey import platform

    keys = Mock()
    paste = Mock()
    monkeypatch.setitem(sys.modules, "keyboard", keys)
    monkeypatch.setitem(sys.modules, "whisperkey.platform.paster", paste)
    platform.send_keys("enter")
    keys.send.assert_called_once_with("enter")
    assert platform.get_clipboard() is paste.get_text.return_value
    assert platform.set_clipboard("hello") is paste.set_text.return_value
    paste.set_text.assert_called_once_with("hello")
    assert platform.paste("dictation") is paste.paste.return_value
    paste.paste.assert_called_once_with("dictation", "ctrl+v", True)
