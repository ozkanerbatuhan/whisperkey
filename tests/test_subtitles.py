from whisperkey.subtitles import build_cues, format_subtitles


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


def test_cue_limits_apply_across_model_segments():
    segments = [(0, 5, "The first"), (5, 9, " part. Then a pause")]
    groups = [[(0, 2, "The"), (2, 5, " first")],
              [(5, 7.2, " part."), (8.5, 9, " Then a pause")]]
    assert build_cues(segments, groups, 9) == [
        (0, 5, "The first"), (5, 7.2, " part."), (8.5, 9, " Then a pause"),
    ]


def test_cue_splits_at_pause_even_without_punctuation():
    words = [(0, 0.5, "Before"), (1.5, 2, " after")]
    assert build_cues([(0, 2, "Before after")], [words], 2) == [
        (0, 0.5, "Before"), (1.5, 2, " after"),
    ]


def test_cue_keeps_an_indivisible_long_word_whole():
    word = "a" * 85
    words = [(0, 1, word), (1, 2, " then")]
    assert build_cues([(0, 2, word + " then")], [words], 2) == [
        (0, 1, word), (1, 2, " then"),
    ]


def test_segment_without_words_keeps_its_text_and_clamps_end():
    segments = [(0, 1, "Timed"), (1, 4.5, "No word data")]
    assert build_cues(segments, [[(0, 1, "Timed")], []], 4) == [
        (0, 1, "Timed"), (1, 4, "No word data"),
    ]
