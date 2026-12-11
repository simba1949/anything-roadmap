#!/usr/bin/env python3
"""Validate the nine Skill documents for Agent Skills compliance and distribution completeness.

The validator understands three roots:

* ``--development``   the in-repository sources under ``skills/``; the tool root
                      (``scripts/``, ``shared/``, ``docs/specs/``) is ``skills/anything-roadmap``.
* ``--distribution``  a generated distribution source whose child directories are the
                      nine skills; the tool root is ``<dir>/anything-roadmap``.
* ``--installed``     an installed copy at ``<project>/.agents/skills``; the tool root is
                      ``<project>/.agents/skills/anything-roadmap``.

Every mode validates the front matter, the description, the referenced local resources and
the presence of the runtime assets that the skills need to actually run.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_SOURCE = REPO_ROOT / "skills"
sys.path.insert(0, str(SKILL_SOURCE / "anything-roadmap" / "shared" / "runtime"))

from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    add_error,
    add_warning,
    bind_input,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    sha256_file,
)

EXPECTED_SKILLS = (
    "anything-roadmap",
    "anything-roadmap-intake",
    "anything-roadmap-evidence-researcher",
    "anything-roadmap-evidence-verifier",
    "anything-roadmap-architect",
    "anything-roadmap-map-author",
    "anything-roadmap-map-reviewer",
    "anything-roadmap-web-builder",
    "anything-roadmap-web-validator",
)

DISTRIBUTION_MANIFEST = "skill-distribution.json"

# The distribution payload is an explicit inventory, not a count: every path that
# ships with the nine skills is listed here. Adding, renaming or removing a file
# requires editing this tuple, so the gate cannot be satisfied by swapping one
# file for another while keeping the total unchanged.
EXPECTED_DISTRIBUTION_PATHS = (
    "anything-roadmap/SKILL.md",
    "anything-roadmap-architect/SKILL.md",
    "anything-roadmap-evidence-researcher/SKILL.md",
    "anything-roadmap-evidence-verifier/SKILL.md",
    "anything-roadmap-intake/SKILL.md",
    "anything-roadmap-map-author/SKILL.md",
    "anything-roadmap-map-reviewer/SKILL.md",
    "anything-roadmap-web-builder/SKILL.md",
    "anything-roadmap-web-validator/SKILL.md",
    "anything-roadmap/docs/specs/00-system-overview.md",
    "anything-roadmap/docs/specs/01-workflow-and-state-machine.md",
    "anything-roadmap/docs/specs/02-quality-gates-and-scoring.md",
    "anything-roadmap/docs/specs/03-data-contracts-and-file-protocols.md",
    "anything-roadmap/docs/specs/04-research-evidence-and-claims.md",
    "anything-roadmap/docs/specs/05-learning-map-schema.md",
    "anything-roadmap/docs/specs/06-security-and-platform-adapters.md",
    "anything-roadmap/docs/specs/07-html-build-and-export.md",
    "anything-roadmap/docs/specs/08-testing-and-acceptance.md",
    "anything-roadmap/docs/specs/09-deep-sharded-review.md",
    "anything-roadmap/docs/specs/10-learning-map-page-design.md",
    "anything-roadmap/scripts/build_html.py",
    "anything-roadmap/scripts/check_gate.py",
    "anything-roadmap/scripts/check_navigation.mjs",
    "anything-roadmap/scripts/contract_validator.py",
    "anything-roadmap/scripts/coverage_guard.py",
    "anything-roadmap/scripts/init_project.py",
    "anything-roadmap/scripts/strict_json.py",
    "anything-roadmap/scripts/update_state.py",
    "anything-roadmap/scripts/validate_architecture.py",
    "anything-roadmap/scripts/validate_claims.py",
    "anything-roadmap/scripts/validate_map.py",
    "anything-roadmap/scripts/verify_export.py",
    "anything-roadmap/scripts/verify_render.py",
    "anything-roadmap/shared/contracts/workflow-transitions.json",
    "anything-roadmap/shared/runtime/roadmap_checks.py",
    "anything-roadmap/shared/runtime/roadmap_document.py",
    "anything-roadmap/shared/runtime/roadmap_html.py",
    "anything-roadmap/shared/runtime/roadmap_runtime.py",
    "anything-roadmap/shared/runtime/roadmap_reuse.py",
    "anything-roadmap/shared/schemas/claims-registry.schema.json",
    "anything-roadmap/shared/schemas/common.schema.json",
    "anything-roadmap/shared/schemas/deep-final-text-freeze.schema.json",
    "anything-roadmap/shared/schemas/deep-shard-plan.schema.json",
    "anything-roadmap/shared/schemas/development-state.schema.json",
    "anything-roadmap/shared/schemas/evidence-ledger.schema.json",
    "anything-roadmap/shared/schemas/learning-architecture.schema.json",
    "anything-roadmap/shared/schemas/learning-map.schema.json",
    "anything-roadmap/shared/schemas/manifest.schema.json",
    "anything-roadmap/shared/schemas/quality-policy.schema.json",
    "anything-roadmap/shared/schemas/requirements.schema.json",
    "anything-roadmap/shared/schemas/research-gap-register.schema.json",
    "anything-roadmap/shared/schemas/review-report.schema.json",
    "anything-roadmap/shared/schemas/review-request.schema.json",
    "anything-roadmap/shared/schemas/scope-disposition.schema.json",
    "anything-roadmap/shared/schemas/workflow-state.schema.json",
    "anything-roadmap/shared/templates/quality-policy.deep.json",
    "anything-roadmap/shared/templates/quality-policy.lite.json",
    "anything-roadmap/shared/templates/quality-policy.standard.json",
)

ENTRY_SCRIPTS = (
    "build_html.py",
    "check_gate.py",
    "check_navigation.mjs",
    "contract_validator.py",
    "init_project.py",
    "update_state.py",
    "validate_architecture.py",
    "validate_claims.py",
    "validate_map.py",
    "verify_export.py",
    "verify_render.py",
)

RUNTIME_MODULES = (
    "roadmap_checks.py",
    "roadmap_document.py",
    "roadmap_html.py",
    "roadmap_runtime.py",
    "roadmap_reuse.py",
)

SCHEMAS = (
    "claims-registry.schema.json",
    "common.schema.json",
    "deep-final-text-freeze.schema.json",
    "deep-shard-plan.schema.json",
    "development-state.schema.json",
    "evidence-ledger.schema.json",
    "learning-architecture.schema.json",
    "learning-map.schema.json",
    "manifest.schema.json",
    "quality-policy.schema.json",
    "requirements.schema.json",
    "research-gap-register.schema.json",
    "review-report.schema.json",
    "review-request.schema.json",
    "scope-disposition.schema.json",
    "workflow-state.schema.json",
)

CONTRACTS = ("workflow-transitions.json",)

TEMPLATES = (
    "quality-policy.deep.json",
    "quality-policy.lite.json",
    "quality-policy.standard.json",
)

SPECS = (
    "00-system-overview.md",
    "01-workflow-and-state-machine.md",
    "02-quality-gates-and-scoring.md",
    "03-data-contracts-and-file-protocols.md",
    "04-research-evidence-and-claims.md",
    "05-learning-map-schema.md",
    "06-security-and-platform-adapters.md",
    "07-html-build-and-export.md",
    "08-testing-and-acceptance.md",
    "09-deep-sharded-review.md",
    "10-learning-map-page-design.md",
)

ASSET_GROUPS = (
    ("scripts", ENTRY_SCRIPTS),
    ("shared/runtime", RUNTIME_MODULES),
    ("shared/schemas", SCHEMAS),
    ("shared/contracts", CONTRACTS),
    ("shared/templates", TEMPLATES),
    ("docs/specs", SPECS),
)

REQUIRED_FIELDS = ("name", "description")
OPTIONAL_FIELDS = ("license", "compatibility", "metadata", "allowed-tools")
ALLOWED_FIELDS = REQUIRED_FIELDS + OPTIONAL_FIELDS

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
CODE_SPAN = re.compile(r"`([^`\n]+)`")
# Only treat tokens with a file-like extension as references; dotted identifiers such as
# ``confirmation.kind`` or ``common.handoff`` are field paths, not files.
KNOWN_EXTENSIONS = {
    "cfg",
    "ini",
    "json",
    "lock",
    "md",
    "py",
    "sql",
    "toml",
    "txt",
    "yaml",
    "yml",
}
PATH_TOKEN = re.compile(
    r"^(?:\.{1,2}/)?(?:[A-Za-z0-9_.\-]+/)*[A-Za-z0-9_.\-]+\.[A-Za-z][A-Za-z0-9]{0,7}$"
)
YAML_KEY = re.compile(r"^([A-Za-z0-9_-]+):(.*)$")

ASSET_FALLBACKS = (
    (ENTRY_SCRIPTS, "scripts"),
    (RUNTIME_MODULES, "shared/runtime"),
    (SCHEMAS, "shared/schemas"),
    (CONTRACTS, "shared/contracts"),
    (TEMPLATES, "shared/templates"),
)

CYCLE_SEGMENTS = {
    "00-requirements",
    "01-research",
    "02-evidence",
    "03-architecture",
    "04-learning-map",
    "05-review",
    "06-web",
    "07-validation",
}

ARTIFACT_NAMES = {
    "acceptance.json",
    "claims-registry.json",
    "coverage-matrix.json",
    "current-binding.json",
    "deep-shard-plan.json",
    "degradation-confirmation.json",
    "evidence-ledger.json",
    "export-verification.json",
    "final-text.freeze.json",
    "learning-architecture.json",
    "learning-map.html",
    "learning-map.md",
    "learning-map.metadata.json",
    "manifest.json",
    "package.json",
    "pending-update.json",
    "quality-policy.json",
    "render-verification.json",
    "requirements.json",
    "research-gap-register.json",
    "review-report.json",
    "review-request.json",
    "scope-disposition.json",
    "workflow-state.json",
}

DEV_ONLY_REFERENCES = {"docs/DEVELOPMENT-STATE.json"}

RESOURCE_PREFIXES = ("scripts/", "shared/", "docs/specs/")

MAX_NAME_LENGTH = 64
MAX_DESCRIPTION_LENGTH = 1024
MAX_COMPATIBILITY_LENGTH = 500


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_front_matter(text: str) -> Tuple[Dict[str, Any], List[Tuple[str, str]]]:
    """Parse the small YAML subset used by the skills; return fields and problems."""

    lines = text.splitlines()
    problems: List[Tuple[str, str]] = []
    fields: Dict[str, Any] = {}

    if not lines or lines[0].strip() != "---":
        problems.append(
            ("SKILL_FRONT_MATTER_MISSING: the file must start with a --- delimiter", "")
        )
        return fields, problems

    closing = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            closing = index
            break
    if closing is None:
        problems.append(("SKILL_FRONT_MATTER_UNCLOSED: no closing --- delimiter", ""))
        return fields, problems

    current_key: Optional[str] = None
    for raw in lines[1:closing]:
        if not raw.strip():
            continue
        if raw.startswith((" ", "\t")):
            if current_key is None:
                problems.append(
                    ("SKILL_FRONT_MATTER_INVALID: indented value without a key", "")
                )
                continue
            if current_key == "metadata":
                pair = raw.strip().split(":", 1)
                if len(pair) != 2:
                    problems.append(
                        ("SKILL_METADATA_INVALID: metadata entries must be key: value", "metadata")
                    )
                    continue
                container = fields.setdefault("metadata", {})
                if isinstance(container, dict):
                    container[pair[0].strip()] = _unquote(pair[1])
                continue
            problems.append(
                (
                    "SKILL_FRONT_MATTER_INVALID: field %s must be a single-line value"
                    % current_key,
                    current_key,
                )
            )
            continue
        match = YAML_KEY.match(raw)
        if not match:
            problems.append(
                ("SKILL_FRONT_MATTER_INVALID: cannot parse line %r" % raw, "")
            )
            continue
        key, value = match.group(1), match.group(2)
        if key in fields:
            problems.append(
                ("SKILL_FRONT_MATTER_DUPLICATE_FIELD: %s is declared twice" % key, key)
            )
            continue
        if key not in ALLOWED_FIELDS:
            problems.append(
                (
                    "SKILL_FRONT_MATTER_UNKNOWN_FIELD: %s is not an Agent Skills field" % key,
                    key,
                )
            )
            continue
        current_key = key
        if value.strip():
            fields[key] = _unquote(value)
        else:
            fields[key] = "" if key != "metadata" else {}
    return fields, problems


def validate_front_matter(
    fields: Dict[str, Any], directory_name: str
) -> List[Tuple[str, str]]:
    problems: List[Tuple[str, str]] = []

    for required in REQUIRED_FIELDS:
        if required not in fields:
            problems.append(
                ("SKILL_FIELD_MISSING: required field %s is missing" % required, required)
            )
        elif isinstance(fields[required], str) and not fields[required].strip():
            problems.append(
                ("SKILL_FIELD_EMPTY: required field %s is empty" % required, required)
            )

    name = fields.get("name")
    if isinstance(name, str) and name.strip():
        if not NAME_RE.match(name):
            problems.append(
                (
                    "SKILL_NAME_INVALID: name must use lowercase letters, digits and single "
                    "hyphens",
                    "name",
                )
            )
        if len(name) > MAX_NAME_LENGTH:
            problems.append(
                (
                    "SKILL_NAME_TOO_LONG: name exceeds %d characters" % MAX_NAME_LENGTH,
                    "name",
                )
            )
        if name != directory_name:
            problems.append(
                (
                    "SKILL_NAME_DIRECTORY_MISMATCH: name %r does not match directory %r"
                    % (name, directory_name),
                    "name",
                )
            )

    description = fields.get("description")
    if isinstance(description, str) and len(description) > MAX_DESCRIPTION_LENGTH:
        problems.append(
            (
                "SKILL_DESCRIPTION_TOO_LONG: description exceeds %d characters"
                % MAX_DESCRIPTION_LENGTH,
                "description",
            )
        )

    compatibility = fields.get("compatibility")
    if compatibility is not None:
        if not isinstance(compatibility, str) or not compatibility.strip():
            problems.append(
                (
                    "SKILL_COMPATIBILITY_INVALID: compatibility must be a non-empty string",
                    "compatibility",
                )
            )
        elif len(compatibility) > MAX_COMPATIBILITY_LENGTH:
            problems.append(
                (
                    "SKILL_COMPATIBILITY_TOO_LONG: compatibility exceeds %d characters"
                    % MAX_COMPATIBILITY_LENGTH,
                    "compatibility",
                )
            )

    license_value = fields.get("license")
    if license_value is not None and (
        not isinstance(license_value, str) or not license_value.strip()
    ):
        problems.append(
            ("SKILL_LICENSE_INVALID: license must be a non-empty string", "license")
        )

    metadata = fields.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        problems.append(
            ("SKILL_METADATA_INVALID: metadata must be a string mapping", "metadata")
        )

    allowed_tools = fields.get("allowed-tools")
    if allowed_tools is not None and (
        not isinstance(allowed_tools, str) or not allowed_tools.strip()
    ):
        problems.append(
            (
                "SKILL_ALLOWED_TOOLS_INVALID: allowed-tools must be a space-separated string",
                "allowed-tools",
            )
        )

    return problems


def iter_references(body: str) -> Iterable[str]:
    """Yield path-like tokens found inside inline code spans."""

    for span in CODE_SPAN.findall(body):
        for token in re.split(r"\s+", span):
            token = token.strip("()[],;:'\"")
            if not token or not PATH_TOKEN.match(token):
                continue
            if token.rsplit(".", 1)[-1].lower() not in KNOWN_EXTENSIONS:
                continue
            yield token


def classify_references(
    result: Dict[str, Any],
    body: str,
    tool_root: Optional[Path],
    skill_name: str,
) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for token in sorted(set(iter_references(body))):
        if token in DEV_ONLY_REFERENCES:
            counts["dev_only"] = counts.get("dev_only", 0) + 1
            continue
        first = token.split("/", 1)[0]
        if token.startswith(RESOURCE_PREFIXES):
            counts["resource"] = counts.get("resource", 0) + 1
            if tool_root is None:
                add_error(
                    result,
                    "SKILL_RESOURCE_UNRESOLVED: %s needs a tool root to resolve" % token,
                    file="%s/SKILL.md" % skill_name,
                )
            elif not (tool_root / token).is_file():
                add_error(
                    result,
                    "SKILL_RESOURCE_MISSING: %s is not present under the tool root" % token,
                    file="%s/SKILL.md" % skill_name,
                )
            continue
        asset_directory = next(
            (directory for names, directory in ASSET_FALLBACKS if token in names), None
        )
        if asset_directory is not None:
            counts["resource"] = counts.get("resource", 0) + 1
            relative = "%s/%s" % (asset_directory, token)
            if tool_root is None:
                add_error(
                    result,
                    "SKILL_RESOURCE_UNRESOLVED: %s needs a tool root to resolve" % relative,
                    file="%s/SKILL.md" % skill_name,
                )
            elif not (tool_root / relative).is_file():
                add_error(
                    result,
                    "SKILL_RESOURCE_MISSING: %s is not present under the tool root" % relative,
                    file="%s/SKILL.md" % skill_name,
                )
            continue
        if first in CYCLE_SEGMENTS:
            counts["cycle"] = counts.get("cycle", 0) + 1
            continue
        if token in ARTIFACT_NAMES:
            counts["artifact"] = counts.get("artifact", 0) + 1
            continue
        add_error(
            result,
            "SKILL_REFERENCE_UNKNOWN: %s is not a cycle artifact, a distribution asset or a "
            "documented development-only file" % token,
            file="%s/SKILL.md" % skill_name,
        )
    return counts


REPORT_ROOT_LABELS = {
    "development": "skills source tree",
    "distribution": "candidate package",
    "installed": "installed skills tree",
}


def _is_at_or_below(path: Path, root: Path) -> bool:
    """Return True when ``path`` is ``root`` or a descendant, by path segments.

    ``commonpath`` compares complete segments (so ``skills-other`` is not a
    child of ``skills``) and is case-insensitive on Windows, where the
    filesystem is.
    """

    try:
        common = os.path.commonpath([str(path), str(root)])
    except ValueError:  # different drives on Windows
        return False
    return os.path.normcase(common) == os.path.normcase(str(root))


def _report_path_inside(
    output: Path,
    root: Path,
    *,
    lexical_root: Optional[Path] = None,
    extra_lexical_roots: Iterable[Path] = (),
) -> bool:
    """Return True when writing ``output`` would touch the tree under validation.

    Four views are checked because the report writer creates a temporary file
    in the destination directory and then atomically replaces the destination
    entry, and because the caller may name the validated root through a symlink
    alias:

    * the resolved path catches links whose target lands inside the resolved
      tree;
    * the lexical path (``os.path.abspath``, links not followed) against the
      caller's lexical root catches paths inside an aliased root (including
      in-tree directory symlinks pointing outside);
    * the lexical path against the resolved root catches unaliased lexical
      paths (including in-tree symlinks pointing outside) even when the root
      was supplied through an alias;
    * the directory-entry path resolves the parent (so aliases and parent
      links are followed) but keeps the final name, which is exactly the entry
      ``os.replace`` swaps: it catches an aliased path whose directory entry
      is physically inside the tree even though both other views point
      outside.
    """

    resolved_root = root.resolve()
    if _is_at_or_below(output.resolve(), resolved_root):
        return True
    lexical_output = Path(os.path.abspath(output))
    candidate_roots = [resolved_root, Path(os.path.abspath(root))]
    if lexical_root is not None:
        candidate_roots.append(Path(os.path.abspath(lexical_root)))
    for extra in extra_lexical_roots:
        candidate_roots.append(Path(os.path.abspath(extra)))
    entry = Path(os.path.realpath(output.parent)) / output.name
    for candidate_root in candidate_roots:
        if _is_at_or_below(lexical_output, candidate_root):
            return True
        if _is_at_or_below(entry, candidate_root):
            return True
    return False


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
    except OSError:
        return True
    if os.name == "nt":
        attributes = getattr(info, "st_file_attributes", 0)
        return bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    return path.is_symlink()


def check_assets(result: Dict[str, Any], tool_root: Path) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for directory, expected in ASSET_GROUPS:
        folder = tool_root / directory
        counts[directory] = 0
        if not folder.is_dir():
            add_error(
                result,
                "SKILL_DIST_ASSET_DIRECTORY_MISSING: %s is missing under the tool root"
                % directory,
                file=tool_root.name,
            )
            continue
        for name in expected:
            if (folder / name).is_file():
                counts[directory] += 1
            else:
                add_error(
                    result,
                    "SKILL_DIST_ASSET_MISSING: %s/%s is missing" % (directory, name),
                    file=tool_root.name,
                )
    return counts


def _load_distribution_records(
    result: Dict[str, Any], root: Path
) -> Optional[Dict[str, Dict[str, Any]]]:
    """Read the generated manifest and return its per-file records by path.

    ``None`` means the manifest could not be used; the specific error is added
    to the result. A manifest is part of the evidence a distributor publishes,
    so it must exist, parse as JSON and carry a ``files`` list.
    """

    manifest_path = root / DISTRIBUTION_MANIFEST
    if not manifest_path.is_file():
        add_error(
            result,
            "SKILL_DIST_RECORD_MANIFEST_MISSING: %s is missing beside the payload"
            % DISTRIBUTION_MANIFEST,
            file="distribution",
        )
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        add_error(
            result,
            "SKILL_DIST_RECORD_MANIFEST_INVALID: %s is not readable JSON (%s)"
            % (DISTRIBUTION_MANIFEST, error),
            file="distribution",
        )
        return None
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, list):
        add_error(
            result,
            "SKILL_DIST_RECORD_MANIFEST_INVALID: %s must contain a files list"
            % DISTRIBUTION_MANIFEST,
            file="distribution",
        )
        return None
    records: Dict[str, Dict[str, Any]] = {}
    for entry in files:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("path"), str)
            or not entry["path"]
        ):
            add_error(
                result,
                "SKILL_DIST_RECORD_ENTRY_INVALID: every manifest file needs a non-empty path",
                file="distribution",
            )
            continue
        relative = entry["path"]
        if relative in records:
            add_error(
                result,
                "SKILL_DIST_RECORD_DUPLICATE: %s is recorded more than once" % relative,
                file="distribution",
            )
            continue
        records[relative] = entry
    return records


def check_distribution_paths(
    result: Dict[str, Any], root: Path, require_manifest: bool = True
) -> Dict[str, Any]:
    """Require the distribution payload and its generated manifest to agree.

    The generated ``skill-distribution.json`` manifest lives beside the payload
    and is not part of it. Two independent identities are checked:

    * the files on disk must equal ``EXPECTED_DISTRIBUTION_PATHS`` exactly, so a
      same-count swap fails;
    * when ``require_manifest`` is true, the manifest's ``files`` records must
      name exactly the same set and repeat each file's bytes and sha256, so a
      manifest that lies about a path, a size or a digest also fails.

    ``require_manifest`` is false only for the builder's internal probe, which
    runs before the manifest is written; the command-line ``--distribution``
    gate always requires it.
    """

    expected = set(EXPECTED_DISTRIBUTION_PATHS)
    actual = set()
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        if relative == DISTRIBUTION_MANIFEST:
            continue
        actual.add(relative)
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    for relative in missing:
        add_error(
            result,
            "SKILL_DIST_MANIFEST_MISSING: %s is missing from the explicit distribution manifest"
            % relative,
            file="distribution",
        )
    for relative in unexpected:
        add_error(
            result,
            "SKILL_DIST_MANIFEST_UNEXPECTED: %s is not in the explicit distribution manifest"
            % relative,
            file="distribution",
        )

    record_expected = len(expected) if require_manifest else 0
    record_missing: List[str] = []
    record_unexpected: List[str] = []
    record_mismatch: List[str] = []
    if require_manifest:
        records = _load_distribution_records(result, root)
        if records is None:
            # No usable record set: every expected path is unrecorded. The
            # manifest-specific error above already explains why.
            record_missing = sorted(expected)
        else:
            recorded = set(records)
            record_missing = sorted(expected - recorded)
            record_unexpected = sorted(recorded - expected)
            for relative in record_missing:
                add_error(
                    result,
                    "SKILL_DIST_RECORD_MISSING: %s is not recorded in the generated manifest"
                    % relative,
                    file="distribution",
                )
            for relative in record_unexpected:
                add_error(
                    result,
                    "SKILL_DIST_RECORD_UNEXPECTED: %s is recorded in the generated manifest but "
                    "is not a shipped path" % relative,
                    file="distribution",
                )
            for relative in sorted(expected & recorded):
                entry = records[relative]
                target = root / relative
                if not target.is_file():
                    record_mismatch.append(relative)
                    add_error(
                        result,
                        "SKILL_DIST_RECORD_MISMATCH: %s is recorded but missing on disk"
                        % relative,
                        file="distribution",
                    )
                    continue
                size = target.stat().st_size
                digest = sha256_file(target)
                problems = []
                if entry.get("bytes") != size:
                    problems.append("bytes %r != %d" % (entry.get("bytes"), size))
                if entry.get("sha256") != digest:
                    problems.append("sha256 %r != %s" % (entry.get("sha256"), digest))
                if problems:
                    record_mismatch.append(relative)
                    add_error(
                        result,
                        "SKILL_DIST_RECORD_MISMATCH: %s (%s)"
                        % (relative, "; ".join(problems)),
                        file="distribution",
                    )

    return {
        "expected": len(expected),
        "actual": len(actual),
        "missing": missing,
        "unexpected": unexpected,
        "record_expected": record_expected,
        "record_missing": record_missing,
        "record_unexpected": record_unexpected,
        "record_mismatch": record_mismatch,
    }


def validate_skill(
    result: Dict[str, Any],
    directory: Path,
    tool_root: Optional[Path],
    forbid_paths: List[str],
) -> Dict[str, Any]:
    skill_name = directory.name
    label = "%s/SKILL.md" % skill_name
    summary: Dict[str, Any] = {"name": skill_name, "valid": True}
    skill_file = directory / "SKILL.md"
    if not skill_file.is_file():
        add_error(result, "SKILL_FILE_MISSING: SKILL.md is missing", file=label)
        summary["valid"] = False
        return summary

    raw = skill_file.read_bytes()
    summary["sha256"] = sha256_file(skill_file)
    summary["bytes"] = len(raw)
    if raw.startswith(b"\xef\xbb\xbf"):
        add_error(
            result,
            "SKILL_UTF8_BOM_PRESENT: SKILL.md must be UTF-8 without a BOM",
            file=label,
        )
    try:
        text = raw.decode("utf-8")
        summary["utf8"] = True
    except UnicodeDecodeError as error:
        summary["utf8"] = False
        add_error(
            result,
            "SKILL_UTF8_INVALID: SKILL.md is not valid UTF-8 (%s)" % error,
            file=label,
        )
        text = raw.decode("utf-8", "replace")

    for needle in forbid_paths:
        if needle and needle in text:
            add_error(
                result,
                "SKILL_FORBIDDEN_PATH_REFERENCE: SKILL.md refers to %r" % needle,
                file=label,
            )

    fields, front_problems = parse_front_matter(text)
    for condition, field in front_problems + validate_front_matter(fields, skill_name):
        add_error(result, condition, file=label, field=field or None)
    summary["front_matter_fields"] = sorted(fields)

    body = text.split("\n---", 2)[-1] if text.startswith("---") else text
    summary["references"] = classify_references(result, body, tool_root, skill_name)
    summary["valid"] = summary.get("valid", True) and not any(
        error.get("file") == label for error in result["errors"]
    )
    return summary


def _skill_directories(result: Dict[str, Any], root: Path) -> List[Path]:
    if not root.is_dir():
        add_error(
            result,
            "SKILL_DIST_ROOT_MISSING: %s is not a directory" % root,
            file="root",
        )
        return []
    if (root / "SKILL.md").is_file():
        add_error(
            result,
            "SKILL_DIST_ROOT_SKILL_FILE: the distribution source must not contain a root "
            "SKILL.md, otherwise the installer treats the whole source as one skill",
            file="root",
        )
    directories = [
        entry
        for entry in sorted(root.iterdir(), key=lambda item: item.name)
        if entry.is_dir() and (entry / "SKILL.md").is_file()
    ]
    names = [entry.name for entry in directories]
    for expected in EXPECTED_SKILLS:
        if expected not in names:
            add_error(
                result,
                "SKILL_DIST_EXPECTED_SKILL_MISSING: %s is not part of the distribution"
                % expected,
                file="root",
            )
    for name in names:
        if name not in EXPECTED_SKILLS:
            add_error(
                result,
                "SKILL_DIST_UNEXPECTED_SKILL: %s is not one of the nine skills" % name,
                file="root",
            )
    return directories


def run_validation(
    result: Dict[str, Any],
    *,
    mode: str,
    root: Path,
    tool_root: Optional[Path],
    forbid_paths: List[str],
    require_manifest: bool = False,
) -> None:
    skills = [
        validate_skill(result, directory, tool_root, forbid_paths)
        for directory in _skill_directories(result, root)
    ]
    result["data"].update(
        {
            "mode": mode,
            "root": str(root),
            "skill_count": len(skills),
            "skills": skills,
        }
    )
    if tool_root is not None:
        result["data"]["tool_root"] = str(tool_root)
        result["data"]["assets"] = check_assets(result, tool_root)

    if mode == "distribution" and root.is_dir():
        result["data"]["distribution_manifest"] = check_distribution_paths(
            result, root, require_manifest=require_manifest
        )

    if mode == "installed" and root.is_dir():
        links = sorted(str(path) for path in root.rglob("*") if _is_link(path))
        caches = sorted(str(path) for path in root.rglob("__pycache__") if path.is_dir())
        result["data"]["link_count"] = len(links)
        result["data"]["cache_count"] = len(caches)
        result["data"]["links"] = links[:10]
        if links:
            add_error(
                result,
                "SKILL_DIST_LINK_FOUND: the installed copy contains links or reparse points "
                "instead of copied files (%d)" % len(links),
                file=".agents/skills",
            )
        if caches:
            add_error(
                result,
                "SKILL_DIST_CACHE_FOUND: the installed copy contains Python caches (%d)"
                % len(caches),
                file=".agents/skills",
            )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--development", action="store_true", help="validate skills/")
    modes.add_argument("--distribution", help="candidate distribution source directory")
    modes.add_argument("--installed", help="project directory containing .agents/skills")
    parser.add_argument(
        "--forbid-path",
        action="append",
        default=[],
        help="substring that must not appear in any SKILL.md (repeatable)",
    )
    parser.add_argument("--output", help="write the result JSON to this path")
    args = parser.parse_args(argv)

    result = new_result("SKILL_DIST_INVALID")
    output = Path(args.output) if args.output else None
    try:
        extra_lexical_roots: List[Path] = []
        if args.development:
            mode = "development"
            root = SKILL_SOURCE
            lexical_root = Path(os.path.abspath(SKILL_SOURCE))
            caller_script = Path(os.path.abspath(__file__))
            if caller_script.parent.name == "scripts":
                caller_skills = caller_script.parents[1] / "skills"
                if (
                    os.path.normcase(os.path.abspath(caller_skills))
                    != os.path.normcase(str(lexical_root))
                    and caller_skills.resolve() == root.resolve()
                ):
                    extra_lexical_roots.append(caller_skills)
            tool_root: Optional[Path] = root / "anything-roadmap"
            legacy = REPO_ROOT / ".agents" / "skills"
            if legacy.exists():
                add_error(
                    result,
                    "SKILL_DIST_LEGACY_SOURCE_PRESENT: %s must not exist; skills/ is the "
                    "only install source" % legacy,
                    file=".agents/skills",
                )
        elif args.distribution:
            mode = "distribution"
            caller_root = Path(args.distribution)
            lexical_root = Path(os.path.abspath(caller_root))
            root = caller_root.resolve()
            tool_root = root / "anything-roadmap"
        else:
            mode = "installed"
            caller_project = Path(args.installed)
            lexical_root = Path(os.path.abspath(caller_project)) / ".agents" / "skills"
            root = caller_project.resolve() / ".agents" / "skills"
            tool_root = root / "anything-roadmap"
        if tool_root is not None and tool_root.is_dir():
            bind_input(result, "tool_root", tool_root / "SKILL.md")
        if output is not None and _report_path_inside(
            output,
            root,
            lexical_root=lexical_root,
            extra_lexical_roots=extra_lexical_roots,
        ):
            # Writing the report into the tree under validation would overwrite
            # a payload or the distribution manifest after it passed. All three
            # modes share that hazard, so one guard covers them: it rejects the
            # path when its resolved view, its lexical view against either the
            # caller's lexical root or the resolved root, or its parent-resolved
            # directory entry lives in the tree.
            add_error(
                result,
                "SKILL_DIST_OUTPUT_INSIDE_PACKAGE: report path %s (resolved %s) is at "
                "or inside the %s %s; write the report outside it"
                % (
                    output,
                    output.resolve(),
                    REPORT_ROOT_LABELS[mode],
                    root.resolve(),
                ),
                file="output",
            )
            # finish(output=None) keeps stdout as the only sink: the rejected
            # path must not receive a single byte.
            return finish(result, output=None)
        run_validation(
            result,
            mode=mode,
            root=root,
            tool_root=tool_root,
            forbid_paths=list(args.forbid_path or []),
            require_manifest=(mode == "distribution"),
        )
        if result["errors"]:
            add_warning(
                result,
                "SKILL_DIST_VALIDATION_FAILED: at least one skill or asset did not pass; see "
                "errors for the exact conditions",
            )
            return finish(result, output=output)
        result["code"] = "SKILL_DIST_VALID"
        add_warning(
            result,
            "Static validation only: it proves file presence and front matter compliance, not "
            "that a host session loads or runs the skills.",
        )
        return finish(result, output=output)
    except RoadmapError as error:
        return fail_fast(error)
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=output)


if __name__ == "__main__":
    sys.exit(main())
