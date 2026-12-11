#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""One strict JSON reader, shared by every entry point in this freeze package.

F-135-01 (round 17): ``json.load`` keeps the *last* duplicate member while
other conforming readers keep the *first*.  A file with two ``ccc_end_days``
members therefore meant 67.16 to one reader and −365.0 to another; the same
bytes carried two different acceptance boundaries.  The fix is not another
bound assertion: every JSON entry point must reject duplicate object keys
before a digest, a leaf map or a check ever sees the data.

This module is that entry point.  ``find_duplicate_keys`` is a real
recursive-descent reader over the document text (strings and escapes are
decoded properly); it is not a regular expression over the raw bytes.  It
reports, for every duplicate member, the document path, the key name and the
line of both occurrences.

Usage::

    from strict_json import load_json_strict, DuplicateKeyError

    data, audit = load_json_strict(path)

The companion CLI audits files without loading their values::

    python -B -X utf8 strict_json.py FILE [FILE ...]
"""

from __future__ import annotations

import bisect
import json
from dataclasses import dataclass, field
from pathlib import Path


class DuplicateKeyError(ValueError):
    """A JSON document repeats an object member somewhere."""

    def __init__(self, source: str, duplicates: list[dict]) -> None:
        self.source = source
        self.duplicates = duplicates
        detail = "; ".join(
            f"{row['path']} key {row['key']!r} line {row['line']} (first line {row['first_line']})"
            for row in duplicates
        )
        super().__init__(f"{source}: duplicate object key: {detail}")


@dataclass
class LoadAudit:
    """What the strict reader saw: proves the scan ran over every object."""

    source: str
    objects: int = 0
    arrays: int = 0
    members: int = 0
    duplicates: list[dict] = field(default_factory=list)


_SIMPLE_ESCAPES = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


def _line_starts(text: str) -> list[int]:
    starts = [0]
    index = text.find("\n")
    while index != -1:
        starts.append(index + 1)
        index = text.find("\n", index + 1)
    return starts


def _line_no(starts: list[int], position: int) -> int:
    return bisect.bisect_right(starts, position)


def _skip_ws(text: str, index: int, end: int) -> int:
    while index < end and text[index] in " \t\r\n":
        index += 1
    return index


def _read_string(text: str, index: int, end: int) -> tuple[str, int]:
    """Decode one JSON string starting at ``text[index] == '"'``."""
    cursor = index + 1
    out: list[str] = []
    while cursor < end:
        char = text[cursor]
        if char == "\\":
            if cursor + 1 >= end:
                raise ValueError("unterminated escape")
            escape = text[cursor + 1]
            if escape == "u":
                code = int(text[cursor + 2 : cursor + 6], 16)
                cursor += 6
                if 0xD800 <= code <= 0xDBFF and text[cursor : cursor + 2] == "\\u":
                    low = int(text[cursor + 2 : cursor + 6], 16)
                    if 0xDC00 <= low <= 0xDFFF:
                        code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
                        cursor += 6
                out.append(chr(code))
            else:
                out.append(_SIMPLE_ESCAPES.get(escape, escape))
                cursor += 2
        elif char == '"':
            return "".join(out), cursor + 1
        else:
            out.append(char)
            cursor += 1
    raise ValueError("unterminated string")


def _path_text(parts: list) -> str:
    text = ""
    for part in parts:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text = f"{text}.{part}" if text else str(part)
    return text or "<root>"


def _parse_value(text: str, index: int, end: int, starts: list[int], path: list, audit: LoadAudit) -> int:
    index = _skip_ws(text, index, end)
    if index >= end:
        raise ValueError("unexpected end of document")
    char = text[index]
    if char == "{":
        return _parse_object(text, index, end, starts, path, audit)
    if char == "[":
        return _parse_array(text, index, end, starts, path, audit)
    if char == '"':
        _, index = _read_string(text, index, end)
        return index
    cursor = index
    while cursor < end and text[cursor] not in " \t\r\n,}]":
        cursor += 1
    if cursor == index:
        raise ValueError(f"unexpected character {char!r} at {_path_text(path)}")
    return cursor


def _parse_object(text: str, index: int, end: int, starts: list[int], path: list, audit: LoadAudit) -> int:
    audit.objects += 1
    cursor = _skip_ws(text, index + 1, end)
    if cursor < end and text[cursor] == "}":
        return cursor + 1
    seen: dict[str, int] = {}
    while True:
        cursor = _skip_ws(text, cursor, end)
        if cursor >= end or text[cursor] != '"':
            raise ValueError(f"object at {_path_text(path)} has a non-string key near line {_line_no(starts, cursor)}")
        key_line = _line_no(starts, cursor)
        key, cursor = _read_string(text, cursor, end)
        audit.members += 1
        if key in seen:
            audit.duplicates.append(
                {
                    "path": _path_text(path + [key]),
                    "key": key,
                    "line": key_line,
                    "first_line": seen[key],
                }
            )
        else:
            seen[key] = key_line
        cursor = _skip_ws(text, cursor, end)
        if cursor >= end or text[cursor] != ":":
            raise ValueError(f"object at {_path_text(path)} misses ':' near line {_line_no(starts, cursor)}")
        cursor = _parse_value(text, cursor + 1, end, starts, path + [key], audit)
        cursor = _skip_ws(text, cursor, end)
        if cursor < end and text[cursor] == ",":
            cursor += 1
            continue
        if cursor < end and text[cursor] == "}":
            return cursor + 1
        raise ValueError(f"object at {_path_text(path)} is malformed near line {_line_no(starts, cursor)}")


def _parse_array(text: str, index: int, end: int, starts: list[int], path: list, audit: LoadAudit) -> int:
    audit.arrays += 1
    cursor = _skip_ws(text, index + 1, end)
    if cursor < end and text[cursor] == "]":
        return cursor + 1
    item = 0
    while True:
        cursor = _parse_value(text, cursor, end, starts, path + [item], audit)
        item += 1
        cursor = _skip_ws(text, cursor, end)
        if cursor < end and text[cursor] == ",":
            cursor += 1
            continue
        if cursor < end and text[cursor] == "]":
            return cursor + 1
        raise ValueError(f"array at {_path_text(path)} is malformed near line {_line_no(starts, cursor)}")


def find_duplicate_keys(text: str, source: str = "<text>") -> LoadAudit:
    """Walk the whole document and record every repeated object member."""
    audit = LoadAudit(source=source)
    starts = _line_starts(text)
    end = len(text)
    cursor = _skip_ws(text, 0, end)
    if cursor >= end:
        raise ValueError(f"{source}: empty document")
    cursor = _parse_value(text, cursor, end, starts, [], audit)
    cursor = _skip_ws(text, cursor, end)
    if cursor != end:
        raise ValueError(f"{source}: trailing data near line {_line_no(starts, cursor)}")
    return audit


def load_json_strict(path: Path | str) -> tuple[dict, LoadAudit]:
    """Read one JSON file, rejecting duplicate object keys before decoding."""
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    return load_json_text(text, path.as_posix())


def load_json_text(text: str, source: str = "<text>") -> tuple[dict, LoadAudit]:
    """Decode JSON text that did not come from a file (subprocess output)."""
    audit = find_duplicate_keys(text, source)
    if audit.duplicates:
        raise DuplicateKeyError(source, audit.duplicates)
    return json.loads(text), audit


def failure_lines(source: str, duplicates: list[dict]) -> list[str]:
    """Named-failure lines in the package's ``FAILURES:`` / ``- `` format."""
    return [
        f"Strict JSON loader rejected {source}: duplicate object key {row['key']!r} at "
        f"{row['path']} (line {row['line']}; first occurrence line {row['first_line']})"
        for row in duplicates
    ]


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: strict_json.py FILE [FILE ...]")
        return 2
    failures: list[str] = []
    for name in argv:
        path = Path(name)
        try:
            _, audit = load_json_strict(path)
        except DuplicateKeyError as exc:
            failures.extend(failure_lines(exc.source, exc.duplicates))
            continue
        except Exception as exc:  # noqa: BLE001 - report, keep auditing the rest
            failures.append(f"Strict JSON loader could not read {path.as_posix()}: {type(exc).__name__}: {exc}")
            continue
        print(f"STRICT OK {path.as_posix()} objects={audit.objects} arrays={audit.arrays} members={audit.members}")
    if failures:
        print("FAILURES:")
        for line in failures:
            print(f"- {line}")
        return 1
    print("ALL CHECKS PASSED.")
    return 0


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))
