import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey.punctuation import MARKS, spoken_punctuation  # noqa: E402


def test_marks_replace_automatic_punctuation():
    assert spoken_punctuation("Hello, comma. Next full stop.", "en") == "Hello, Next."
    assert spoken_punctuation("Really. Question mark?", "en") == "Really?"
    assert spoken_punctuation("Really? Question mark.", "en") == "Really?"
    assert spoken_punctuation("Done period", "en") == "Done."
    assert spoken_punctuation("Merhaba, VİRGÜL. Son nokta.", "tr") == "Merhaba, Son."
    assert spoken_punctuation("Nasıl soru işareti", "tr") == "Nasıl?"
    assert spoken_punctuation("Bugün nasılsın? Soru işareti. Yeni satır. İyiyim! Nokta.", "tr") == "Bugün nasılsın?\nİyiyim."
    assert spoken_punctuation("Xin chào, dấu phẩy. Bạn khỏe không, dấu chấm hỏi. Tốt, dấu chấm.", "vi") == "Xin chào, Bạn khỏe không? Tốt."
    assert spoken_punctuation("Salam, vergül. Necəsən? Sual işarəsi. Yaxşıyam, nöqtə.", "az") == "Salam, Necəsən? Yaxşıyam."


def test_breaks_preserve_sentence_endings():
    assert spoken_punctuation("One. New line. Two new paragraph", "en") == "One.\nTwo\n\n"
    assert spoken_punctuation("Bir YENİ SATIR, iki yeni paragraf.", "tr") == "Bir\niki\n\n"
    assert spoken_punctuation("Dòng một xuống dòng. Dòng hai xuống đoạn. Đoạn mới", "vi") == "Dòng một\nDòng hai\n\nĐoạn mới"
    assert spoken_punctuation("Bir. YENİ SƏTİR. İki yeni abzas", "az") == "Bir.\nİki\n\n"
    assert spoken_punctuation("New line.", "en") == "\n"


def test_leave_ordinary_words_and_other_languages_alone():
    text = "A period of time, a new line of work and a subcommand."
    assert spoken_punctuation(text, "en") == text
    assert spoken_punctuation("Bu nokta önemli.", "tr") == "Bu nokta önemli."
    assert spoken_punctuation("tôi thích dấu ấn của bạn", "vi") == "tôi thích dấu ấn của bạn"
    assert spoken_punctuation("Bu nöqtə vacibdir.", "az") == "Bu nöqtə vacibdir."
    assert spoken_punctuation("comma", "tr") == "comma"
    assert spoken_punctuation("comma", "fr") == "comma"


def test_english_exclamation_colon_and_semicolon():
    assert spoken_punctuation(
        "Watch out! Exclamation mark. Nice, exclamation point", "en"
    ) == "Watch out! Nice!"
    assert spoken_punctuation("Note: colon. First; semicolon. Second", "en") == "Note: First; Second"
    assert spoken_punctuation("Items: period. Next; comma. Done colon", "en") == "Items. Next, Done:"
    assert spoken_punctuation("Note: new line. First; new paragraph. Done", "en") == "Note:\nFirst;\n\nDone"
    assert spoken_punctuation("The colon is part of the body.", "en") == "The colon is part of the body."


def test_turkish_colon_semicolon_and_ellipsis():
    assert spoken_punctuation("Alacaklar iki nokta. Süt", "tr") == "Alacaklar: Süt"
    assert spoken_punctuation("Alacaklar, iki nokta? süt", "tr") == "Alacaklar: süt"
    assert spoken_punctuation("Alacaklar! İki nokta.", "tr") == "Alacaklar:"
    assert spoken_punctuation("Bir noktalı virgül. iki", "tr") == "Bir; iki"
    assert spoken_punctuation("Bir, noktalı virgül! İki", "tr") == "Bir; İki"
    assert spoken_punctuation("Bir noktalı virgül", "tr") == "Bir;"
    assert spoken_punctuation("Bekle üç nokta. Sonra", "tr") == "Bekle... Sonra"
    assert spoken_punctuation("Bekle? Üç nokta.", "tr") == "Bekle..."
    assert spoken_punctuation("Bekle üç nokta", "tr") == "Bekle..."
    assert spoken_punctuation("İki nokta önemli.", "tr") == "İki nokta önemli."


def test_longer_phrase_wins_regardless_of_table_order(monkeypatch):
    tr = MARKS["tr"]
    for ordered in (
        dict(sorted(tr.items(), key=lambda item: len(item[0]))),
        dict(reversed(tr.items())),
    ):
        monkeypatch.setitem(MARKS, "tr", ordered)
        assert spoken_punctuation("Alacaklar iki nokta. Süt", "tr") == "Alacaklar: Süt"
        assert spoken_punctuation("Bir noktalı virgül. iki", "tr") == "Bir; iki"
        assert spoken_punctuation("Bekle üç nokta. Sonra", "tr") == "Bekle... Sonra"
    # A shorter key sharing a start position must not preempt a longer one.
    monkeypatch.setitem(MARKS, "xx", {"a": ".", "a.b": "!"})
    assert spoken_punctuation("x a.b.", "xx") == "x!"
