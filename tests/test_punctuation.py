import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.punctuation import spoken_punctuation  # noqa: E402


def test_marks_replace_automatic_punctuation():
    assert spoken_punctuation("Hello, comma. Next full stop.", "en") == "Hello, Next."
    assert spoken_punctuation("Really. Question mark?", "en") == "Really?"
    assert spoken_punctuation("Really? Question mark.", "en") == "Really?"
    assert spoken_punctuation("Done period", "en") == "Done."
    assert spoken_punctuation("Merhaba, VİRGÜL. Son nokta.", "tr") == "Merhaba, Son."
    assert spoken_punctuation("Nasıl soru işareti", "tr") == "Nasıl?"
    assert spoken_punctuation("Bugün nasılsın? Soru işareti. Yeni satır. İyiyim! Nokta.", "tr") == "Bugün nasılsın?\nİyiyim."
    assert spoken_punctuation("Xin chào, dấu phẩy. Bạn khỏe không, dấu chấm hỏi. Tốt, dấu chấm.", "vi") == "Xin chào, Bạn khỏe không? Tốt."


@pytest.mark.parametrize(("text", "expected"), [
    ("Great exclamation mark.", "Great!"),
    ("Great! Exclamation point.", "Great!"),
    ("Wait. Colon. Then", "Wait: Then"),
    ("First, semicolon. Second", "First; Second"),
    ("Note: colon.", "Note:"),
    ("First; semicolon", "First;"),
    ("The colon is part of the body.", "The colon is part of the body."),
])
def test_english_spoken_marks(text, expected):
    assert spoken_punctuation(text, "en") == expected


def test_breaks_preserve_sentence_endings():
    assert spoken_punctuation("One. New line. Two new paragraph", "en") == "One.\nTwo\n\n"
    assert spoken_punctuation("Bir YENİ SATIR, iki yeni paragraf.", "tr") == "Bir\niki\n\n"
    assert spoken_punctuation("Dòng một xuống dòng. Dòng hai xuống đoạn. Đoạn mới", "vi") == "Dòng một\nDòng hai\n\nĐoạn mới"
    assert spoken_punctuation("New line.", "en") == "\n"


def test_leave_ordinary_words_and_other_languages_alone():
    text = "A period of time, a new line of work and a subcommand."
    assert spoken_punctuation(text, "en") == text
    assert spoken_punctuation("Bu nokta önemli.", "tr") == "Bu nokta önemli."
    assert spoken_punctuation("tôi thích dấu ấn của bạn", "vi") == "tôi thích dấu ấn của bạn"
    assert spoken_punctuation("comma", "tr") == "comma"
    assert spoken_punctuation("comma", "fr") == "comma"
