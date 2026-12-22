"""Render timed Whisper segments without loading a model."""

from html import escape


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
        first = max(0, round(start * 1000))
        last = max(first + 1, round(end * 1000))
        timing = f"{_timestamp(first, separator)} --> {_timestamp(last, separator)}"
        prefix = "" if vtt else f"{len(cues) + 1}\n"
        if vtt:
            text = escape(text, quote=False)
        cues.append(f"{prefix}{timing}\n{text}\n\n")
    return ("WEBVTT\n\n" if vtt else "") + "".join(cues)
