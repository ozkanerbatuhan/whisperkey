import sys
from pathlib import Path
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.config import Config  # noqa: E402
from whisperkey.hotkeys import (  # noqa: E402
    Hotkeys,
    check_hotkey,
    conflicts,
    copy_only_modifier,
    format_hotkey,
    pretty,
    split_hotkey,
)


def test_format_orders_modifiers():
    assert format_hotkey(["shift", "ctrl", "f9"]) == "ctrl+shift+f9"
    assert format_hotkey(["f9"]) == "f9"


def test_format_normalizes_sides_and_repeats():
    assert format_hotkey(["left ctrl", "right ctrl", "a"]) == "ctrl+a"
    assert format_hotkey(["alt gr", "left shift", "space"]) == "alt+shift+space"


def test_split_returns_main_key_last():
    assert split_hotkey("ctrl+shift+f9") == (["ctrl", "shift"], "f9")
    assert split_hotkey("f9") == ([], "f9")
    assert split_hotkey("ctrl") == (["ctrl"], "")


def test_split_normalizes_side_aliased_modifiers():
    assert split_hotkey("left ctrl+space") == (["ctrl"], "space")
    assert split_hotkey("alt gr+left shift+f9") == (["alt", "shift"], "f9")
    assert split_hotkey("left ctrl") == (["ctrl"], "")
    assert split_hotkey("left ctrl+right ctrl+space") == (["ctrl"], "space")


def test_bare_letter_is_rejected():
    # the talk key is swallowed globally: a bare letter would kill typing it
    assert check_hotkey("a") is not None
    assert check_hotkey("7") is not None
    assert check_hotkey("ctrl+a") is None
    assert check_hotkey("f9") is None
    assert check_hotkey("") is not None
    assert check_hotkey("ctrl") is not None


def test_bare_typing_keys_are_rejected():
    for key in (".", "-", "?", "İ", "space", "Enter", " TAB ", "backspace"):
        assert check_hotkey(key) is not None, key


def test_modified_typing_keys_and_standalone_controls_are_allowed():
    for key in ("ctrl+.", "alt+-", "shift+space", "ctrl+enter", "f9", "play/pause media"):
        assert check_hotkey(key) is None, key


def test_two_main_keys_are_rejected():
    # split_hotkey keeps only the last one, so the first key would be lost
    assert check_hotkey("ctrl+f9+f10") is not None
    assert check_hotkey("f9+f10") is not None


def test_empty_parts_are_rejected():
    assert check_hotkey("+f9") is not None
    assert check_hotkey("ctrl++f9") is not None


def test_one_main_key_with_modifiers_still_passes():
    assert check_hotkey("ctrl+shift+f9") is None
    assert check_hotkey("alt+f10") is None


def test_validation_recognizes_modifier_aliases():
    assert check_hotkey("left ctrl+space") is None
    assert check_hotkey("right shift") is not None
    assert check_hotkey("left ctrl+f9+f10") is not None


def test_talk_hotkey_rejects_typing_and_reserved_shortcuts():
    for key in ("shift+a", "left shift+7", "shift+İ", "shift+space", "ctrl+c",
                "ctrl+v", "ctrl+x", "ctrl+z", "alt+tab", "alt+f4"):
        assert check_hotkey(key, paste_keys="shift+insert") is not None, key
    assert check_hotkey("shift+a") is None
    assert check_hotkey("ctrl+c") is None


def test_talk_hotkey_rejects_the_configured_paste_shortcut():
    assert check_hotkey("insert+left shift", paste_keys="Shift + Insert") is not None
    assert check_hotkey("shift+insert", paste_keys="ctrl+v") is None
    assert check_hotkey("ctrl+shift+v", paste_keys="shift+ctrl+v") is not None


def test_talk_hotkey_keeps_unreserved_shortcuts():
    for key in ("ctrl+a", "ctrl+space", "f4", "f9", "shift+f9", "ctrl+f4", "alt+f9", "ctrl+shift+a"):
        assert check_hotkey(key, paste_keys="ctrl+v") is None, key


def test_pretty_reads_like_a_shortcut():
    assert pretty("ctrl+shift+f9") == "Ctrl + Shift + F9"
    assert pretty("ctrl+alt+f9") == "Ctrl + Alt + F9"
    assert pretty("alt+tab") == "Alt + Tab"
    assert pretty("shift+end") == "Shift + End"
    assert pretty("ctrl+del") == "Ctrl + Del"
    assert pretty("ctrl+a") == "Ctrl + A"
    assert pretty("ctrl+page down") == "Ctrl + Page Down"
    assert pretty("windows+print screen") == "Windows + Print Screen"
    assert pretty("shift+esc") == "Shift + Esc"
    assert pretty("f9") == "F9"
    assert pretty("f24") == "F24"
    assert pretty("") == "-"


def test_copy_modifier_follows_the_setting():
    # the setting used to be ignored: Ctrl was hard-coded
    assert copy_only_modifier("f9", "ctrl") == "ctrl"
    assert copy_only_modifier("f9", "alt") == "alt"
    assert copy_only_modifier("f9", "Right Shift") == "shift"


def test_copy_modifier_off_when_empty():
    assert copy_only_modifier("f9", "") is None
    assert copy_only_modifier("f9", None) is None


def test_copy_modifier_off_when_part_of_the_talk_key():
    # held on every press, so it cannot also mean "copy"
    assert copy_only_modifier("ctrl+f9", "ctrl") is None
    assert copy_only_modifier("alt+shift+f9", "left alt") is None
    assert copy_only_modifier("f9", "f9") is None
    assert copy_only_modifier("ctrl+f9", "alt") == "alt"


def test_copy_modifier_off_for_side_aliased_talk_modifier():
    assert copy_only_modifier("left ctrl+space", "ctrl") is None
    assert copy_only_modifier("left ctrl+space", "right ctrl") is None
    assert copy_only_modifier("alt gr+f9", "alt") is None
    assert copy_only_modifier("left ctrl+space", "alt") == "alt"


def test_conflicts_ignore_empty_shortcuts():
    assert conflicts(Config()) == []


def test_conflicts_normalize_case_and_modifier_order():
    cfg = Config(hotkey="Ctrl+F9", lang_key="ctrl+f9",
                 tts_prev_key="shift+ctrl+f8", tts_next_key="ctrl+shift+f8")
    assert conflicts(cfg) == [
        "hotkey and lang_key both use ctrl+f9",
        "tts_prev_key and tts_next_key both use ctrl+shift+f8",
    ]


def test_conflicts_report_each_pair_once():
    cfg = Config(hotkey="f9", repaste_key="f9", tts_key="f9")
    assert conflicts(cfg) == [
        "hotkey and repaste_key both use f9",
        "hotkey and tts_key both use f9",
        "repaste_key and tts_key both use f9",
    ]


def test_bind_uses_defaults_for_bad_required_keys_and_disables_bad_optional_keys(
    monkeypatch, capsys
):
    cfg = Config(hotkey="f99", lang_key="pagedwn", repaste_key="ctrl+f8",
                 tts_key="f7", tts_prev_key="f98", tts_next_key="f6")
    down, up, cancel, language, repaste, read, previous, next_chapter = [Mock() for _ in range(8)]
    keyboard = Mock()
    invalid = {"f99", "pagedwn", "f98"}

    def parse(shortcut):
        if shortcut in invalid:
            raise ValueError(f"unknown key: {shortcut}")
        return (((1,),),)

    def bind_key(key, callback, *, suppress):
        parse(key)

    keyboard.parse_hotkey.side_effect = parse
    keyboard.on_press_key.side_effect = bind_key
    keyboard.on_release_key.side_effect = bind_key
    keyboard.add_hotkey.side_effect = bind_key
    monkeypatch.setattr("whisperkey.hotkeys.keyboard", keyboard)
    keys = Hotkeys(cfg, down, up, cancel, language, repaste, lambda: {
        cfg.tts_key: read, cfg.tts_prev_key: previous, cfg.tts_next_key: next_chapter,
    })

    keys.bind()

    assert cfg.hotkey == "f9"
    keyboard.on_press_key.assert_any_call("f9", keys._down_guard, suppress=True)
    assert keyboard.on_press_key.call_args.args[0] == "esc"
    assert keyboard.on_press_key.call_args.kwargs == {"suppress": False}
    assert keyboard.add_hotkey.call_args_list == [
        call("f10", language, suppress=True), call("ctrl+f8", repaste, suppress=True),
        call("f7", read, suppress=True), call("f6", next_chapter, suppress=True),
    ]
    assert cfg.tts_prev_key == ""
    warnings = capsys.readouterr().out
    assert all(f"[warning] {name}" in warnings for name in ("hotkey", "lang_key", "tts_prev_key"))


def _talk_keys(monkeypatch, hotkey, held=()):
    """Hotkeys bound with a fake keyboard; `held` is the set of keys 'pressed'."""
    cfg = Config(hotkey=hotkey)
    down, up, cancel, language, repaste = [Mock() for _ in range(5)]
    keyboard = Mock()
    keyboard.parse_hotkey.return_value = (((1,),),)
    keyboard.is_pressed.side_effect = lambda name: name in held
    monkeypatch.setattr("whisperkey.hotkeys.keyboard", keyboard)
    keys = Hotkeys(cfg, down, up, cancel, language, repaste)
    keys.bind()
    return keys, keyboard, down, up


def test_main_key_passes_when_modifiers_are_not_held(monkeypatch):
    keys, keyboard, down, up = _talk_keys(monkeypatch, "ctrl+space")
    keyboard.on_press_key.assert_any_call("space", keys._down_guard, suppress=True)
    keyboard.on_release_key.assert_called_once_with("space", keys._up_guard, suppress=True)

    # typing a space without Ctrl: both the press and the release reach the app
    assert keys._down_guard(Mock()) is True
    assert keys._up_guard(Mock()) is True
    down.assert_not_called()
    up.assert_not_called()


def test_full_combination_is_swallowed(monkeypatch):
    keys, _, down, up = _talk_keys(monkeypatch, "ctrl+space", held={"ctrl"})
    assert keys._down_guard(Mock()) is None
    down.assert_called_once_with()
    assert keys._up_guard(Mock()) is None
    up.assert_called_once_with()


def test_ctrl_released_before_space_still_swallows_the_release(monkeypatch):
    held = {"ctrl"}
    keys, _, down, up = _talk_keys(monkeypatch, "ctrl+space", held=held)
    assert keys._down_guard(Mock()) is None
    held.clear()  # the user lets go of Ctrl first
    assert keys._up_guard(Mock()) is None
    down.assert_called_once_with()
    up.assert_called_once_with()


def test_side_aliased_talk_key_requires_the_modifier(monkeypatch):
    assert check_hotkey("left ctrl+space", paste_keys="ctrl+v") is None
    held = set()
    keys, _, down, up = _talk_keys(monkeypatch, "left ctrl+space", held=held)

    assert keys._down_guard(Mock()) is True
    assert keys._up_guard(Mock()) is True
    down.assert_not_called()
    up.assert_not_called()

    held.add("ctrl")
    assert keys._down_guard(Mock()) is None
    down.assert_called_once_with()
    assert keys._up_guard(Mock()) is None
    up.assert_called_once_with()


def test_passed_press_stays_passed_when_ctrl_is_pressed_mid_hold(monkeypatch):
    held = set()
    keys, _, down, up = _talk_keys(monkeypatch, "ctrl+space", held=held)
    assert keys._down_guard(Mock()) is True
    held.add("ctrl")  # auto-repeat arrives while Ctrl is now down
    assert keys._down_guard(Mock()) is True
    held.clear()
    assert keys._up_guard(Mock()) is True
    down.assert_not_called()
    up.assert_not_called()


def test_release_without_a_seen_press_passes_and_reports_nothing(monkeypatch):
    keys, _, down, up = _talk_keys(monkeypatch, "ctrl+space")
    assert keys._up_guard(Mock()) is True
    up.assert_not_called()


def test_bare_f9_stays_suppressed(monkeypatch):
    keys, _, down, up = _talk_keys(monkeypatch, "f9")
    assert keys._down_guard(Mock()) is None
    assert keys._up_guard(Mock()) is None
    down.assert_called_once_with()
    up.assert_called_once_with()
