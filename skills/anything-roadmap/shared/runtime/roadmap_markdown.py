"""Shared Markdown table and inline parser for HTML builder and render verification."""

from __future__ import annotations

import html as html_lib
import ipaddress
import re
import unicodedata
from typing import Callable, Sequence
from urllib.parse import unquote, urlsplit

TABLE_SEPARATOR_CELL = re.compile(r"^:?-{3,}:?$")
INTERNAL_NODE_ANCHOR_RE = re.compile(r"^#node-[A-Za-z0-9][A-Za-z0-9._-]*$")
ANCHOR_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*:", re.IGNORECASE)


def is_table_line(text: str) -> bool:
    """Return True when a stripped line has Markdown pipe-table delimiters."""
    return text.startswith("|") and text.endswith("|") and text.count("|") >= 2


def split_table_row(value: str) -> list[str] | None:
    """Split a Markdown pipe-table row, unescaping only ``\\|`` while preserving other backslashes."""
    stripped = value.strip()
    if len(stripped) < 2 or not stripped.startswith("|") or not stripped.endswith("|"):
        return None
    inner = stripped[1:-1]
    cells: list[str] = []
    current: list[str] = []
    in_code = False
    index = 0
    length = len(inner)
    while index < length:
        character = inner[index]
        if character == "\\" and index + 1 < length and inner[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if character == "`":
            in_code = not in_code
            current.append(character)
            index += 1
            continue
        if character == "|" and not in_code:
            cells.append("".join(current).strip())
            current = []
            index += 1
            continue
        current.append(character)
        index += 1
    cells.append("".join(current).strip())
    return cells


def is_table_separator(cells: list[str]) -> bool:
    """Return True when every cell is a valid Markdown table alignment separator."""
    return bool(cells) and all(TABLE_SEPARATOR_CELL.fullmatch(cell.strip()) for cell in cells)


def _find_closing_marker(text: str, start: int, marker: str) -> int:
    """Find closing delimiter outside inline backtick spans."""
    index = start
    length = len(text)
    mlen = len(marker)
    while index <= length - mlen:
        if text[index] == "`":
            end_code = text.find("`", index + 1)
            if end_code != -1 and "\n" not in text[index + 1 : end_code]:
                index = end_code + 1
                continue
        if text.startswith(marker, index):
            if marker == "*" and text.startswith("**", index):
                index += 2
                continue
            return index
        if text[index] == "\n":
            return -1
        index += 1
    return -1


def security_normalize(value: object) -> str:
    """Decode nested encodings, then remove characters browsers ignore in URLs."""
    current = str(value)
    for _ in range(8):
        previous = current
        current = html_lib.unescape(current)
        current = unicodedata.normalize("NFKC", current)
        current = unquote(current, errors="replace")
        if current == previous:
            break
    cleaned = [
        character
        for character in current
        if not character.isspace() and not unicodedata.category(character).startswith("C")
    ]
    return "".join(cleaned).replace("\\", "/")


def valid_https_host(hostname: str | None) -> bool:
    """Return True when ``hostname`` is a valid IP address or DNS/IDNA hostname."""
    if not hostname:
        return False
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    try:
        ascii_host = hostname.rstrip(".").encode("idna").decode("ascii")
    except UnicodeError:
        return False
    if not ascii_host:
        return False
    return all(
        len(label) <= 63
        and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label, re.IGNORECASE)
        for label in ascii_host.split(".")
    )


def valid_mailto_value(value: str) -> bool:
    """Return True when ``value`` is a well-formed ``mailto:`` address target."""
    if not value.lower().startswith("mailto:"):
        return False
    target = value[7:].split("?", 1)[0].strip()
    if not target or any(ch.isspace() or ord(ch) < 32 for ch in target):
        return False
    if target.count("@") != 1:
        return False
    local, domain = target.split("@", 1)
    if not local or not domain or any(ch in local for ch in ":/\\<>"):
        return False
    return valid_https_host(domain)


def unsafe_url_reason(value: str, *, allow_https: bool) -> str | None:
    """Return an error reason when ``value`` is unsafe/malformed, or ``None``."""
    compact = security_normalize(value)
    if compact.startswith("//"):
        return "remote"
    scheme_match = ANCHOR_SCHEME.match(compact)
    if scheme_match is None:
        return None
    scheme = scheme_match.group(0)[:-1].lower()
    if allow_https and scheme in {"https", "http"}:
        try:
            parsed = urlsplit(compact)
            hostname = parsed.hostname
            parsed.port
        except ValueError:
            return "invalid-http-url"
        if parsed.scheme.lower() in {"https", "http"} and valid_https_host(hostname):
            return None
        return "invalid-http-url"
    if allow_https and scheme == "mailto":
        return None if valid_mailto_value(compact) else "unsafe-scheme"
    if scheme in {"http", "https"}:
        return "remote"
    return "javascript-scheme" if scheme == "javascript" else "unsafe-scheme"


def collect_table_blocks(blocks: Sequence, start: int) -> tuple[list[list[str]], int] | None:
    """Collect a contiguous Markdown pipe table starting at ``start``.

    Stops lookahead at ``code`` or ``subheading`` blocks and non-contiguous lines
    so Builder and Validator agree on table boundaries.
    """
    if start < 0 or start >= len(blocks):
        return None
    first = blocks[start]
    if first.kind in ("code", "subheading") or not is_table_line(first.text.strip()):
        return None
    table_blocks = [first]
    cursor = start + 1
    while cursor < len(blocks):
        candidate = blocks[cursor]
        if candidate.kind in ("code", "subheading") or not is_table_line(candidate.text.strip()):
            break
        if candidate.line and table_blocks[-1].line and candidate.line != table_blocks[-1].line + 1:
            break
        table_blocks.append(candidate)
        cursor += 1
    if len(table_blocks) < 3:
        return None
    rows = [split_table_row(tb.text.strip()) for tb in table_blocks]
    header = rows[0]
    separator = rows[1]
    if (
        not header
        or not separator
        or len(separator) != len(header)
        or not is_table_separator(separator)
        or any(row is None or len(row) != len(header) for row in rows[2:])
    ):
        return None
    return [header] + [row for row in rows[2:] if row is not None], cursor


def is_allowed_inline_target(target: str) -> bool:
    """Return True for safe external URLs (http/https/mailto) or ``#node-...`` anchors."""
    if not target:
        return False
    if INTERNAL_NODE_ANCHOR_RE.fullmatch(target):
        return True
    if "\\" in target:
        return False
    if unsafe_url_reason(target, allow_https=True) is not None:
        return False
    try:
        scheme = urlsplit(target).scheme.lower()
    except ValueError:
        return False
    return scheme in {"http", "https", "mailto"}


def match_markdown_link(text: str, index: int) -> tuple[str, str, int] | None:
    """Match ``[label](target)`` at ``index`` supporting balanced parens and ``#node-...``."""
    if index >= len(text) or text[index] != "[":
        return None
    if index > 0 and text[index - 1] == "!":
        return None
    cursor = index + 1
    label_end = -1
    while cursor < len(text):
        ch = text[cursor]
        if ch == "\n":
            return None
        if ch == "`":
            end_code = text.find("`", cursor + 1)
            if end_code != -1 and "\n" not in text[cursor + 1 : end_code]:
                cursor = end_code + 1
                continue
        if ch == "]":
            label_end = cursor
            break
        cursor += 1
    if label_end == -1 or label_end == index + 1:
        return None
    if label_end + 1 >= len(text) or text[label_end + 1] != "(":
        return None
    target_start = label_end + 2
    depth = 1
    pos = target_start
    target_end = -1
    while pos < len(text):
        ch = text[pos]
        if ch in "\n\r\t <>" or ch.isspace():
            return None
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                target_end = pos
                break
        pos += 1
    if target_end == -1:
        return None
    label = text[index + 1 : label_end]
    target = text[target_start:target_end]
    if not label or not is_allowed_inline_target(target):
        return None
    return label, target, target_end + 1


def parse_inline(text: str) -> list[tuple]:
    """Parse inline Markdown into a deterministic AST shared by builder and validator."""
    tokens: list[tuple] = []
    plain: list[str] = []

    def flush() -> None:
        if plain:
            tokens.append(("text", "".join(plain)))
            plain.clear()

    index = 0
    length = len(text)
    while index < length:
        if text[index] == "`":
            end = text.find("`", index + 1)
            if end != -1 and end > index + 1 and "\n" not in text[index + 1 : end]:
                flush()
                tokens.append(("code", text[index + 1 : end]))
                index = end + 1
                continue
        if text.startswith("**", index):
            end = _find_closing_marker(text, index + 2, "**")
            if end > index + 2 and not text[index + 2].isspace() and not text[end - 1].isspace():
                flush()
                tokens.append(("strong", parse_inline(text[index + 2 : end])))
                index = end + 2
                continue
        if text.startswith("~~", index):
            end = _find_closing_marker(text, index + 2, "~~")
            if end > index + 2 and not text[index + 2].isspace() and not text[end - 1].isspace():
                flush()
                tokens.append(("strike", parse_inline(text[index + 2 : end])))
                index = end + 2
                continue
        if text[index] == "*" and not text.startswith("**", index):
            end = _find_closing_marker(text, index + 1, "*")
            if end > index + 1 and not text[index + 1].isspace() and not text[end - 1].isspace():
                flush()
                tokens.append(("em", parse_inline(text[index + 1 : end])))
                index = end + 1
                continue
        if text[index] == "[":
            matched = match_markdown_link(text, index)
            if matched is not None:
                label, target, next_pos = matched
                flush()
                tokens.append(("link", target, parse_inline(label)))
                index = next_pos
                continue
        plain.append(text[index])
        index += 1
    flush()
    return tokens


def render_inline_tokens(
    tokens: list[tuple],
    *,
    escape_text: Callable[[str], str],
    escape_attr: Callable[[str], str],
) -> str:
    """Render parsed inline tokens into safe HTML."""
    parts: list[str] = []
    for token in tokens:
        kind = token[0]
        if kind == "text":
            parts.append(escape_text(token[1]))
        elif kind == "code":
            parts.append("<code>%s</code>" % escape_text(token[1]))
        elif kind == "strong":
            parts.append("<strong>%s</strong>" % render_inline_tokens(token[1], escape_text=escape_text, escape_attr=escape_attr))
        elif kind == "strike":
            parts.append("<del>%s</del>" % render_inline_tokens(token[1], escape_text=escape_text, escape_attr=escape_attr))
        elif kind == "em":
            parts.append("<em>%s</em>" % render_inline_tokens(token[1], escape_text=escape_text, escape_attr=escape_attr))
        elif kind == "link":
            target = token[1]
            label_html = render_inline_tokens(token[2], escape_text=escape_text, escape_attr=escape_attr)
            if target.startswith("#"):
                parts.append('<a class="source-link" href="%s">%s</a>' % (escape_attr(target), label_html))
            else:
                parts.append(
                    '<a class="source-link" href="%s" rel="noopener noreferrer">%s</a>'
                    % (escape_attr(target), label_html)
                )
    return "".join(parts)


def inline_visible_text(text: str) -> str:
    """Extract visible text from inline Markdown matching rendered DOM text."""
    def walk(tokens: list[tuple]) -> str:
        parts: list[str] = []
        for token in tokens:
            kind = token[0]
            if kind in ("text", "code"):
                parts.append(token[1])
            elif kind in ("strong", "strike", "em"):
                parts.append(walk(token[1]))
            elif kind == "link":
                parts.append(walk(token[2]))
        return "".join(parts)

    return walk(parse_inline(text))


def count_inline_markdown(text: str) -> dict[str, int]:
    """Count inline code, strong, and links matching DOM elements rendered by ``render_inline_tokens``."""
    counts = {"strong": 0, "links": 0, "inline_code": 0}

    def walk(tokens: list[tuple]) -> None:
        for token in tokens:
            kind = token[0]
            if kind == "code":
                counts["inline_code"] += 1
            elif kind == "strong":
                counts["strong"] += 1
                walk(token[1])
            elif kind in ("strike", "em"):
                walk(token[1])
            elif kind == "link":
                counts["links"] += 1
                walk(token[2])

    walk(parse_inline(text))
    return counts
