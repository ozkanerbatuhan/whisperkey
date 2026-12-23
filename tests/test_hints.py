import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.hints import command_footer, seconds  # noqa: E402


def test_seconds_drops_a_trailing_zero_but_keeps_a_real_decimal():
    assert seconds(2.5) == "2.5"
    assert seconds(3.0) == "3"
    assert seconds(10) == "10"
    assert seconds(0.75) == "0.8"


def test_footer_uses_the_configured_silence_instead_of_a_fixed_one():
    assert command_footer(2.5, "").startswith("2.5 s of silence")
    assert command_footer(4.0, "").startswith("4 s of silence")
    assert command_footer(1.5, "").startswith("1.5 s of silence")
    assert "2.5 s" not in command_footer(4.0, "")


def test_footer_says_pasted_when_no_session_is_configured():
    text = command_footer(2.5, "")
    assert "pasted into the window that has focus" in text
    assert "AI session" not in text


def test_footer_says_typed_into_the_session_when_one_is_configured():
    text = command_footer(2.5, "~/.claude/last-session.json")
    assert "typed into the AI session that answered last" in text
    assert "pasted" not in text


def test_footer_keeps_the_pointer_to_settings_and_the_tray():
    for target in ("", "~/.claude/last-session.json"):
        text = command_footer(2.5, target)
        assert "Settings → Voice commands" in text
        assert "tray panel" in text
