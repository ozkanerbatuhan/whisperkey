import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.config import Config  # noqa: E402
from whisperkey.hotkeys import (  # noqa: E402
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
