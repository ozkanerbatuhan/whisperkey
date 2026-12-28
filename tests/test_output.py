import sys
from unittest.mock import MagicMock, Mock, call
from urllib.parse import parse_qs, urlsplit

import pytest

from whisperkey import output
from whisperkey.config import Config


def test_claude_url_encodes_prompt_and_folder():
    text = "Türkçe & English? # / +\n你好"
    folder = r"C:\My projects\a&b"
    url = output.claude_url(text, folder)
    assert url.startswith("claude://code/new?prompt=T%C3%BCrk%C3%A7e%20%26")
    assert parse_qs(urlsplit(url).query) == {"prompt": [text], "folder": [folder]}
    assert output.claude_url("a/b") == "claude://code/new?prompt=a%2Fb"


def test_claude_output_opens_draft_without_pasting(monkeypatch):
    opener = Mock()
    paste = Mock()
    monkeypatch.setattr(output, "open_url", opener)

    assert output.deliver("hello", Config(output_target="claude"), paste, Mock(), Mock()) == (
        True, "Claude draft opened", False)
    opener.assert_called_once_with("claude://code/new?prompt=hello", True)
    paste.assert_not_called()


def test_claude_open_failure_falls_back_to_paste(monkeypatch, capsys):
    opener = Mock(side_effect=OSError("no handler"))
    paste = Mock(return_value=True)
    monkeypatch.setattr(output, "open_url", opener)
    cfg = Config(output_target="claude", paste_keys="shift+insert", restore_clipboard=False)

    assert output.deliver("hello", cfg, paste, Mock(), Mock()) == (True, "could not open Claude - pasted", True)
    paste.assert_called_once_with("hello", "shift+insert", False)
    assert "[warning]" in capsys.readouterr().out


def test_long_encoded_url_falls_back_without_truncation(monkeypatch):
    opener = Mock()
    paste = Mock(return_value=True)
    monkeypatch.setattr(output, "open_url", opener)
    text = "é" * 400

    assert output.deliver(text, Config(output_target="claude"), paste, Mock(), Mock()) == (
        True, "Claude link too long - pasted", True)
    opener.assert_not_called()
    paste.assert_called_once_with(text, "ctrl+v", True)


def test_default_output_pastes(monkeypatch):
    opener = Mock()
    paste = Mock(return_value=True)
    monkeypatch.setattr(output, "open_url", opener)

    assert output.deliver("hello", Config(), paste, Mock(), Mock()) == (True, "", True)
    paste.assert_called_once_with("hello", "ctrl+v", True)
    opener.assert_not_called()


def test_windows_url_handler(monkeypatch):
    startfile = Mock()
    registry = MagicMock()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(output.sys, "platform", "win32")
    monkeypatch.setattr(output.os, "startfile", startfile, raising=False)
    url = output.claude_url("hello")
    output.open_url(url)
    registry.OpenKey.assert_called_once_with(registry.HKEY_CLASSES_ROOT, "claude")
    key = registry.OpenKey.return_value.__enter__.return_value
    registry.QueryValueEx.assert_called_once_with(key, "URL Protocol")
    startfile.assert_called_once_with(url)


def test_non_windows_handler_failure_falls_back(monkeypatch):
    monkeypatch.setattr(output.sys, "platform", "linux")
    opener = Mock(return_value=False)
    monkeypatch.setattr(output.webbrowser, "open", opener)
    paste = Mock(return_value=False)

    assert output.deliver("hello", Config(output_target="claude"), paste, Mock(), Mock()) == (
        False, "could not open Claude - clipboard locked", False)
    opener.assert_called_once_with(output.claude_url("hello"))
    paste.assert_called_once_with("hello", "ctrl+v", True)


@pytest.mark.parametrize("missing_key", [True, False])
def test_windows_missing_protocol_falls_back_without_launching(monkeypatch, missing_key):
    registry = MagicMock()
    if missing_key:
        registry.OpenKey.side_effect = FileNotFoundError
    else:
        registry.QueryValueEx.side_effect = FileNotFoundError
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(output.sys, "platform", "win32")
    startfile = Mock()
    monkeypatch.setattr(output.os, "startfile", startfile, raising=False)
    paste = Mock(return_value=True)

    assert output.deliver("hello", Config(output_target="claude"), paste, Mock(), Mock()) == (
        True, "could not open Claude - pasted", True)
    assert registry.OpenKey.call_args_list == [
        call(registry.HKEY_CLASSES_ROOT, "claude"),
        call(registry.HKEY_CURRENT_USER, r"Software\Classes\claude"),
    ]
    startfile.assert_not_called()
    paste.assert_called_once_with("hello", "ctrl+v", True)


@pytest.mark.parametrize("text, warning", [
    ("hello", "could not open Claude"),
    ("é" * 400, "Claude link too long"),
])
@pytest.mark.parametrize("session_result", [
    (True, "typed: hello"),
    (True, "no session - copied"),
    (False, "clipboard locked"),
])
def test_claude_fallback_uses_voice_session(monkeypatch, text, warning, session_result):
    opener = Mock(side_effect=OSError("no handler"))
    monkeypatch.setattr(output, "open_url", opener)
    paste = Mock()
    copy = Mock()
    session = Mock(return_value=session_result)
    cfg = Config(output_target="claude", voice_target="claude")

    assert output.deliver(text, cfg, paste, copy, session, voice=True, send=True) == (
        session_result[0], f"{warning} - {session_result[1]}", False)
    session.assert_called_once_with(text, True)
    paste.assert_not_called()
    copy.assert_not_called()


def test_claude_success_skips_voice_session(monkeypatch):
    monkeypatch.setattr(output, "open_url", Mock())
    paste, copy, session = Mock(), Mock(), Mock()
    cfg = Config(output_target="claude", voice_target="claude")

    assert output.deliver("hello", cfg, paste, copy, session, voice=True, send=True) == (
        True, "Claude draft opened", False)
    session.assert_not_called()
    paste.assert_not_called()
    copy.assert_not_called()


def test_normal_voice_session_takes_priority(monkeypatch):
    opener = Mock()
    monkeypatch.setattr(output, "open_url", opener)
    paste, copy = Mock(), Mock()
    session = Mock(return_value=(True, "typed: hello"))
    cfg = Config(voice_target="claude")

    assert output.deliver("hello", cfg, paste, copy, session, voice=True, copy_only=True) == (
        True, "typed: hello", False)
    session.assert_called_once_with("hello", False)
    paste.assert_not_called()
    copy.assert_not_called()
    opener.assert_not_called()


def test_manual_dictation_falls_back_to_foreground_with_voice_target(monkeypatch):
    monkeypatch.setattr(output, "open_url", Mock(side_effect=OSError))
    paste = Mock(return_value=True)
    session = Mock()
    cfg = Config(output_target="claude", voice_target="claude")

    assert output.deliver("hello", cfg, paste, Mock(), session) == (
        True, "could not open Claude - pasted", True)
    paste.assert_called_once_with("hello", "ctrl+v", True)
    session.assert_not_called()


@pytest.mark.parametrize("target", ["paste", "claude"])
def test_copy_modifier_bypasses_output(monkeypatch, target):
    opener = Mock()
    monkeypatch.setattr(output, "open_url", opener)
    paste, session = Mock(), Mock()
    copy = Mock(return_value=True)

    assert output.deliver("hello", Config(output_target=target), paste, copy, session,
                          copy_only=True) == (True, "copied", False)
    copy.assert_called_once_with("hello")
    opener.assert_not_called()
    paste.assert_not_called()
    session.assert_not_called()


@pytest.mark.parametrize("missing_key", [True, False])
def test_windows_user_protocol_is_accepted(monkeypatch, missing_key):
    registry = MagicMock()
    if missing_key:
        registry.OpenKey.side_effect = [FileNotFoundError, registry.OpenKey.return_value]
    else:
        registry.QueryValueEx.side_effect = [FileNotFoundError, ("", 1)]
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(output.sys, "platform", "win32")
    startfile = Mock()
    monkeypatch.setattr(output.os, "startfile", startfile, raising=False)

    url = output.claude_url("hello")
    output.open_url(url)

    assert registry.OpenKey.call_count == 2
    registry.OpenKey.assert_called_with(registry.HKEY_CURRENT_USER, r"Software\Classes\claude")
    startfile.assert_called_once_with(url)


@pytest.mark.parametrize("launch_ok", [True, False])
def test_windows_protocol_check_can_be_disabled(monkeypatch, launch_ok):
    registry = MagicMock()
    registry.OpenKey.side_effect = FileNotFoundError
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(output.sys, "platform", "win32")
    startfile = Mock(side_effect=None if launch_ok else OSError)
    monkeypatch.setattr(output.os, "startfile", startfile, raising=False)
    paste = Mock(return_value=True)
    cfg = Config(output_target="claude", claude_protocol_check=False)

    result = output.deliver("hello", cfg, paste, Mock(), Mock())

    registry.OpenKey.assert_not_called()
    startfile.assert_called_once_with(output.claude_url("hello"))
    if launch_ok:
        assert result == (True, "Claude draft opened", False)
        paste.assert_not_called()
    else:
        assert result == (True, "could not open Claude - pasted", True)
        paste.assert_called_once_with("hello", "ctrl+v", True)


def test_app_rule_ignores_case_and_unknown_programs():
    rules = {"WindowsTerminal.exe": {"paste_keys": "shift+insert"}}
    assert output.app_rule(rules, "windowsterminal.EXE") == {"paste_keys": "shift+insert"}
    assert output.app_rule(rules, "code.exe") == {}
    assert output.app_rule(rules, None) == {}


def test_deliver_uses_paste_keys_for_foreground_app(monkeypatch):
    monkeypatch.setattr(output, "foreground_process", lambda: "WindowsTerminal.exe")
    paste, copy = Mock(return_value=True), Mock()
    cfg = Config(app_rules={"windowsterminal.exe": {"paste_keys": "shift+insert"}})

    assert output.deliver("hello", cfg, paste, copy, Mock()) == (True, "", True)
    paste.assert_called_once_with("hello", "shift+insert", True)
    copy.assert_not_called()


def test_deliver_uses_copy_only_for_foreground_app(monkeypatch):
    monkeypatch.setattr(output, "foreground_process", lambda: "NOTEPAD.EXE")
    paste, copy = Mock(), Mock(return_value=True)
    cfg = Config(app_rules={"notepad.exe": {"copy_only": True}})

    assert output.deliver("hello", cfg, paste, copy, Mock()) == (True, "copied", False)
    copy.assert_called_once_with("hello")
    paste.assert_not_called()


def test_deliver_uses_defaults_when_foreground_app_is_unreadable(monkeypatch):
    monkeypatch.setattr(output, "foreground_process", lambda: None)
    paste, copy = Mock(return_value=True), Mock()
    cfg = Config(
        paste_keys="ctrl+v",
        app_rules={"windowsterminal.exe": {"paste_keys": "shift+insert", "copy_only": True}},
    )

    assert output.deliver("hello", cfg, paste, copy, Mock()) == (True, "", True)
    paste.assert_called_once_with("hello", "ctrl+v", True)
    copy.assert_not_called()


def test_deliver_claude_fallback_uses_app_rule_paste_keys(monkeypatch):
    monkeypatch.setattr(output, "open_url", Mock(side_effect=OSError("no handler")))
    monkeypatch.setattr(output, "foreground_process", lambda: "WindowsTerminal.exe")
    paste = Mock(return_value=True)
    cfg = Config(
        output_target="claude",
        app_rules={"windowsterminal.exe": {"paste_keys": "shift+insert"}},
    )

    assert output.deliver("hello", cfg, paste, Mock(), Mock()) == (
        True, "could not open Claude - pasted", True)
    paste.assert_called_once_with("hello", "shift+insert", True)


def test_app_rules_leave_a_claude_draft_alone(monkeypatch):
    monkeypatch.setattr(output, "open_url", Mock())
    monkeypatch.setattr(output, "foreground_process", lambda: "notepad.exe")
    copy = Mock()
    cfg = Config(output_target="claude", app_rules={"notepad.exe": {"copy_only": True}})

    assert output.deliver("hello", cfg, Mock(), copy, Mock()).label == "Claude draft opened"
    copy.assert_not_called()


def test_foreground_process_reads_basename_and_closes_handle(monkeypatch):
    from whisperkey.platform import monitors

    u32, k32 = Mock(), Mock()
    u32.GetForegroundWindow.return_value = 0x100

    def write_pid(_hwnd, pid_ref):
        pid_ref._obj.value = 42
        return 7

    def write_path(_handle, _flags, buf, size_ref):
        path = r"C:\Program Files\WindowsApps\WindowsTerminal.exe"
        buf.value = path
        size_ref._obj.value = len(path)
        return 1

    u32.GetWindowThreadProcessId.side_effect = write_pid
    k32.OpenProcess.return_value = 0x200
    k32.QueryFullProcessImageNameW.side_effect = write_path
    monkeypatch.setattr(monitors, "_user32", u32)
    monkeypatch.setattr(monitors, "_kernel32", k32)

    assert monitors.foreground_process() == "WindowsTerminal.exe"
    k32.OpenProcess.assert_called_once_with(monitors.PROCESS_QUERY_LIMITED_INFORMATION, False, 42)
    k32.CloseHandle.assert_called_once_with(0x200)


def test_foreground_process_is_none_when_the_program_cannot_be_opened(monkeypatch):
    from whisperkey.platform import monitors

    monkeypatch.setattr(monitors, "_kernel32", Mock(OpenProcess=Mock(return_value=None)))
    assert monitors.foreground_process() is None
