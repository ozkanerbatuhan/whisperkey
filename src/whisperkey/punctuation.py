"""Opt-in punctuation for dictated text, using the transcript language."""

import re

MARKS = {
    "az": {
        "vergül": ",",
        "nöqtə": ".",
        "sual işarəsi": "?",
        "yeni sətir": "\n",
        "yeni abzas": "\n\n",
    },
    "en": {
        "comma": ",",
        "period": ".",
        "full stop": ".",
        "question mark": "?",
        "exclamation mark": "!",
        "exclamation point": "!",
        "colon": ":",
        "semicolon": ";",
        "new line": "\n",
        "new paragraph": "\n\n",
    },
    "tr": {
        "virgül": ",",
        "nokta": ".",
        "iki nokta": ":",
        "noktalı virgül": ";",
        "üç nokta": "...",
        "soru işareti": "?",
        "yeni satır": "\n",
        "yeni paragraf": "\n\n",
    },
    "vi": {
        "dấu chấm hỏi": "?",
        "dấu phẩy": ",",
        "dấu chấm": ".",
        "xuống đoạn": "\n\n",
        "xuống dòng": "\n",
    },
}


def spoken_punctuation(text: str, language: str) -> str:
    """Use punctuation or the end of the transcript as evidence of a pause."""
    table = MARKS.get(language)
    if not table:
        return text

    # Use group indices instead of lowercasing Turkish dotted and dotless I.
    # Sort longest first so multi-word phrases win regardless of table order.
    words = sorted(table, key=len, reverse=True)
    choices = "|".join(f"({re.escape(word)})" for word in words)
    pattern = re.compile(rf"(?<!\w)(?:{choices})(?:[.,!?:;]+|(?=\s*$))", re.IGNORECASE)
    parts = []
    start = 0
    for match in pattern.finditer(text):
        mark = table[words[match.lastindex - 1]]
        before = text[start:match.start()].rstrip(" \t")
        start = match.end()
        if mark.startswith("\n"):
            # Keep sentence punctuation before a break, but not indentation from Whisper.
            while start < len(text) and text[start] in " \t":
                start += 1
        else:
            # The spoken mark wins over the one Whisper chose: "Really? Question mark." has one "?".
            before = before.rstrip(".,!?:;")
        parts.extend((before, mark))
    return "".join(parts) + text[start:]
