"""Render timed Whisper segments without loading a model."""

from html import escape
from unicodedata import east_asian_width

from .reading import NO_SPACE_SENTENCE_ENDINGS, drop_hallucinations, replacement_rule

MAX_CUE_SECONDS = 7
MAX_CUE_CHARS = 84
MAX_LINE_CHARS = MAX_CUE_CHARS // 2
PAUSE_SECONDS = 1
SENTENCE_END = tuple(".!?" + NO_SPACE_SENTENCE_ENDINGS)
# CJK glyphs render about twice as wide as Latin ones, so a 42-column
# line holds roughly 21 of them.
CLOSING_MARKS = "、，。！？：；）」』】〕〉》"
BREAK_AFTER = "，、。"


def _is_wide(char):
    return east_asian_width(char) in "WF"


def _display_width(text):
    return sum(2 if _is_wide(char) else 1 for char in text)


def _prefix_widths(text):
    widths, running = [], 0
    for char in text:
        running += _display_width(char)
        widths.append(running)
    return widths


def _wrap_unspaced(text, widths=None):
    """Break a wide-character cue near its middle, preferring punctuation."""
    widths = _prefix_widths(text) if widths is None else widths
    total = widths[-1] if widths else 0
    if total <= MAX_LINE_CHARS:
        return text
    # Only break next to a wide character: a Latin word or a URL stays whole.
    candidates = [
        index for index in range(1, len(text))
        if text[index] != " "
        and text[index - 1] != " "
        and text[index] not in CLOSING_MARKS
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


def _has_overwide_token(text):
    return any(
        _display_width(token) > MAX_LINE_CHARS and any(_is_wide(char) for char in token)
        for token in text.split(" ")
    )


def _wrap_cue(text):
    """Wrap a cue into at most two lines using display width."""
    widths = _prefix_widths(text)
    total = widths[-1] if widths else 0
    if total <= MAX_LINE_CHARS:
        return text
    spaces = [index for index in range(1, len(text) - 1) if text[index] == " "]
    if spaces:
        split = min(
            spaces,
            key=lambda index: abs(widths[index - 1] - (total - widths[index])),
        )
        space_max = max(widths[split - 1], total - widths[split])
        if space_max <= MAX_LINE_CHARS or not _has_overwide_token(text):
            return text[:split] + "\n" + text[split + 1:]
        wrapped = _wrap_unspaced(text, widths)
        if "\n" in wrapped and max(_display_width(line) for line in wrapped.split("\n")) < space_max:
            return wrapped
        return text[:split] + "\n" + text[split + 1:]
    return _wrap_unspaced(text, widths)


def _ends_sentence(text, next_word):
    bare = text.rstrip().rstrip("”’\"')]")
    if bare.endswith(".") and not bare.endswith("..."):
        from .reading import period_ends_sentence

        return period_ends_sentence(text, next_word)
    return bare.endswith(SENTENCE_END)


def _word_cues(words):
    start = end = 0.0
    text = ""
    for first, last, word in words:
        if not word.strip():
            continue
        if text and (
            first - end >= PAUSE_SECONDS
            or last - start > MAX_CUE_SECONDS
            or _ends_sentence(text, word)
            or _display_width((text + word).strip()) > MAX_CUE_CHARS
        ):
            yield start, end, text
            text = ""
        if not text:
            start = first
        text += word
        end = last
    if text:
        yield start, end, text


def _units(segments, word_groups):
    for index, segment in enumerate(segments):
        group = word_groups[index] if index < len(word_groups) else []
        if group:
            for word in group:
                yield (*word, True)
        else:
            yield (*segment, False)


def _clean_units(units, replacements):
    """Match once over the whole transcript, before pauses can split a phrase."""
    text = drop_hallucinations("".join(unit[2] for unit in units))
    matches = iter(())
    if replacements:
        pattern, replace = replacement_rule(replacements)
        matches = pattern.finditer(text)
    match = next(matches, None)
    remaining = iter(units)
    offset = 0
    for start, end, token, timed in remaining:
        if offset >= len(text):
            break
        limit = offset + len(token)
        pieces = []
        while match and match.start() < limit:
            # A replacement inherits the first start and the last end, even
            # when it covers words from different model segments.
            while match.end() > limit:
                _, last, word, has_timing = next(remaining)
                limit += len(word)
                end = max(end, last)
                timed = timed and has_timing
            pieces.extend((text[offset:match.start()], replace(match)))
            offset = match.end()
            match = next(matches, None)
        pieces.append(text[offset:limit])
        yield start, end, "".join(pieces), timed
        offset = limit


def build_cues(segments, word_groups, audio_sec: float, *, replacements=None):
    """Split on words across segments. None keeps raw text, {} still drops phantom endings."""
    units = _units(segments, word_groups)
    if replacements is not None:
        units = _clean_units(list(units), replacements)
    cues = []
    words = []
    for start, end, text, timed in units:
        if timed:
            words.append((start, end, text))
        else:
            cues.extend(_word_cues(words))
            words.clear()
            cues.append((start, end, text))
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
        text = _wrap_cue(text)
        first = max(0, round(start * 1000))
        last = max(first + 1, round(end * 1000))
        timing = f"{_timestamp(first, separator)} --> {_timestamp(last, separator)}"
        prefix = "" if vtt else f"{len(cues) + 1}\n"
        if vtt:
            text = escape(text, quote=False)
        cues.append(f"{prefix}{timing}\n{text}\n\n")
    return ("WEBVTT\n\n" if vtt else "") + "".join(cues)
