import pytest

from whisperkey.subtitles import _display_width, build_cues, format_subtitles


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


@pytest.mark.parametrize("text", [
    "We will meet Dr. Smith at 5 p.m. in the lobby.",
    "Try e.g. pears.",
    "Obst, z. B. Äpfel.",
    "Das geht, d. h. heute.",
    "To 3. próba.",
    "Am 3. Oktober.",
    "See p. 5.",
    "A. Smith left.",
])
def test_word_cues_keep_abbreviations_and_ordinals_together(text):
    words = [(i / 4, (i + 1) / 4, " " + word) for i, word in enumerate(text.split())]
    end = words[-1][1]
    cue = (0, end, " " + text)
    assert build_cues([cue], [words], end) == [cue]


@pytest.mark.parametrize("left, right", [("p.", "m."), ("Ph.", "D."), ("Ph.", "D.,")])
def test_dotted_abbreviation_can_span_model_segments(left, right):
    segments = [(0, 1, left), (1, 2, right)]
    groups = [[segments[0]], [segments[1]]]
    assert build_cues(segments, groups, 2) == [(0, 2, left + right)]


@pytest.mark.parametrize("left, right", [
    ("Dr.\n", "Smith"),
    ("Dr.", "\r\nSmith"),
    ("Stop.", "Go."),
    ("No.", " Thanks."),
    ("I called Jan.", " She answered."),
    ("Plan d.", " Try again."),
    ("Wait...", " now"),
    ("你好。", "再见。"),
])
def test_word_cues_preserve_other_boundaries(left, right):
    words = [(0, 1, left), (1, 2, right)]
    assert build_cues([(0, 2, left + right)], [words], 2) == words


@pytest.mark.parametrize("first, second", [
    ("كيف حالك؟", "أنا بخير."),
    ("یہ ایک جملہ ہے۔", "یہ دوسرا ہے۔"),
    ("यह वाक्य है।", "यह दूसरा है।"),
    ("“यह वाक्य है॥”", "यह दूसरा है।"),
    ("How are you?", "I am fine."),
])
def test_word_cues_preserve_sentence_endings(first, second):
    text = f"{first} {second}"
    words = [(i / 4, (i + 1) / 4, " " + word) for i, word in enumerate(text.split())]
    split = len(first.split()) / 4
    end = words[-1][1]
    assert build_cues([(0, end, " " + text)], [words], end) == [
        (0, split, " " + first), (split, end, " " + second),
    ]


def test_word_cues_split_real_sentences_and_keep_a_final_abbreviation():
    words = [(0, 1, "Done."), (1, 2, " At"), (2, 3, " 5"), (3, 4, " p.m.")]
    assert build_cues([(0, 4, "Done. At 5 p.m.")], [words], 4) == [
        (0, 1, "Done."), (1, 4, " At 5 p.m."),
    ]


@pytest.mark.parametrize("first, last, name", [
    (2, 3, " Smith"),        # One-second pause.
    (1, 7.1, " Smith"),      # More than seven seconds.
    (1, 2, " " + "a" * 81),  # 85 columns with the title.
])
def test_cue_limits_still_split_after_an_abbreviation(first, last, name):
    words = [(0, 1, "Dr."), (first, last, name)]
    assert build_cues([(0, last, "Dr." + name)], [words], last) == words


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


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_spaced_korean_cue_wraps_by_display_width(fmt):
    text = "오늘 회의에서 다음 주 출시 일정을 최종 확정했습니다."
    assert len(text) <= 42 < _display_width(text)
    output = format_subtitles([(0, 4, text)], fmt)
    expected = "오늘 회의에서 다음 주 출시\n일정을 최종 확정했습니다."
    assert expected + "\n\n" in output
    lines = expected.splitlines()
    assert " ".join(lines) == text
    assert all(_display_width(line) <= 42 for line in lines)


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_spaced_korean_respects_42_column_boundary(fmt):
    fits = "오늘 회의에서 다음 주 출시 일정을 최종 확."
    wraps = "오늘 회의에서 다음 주 출시 일정을 최종 확정"
    assert _display_width(fits) == 42
    assert _display_width(wraps) == 43
    assert fits + "\n\n" in format_subtitles([(0, 4, fits)], fmt)
    wrapped = format_subtitles([(0, 4, wraps)], fmt)
    body = wrapped.split("\n\n")[0 if fmt == "srt" else 1].splitlines()
    lines = body[2:] if fmt == "srt" else body[1:]
    assert len(lines) == 2
    assert " ".join(lines) == wraps
    assert all(_display_width(line) <= 42 for line in lines)


def test_mixed_latin_and_korean_balances_by_display_width():
    text = "WhisperKey subtitle test 오늘 회의에서 다음 주 출시 일정을 최종 확정했습니다."
    output = format_subtitles([(0, 5, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert lines == [
        "WhisperKey subtitle test 오늘 회의에서",
        "다음 주 출시 일정을 최종 확정했습니다.",
    ]
    assert all(_display_width(line) <= 42 for line in lines)


def test_spaced_cjk_prefers_space_when_both_lines_fit():
    text = "今天用 WhisperKey 记录了新的产品计划包括硬件设计"
    output = format_subtitles([(0, 5, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert lines == [
        "今天用 WhisperKey",
        "记录了新的产品计划包括硬件设计",
    ]
    assert all(_display_width(line) <= 42 for line in lines)


def test_spaced_cjk_with_overwide_unspaced_span_wraps_within_width():
    text = "今天用 WhisperKey 记录了产品计划包括硬件设计软件开发以及明年的市场推广方案"
    output = format_subtitles([(0, 6, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert len(lines) == 2
    assert "".join(lines) == text
    assert all(line == line.strip() for line in lines)
    assert any("WhisperKey" in line for line in lines)
    assert all(_display_width(line) <= 42 for line in lines)


def test_overlength_spaced_korean_cue_keeps_two_lines_at_space():
    text = (
        "오늘 회의에서 다음 주 출시 일정을 최종 확정했습니다. "
        "그리고 내일 아침에 다시 확인하고 공유하겠습니다."
    )
    assert _display_width(text) > 84
    output = format_subtitles([(0, 7, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert len(lines) == 2
    assert " ".join(lines) == text
    assert lines == [
        "오늘 회의에서 다음 주 출시 일정을 최종 확정했습니다.",
        "그리고 내일 아침에 다시 확인하고 공유하겠습니다.",
    ]


def test_korean_cue_with_long_url_wraps_at_space_without_splitting_url():
    url = "https://example.com/some/very/long/path/to/a/file-name.html"
    text = f"오늘 회의에서 {url}"
    output = format_subtitles([(0, 6, text)], "srt")
    lines = output.splitlines()[2:-1]
    assert lines == ["오늘 회의에서", url]


def test_word_cues_split_korean_by_display_width():
    words = [
        (0.0, 0.5, "오늘"),
        (0.5, 1.0, " 회의에서"),
        (1.0, 1.5, " 다음"),
        (1.5, 2.0, " 주"),
        (2.0, 2.5, " 출시"),
        (2.5, 3.0, " 일정을"),
        (3.0, 3.5, " 최종"),
        (3.5, 4.0, " 확정하고"),
        (4.0, 4.5, " 내일"),
        (4.5, 5.0, " 아침에"),
        (5.0, 5.5, " 다시"),
        (5.5, 6.0, " 확인해서"),
        (6.0, 6.5, " 팀에"),
        (6.5, 7.0, " 공유하겠습니다."),
    ]
    full_text = "".join(word for _, _, word in words)
    assert len(full_text) < 84 < _display_width(full_text)
    cues = build_cues([(0.0, 7.0, full_text)], [words], 7.0)
    assert cues == [
        (0.0, 6.5, "오늘 회의에서 다음 주 출시 일정을 최종 확정하고 내일 아침에 다시 확인해서 팀에"),
        (6.5, 7.0, " 공유하겠습니다."),
    ]
    assert all(_display_width(text.strip()) <= 84 for _, _, text in cues)


def test_word_cues_keep_indivisible_wide_word_whole():
    word = "가" * 45
    assert len(word) < 84 < _display_width(word)
    words = [(0.0, 1.0, word), (1.0, 2.0, " 다음")]
    assert build_cues([(0.0, 2.0, word + " 다음")], [words], 2.0) == [
        (0.0, 1.0, word),
        (1.0, 2.0, " 다음"),
    ]
