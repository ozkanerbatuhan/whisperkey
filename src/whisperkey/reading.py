"""What gets read aloud: markdown → plain sentences, split into chapters.

Pure and dependency free (like `states.py`), so it is tested without audio.
"""

from __future__ import annotations

import codecs
import html
import locale
import re
from collections.abc import Iterator

_BLOCK_TAGS = frozenset(
    "address article aside blockquote br dd details dialog div dl dt fieldset figcaption "
    "figure footer form h1 h2 h3 h4 h5 h6 header hgroup hr li main menu nav ol p pre "
    "section summary table tbody td tfoot th thead tr ul".split()
)
_QUOTE_STEP = re.compile(r" {0,3}>[ \t]?")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_CODE_SPAN = r"(?<!`)(?P<ticks>`+)(?!`)(?:[^\r\n]|\r?\n(?![ \t]*\r?\n))+?(?<!`)(?P=ticks)(?!`)"
_ESCAPED_OR_CODE = re.compile(
    rf"(?P<code>{_CODE_SPAN})|\\(?P<esc>[\n!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{{|}}~])"
)


def _without_fences(text: str) -> str:
    """Skip fenced code, including a final block still being streamed."""
    kept = []
    opening = ""
    quote_depth = 0
    for line in text.splitlines(keepends=True):
        depth = pos = 0
        while prefix := _QUOTE_STEP.match(line, pos):
            depth += 1
            pos = prefix.end()
        if opening and depth < quote_depth:
            # An unclosed fence cannot extend beyond its blockquote.
            opening = ""
            kept.append("\n")
        if opening and depth > quote_depth:
            continue  # a quoted example cannot close the outer fence
        match = _FENCE.match(line[pos:].rstrip("\r\n"))
        if match:
            marker, rest = match.groups()
            if opening:
                # Shorter runs and other marker types can be examples inside code.
                if marker.startswith(opening) and not rest.strip(" \t"):
                    opening = ""
                    kept.append("\n")
                continue
            if marker[0] == "~" or "`" not in rest:
                opening = marker
                quote_depth = depth
                continue
        if not opening:
            kept.append(line)
    return "".join(kept)


_LIST_ITEM = re.compile(r"^([ \t]*(?:[-*+]|\d+[.)])[ \t]+)")
_THEMATIC_BREAK = re.compile(r"^ {0,3}([*_-])(?:[ \t]*\1){2,}[ \t]*$")


def _column_width(prefix: str) -> int:
    col = 0
    for ch in prefix:
        col += 4 - (col % 4) if ch == "\t" else 1
    return col


def _indent_width(line: str) -> int:
    return _column_width(line[: len(line) - len(line.lstrip(" \t"))])


def _drop_indented_code(text: str) -> str:
    """Drop CommonMark indented code: 4+ spaces past the enclosing list item."""
    lines = text.split("\n")
    kept: list[str] = []
    list_indents: list[int] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            kept.append(line)
            i += 1
            continue

        indent = _indent_width(line)
        base = list_indents[-1] if list_indents else 0
        code_threshold = base + 4
        after_blank = not kept or not kept[-1].strip()
        if after_blank and indent >= code_threshold:
            # The block runs until a non-blank line indented less than the threshold.
            while i < len(lines) and (
                not lines[i].strip() or _indent_width(lines[i]) >= code_threshold
            ):
                # Keep a standalone closing tag for a block started before the blank line.
                if _RAW_HTML_CLOSE.fullmatch(lines[i].strip()):
                    kept.extend((lines[i].strip(), ""))
                i += 1
            continue

        while list_indents and indent < list_indents[-1]:
            list_indents.pop()

        match = _LIST_ITEM.match(line)
        if match and not _THEMATIC_BREAK.match(line):
            list_indents.append(_column_width(match.group(1)))

        kept.append(line)
        i += 1
    return "\n".join(kept)


_QUOTE_PREFIX = re.compile(r"^[ \t]*(?:>[ \t]*)+")
_ALERT = re.compile(r"\[!([^\[\]\s]+)\][+-]?(?:[ \t]+(.*))?")
_CONTAINER = re.compile(
    r"^ {0,3}:{3,}[ \t]*(note|tip|info|warning|danger|caution|important)"
    r"(?:[ \t]+([^\n]*?))?[ \t]*$",
    re.I | re.M,
)
_CONTAINER_END = re.compile(r"^ {0,3}:{3,}[ \t]*(?:\n|$)", re.M)


def _strip_quotes(text: str) -> str:
    lines = text.split("\n")
    previous_depth = 0
    for i, line in enumerate(lines):
        prefix = _QUOTE_PREFIX.match(line)
        if not prefix:
            previous_depth = 0
            continue
        depth = prefix.group().count(">")
        content = line[prefix.end():]
        # Only a newly opened quote can introduce an alert, including a nested one.
        if depth > previous_depth and (alert := _ALERT.fullmatch(content)):
            content = alert.group(2) or alert.group(1).capitalize() + ":"
        lines[i] = content
        previous_depth = depth
    return "\n".join(lines)


def decode_text(data: bytes) -> str:
    """Decode text bytes using BOM detection, UTF-8, or the system code page."""
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        # Check UTF-32 before UTF-16: UTF-32 LE BOM begins with the UTF-16 LE BOM.
        # The file may be read while it is still being written: never raise.
        return data.decode("utf-32", errors="replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if data.startswith(codecs.BOM_UTF8):
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


def _split_table_row(line: str) -> list[str]:
    cells = re.split(r"(?<!\\)\|", line.strip().removeprefix("|"))
    if cells[-1] == "":
        cells.pop()
    return [cell.strip().replace(r"\|", "|") for cell in cells]


def _read_tables(text: str) -> str:
    """Read short tables row by row; drop bigger ones.

    A pipe in prose is not enough: look for a matching delimiter row.
    """
    lines = text.splitlines()
    kept = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if "|" in line and i + 1 < len(lines) and "|" in lines[i + 1]:
            headers = _split_table_row(line)
            divider = lines[i + 1].strip().removeprefix("|").removesuffix("|").split("|")
            if len(headers) == len(divider) >= 2 and all(
                re.fullmatch(r":?-+:?", cell.strip()) for cell in divider
            ):
                i += 2
                rows = []
                # A line without a pipe is text again, even with no blank line before it.
                while i < len(lines) and "|" in lines[i]:
                    rows.append(_split_table_row(lines[i]))
                    i += 1
                if len(headers) <= 4 and 1 <= len(rows) <= 6:
                    for row in rows:
                        cells = (row + [""] * len(headers))[: len(headers)]
                        pairs = [
                            f"{header} {value}" if header else value
                            for header, value in zip(headers, cells, strict=True)
                            if value
                        ]
                        if pairs:
                            sentence = ", ".join(pairs)
                            kept.append(sentence if sentence[-1] in ".!?" else sentence + ".")
                continue
        # Keep skipping standalone rows from a partially selected table.
        if not line.lstrip().startswith("|"):
            kept.append(line)
        i += 1
    return "\n".join(kept)


_URL_TRAIL = ".,;:!?"
_URL_OPENERS = {"(": ")", "[": "]"}


def _split_url_tail(url: str) -> tuple[str, str]:
    """Return the address and the punctuation that should stay in the sentence.

    A closing bracket stays on the address only when the address opened it,
    so Foo_(bar) is one link and (https://example.com) keeps the outer bracket
    for the caller to drop.
    """
    closers = {closer: opener for opener, closer in _URL_OPENERS.items()}
    trail = ""
    while url:
        last = url[-1]
        if last in _URL_TRAIL:
            trail = last + trail
            url = url[:-1]
            continue
        opener = closers.get(last)
        if opener is not None and url.count(opener) < url.count(last):
            trail = last + trail
            url = url[:-1]
            continue
        break
    return url, trail


def _drop_url(match: re.Match[str]) -> str:
    _address, trail = _split_url_tail(match.group("url"))
    prefix = match.group("pre") or ""
    # `pre` is only "(" and "[", so the closer lookup cannot miss.
    while prefix and trail.startswith(_URL_OPENERS[prefix[-1]]):
        prefix = prefix[:-1]
        trail = trail[1:]
    return prefix + " " + trail


# A YAML front matter block starts on the very first line and closes with --- or ...
# A leading horizontal rule looks the same, so every line has to look like YAML too,
# starting with a "key:". Otherwise the text up to the next rule would be lost.
# The alternatives never match the same line, which keeps an unclosed block fast.
_YAML_KEY = r"""(?:"[^"\r\n]*"|'[^'\r\n]*'|\w[\w .-]*):(?=[ \t\r\n])[^\r\n]*"""
_FRONT_MATTER = re.compile(
    r"\A---[ \t]*\r?\n"
    r"(?:(?:#[^\r\n]*\r?\n)*" + _YAML_KEY + r"\r?\n"
    # Blank, indented, comment, closing bracket, list item or another key.
    r"(?:(?:[ \t#\]}][^\r\n]*|-(?:[ \t][^\r\n]*)?|" + _YAML_KEY + r")?\r?\n)*?)?"
    r"(?:---|\.\.\.)[ \t]*(?:\r?\n|\Z)"
)


# +++ is not a horizontal rule, so multiline values need no TOML parsing or key check.
_TOML_FRONT_MATTER = re.compile(
    r"\A\+\+\+[ \t]*\r?\n(?:[^\r\n]*\r?\n)*?\+\+\+[ \t]*(?:\r?\n|\Z)"
)


def _drop_front_matter(text: str) -> str:
    """Remove leading YAML or TOML front matter, leaving other fences untouched."""
    if text.startswith("+++"):
        return _TOML_FRONT_MATTER.sub("", text, count=1)
    return _FRONT_MATTER.sub("", text, count=1)


# CommonMark requires at least three levels of balanced parentheses in destinations.
_PAREN_1 = r"(?:[^()]|\([^()]*\))"
_PAREN_2 = rf"(?:[^()]|\({_PAREN_1}*\))"
_LINK_DEST_TOKEN = rf"(?:[^()]|\({_PAREN_2}*\))"
_INLINE_IMAGE = re.compile(rf"!\[([^\]]*)\]\({_LINK_DEST_TOKEN}*\)")
_INLINE_LINK = re.compile(rf"\[([^\]]+)\]\({_LINK_DEST_TOKEN}+\)")


_HTML_COMMENT = r"<!--.*?-->"
_OBSIDIAN_COMMENT = r"%%.*?%%"
_INLINE_CODE = r"(?<!`)(?P<ticks>`+)(?!`)(?:(?!\r?\n[ \t]*\r?\n).)+?(?<!`)(?P=ticks)(?!`)"
_COMMENT_OR_CODE = re.compile(
    rf"(?P<code>{_INLINE_CODE})|(?P<html>{_HTML_COMMENT})|{_OBSIDIAN_COMMENT}", re.S
)


_RAW_HTML_CLOSE = re.compile(r"</(?P<close>script|style)\s*>", re.I)
_HTML_BLOCK_TOKEN = re.compile(
    rf"{_ESCAPED_OR_CODE.pattern}|{_HTML_COMMENT}|{_OBSIDIAN_COMMENT}|"
    r"""<(?P<open>script|style)(?:\s(?:[^"'<>]|"[^"]*"|'[^']*')*)?>|"""
    rf"{_RAW_HTML_CLOSE.pattern}",
    re.I | re.S,
)


def _drop_scripts_and_styles(text: str) -> str:
    """Removes complete script and style blocks before splitting paragraphs."""
    if "</" not in text:
        return text
    # Track both tags so an unclosed one cannot hide the rest of the document.
    starts: dict[str, int] = {}
    spans: list[tuple[int, int]] = []
    for match in _HTML_BLOCK_TOKEN.finditer(text):
        if opening := match["open"]:
            starts.setdefault(opening.lower(), match.start())
        elif closing := match["close"]:
            pos = starts.pop(closing.lower(), None)
            if pos is None:
                continue
            # A script can contain a complete style block in a string.
            while spans and spans[-1][0] > pos:
                spans.pop()
            spans.append((pos, match.end()))
            starts = {tag: offset for tag, offset in starts.items() if offset < pos}

    kept = []
    start = 0
    for left, right in spans:
        kept.append(text[start:left])
        start = right
    kept.append(text[start:])
    return " ".join(kept)


def _drop_comments(text: str) -> str:
    """Drop complete HTML and Obsidian comments outside inline code spans."""
    if "<!--" not in text and "%%" not in text:
        return text
    return _COMMENT_OR_CODE.sub(
        lambda m: m.group("code") or (" " if m.group("html") else ""), text
    )


def _drop_backslash_math(text: str) -> str:
    """Distinguish LaTeX delimiters from Markdown escapes like f\\(x\\)."""
    if r"\(" not in text and r"\[" not in text:
        return text

    kept = []
    start = 0
    opener = None
    # Reuse the Markdown scanner so code spans and doubled backslashes stay literal.
    for match in _ESCAPED_OR_CODE.finditer(text):
        esc = match["esc"]
        if esc is None:
            opener = None
        elif esc in "([":
            opener = match
        elif opener and esc in ")]":
            left, opener = opener, None
            if left["esc"] + esc not in ("()", "[]"):
                continue
            body = text[left.end():match.start()]
            if esc == ")" and "\n" in body:
                continue
            # Escaped underscores and literal backslashes aren't math signals.
            if re.search(r"\\[a-zA-Z]|[=^_]", _ESCAPED_OR_CODE.sub(" ", body)):
                kept.append(text[start:left.start()])
                start = match.end()
    kept.append(text[start:])
    return " ".join(kept)


def clean(text: str) -> str:
    """Markdown → plain speech: drop code, links and markup; read short tables."""
    text = _without_fences(_drop_front_matter(text))
    return _clean_markup(_drop_scripts_and_styles(_drop_indented_code(text)))


_INLINE_FOOTNOTE = re.compile(r"(?<!\\)\^\[(?:[^\[\]\n]|\[[^\[\]\n]*\](?:\([^()\n]*\))?)*\]")
_BLOCK_ID = re.compile(r"(?:^|(?<=[ \t]))\^[A-Za-z0-9-]+[ \t\r]*$", re.M)


def _wikilink_words(match: re.Match[str]) -> str:
    """Speak a wikilink as its alias, or as its note and heading names, not its block id."""
    if match.group(3):
        return match.group(3)
    target = re.sub(r"\^[A-Za-z0-9-]+$", "", match.group(1))
    return ", ".join(part.strip() for part in target.split("#") if part.strip())


def _clean_markup(text: str) -> str:
    """`clean()` for text whose code blocks are already gone."""
    text = _drop_setext_underlines(_join_wrapped_lines(text))
    # A tag can close with ">" on its own line. Join it, or it looks like a quote.
    text = re.sub(r"(</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?)\n[ \t]*>", r"\1>", text)
    # Expose quoted table rows before table detection, while alert markers are literal.
    text = _strip_quotes(text)
    text = _CONTAINER_END.sub("", text)
    text = _CONTAINER.sub(
        lambda match: match[1].capitalize() + ":" + (f" {match[2]}" if match[2] else ""), text,
    )
    text = _read_tables(text)
    # Remove trailing heading attributes (IDs, classes and key-value pairs).
    text = re.sub(
        r"^((?: {0,3}>[ \t]?)* {0,3}#{1,6}[ \t]+.*?)[ \t]+\{"
        r"(?:#[\w-]+|\.[\w-]+|[\w-]+=[^\s{}]+)"
        r"(?:[ \t]+(?:#[\w-]+|\.[\w-]+|[\w-]+=[^\s{}]+))*\}[ \t]*$",
        r"\1", text, flags=re.M,
    )

    # Strip closing hashes before inline markup or entities can expose literal hashes.
    # Keep the opener until list cleanup so heading text cannot become another block.
    text = re.sub(
        r"^((?: {0,3}>[ \t]?)* {0,3}#{1,6}(?=[ \t]).*?)[ \t]+#+[ \t]*$",
        r"\1", text, flags=re.M,
    )
    # Shield markup examples (including URLs in attributes) until after URL cleanup.
    # Match escaped punctuation too, so escaped backticks don't start a span.
    masked_code: dict[str, str] = {}
    code_mark = "\ue002"

    def _mask_markup_code(match: re.Match[str]) -> str:
        code = match.group("code")
        if code is None or not re.search(r"<!--|</?[A-Za-z]|\{\{[<%]", code):
            return match.group(0)
        token = f"{code_mark}{len(masked_code)}{code_mark}"
        masked_code[token] = code
        return token

    if "`" in text and ("<" in text or "{{%" in text):
        probe = text + html.unescape(text) if "&" in text else text
        while code_mark in probe:
            code_mark *= 2
        text = _ESCAPED_OR_CODE.sub(_mask_markup_code, text)
    # Strip generator markers before HTML tags or wikilinks can consume part of them.
    text = _TOC_LINE.sub("", text)
    text = re.sub(r"\{\{(?:<[^{}\n]*>|%[^{}\n]*%)\}\}", "", text)
    # Before the arrow rule, which would turn the closing "-->" into ", ".
    text = re.sub(_HTML_COMMENT, " ", text, flags=re.S)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    # Match a whole break before list cleanup can turn "* * *" into "* *".
    text = re.sub(r"^ {0,3}([*_-])(?:[ \t]*\1){2,}[ \t]*(?:\n|$)", "", text, flags=re.M)
    # A reference definition can contain a URL or an angle-bracketed path.
    # Remove it before stripping either, leaving [^note]: lines for the footnote rule.
    text = re.sub(
        r"^[ \t]*\[(?!\^)[^\[\]\n]+\]:[ \t]*(?:<[^<>\n]*>|[^\s<>]+)"
        r"""(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^\n)]*\)))?[ \t]*(?:\n|$)""",
        "", text, flags=re.M,
    )
    # An angle-bracket autolink carries a scheme, so the tag rule ignores it
    # and the URL rule would leave the closing ">" behind: drop the whole link.
    text = re.sub(r"<(?:(?:https?|ftp|file)://|mailto:)[^>\s]+>", " ", text, flags=re.I)
    # A path in angle brackets can look like a tag (<a b.md>, <my file.md>).
    # Unwrap the link before the tag rule deletes the path and leaves [text]().
    angle_dest = r"<[^<>\n]*>"
    text = re.sub(r"!\[([^\]]*)\]\(" + angle_dest + r"\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\(" + angle_dest + r"\)", r"\1", text)
    # A tag name must touch the "<", so "a < b" and "x<5" are left alone.
    # Block boundaries separate words, but inline markup can split a single word.
    text = re.sub(
        r"</?([A-Za-z][A-Za-z0-9-]*)(?:\s[^<>]*)?/?>",
        lambda m: " " if m.group(1).lower() in _BLOCK_TAGS else "",
        text,
    )
    text = html.unescape(text).replace("\xa0", " ")
    # Obsidian comments (may span lines; an unmatched "%%" like "100%% sure" stays).
    text = re.sub(_OBSIDIAN_COMMENT, "", text, flags=re.S)
    # An Obsidian inline footnote is not read, and its text may hold a link.
    text = _INLINE_FOOTNOTE.sub("", text)
    # Images before links: the link rule would leave the leading "!" behind.
    text = _INLINE_IMAGE.sub(r"\1", text)
    # A link needs a destination; an image may have an empty one, as before.
    text = _INLINE_LINK.sub(r"\1", text)
    # Obsidian embeds before wikilinks: the wikilink rule would leave the leading "!".
    text = re.sub(r"!\[\[[^\]]+\]\]", "", text)
    text = re.sub(r"\[\[([^\]|]+)(\|([^\]]+))?\]\]", _wikilink_words, text)
    text = re.sub(r"!?\[(?!\^)([^\[\]\n]+)\]\[(?!\^)[^\[\]\n]*\]", r"\1", text)
    # Leave trailing punctuation, and a closing bracket the address did not open.
    url_char = rf"(?:(?!{code_mark})\S)" if masked_code else r"\S"
    text = re.sub(rf"(?P<pre>[([]*)(?P<url>(?:https?|ftp|file)://{url_char}+)", _drop_url, text)
    # Require a dotted host after www. and skip both sides of email addresses.
    text = re.sub(
        rf"(?P<pre>[([]*)(?P<url>(?<![\w@.-])www\.(?![^\s/?#]*@)[\w-]+\.\w{url_char}*)",
        _drop_url, text, flags=re.I,
    )
    if masked_code:
        text = re.sub(
            rf"{code_mark}\d+{code_mark}",
            lambda m: masked_code.get(m[0], m[0]),
            text,
        )
    # Protect backslash-escaped ASCII punctuation outside inline code spans
    # so markdown cleanup and emphasis rules leave the literal character intact.
    escaped: list[str] = []
    open_tok = "\ue000"
    while open_tok in text:
        open_tok += "\ue000"
    close_tok = "\ue001"
    while close_tok in text:
        close_tok += "\ue001"

    def _protect_literal(raw: str) -> str:
        idx = len(escaped)
        escaped.append(raw)
        return f"{open_tok}{idx}{close_tok}"

    def _protect(match: re.Match[str]) -> str:
        if (code := match.group("code")) is not None:
            if "<!--" not in code:
                return code
            # Keep literal HTML comment closers from turning into arrow pauses.
            return re.sub(
                r"(<!--.*?)(-->)",
                lambda m: m.group(1) + _protect_literal(m.group(2)),
                code,
                flags=re.S,
            )
        esc = match.group("esc")
        if esc == "\n":
            # A Markdown hard break keeps the newline, not the backslash.
            return "\n"
        return _protect_literal(esc)

    text = _ESCAPED_OR_CODE.sub(_protect, _drop_backslash_math(text))
    # Drop math before identifier cleanup; code spans keep their literal dollars.
    text = re.sub(
        r"(`[^`]*`)|\$\$.*?\$\$", lambda m: m.group(1) or " ", text, flags=re.S,
    )
    # A closing dollar followed by a digit belongs to a price, not inline math.
    text = re.sub(
        r"(`[^`]*`)|(?<!\$)\$(?!\$)(?!\s)[^$\n]+?(?<!\s)\$(?!\d)",
        lambda m: m.group(1) or " ",
        text,
    )
    # Once more for quotes that were written with "&gt;".
    text = _strip_quotes(text)
    # A definition marker needs a non-empty preceding line; keep standalone colons.
    text = re.sub(r"(?<=\S)([ \t]*\n):[ \t]+", r"\1", text)
    # A block id ("^name") ends a line or stands alone; a caret mid-line is not one.
    text = _BLOCK_ID.sub("", text)
    # Checkbox and footnote syntax first, while the list markers they hang on are still there.
    list_marker = r"(?:[-*+]|\d+[.)])"
    text = re.sub(rf"^([ \t]*{list_marker}[ \t]+)\[[ xX]\][ \t]+", r"\1", text, flags=re.M)
    text = re.sub(r"^[ \t]*\[\^[^\]\s]+\]:[ \t]*", "", text, flags=re.M)
    text = re.sub(r"\[\^[^\]\s]+\]", "", text)
    text = re.sub(rf"^(?: {{0,3}}#{{1,6}}(?:[ \t]+|$)|\s*{list_marker}\s+)", "", text, flags=re.M)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    # Remove shortcodes before splitting names like :white_check_mark: at underscores.
    text = re.sub(r"(?<![\w:]):[a-z0-9_+-]+:(?![\w:])", "", text)
    # Speak each word in an identifier before looking for surrounding emphasis.
    text = re.sub(r"(?<=[^\W_])_+(?=[^\W_])", " ", text)
    # Only paired markers touching their contents are markup. Keep the * in 2 * 3.
    # CommonMark treats * inside a word as emphasis (**bold**text). _ and ~
    # do not, so an identifier such as snake_case is not stripped.
    for marker in (r"\*", "_", "~"):
        if marker == r"\*":
            emphasis = r"(\*{1,3})(?!\s)([^*\n]+?)(?<!\s)\1"
        else:
            emphasis = rf"(?<![\w{marker}])({marker}{{1,3}})(?!\s)([^{marker}\n]+?)(?<!\s)\1(?![\w{marker}])"
        text = re.sub(emphasis, r"\2", text)
    # A doubled equals sign followed by ">" is part of an arrow, not a highlight.
    text = re.sub(r"(?<![\w=])==(?![\s>])([^=\n]+?)(?<!\s)==(?![\w=>])", r"\1", text)
    # Subscripts and superscripts can sit inside a word (H~2~O).
    text = re.sub(r"(?<![~^])([~^])(\w+)\1(?![~^])", r"\2", text)
    # Match both arrowheads before shorter right-pointing suffixes. A left-only
    # ASCII arrow needs token boundaries to avoid altering comparisons like x<-5.
    text = re.sub(
        r"\s*(?:<(?:-+|=+)>|(?:-+|=+)>|[→←↔⇐⇒⇔]|(?<!\S)<(?:-+|={2,})(?!\S))\s*",
        ", ", text,
    )
    if escaped:
        text = re.sub(
            rf"{open_tok}(\d+){close_tok}",
            lambda m: escaped[int(m.group(1))],
            text,
        )
    return re.sub(r"[ \t]+", " ", text).strip()


_ABBREVIATIONS = {
    "e.g.", "i.e.", "etc.", "vs.", "dr.", "mr.", "mrs.", "vb.", "örn.",
    "prof.", "jr.", "sr.", "st.", "inc.", "ltd.", "approx.", "fig.",
    "doç.", "bkz.", "yy.", "sn.", "usw.",
    "ph.d.", "mt.", "lt.", "capt.", "sra.", "mme.", "ca.", "bzw.", "dra.", "cf.",
}
# Like "no.", these also end ordinary sentences, so they only count before a number.
_NUMBER_ABBREVIATIONS = {
    "p.", "pp.", "vol.", "ch.", "sec.", "nr.", "eq.", "ref.",
    "jan.", "feb.", "mar.", "apr.", "jun.", "jul.", "aug.", "sep.", "sept.", "oct.", "nov.", "dec.",
}
_DOTTED_ABBREVIATION = re.compile(r"(?:[A-Za-z]\.){2,}")
_OPENERS = "([\"'“‘"
# Treat each German pair as one token without making a lone "d." or "h." an abbreviation.
_SENTENCE_TOKEN = re.compile(
    rf"[{re.escape(_OPENERS)}]*(?:(?P<spaced>z\.\s+b\.|d\.\s+h\.)"
    r"|(?P<citation>et\s+al\.))(?!\w)\S*|\S+",
    re.I,
)
NO_SPACE_SENTENCE_ENDINGS = "。！？؟۔।॥"
_CLOSERS = "\"'”’)]}"
_DAY_NUMBER = re.compile(r"(?:0?[1-9]|[12][0-9]|3[01])\.")
_NEXT_WORD = re.compile(r"[^\W\d_]+(?!\w)")
_MONTHS = frozenset(
    "januar jänner februar märz april mai juni "
    "juli august september oktober november dezember "
    "ocak şubat mart nisan mayıs haziran "
    "temmuz ağustos eylül ekim kasım aralık".split()
)


def _before_month(text: str) -> bool:
    if not (match := _NEXT_WORD.match(text)):
        return False
    month = match.group().replace("İ", "i")
    # Fold I both ways so German "MAI" and Turkish "MAYIS" both match.
    return month.lower() in _MONTHS or month.replace("I", "ı").lower() in _MONTHS


def _is_abbreviation(word: str) -> bool:
    return word.lower() in _ABBREVIATIONS or _DOTTED_ABBREVIATION.fullmatch(word) is not None


def _sentence_breaks(line: str) -> Iterator[int]:
    """Yield the offsets just after sentence-ending punctuation and closing quotes."""
    for token in _SENTENCE_TOKEN.finditer(line):
        word = token.group().rstrip(_CLOSERS)
        if word and word[-1] in ".!?:;…":
            if word.endswith(("...", "…")):
                if line[token.end():].lstrip()[:1].islower():
                    continue
            elif word.endswith("."):
                word = word.lstrip(_OPENERS)
                lower = word.lower()
                after = line[token.end():].lstrip()
                before_number = re.match(r"\d", after)
                if (
                    token["spaced"]
                    or _is_abbreviation(word)
                    or (lower == "no." and before_number)
                    # A closing quote or bracket after the full stop ends the reference.
                    or (lower in _NUMBER_ABBREVIATIONS and before_number and token.group().endswith("."))
                    # "et al." can finish a sentence when no citation or lowercase word follows.
                    or (
                        token["citation"]
                        and token.group().endswith(".")
                        and (before_number or after.startswith(("(", "[")) or after[:1].islower())
                    )
                    # Ordinals like "5. sınıf" continue before a lowercase word.
                    or (
                        word[:-1].isdigit()
                        and token.group().endswith(".")
                        and after[:1].islower()
                    )
                    # Dates like "3. Oktober" and "29. Ekim'de" keep day and month together.
                    or (
                        _DAY_NUMBER.fullmatch(word)
                        and token.group().endswith(".")
                        and _before_month(after)
                    )
                    or (len(word) == 2 and word[0].isupper())
                ):
                    continue
            yield token.end()


def period_ends_sentence(text: str, next_word: str) -> bool:
    """Check a full stop at a word boundary, keeping explicit line breaks."""
    if re.search(r"[\r\n]\s*$", text) or re.match(r"\s*[\r\n]", next_word):
        return True
    # With separate times for "Ph." and "D.,", check only through the next full stop.
    if text.endswith(".") and not next_word[:1].isspace():
        last = text.rsplit(maxsplit=1)[-1].lstrip(_OPENERS)
        suffix, dot, _ = next_word.partition(".")
        if dot and _is_abbreviation(last + suffix + dot):
            return False
    # Look across the boundary so both halves of "z. B." form one token.
    text = text.rstrip()
    return len(text) in _sentence_breaks(text + " " + next_word.lstrip())


def sentences(text: str) -> list[str]:
    # These marks end a sentence even without whitespace. Keep punctuation
    # runs and closing quotes together before applying the usual word rules.
    text = re.sub(rf"[{NO_SPACE_SENTENCE_ENDINGS}]+[{re.escape(_CLOSERS)}」』）】》]*", r"\g<0>\n", text)
    parts = []
    # A line break still ends a sentence, even after an abbreviation.
    for line in text.splitlines():
        start = 0
        for end in _sentence_breaks(line):
            parts.append(line[start:end])
            start = end
        parts.append(line[start:])
    return [p.strip() for p in parts if re.search(r"\w", p)]


# A setext underline: a line of only "=" or only "-" right below the heading text.
_SETEXT_UNDERLINE = re.compile(r"^[ \t]*(?:=+|-+)[ \t]*$")
_TOC_LINE = re.compile(r"^[ \t]*(?:\[TOC\]|\[\[_TOC_\]\])[ \t]*(?:\n|$)", re.M)
_CJK = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff01-\uff60]")


def _join_wrapped_lines(text: str) -> str:
    """Unwrap prose while the quote, list and heading markers are still visible."""
    lines = text.splitlines()
    parts = []
    previous = quote = ""
    for i, line in enumerate(lines):
        prefix = _QUOTE_PREFIX.match(line)
        marker = prefix.group().rstrip() if prefix else ""
        content = line[len(marker):].strip()
        # Preserve block boundaries and leave tables and math for their own parsers.
        prose = (
            re.search(r"[^\W_]", content) and "|" not in content and "$" not in content
            and not content.startswith(("#", ":", "[!", "&gt;"))
            and not _TOC_LINE.fullmatch(content)
            and not re.match(r"\[[^\]]+\]:", content)
            and not (i + 1 < len(lines) and _SETEXT_UNDERLINE.match(lines[i + 1]))
        )
        if (
            previous and prose and marker == quote
            and not _LIST_ITEM.match(content)
            and (content[0].isalnum() or content[0] in _OPENERS)
            and not (re.match(_YAML_KEY, previous) and re.match(_YAML_KEY, content))
        ):
            parts[-1] = parts[-1].rstrip()
            if not (_CJK.match(previous[-1]) and _CJK.match(content)):
                parts.append(" ")
            parts.append(line[len(marker):].lstrip())
        else:
            if parts:
                parts.append("\n")
            parts.append(line)
        previous = content if prose and not line.endswith(("  ", "\\", ">")) else ""
        quote = marker
    return "".join(parts)


def _drop_setext_underlines(text: str) -> str:
    """Remove the underline of a setext heading, keeping the heading text.

    Only an underline directly below a non-empty line counts, so a "---" that
    stands alone after a blank line (a thematic break) is left as it is.
    """
    lines = text.splitlines()
    kept = []
    for i, line in enumerate(lines):
        if i > 0 and _SETEXT_UNDERLINE.match(line) and lines[i - 1].strip():
            continue
        kept.append(line)
    return "\n".join(kept)


_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+\S")
# A label has punctuation inside or after the bold span, or a line of its
# own. In "**Never** share passwords", Never belongs in the spoken text.
_LABEL = re.compile(
    r"^\s*(?:[-*+]\s+)?\*\*([^*\r\n]{1,48}?)"
    r"(?:[:.]\*\*[:.]?|\*\*[:.](?=\s|$)|\*\*(?=[ \t]*(?:\r?\n|$)))\s*"
)


def chapters(raw: str) -> list[tuple[str, str]]:
    """Split markdown into (title, text) chapters, like video chapters.

    A chapter starts at a heading or at a paragraph that opens with a bold
    label ("**Speed:** ..."). Without either, every paragraph is a chapter.
    The title is the heading/label, else the first words of the text.
    """
    raw = _drop_front_matter(raw)
    raw = _without_fences(raw)
    raw = _drop_indented_code(raw)
    raw = _drop_scripts_and_styles(raw)
    raw = _drop_comments(raw)
    out: list[list[str]] = []          # [title, body]
    marked = False
    for para in re.split(r"\n\s*\n", raw):
        first = para.lstrip().splitlines()[0] if para.strip() else ""
        head = _HEADING.match(first)
        lines = para.lstrip().splitlines()
        setext = (
            len(lines) >= 2
            and bool(lines[0].strip())
            and not head
            and bool(_SETEXT_UNDERLINE.match(lines[1]))
        )
        label = _LABEL.match(para)
        if head:
            # Clean the full heading line so closing hashes follow the same CommonMark rule.
            out.append([clean(first), para.lstrip().partition("\n")[2]])
            marked = True
        elif setext:
            out.append([clean(lines[0]), "\n".join(lines[2:])])
            marked = True
        elif label:
            out.append([clean(label.group(1)), para[label.end():]])
            marked = True
        elif out:
            out[-1][1] += "\n\n" + para
        else:
            out.append(["", para])
    if not marked:
        out = [["", p] for p in re.split(r"\n\s*\n", raw)]
    result = []
    for title, body in out:
        # Code is gone from `raw`. A second pass would not see the list item above
        # an indented paragraph and would drop it.
        body = _clean_markup(body)
        if not sentences(body) and not title:
            continue
        if not title:
            words = body.split()
            title = " ".join(words[:5]) + ("…" if len(words) > 5 else "")
        result.append((title, body))
    return result


# Whisper invents these on silence: it learned them from subtitle credits and
# video outros. Only dropped when they are the whole text or its last sentence.
_SENTENCE_OUTROS = (
    "untertitel der amara.org-community",
    "vielen dank fürs zuschauen",
    "sous-titres réalisés par la communauté d'amara.org",
    "merci d'avoir regardé cette vidéo",
    "gracias por ver el video",
    "subtítulos realizados por la comunidad de amara.org",
    "sottotitoli creati dalla comunità amara.org",
    "grazie per la visione",
    "napisy stworzone przez społeczność amara.org",
    "dziękuję za oglądanie",
    "ondertiteld door de amara.org gemeenschap",
    "продолжение следует",
    "спасибо за просмотр",
    "ご視聴ありがとうございました",
    "시청해주셔서 감사합니다",
    "谢谢观看",
    "cảm ơn các bạn đã theo dõi",
    "please subscribe", "like and subscribe",
    "don't forget to subscribe", "please subscribe to my channel",
    # Portuguese. Both Amara lines are in openai/whisper discussion 928
    # (a Portuguese newscast credit, and the collected "pt" list).
    # "Obrigado por assistir" is the outro issue 289 checked, the Portuguese
    # "thanks for watching".
    "legendas pela comunidade amara.org",
    "legendas pela comunidade de amara.org",
    "obrigado por assistir",
)
# These markers can also be literal Markdown or parenthetical text.
_SENTENCE_TAG = re.compile(
    r"(?:\[\s*silence\s*\]|\[music playing\]|\(upbeat music\)|\*laughs\*)\Z",
    re.I,
)
HALLUCINATIONS = (
    *_SENTENCE_OUTROS,
    "altyazı m.k.", "altyazı m.k", "abone olmayı unutmayın",
    "izlediğiniz için teşekkürler", "izlediğiniz için teşekkür ederim",
    "thanks for watching", "thank you for watching", "subtitles by the amara.org community",
)
_SOUND = r"music|müzik|applause|laughter|laughs|inaudible|silence|noise|alkış|gülüşmeler|sessizlik"
_AUDIO_TAG = re.compile(rf"(?:\[(?:{_SOUND}|blank_audio)\]|\((?:{_SOUND})\))\Z", re.I)


def _sentence_boundary(prefix: str) -> bool:
    return not prefix.strip() or prefix.rstrip()[-1] in ".!?…。！？"


def drop_hallucinations(text: str) -> str:
    """Remove trailing audio markers, subtitle credits and outros invented by Whisper."""
    out = text.rstrip()
    changed = True
    while changed and out:
        changed = False
        out = out.rstrip("♪♫ \t\r\n")
        tag = _AUDIO_TAG.search(out)
        if not tag:
            marker = _SENTENCE_TAG.search(out)
            if marker and _sentence_boundary(out[:marker.start()]):
                tag = marker
        if tag:
            out = out[:tag.start()].rstrip()
            changed = True
            continue
        # Length-preserving foldings keep match offsets aligned with the original.
        turkish = out.replace("İ", "i").replace("I", "ı").lower().rstrip(" .!。！？")
        english = out.replace("İ", "i").lower().rstrip(" .!。！？")
        for h in HALLUCINATIONS:
            h = h.rstrip(" .!。！？")
            if any(
                low.endswith(h) and (len(low) == len(h) or not low[-len(h) - 1].isalnum())
                for low in (turkish, english)
            ):
                prefix = out[: len(turkish) - len(h)]
                # Keep genuine dictation such as "Remember to like and subscribe."
                if h in _SENTENCE_OUTROS and not _sentence_boundary(prefix):
                    continue
                out = prefix.rstrip(" ,;:-")
                changed = True
                break
    return out


def replacement_rule(table: dict[str, str]):
    """Return the matcher and substitution for both plain and timed text."""
    # The matching group identifies the original key even when lowercasing
    # the transcript would change its length (e.g. Turkish dotted I).
    keys = sorted(table, key=len, reverse=True)
    choices = "|".join(f"({re.escape(key)})" for key in keys)
    pattern = re.compile(rf"(?<!\w)(?:{choices})(?!\w)", re.IGNORECASE)
    return pattern, lambda match: table[keys[match.lastindex - 1]]


def apply_replacements(text: str, table: dict[str, str]) -> str:
    """Correct whole words and phrases in one pass, longest first at each position."""
    if not table or not text:
        return text
    pattern, replace = replacement_rule(table)
    return pattern.sub(replace, text)
