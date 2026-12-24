"""Render timed Whisper segments without loading a model."""

from html import escape
from unicodedata import east_asian_width

MAX_CUE_SECONDS = 7
MAX_CUE_CHARS = 84
MAX_LINE_CHARS = MAX_CUE_CHARS // 2
PAUSE_SECONDS = 1
SENTENCE_END = (".", "!", "?", "。", "！", "？")
# CJK glyphs render about twice as wide as Latin ones, so a 42-column
# line holds roughly 21 of them.
CLOSING_MARKS = "、，。！？：；）」』】〕〉》"
BREAK_AFTER = "，、。"


def _is_wide(char):
    return east_asian_width(char) in "WF"


def _display_width(text):
    return sum(2 if _is_wide(char) else 1 for char in text)


def _wrap_unspaced(text):
    """Break a spaceless cue near its middle, preferring punctuation."""
    total = _display_width(text)
    if total <= MAX_LINE_CHARS:
        return text
    widths, running = [], 0
    for char in text:
        running += _display_width(char)
        widths.append(running)
    # Only break next to a wide character: a Latin word or a URL stays whole.
    candidates = [
        index for index in range(1, len(text))
        if text[index] not in CLOSING_MARKS
        and (_is_wide(text[index - 1]) or _is_wide(text[index]))
    ]
    if not candidates:
        return text
    # A break right after punctuation near the middle reads best; allow it
    # to win over the exact middle within a quarter of the line width.
    punctuated = [i for i in candidates if text[i - 1] in BREAK_AFTER]
    near = [i for i in punctuated if abs(widths[i - 1] - total / 2) <= MAX_LINE_CHARS / 4]
    pool = near or candidates
    split = min(pool, key=lambda index: abs(widths[index - 1] - total / 2))
    return text[:split] + "\n" + text[split:]


def _word_cues(words):
    start = end = 0.0
    text = ""
    for first, last, word in words:
        if not word.strip():
            continue
        if text and (
            text.rstrip().rstrip("”’\"')]").endswith(SENTENCE_END)
            or first - end >= PAUSE_SECONDS
            or last - start > MAX_CUE_SECONDS
            or len((text + word).strip()) > MAX_CUE_CHARS
        ):
            yield start, end, text
            text = ""
        if not text:
            start = first
        text += word
        end = last
    if text:
        yield start, end, text


def build_cues(segments, word_groups, audio_sec: float):
    """Split on words across model segments, retaining segments without word timings."""
    cues = []
    words = []
    for index, segment in enumerate(segments):
        group = word_groups[index] if index < len(word_groups) else []
        if group:
            words.extend(group)
        else:
            cues.extend(_word_cues(words))
            words.clear()
            cues.append(segment)
    cues.extend(_word_cues(words))
    # Model timestamps sometimes extend beyond the audio. Keep the text while leaving
    # room for the formatter's minimum one-millisecond cue.
    if audio_sec <= 0:
        return []
    return [
        (min(start, max(0.0, audio_sec - 0.001)), min(end, audio_sec), text)
        for start, end, text in cues
    ]


def _timestamp(ms: int, separator: str) -> str:
    seconds, millis = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{millis:03}"


def format_subtitles(segments, fmt: str) -> str:
    """Keep the model's cue boundaries, skipping empty segments."""
    if fmt not in ("srt", "vtt"):
        raise ValueError("expected srt or vtt")
    vtt = fmt == "vtt"
    separator = "." if vtt else ","
    cues = []
    for start, end, text in segments:
        # A blank line would end the cue early.
        text = " ".join(text.split())
        if not text:
            continue
        if len(text) > MAX_LINE_CHARS or (" " not in text and _display_width(text) > MAX_LINE_CHARS):
            spaces = [index for index, char in enumerate(text) if char == " "]
            if spaces:
                split = min(spaces, key=lambda index: abs(index - (len(text) - 1) / 2))
                text = text[:split] + "\n" + text[split + 1:]
            else:
                text = _wrap_unspaced(text)
        first = max(0, round(start * 1000))
        last = max(first + 1, round(end * 1000))
        timing = f"{_timestamp(first, separator)} --> {_timestamp(last, separator)}"
        prefix = "" if vtt else f"{len(cues) + 1}\n"
        if vtt:
            text = escape(text, quote=False)
        cues.append(f"{prefix}{timing}\n{text}\n\n")
    return ("WEBVTT\n\n" if vtt else "") + "".join(cues)
