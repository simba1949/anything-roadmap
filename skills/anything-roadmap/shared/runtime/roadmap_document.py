"""Markdown parsing for the approved learning-map syntax (P3).

The parser is intentionally explicit: it recognises only the two structural
constructs checkpoint B approved — a ``roadmap-node`` fenced JSON block that
must sit directly under a heading, and ``> [!CLAIM:<id>]`` blocks made of a
single quoted paragraph.  Everything else stays ordinary prose.

It never "guesses" a node by regex-scanning arbitrary text, and it never
normalises the source bytes: the returned document keeps the original
``TextFile`` so callers can bind hashes and export bytes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from roadmap_runtime import (
    InputError,
    TextFile,
    binding_for,
    loads_strict,
    read_text_file,
)

FENCE_RE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.*?)[ \t]*$")
CLAIM_RE = re.compile(r"^>\s*\[!CLAIM:([^\]]*)\](.*)$")
TRAILING_HASHES_RE = re.compile(r"[ \t]+#+[ \t]*$")

NODE_FIELDS = (
    "id",
    "type",
    "title",
    "parent_id",
    "priority",
    "child_ids",
    "prerequisites",
    "related_nodes",
    "scope_ids",
    "learning_outcomes",
    "evidence_ids",
    "claim_ids",
)
OPTIONAL_NODE_FIELDS = (
    "selection_rationale",
    "diagnostic_check",
    "practice_tasks",
    "transfer_task",
    "review_checkpoints",
)
ALL_NODE_FIELDS = NODE_FIELDS + OPTIONAL_NODE_FIELDS
NODE_TYPES = ("module", "topic", "knowledge_point")
PRIORITIES = ("core", "supporting", "optional", "frontier", "experimental")
FORBIDDEN_CLAIM_MARKUP = ("**", "__", "`", "](", "![", "<http", "<a ")

FRONT_MATTER_FIELDS = (
    "schema_version",
    "map_id",
    "map_version",
    "title",
    "learning_object_type",
    "scope_level",
    "language",
    "requirements_id",
    "requirements_sha256",
    "architecture_id",
    "architecture_sha256",
)


@dataclass
class Heading:
    level: int
    title: str
    line: int


@dataclass
class BodyBlock:
    kind: str  # paragraph | code | subheading
    text: str
    info: str = ""
    line: int = 0


@dataclass
class NodeEntry:
    node: dict
    heading: Heading
    body: list[BodyBlock] = field(default_factory=list)


@dataclass
class ClaimBlock:
    claim_id: str
    node_id: str | None
    text: str
    line: int
    markup: list[str] = field(default_factory=list)


@dataclass
class MapDocument:
    file: TextFile
    front_matter: dict | None
    headings: list[Heading]
    nodes: list[NodeEntry]
    claims: list[ClaimBlock]
    errors: list[dict]
    intro: str = ""

    @property
    def node_map(self) -> dict[str, dict]:
        return {entry.node["id"]: entry.node for entry in self.nodes}

    @property
    def claim_ids(self) -> list[str]:
        return [claim.claim_id for claim in self.claims]

    def node_entry(self, node_id: str) -> NodeEntry | None:
        for entry in self.nodes:
            if entry.node["id"] == node_id:
                return entry
        return None


def parse_learning_map(path: Path, *, label: str | None = None) -> MapDocument:
    return parse_learning_map_text(read_text_file(path, label=label), label=label or str(path))


def parse_learning_map_text(document: TextFile, *, label: str | None = None) -> MapDocument:
    label = label or str(document.path)
    errors: list[dict] = []
    lines = document.text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]

    def fail(condition: str, *, field_name: str | None = None, node_id: str | None = None, claim_id: str | None = None) -> None:
        errors.append(
            {
                "file": label,
                "field": field_name,
                "node_id": node_id,
                "claim_id": claim_id,
                "condition": condition,
            }
        )

    front_matter: dict | None = None
    index = 0
    if not lines or lines[0].strip() != "---":
        fail("FRONT_MATTER_MISSING")
    else:
        closing = None
        for cursor in range(1, len(lines)):
            if lines[cursor].strip() == "---":
                closing = cursor
                break
        if closing is None:
            fail("FRONT_MATTER_UNCLOSED")
            index = len(lines)
        else:
            raw = "\n".join(lines[1:closing])
            try:
                value = loads_strict(raw)
            except InputError as exc:
                fail("FRONT_MATTER_INVALID_JSON: %s" % exc)
                value = None
            if value is not None and not isinstance(value, dict):
                fail("FRONT_MATTER_NOT_OBJECT")
                value = None
            if isinstance(value, dict):
                missing = [name for name in FRONT_MATTER_FIELDS if name not in value]
                extra = sorted(set(value) - set(FRONT_MATTER_FIELDS))
                if missing:
                    fail("FRONT_MATTER_MISSING_FIELDS: %s" % ", ".join(missing))
                if extra:
                    fail("FRONT_MATTER_UNKNOWN_FIELDS: %s" % ", ".join(extra))
                front_matter = value
            index = closing + 1

    headings: list[Heading] = []
    nodes: list[NodeEntry] = []
    claims: list[ClaimBlock] = []
    seen_node_ids: set[str] = set()
    seen_claim_ids: set[str] = set()
    current: NodeEntry | None = None
    last_heading_line = -10
    intro_lines: list[str] = []

    fence_char: str | None = None
    fence_len = 0
    fence_info = ""
    fence_lines: list[str] = []
    fence_open_line = 0

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        fence = FENCE_RE.match(line)

        if fence_char is None:
            if fence:
                fence_char = fence.group(2)[0]
                fence_len = len(fence.group(2))
                fence_info = fence.group(3).strip()
                fence_lines = []
                fence_open_line = index + 1
                if fence_info.startswith("roadmap-node"):
                    if fence_info != "roadmap-node":
                        fail("NODE_BLOCK_INFO_NOT_EXACT", field_name="roadmap-node")
                    if index - 1 != last_heading_line:
                        fail("NODE_BLOCK_NOT_ADJACENT_TO_HEADING", field_name="roadmap-node")
                index += 1
                continue

            heading = HEADING_RE.match(line)
            if heading:
                title = TRAILING_HASHES_RE.sub("", heading.group(2)).strip()
                level = len(heading.group(1))
                next_line = lines[index + 1] if index + 1 < len(lines) else ""
                next_fence = FENCE_RE.match(next_line)
                is_node_heading = bool(
                    next_fence and next_fence.group(3).strip().startswith("roadmap-node")
                )
                if current is not None and not is_node_heading:
                    current.body.append(
                        BodyBlock(kind="subheading", text=title, info=str(level), line=index + 1)
                    )
                    index += 1
                    continue
                current = None
                headings.append(Heading(level=level, title=title, line=index + 1))
                last_heading_line = index
                index += 1
                continue

            claim = CLAIM_RE.match(line)
            if claim:
                claim_id = claim.group(1).strip()
                marker_rest = claim.group(2).strip()
                if marker_rest:
                    fail("CLAIM_MARKER_TRAILING_TEXT", claim_id=claim_id or "<empty>")
                body_lines: list[str] = []
                cursor = index + 1
                multiline = False
                while cursor < len(lines) and lines[cursor].startswith(">"):
                    piece = lines[cursor][1:]
                    if piece.startswith(" "):
                        piece = piece[1:]
                    if not piece.strip():
                        multiline = True
                    body_lines.append(piece)
                    cursor += 1
                text = " ".join(piece.strip() for piece in body_lines if piece.strip())
                markup = [token for token in FORBIDDEN_CLAIM_MARKUP if token in text]
                if not claim_id:
                    fail("CLAIM_ID_MISSING")
                elif not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", claim_id):
                    fail("CLAIM_ID_INVALID", claim_id=claim_id)
                if not text:
                    fail("CLAIM_EMPTY", claim_id=claim_id or "<empty>")
                if multiline:
                    fail("CLAIM_MULTI_PARAGRAPH", claim_id=claim_id or "<empty>")
                if markup:
                    fail("CLAIM_MARKUP_NOT_ALLOWED: %s" % ", ".join(markup), claim_id=claim_id or "<empty>")
                if claim_id in seen_claim_ids:
                    fail("CLAIM_DUPLICATE", claim_id=claim_id)
                seen_claim_ids.add(claim_id)
                node_id = current.node["id"] if current is not None else None
                if node_id is None:
                    fail("CLAIM_OUTSIDE_NODE", claim_id=claim_id or "<empty>")
                claims.append(
                    ClaimBlock(claim_id=claim_id, node_id=node_id, text=text, line=index + 1, markup=markup)
                )
                index = cursor
                continue

            if current is not None:
                if stripped:
                    current.body.append(BodyBlock(kind="paragraph", text=stripped, line=index + 1))
            elif stripped and front_matter is not None and not headings:
                intro_lines.append(stripped)
            index += 1
            continue

        # inside a fence
        if fence and fence.group(2)[0] == fence_char and len(fence.group(2)) >= fence_len and not fence.group(3).strip():
            content = "\n".join(fence_lines)
            if fence_info == "roadmap-node":
                entry = _parse_node_block(
                    content,
                    heading_line=last_heading_line,
                    block_line=fence_open_line,
                    fail=fail,
                )
                if entry is not None:
                    node_id = entry.node["id"]
                    if node_id in seen_node_ids:
                        fail("NODE_DUPLICATE", node_id=node_id)
                    seen_node_ids.add(node_id)
                    nodes.append(entry)
                    current = entry
            elif current is not None:
                current.body.append(
                    BodyBlock(kind="code", text=content, info=fence_info, line=fence_open_line)
                )
            fence_char = None
            fence_info = ""
            fence_lines = []
            index += 1
            continue

        fence_lines.append(line)
        index += 1

    if fence_char is not None:
        fail("FENCE_UNCLOSED", field_name=fence_info or "code")

    document_result = MapDocument(
        file=document,
        front_matter=front_matter,
        headings=headings,
        nodes=nodes,
        claims=claims,
        errors=errors,
        intro="\n".join(intro_lines),
    )
    bind_headings(document_result)
    return document_result


def _parse_node_block(content: str, *, heading_line: int, block_line: int, fail) -> NodeEntry | None:
    if heading_line < 0:
        fail("NODE_BLOCK_WITHOUT_HEADING")
        return None
    try:
        value = loads_strict(content)
    except InputError as exc:
        fail("NODE_BLOCK_INVALID_JSON: %s" % exc)
        return None
    if not isinstance(value, dict):
        fail("NODE_BLOCK_NOT_OBJECT")
        return None
    missing = [name for name in NODE_FIELDS if name not in value]
    extra = sorted(set(value) - set(ALL_NODE_FIELDS))
    if missing:
        fail("NODE_BLOCK_MISSING_FIELDS: %s" % ", ".join(missing), node_id=str(value.get("id")))
    if extra:
        fail("NODE_BLOCK_UNKNOWN_FIELDS: %s" % ", ".join(extra), node_id=str(value.get("id")))
    node_id = value.get("id")
    if not isinstance(node_id, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", node_id):
        fail("NODE_ID_INVALID", node_id=str(node_id))
        return None
    if value.get("type") not in NODE_TYPES:
        fail("NODE_TYPE_INVALID", node_id=node_id)
    if value.get("priority") not in PRIORITIES:
        fail("NODE_PRIORITY_INVALID", node_id=node_id)
    for list_field in ("child_ids", "prerequisites", "related_nodes", "scope_ids", "learning_outcomes", "evidence_ids", "claim_ids"):
        if not isinstance(value.get(list_field), list):
            fail("NODE_FIELD_NOT_LIST: %s" % list_field, node_id=node_id)
    if not value.get("learning_outcomes"):
        fail("NODE_OUTCOMES_EMPTY", node_id=node_id)
    if value.get("parent_id") is not None and not isinstance(value.get("parent_id"), str):
        fail("NODE_PARENT_INVALID", node_id=node_id)
    heading_title = None
    return NodeEntry(
        node=value,
        heading=Heading(level=0, title=heading_title or "", line=heading_line + 1),
        body=[],
    )


def bind_headings(document: MapDocument) -> None:
    """Attach the heading that directly precedes each node block."""
    by_line = {heading.line: heading for heading in document.headings}
    for entry in document.nodes:
        heading = by_line.get(entry.heading.line)
        if heading is None:
            document.errors.append(
                {
                    "file": str(document.file.path),
                    "field": "heading",
                    "node_id": entry.node.get("id"),
                    "claim_id": None,
                    "condition": "NODE_BLOCK_WITHOUT_HEADING",
                }
            )
        else:
            entry.heading = heading


def node_text(entry: NodeEntry) -> str:
    parts = [entry.heading.title]
    outcomes = entry.node.get("learning_outcomes") or []
    parts.extend(str(item) for item in outcomes)
    for block in entry.body:
        parts.append(block.text)
    return "\n".join(parts)


def document_text(document: MapDocument) -> str:
    parts = [document.intro]
    for entry in document.nodes:
        parts.append(node_text(entry))
    parts.extend(claim.text for claim in document.claims)
    return "\n".join(part for part in parts if part)


def build_projection(document: MapDocument, *, base: Path, source_rel: str) -> dict:
    """Build the learning-map projection described by learning-map.schema.json."""
    if document.front_matter is None:
        raise InputError("cannot project a map without a valid JSON front matter")
    binding = binding_for(document.file.path, base)
    binding["path"] = source_rel
    return {
        "schema_version": "1.0",
        "front_matter": document.front_matter,
        "nodes": [entry.node for entry in document.nodes],
        "claim_blocks": [
            {"claim_id": claim.claim_id, "node_id": claim.node_id, "text": claim.text}
            for claim in document.claims
        ],
        "source_binding": binding,
    }


def structure_order_errors(document: MapDocument) -> list[dict]:
    """Enforce heading level / parent declared order for structural nodes."""
    errors: list[dict] = []
    level_of: dict[str, int] = {}
    for entry in document.nodes:
        node = entry.node
        node_id = node["id"]
        parent = node.get("parent_id")
        level = entry.heading.level
        level_of[node_id] = level
        if parent is None:
            if level != 2:
                errors.append(
                    {
                        "file": str(document.file.path),
                        "field": "parent_id",
                        "node_id": node_id,
                        "claim_id": None,
                        "condition": "STRUCTURE_ROOT_LEVEL_NOT_2",
                    }
                )
            continue
        if parent not in level_of:
            errors.append(
                {
                    "file": str(document.file.path),
                    "field": "parent_id",
                    "node_id": node_id,
                    "claim_id": None,
                    "condition": "STRUCTURE_PARENT_NOT_DECLARED_FIRST",
                }
            )
            continue
        if level != level_of[parent] + 1:
            errors.append(
                {
                    "file": str(document.file.path),
                    "field": "parent_id",
                    "node_id": node_id,
                    "claim_id": None,
                    "condition": "STRUCTURE_LEVEL_MISMATCH",
                }
            )
    return errors
