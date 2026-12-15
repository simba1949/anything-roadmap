#!/usr/bin/env python3
"""Verify that the built page covers the approved Markdown and H01-H11.

Deterministic static verification: node containers, Claim text, dependency
edges, learning path, text coverage, feature markers and injection safety.
Interaction and responsive layout are recorded as static contracts; pass
--browser-evidence to attach a real browser run.
Exit codes: 0 verified, 1 failed, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import html as html_lib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from web_evidence import browser_problem, learning_path_order_errors  # noqa: E402
from roadmap_checks import (  # noqa: E402
    DEFAULT_RENDER_REPORT,
    frozen_release_reason,
    load_cycle,
    resolve_html_path,
    sidecar_html_path,
    verification_report_path,
)
from roadmap_html import (  # noqa: E402
    CSP as EXPECTED_CSP,
    HISTORICAL_RUNTIME_SCRIPT_HASHES,
    LEGACY_CSP,
    LEGACY_RUNTIME_SCRIPT_SHA256,
    SCRIPT as BUILDER_SCRIPT,
    _safe_filename as safe_payload_filename,
    csp_for_script_hex,
)
from roadmap_markdown import (  # noqa: E402
    collect_table_blocks,
    count_inline_markdown,
    inline_visible_text,
    security_normalize,
    split_table_row,
    is_table_separator,
    unsafe_url_reason,
)
from roadmap_runtime import (  # noqa: E402
    BROWSER_FEATURES,
    FEATURES,
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    STATIC_FEATURES,
    add_cycle_arguments,
    add_error,
    add_warning,
    atomic_write_json,
    bind_input,
    cycle_argument,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    normalize_text,
    now_iso,
    read_json_strict,
    sha256_file,
    valid_checked_at,
)

VALID_FEATURE_VALUES = {"PASS", "FAIL", "NOT_EXECUTED", "NOT_APPLICABLE"}
FORBIDDEN_ELEMENTS = ("iframe", "object", "embed", "base", "form")
CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
CSS_IMPORT = re.compile(r"@import\b", re.IGNORECASE)
CSS_REMOTE = re.compile(r"(?:https?:|//)", re.IGNORECASE)
CSS_JAVASCRIPT = re.compile(r"javascript:", re.IGNORECASE)
CSS_URL_FUNCTION = re.compile(r"(?:url|image-set|-webkit-image-set)\s*\(", re.IGNORECASE)
CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})(?:\r\n|[ \n\r\t\f])?|([^\r\n\f0-9a-fA-F]))")
META_REFRESH_CONTENT = re.compile(
    r"^(?:\d+(?:\.\d+)?(?:;|$)|;?url=)",
    re.IGNORECASE,
)
LIST_PREFIX = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")
BLOCKQUOTE_PREFIX = re.compile(r"^(?:>\s*)+")
HIDDEN_STYLE = re.compile(r"(?:^|;)\s*(?:display|visibility)\s*:\s*(?:none|hidden)", re.IGNORECASE)
VOID_ELEMENTS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
MARKDOWN_COUNT_KEYS = ("strong", "tables", "links", "inline_code")
MARKDOWN_COUNT_ERRORS = {
    "strong": "RENDER_MARKDOWN_STRONG_COUNT_DIFFERS",
    "tables": "RENDER_MARKDOWN_TABLE_COUNT_DIFFERS",
    "links": "RENDER_MARKDOWN_LINK_COUNT_DIFFERS",
    "inline_code": "RENDER_MARKDOWN_INLINE_CODE_COUNT_DIFFERS",
}
URL_ATTRIBUTES = frozenset(
    {
        "action",
        "archive",
        "attributionsrc",
        "background",
        "base",
        "cite",
        "classid",
        "codebase",
        "data",
        "dynsrc",
        "formaction",
        "href",
        "icon",
        "imagesrcset",
        "itemid",
        "itemtype",
        "longdesc",
        "lowsrc",
        "manifest",
        "ping",
        "poster",
        "profile",
        "src",
        "srcset",
        "usemap",
    }
)
DYNAMIC_SVG_ELEMENTS = frozenset({"animate", "animatemotion", "animatetransform", "set"})
DYNAMIC_SVG_ATTRIBUTES = frozenset({"attributename", "by", "from", "to", "values"})
META_NAVIGATION_TYPES = frozenset({"location", "refresh"})
RUNTIME_SCRIPT_SHA256 = hashlib.sha256(BUILDER_SCRIPT.encode("utf-8")).hexdigest().upper()
EXPORT_RUNTIME_HASHES = frozenset(HISTORICAL_RUNTIME_SCRIPT_HASHES | {RUNTIME_SCRIPT_SHA256})


_csp_for_script_hex = csp_for_script_hex


ACCEPTED_HISTORICAL_CSPS = frozenset(
    {EXPECTED_CSP, LEGACY_CSP} | {_csp_for_script_hex(h) for h in EXPORT_RUNTIME_HASHES}
)
PAYLOAD_KEYS = frozenset({"bytes", "data", "encoding", "filename", "sha256"})


@dataclass
class ScriptRecord:
    attributes: list[tuple[str, str | None]]
    position: tuple[int, int]
    parts: list[str] = field(default_factory=list)
    closed: bool = False

    @property
    def content(self) -> str:
        return "".join(self.parts)


def url_candidates(attribute_name: str, value: str) -> list[str]:
    if attribute_name in {"archive", "attributionsrc", "ping"}:
        return [item for item in re.split(r"[\s,]+", value.strip()) if item]
    if attribute_name not in {"imagesrcset", "srcset"}:
        return [value]
    candidates: list[str] = []
    for item in value.split(","):
        stripped = item.strip()
        if stripped:
            candidates.append(stripped.split(maxsplit=1)[0])
    return candidates


def attribute_local_name(name: str) -> str:
    return name.rsplit(":", 1)[-1].lower()


def decode_css_escapes(value: str) -> str:
    def replace_escape(match: re.Match[str]) -> str:
        hexadecimal = match.group(1)
        if hexadecimal is not None:
            codepoint = int(hexadecimal, 16)
            if codepoint == 0 or codepoint > 0x10FFFF or 0xD800 <= codepoint <= 0xDFFF:
                return "\uFFFD"
            return chr(codepoint)
        return match.group(2) or ""

    return CSS_ESCAPE.sub(replace_escape, value)


def css_security_violations(value: str) -> set[str]:
    """Return conservative violations for CSS resource-loading constructs."""
    normalized = value
    for _ in range(4):
        previous = normalized
        normalized = html_lib.unescape(normalized)
        normalized = decode_css_escapes(normalized)
        normalized = unquote(normalized, errors="replace")
        normalized = unicodedata.normalize("NFKC", normalized)
        if normalized == previous:
            break
    normalized = CSS_COMMENT.sub("", normalized)
    compact = "".join(character for character in normalized if not character.isspace())
    violations: set[str] = set()
    if CSS_IMPORT.search(compact) or CSS_URL_FUNCTION.search(compact):
        violations.add("css-resource")
    if CSS_REMOTE.search(compact):
        violations.add("remote")
    if CSS_JAVASCRIPT.search(compact):
        violations.add("javascript-scheme")
    return violations


def has_class(attributes: dict, name: str) -> bool:
    value = attributes.get("class")
    return isinstance(value, str) and name in value.split()


def empty_markdown_counts() -> dict[str, int]:
    return {key: 0 for key in MARKDOWN_COUNT_KEYS}


def markdown_block_visible_text(value: str, *, kind: str) -> tuple[str, bool]:
    if kind == "code":
        return value, False
    if kind == "subheading":
        return inline_visible_text(value.strip()), False
    stripped = value.strip()
    stripped = BLOCKQUOTE_PREFIX.sub("", stripped, count=1)
    stripped = LIST_PREFIX.sub("", stripped, count=1)
    cells = split_table_row(stripped)
    if cells is not None:
        if is_table_separator(cells):
            return "", True
        stripped = " ".join(cells)
    return inline_visible_text(stripped), False


def source_markdown_counts(document) -> dict[str, dict[str, int]]:
    by_node: dict[str, dict[str, int]] = {}
    for entry in document.nodes:
        node_id = str(entry.node.get("id"))
        counts = empty_markdown_counts()
        blocks = entry.body
        index = 0
        while index < len(blocks):
            block = blocks[index]
            if block.kind == "code":
                index += 1
                continue
            value = block.text.strip()
            collected = collect_table_blocks(blocks, index)
            if collected is not None:
                table_rows, next_index = collected
                counts["tables"] += 1
                for row in table_rows:
                    for cell in row:
                        cell_counts = count_inline_markdown(cell)
                        for k in ("strong", "links", "inline_code"):
                            counts[k] += cell_counts[k]
                index = next_index
                continue
            if block.kind != "subheading":
                value = BLOCKQUOTE_PREFIX.sub("", value, count=1)
                value = LIST_PREFIX.sub("", value, count=1)
            line_counts = count_inline_markdown(value)
            for k in ("strong", "links", "inline_code"):
                counts[k] += line_counts[k]
            index += 1
        by_node[node_id] = counts
    return by_node


def total_markdown_counts(by_node: dict[str, dict[str, int]]) -> dict[str, int]:
    total = empty_markdown_counts()
    for counts in by_node.values():
        for key in MARKDOWN_COUNT_KEYS:
            total[key] += counts.get(key, 0)
    return total


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.features: list[str] = []
        self.node_order: list[str] = []
        self.node_counts: dict[str, int] = {}
        self.node_types: dict[str, str] = {}
        self.claims: list[tuple[str, str]] = []
        self.claim_containers: list[tuple[str, str | None, str | None]] = []
        self.claim_counts: dict[str, int] = {}
        self.claim_text: dict[str, list[str]] = {}
        self.edges: list[tuple[str, str]] = []
        self.ids: set[str] = set()
        self.text: list[str] = []
        self.node_text: dict[str, list[str]] = {}
        self.node_body_text: dict[str, list[str]] = {}
        self.node_body_data_text: dict[str, list[str]] = {}
        self.node_body_present: set[str] = set()
        self.node_markdown_counts: dict[str, dict[str, int]] = {}
        self.event_attributes: list[str] = []
        self.forbidden_elements: list[str] = []
        self.meta_navigation: list[str] = []
        self.csp_values: list[str] = []
        self.css_violations: list[tuple[str, str]] = []
        self.dynamic_svg_attributes: list[tuple[str, str]] = []
        self.scripts: list[ScriptRecord] = []
        self.stray_script_end_count = 0
        self.styles: list[str] = []
        self.url_violations: list[tuple[str, str, str]] = []
        self.viewport = False
        self.path_count: int | None = None
        self.path_order: list[str] = []
        self.node_hidden: dict[str, bool] = {}
        self._article_depth = 0
        self._current_node: str | None = None
        self._active_script: ScriptRecord | None = None
        self._in_style = False
        self._hidden_depth = 0
        self._node_body_depth = 0
        self._pre_depth = 0
        self._path_list_depth = 0
        self._claim_stack: list[str] = []
        # Every open element in document order with the flag "this tag itself
        # hides content".  A name-only list cannot tell an inner plain
        # ``<div></div>`` apart from the outer ``<div hidden>`` it sits in, so
        # the outer hidden state would end too early.
        self._open_elements: list[tuple[str, bool, bool, str | None, bool, bool]] = []

    @staticmethod
    def _hidden_by_markup(tag: str, attributes: dict) -> bool:
        """HTML-level visibility: the hidden attribute, <template> and inline CSS."""
        if "hidden" in attributes:
            return True
        if tag == "template":
            return True
        style = attributes.get("style")
        return bool(style and HIDDEN_STYLE.search(str(style)))

    def handle_starttag(self, tag: str, attrs) -> None:
        attributes = dict(attrs)
        own_hidden = self._hidden_by_markup(tag, attributes)
        hidden = self._hidden_depth > 0 or own_hidden
        if tag == "style":
            self._in_style = True
        if tag == "script":
            script_record = ScriptRecord(
                attributes=[(str(name), None if value is None else str(value)) for name, value in attrs],
                position=self.getpos(),
            )
            self.scripts.append(script_record)
            self._active_script = script_record
        if tag == "meta":
            meta_attributes = [
                (
                    attribute_local_name(str(name)),
                    "" if value is None else str(value),
                )
                for name, value in attrs
            ]
            has_http_equiv = any(name == "http-equiv" for name, _ in meta_attributes)
            meta_names = [
                security_normalize(value).lower()
                for name, value in meta_attributes
                if name == "name"
            ]
            is_version_meta = (not has_http_equiv) and meta_names == ["roadmap-map-version"]
            for name, value in meta_attributes:
                normalized = security_normalize(value)
                if name == "http-equiv":
                    if normalized.lower() in META_NAVIGATION_TYPES:
                        self.meta_navigation.append("http-equiv=%s" % normalized.lower())
                    if normalized.lower() == "content-security-policy":
                        content = next(
                            (
                                candidate
                                for candidate_name, candidate in meta_attributes
                                if candidate_name == "content"
                            ),
                            None,
                        )
                        if content is not None:
                            self.csp_values.append(content)
                if name == "content" and META_REFRESH_CONTENT.match(normalized):
                    if not (
                        is_version_meta
                        and ";" not in normalized
                        and "url=" not in normalized.lower()
                    ):
                        self.meta_navigation.append("content=%s" % normalized[:80])
            if any(
                name == "name" and security_normalize(value).lower() == "viewport"
                for name, value in meta_attributes
            ) and any(
                name == "content" and security_normalize(value)
                for name, value in meta_attributes
            ):
                self.viewport = True
        if "data-feature" in attributes:
            self.features.append(str(attributes["data-feature"]))
        if tag in FORBIDDEN_ELEMENTS:
            self.forbidden_elements.append(tag)
        self.event_attributes.extend(
            name for name in attributes if attribute_local_name(str(name)).startswith("on")
        )
        for raw_name, raw_value in attrs:
            attribute_name = attribute_local_name(str(raw_name))
            if attribute_name == "style" and raw_value is not None:
                for reason in css_security_violations(str(raw_value)):
                    self.css_violations.append(("style-attribute", reason))
            if tag in DYNAMIC_SVG_ELEMENTS and attribute_name in DYNAMIC_SVG_ATTRIBUTES:
                self.dynamic_svg_attributes.append((tag, attribute_name))
            if attribute_name not in URL_ATTRIBUTES or raw_value is None:
                continue
            allow_https = tag == "a" and attribute_name == "href"
            for candidate in url_candidates(attribute_name, str(raw_value)):
                url_reason = unsafe_url_reason(candidate, allow_https=allow_https)
                if url_reason is not None:
                    self.url_violations.append((tag, attribute_name, url_reason))
        if tag == "article" and "data-node-id" in attributes and has_class(attributes, "node"):
            node_id = str(attributes["data-node-id"])
            self.node_order.append(node_id)
            self.node_counts[node_id] = self.node_counts.get(node_id, 0) + 1
            self.node_types[node_id] = str(attributes.get("data-node-type"))
            self.node_text.setdefault(node_id, [])
            self.node_body_text.setdefault(node_id, [])
            self.node_body_data_text.setdefault(node_id, [])
            self.node_markdown_counts[node_id] = empty_markdown_counts()
            self.node_hidden[node_id] = hidden
            self._current_node = node_id
            self._article_depth += 1
        own_body = self._current_node is not None and has_class(attributes, "node-body")
        if own_body:
            self.node_body_present.add(str(self._current_node))
        inside_body = self._node_body_depth > 0 or own_body
        visible = not hidden and self._hidden_depth == 0 and tag not in {"style", "script"}
        data_text = attributes.get("data-text")
        if self._current_node is not None and data_text is not None and inside_body:
            self.node_body_data_text.setdefault(self._current_node, []).append(str(data_text))
        if self._current_node is not None and inside_body and visible:
            counts = self.node_markdown_counts.setdefault(
                self._current_node, empty_markdown_counts()
            )
            if tag == "strong":
                counts["strong"] += 1
            elif tag == "table":
                counts["tables"] += 1
            elif tag == "a" and "href" in attributes:
                counts["links"] += 1
            elif tag == "code" and self._pre_depth == 0:
                counts["inline_code"] += 1
        own_claim_id: str | None = None
        if "data-claim-id" in attributes:
            claim_id = str(attributes["data-claim-id"])
            declared_node_id = attributes.get("data-node-id")
            self.claims.append((claim_id, str(declared_node_id)))
            self.claim_containers.append(
                (
                    claim_id,
                    None if declared_node_id is None else str(declared_node_id),
                    self._current_node,
                )
            )
            self.claim_counts[claim_id] = self.claim_counts.get(claim_id, 0) + 1
            if tag == "li" and visible and tag not in VOID_ELEMENTS:
                own_claim_id = claim_id
                self.claim_text.setdefault(claim_id, [])
        if "data-source" in attributes and "data-target" in attributes:
            self.edges.append((str(attributes["data-source"]), str(attributes["data-target"])))
        own_path_list = attributes.get("id") == "learning-path-list"
        inside_path_list = self._path_list_depth > 0 or own_path_list
        if "data-path-node-id" in attributes and inside_path_list and visible:
            self.path_order.append(str(attributes["data-path-node-id"]))
        if "id" in attributes:
            self.ids.add(str(attributes["id"]))
            if attributes["id"] == "learning-path-list" and "data-node-count" in attributes:
                try:
                    self.path_count = int(attributes["data-node-count"])
                except (TypeError, ValueError):
                    self.path_count = None
        if tag not in VOID_ELEMENTS:
            own_pre = tag == "pre"
            self._open_elements.append((tag, own_hidden, own_body, own_claim_id, own_pre, own_path_list))
            if own_hidden:
                self._hidden_depth += 1
            if own_body:
                self._node_body_depth += 1
            if own_claim_id is not None:
                self._claim_stack.append(own_claim_id)
            if own_pre:
                self._pre_depth += 1
            if own_path_list:
                self._path_list_depth += 1

    def _close_element(self, tag: str) -> None:
        """Close the innermost open element named ``tag``.

        Matching by name alone would let the closing ``</div>`` of an inner
        plain DIV clear the outer ``<div hidden>``.  Popping the real stack
        keeps the outer entry (and its hidden depth) until the outer element
        itself closes.  Elements left open inside the matched one are dropped
        with it, mirroring the browser's implied end tags.
        """
        for position in range(len(self._open_elements) - 1, -1, -1):
            if self._open_elements[position][0] == tag:
                break
        else:
            return
        while len(self._open_elements) > position:
            _, own_hidden, own_body, own_claim_id, own_pre, own_path_list = self._open_elements.pop()
            if own_hidden:
                self._hidden_depth -= 1
            if own_body:
                self._node_body_depth -= 1
            if own_claim_id is not None and self._claim_stack and self._claim_stack[-1] == own_claim_id:
                self._claim_stack.pop()
            if own_pre:
                self._pre_depth -= 1
            if own_path_list:
                self._path_list_depth -= 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "style":
            self._in_style = False
        if tag == "script":
            if self._active_script is None:
                self.stray_script_end_count += 1
            else:
                self._active_script.closed = True
                self._active_script = None
        if tag == "article" and self._article_depth:
            self._article_depth -= 1
            self._current_node = None
        self._close_element(tag)

    def handle_data(self, data: str) -> None:
        if self._active_script is not None:
            self._active_script.parts.append(data)
        elif self._in_style:
            self.styles.append(data)
        elif self._hidden_depth > 0:
            return
        else:
            self.text.append(data)
            if self._claim_stack:
                self.claim_text.setdefault(self._claim_stack[-1], []).append(data)
            if self._current_node is not None:
                self.node_text.setdefault(self._current_node, []).append(data)
                if self._node_body_depth > 0:
                    self.node_body_text.setdefault(self._current_node, []).append(data)


def expected_payload_filename(document, requirements: dict) -> str:
    front = document.front_matter or {}
    title = str(front.get("title") or requirements.get("title") or "Learning Map")
    return "%s.md" % safe_payload_filename(title)


def _expected_csps_for_runtime(runtime_hash: str | None, *, legacy_compat: bool) -> tuple[str, ...]:
    if not legacy_compat:
        return (EXPECTED_CSP,)
    if runtime_hash == LEGACY_RUNTIME_SCRIPT_SHA256:
        return (LEGACY_CSP, _csp_for_script_hex(LEGACY_RUNTIME_SCRIPT_SHA256))
    if runtime_hash in EXPORT_RUNTIME_HASHES:
        return (_csp_for_script_hex(runtime_hash),)
    return (EXPECTED_CSP,)


def validate_scripts(
    parser: PageParser,
    document,
    requirements: dict,
    *,
    legacy_compat: bool = False,
) -> list[tuple[str, str]]:
    findings: list[tuple[str, str]] = []
    if parser.stray_script_end_count:
        findings.append(
            (
                "RENDER_STRAY_SCRIPT_END",
                "found %d closing script tag(s) without a matching open element"
                % parser.stray_script_end_count,
            )
        )
    unclosed = [record for record in parser.scripts if not record.closed]
    if unclosed:
        positions = ", ".join("%d:%d" % record.position for record in unclosed)
        findings.append(("RENDER_SCRIPT_UNCLOSED", "unclosed script start(s) at %s" % positions))
    if len(parser.scripts) != 2:
        findings.append(
            (
                "RENDER_SCRIPT_COUNT_DIFFERS",
                "expected exactly 2 scripts, found %d" % len(parser.scripts),
            )
        )
    payload_indices = [
        index
        for index, record in enumerate(parser.scripts)
        if any(
            attribute_local_name(str(name)) == "id" and value == "learning-map-source"
            for name, value in record.attributes
        )
    ]
    runtime_indices = [
        index for index, record in enumerate(parser.scripts) if not record.attributes
    ]
    if len(payload_indices) != 1:
        findings.append(
            (
                "RENDER_PAYLOAD_ATTRIBUTES_INVALID",
                "expected exactly one learning-map-source script, found %d"
                % len(payload_indices),
            )
        )
    if len(runtime_indices) != 1:
        findings.append(
            (
                "RENDER_RUNTIME_SCRIPT_ATTRIBUTES_INVALID",
                "expected exactly one no-attribute runtime script, found %d"
                % len(runtime_indices),
            )
        )
    runtime = parser.scripts[runtime_indices[0]] if len(runtime_indices) == 1 else None
    payload_record = parser.scripts[payload_indices[0]] if len(payload_indices) == 1 else None
    has_derived_exports = False
    if runtime is not None:
        runtime_hash = hashlib.sha256(runtime.content.encode("utf-8")).hexdigest().upper()
        if legacy_compat:
            has_derived_exports = runtime_hash in EXPORT_RUNTIME_HASHES
            allowed_hashes = set(EXPORT_RUNTIME_HASHES) | {LEGACY_RUNTIME_SCRIPT_SHA256}
        else:
            has_derived_exports = runtime_hash == RUNTIME_SCRIPT_SHA256
            allowed_hashes = {RUNTIME_SCRIPT_SHA256}
        if runtime_hash not in allowed_hashes:
            findings.append(
                (
                    "RENDER_RUNTIME_SCRIPT_DIFFERS",
                    "runtime script SHA-256 %s does not match %s"
                    % (runtime_hash, RUNTIME_SCRIPT_SHA256),
                )
            )
    if (
        runtime is not None
        and payload_record is not None
        and (
            parser.scripts[0] is not payload_record
            or len(parser.scripts) < 2
            or parser.scripts[1] is not runtime
        )
    ):
        findings.append(
            (
                "RENDER_SCRIPT_ORDER_INVALID",
                "the canonical payload script must precede the runtime script",
            )
        )
    if payload_record is None:
        return findings
    if document is None:
        findings.append(("RENDER_PAYLOAD_MISSING", "the approved Markdown document is unavailable"))
        return findings
    expected_attributes = {
        "id": "learning-map-source",
        "type": "application/json",
        "data-sha256": document.file.sha256,
    }
    actual_attributes = [
        (str(name).lower(), None if value is None else str(value))
        for name, value in payload_record.attributes
    ]
    actual_names = [name for name, _ in actual_attributes]
    if (
        len(actual_attributes) != len(expected_attributes)
        or len(set(actual_names)) != len(actual_attributes)
        or set(actual_names) != set(expected_attributes)
        or any(expected_attributes.get(name) != value for name, value in actual_attributes)
    ):
        findings.append(
            (
                "RENDER_PAYLOAD_ATTRIBUTES_INVALID",
                "the Markdown payload script attributes do not match the exact approved contract",
            )
        )
    body = payload_record.content
    try:
        payload = json.loads(body)
    except (TypeError, ValueError):
        findings.append(("RENDER_PAYLOAD_JSON_INVALID", "the Markdown payload is not valid JSON"))
        return findings
    canonical = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    if has_derived_exports:
        canonical = canonical.replace("<", "\\u003c")
    if body != canonical:
        findings.append(
            (
                "RENDER_PAYLOAD_NOT_CANONICAL",
                "the Markdown payload JSON is not in canonical builder form",
            )
        )
    expected_keys = PAYLOAD_KEYS | {"downloads"} if has_derived_exports else PAYLOAD_KEYS
    if not isinstance(payload, dict) or set(payload) != expected_keys:
        findings.append(
            (
                "RENDER_PAYLOAD_FIELDS_INVALID",
                "the Markdown payload fields do not match the approved contract",
            )
        )
        return findings
    if payload.get("encoding") != "base64":
        findings.append(("RENDER_PAYLOAD_FIELDS_INVALID", "the Markdown payload encoding must be base64"))
    expected_filename = expected_payload_filename(document, requirements)
    if payload.get("filename") != expected_filename:
        findings.append(
            (
                "RENDER_PAYLOAD_FILENAME_DIFFERS",
                "the Markdown payload filename must be %r" % expected_filename,
            )
        )
    payload_bytes = payload.get("bytes")
    if (
        not isinstance(payload_bytes, int)
        or isinstance(payload_bytes, bool)
        or payload_bytes != len(document.file.data)
    ):
        findings.append(("RENDER_PAYLOAD_BYTES_DIFFER", "the Markdown byte count differs from the payload"))
    if payload.get("sha256") != document.file.sha256:
        findings.append(("RENDER_PAYLOAD_HASH_DIFFERS", "the Markdown payload hash attribute differs from the document"))
    encoded = payload.get("data")
    if not isinstance(encoded, str):
        findings.append(("RENDER_PAYLOAD_FIELDS_INVALID", "the Markdown payload data must be a Base64 string"))
        return findings
    try:
        decoded = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        findings.append(("RENDER_PAYLOAD_BASE64_INVALID", "the Markdown payload is not valid Base64"))
        return findings
    if base64.b64encode(decoded).decode("ascii") != encoded:
        findings.append(("RENDER_PAYLOAD_BASE64_INVALID", "the Markdown payload is not canonical Base64"))
    if decoded != document.file.data:
        findings.append(("RENDER_PAYLOAD_BYTES_DIFFER", "the decoded Markdown bytes differ from the document"))
    if hashlib.sha256(decoded).hexdigest() != document.file.sha256:
        findings.append(("RENDER_PAYLOAD_HASH_DIFFERS", "the decoded Markdown SHA-256 differs from the document"))
    return findings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cycle_arguments(parser)
    parser.add_argument("--html", type=Path, help="only the resolved formal page is accepted (historical layouts stay readable)")
    parser.add_argument("--report", type=Path, help="report path (defaults to 07-validation/render-verification.json)")
    parser.add_argument("--browser-evidence", type=Path, help="JSON with per-feature browser results")
    parser.add_argument("--output", type=Path, help="write the script_result JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = new_result("RENDER_VERIFIED")
        cycle = load_cycle(cycle_argument(args))
        resolved_html, historical = resolve_html_path(cycle)
        legacy_compat = historical or (frozen_release_reason(cycle) is not None)
        html_path = resolved_html
        html_label = sidecar_html_path(cycle, html_path)
        if args.html is not None and args.html.resolve() != resolved_html.resolve():
            add_error(
                result,
                "RENDER_HTML_NOT_FORMAL: --html must be the resolved formal page %s" % html_label,
                file=html_label,
            )
            return finish(result, output=args.output, code="RENDER_FAILED")
        report_path, external_report, report_problem = verification_report_path(
            cycle, DEFAULT_RENDER_REPORT, args.report
        )
        if report_problem is not None:
            add_error(result, report_problem, file=html_label)
            return finish(result, output=args.output, code="RENDER_FAILED")
        assert report_path is not None
        if external_report:
            add_warning(
                result,
                "REPORT_OUTSIDE_FROZEN_RELEASE: the frozen release is read-only; the verification report goes to %s"
                % report_path.as_posix(),
            )
        report: dict = {
            "schema_version": "1.0",
            "checked_at": now_iso(),
            "html": html_label,
            "features": {},
            "errors": [],
            "execution": "STATIC_CONTRACT",
            "browser_verified": False,
        }
        if not html_path.is_file():
            add_error(result, "RENDER_HTML_MISSING: %s" % html_label, file=html_label)
            _write_report(report_path, report, result)
            return finish(result, output=args.output, code="RENDER_FAILED")
        page = html_path.read_bytes().decode("utf-8")
        parser = PageParser()
        parser.feed(page)
        parser.close()
        bind_input(result, "html", html_path)
        report["html_sha256"] = sha256_file(html_path)
        architecture = (cycle.json.get("architecture") or {}).get("nodes") or []
        document = cycle.map
        requirements = cycle.json.get("requirements") or {}
        claims = list(document.claims) if document else []
        node_ids = [str(node.get("id")) for node in architecture]
        for condition, detail in validate_scripts(parser, document, requirements, legacy_compat=legacy_compat):
            add_error(result, "%s: %s" % (condition, detail), file=html_label)
        page_text = normalize_text("".join(parser.text))
        policy = cycle.json.get("policy") or {}
        raw_threshold = policy.get("html_text_coverage_threshold")
        threshold = float(raw_threshold) if isinstance(raw_threshold, (int, float)) and not isinstance(raw_threshold, bool) else 0.98

        for node in architecture:
            node_id = str(node.get("id"))
            count = parser.node_counts.get(node_id, 0)
            if count == 0:
                add_error(result, "RENDER_NODE_MISSING: %s" % node_id, file=html_label, node_id=node_id)
            elif count > 1:
                add_error(result, "RENDER_NODE_DUPLICATE: %s" % node_id, file=html_label, node_id=node_id)
            if node_id in parser.node_types and parser.node_types[node_id] != str(node.get("type")):
                add_error(result, "RENDER_NODE_TYPE_DIFFERS: %s" % node_id, file=html_label, node_id=node_id)
            if "node-%s" % node_id not in parser.ids:
                add_error(result, "RENDER_NODE_ANCHOR_MISSING: %s" % node_id, file=html_label, node_id=node_id)
            if parser.node_hidden.get(node_id):
                add_error(result, "RENDER_NODE_HIDDEN: %s is rendered inside a hidden container" % node_id, file=html_label, node_id=node_id)
        if parser.node_order != node_ids:
            add_error(result, "RENDER_NODE_ORDER_DIFFERS", file=html_label)
        for claim in claims:
            count = parser.claim_counts.get(claim.claim_id, 0)
            if count == 0:
                add_error(result, "RENDER_CLAIM_MISSING: %s" % claim.claim_id, file=html_label, claim_id=claim.claim_id)
            elif count > 1:
                add_error(result, "RENDER_CLAIM_DUPLICATE: %s" % claim.claim_id, file=html_label, claim_id=claim.claim_id)
            claim_visible = normalize_text("".join(parser.claim_text.get(claim.claim_id, [])))
            if normalize_text(claim.text) not in claim_visible:
                add_error(result, "RENDER_CLAIM_TEXT_MISSING: %s" % claim.claim_id, file=html_label, claim_id=claim.claim_id)
        expected_claim_nodes = {claim.claim_id: claim.node_id for claim in claims}
        for claim_id, declared_node_id, container_node_id in parser.claim_containers:
            expected = expected_claim_nodes.get(claim_id)
            if expected is not None and expected != declared_node_id:
                add_error(result, "RENDER_CLAIM_NODE_DIFFERS: %s" % claim_id, file=html_label, claim_id=claim_id)
            if (
                container_node_id is None
                or container_node_id != declared_node_id
                or (expected is not None and container_node_id != expected)
            ):
                add_error(
                    result,
                    "RENDER_CLAIM_CONTAINER_MISMATCH: %s placed in %r (expected %r)"
                    % (claim_id, container_node_id, expected or declared_node_id),
                    file=html_label,
                    claim_id=claim_id,
                )
        expected_edges = {(str(node.get("id")), str(target)) for node in architecture for target in (node.get("prerequisites") or [])}
        missing_edges = sorted(expected_edges - set(parser.edges))
        extra_edges = sorted(set(parser.edges) - expected_edges)
        for source, target in missing_edges:
            add_error(result, "RENDER_EDGE_MISSING: %s -> %s" % (source, target), file=html_label)
        for source, target in extra_edges:
            add_error(result, "RENDER_EDGE_EXTRA: %s -> %s" % (source, target), file=html_label)
        required_text = [str(node.get("title")) for node in architecture] + [claim.text for claim in claims]
        found = sum(1 for item in required_text if normalize_text(item) in page_text)
        coverage = (found / len(required_text)) if required_text else 1.0
        report["text_coverage"] = round(coverage, 4)
        if coverage < threshold:
            add_error(
                result,
                "RENDER_TEXT_COVERAGE_BELOW_THRESHOLD: %.4f < %.4f" % (coverage, threshold),
                file=html_label,
            )
        checked_blocks = 0
        ignored_blocks = 0
        missing_blocks: list[str] = []
        if document is not None:
            for node in architecture:
                node_id = str(node.get("id"))
                entry = document.node_entry(node_id)
                if entry is None:
                    continue
                full_visible = normalize_text("".join(parser.node_text.get(node_id, [])))
                if node_id in parser.node_body_present:
                    body_visible = normalize_text("".join(parser.node_body_text.get(node_id, [])))
                else:
                    body_visible = full_visible
                blocks: list[tuple[str, str, bool]] = [
                    ("title", str(node.get("title")), False)
                ]
                outcomes = node.get("learning_outcomes")
                if isinstance(outcomes, list):
                    blocks.extend(("outcome", str(item), False) for item in outcomes)
                blocks.extend((block.kind, block.text, True) for block in entry.body)
                for kind, text, from_body in blocks:
                    if not text.strip():
                        continue
                    checked_blocks += 1
                    expected_text, ignored = markdown_block_visible_text(text, kind=kind)
                    if ignored:
                        ignored_blocks += 1
                        continue
                    expected_block = normalize_text(expected_text)
                    if not expected_block:
                        ignored_blocks += 1
                        continue
                    visible = body_visible if from_body else full_visible
                    if expected_block not in visible:
                        missing_blocks.append("%s (%s)" % (node_id, kind))
                        add_error(
                            result,
                            "RENDER_NODE_BODY_MISSING: %s %s" % (node_id, kind),
                            file=html_label,
                            node_id=node_id,
                        )
        report["body_blocks_checked"] = checked_blocks
        report["body_blocks_ignored"] = ignored_blocks
        report["body_blocks_missing"] = missing_blocks
        for node_id, values in sorted(parser.node_body_data_text.items()):
            if any(v.strip() for v in values):
                add_error(
                    result,
                    "RENDER_DATA_TEXT_SHELL: %s relies on data-text inside node-body" % node_id,
                    file=html_label,
                    node_id=node_id,
                )
        source_counts_by_node = source_markdown_counts(document) if document is not None else {}
        actual_counts_by_node = {
            node_id: parser.node_markdown_counts.get(node_id, empty_markdown_counts())
            for node_id in node_ids
        }
        source_counts = total_markdown_counts(
            {
                node_id: source_counts_by_node.get(node_id, empty_markdown_counts())
                for node_id in node_ids
            }
        )
        actual_counts = total_markdown_counts(actual_counts_by_node)
        markdown_count_mismatches: list[dict] = []
        for node_id in node_ids:
            source_node_counts = source_counts_by_node.get(node_id, empty_markdown_counts())
            actual_node_counts = actual_counts_by_node.get(node_id, empty_markdown_counts())
            for key in MARKDOWN_COUNT_KEYS:
                if source_node_counts[key] == actual_node_counts[key]:
                    continue
                markdown_count_mismatches.append(
                    {
                        "node_id": node_id,
                        "kind": key,
                        "source": source_node_counts[key],
                        "rendered": actual_node_counts[key],
                    }
                )
                add_error(
                    result,
                    "%s: %s source %d != rendered %d"
                    % (
                        MARKDOWN_COUNT_ERRORS[key],
                        node_id,
                        source_node_counts[key],
                        actual_node_counts[key],
                    ),
                    file=html_label,
                    node_id=node_id,
                )
        report["markdown_render_counts"] = {
            "source": source_counts,
            "actual": actual_counts,
            "source_by_node": source_counts_by_node,
            "actual_by_node": actual_counts_by_node,
            "mismatches": markdown_count_mismatches,
        }
        if parser.path_count != len(node_ids):
            add_error(
                result,
                "RENDER_PATH_COUNT_DIFFERS: %r != %d" % (parser.path_count, len(node_ids)),
                file=html_label,
            )
        path_order_errors: list[str] = []
        if not legacy_compat and parser.path_order:
            path_order_errors = learning_path_order_errors(parser.path_order, architecture)
            for issue in path_order_errors:
                add_error(result, "RENDER_PATH_ORDER_INVALID: %s" % issue, file=html_label)
        elif not legacy_compat and node_ids:
            add_error(
                result,
                "RENDER_PATH_ORDER_MISSING: learning-path-list items must declare data-path-node-id",
                file=html_label,
            )
        report["path_order_errors"] = path_order_errors
        styles = "".join(parser.styles)
        responsive = parser.viewport and styles.count("@media") >= 2
        feature_status = {}
        for feature in STATIC_FEATURES:
            feature_status[feature] = "PASS" if parser.features.count(feature) else "FAIL"
        if path_order_errors or (not legacy_compat and node_ids and not parser.path_order):
            feature_status["H08"] = "FAIL"
        for feature in FEATURES:
            count = parser.features.count(feature)
            if count > 1:
                add_error(result, "RENDER_FEATURE_DUPLICATE: %s" % feature, file=html_label)
            if feature in STATIC_FEATURES and count == 0:
                add_error(result, "RENDER_FEATURE_MISSING: %s" % feature, file=html_label)
        for feature in BROWSER_FEATURES:
            if feature == "H10":
                continue
            if parser.features.count(feature) == 0:
                feature_status[feature] = "FAIL"
                add_error(result, "RENDER_FEATURE_MISSING: %s" % feature, file=html_label)
            else:
                feature_status[feature] = "NOT_EXECUTED"
        if not responsive:
            feature_status["H10"] = "FAIL"
            add_error(result, "RENDER_RESPONSIVE_CONTRACT_MISSING", file=html_label)
        else:
            feature_status["H10"] = "NOT_EXECUTED"
        browser_evidence_status = "NOT_PROVIDED"
        if args.browser_evidence is not None:
            if not args.browser_evidence.is_file():
                add_error(result, "RENDER_BROWSER_EVIDENCE_UNREADABLE", file=str(args.browser_evidence))
                browser_evidence_status = "UNREADABLE"
            else:
                evidence, evidence_file = read_json_strict(args.browser_evidence)
                if not isinstance(evidence, dict):
                    add_error(result, "RENDER_BROWSER_EVIDENCE_INVALID: evidence must be a JSON object", file=str(args.browser_evidence))
                    browser_evidence_status = "INVALID"
                elif not valid_checked_at(evidence.get("checked_at")):
                    add_error(
                        result,
                        "RENDER_BROWSER_EVIDENCE_INVALID: checked_at must be an ISO-8601 string",
                        file=str(args.browser_evidence),
                    )
                    browser_evidence_status = "INVALID"
                elif evidence.get("html_sha256") != report["html_sha256"]:
                    add_error(
                        result,
                        "RENDER_BROWSER_EVIDENCE_STALE: the evidence does not bind the current page",
                        file=str(args.browser_evidence),
                    )
                    browser_evidence_status = "STALE"
                else:
                    problem = browser_problem(evidence, cycle.text.get("map"), architecture, historical=legacy_compat)
                    try:
                        evidence_path = args.browser_evidence.resolve().relative_to(cycle.path.resolve()).as_posix()
                    except ValueError:
                        evidence_path = args.browser_evidence.resolve().as_posix()
                        if not external_report:
                            problem = "browser evidence must be inside the cycle"
                    results = evidence.get("features")
                    if not isinstance(results, dict) or any(
                        not isinstance(v, str) or v not in VALID_FEATURE_VALUES for v in results.values()
                    ):
                        problem = "invalid browser features"
                    if problem:
                        add_error(result, "RENDER_BROWSER_EVIDENCE_INVALID: " + problem, file=evidence_path)
                        browser_evidence_status = "INVALID"
                    else:
                        assert isinstance(results, dict)
                        for feature in FEATURES:
                            if feature not in results:
                                continue
                            if feature in BROWSER_FEATURES:
                                feature_status[feature] = results[feature]
                            elif results[feature] == "FAIL":
                                feature_status[feature] = "FAIL"
                        report["browser_evidence_file"] = {
                            "path": evidence_path, "sha256": evidence_file.sha256, "bytes": evidence_file.size,
                        }
                        report["browser_evidence"] = evidence
                        report["execution"] = "STATIC_AND_BROWSER"
                        report["browser_verified"] = True
                        browser_evidence_status = "APPLIED"
        report["browser_evidence_status"] = browser_evidence_status
        for tag in FORBIDDEN_ELEMENTS:
            if tag in parser.forbidden_elements or re.search(
                r"<%s[\s>]" % tag, page, re.IGNORECASE
            ):
                add_error(result, "RENDER_FORBIDDEN_ELEMENT: %s" % tag, file=html_label)
        if parser.event_attributes:
            add_error(result, "RENDER_UNSAFE_ATTRIBUTE: event handler", file=html_label)
        for navigation in sorted(set(parser.meta_navigation)):
            add_error(result, "RENDER_META_NAVIGATION: %s" % navigation, file=html_label)
        runtime_scripts = [record for record in parser.scripts if not record.attributes]
        runtime_hash = (
            hashlib.sha256(runtime_scripts[0].content.encode("utf-8")).hexdigest().upper()
            if len(runtime_scripts) == 1
            else None
        )
        expected_csps = _expected_csps_for_runtime(runtime_hash, legacy_compat=legacy_compat)
        csp_ok = len(parser.csp_values) == 1 and parser.csp_values[0] in expected_csps
        expected_csp = parser.csp_values[0] if csp_ok else expected_csps[0]
        if not csp_ok:
            add_error(
                result,
                "RENDER_CSP_CONTRACT_INVALID: expected exactly one CSP meta element matching the runtime script contract",
                file=html_label,
            )
        for tag, attribute_name, reason in sorted(set(parser.url_violations)):
            if reason == "remote":
                condition = "RENDER_REMOTE_ASSET"
            elif reason == "javascript-scheme":
                condition = "RENDER_JAVASCRIPT_URL"
            else:
                condition = "RENDER_UNSAFE_URL"
            add_error(
                result,
                "%s: <%s %s> uses %s" % (condition, tag, attribute_name, reason),
                file=html_label,
            )
        css_violations = set(parser.css_violations)
        css_violations.update(
            ("style-element", reason)
            for reason in css_security_violations("".join(parser.styles))
        )
        for source, reason in sorted(css_violations):
            condition = (
                "RENDER_JAVASCRIPT_URL"
                if reason == "javascript-scheme"
                else "RENDER_REMOTE_ASSET"
            )
            add_error(
                result,
                "%s: <%s> uses %s" % (condition, source, reason),
                file=html_label,
            )
        for tag, attribute_name in sorted(set(parser.dynamic_svg_attributes)):
            add_error(
                result,
                "RENDER_DYNAMIC_SVG: <%s %s> uses an SVG animation URL attribute"
                % (tag, attribute_name),
                file=html_label,
            )
        report["features"] = feature_status
        report["node_count"] = len(node_ids)
        report["claim_count"] = len(claims)
        report["edge_count"] = len(expected_edges)
        report["path_count"] = parser.path_count
        report["script_count"] = len(parser.scripts)
        report["stray_script_end_count"] = parser.stray_script_end_count
        report["unclosed_script_count"] = sum(not record.closed for record in parser.scripts)
        report["meta_navigation"] = sorted(set(parser.meta_navigation))
        report["csp_contract"] = {
            "expected": expected_csp,
            "observed": parser.csp_values,
            "ok": csp_ok,
        }
        report["css_violations"] = [
            {"source": source, "reason": reason}
            for source, reason in sorted(css_violations)
        ]
        report["dynamic_svg_attributes"] = [
            {"tag": tag, "attribute": attribute_name}
            for tag, attribute_name in sorted(set(parser.dynamic_svg_attributes))
        ]
        report["url_violations"] = [
            {"tag": tag, "attribute": attribute, "reason": reason}
            for tag, attribute, reason in sorted(set(parser.url_violations))
        ]
        report["missing_edges"] = ["%s -> %s" % edge for edge in missing_edges]
        report["extra_edges"] = ["%s -> %s" % edge for edge in extra_edges]
        report["errors"] = [entry["condition"] for entry in result["errors"]]
        report["ok"] = result["ok"]
        _write_report(report_path, report, result)
        result["data"].update(
            {
                "html_sha256": report["html_sha256"],
                "node_count": report["node_count"],
                "claim_count": report["claim_count"],
                "edge_count": report["edge_count"],
                "text_coverage": report["text_coverage"],
                "body_blocks_checked": report["body_blocks_checked"],
                "body_blocks_ignored": report["body_blocks_ignored"],
                "body_blocks_missing": report["body_blocks_missing"],
                "markdown_render_counts": report["markdown_render_counts"],
                "features": feature_status,
                "browser_verified": report["browser_verified"],
                "browser_evidence_status": report["browser_evidence_status"],
                "report": report_path.as_posix(),
            }
        )
        if report["browser_verified"]:
            result["data"]["browser_features"] = {feature: feature_status.get(feature) for feature in BROWSER_FEATURES}
        else:
            add_warning(
                result,
                "H06, H07 and H10 are NOT_EXECUTED: no browser run was supplied; static markers alone do not prove interaction or responsive rendering",
            )
        return finish(result, output=args.output, code=None if result["ok"] else "RENDER_FAILED")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def _write_report(path: Path, report: dict, result: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    report["errors"] = [entry["condition"] for entry in result["errors"]]
    report["ok"] = result["ok"]
    atomic_write_json(path, report)


if __name__ == "__main__":
    raise SystemExit(main())
