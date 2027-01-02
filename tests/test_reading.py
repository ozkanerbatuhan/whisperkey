import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from whisperkey import reading  # noqa: E402
from whisperkey.reading import apply_replacements, chapters, clean, decode_text, sentences  # noqa: E402


def test_bold_labels_become_chapters():
    raw = "Short answer first.\n\n**Button:** tap to read.\n\n**Bar:** click to seek. Second line."
    got = chapters(raw)
    assert [t for t, _ in got] == ["Short answer first.", "Button", "Bar"]
    assert got[2][1] == "click to seek. Second line."


@pytest.mark.parametrize(("text", "spoken"), [
    ("**Never** share passwords.", "Never share passwords."),
    ("- **Do not** switch off.", "Do not switch off."),
    ("**bold**text stays together.", "boldtext stays together."),
    ("**10**:30 is the start.", "10:30 is the start."),
])
def test_leading_emphasis_stays_in_the_spoken_text(text, spoken):
    assert chapters("# Safety\n\n" + text) == [("Safety", spoken)]


def test_bold_labels_with_punctuation_or_a_line_break_still_start_chapters():
    raw = "**Bar**: Click to seek.\n\n**Mode.** Hold to record.\n\n**Overview**\nRead this first."
    assert chapters(raw) == [
        ("Bar", "Click to seek."),
        ("Mode", "Hold to record."),
        ("Overview", "Read this first."),
    ]


def test_headings_become_chapters_and_code_is_dropped():
    raw = "## Plan\n\nDo it.\n\n```\nx = 1\n```\n\n## Result\n\nDone."
    got = chapters(raw)
    assert [t for t, _ in got] == ["Plan", "Result"]
    assert "x = 1" not in got[0][1]


def test_unmarked_paragraphs_each_become_a_chapter():
    got = chapters("One two three four five six.\n\nSecond.")
    assert got[0][0] == "One two three four five…"
    assert len(got) == 2


def test_read_aloud_splits_without_spaces_after_fullwidth_punctuation():
    assert sentences("你好。今天很好！真的吗？是的。") == ["你好。", "今天很好！", "真的吗？", "是的。"]
    assert sentences("「本当！？」『はい。』次です。") == ["「本当！？」", "『はい。』", "次です。"]
    assert sentences("（終わり。）“再见！”明天见") == ["（終わり。）", "“再见！”", "明天见"]


def test_read_aloud_splits_at_single_and_double_danda():
    assert sentences("यह एक है। यह दो है॥अंत") == ["यह एक है।", "यह दो है॥", "अंत"]


@pytest.mark.parametrize("first, second", [
    ("كيف حالك؟", "أنا بخير."),
    ("یہ ایک جملہ ہے۔", "یہ دوسرا ہے۔"),
    ("यह वाक्य है।", "यह दूसरा है।"),
    ("“यह वाक्य है॥”", "यह दूसरा है।"),
    ("How are you?", "I am fine."),
])
def test_read_aloud_preserves_sentence_endings(first, second):
    assert sentences(f"{first} {second}") == [first, second]


def test_mixed_scripts_keep_ascii_word_boundaries():
    assert sentences("開始。Dr. Lee?Yes!Go. Next.") == ["開始。", "Dr. Lee?Yes!Go.", "Next."]


def test_ellipsis_before_lowercase_continues_the_sentence():
    assert sentences("Wait... what happened? I see... no.") == ["Wait... what happened?", "I see... no."]
    assert sentences("Hmm… okay then.") == ["Hmm… okay then."]
    assert sentences("Bir...  şey.") == ["Bir...  şey."]


def test_ellipsis_before_capital_or_line_break_ends_the_sentence():
    for dots in ("...", "…"):
        assert sentences(f"I waited{dots} Then it rang.") == [f"I waited{dots}", "Then it rang."]
        assert sentences(f"Wait{dots}\nwhat?") == [f"Wait{dots}", "what?"]


@pytest.mark.parametrize("text", [
    "Kızım 5. sınıfa gidiyor.",
    "21. yüzyılda her şey değişti.",
    "To 3. próba.",
    "5.\t sınıf.",
])
def test_ordinal_before_lowercase_stays_in_its_sentence(text):
    assert sentences(text + " Next sentence.") == [text, "Next sentence."]


@pytest.mark.parametrize("text, expected", [
    ("Version 2. It is out.", ["Version 2.", "It is out."]),
    ("der 3. Versuch", ["der 3.", "Versuch"]),
    ("5.\nsınıf", ["5.", "sınıf"]),
    ("5.\r\nsınıf", ["5.", "sınıf"]),
    ("Version R2. next", ["Version R2.", "next"]),
    ("Value 3.14. next", ["Value 3.14.", "next"]),
    ("Count 5! next", ["Count 5!", "next"]),
    ('He said "5." then left.', ['He said "5."', "then left."]),
])
def test_ordinal_rule_preserves_other_sentence_boundaries(text, expected):
    assert sentences(text) == expected


@pytest.mark.parametrize("text", [
    "Am 3. Oktober ist frei.",
    "Am 1. Jänner beginnt das Jahr.",
    "Am 03. März, morgens.",
    "(3. Oktober) ist frei.",
    "Am 3.\tOktober ist frei.",
    "29. Ekim 1923 günü.",
    "29. Ekim'de kutlanır.",
    "10. Kasım’da andık.",
    "1. MAYIS'TA buluşuruz.",
    "23. NİSAN'DA.",
    "3. MAI war schön.",
])
def test_day_before_german_or_turkish_month_stays_in_its_sentence(text):
    assert sentences(text + " Next sentence.") == [text, "Next sentence."]


@pytest.mark.parametrize("text, expected", [
    ("3. Maiglöckchen blühen.", ["3.", "Maiglöckchen blühen."]),
    ("3. Martı uçtu.", ["3.", "Martı uçtu."]),
    ("29. Ekimde kutlanır.", ["29.", "Ekimde kutlanır."]),
    ("It is 3. That is all.", ["It is 3.", "That is all."]),
    ("2023. Mai war warm.", ["2023.", "Mai war warm."]),
    ("0. Mai war warm.", ["0.", "Mai war warm."]),
    ("32. Mai war warm.", ["32.", "Mai war warm."]),
    ("3.\nOktober", ["3.", "Oktober"]),
    ('He said "3." Oktober.', ['He said "3."', "Oktober."]),
])
def test_date_rule_preserves_other_sentence_boundaries(text, expected):
    assert sentences(text) == expected


def test_clean_strips_markdown():
    assert clean("**bold** `code` [link](http://x)") == "bold code link"
    assert sentences("A b. C d? E") == ["A b.", "C d?", "E"]


def test_clean_reads_short_tables_with_optional_outer_pipes():
    for header, divider, first in (
        ("a | b", "--- | ---", "a"),
        ("a|b|", ":---|---:|", "a"),
        ("| a | b |", "| :---: | --- |", "a"),
        (r"a \| b | c", "| --- | --- |", "a | b"),
    ):
        text = f"Before.\n{header}\n{divider}\n1 | 2\n3 | 4\n\nAfter."
        second = "c" if first == "a | b" else "b"
        assert clean(text) == (
            f"Before.\n{first} 1, {second} 2.\n{first} 3, {second} 4.\n\nAfter."
        )


def test_clean_reads_short_table_rows_as_header_value_pairs():
    table = "| Model | RAM |\n|---|---|\n| base | 300 MB |\n| turbo | 670 MB |"
    assert clean(table) == "Model base, RAM 300 MB.\nModel turbo, RAM 670 MB."
    assert clean(f"Sizes:\n{table}\nDone.") == (
        "Sizes:\nModel base, RAM 300 MB.\nModel turbo, RAM 670 MB.\nDone."
    )


def test_clean_drops_tables_that_are_too_big_to_read_aloud():
    rows = "\n".join(f"| row {n} | {n} |" for n in range(7))
    assert clean(f"| Name | Value |\n|---|---|\n{rows}\nAfter.") == "After."
    wide = "| a | b | c | d | e |\n|---|---|---|---|---|\n| 1 | 2 | 3 | 4 | 5 |"
    assert clean(f"{wide}\nAfter.") == "After."


@pytest.mark.parametrize("prefix", ["> ", "> > ", ">> "])
@pytest.mark.parametrize("outer_pipes", [True, False])
def test_clean_reads_short_tables_inside_quotes(prefix, outer_pipes):
    lines = ["Model | RAM", "--- | ---", "base | 300 MB", "turbo | 670 MB"]
    if outer_pipes:
        lines = [f"| {line} |" for line in lines]
    text = "\n".join(prefix + line for line in lines)
    assert sentences(clean(text)) == ["Model base, RAM 300 MB.", "Model turbo, RAM 670 MB."]


@pytest.mark.parametrize("prefix", ["> ", "> > "])
@pytest.mark.parametrize("columns, rows", [(2, 7), (5, 1)])
def test_clean_drops_oversized_tables_inside_quotes(prefix, columns, rows):
    table = [
        "| " + " | ".join(f"Column {n}" for n in range(columns)) + " |",
        "| " + " | ".join("---" for _ in range(columns)) + " |",
        *["| " + " | ".join(str(n) for n in range(columns)) + " |" for _ in range(rows)],
    ]
    text = "\n".join(prefix + line for line in ["Before.", *table, "After."])
    assert sentences(clean(text)) == ["Before.", "After."]


@pytest.mark.parametrize("prefix", ["> ", "> > "])
def test_clean_keeps_prose_around_a_quoted_table(prefix):
    lines = ["Before.", "| Model | RAM |", "|---|---|", "| base | 300 MB |", "After."]
    text = "\n".join(prefix + line for line in lines)
    assert sentences(clean(text)) == ["Before.", "Model base, RAM 300 MB.", "After."]


def test_clean_drops_tags_that_close_on_their_own_line():
    link = '<a\n  href="https://example.com"\n  target="_blank"\n>\n  Open the docs\n</a\n>\nNext.'
    assert sentences(clean(link)) == ["Open the docs", "Next."]
    assert sentences(clean("Hello <span\n> big</span> world.")) == ["Hello big world."]


def test_clean_drops_escaped_quote_markers():
    assert clean("&gt; Quoted text.") == "Quoted text."


def test_clean_reads_escaped_pipes_inside_table_cells():
    table = r"| Name | Note |" + "\n|---|---|\n" + r"| pipe | a \| b |"
    assert clean(table) == "Name pipe, Note a | b."


def test_clean_drops_obsidian_embeds_and_comments():
    assert clean("![[image.png]] after") == "after"
    assert clean("![[image.png|300]] after") == "after"
    assert clean("before ![[note#Heading|Alias]] after") == "before after"
    assert clean("%%hidden%% shown") == "shown"
    assert clean("first %%multi\nline\ncomment%% second") == "first second"
    assert clean("100%% sure") == "100%% sure"
    assert clean("keep `%%code%%`") == "keep"


@pytest.mark.parametrize(("text", "spoken"), [
    ("{{< youtube abc >}}", ""),
    ("Text {{% note %}}Hi{{% /note %}}", "Text Hi"),
    ("{{<note>}}**Read this**{{</note>}}.", "Read this."),
    ("Use {{ name }} here.", "Use {{ name }} here."),
    ("Use `{{< youtube >}}` here.", "Use {{< youtube >}} here."),
    ("Use `{{% note %}}` here.", "Use {{% note %}} here."),
    ("{{< unfinished %}}", "{{< unfinished %}}"),
])
def test_clean_skips_hugo_shortcodes_outside_code_spans(text, spoken):
    assert clean(text) == spoken


@pytest.mark.parametrize(("text", "spoken"), [
    ("[TOC]", ""),
    ("[[_TOC_]]", ""),
    ("First.\r\n  [TOC]\t\r\n[[_TOC_]]\r\nLast.", "First.\nLast."),
    ("See [TOC] here.", "See [TOC] here."),
])
def test_clean_skips_only_standalone_toc_lines(text, spoken):
    assert clean(text) == spoken


@pytest.mark.parametrize(("start", "end"), [("<!--", "-->"), ("%%", "%%")])
def test_chapters_skip_comments_across_paragraphs(start, end):
    hidden = f"{start}\nNotes\n\n## Removed\n\n**Secret:** Draft.\n{end}"
    assert chapters(f"# Intro\n\nHello.\n\n{hidden}\n\nBye.") == [("Intro", "Hello.\n\nBye.")]
    assert chapters(f"Hello.\n\n{hidden}\n\nBye.") == [("Hello.", "Hello."), ("Bye.", "Bye.")]
    assert chapters(hidden) == []


def test_chapter_comment_markers_in_code_or_without_a_closer():
    assert chapters("# Intro\n\n100%% sure.\n\n## Next\n\nBody.") == [
        ("Intro", "100%% sure."), ("Next", "Body."),
    ]
    raw = "Use `<!--` to open.\n\n## Real\n\n<!--\nNotes\n\n## Removed\n-->\n\nBye."
    assert chapters(raw) == [("Use <!-- to open.", "Use <!-- to open."), ("Real", "Bye.")]


def test_clean_keeps_an_escaped_pipe_at_the_end_of_a_table_row():
    table = "Name | Note\n--- | ---\n" + r"pipe | ends with \|"
    assert clean(table) == "Name pipe, Note ends with |."


def test_clean_keeps_text_directly_below_a_table():
    for table in ("| a | b |\n|---|---|\n| 1 | 2 |", "a | b\n--- | ---\n1 | 2"):
        assert clean(f"{table}\nText right after.") == "a 1, b 2.\nText right after."
        assert clean(f"{table}\n## Next\nBody.") == "a 1, b 2.\nNext\nBody."
        assert clean(f"{table}\n- item") == "a 1, b 2.\nitem"


def test_clean_keeps_prose_with_a_pipe_and_incomplete_tables():
    assert clean("Choose A | B.") == "Choose A | B."
    assert clean("A | B\nNot | a delimiter") == "A | B\nNot | a delimiter"
    assert "A | B" in clean("A | B\n--- | --- | ---\nMore.")
    assert "More." in clean("Heading\n--- | ---\nMore.")


def test_clean_drops_inline_and_block_latex_math():
    raw = "The area is $\\pi r^2$.\n\n$$\n\\int_0^1 x\\,dx\n$$\nDone."
    assert clean(raw).split() == ["The", "area", "is", ".", "Done."]
    assert clean("Before $$x + y$$ after") == "Before after"
    assert clean("Total $5+5$ here") == "Total here"


@pytest.mark.parametrize(("text", "spoken"), [
    (r"The area is \(\pi r^2\) here.", ["The area is here."]),
    ("So:\n\n\\[\nE = mc^2\n\\]\n\nDone.", ["So:", "Done."]),
    (r"See \(\alpha\) and \[x_i\] below.", ["See and below."]),
    (r"Keep \(x\) but skip \(x=2\) here.", ["Keep (x) but skip here."]),
])
def test_reading_skips_backslash_math(text, spoken):
    assert [s for _, body in chapters(text) for s in sentences(body)] == spoken


@pytest.mark.parametrize(("text", "spoken"), [
    (r"Call f\(x\) now.", "Call f(x) now."),
    (r"\[not a link\]", "[not a link]"),
    (r"`\(a^2\)` and `\[x=y\]`", r"\(a^2\) and \[x=y\]"),
    (r"\\(x^2\\)", r"\(x^2\)"),
    (r"Keep \(C:\\temp\) here.", r"Keep (C:\temp) here."),
    (r"Keep \[a\_b\].", "Keep [a_b]."),
    (r"Keep \(a=1\] and \(b=2", "Keep (a=1] and (b=2"),
    (r"\(see `x=1` here\)", "(see x=1 here)"),
])
def test_reading_preserves_escaped_brackets_and_code(text, spoken):
    assert clean(text) == spoken


def test_clean_keeps_prices_and_non_math_dollar_delimiters():
    for text in ("$5", "costs $5 and $10", "$5-$10", "keep $ x$ or $x $"):
        assert clean(text) == text
    assert clean("keep $x\ny$") == "keep $x\ny$"


def test_clean_keeps_escaped_dollars_and_math_in_code_spans():
    assert clean(r"Keep \$5 and `$x$`") == "Keep $5 and $x$"


def test_clean_removes_optional_atx_closing_hashes():
    assert clean("## Title ##") == "Title"
    assert clean("   # One ########  \t\n######\tSix\t#\t") == "One\nSix"
    assert clean("### ###") == ""
    assert clean("> ## - Title ##") == "- Title"


def test_clean_keeps_literal_heading_hashes():
    assert clean("## C#") == "C#"
    assert clean("## Issue #5") == "Issue #5"
    assert clean("## Title ## continued") == "Title ## continued"
    assert clean(r"## Title #\##") == "Title ###"
    assert clean("## Title `##`") == "Title ##"
    assert clean("## Title &#35;") == "Title #"


def test_clean_keeps_hashes_outside_atx_headings():
    assert clean("plain ##\n#tag ##") == "plain ##\n#tag ##"
    assert clean("####### Title ##") == "####### Title ##"
    assert clean(r"\## Title ##") == "## Title ##"
    assert clean("`## Title ##`") == "## Title ##"


def test_chapters_keep_literal_heading_hashes_and_strip_closing_markers():
    assert chapters("# C#\n\nC# is typed.") == [("C#", "C# is typed.")]
    assert chapters("## F#\n\nF# is functional.") == [("F#", "F# is functional.")]
    assert chapters("## Title ##\n\nBody.") == [("Title", "Body.")]
    assert chapters("## C# ##\n\nBody.") == [("C#", "Body.")]
    assert chapters("######\tSix\t#\t\n\nBody.") == [("Six", "Body.")]
    assert chapters(r"## Title \#" + "\n\nBody.") == [("Title #", "Body.")]
    assert chapters(r"## Title #\##" + "\n\nBody.") == [("Title ###", "Body.")]
    assert chapters(r"## Title \# ##" + "\n\nBody.") == [("Title #", "Body.")]
    assert chapters("## Title `##`\n\nBody.") == [("Title ##", "Body.")]
    assert chapters("## Title &#35;\n\nBody.") == [("Title #", "Body.")]
    assert chapters("####### Seven\n\nBody.") == [
        ("####### Seven", "####### Seven"),
        ("Body.", "Body."),
    ]


def test_clean_drops_definition_list_markers():
    assert clean("Latency\n: the time until the first word appears") == (
        "Latency\nthe time until the first word appears"
    )
    assert clean("Term\n: first definition\n: second definition") == (
        "Term\nfirst definition\nsecond definition"
    )
    assert clean("Term\n:   definition") == "Term\ndefinition"


def test_clean_keeps_colons_outside_definition_lists():
    assert clean(": leading colon") == ": leading colon"
    assert clean("Term\n\n: after a blank line") == "Term\n\n: after a blank line"
    assert clean("Term\n:literal") == "Term\n:literal"
    assert clean("Term: definition") == "Term: definition"
    assert clean("Term\n\\: escaped colon") == "Term\n: escaped colon"
    assert clean("Term\n`: inline code`") == "Term\n: inline code"


def test_ordered_lists_accept_parentheses_and_periods():
    for delimiter in (")", "."):
        assert clean(f"1{delimiter} first\n2{delimiter} second") == "first\nsecond"
        assert clean(f"10{delimiter} [x] done\n11{delimiter} [ ] next") == "done\nnext"


def test_parenthesized_numbers_need_a_list_position_and_space():
    assert clean("see step 2) above") == "see step 2) above"
    assert clean("2)above") == "2)above"


def test_thematic_breaks_are_silent_and_do_not_create_chapters():
    for rule in ("---", "****", "___", "  - - -  ", "*\t*\t*", "_  _ _"):
        raw = f"one\n\n{rule}\n\ntwo"
        assert clean(raw).split() == ["one", "two"]
        assert chapters(raw) == [("one", "one"), ("two", "two")]


def test_clean_keeps_heading_text_and_literal_markers():
    assert clean("Title\n---\nBody.") == "Title\nBody."
    assert clean("one\r\n* * *\r\ntwo") == "one\ntwo"
    assert clean("--\n-_*\nleft --- right\n***bold***") == "--\n-_*\nleft --- right\nbold"


def test_clean_reads_reference_links_without_their_definitions():
    assert clean("see [docs][1] now\n\n[1]: https://x.com") == "see docs now"
    raw = (
        "[Manual][] and [API][api v2].\n"
        '[Manual]: ./guide.md "Guide"\n'
        "  [api v2]: <https://example.org/api>"
    )
    assert clean(raw) == "Manual and API."
    assert clean("See [**the guide**][docs] and ![diagram][fig].") == "See the guide and diagram."


def test_clean_keeps_footnote_text_and_ordinary_brackets_next_to_references():
    raw = "See [docs][ref][^a][^b].\n[ref]: /docs\n[^a]: First note.\n[^b]: Second note."
    assert clean(raw) == "See docs.\nFirst note.\nSecond note."
    assert clean("[label][^1] and [text][].\n[^1]: Note") == "[label] and text.\nNote"
    assert clean("[label] and [x] stay.\n[warning]: read this first") == (
        "[label] and [x] stay.\n[warning]: read this first"
    )


def test_reference_definitions_do_not_become_chapters():
    raw = "See [the manual][m].\n\n[m]: <guide> 'Read this'\n[extra]: /docs (Another title)"
    assert chapters(raw) == [("See the manual.", "See the manual.")]


def test_reading_wrapped_paragraphs_follows_the_sentences():
    raw = (
        "The meeting was moved to Friday because\r\n"
        "the room is not free on Thursday. Please\r\n"
        "tell the others."
    )
    expected = [
        "The meeting was moved to Friday because the room is not free on Thursday.",
        "Please tell the others.",
    ]
    assert sentences(clean(raw)) == expected
    assert [s for _, body in chapters(raw) for s in sentences(body)] == expected


@pytest.mark.parametrize(("raw", "spoken"), [
    ("- a wrapped\n  item\n- next\n- last", "a wrapped item\nnext\nlast"),
    ("1. first\n   item\n   - nested\n2. last", "first item\nnested\nlast"),
    ("> an example\n> with a wrap\noutside", "an example with a wrap\noutside"),
    ("## Heading\nfirst\nparagraph\n\nnext", "Heading\nfirst paragraph\n\nnext"),
    ("Intro\nHeading\n===\nfirst\nparagraph", "Intro\nHeading\nfirst paragraph"),
    ("First\nparagraph\n[TOC]\nNext\nparagraph", "First paragraph\nNext paragraph"),
    ("First\nparagraph\n[[_TOC_]]\nNext\nparagraph", "First paragraph\nNext paragraph"),
    ("今天天气\n很好。", "今天天气很好。"),
    ("你好，\n世界。", "你好，世界。"),
    ("明日は\n晴れです。", "明日は晴れです。"),
])
def test_clean_joins_only_soft_breaks(raw, spoken):
    assert clean(raw) == spoken


def test_wrapped_text_keeps_explicit_breaks():
    assert sentences(clean("one  \ntwo\\\nthree<br>four")) == ["one", "two", "three", "four"]


def test_clean_drops_indented_code_blocks():
    assert clean("text\n\n    x = 1\n    y = 2\n\nafter") == "text\n\nafter"
    assert clean("\tx = 1\n\nafter") == "after"
    # A list continuation is indented but not preceded by a blank line.
    assert clean("- item\n    more text") == "item more text"


def test_clean_keeps_list_continuations_and_nested_lists_after_blank_lines():
    assert clean("- item one\n\n    continued paragraph\n- two") == (
        "item one\n\n continued paragraph\ntwo"
    )
    assert clean("- outer\n\n    - inner\n\n      inner note\n- next") == (
        "outer\ninner\n\n inner note\nnext"
    )
    assert clean("1. first\n\n    continued\n\n       x = 1\n\n2. second") == (
        "first\n\n continued\nsecond"
    )
    # Code indented 4+ spaces beyond the item's content is still dropped.
    assert clean("- item\n\n      x = 1\n      y = 2\n\n- two") == "item\ntwo"
    # Real indented code after the list ends is still dropped.
    assert clean("- item\n\nafter list\n\n    x = 1\n\nend") == (
        "item\n\nafter list\n\nend"
    )


def test_chapters_keep_list_continuations_after_blank_lines():
    # Without headings every paragraph is a chapter of its own.
    got = chapters("- item one\n\n    continued paragraph\n- two")
    assert [s for _, body in got for s in sentences(body)] == ["item one", "continued paragraph", "two"]
    # The label is cut off, so the body no longer starts with a list marker.
    got = chapters("- **Install:** Run it.\n\n    Then restart.\n\n        x = 1\n")
    assert [(t, sentences(b)) for t, b in got] == [("Install", ["Run it.", "Then restart."])]


def test_chapters_drop_indented_code_blocks():
    got = chapters("Intro text.\n\n    x = 1\n    y = 2\n\n## Real\nbody")
    assert [t for t, _ in got] == ["Intro text.", "Real"]


def test_clean_drops_task_list_checkboxes():
    assert clean("- [ ] todo item\n- [x] done") == "todo item\ndone"
    assert clean("* [X] upper\n1. [ ] numbered") == "upper\nnumbered"
    assert clean("Keep [x] in a sentence") == "Keep [x] in a sentence"


def test_clean_drops_footnote_markers_and_keeps_their_text():
    assert clean("Note[^1] here.\n\n[^1]: footnote") == "Note here.\n\nfootnote"
    assert clean("Named[^src] ref.\n[^src]: The source.") == "Named ref.\nThe source."
    assert clean("Plain [link](http://x) stays") == "Plain link stays"
def test_clean_drops_inline_html_and_decodes_entities():
    assert clean("Line one<br>two <b>bold</b>") == "Line one\ntwo bold"
    assert clean("a<br/>b<BR />c") == "a\nb\nc"
    assert clean('<span class="x">kept</span> text') == "kept text"
    assert clean("<!-- comment --> visible") == "visible"
    assert clean("before <!-- one\ntwo --> after") == "before after"
    assert clean("&amp; and &nbsp; x") == "& and x"
    assert clean("a < b and x<5, y > 2") == "a < b and x<5, y > 2"
    assert clean("go -> there") == "go, there"


def test_clean_keeps_html_tags_breaks_and_comments_inside_code_spans():
    assert clean("Type `<div>` next.") == "Type <div> next."
    assert clean("Type `<br>` next.") == "Type <br> next."
    assert sentences(clean("Type `<br>` next.")) == ["Type <br> next."]
    assert clean("Type `<br/>` and `<BR />` next.") == "Type <br/> and <BR /> next."
    assert clean('Type `<span class="x">hi</span>` and `</div>` next.') == (
        'Type <span class="x">hi</span> and </div> next.'
    )
    assert clean("Type ``<div>`` and `` `<br>` `` next.") == "Type <div> and <br> next."
    assert clean("Type `<!-- note -->` and <!-- hidden --> next.") == (
        "Type <!-- note --> and next."
    )
    assert clean("Use `<div>` with <b>bold</b><br>and `snake_case`") == (
        "Use <div> with bold\nand snake case"
    )
    assert clean("<b>`<div>`</b> and <div>`foo`</div><div>`bar`</div>") == (
        "<div> and foo bar"
    )
    assert clean("Use `<!--` to open, then a --> b.") == "Use <!-- to open, then a, b."
    assert clean("A `\n\n<div>hello</div>\n\n` B") == "A \n\n hello \n\n B"


def test_clean_keeps_urls_inside_html_code_spans_and_drops_ordinary_urls():
    assert clean('Type `<a href="https://example.com">docs</a>` next.') == (
        'Type <a href="https://example.com">docs</a> next.'
    )
    assert clean('Type `<img src="www.example.com/a.png">` next.') == (
        'Type <img src="www.example.com/a.png"> next.'
    )
    assert clean("Type `<!-- https://example.com -->` next.") == (
        "Type <!-- https://example.com --> next."
    )
    assert clean('Type `<a href="https://example.com">docs</a>` and https://other.com next.') == (
        'Type <a href="https://example.com">docs</a> and next.'
    )
    assert clean('See https://other.com`<a href="https://example.com">docs</a>` next.') == (
        'See <a href="https://example.com">docs</a> next.'
    )
    assert clean('See [`<a href="https://example.com">docs</a>`](docs/chapter_(old_(v2)).md).') == (
        'See <a href="https://example.com">docs</a>.'
    )
    assert clean('Keep \ue0020\ue003 and `<a href="https://example.com">docs</a>` next.') == (
        'Keep \ue0020\ue003 and <a href="https://example.com">docs</a> next.'
    )
    assert clean("Keep &#xe002;0&#xe003; and `<div>` next.") == (
        "Keep \ue0020\ue003 and <div> next."
    )


def test_clean_drops_real_html_between_escaped_backticks():
    assert clean(r"Use \` and <b>bold</b> and \` end.") == "Use ` and bold and ` end."
    assert clean(r"Use \` and a<br>b and <!-- hidden --> and \` end.") == (
        "Use ` and a\nb and and ` end."
    )
    assert clean(r'Use \` and `<a href="https://example.com">docs</a>` and \` end.') == (
        'Use ` and <a href="https://example.com">docs</a> and ` end.'
    )
    assert clean(r"Use \\`<b>literal</b>` and <b>real</b> end.") == (
        r"Use \<b>literal</b> and real end."
    )


def test_clean_reads_long_and_bidirectional_arrows_as_one_pause():
    for arrow in ("->", "=>", "-->", "==>", "<->", "<=>", "<-->", "<==>"):
        assert clean(f"a {arrow} b") == "a, b"
        assert clean(f"a{arrow}b") == "a, b"
    for arrow in ("<-", "<--", "<=="):
        assert clean(f"a {arrow} b") == "a, b"
    for arrow in "→←↔⇐⇒⇔":
        assert clean(f"a{arrow}b") == "a, b"
    assert clean("a ==>b==> c") == "a, b, c"
    assert clean("a &harr; b") == "a, b"


def test_clean_arrow_rule_leaves_comparisons_and_markdown_intact():
    for text in ("x <= 5", "x<-5", "x <-5", "x<5", "a == b"):
        assert clean(text) == text
    assert clean("before <!-- a <-> b --> after") == "before after"
    assert clean("==highlight== goes --> there") == "highlight goes, there"
    assert clean(r"a \<- b") == "a <- b"


def test_clean_drops_angle_bracket_autolinks():
    assert clean("see <https://x.com/a> now") == "see now"
    assert clean("<mailto:hi@example.com>") == ""
    assert clean("x <HTTP://Example.COM/path> y") == "x y"
    assert clean("a < b and <span>tag</span>") == "a < b and tag"


@pytest.mark.parametrize("url", ["ftp://host.example/file.txt", "file:///C:/tmp/a.txt"])
def test_clean_drops_ftp_and_file_urls(url):
    assert clean(f"see {url} now") == "see now"
    assert clean(f"see <{url}> now") == "see now"
    assert clean(f"See ({url}) for more") == "See for more"
    assert clean(f"See [{url}] for more") == "See for more"
    assert clean(f"Open {url}.") == "Open ."
    assert clean(f"[the file]({url}) now") == "the file now"


def test_clean_reads_angle_bracket_destinations_that_look_like_tags():
    assert clean("[t](<a b.md>)") == "t"
    assert clean("[guide](<my file.md>)") == "guide"
    assert clean("![shot](<a b.md>)") == "shot"
    assert clean("![pic](<my file.md>) here") == "pic here"
def test_clean_reads_image_alt_text_without_the_bang():
    assert clean("See ![diagram](a.png) here") == "See diagram here"
    assert clean("Logo: ![](logo.png) done") == "Logo: done"
    assert clean("Build [![passing](badge.svg)](http://ci) ok") == "Build passing ok"
    assert clean("Wow! [link](http://x)") == "Wow! link"


def test_clean_separates_identifier_words_inside_and_outside_backticks():
    assert clean("Set `speech_rms` to 450 and see my_config_file.") == (
        "Set speech rms to 450 and see my config file."
    )
    assert clean("v2__limit and 输入_设备") == "v2 limit and 输入 设备"


def test_clean_keeps_literal_operators_and_unmatched_markers():
    assert clean("2 * 3 * 4 = 24") == "2 * 3 * 4 = 24"
    assert clean("x*y, ~5 and a * here") == "x*y, ~5 and a * here"
    assert clean("* item: 2 * 3") == "item: 2 * 3"


def test_clean_reads_highlights_subscripts_and_superscripts():
    assert clean("This is ==important== and H~2~O is x^2^") == "This is important and H2O is x2"
    assert clean("==two words==, CO~2~ and x^10^.") == "two words, CO2 and x10."
    assert clean("a == b, ~/path, approx ~5 and 2^10") == "a == b, ~/path, approx ~5 and 2^10"
    assert clean(r"x\^2\^ and H\~2\~O") == "x^2^ and H~2~O"


def test_clean_strips_emphasis_tucked_inside_a_word():
    assert clean("**bold**text") == "boldtext"
    assert clean("un**frigging**believable") == "unfriggingbelievable"
    assert clean("**Note:**Read this") == "Note:Read this"
    assert clean("*emph*asis") == "emphasis"
    assert clean("**bold** text") == "bold text"
    # Underscores inside a word are identifiers, not emphasis, and a lone
    # asterisk between spaces is arithmetic.
    assert clean("snake_case") == "snake case"
    assert clean("file_name.py") == "file name.py"
    assert clean("5 * 3 = 15") == "5 * 3 = 15"


def test_clean_strips_paired_markers_around_text():
    assert clean("_italic_ **bold** ~~strike~~ and *a phrase*.") == (
        "italic bold strike and a phrase."
    )
    assert clean("**speech_rms** and _my_config_file_") == "speech rms and my config file"

def test_read_aloud_keeps_abbreviations_with_their_continuation():
    assert sentences("See e.g. the README. Dr. Smith wrote v1.2 notes.") == [
        "See e.g. the README.", "Dr. Smith wrote v1.2 notes.",
    ]
    assert sentences("Mr. and Mrs. Smith, i.e. our hosts. Tea vs. coffee, etc. today?") == [
        "Mr. and Mrs. Smith, i.e. our hosts.", "Tea vs. coffee, etc. today?",
    ]


def test_read_aloud_keeps_turkish_abbreviations_and_initials():
    assert sentences("Örn. Dr. İ. A. Yılmaz vb. kişiler. Bitti!") == [
        "Örn. Dr. İ. A. Yılmaz vb. kişiler.", "Bitti!",
    ]
    assert sentences("Listen (örn.  A. Kaya). Next.") == ["Listen (örn.  A. Kaya).", "Next."]


def test_abbreviations_do_not_hide_line_breaks_or_other_boundaries():
    assert sentences("Dr.\nNext line: NASA. Done? Yes; OK!") == [
        "Dr.", "Next line:", "NASA.", "Done?", "Yes;", "OK!",
    ]


def test_read_aloud_handles_dotted_abbreviations_and_closing_punctuation():
    assert sentences("Call me at 5 p.m. tomorrow. OK.") == [
        "Call me at 5 p.m. tomorrow.", "OK.",
    ]
    assert sentences("U.S. army came. Done.") == ["U.S. army came.", "Done."]
    assert sentences('He said "Hi." Then left.') == ['He said "Hi."', "Then left."]
    assert sentences("(See a.k.a. the alias.) Next.") == ["(See a.k.a. the alias.)", "Next."]


def test_whisper_outro_is_dropped():
    from whisperkey.reading import drop_hallucinations

    assert drop_hallucinations("Bunu yarın yaparız. Altyazı M.K.") == "Bunu yarın yaparız."
    assert drop_hallucinations("Altyazı M.K.") == ""
    assert drop_hallucinations("Thanks for watching!") == ""
    assert drop_hallucinations("Tamam. İzlediğiniz için teşekkürler.") == "Tamam."
    assert drop_hallucinations("altyazıyı açar mısın") == "altyazıyı açar mısın"


def test_multilingual_outros_only_remove_complete_final_sentences():
    from whisperkey.reading import drop_hallucinations

    for phrase in (
        "Untertitel der Amara.org-Community",
        "Sous-titres réalisés par la communauté d'Amara.org",
        "Gracias por ver el video",
        "Subtítulos realizados por la comunidad de Amara.org",
        "Продолжение следует...",
    ):
        assert drop_hallucinations(phrase) == ""
        assert drop_hallucinations(f"Done. {phrase.upper()}") == "Done."
        assert drop_hallucinations(f"{phrase}. Next.") == f"{phrase}. Next."

    for text in (
        "Wir lesen die Untertitel der Amara.org-Community.",
        "Je lis les sous-titres réalisés par la communauté d'Amara.org.",
        "El mensaje dice gracias por ver el video.",
        "Leí los subtítulos realizados por la comunidad de Amara.org.",
        "Он сказал, что продолжение следует...",
    ):
        assert drop_hallucinations(text) == text


def test_portuguese_outros_drop_only_as_a_final_sentence():
    from whisperkey.reading import drop_hallucinations

    for phrase in (
        "Legendas pela comunidade Amara.org",
        "Legendas pela comunidade de Amara.org",
        "Obrigado por assistir",
    ):
        assert drop_hallucinations(phrase) == ""
        assert drop_hallucinations(f"Feito. {phrase}") == "Feito."
        assert drop_hallucinations(f"Eu li {phrase}") == f"Eu li {phrase}"
    assert drop_hallucinations("Obrigado por assistir ao debate.") == (
        "Obrigado por assistir ao debate."
    )


def test_extra_audio_markers_preserve_literal_dictation():
    from whisperkey.reading import drop_hallucinations

    for tag in ("[ Silence ]", "(upbeat music)", "*laughs*", "[Music playing]"):
        assert drop_hallucinations(tag) == ""
        assert drop_hallucinations(f"Done! {tag}") == "Done!"
        assert drop_hallucinations(f"Type {tag}") == f"Type {tag}"
        assert drop_hallucinations(f"{tag} here") == f"{tag} here"
    assert drop_hallucinations("Done! Gracias por ver el video. *laughs*") == "Done!"


def test_english_subscribe_outros_are_dropped_only_as_final_sentences():
    from whisperkey.reading import drop_hallucinations

    for outro in (
        "Please subscribe.",
        "Like and subscribe!",
        "Don't forget to subscribe.",
        "Please subscribe to my channel.",
    ):
        assert drop_hallucinations(outro) == ""
        assert drop_hallucinations(f"Done. {outro.upper()}") == "Done."
    assert drop_hallucinations("Thank you for watching. Please subscribe.") == ""
    assert drop_hallucinations("Done! Like and subscribe. [Music]") == "Done!"
    for text in (
        "I told him to subscribe.",
        "Remember to like and subscribe.",
        "Please subscribe. Next item.",
    ):
        assert drop_hallucinations(text) == text


def test_whisper_music_and_silence_markers_are_dropped_only_at_the_end():
    from whisperkey.reading import drop_hallucinations

    for marker in ("♪", "♫♪ ♫", "[Music]", "(MUSIC)", "[müzik]", "(MÜZİK)", "[blank_audio]"):
        assert drop_hallucinations(marker) == ""
        assert drop_hallucinations(f"OK. {marker}  ") == "OK."
    assert drop_hallucinations("Hello. ♪ [Music] (Music)♫ [BLANK_AUDIO]") == "Hello."
    assert drop_hallucinations("Hello. [Music] Thanks for watching!") == "Hello."
    assert drop_hallucinations("Play [Music] ♪ now") == "Play [Music] ♪ now"
    assert drop_hallucinations("I like music") == "I like music"


def test_trailing_sound_tags_require_matching_brackets():
    from whisperkey.reading import drop_hallucinations

    for sound in (
        "Applause", "Laughter", "laughs", "inaudible", "silence", "NOISE",
        "ALKIŞ", "gülüşmeler", "SESSİZLİK",
    ):
        assert drop_hallucinations(f"OK. [{sound}]") == "OK."
        assert drop_hallucinations(f"({sound})") == ""
    assert drop_hallucinations("OK. [Music] (applause) [noise]") == "OK."
    for text in ("[Applause] was loud", "I heard noise", "[noise)", "(laughs]", "[notes]"):
        assert drop_hallucinations(text) == text


def test_uppercase_whisper_outros_match_english_and_turkish_foldings():
    from whisperkey.reading import drop_hallucinations

    assert drop_hallucinations("Hello. THANKS FOR WATCHING") == "Hello."
    assert drop_hallucinations("OK. SUBTITLES BY THE AMARA.ORG COMMUNITY") == "OK."
    assert drop_hallucinations("Bunu yarın yaparız. ALTYAZI M.K.") == "Bunu yarın yaparız."
    assert drop_hallucinations("Tamam. İZLEDİĞİNİZ İÇİN TEŞEKKÜRLER") == "Tamam."


@pytest.mark.parametrize(
    "phrase,in_sentence",
    (
        pytest.param("Sottotitoli creati dalla comunità Amara.org", "Ho visto sottotitoli creati dalla comunità Amara.org", id="it-credit"),
        pytest.param("Grazie per la visione", "Ha detto grazie per la visione", id="it-outro"),
        pytest.param("Napisy stworzone przez społeczność Amara.org", "To są napisy stworzone przez społeczność Amara.org", id="pl-credit"),
        pytest.param("Dziękuję za oglądanie", "Powiedział dziękuję za oglądanie", id="pl-outro"),
        pytest.param("Ondertiteld door de Amara.org gemeenschap", "Dit is ondertiteld door de Amara.org gemeenschap", id="nl-credit"),
        pytest.param("Vielen Dank fürs Zuschauen", "Er sagte vielen Dank fürs Zuschauen", id="de-outro"),
        pytest.param("Merci d'avoir regardé cette vidéo", "Il a dit merci d'avoir regardé cette vidéo", id="fr-outro"),
        pytest.param("Спасибо за просмотр", "Он сказал спасибо за просмотр", id="ru-outro"),
        pytest.param("Cảm ơn các bạn đã theo dõi", "Tôi muốn nói cảm ơn các bạn đã theo dõi", id="vi-outro"),
    ),
)
def test_multilingual_outros_only_drop_final_sentence(phrase, in_sentence):
    from whisperkey.reading import drop_hallucinations

    assert drop_hallucinations(phrase) == ""
    assert drop_hallucinations(f"Hello. {phrase}.") == "Hello."
    assert drop_hallucinations(in_sentence) == in_sentence
    nonfinal = f"{phrase}. Next sentence."
    assert drop_hallucinations(nonfinal) == nonfinal


@pytest.mark.parametrize(
    "full,expected_prefix,standalone,in_sentence",
    (
        pytest.param("こんにちは。ご視聴ありがとうございました。", "こんにちは。", "ご視聴ありがとうございました", "今日はご視聴ありがとうございました", id="ja-outro"),
        pytest.param("안녕하세요. 시청해주셔서 감사합니다!", "안녕하세요.", "시청해주셔서 감사합니다", "오늘 시청해주셔서 감사합니다", id="ko-outro"),
        pytest.param("你好。谢谢观看。", "你好。", "谢谢观看", "今天谢谢观看", id="zh-outro"),
    ),
)
def test_multilingual_cjk_outros_only_drop_final_sentence(full, expected_prefix, standalone, in_sentence):
    from whisperkey.reading import drop_hallucinations

    assert drop_hallucinations(full) == expected_prefix
    assert drop_hallucinations(standalone) == ""
    assert drop_hallucinations(in_sentence) == in_sentence
    nonfinal = f"{standalone}。Next sentence."
    assert drop_hallucinations(nonfinal) == nonfinal


@pytest.mark.parametrize(
    "text,expected",
    (
        ("こんにちは！ご視聴ありがとうございました！", "こんにちは！"),
        ("你好？谢谢观看", "你好？"),
    ),
)
def test_multilingual_cjk_fullwidth_sentence_boundaries(text, expected):
    from whisperkey.reading import drop_hallucinations

    assert drop_hallucinations(text) == expected


def test_leading_newline_does_not_repeat_heading_in_body():
    raw = "\n## Title\nbody text.\n\n## Two\nmore."
    assert chapters(raw) == [("Title", "body text."), ("Two", "more.")]


def test_clean_drops_bare_www_addresses():
    assert clean("see www.example.com/docs now") == "see now"
    assert clean("WWW.Example.org?q=1 and https://example.org") == "and"


def test_clean_keeps_punctuation_and_outer_brackets_around_a_url():
    assert clean("See (https://example.com/a) for more") == "See for more"
    assert clean("See [https://example.com/a] for more") == "See for more"
    assert clean("See https://example.com/a.") == "See ."
    assert clean("https://en.wikipedia.org/wiki/Foo_(bar)") == ""
    assert clean("See (https://en.wikipedia.org/wiki/Foo_(bar)) now") == "See now"
    assert clean("See (www.example.com/a) now.") == "See now."
    assert clean("Visit www.example.com/docs.") == "Visit ."
    assert clean("[a]() b") == "[a]() b"


def test_clean_keeps_email_addresses_and_filenames():
    text = "mail me@www.example.com or www.team.dev@example.com about notes.txt"
    assert clean(text) == text
    assert clean("open www.txt") == "open www.txt"


def test_clean_reads_links_whose_url_contains_parentheses():
    assert clean("[Foo](https://en.wikipedia.org/wiki/Foo_(bar)) end") == "Foo end"
    assert clean("See [a](http://x/a(b)c(d)) and [b](http://y)") == "See a and b"
    assert clean("![diagram](img_(1).png) here") == "diagram here"
    assert clean('[a](http://x "title (v2)") b') == "a b"
    # Ordinary links, titles and unbalanced parentheses behave as before.
    assert clean('[link](http://x "title") and [b](<http://y>)') == "link and b"
    assert clean("[a](unbalanced ( b") == "[a](unbalanced ( b"
    assert clean("[a]() b") == "[a]() b"


def test_clean_reads_links_with_nested_parentheses():
    # Two and three levels of unescaped balanced parentheses per CommonMark.
    assert clean("See [guide](docs/chapter_(old_(v2)).md).") == "See guide."
    assert clean("(See [guide](docs/chapter_(old_(v2)).md))") == "(See guide)"
    assert clean("See [guide](docs/a_(b_(c_(d))).md).") == "See guide."
    assert clean("See [a](https://example.com/a_(b_(c_(d)))_e_(f)) and [b](http://y)") == "See a and b"
    assert clean('[a](http://x "title (v2 (final (rc1)))") b') == "a b"


def test_clean_reads_images_with_nested_parentheses():
    assert clean("See ![diagram](img_(old_(v2)).png) here") == "See diagram here"
    assert clean("See ![diagram](img_(a_(b_(c))).png) here") == "See diagram here"
    assert clean("Logo: ![](img_(old_(v2)).png) done") == "Logo: done"
    assert clean("See ![diagram]() here") == "See diagram here"
    assert clean("Build [![passing](badge_(v1_(rc1)).svg)](docs/ci_(old_(v2)).md) ok") == "Build passing ok"


def test_clean_preserves_unbalanced_and_overly_nested_parentheses():
    assert clean("[guide](docs/chapter_(old_(v2).md)") == "[guide](docs/chapter_(old_(v2).md)"
    assert clean("![diagram](img_(old_(v2).png)") == "![diagram](img_(old_(v2).png)"
    # Four levels exceed the three-level CommonMark minimum bound and stay untouched.
    assert clean("See [guide](docs/a_(b_(c_(d_(e)))).md).") == "See [guide](docs/a_(b_(c_(d_(e)))).md)."
    assert clean("See ![diagram](img_(a_(b_(c_(d)))).png) here") == "See ![diagram](img_(a_(b_(c_(d)))).png) here"
    unclosed = "[a](" + "(((x)))" * 2_000
    start = time.perf_counter()
    assert clean(unclosed) == unclosed
    assert time.perf_counter() - start < 1


def test_titles_and_reference_abbreviations_stay_with_their_text():
    assert sentences("Prof. Smith came. Ok.") == ["Prof. Smith came.", "Ok."]
    assert sentences("Doç. Dr. Ali geldi. Tamam.") == ["Doç. Dr. Ali geldi.", "Tamam."]
    assert sentences("Bkz. bölüm 3. Son.") == ["Bkz. bölüm 3.", "Son."]
    assert sentences("Approx. 5 items. Fig. 2 shows it.") == [
        "Approx. 5 items.", "Fig. 2 shows it.",
    ]


@pytest.mark.parametrize("text", [
    "She has a Ph.D. in physics.",
    "Mt. Everest is high.",
    "Lt. Lee met Capt. Jones.",
    "Sra. Ruiz spoke to Mme. Martin.",
    "It opened on Jan. 5 in Paris.",
    "From Sept. 1 to Dec. 31.",
    "Das ist d. h. gut.",
    "Obst (z. B. Äpfel) usw. und mehr.",
    "Z.\u00a0B. Berlin.",
    "Das geht, d. h., es funktioniert.",
])
def test_read_aloud_keeps_common_abbreviations_together(text):
    assert sentences(text + " Next.") == [text, "Next."]


@pytest.mark.parametrize("text", [
    "Das kostet ca. 5 Euro.",
    "Rot bzw. blau.",
    "Siehe Nr. 5 unten.",
    "La Dra. Ruiz habla.",
    "Compare cf. Smith.",
    "Smith et al. 2020 found it.",
    "Smith et al. (2020) found it.",
    "Smith et al. [5] found it.",
    "Smith et al. found it.",
    "Eq. 5 holds.",
    "See Ref. 7 too.",
])
def test_read_aloud_keeps_abbreviations_with_their_continuations(text):
    assert sentences(text + " Next.") == [text, "Next."]


@pytest.mark.parametrize(("text", "expected"), [
    ("This was shown by Smith et al. The next study disagreed.",
     ["This was shown by Smith et al.", "The next study disagreed."]),
    ("It ends with al. lower case follows.", ["It ends with al.", "lower case follows."]),
    ("Read the ref. Then stop.", ["Read the ref.", "Then stop."]),
    ('They wrote "Eq." 5 times.', ['They wrote "Eq."', "5 times."]),
    ("Smith et al.\n2020 was different.", ["Smith et al.", "2020 was different."]),
])
def test_read_aloud_keeps_boundaries_after_contextual_abbreviations(text, expected):
    assert sentences(text) == expected


def test_months_and_single_letters_can_still_end_sentences():
    assert sentences("I called Jan. She answered.") == ["I called Jan.", "She answered."]
    assert sentences("We left in May. 5 stayed.") == ["We left in May.", "5 stayed."]
    assert sentences("Plan d. Try again.") == ["Plan d.", "Try again."]
    assert sentences("Ende d.\nh. weiter") == ["Ende d.", "h.", "weiter"]


def test_no_is_an_abbreviation_only_before_a_number():
    assert sentences("No. 5 is here. Yes.") == ["No. 5 is here.", "Yes."]
    assert sentences("No. I won't.") == ["No.", "I won't."]


def test_page_volume_and_section_references_stay_with_their_number():
    assert sentences("See p. 5. Then stop.") == ["See p. 5.", "Then stop."]
    assert sentences("See pp. 5-7 now.") == ["See pp. 5-7 now."]
    assert sentences("Vol. 2, ch. 3 and sec. 4.1 apply. Done.") == [
        "Vol. 2, ch. 3 and sec. 4.1 apply.", "Done.",
    ]
    assert sentences("Read it (p. 5). Then stop.") == ["Read it (p. 5).", "Then stop."]


def test_page_volume_and_section_abbreviations_can_end_a_sentence():
    assert sentences("Turn down the vol. Then stop.") == ["Turn down the vol.", "Then stop."]
    assert sentences("Wait a sec. I'm coming.") == ["Wait a sec.", "I'm coming."]
    assert sentences('He said "Wait a sec." 3 people came.') == [
        'He said "Wait a sec."', "3 people came.",
    ]
    # A capital P is still an initial.
    assert sentences("P. Smith came. Ok.") == ["P. Smith came.", "Ok."]


def test_setext_headings_become_chapters():
    raw = "Title\n=====\nbody one.\n\nOther\n-----\nbody two."
    assert chapters(raw) == [("Title", "body one."), ("Other", "body two.")]
    # The underline may be followed by a blank line before the body.
    assert chapters("Title\n=====\n\nbody one.") == [("Title", "body one.")]
    # A setext heading after an ATX heading starts its own chapter.
    assert chapters("# A\ntext\n\nTitle\n=====\nbody one.") == [
        ("A", "text"), ("Title", "body one."),
    ]


def test_clean_drops_setext_underlines():
    assert clean("Title\n=====\nbody") == "Title\nbody"
    assert clean("Title\n-----\nbody") == "Title\nbody"
    assert clean("Title\n=====\n\nbody") == "Title\n\nbody"
    # A "---" alone after a blank line is a thematic break, not an underline.
    assert clean("one\n\n---\n\ntwo").split() == ["one", "two"]


def test_tilde_fence_hides_headings_and_ends_at_a_longer_fence():
    raw = "## Plan\n\nStart.\n  ~~~py\n\n## Hidden\n\ncode\n~~~~  \n## Result\nDone."
    assert chapters(raw) == [("Plan", "Start."), ("Result", "Done.")]
    assert clean("~~~\nx = 1\n~~~\nafter") == "after"


def test_only_a_matching_fence_on_its_own_line_closes_code():
    raw = "````md\r\n```\r\n~~~\r\n```` more\r\nstill code\r\n````\r\nafter"
    assert clean(raw) == "after"


def test_unclosed_fences_hide_the_rest_of_a_partial_reply():
    for fence in ("```py", "~~~~"):
        raw = f"text\n{fence}\nx = 1\n\n## Hidden\nmore code"
        assert clean(raw) == "text"
        assert chapters(raw) == [("text", "text")]


def test_inline_markers_do_not_swallow_following_lines():
    assert "still here" in clean("before ~~~ example\nstill here")
    assert "still here" in clean("```inline```\nstill here")
    assert "still here" in clean("> ```inline```\n> still here")


def test_quoted_code_is_not_spoken_or_made_into_chapters():
    raw = "> Example\n> ```js\n> const x = 5\n> ```\n\nDone."
    assert sentences(clean(raw)) == ["Example", "Done."]
    assert chapters(raw) == [("Example", "Example"), ("Done.", "Done.")]
    alert = "> [!NOTE]\n> Watch out.\n> ```py\n> x = 1\n> ```\n> Still here."
    assert sentences(clean(alert)) == ["Note:", "Watch out.", "Still here."]


def test_nested_fence_needs_a_matching_closer_at_the_same_quote_depth():
    raw = "> Outer\n> > ~~~~py\n> > ~~~\n> > > ~~~~\n> > still code\n> > ~~~~~\n> > Inner\n> End"
    assert sentences(clean(raw)) == ["Outer", "Inner", "End"]
    assert clean("```\n> ```\nstill code\n```\nAfter.") == "After."


def test_unclosed_fence_ends_with_its_quote():
    raw = "> Example\n> ```js\n> const x = 5\n## Next\nBody."
    assert chapters(raw) == [("Example", "Example"), ("Next", "Body.")]
    nested = "> Outer\n> > ~~~py\n> > x = 1\n> Back in outer.\nDone."
    assert sentences(clean(nested)) == ["Outer", "Back in outer.", "Done."]


def test_block_tags_separate_words():
    assert clean("<details><summary>More</summary>hidden</details>") == "More hidden"
    assert clean('<DIV class="item">one</DIV><p>two<br/>three</p>') == "one two\nthree"
    assert clean("<tr><td>first</td><td>second</td></tr>") == "first second"


def test_inline_tags_keep_word_parts_together():
    assert clean("<b>bold</b>er and <em>fast</em>est") == "bolder and fastest"


def test_clean_unescapes_ascii_punctuation_without_treating_it_as_markup():
    assert clean(r"a \*literal\* star") == "a *literal* star"
    assert clean(r"\_not italic\_ and \#not heading") == "_not italic_ and #not heading"
    assert clean(r"\# Heading text") == "# Heading text"
    assert clean(r"**bold** and \*literal\*") == "bold and *literal*"
    assert clean(r"a \\*bold* b") == r"a \bold b"
    assert clean(r"C:\Users\name") == r"C:\Users\name"
    assert clean(r"see `a\*b` and \*c\*") == r"see a\*b and *c*"


def test_clean_drops_hard_break_backslash_but_keeps_newline():
    assert clean("first line\\\nsecond line") == "first line\nsecond line"
    assert clean("first\\\r\nsecond") == "first\nsecond"


def test_clean_preserves_literal_backslashes_at_line_ends():
    assert clean("first\\\\\nsecond") == "first\\\nsecond"
    assert clean("first\\\\\\\nsecond") == "first\\\nsecond"
    assert clean("before `a\\\nb` after") == "before a\\\nb after"
    assert clean("last\\") == "last\\"


def test_clean_reads_github_alerts_as_labels():
    for label in ("Note", "Tip", "Important", "Warning", "Caution"):
        assert clean(f"> [!{label.upper()}]\n> Read this.") == f"{label}:\nRead this."
    assert clean("> text\n> > [!tIp]  \n>> Try this.") == "text\nTip:\nTry this."
    assert clean("> text\n\n> [!note]") == "text\n\nNote:"


@pytest.mark.parametrize(("marker", "spoken"), [
    ("[!note]- Title", "Title"),
    ("[!info] Title", "Title"),
    ("[!quote] Someone", "Someone"),
    ("[!todo]", "Todo:"),
    ("[!NOTE] example", "example"),
    ("[!OTHER]", "Other:"),
    ("[!my-type]+ **Custom title**", "Custom title"),
    ("[!info]-  ", "Info:"),
])
def test_read_aloud_uses_the_callout_title_or_type(marker, spoken):
    parts = chapters(f"> {marker}\n> Body.")
    assert [s for _, body in parts for s in sentences(body)] == [spoken, "Body."]


def test_clean_keeps_literal_alert_markers():
    assert clean("[!NOTE]") == "[!NOTE]"
    assert clean("> text\n> [!NOTE]") == "text\n[!NOTE]"
    assert clean("[!info] Title") == "[!info] Title"
    assert clean("> text\n> [!info]- Title") == "text\n[!info]- Title"
    assert clean("> [!info](page.md)") == "!info"
    assert clean("> `[!NOTE]`") == "[!NOTE]"


def test_clean_reads_markdown_containers_as_labels_and_keeps_titles():
    assert sentences(clean(":::tip\nUse it.\n:::")) == ["Tip:", "Use it."]
    for label in ("Note", "Tip", "Info", "Warning", "Danger", "Caution", "Important"):
        assert clean(f":::{label.lower()}\nRead this.\n:::") == f"{label}:\nRead this."
    assert clean(":::tip Use *this*\nRead this.\n:::\nNext.") == "Tip: Use this\nRead this.\nNext."
    assert clean(":::: warning Custom title\nRead this.\n::::") == "Warning: Custom title\nRead this."


def test_clean_keeps_literal_colons_and_unknown_container_names():
    assert clean("inline ::: marker") == "inline ::: marker"
    assert clean("`:::`") == ":::"
    assert clean(":::unknown") == ":::unknown"
    assert clean(":::tipster") == ":::tipster"


def test_clean_strips_nested_blockquotes():
    assert clean("> > quoted reply\n>> also nested") == "quoted reply\nalso nested"
    assert clean("  >\t>deep\n>\n> last") == "deep\n\nlast"
    assert clean("> ordinary quote\nnext line") == "ordinary quote\nnext line"


def test_clean_keeps_literal_greater_than_characters():
    assert clean("value > 2 and 4 >> 1") == "value > 2 and 4 >> 1"
    assert clean(r"\> escaped") == "> escaped"
    assert clean("`>` literal") == "> literal"
    assert clean("`>>` literal") == ">> literal"


def test_clean_drops_emoji_shortcodes():
    assert clean("Shipped :rocket: today :tada:") == "Shipped today"
    assert clean(":+1: Ready :white_check_mark: :-1: :100:") == "Ready"


def test_clean_keeps_colons_in_ordinary_text():
    text = "Note: start at 10:30:45 with a 1:2 ratio"
    assert clean(text) == text
    assert clean(r"\:rocket:") == ":rocket:"
    assert clean("esp_hal::gpio::Output") == "esp hal::gpio::Output"
    assert clean("std::vector::iterator") == "std::vector::iterator"


def test_replacements_match_whole_words_and_keep_written_case():
    text = "JASON, jasonic and Get Hub."
    assert apply_replacements(text, {}) == text
    table = {"jason": "JSON", "get hub": "GitHub"}
    assert apply_replacements(text, table) == "JSON, jasonic and GitHub."


def test_replacements_handle_turkish_letters():
    table = {"istanbul": "İstanbul", "ışık": "Işık"}
    assert apply_replacements("İSTANBUL, IŞIK!", table) == "İstanbul, Işık!"


def test_replacements_prefer_longer_phrases_without_rewriting_output():
    table = {"get": "fetch", "get hub": "GitHub", "github": "site"}
    assert apply_replacements("get hub, get GitHub", table) == "GitHub, fetch site"


def test_replacements_are_literal_on_both_sides():
    table = {"c++": "C++", "a.b": r"\1"}
    assert apply_replacements("c++ a.b axb", table) == r"C++ \1 axb"


def test_decode_text_utf32_le_and_be_boms():
    text = "# Title\n\nMerhaba dünya."
    le_data = b"\xff\xfe\x00\x00" + text.encode("utf-32-le")
    be_data = b"\x00\x00\xfe\xff" + text.encode("utf-32-be")
    assert decode_text(text.encode("utf-32")) == text
    assert decode_text(le_data) == text
    assert decode_text(be_data) == text
    assert "\x00" not in decode_text(le_data)
    assert decode_text(b"\xff\xfe\x00\x00") == ""
    assert decode_text(b"\x00\x00\xfe\xff") == ""
    assert chapters(decode_text(le_data)) == [("Title", "Merhaba dünya.")]
    assert chapters(decode_text(be_data)) == [("Title", "Merhaba dünya.")]


def test_decode_text_utf16_le_and_be_boms():
    text = "# Title\n\nMerhaba dünya."
    assert decode_text(text.encode("utf-16")) == text
    assert decode_text(b"\xff\xfe" + text.encode("utf-16-le")) == text
    assert decode_text(b"\xfe\xff" + text.encode("utf-16-be")) == text
    assert chapters(decode_text(b"\xff\xfe" + text.encode("utf-16-le"))) == [
        ("Title", "Merhaba dünya.")
    ]


def test_decode_text_utf8_bom_keeps_heading():
    raw = "# Title\n\nBody text."
    decoded = decode_text(raw.encode("utf-8-sig"))
    assert decoded == raw
    assert chapters(decoded) == [("Title", "Body text.")]


def test_decode_text_plain_utf8():
    raw = "# Başlık\n\nPlain UTF-8."
    assert decode_text(raw.encode("utf-8")) == raw


def test_decode_text_falls_back_to_system_code_page_with_replace(monkeypatch):
    monkeypatch.setattr("whisperkey.reading.locale.getpreferredencoding", lambda _: "cp1252")
    # 0xe9 is 'é' in cp1252; 0x81 is undefined in cp1252 and becomes the replacement char.
    assert decode_text(b"caf\xe9 \x81") == "café \ufffd"


def test_decode_text_never_raises_on_a_file_that_is_still_being_written():
    assert decode_text("Merhaba".encode("utf-16")[:-1]) == "Merhab\ufffd"
    for cut in (1, 2, 3):
        assert decode_text((b"\xff\xfe\x00\x00" + "Merhaba".encode("utf-32-le"))[:-cut]) == (
            "Merhab\ufffd"
        )
        assert decode_text((b"\x00\x00\xfe\xff" + "Merhaba".encode("utf-32-be"))[:-cut]) == (
            "Merhab\ufffd"
        )
    assert decode_text(b"\xef\xbb\xbfcaf\xe9") == "caf\ufffd"


def test_clean_and_chapters_drop_yaml_front_matter():
    raw = "---\ntitle: x\ndate: 2026\n---\n\n# Hi\n\nText."
    assert sentences(clean(raw)) == ["Hi", "Text."]
    assert chapters(raw) == [("Hi", "Text.")]

    ellipsis = "---\r\ntitle: x\r\n...\r\n\r\n# Hi\r\n\r\nText."
    assert sentences(clean(ellipsis)) == ["Hi", "Text."]
    assert chapters(ellipsis) == [("Hi", "Text.")]

    with_blank_inside = "---\ntitle: x\n\ntags:\n  - note\n---\n\n# Hi\n\nText."
    assert sentences(clean(with_blank_inside)) == ["Hi", "Text."]
    assert chapters(with_blank_inside) == [("Hi", "Text.")]

    assert clean("---\n---\n\n# Hi") == "Hi"
    assert clean("---\ntitle: x\n---\n") == ""
    assert chapters("---\ntitle: x\n---\n") == []


def test_front_matter_accepts_the_usual_yaml_lines():
    raw = (
        "---\n# made by a tool\n\"title\": x\ndate created: 2026-12-22\ntags:\n- a\n  - b\n"
        "links: [\n  one,\n]\nsummary: |\n  Some prose.\n\n  More prose.\nurl: https://a.b/c\n"
        "---\n\nText."
    )
    assert clean(raw) == "Text."
    assert clean(raw.replace("\n", "\r\n")) == "Text."
    assert chapters(raw) == [("Text.", "Text.")]


@pytest.mark.parametrize("block", [
    "First paragraph.\n\nMore of it.",
    "Intro line.\n\n# One\n\nBody one.",
    "# Title\n\nBody.",
    "# Title\n\n- first\n- second",
    "- first\n- second",
    "Note: this is prose.\n\nMore of it.",
    "https://example.com is prose.",
])
def test_text_between_a_leading_rule_and_the_next_one_is_kept(block):
    raw = f"---\n{block}\n\n---\n\nEnd."
    assert sentences(clean(raw)) == [*sentences(clean(block)), "End."]
    assert chapters(raw)[-1][1].endswith("End.")
    assert len(chapters(raw)) > 1


def test_long_unclosed_front_matter_is_fast():
    for line in ("title: x\n", "  \n", "\r\n", "- a\r\n", "# a\n"):
        raw = "---\ntitle: x\n" + line * 50_000
        start = time.perf_counter()
        assert reading._drop_front_matter(raw) == raw
        assert time.perf_counter() - start < 1


def test_unclosed_front_matter_is_kept():
    raw = "---\ntitle: x\ndate: 2026\n\nText."
    assert sentences(clean(raw)) == ["title:", "x", "date:", "2026", "Text."]
    assert chapters(raw) == [
        ("title: x date: 2026", "title: x\ndate: 2026"),
        ("Text.", "Text."),
    ]


def test_leading_horizontal_rule_and_non_leading_dashes_keep_text():
    leading_hr = "---\n\nFirst paragraph.\n\n---\n\nSecond paragraph."
    assert sentences(clean(leading_hr)) == ["First paragraph.", "Second paragraph."]
    assert chapters(leading_hr) == [
        ("First paragraph.", "First paragraph."),
        ("Second paragraph.", "Second paragraph."),
    ]

    mid_doc = "Intro.\n\n---\ntitle: x\n---\n\nAfter."
    assert sentences(clean(mid_doc)) == ["Intro.", "title:", "x", "After."]
    assert chapters(mid_doc) == [
        ("Intro.", "Intro."),
        ("title: x", "title: x"),
        ("After.", "After."),
    ]

    # A leading newline means --- is not the very first line.
    assert sentences(clean("\n---\ntitle: x\n---\n\nAfter.")) == [
        "title:", "x", "After.",
    ]

    # Closing delimiter must stand on its own line.
    not_closed = "---\ntitle: x\n--- not a close\n\nAfter."
    assert "title:" in clean(not_closed)
    assert "After." in clean(not_closed)

    # A later chapter starting with --- must not be stripped as front matter.
    later_chapter = "# One\n\nBody.\n\n---\nkey: val\n---\n\nEnd."
    assert "key:" in " ".join(body for _title, body in chapters(later_chapter))


def test_clean_and_chapters_drop_toml_front_matter():
    raw = '+++\ntitle = "Post"\ndate = 2026-01-01\n+++\n\n# Body\n\nHello.'
    assert sentences(clean(raw)) == ["Body", "Hello."]
    assert chapters(raw) == [("Body", "Hello.")]
    multi = (
        '+++ \t\r\nsummary = """\r\na\r\nb\r\n"""\r\n'
        "note = '''\r\nc\r\n'''\r\n+++  \r\n\r\n# Body\r\n\r\nHello."
    )
    assert sentences(clean(multi)) == ["Body", "Hello."]
    assert chapters(multi) == [("Body", "Hello.")]
    assert clean("+++\n+++\n\n# Body") == "Body"
    assert clean('+++\ntitle = "x"\n+++') == ""
    assert chapters('+++\ntitle = "x"\n+++') == []


def test_toml_front_matter_edge_cases_keep_text():
    unclosed = '+++\ntitle = "x"\n\nHello.'
    assert sentences(clean(unclosed)) == ['title = "x"', "Hello."]
    assert chapters(unclosed) == [('+++ title = "x"', '+++\ntitle = "x"'), ("Hello.", "Hello.")]
    mid = 'Intro.\n\n+++\ntitle = "x"\n+++\n\nAfter.'
    assert sentences(clean(mid)) == ["Intro.", 'title = "x"', "After."]
    assert chapters(mid)[1] == ('+++ title = "x" +++', '+++\ntitle = "x"\n+++')
    assert 'title = "x"' in clean('\n+++\ntitle = "x"\n+++\n\nAfter.')
    assert 'title = "x"' in clean('+++\ntitle = "x"\n+++ not a close\n\nAfter.')
    for mixed in ('+++\ntitle = "x"\n---\n\nAfter.', '+++\ntitle = "x"\n...\n\nAfter.'):
        assert 'title = "x"' in clean(mixed)
        assert 'title = "x"' in " ".join(body for _, body in chapters(mixed))
    assert "title:" in clean("---\ntitle: x\n+++\n\nAfter.")
    assert chapters('+++\ntitle = "x"\n---\na = "y"\n+++\n\n# Body\n\nHello.') == [("Body", "Hello.")]
    assert 'title = "x"' in clean('---\ntitle: a\n---\n+++\ntitle = "x"\n+++\n\nAfter.')

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("## Install {#install}", "Install"),
        ("## Install {#install .wide}", "Install"),
        ("## Install {#install .wide role=tab}", "Install"),
        ("## Install ## {#install}", "Install"),
        ("## The {name} field", "The {name} field"),
        ("## Use {x}", "Use {x}"),
    ],
)
def test_clean_heading_attributes(raw, expected):
    assert reading.clean(raw) == expected


def test_chapters_heading_attributes():
    assert reading.chapters("## Install {#install}\n\nRun setup.") == [
        ("Install", "Run setup.")
    ]

def test_obsidian_block_ids_heading_links_and_inline_footnotes_are_not_read():
    assert clean("The deadline is Friday. ^deadline") == "The deadline is Friday."
    assert clean("^deadline\n\nAfter.") == "After."
    assert clean("See [[Notes#Budget]] and [[#Budget]].") == "See Notes, Budget and Budget."
    assert clean("See [[Notes^abc]].") == "See Notes."
    assert clean("See [[Notes#Budget^abc]].") == "See Notes, Budget."
    assert clean("See [[Notes#Budget|the plan]].") == "See the plan."
    assert clean("It grew.^[Source: annual report.] Then it fell.") == "It grew. Then it fell."
    assert clean("It grew.^[See [the report](https://example.com).] Then.") == "It grew. Then."
    assert clean("x^2 and a^2 + b^2") == "x^2 and a^2 + b^2"
    assert clean("A ^ in the middle ^abc") == "A ^ in the middle"


@pytest.mark.parametrize(("start", "end"), [
    ("<script>", "</script>"),
    ('<ScRiPt type="module">', "</SCRIPT>"),
    ('<STYLE media="screen">', "</style>"),
])
def test_read_aloud_skips_script_and_style_blocks(start, end):
    inline = f"Before{start}hidden{end}after."
    assert clean(inline) == "Before after."
    assert chapters(inline) == [("Before after.", "Before after.")]
    block = f"{start}\nlet x = 1;\n\n## Hidden\n\np {{ color: red }}\n{end}"
    raw = f"Before.\n\n{block}\n\nAfter."
    assert clean(raw).split() == ["Before.", "After."]
    assert chapters(raw) == [("Before.", "Before."), ("After.", "After.")]


@pytest.mark.parametrize("tag", ["script", "style"])
def test_read_aloud_keeps_code_examples_and_text_after_unclosed_tags(tag):
    example = f"Use `<{tag}>` and `</{tag}>`."
    spoken = example.replace("`", "")
    assert clean(example) == spoken
    assert chapters(example) == [(spoken, spoken)]
    raw = f"Before.\n\n<{tag}>Still here.\n\nAfter."
    assert clean(raw).split() == ["Before.", "Still", "here.", "After."]
    assert [body for _, body in chapters(raw)] == ["Before.", "Still here.", "After."]


def test_read_aloud_ignores_closing_tag_in_code():
    raw = "Before.\n\n<script>Still here.\n\nType `</script>` here."
    assert clean(raw).split() == ["Before.", "Still", "here.", "Type", "</script>", "here."]
    assert [body for _, body in chapters(raw)] == ["Before.", "Still here.", "Type </script> here."]


def test_read_aloud_skips_script_with_quoted_angle_and_indented_closer():
    raw = "Before.\n\n<script data-test='x < y'>hidden()\n\n    </script>\n\nAfter."
    assert clean(raw).split() == ["Before.", "After."]
    assert chapters(raw) == [("Before.", "Before."), ("After.", "After.")]


def test_many_unclosed_script_tags_keep_the_text():
    raw = "<script>" * 10000 + "Keep this.</p>"
    start = time.perf_counter()
    assert clean(raw) == "Keep this."
    assert chapters(raw) == [("Keep this.", "Keep this.")]
    assert time.perf_counter() - start < 1


def test_read_aloud_skips_script_containing_style_markup():
    raw = 'Before. <script>const css = "<style>body{}</style>"; alert(2);</script> After.'
    assert clean(raw) == "Before. After."
    assert chapters(raw) == [("Before. After.", "Before. After.")]


def test_opening_script_tag_in_comment_does_not_hide_prose():
    raw = "Before. %% <script> %% Keep this. <script>skip()</script> After."
    assert clean(raw) == "Before. Keep this. After."
    assert [body for _, body in chapters(raw)] == ["Before. Keep this. After."]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_indented_script_example_does_not_hide_later_paragraphs(newline):
    raw = "Before.\n\n    <script>\n\nKeep this.\n\n<script>hidden()</script>"
    raw = raw.replace("\n", newline)
    assert clean(raw).split() == ["Before.", "Keep", "this."]
    assert [body for _, body in chapters(raw)] == ["Before.", "Keep this."]


@pytest.mark.parametrize("raw", [
    "<style>1</style> <script>2</script> Keep me.",
    "  <script>hidden()</script> Keep me.",
    '    const example = "<script>";\n\nKeep me.\n\n<script>skip()</script>',
])
def test_script_removal_preserves_nearby_prose(raw):
    assert clean(raw) == "Keep me."
    assert chapters(raw) == [("Keep me.", "Keep me.")]


def test_script_in_list_continuation_is_not_read_aloud():
    raw = "- Item\n\n    <script>skip()</script>\n\n  Keep me."
    assert clean(raw).split() == ["Item", "Keep", "me."]
    assert [body for _, body in chapters(raw)] == ["Item", "Keep me."]


def test_indented_html_example_does_not_change_the_following_heading():
    raw = "Before.\n\n    <script>skip()</script>\n\n# Heading\n\nAfter."
    assert chapters(raw) == [("Before.", "Before."), ("Heading", "After.")]


def test_closing_tag_inside_indented_string_does_not_hide_prose():
    raw = '<script>Keep this.\n\n    const example = "</script>";\n\nAfter.'
    assert clean(raw).split() == ["Keep", "this.", "After."]
    assert [body for _, body in chapters(raw)] == ["Keep this.", "After."]
