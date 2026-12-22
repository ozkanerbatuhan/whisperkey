from whisperkey.subtitles import format_subtitles


def test_srt_rounding_and_numbering():
    segments = [(59.9999, 62.5, " Hello\n\nworld "), (64, 65, " "), (3600, 3601, "Bye")]
    assert format_subtitles(segments, "srt") == (
        "1\n00:01:00,000 --> 00:01:02,500\nHello world\n\n"
        "2\n01:00:00,000 --> 01:00:01,000\nBye\n\n"
    )


def test_vtt_escapes_markup_and_keeps_short_cues():
    assert format_subtitles([(1, 1.0001, "A & <B>")], "vtt") == (
        "WEBVTT\n\n00:00:01.000 --> 00:00:01.001\nA &amp; &lt;B&gt;\n\n"
    )


def test_empty_subtitles():
    assert format_subtitles([], "srt") == ""
    assert format_subtitles([], "vtt") == "WEBVTT\n\n"
