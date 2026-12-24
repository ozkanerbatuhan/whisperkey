import pytest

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


@pytest.mark.parametrize(
    ("fmt", "header", "timing"),
    [
        ("srt", "1\n", "00:00:01,000 --> 00:00:02,000"),
        ("vtt", "WEBVTT\n\n", "00:00:01.000 --> 00:00:02.000"),
    ],
)
def test_long_cue_wraps_at_space_closest_to_middle(fmt, header, timing):
    text = (
        " This is a rather long sentence that somebody\n\n"
        "says without a pause in it, right here "
    )
    assert format_subtitles([(1, 2, text)], fmt) == (
        f"{header}{timing}\n"
        "This is a rather long sentence that somebody\n"
        "says without a pause in it, right here\n\n"
    )


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_short_cue_stays_on_one_line(fmt):
    short = "a" * 20 + " " + "b" * 21  # Exactly 42 characters.
    output = format_subtitles([(1, 2, short)], fmt)
    assert short + "\n\n" in output


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_cue_wraps_at_43_characters(fmt):
    left = "a" * 21
    right = "b" * 21
    output = format_subtitles([(1, 2, left + " " + right)], fmt)
    assert left + "\n" + right + "\n\n" in output


def test_vtt_wraps_before_escaping_markup():
    left = "&" * 18 + " word"
    right = "<B>" + "z" * 17
    assert format_subtitles([(1, 2, left + " " + right)], "vtt") == (
        "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n"
        + "&amp;" * 18 + " word\n&lt;B&gt;" + "z" * 17 + "\n\n"
    )


def test_long_chinese_cue_without_spaces_wraps():
    text = "我们今天开会讨论了新的产品计划包括硬件设计软件开发以及明年的市场推广方案大家都同意先完成第一个版本再继续"
    output = format_subtitles([(0, 6, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert len(lines) == 2
    assert "".join(lines) == text
    assert all(len(line) <= 27 for line in lines)


def test_unspaced_wrap_prefers_break_after_punctuation():
    text = "あ" * 18 + "、" + "い" * 20
    output = format_subtitles([(0, 6, text)], "srt")
    assert "あ" * 18 + "、\n" + "い" * 20 in output


def test_unspaced_wrap_never_starts_line_with_closing_mark():
    text = "あ" * 21 + "。" + "い" * 20
    output = format_subtitles([(0, 6, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert len(lines) == 2
    assert not lines[1].startswith("。")
    assert "".join(lines) == text


@pytest.mark.parametrize("text", [
    "https://example.com/some/very/long/path/to/a/file-name.html",
    "a" * 50,
])
def test_long_word_or_url_without_spaces_stays_whole(text):
    assert text + "\n\n" in format_subtitles([(0, 6, text)], "srt")


def test_latin_word_inside_chinese_text_is_not_split():
    text = "我们今天使用这个工具WhisperKeyDictation来写所有的会议记录和文档"
    lines = format_subtitles([(0, 6, text)], "srt").splitlines()[2:-1]
    assert len(lines) == 2
    assert "".join(lines) == text
    assert any("WhisperKeyDictation" in line for line in lines)
