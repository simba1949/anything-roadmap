"""Cross-file consistency checks for the anything-roadmap MVP (C01-C17).

These functions implement the invariants that checkpoint B approved.  Each
entry script calls only the subset it is responsible for; ``check_gate``
calls them together.  Condition strings keep the approved ``Cxx_`` prefix so
operators can map an error back to docs/specs/03.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping, Sequence

from roadmap_document import MapDocument, build_projection, parse_learning_map, structure_order_errors
from roadmap_runtime import (
    ACCEPTANCE_PENDING_FILE,
    APPROVED_DIMENSION_BLOCK,
    BINDING_JOURNAL_FILE,
    BLOCK_DIMENSIONS,
    CURRENT_BINDING_FILE,
    DEEP_PROFILE,
    DIMENSION_WEIGHTS,
    DeepContractError,
    EXACT_RATIONAL_COMPARISON,
    GLOBAL_CHECKS,
    GLOBAL_WEIGHT,
    HALF_UP_DISPLAY,
    INCOMPLETE_POLICY,
    InputError,
    LOCAL_WEIGHT,
    RELEASE_THRESHOLD,
    REVIEW_PROFILE_BY_TIER,
    RISK_MAX,
    RISK_MIN,
    ROOT_PENDING_FILE,
    SCOPE_DENOMINATOR,
    SchemaStore,
    TextFile,
    Transitions,
    WEIGHTS_VERSION,
    add_error,
    add_warning,
    canonical_json_bytes,
    display_value,
    ensure_no_redirect,
    fraction,
    is_safe_relpath,
    is_sha256,
    load_deep_commit_chain,
    load_json_exact,
    load_release_index,
    loads_exact,
    mean,
    median,
    normalize_text,
    passes_release_threshold,
    ratio_fraction,
    ratio_payload,
    read_current_binding,
    read_json_strict,
    read_text_file,
    requirements_payload_sha256,
    sha256_bytes,
    sha256_file,
)

CYCLE_FILES = {
    "requirements": "00-requirements/requirements.json",
    "research": "01-research",
    "evidence": "02-evidence/evidence-ledger.json",
    "claims": "02-evidence/claims-registry.json",
    "gaps": "02-evidence/research-gap-register.json",
    "architecture": "03-architecture/learning-architecture.json",
    "scope": "03-architecture/scope-disposition.json",
    "map": "04-learning-map/learning-map.md",
    "review": "05-review",
    "html": "06-web/learning-map.html",
    "sidecar": "06-web/learning-map.metadata.json",
    "validation": "07-validation",
    "manifest": "manifest.json",
    "workflow": "workflow-state.json",
    "policy": "quality-policy.json",
}

SCHEMA_FOR = {
    "requirements": "requirements",
    "evidence": "evidence-ledger",
    "claims": "claims-registry",
    "gaps": "research-gap-register",
    "architecture": "learning-architecture",
    "scope": "scope-disposition",
    "manifest": "manifest",
    "workflow": "workflow-state",
    "policy": "quality-policy",
    "sidecar": "learning-map",
}

# The page handed to the learner is the formal deliverable of the release
# version: ``<case name>系统化学习图谱.html`` at the release-version root (the
# cycle directory, next to 06-web/).  The confirmed case name comes from the
# frozen requirements title.  Older layouts (project-root learning-map.html,
# or 06-web/learning-map.html) remain readable through resolve_html_path().
DELIVERABLE_SUFFIX = "系统化学习图谱.html"
CASE_NAME_SEPARATORS = ("（", "(", "：", ":", " - ", "—", "｜", "|")

REVIEW_FORBIDDEN = re.compile(r"author-process|previous-score|peer-report|review-report|acceptance\.json", re.I)
# The skill directory carries the runtime assets; the operator workspace is resolved
# from the current working directory so references such as docs/audits/... keep working.
SKILL_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = SKILL_ROOT  # legacy alias
MODE_CHECKED = ("claims", "evidence", "requirements")
BLOCKING_SEVERITIES = {"P0", "P1"}
GUARD_TO_GATE = {
    "G1_PASS": "G1",
    "G1_CONFIRMED_FOR_NEW_REQUEST": "G1",
    "G2-R1_PASS": "G2-R1",
    "G2_PASS": "G2",
    "G3_PASS": "G3",
    "CURRENT_G3_AND_USER_NOTIFIED": "G3",
    "G4_PASS_NO_DEGRADATION": "G4",
    "G4_PASS_AND_EXPLICIT_RELEASE_DEGRADATION_CONFIRMATION": "G4",
    "ARCHITECTURE_BASELINE_APPROVED": "ARCHITECTURE_BASELINE_APPROVED",
}


RESUME_STATES = ("PAUSED", "BLOCKED")
INVALID_RESUME_TARGETS = {None, "PAUSED", "BLOCKED", "COMPLETED", "COMPLETED_WITH_DEGRADATION", "CANCELLED"}
FEATURES = ("H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08", "H09", "H10", "H11")
BROWSER_FEATURES = ("H06", "H07", "H10")
REQUIRED_VIEWPORTS = ("1440x900", "1024x768", "390x844")
DEGRADATION_CATEGORY = {"BROWSER_NOT_EXECUTED": set(BROWSER_FEATURES), "DEPENDENCY_GRAPH_TEXT_ONLY": {"H09"}}
DEGRADATION_FILE = "degradation-confirmation.json"
STANDARD_ADJUDICATION_FILE = "05-review/standard-adjudication.json"
CALIBRATION_RESULT_FILE = "05-review/calibration/calibration-result.json"
CALIBRATION_DENOMINATOR = "all_defect_samples"
#: Frozen calibration thresholds from the confirmed calibration protocol.  A
#: Standard policy may not weaken them; the referenced result is recomputed
#: from its bundled verdicts and truth map before G3 trusts it.
CALIBRATION_THRESHOLDS = {
    "defect_recall_min": 0.80,
    "dimension_agreement_min": 0.70,
    "clean_false_positive_rate_max": 0.20,
    "clean_p0_false_positives_max": 0,
}
STANDARD_EXCLUDED_CATEGORIES = ("AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS")
#: Values put on the card for checkpoint B and confirmed by the user.  A
#: Standard policy may only move away from them through an approved
#: ``deviation_record`` entry, otherwise G1 must refuse the input (P4-1).
STANDARD_CALIBRATION_BASELINE = {
    "calibration_required_by_tier.Standard": True,
    "calibration_min_defect_samples.Standard": 30,
    "calibration_min_clean_samples.Standard": 30,
}


def guard_gate_key(guard: str) -> str:
    return GUARD_TO_GATE.get(guard, guard)


def _as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value) -> list:
    return value if isinstance(value, list) else []


def document(cycle: "Cycle", name: str) -> dict:
    """Return a loaded cycle document as a dict, tolerating malformed JSON shapes."""
    value = cycle.json.get(name)
    return value if isinstance(value, dict) else {}


def records(cycle: "Cycle", name: str, key: str) -> list[dict]:
    """Return a list-of-objects field from a cycle document, skipping non-objects."""
    return [item for item in _as_list(document(cycle, name).get(key)) if isinstance(item, dict)]


def _structure_error(result: dict, label: str, field: str, expected: str) -> None:
    """Report a malformed JSON shape instead of raising AttributeError/TypeError."""
    add_error(
        result,
        "INPUT_STRUCTURE_INVALID: %s must be %s" % (label, expected),
        file=label,
        field=field or None,
    )


def _is_number(value) -> bool:
    """True for JSON numbers, never for booleans."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _ident(value) -> str:
    """Return a hashable identifier for a JSON value (ids are strings by contract)."""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return str(value)


def _idset(value) -> set[str]:
    """Coerce a string array to a set without raising on malformed shapes."""
    return {_ident(item) for item in _as_list(value)}


def _matches_baseline(actual, expected) -> bool:
    """Compare a policy value with its G1 baseline without bool/int coercion."""
    if isinstance(expected, bool):
        return isinstance(actual, bool) and actual is expected
    if isinstance(expected, int):
        return isinstance(actual, int) and not isinstance(actual, bool) and actual == expected
    return actual == expected


def _policy_value(policy: dict, path: str):
    section, _, tier_key = path.partition(".")
    return _as_dict(policy.get(section)).get(tier_key)


def calibration_deviation_errors(requirements: dict, policy: dict) -> list[tuple[str, str]]:
    """Return ``(condition, field)`` for unapproved Standard calibration changes.

    The checkpoint-B card fixes calibration for Standard (required, at least 30
    defect samples and 30 clean samples).  P4-1 allows a project to move those
    values, but only through a ``deviation_record`` entry whose own
    confirmation was accepted, and only when the G1 confirmation of the
    requirements payload is accepted as well.  Without both, G1 and the
    policy check must refuse the input instead of silently lowering the bar.
    """
    if not isinstance(policy, dict) or policy.get("scope_tier") != "Standard":
        return []
    requirements = requirements if isinstance(requirements, dict) else {}
    import_mode = requirements.get("execution_mode")
    g1 = _as_dict(requirements.get("confirmation"))
    g1_accepted = g1.get("decision") == "ACCEPTED"
    if import_mode == "PRODUCTION":
        g1_accepted = g1_accepted and g1.get("kind") == "USER"
    approved: set[str] = set()
    for entry in _as_list(policy.get("deviation_record")):
        if not isinstance(entry, dict):
            continue
        confirmation = _as_dict(entry.get("confirmation"))
        if confirmation.get("decision") != "ACCEPTED":
            continue
        if import_mode == "PRODUCTION" and confirmation.get("kind") != "USER":
            continue
        for condition in _as_list(entry.get("affected_conditions")):
            approved.add(normalize_text(str(condition)))
    problems: list[tuple[str, str]] = []
    for path, expected in STANDARD_CALIBRATION_BASELINE.items():
        actual = _policy_value(policy, path)
        if _matches_baseline(actual, expected):
            continue
        if g1_accepted and normalize_text(path) in approved:
            continue
        rendered = "true" if expected is True else str(expected)
        problems.append(
            (
                "C03_CALIBRATION_DEVIATION_UNCONFIRMED: %s must be %s for Standard "
                "without an accepted G1 deviation_record covering it" % (path, rendered),
                path,
            )
        )
    return problems


@dataclass
class Cycle:
    path: Path
    json: dict[str, Any] = field(default_factory=dict)
    text: dict[str, TextFile] = field(default_factory=dict)
    missing: dict[str, str] = field(default_factory=dict)
    map: MapDocument | None = None
    reviews: list[str] = field(default_factory=list)

    def file(self, name: str) -> Path:
        return self.path / CYCLE_FILES[name]

    def label(self, name: str) -> str:
        return CYCLE_FILES[name]

    def review_dir(self, request_id: str) -> Path:
        return self.path / CYCLE_FILES["review"] / request_id


def load_cycle(cycle_dir: Path) -> Cycle:
    cycle_dir = Path(cycle_dir).resolve()
    if not cycle_dir.is_dir():
        raise InputError("release cycle directory not found: %s" % cycle_dir)
    cycle = Cycle(path=cycle_dir)
    for name, relative in CYCLE_FILES.items():
        if name == "research":
            continue
        path = cycle_dir / relative
        if not path.is_file():
            cycle.missing[name] = relative
            continue
        if path.suffix == ".json":
            value, document = read_json_strict(path)
            cycle.json[name] = value
            cycle.text[name] = document
        elif path.suffix == ".md":
            cycle.text[name] = read_text_file(path)
    map_path = cycle_dir / CYCLE_FILES["map"]
    if map_path.is_file():
        cycle.map = parse_learning_map(map_path)
    review_root = cycle_dir / CYCLE_FILES["review"]
    if review_root.is_dir():
        cycle.reviews = sorted(
            entry.name for entry in review_root.iterdir() if (entry / "review-request.json").is_file()
        )
    return cycle


def require_file(result: dict, cycle: Cycle, *names: str) -> bool:
    ok = True
    for name in names:
        if name in cycle.missing:
            add_error(result, "FILE_MISSING: %s" % cycle.missing[name], file=cycle.missing[name])
            ok = False
    return ok


def validate_schemas(result: dict, cycle: Cycle, store: SchemaStore, *names: str) -> None:
    for name in names:
        if name not in cycle.json:
            continue
        schema_name = SCHEMA_FOR.get(name, name)
        for message in store.errors(schema_name, cycle.json[name]):
            add_error(result, "SCHEMA: %s" % message, file=cycle.label(name), field=schema_name)


# --------------------------------------------------------------------------
# C01 / C03: requirement confirmation and policy values
# --------------------------------------------------------------------------


def check_requirements(result: dict, cycle: Cycle) -> None:
    requirements = cycle.json.get("requirements")
    if not isinstance(requirements, dict):
        return
    label = cycle.label("requirements")
    confirmation = _as_dict(requirements.get("confirmation"))
    if confirmation.get("decision") != "ACCEPTED":
        add_error(result, "C01_CONFIRMATION_NOT_ACCEPTED", file=label, field="confirmation.decision")
    expected = requirements_payload_sha256(requirements)
    bound = _as_dict(confirmation.get("input_hashes")).get("requirements_payload_sha256")
    if bound != expected:
        add_error(
            result,
            "C01_CONFIRMATION_DOES_NOT_BIND_PAYLOAD",
            file=label,
            field="confirmation.input_hashes.requirements_payload_sha256",
        )
    policy = cycle.json.get("policy")
    if isinstance(policy, dict) and "policy" in cycle.text:
        policy_hash = cycle.text["policy"].sha256
        bound_policy = _as_dict(confirmation.get("input_hashes")).get("quality_policy_sha256")
        if bound_policy != policy_hash:
            add_error(
                result,
                "C01_CONFIRMATION_DOES_NOT_BIND_POLICY",
                file=label,
                field="confirmation.input_hashes.quality_policy_sha256",
            )
    scope = [item for item in _as_list(requirements.get("included_scope")) if isinstance(item, dict)]
    scope_ids = [_ident(item.get("scope_id")) for item in scope if item.get("scope_id") is not None]
    if len(scope_ids) != len(set(scope_ids)):
        add_error(result, "C02_DUPLICATE_SCOPE_ID", file=label, field="included_scope")


def check_policy(result: dict, cycle: Cycle) -> None:
    policy = cycle.json.get("policy")
    requirements = _as_dict(cycle.json.get("requirements"))
    if not isinstance(policy, dict):
        return
    label = cycle.label("policy")
    weights = _as_dict(policy.get("score_weights"))
    if not weights or any(not _is_number(value) for value in weights.values()):
        add_error(result, "C03_SCORE_WEIGHTS_INVALID: every weight must be a number", file=label, field="score_weights")
    elif sum(weights.values()) != 100:
        add_error(result, "C03_SCORE_WEIGHTS_NOT_100", file=label, field="score_weights")
    if policy.get("core_claim_verification_rate") != 1:
        add_error(result, "C03_CORE_VERIFICATION_BELOW_100", file=label, field="core_claim_verification_rate")
    risk_min = policy.get("deep_shard_risk_factor_min")
    risk_max = policy.get("deep_shard_risk_factor_max")
    if isinstance(risk_min, (int, float)) and isinstance(risk_max, (int, float)) and risk_min > risk_max:
        add_error(result, "C03_RISK_INTERVAL_REVERSED", file=label, field="deep_shard_risk_factor_min")
    bands = [item for item in _as_list(policy.get("score_bands")) if isinstance(item, dict)]
    if not bands:
        add_error(result, "C03_SCORE_BANDS_MISSING", file=label, field="score_bands")
    else:
        numeric_bands = all(
            _is_number(item.get("min_fraction")) and _is_number(item.get("max_fraction")) for item in bands
        )
        if not numeric_bands:
            add_error(result, "C03_SCORE_BAND_INVALID: band fractions must be numbers", file=label, field="score_bands")
        if bands[0].get("min_fraction") != 0 or bands[-1].get("max_fraction") != 1:
            add_error(result, "C03_SCORE_BANDS_NOT_COVERING_UNIT_INTERVAL", file=label, field="score_bands")
        if numeric_bands and any(item.get("min_fraction") >= item.get("max_fraction") for item in bands):
            add_error(result, "C03_SCORE_BAND_INVERTED", file=label, field="score_bands")
        if any(left.get("max_fraction") != right.get("min_fraction") for left, right in zip(bands, bands[1:])):
            add_error(result, "C03_SCORE_BANDS_NOT_CONTIGUOUS", file=label, field="score_bands")
    tier = policy.get("scope_tier")
    profile = policy.get("review_profile")
    allowed = REVIEW_PROFILE_BY_TIER.get(str(tier), ())
    if profile not in allowed:
        add_error(result, "C03_REVIEW_PROFILE_NOT_ALLOWED_FOR_TIER", file=label, field="review_profile")
    if requirements.get("scope_tier") and requirements.get("scope_tier") != tier:
        add_error(result, "C03_SCOPE_TIER_DIFFERS_FROM_REQUIREMENTS", file=label, field="scope_tier")
    for condition, field in calibration_deviation_errors(requirements, policy):
        add_error(result, condition, file=label, field=field)


# --------------------------------------------------------------------------
# C02 / C10: scope and dispositions
# --------------------------------------------------------------------------


def check_scope(result: dict, cycle: Cycle) -> None:
    requirements = _as_dict(cycle.json.get("requirements"))
    scope_doc = _as_dict(cycle.json.get("scope"))
    if "dispositions" in scope_doc and not isinstance(scope_doc.get("dispositions"), list):
        _structure_error(result, cycle.label("scope"), "dispositions", "a JSON array")
    dispositions = [item for item in _as_list(scope_doc.get("dispositions")) if isinstance(item, dict)]
    label = cycle.label("scope")
    scope_items = [item for item in _as_list(requirements.get("included_scope")) if isinstance(item, dict)]
    scope_ids = {item.get("scope_id") for item in scope_items}
    required = {item.get("scope_id") for item in scope_items if item.get("required")}
    disposition_ids = [item.get("scope_id") for item in dispositions]
    if len(disposition_ids) != len(set(disposition_ids)):
        add_error(result, "C02_DUPLICATE_DISPOSITION", file=label, field="dispositions")
    missing = sorted(required - set(disposition_ids))
    if missing:
        add_error(result, "C02_REQUIRED_SCOPE_WITHOUT_DISPOSITION: %s" % ", ".join(missing), file=label, field="dispositions")
    unknown = sorted(set(disposition_ids) - scope_ids)
    if unknown:
        add_error(result, "C02_DISPOSITION_FOR_UNKNOWN_SCOPE: %s" % ", ".join(unknown), file=label, field="dispositions")
    nodes = [node for node in _as_list(_as_dict(cycle.json.get("architecture")).get("nodes")) if isinstance(node, dict)]
    node_ids = {node.get("id") for node in nodes}
    gaps = [gap for gap in _as_list(_as_dict(cycle.json.get("gaps")).get("gaps")) if isinstance(gap, dict)]
    gap_ids = {gap.get("gap_id") for gap in gaps}
    for node in nodes:
        if not _idset(node.get("scope_ids")).issubset(scope_ids):
            add_error(result, "C02_NODE_REFERENCES_UNKNOWN_SCOPE", file=cycle.label("architecture"), field="scope_ids", node_id=node.get("id"))
    for gap in gaps:
        if not _idset(gap.get("scope_ids")).issubset(scope_ids):
            add_error(result, "C02_GAP_REFERENCES_UNKNOWN_SCOPE", file=cycle.label("gaps"), field="scope_ids")
    for item in dispositions:
        node_refs = _idset(item.get("node_ids"))
        gap_refs = _idset(item.get("gap_ids"))
        if node_ids and not node_refs.issubset(node_ids):
            add_error(result, "C10_DISPOSITION_MAPS_UNKNOWN_NODE", file=label, field="node_ids")
        if not gap_refs.issubset(gap_ids):
            add_error(result, "C10_DISPOSITION_MAPS_UNKNOWN_GAP", file=label, field="gap_ids")
        status = item.get("status")
        if status in {"USER_DEFERRED", "USER_REMOVED", "RESEARCH_GAP_DISCLOSED"}:
            confirmation = item.get("confirmation") or {}
            if confirmation.get("decision") != "ACCEPTED":
                add_error(result, "C10_SCOPE_CHANGE_WITHOUT_ACCEPTED_CONFIRMATION", file=label, field="confirmation")
        if status == "VERIFIED_COVERAGE":
            if not node_refs:
                add_error(result, "C10_VERIFIED_COVERAGE_WITHOUT_NODES", file=label, field="node_ids")
            for node_id in node_refs:
                node = next((entry for entry in nodes if entry.get("id") == node_id), None)
                if node is not None and _ident(item.get("scope_id")) not in _idset(node.get("scope_ids")):
                    add_error(result, "C10_SCOPE_NODE_MAPPING_DIFFERS", file=label, field="node_ids", node_id=node_id)


# --------------------------------------------------------------------------
# C04: architecture graph
# --------------------------------------------------------------------------


def check_architecture(result: dict, cycle: Cycle) -> None:
    architecture = _as_dict(cycle.json.get("architecture"))
    # The structure must name the exact frozen requirements bytes it was built
    # from.  check_manifest runs the same comparison at G3, but a wrong binding
    # has to surface as early as the architecture itself: otherwise a whole
    # cycle can pass G2 and fail only after the reviews were paid for.
    if (
        "requirements" in cycle.text
        and architecture.get("requirements_sha256") != cycle.text["requirements"].sha256
    ):
        add_error(
            result,
            "C07_ARCHITECTURE_REQUIREMENTS_HASH_DIFFERS",
            file=cycle.label("architecture"),
            field="requirements_sha256",
        )
    if "nodes" in architecture and not isinstance(architecture.get("nodes"), list):
        _structure_error(result, cycle.label("architecture"), "nodes", "a JSON array")
    nodes = [node for node in _as_list(architecture.get("nodes")) if isinstance(node, dict)]
    label = cycle.label("architecture")
    node_ids = [_ident(node.get("id")) for node in nodes if node.get("id") is not None]
    if len(node_ids) != len(set(node_ids)):
        add_error(result, "C04_NODE_ID_DUPLICATE", file=label, field="nodes")
    known = set(node_ids)
    node_map = {_ident(node.get("id")): node for node in nodes if node.get("id") is not None}
    allowed_parents = {"module": set(), "topic": {"module"}, "knowledge_point": {"module", "topic"}}
    for node in nodes:
        node_id = node.get("id")
        references = [
            _ident(item)
            for key in ("child_ids", "prerequisites", "related_nodes")
            for item in _as_list(node.get(key))
        ]
        dangling = sorted(set(references) - known)
        if dangling:
            add_error(result, "C04_NODE_REFERENCE_DANGLING: %s" % ", ".join(dangling), file=label, field="references", node_id=node_id)
        if _ident(node_id) in references:
            add_error(result, "C04_NODE_SELF_REFERENCE", file=label, field="references", node_id=node_id)
        parent_id = node.get("parent_id")
        if parent_id is not None:
            parent = node_map.get(_ident(parent_id))
            if parent is None:
                add_error(result, "C04_PARENT_DANGLING", file=label, field="parent_id", node_id=node_id)
            else:
                if _ident(node_id) not in _idset(parent.get("child_ids")):
                    add_error(result, "C04_PARENT_CHILD_MISMATCH", file=label, field="child_ids", node_id=node_id)
                if parent.get("type") not in allowed_parents.get(node.get("type"), set()):
                    add_error(result, "C04_NODE_TYPE_HIERARCHY", file=label, field="type", node_id=node_id)
        for child_id in _as_list(node.get("child_ids")):
            child = node_map.get(_ident(child_id))
            if child is not None and child.get("parent_id") != node_id:
                add_error(result, "C04_CHILD_PARENT_MISMATCH", file=label, field="parent_id", node_id=child_id)
    for graph_name, graph in (
        (
            "prerequisite",
            {_ident(node.get("id")): [_ident(item) for item in _as_list(node.get("prerequisites"))] for node in nodes},
        ),
        (
            "hierarchy",
            {
                _ident(node.get("id")): ([_ident(node.get("parent_id"))] if node.get("parent_id") else [])
                for node in nodes
            },
        ),
    ):
        cycle_nodes = _find_cycle(graph)
        if cycle_nodes:
            add_error(result, "C04_%s_CYCLE: %s" % (graph_name.upper(), " -> ".join(cycle_nodes)), file=label, field=graph_name)


def _find_cycle(graph: dict[str, list[str]]) -> list[str]:
    visiting: list[str] = []
    done: set[str] = set()

    def visit(node: str) -> list[str]:
        if node in done:
            return []
        if node in visiting:
            return visiting[visiting.index(node):] + [node]
        visiting.append(node)
        for neighbour in graph.get(node, []):
            if neighbour not in graph:
                continue
            found = visit(neighbour)
            if found:
                return found
        visiting.pop()
        done.add(node)
        return []

    for node in graph:
        found = visit(node)
        if found:
            return found
    return []


# --------------------------------------------------------------------------
# C05 / C06 / C07: map, claims and hash binding
# --------------------------------------------------------------------------


def check_map(result: dict, cycle: Cycle, *, store: SchemaStore | None = None) -> dict | None:
    document = cycle.map
    if document is None:
        add_error(result, "FILE_MISSING: %s" % CYCLE_FILES["map"], file=CYCLE_FILES["map"])
        return None
    label = CYCLE_FILES["map"]
    for error in document.errors:
        add_error(result, error["condition"], file=label, field=error.get("field"), node_id=error.get("node_id"), claim_id=error.get("claim_id"))
    for error in structure_order_errors(document):
        add_error(result, error["condition"], file=label, field=error.get("field"), node_id=error.get("node_id"))
    architecture = cycle.json.get("architecture")
    if not isinstance(architecture, dict):
        add_error(result, "FILE_MISSING: %s" % CYCLE_FILES["architecture"], file=CYCLE_FILES["architecture"])
        return None
    nodes = [node for node in _as_list(architecture.get("nodes")) if isinstance(node, dict)]
    node_map = {_ident(node.get("id")): node for node in nodes if node.get("id") is not None}
    map_ids = [_ident(entry.node.get("id")) for entry in document.nodes]
    if set(map_ids) != set(node_map):
        missing = sorted(set(node_map) - set(map_ids))
        extra = sorted(set(map_ids) - set(node_map))
        add_error(result, "C05_MAP_NODE_SET_DIFFERS: missing=%s extra=%s" % (missing, extra), file=label, field="nodes")
    for entry in document.nodes:
        counterpart = node_map.get(_ident(entry.node.get("id")))
        if counterpart is None:
            continue
        for key, value in counterpart.items():
            if entry.node.get(key) != value:
                add_error(result, "C05_MAP_METADATA_DIFFERS: %s" % key, file=label, field=key, node_id=entry.node.get("id"))
        if entry.heading.title and entry.heading.title != entry.node.get("title"):
            add_error(result, "C05_MAP_HEADING_TITLE_DIFFERS", file=label, field="title", node_id=entry.node.get("id"))
    expected_order = _dfs_order(nodes)
    if expected_order and map_ids and expected_order != map_ids:
        add_error(result, "C05_MAP_NODE_ORDER_DIFFERS", file=label, field="nodes")
    policy = _as_dict(cycle.json.get("policy"))
    front_matter = document.front_matter or {}
    if front_matter.get("scope_level") != str(policy.get("scope_tier", "")).lower():
        add_error(result, "C05_MAP_SCOPE_LEVEL_DIFFERS", file=label, field="scope_level")
    requirements = _as_dict(cycle.json.get("requirements"))
    if front_matter.get("requirements_id") != requirements.get("requirements_id"):
        add_error(result, "C05_MAP_REQUIREMENTS_ID_DIFFERS", file=label, field="requirements_id")
    if front_matter.get("architecture_id") != architecture.get("architecture_id"):
        add_error(result, "C05_MAP_ARCHITECTURE_ID_DIFFERS", file=label, field="architecture_id")
    if "requirements" in cycle.text and front_matter.get("requirements_sha256") != cycle.text["requirements"].sha256:
        add_error(result, "C07_MAP_REQUIREMENTS_HASH_DIFFERS", file=label, field="requirements_sha256")
    if front_matter.get("architecture_sha256") != cycle.text["architecture"].sha256:
        add_error(result, "C07_MAP_ARCHITECTURE_HASH_DIFFERS", file=label, field="architecture_sha256")
    projection = build_projection(document, base=cycle.path, source_rel=CYCLE_FILES["map"])
    if store is not None:
        for message in store.errors("learning-map", projection):
            add_error(result, "SCHEMA: learning-map %s" % message, file=label)
    claims = [claim for claim in _as_list(_as_dict(cycle.json.get("claims")).get("claims")) if isinstance(claim, dict)]
    registry = {_ident(claim.get("claim_id")): claim for claim in claims if claim.get("claim_id") is not None}
    block_ids = [claim.claim_id for claim in document.claims]
    if len(block_ids) != len(set(block_ids)):
        add_error(result, "C06_CLAIM_BLOCK_DUPLICATE", file=label, field="claim_blocks")
    if len(registry) != len(claims):
        add_error(result, "C06_REGISTRY_CLAIM_DUPLICATE", file=cycle.label("claims"), field="claims")
    if "claims" in cycle.json and set(block_ids) != set(registry):
        missing = sorted(set(registry) - set(block_ids))
        extra = sorted(set(block_ids) - set(registry))
        add_error(result, "C06_CLAIM_MEMBERSHIP_DIFFERS: missing=%s extra=%s" % (missing, extra), file=label, field="claim_blocks")
    block_map = {claim.claim_id: claim for claim in document.claims}
    for claim in claims:
        claim_id = claim.get("claim_id")
        block = block_map.get(claim_id)
        if block is not None:
            if normalize_text(str(claim.get("claim_text", ""))) != normalize_text(block.text):
                add_error(result, "C06_CLAIM_TEXT_DIFFERS", file=label, field="claim_text", claim_id=claim_id)
            if claim.get("node_id") != block.node_id:
                add_error(result, "C06_CLAIM_NODE_DIFFERS", file=label, field="node_id", claim_id=claim_id)
        if _ident(claim.get("node_id")) not in node_map:
            add_error(result, "C06_CLAIM_NODE_MISSING", file=cycle.label("claims"), field="node_id", claim_id=claim_id)
    for entry in document.nodes:
        registered = _idset(entry.node.get("claim_ids"))
        actual = {claim.claim_id for claim in document.claims if claim.node_id == entry.node.get("id")}
        if registered != actual:
            add_error(result, "C06_NODE_CLAIM_SET_DIFFERS", file=label, field="claim_ids", node_id=entry.node.get("id"))
    return projection


def _dfs_order(nodes: list[dict]) -> list[str]:
    children = {_ident(node.get("id")): [_ident(item) for item in _as_list(node.get("child_ids"))] for node in nodes}
    order: list[str] = []

    def walk(node_id: str) -> None:
        order.append(node_id)
        for child in children.get(node_id, []):
            walk(child)

    for node in nodes:
        if node.get("parent_id") is None:
            walk(_ident(node.get("id")))
    return order


# --------------------------------------------------------------------------
# C08: evidence support
# --------------------------------------------------------------------------


def check_claims(result: dict, cycle: Cycle, *, policy: dict | None = None) -> dict:
    claims_doc = cycle.json.get("claims")
    evidence_doc = cycle.json.get("evidence")
    claims_label = cycle.label("claims")
    evidence_label = cycle.label("evidence")
    if not isinstance(claims_doc, dict):
        _structure_error(result, claims_label, "", "a JSON object")
        claims_doc = {}
    if "claims" in claims_doc and not isinstance(claims_doc.get("claims"), list):
        _structure_error(result, claims_label, "claims", "a JSON array")
    claims = [claim for claim in _as_list(claims_doc.get("claims")) if isinstance(claim, dict)]
    if not isinstance(evidence_doc, dict):
        _structure_error(result, evidence_label, "", "a JSON object")
        evidence_doc = {}
    if "evidence" in evidence_doc and not isinstance(evidence_doc.get("evidence"), list):
        _structure_error(result, evidence_label, "evidence", "a JSON array")
    evidence = [item for item in _as_list(evidence_doc.get("evidence")) if isinstance(item, dict)]
    evidence_ids = [_ident(item.get("evidence_id")) for item in evidence if item.get("evidence_id") is not None]
    if len(evidence_ids) != len(set(evidence_ids)):
        add_error(result, "C08_EVIDENCE_ID_DUPLICATE", file=evidence_label, field="evidence")
    known_evidence = {_ident(item.get("evidence_id")): item for item in evidence if item.get("evidence_id") is not None}
    for claim in claims:
        claim_id = claim.get("claim_id")
        if claim.get("evidence_ids") is not None and not isinstance(claim.get("evidence_ids"), list):
            _structure_error(result, claims_label, "evidence_ids", "a JSON array")
        refs = [ref for ref in _as_list(claim.get("evidence_ids")) if isinstance(ref, str)]
        unknown = sorted(set(refs) - set(known_evidence))
        if unknown:
            add_error(result, "C08_CLAIM_EVIDENCE_MISSING: %s" % ", ".join(unknown), file=claims_label, field="evidence_ids", claim_id=claim_id)
        if claim.get("criticality") == "core" and claim.get("verification_status") != "VERIFIED":
            add_error(result, "C08_CORE_CLAIM_UNVERIFIED", file=claims_label, field="verification_status", claim_id=claim_id)
        if claim.get("verification_status") == "VERIFIED":
            if claim.get("rechecked_sources") is not None and not isinstance(claim.get("rechecked_sources"), list):
                _structure_error(result, claims_label, "rechecked_sources", "a JSON array")
            rechecks = [item for item in _as_list(claim.get("rechecked_sources")) if isinstance(item, dict)]
            if {_ident(item.get("evidence_id")) for item in rechecks} != set(refs):
                add_error(result, "C08_SOURCE_RECHECK_INCOMPLETE", file=claims_label, field="rechecked_sources", claim_id=claim_id)
            if not any(item.get("evidence_id") in refs and item.get("verification_status") == "VERIFIED" for item in evidence):
                add_error(result, "C08_VERIFIED_CLAIM_WITHOUT_VERIFIED_SOURCE", file=claims_label, field="rechecked_sources", claim_id=claim_id)
            for recheck in rechecks:
                source = known_evidence.get(_ident(recheck.get("evidence_id")))
                if source is None:
                    continue
                if recheck.get("url") != source.get("url"):
                    add_error(result, "C08_RECHECK_URL_DIFFERS", file=claims_label, field="rechecked_sources", claim_id=claim_id)
                if recheck.get("retrieved_content_sha256") != source.get("retrieved_content_sha256"):
                    add_error(result, "C08_RECHECK_CONTENT_HASH_DIFFERS", file=claims_label, field="rechecked_sources", claim_id=claim_id)
    gaps_doc = cycle.json.get("gaps")
    if gaps_doc is not None and not isinstance(gaps_doc, dict):
        _structure_error(result, cycle.label("gaps"), "", "a JSON object")
        gaps_doc = {}
    gaps = [gap for gap in _as_list((gaps_doc or {}).get("gaps")) if isinstance(gap, dict)]
    gap_ids = [_ident(gap.get("gap_id")) for gap in gaps if gap.get("gap_id") is not None]
    if len(gap_ids) != len(set(gap_ids)):
        add_error(result, "C08_GAP_ID_DUPLICATE", file=cycle.label("gaps"), field="gaps")
    architecture = _as_dict(cycle.json.get("architecture"))
    node_ids = {
        _ident(node.get("id"))
        for node in _as_list(architecture.get("nodes"))
        if isinstance(node, dict) and node.get("id") is not None
    }
    if node_ids:
        for gap in gaps:
            if gap.get("node_id") is not None and _ident(gap.get("node_id")) not in node_ids:
                add_error(result, "C08_GAP_NODE_MISSING", file=cycle.label("gaps"), field="node_id")
    plan = sampling_plan(_as_dict(policy) or _as_dict(cycle.json.get("policy")), claims)
    return plan


def sampling_plan(policy: dict, claims: list[dict]) -> dict:
    non_core = [claim for claim in claims if claim.get("criticality") != "core"]
    raw_rate = _as_dict(policy).get("non_core_claim_sampling_rate", 0)
    raw_minimum = _as_dict(policy).get("non_core_claim_sampling_minimum", 0)
    rate = float(raw_rate) if _is_number(raw_rate) else 0.0
    minimum = int(raw_minimum) if _is_number(raw_minimum) else 0
    count = len(non_core)
    required = 0 if count == 0 else min(count, max(math.ceil(rate * count), minimum))
    return {
        "non_core_claim_count": count,
        "sampling_rate": rate,
        "sampling_minimum": minimum,
        "required_sample": required,
        "core_claim_count": sum(1 for claim in claims if claim.get("criticality") == "core"),
        "note": (
            "A machine-checkable non-core sample is a claim marked VERIFIED with at least one "
            "rechecked source that belongs to its evidence_ids."
        ),
    }


def non_core_sample(policy: dict, claims: list[dict]) -> dict:
    """Count the non-core claims that actually carry an executed verification record."""
    plan = sampling_plan(policy, claims)
    non_core = [claim for claim in claims if claim.get("criticality") != "core"]
    executed: list[dict] = []
    for claim in non_core:
        if claim.get("verification_status") != "VERIFIED":
            continue
        rechecks = [item for item in _as_list(claim.get("rechecked_sources")) if isinstance(item, dict)]
        if not rechecks:
            continue
        refs = {ref for ref in _as_list(claim.get("evidence_ids")) if isinstance(ref, str)}
        if any(item.get("evidence_id") not in refs for item in rechecks):
            continue
        executed.append(claim)
    plan.update(
        {
            "executed_sample": len(executed),
            "sampled_claims": [claim.get("claim_id") for claim in executed],
            "sampled_nodes": sorted({str(claim.get("node_id")) for claim in executed}),
            "non_core_node_count": len({str(claim.get("node_id")) for claim in non_core}),
        }
    )
    return plan


# --------------------------------------------------------------------------
# C09: fixture / production boundary
# --------------------------------------------------------------------------


def check_execution_mode(result: dict, cycle: Cycle) -> None:
    requirements = _as_dict(cycle.json.get("requirements"))
    mode = requirements.get("execution_mode")
    for name in ("claims", "evidence"):
        document = _as_dict(cycle.json.get(name))
        if document.get("execution_mode") != mode:
            add_error(result, "C09_EXECUTION_MODE_MIXED", file=cycle.label(name), field="execution_mode")
    if mode == "PRODUCTION":
        confirmation = _as_dict(requirements.get("confirmation"))
        if confirmation.get("kind") != "USER":
            add_error(result, "C09_FIXTURE_CONFIRMATION_IN_PRODUCTION", file=cycle.label("requirements"), field="confirmation.kind")
        for item in _as_list(_as_dict(cycle.json.get("evidence")).get("evidence")):
            if not isinstance(item, dict):
                continue
            if item.get("source_type") == "FIXTURE" or item.get("retrieval_method") == "FIXTURE":
                add_error(result, "C09_FIXTURE_EVIDENCE_IN_PRODUCTION", file=cycle.label("evidence"), field="source_type")
        for claim in _as_list(_as_dict(cycle.json.get("claims")).get("claims")):
            if not isinstance(claim, dict):
                continue
            if claim.get("criticality") == "core" and claim.get("verification_mode") != "LIVE_ORIGINAL":
                add_error(result, "C09_FIXTURE_CORE_VERIFICATION_IN_PRODUCTION", file=cycle.label("claims"), field="verification_mode", claim_id=claim.get("claim_id"))


# --------------------------------------------------------------------------
# C11 / C13 / C07: workflow and manifest
# --------------------------------------------------------------------------


def check_workflow(result: dict, cycle: Cycle, transitions: Transitions) -> None:
    workflow = cycle.json.get("workflow")
    if not isinstance(workflow, dict):
        if workflow is not None:
            _structure_error(result, cycle.label("workflow"), "", "a JSON object")
        return
    label = cycle.label("workflow")
    if "state_history" in workflow and not isinstance(workflow.get("state_history"), list):
        _structure_error(result, label, "state_history", "a JSON array")
    history = [event for event in _as_list(workflow.get("state_history")) if isinstance(event, dict)]
    if not history:
        add_error(result, "C11_STATE_HISTORY_EMPTY", file=label, field="state_history")
        return
    last = history[-1]
    if workflow.get("last_transition") != last:
        add_error(result, "C11_LAST_TRANSITION_MISMATCH", file=label, field="last_transition")
    if workflow.get("current_state") != last.get("to_state"):
        add_error(result, "C11_CURRENT_STATE_MISMATCH", file=label, field="current_state")
    for before, after in zip(history, history[1:]):
        if before.get("to_state") != after.get("from_state"):
            add_error(result, "C11_STATE_HISTORY_DISCONTINUOUS", file=label, field="state_history")
            break
    for index, event in enumerate(history):
        source, target = event.get("from_state"), event.get("to_state")
        if source is None:
            continue
        if source in transitions.dynamic_resume:
            _check_resume_edge(result, transitions, history, index, label)
            continue
        if not transitions.is_allowed(source, target):
            add_error(result, "C11_ILLEGAL_TRANSITION: %s -> %s" % (source, target), file=label, field="state_history")
        guard = transitions.guard(source, target)
        if guard:
            gates = _as_dict(event.get("gate_results"))
            key = guard_gate_key(guard)
            if gates.get(key) != "PASS":
                add_error(result, "C11_GUARD_NOT_RECORDED: %s" % guard, file=label, field="gate_results")
        if transitions.requires_feedback_record(source, target):
            invalidation = _as_list(event.get("invalidated"))
            if not invalidation:
                add_error(result, "C11_ARCHITECTURE_FEEDBACK_RECORD_MISSING", file=label, field="state_history")
    state = workflow.get("current_state")
    if state in transitions.dynamic_resume:
        previous, resume = workflow.get("previous_state"), workflow.get("resume_state")
        if previous != resume:
            add_error(result, "C11_RESUME_NOT_BOUND_TO_PREVIOUS", file=label, field="resume_state")
        if resume != last.get("from_state"):
            add_error(result, "C11_RESUME_NOT_FROM_LAST_TRANSITION", file=label, field="resume_state")
        if resume in INVALID_RESUME_TARGETS:
            add_error(result, "C11_INVALID_RESUME_TARGET", file=label, field="resume_state")
        if state == "BLOCKED" and workflow.get("blocked_from_state") != previous:
            add_error(result, "C11_BLOCKED_ORIGIN_DIFFERS", file=label, field="blocked_from_state")
    manifest = cycle.json.get("manifest")
    if isinstance(manifest, dict) and "manifest" in cycle.text:
        if workflow.get("manifest_sha256") != cycle.text["manifest"].sha256:
            add_error(result, "C07_WORKFLOW_MANIFEST_HASH_DIFFERS", file=label, field="manifest_sha256")
        if workflow.get("transaction_id") != manifest.get("transaction_id"):
            add_error(result, "C13_TRANSACTION_SPLIT", file=label, field="transaction_id")


def _check_resume_edge(result: dict, transitions: Transitions, history: list[dict], index: int, label: str) -> None:
    """A pause/resume pair is legal only with a matching pause record and intent.

    The pause event records the state it left (``from_state``); resuming must
    return to exactly that state.  The pause edge guard must still be PASS in
    the pause record, so a lost or forged record cannot unlock the cycle.
    """
    event = history[index]
    source, target = event.get("from_state"), event.get("to_state")
    previous = history[index - 1] if index else None
    if previous is None or previous.get("to_state") != source or previous.get("from_state") != target:
        add_error(
            result,
            "C11_ILLEGAL_TRANSITION: %s -> %s (no matching pause record)" % (source, target),
            file=label,
            field="state_history",
        )
        return
    if target in INVALID_RESUME_TARGETS:
        add_error(result, "C11_INVALID_RESUME_TARGET: %s -> %s" % (source, target), file=label, field="state_history")
        return
    guard = transitions.guard(target, source)
    if guard:
        key = guard_gate_key(guard)
        if _as_dict(previous.get("gate_results")).get(key) != "PASS":
            add_error(result, "C11_RESUME_GUARD_STALE: %s" % guard, file=label, field="gate_results")


def check_manifest(result: dict, cycle: Cycle) -> None:
    manifest = cycle.json.get("manifest")
    if not isinstance(manifest, dict):
        return
    label = cycle.label("manifest")
    if manifest.get("artifacts") is not None and not isinstance(manifest.get("artifacts"), list):
        _structure_error(result, label, "artifacts", "a JSON array")
    artifacts = [item for item in _as_list(manifest.get("artifacts")) if isinstance(item, dict)]
    paths = [item.get("path") for item in artifacts]
    if len(paths) != len(set(paths)):
        add_error(result, "C13_ARTIFACT_PATH_DUPLICATE", file=label, field="artifacts")
    if any(path in {"manifest.json", "workflow-state.json"} for path in paths):
        add_error(result, "C13_CONTROLLED_FILE_HASH_CYCLE", file=label, field="artifacts")
    for item in artifacts:
        path = item.get("path")
        if not is_safe_relpath(str(path)):
            add_error(result, "C07_ARTIFACT_PATH_UNSAFE: %s" % path, file=label, field="path")
            continue
        target = cycle.path / path
        if not target.is_file():
            add_error(result, "C07_ARTIFACT_FILE_MISSING: %s" % path, file=label, field="path")
            continue
        if target.stat().st_size != item.get("bytes") or sha256_file(target) != item.get("sha256"):
            add_error(result, "C07_ARTIFACT_BYTES_DIFFER: %s" % path, file=label, field="sha256")
    architecture = _as_dict(cycle.json.get("architecture"))
    if "requirements" in cycle.text and architecture.get("requirements_sha256") != cycle.text["requirements"].sha256:
        add_error(result, "C07_ARCHITECTURE_REQUIREMENTS_HASH_DIFFERS", file=cycle.label("architecture"), field="requirements_sha256")


# --------------------------------------------------------------------------
# C14-C17: review package and report
# --------------------------------------------------------------------------


def load_review(cycle: Cycle, request_id: str | None) -> tuple[str | None, dict | None, dict | None, list[dict]]:
    errors: list[dict] = []
    candidates = cycle.reviews
    if request_id is not None:
        candidates = [item for item in candidates if item == request_id]
        if not candidates:
            errors.append({"condition": "REVIEW_REQUEST_MISSING: %s" % request_id, "file": CYCLE_FILES["review"]})
    elif len(cycle.reviews) > 1:
        errors.append({"condition": "REVIEW_REQUEST_AMBIGUOUS: pass --request-id", "file": CYCLE_FILES["review"]})
    if not candidates:
        return None, None, None, errors
    chosen = candidates[-1]
    request_path = cycle.review_dir(chosen) / "review-request.json"
    report_path = cycle.review_dir(chosen) / "review-report.json"
    try:
        request, _ = read_json_strict(request_path)
    except InputError as exc:
        return chosen, None, None, errors + [{"condition": "REVIEW_REQUEST_INVALID: %s" % exc, "file": request_path.name}]
    report = None
    if report_path.is_file():
        try:
            report, _ = read_json_strict(report_path)
        except InputError as exc:
            errors.append({"condition": "REVIEW_REPORT_INVALID: %s" % exc, "file": report_path.name})
    return chosen, request, report, errors


def check_review(
    result: dict,
    cycle: Cycle,
    request_id: str | None,
    *,
    store: SchemaStore | None = None,
    require_blind: bool = False,
    require_full_coverage: bool = False,
    check_acceptance: bool = True,
) -> dict:
    request_id_resolved, request, report, errors = load_review(cycle, request_id)
    for error in errors:
        add_error(result, error["condition"], file=error.get("file"))
    policy = _as_dict(cycle.json.get("policy"))
    if request is None:
        return {"request_id": request_id_resolved, "present": False}
    if not isinstance(request, dict):
        add_error(result, "REVIEW_REQUEST_INVALID: request must be a JSON object", file=CYCLE_FILES["review"])
        return {"request_id": request_id_resolved, "present": False}
    label = "%s/%s/review-request.json" % (CYCLE_FILES["review"], request_id_resolved)
    if store is not None:
        for message in store.errors("review-request", request):
            add_error(result, "SCHEMA: review-request %s" % message, file=label)
    nodes = {
        _ident(node.get("id"))
        for node in _as_list(_as_dict(cycle.json.get("architecture")).get("nodes"))
        if isinstance(node, dict) and node.get("id") is not None
    }
    requirements = _as_dict(cycle.json.get("requirements"))
    current_hashes = _review_hashes(cycle)
    deep_profile = policy.get("review_profile") == DEEP_PROFILE
    req_profile = request.get("review_profile")
    req_type = request.get("review_type")
    if req_profile is None:
        add_warning(result, "legacy review request without review_profile (read-only compatibility)")
    elif req_profile != policy.get("review_profile"):
        add_error(result, "C14_REVIEW_PROFILE_DIFFERS", file=label, field="review_profile")
    if request.get("execution_mode") != requirements.get("execution_mode"):
        add_error(result, "C09_EXECUTION_MODE_MIXED", file=label, field="execution_mode")
    req_hashes = _as_dict(request.get("input_hashes"))
    for key, expected in current_hashes.items():
        if key == "learning_map_sha256" and deep_profile and req_type == "ARCHITECTURE_REVIEW":
            if expected is not None and req_hashes.get(key) != expected:
                add_error(
                    result,
                    "DEEP_LEARNING_MAP_HASH_REQUIRED: learning_map.md exists and C request must bind its sha256",
                    file=label,
                    field="input_hashes.learning_map_sha256",
                )
            continue
        if expected is not None and req_hashes.get(key) != expected:
            add_error(result, "C07_REVIEW_REQUEST_STALE: %s" % key, file=label, field="input_hashes.%s" % key)
    if deep_profile and req_type == "ARCHITECTURE_REVIEW":
        if "scope" in cycle.text and req_hashes.get("scope_sha256") != cycle.text["scope"].sha256:
            add_error(result, "C07_REVIEW_REQUEST_STALE: scope_sha256", file=label, field="input_hashes.scope_sha256")
    if deep_profile and req_type == "BLIND_REVIEW":
        extra_hashes = _deep_optional_hashes(cycle)
        for key in ("scope_sha256", "final_text_freeze_sha256", "shard_plan_sha256"):
            expected = extra_hashes.get(key)
            if expected is not None and req_hashes.get(key) != expected:
                add_error(result, "C07_REVIEW_REQUEST_STALE: %s" % key, file=label, field="input_hashes.%s" % key)
    for item in request.get("package_files") or []:
        path = item.get("path")
        if not is_safe_relpath(str(path)):
            add_error(result, "C07_REVIEW_PACKAGE_PATH_UNSAFE: %s" % path, file=label, field="package_files")
            continue
        target = cycle.path / path
        if not target.is_file():
            add_error(result, "C07_REVIEW_PACKAGE_FILE_MISSING: %s" % path, file=label, field="package_files")
            continue
        if sha256_file(target) != item.get("sha256") or target.stat().st_size != item.get("bytes"):
            add_error(result, "C07_REVIEW_PACKAGE_BYTES_DIFFER: %s" % path, file=label, field="package_files")
        if request.get("review_type") == "BLIND_REVIEW" and REVIEW_FORBIDDEN.search(str(path)):
            add_error(result, "C14_FORBIDDEN_REVIEW_INPUT: %s" % path, file=label, field="package_files")
    assigned = _idset(request.get("assigned_node_ids"))
    if not assigned.issubset(nodes):
        add_error(result, "C16_ASSIGNED_NODE_ABSENT", file=label, field="assigned_node_ids")
    if report is None:
        add_warning(result, "review report is not present yet: %s" % request_id_resolved)
        return {"request_id": request_id_resolved, "present": False}
    report_label = "%s/%s/review-report.json" % (CYCLE_FILES["review"], request_id_resolved)
    if not isinstance(report, dict):
        add_error(result, "REVIEW_REPORT_INVALID: report must be a JSON object", file=report_label)
        return {"request_id": request_id_resolved, "present": False}
    if store is not None:
        for message in store.errors("review-report", report):
            add_error(result, "SCHEMA: review-report %s" % message, file=report_label)
    if require_blind and report.get("review_type") != "BLIND_REVIEW":
        add_error(
            result,
            "G3_BLIND_REVIEW_REQUIRED: %s cannot stand in for a blind review" % report.get("review_type"),
            file=report_label,
            field="review_type",
        )
    if report.get("request_id") != request.get("request_id") or report.get("review_type") != request.get("review_type"):
        add_error(result, "C14_REPORT_REQUEST_MISMATCH", file=report_label, field="request_id")
    if (
        report.get("review_profile") != request.get("review_profile")
        or report.get("review_scope") != request.get("review_scope")
        or report.get("shard_id") != request.get("shard_id")
        or "package_files" in report
    ):
        add_error(
            result,
            "REVIEW_REPORT_PROFILE_MISMATCH: report profile/scope/package_files disagrees with request",
            file=report_label,
            field="review_profile",
        )
    if report.get("review_profile") is not None and report.get("review_profile") != policy.get("review_profile"):
        add_error(result, "C14_REVIEW_PROFILE_DIFFERS", file=report_label, field="review_profile")
    if report.get("execution_mode") != requirements.get("execution_mode"):
        add_error(result, "C09_EXECUTION_MODE_MIXED", file=report_label, field="execution_mode")
    rep_hashes = _as_dict(report.get("input_hashes"))
    for key, expected in current_hashes.items():
        if key == "learning_map_sha256" and deep_profile and req_type == "ARCHITECTURE_REVIEW":
            if expected is not None and rep_hashes.get(key) != expected:
                add_error(
                    result,
                    "DEEP_LEARNING_MAP_HASH_REQUIRED: learning_map.md exists and C report must bind its sha256",
                    file=report_label,
                    field="input_hashes.learning_map_sha256",
                )
            continue
        if expected is not None and rep_hashes.get(key) != expected:
            add_error(result, "C07_REVIEW_REPORT_STALE: %s" % key, file=report_label, field="input_hashes.%s" % key)
    audit = _as_dict(report.get("claim_coverage_audit"))
    checked = _idset(audit.get("checked_node_ids"))
    if _idset(audit.get("assigned_node_ids")) != assigned:
        add_error(result, "C16_ASSIGNMENT_CHANGED", file=report_label, field="claim_coverage_audit.assigned_node_ids")
    if checked != assigned or not audit.get("coverage_complete"):
        add_error(result, "C16_REVIEW_COVERAGE_INCOMPLETE", file=report_label, field="claim_coverage_audit")
    if (
        require_full_coverage
        and report.get("review_type") == "BLIND_REVIEW"
        and not (
            policy.get("review_profile") == "DEEP_SHARDED_DUAL_REVIEW"
            and report.get("review_scope")
        )
    ):
        unassigned = sorted(nodes - assigned)
        unchecked = sorted(nodes - checked)
        if unassigned or unchecked:
            add_error(
                result,
                "G3_REVIEW_COVERAGE_NOT_FULL: unassigned=%d unchecked=%d of %d architecture nodes"
                % (len(unassigned), len(unchecked), len(nodes)),
                file=report_label,
                field="claim_coverage_audit",
            )
    scores = report.get("scores")
    weights = _as_dict(policy.get("score_weights"))
    numeric_weights = {key: value for key, value in weights.items() if _is_number(value)}
    if scores is not None and not isinstance(scores, dict):
        add_error(result, "C15_SCORES_STRUCTURE_INVALID", file=report_label, field="scores")
        scores = None
    if scores is not None:
        numeric_scores = all(_is_number(scores.get(key, 0)) for key in numeric_weights)
        acknowledged_total = scores.get("total")
        if not numeric_scores or not _is_number(acknowledged_total):
            add_error(
                result,
                "C15_SCORES_STRUCTURE_INVALID: every dimension and the total must be numbers",
                file=report_label,
                field="scores",
            )
        else:
            total = sum(scores.get(key, 0) for key in numeric_weights)
            if total != acknowledged_total:
                add_error(result, "C15_REVIEW_TOTAL_DIFFERS", file=report_label, field="scores.total")
            for key, weight in numeric_weights.items():
                if scores.get(key, 0) > weight:
                    add_error(result, "C15_DIMENSION_EXCEEDS_WEIGHT: %s" % key, file=report_label, field="scores.%s" % key)
            threshold = policy.get("release_threshold", 100)
            threshold = threshold if _is_number(threshold) else 100
            if report.get("verdict") == "PASS" and acknowledged_total < threshold:
                add_error(result, "C15_PASSING_SCORE_BELOW_THRESHOLD", file=report_label, field="scores.total")
    review_type = report.get("review_type")
    if review_type == "CLOSURE_AUDIT" and report.get("verdict") != "PASS":
        add_error(
            result,
            "C17_CLOSURE_AUDIT_VERDICT_NOT_PASS: %s" % report.get("verdict"),
            file=report_label,
            field="verdict",
        )
    if review_type == "CLOSURE_AUDIT" and report.get("independence_level") != "LEVEL_A":
        add_error(
            result,
            "C17_CLOSURE_AUDIT_NOT_INDEPENDENT: %s" % report.get("independence_level"),
            file=report_label,
            field="independence_level",
        )
    deep_scoped = deep_profile and (
        review_type == "ARCHITECTURE_REVIEW" or bool(report.get("review_scope"))
    )
    if deep_profile and review_type == "BLIND_REVIEW" and report.get("review_scope"):
        if scores is not None:
            add_error(
                result,
                "G3_DEEP_SCOPE_REPORT_INVALID: Deep A/B reports must set scores to null",
                file=report_label,
                field="scores",
            )
        try:
            skind = scope_kind(report.get("review_scope"))
            computed = scope_score(report.get("scope_scores"), skind)
            if report.get("scope_score") is not None:
                declared = ratio_fraction(report.get("scope_score"))
                if declared != computed:
                    add_error(
                        result,
                        "G3_DEEP_SCOPE_REPORT_INVALID: declared scope_score differs from exact recomputation",
                        file=report_label,
                        field="scope_score",
                    )
        except DeepContractError as exc:
            add_error(result, "%s: %s" % (exc.code, exc.detail), file=report_label, field="scope_scores")
        if not is_sha256(report.get("package_payload_sha256")):
            add_error(
                result,
                "G3_DEEP_PACKAGE_STALE: Deep A/B report requires a valid package_payload_sha256",
                file=report_label,
                field="package_payload_sha256",
            )
    if report.get("verdict") == "PASS" and review_type != "CLOSURE_AUDIT":
        if scores is None and not deep_scoped:
            add_error(result, "G3_SCORES_REQUIRED: a PASS needs independent dimension scores", file=report_label, field="scores")
        if report.get("independence_level") != "LEVEL_A":
            add_error(result, "C17_PASS_WITHOUT_INDEPENDENT_CONTEXT", file=report_label, field="independence_level")
        if audit.get("unregistered_core_claim_count", 1) != 0:
            add_error(result, "C17_UNREGISTERED_CORE_ASSERTION", file=report_label, field="claim_coverage_audit")
        for finding in _as_list(report.get("findings")):
            if not isinstance(finding, dict):
                continue
            if finding.get("severity") in BLOCKING_SEVERITIES and finding.get("status") != "CLOSED":
                add_error(result, "C17_BLOCKING_FINDING_OPEN: %s" % finding.get("finding_id"), file=report_label, field="findings")
        if _as_dict(policy.get("calibration_required_by_tier")).get(policy.get("scope_tier")):
            calibration = _as_dict(report.get("calibration"))
            if calibration.get("status") != "PASS_WITH_EVIDENCE":
                add_warning(result, "calibration evidence is required by the policy tier and not present")
    if check_acceptance:
        # Closing a blocking finding is a gate condition (G3), not an
        # acceptance condition: the closure audit is reviewed after the
        # report that records the fix, so it cannot exist at accept time.
        _check_closed_findings(result, cycle, report, report_label, store=store)
    if requirements.get("execution_mode") == "PRODUCTION" and check_acceptance:
        _check_review_acceptance(result, cycle, request_id_resolved, report_label)
    if requirements.get("execution_mode") == "OFFLINE_FIXTURE" and report.get("verdict") == "PASS":
        add_error(result, "C09_FIXTURE_CANNOT_PASS", file=report_label, field="verdict")
    return {
        "request_id": request_id_resolved,
        "present": True,
        "verdict": report.get("verdict"),
        "scores_total": (scores or {}).get("total"),
        "independence_level": report.get("independence_level"),
    }


def _review_hashes(cycle: Cycle) -> dict:
    """The four hashes every review request and report binds to the current cycle."""
    return {
        "requirements_sha256": cycle.text["requirements"].sha256 if "requirements" in cycle.text else None,
        "architecture_sha256": cycle.text["architecture"].sha256 if "architecture" in cycle.text else None,
        "quality_policy_sha256": cycle.text["policy"].sha256 if "policy" in cycle.text else None,
        "learning_map_sha256": cycle.text["map"].sha256 if "map" in cycle.text else None,
    }


def _deep_optional_hashes(cycle: Cycle) -> dict:
    """Additional optional hashes bound by Deep A/B/C requests."""
    freeze_path = cycle.path / DEEP_FREEZE_REL
    plan_path = cycle.path / DEEP_PLAN_REL
    return {
        "scope_sha256": cycle.text["scope"].sha256 if "scope" in cycle.text else None,
        "final_text_freeze_sha256": sha256_file(freeze_path) if freeze_path.is_file() else None,
        "shard_plan_sha256": sha256_file(plan_path) if plan_path.is_file() else None,
    }


def _load_review_pair(cycle: Cycle, request_id: str) -> tuple[dict, dict] | None:
    directory = cycle.review_dir(request_id)
    request_path = directory / "review-request.json"
    report_path = directory / "review-report.json"
    if not request_path.is_file() or not report_path.is_file():
        return None
    try:
        request, _ = read_json_strict(request_path)
        report, _ = read_json_strict(report_path)
    except InputError:
        return None
    if not isinstance(request, dict) or not isinstance(report, dict):
        return None
    return request, report


def _blind_request_id(cycle: Cycle) -> str | None:
    """G3 is decided by the blind review, never by a subset or a closure audit."""
    for candidate in cycle.reviews:
        pair = _load_review_pair(cycle, candidate)
        if pair is not None and pair[0].get("review_type") == "BLIND_REVIEW":
            return candidate
    return None


def _closure_audit_records(
    result: dict,
    cycle: Cycle,
    *,
    store: SchemaStore | None = None,
) -> dict[str, dict]:
    """Collect closure results only from closure audits that can carry a closure.

    A Closure Audit closes P0/P1 findings.  It is not scored, it is independent
    (LEVEL_A), it binds the current inputs, it matches its own request, it names
    the finding in that request and -- in production -- it was accepted through
    the controlled entry.  Anything else is not evidence that a finding closed.
    """
    records: dict[str, dict] = {}
    current = _review_hashes(cycle)
    requirements = document(cycle, "requirements")
    production = requirements.get("execution_mode") == "PRODUCTION"
    for candidate in cycle.reviews:
        pair = _load_review_pair(cycle, candidate)
        if pair is None:
            continue
        request, report = pair
        if request.get("review_type") != "CLOSURE_AUDIT" or report.get("review_type") != "CLOSURE_AUDIT":
            continue
        label = "%s/%s" % (CYCLE_FILES["review"], candidate)
        valid = True

        def reject(condition: str, detail: str, field: str | None = None) -> None:
            nonlocal valid
            valid = False
            add_error(result, "%s: %s" % (condition, detail), file=label, field=field)

        if store is not None:
            for name, payload, file_name in (
                ("review-request", request, "review-request.json"),
                ("review-report", report, "review-report.json"),
            ):
                for message in store.errors(name, payload):
                    reject("C17_CLOSURE_AUDIT_INVALID", "%s %s" % (file_name, message))
        if request.get("request_id") != candidate or report.get("request_id") != candidate:
            reject("C17_CLOSURE_AUDIT_REQUEST_MISMATCH", "request and report must name %s" % candidate)
        if report.get("verdict") != "PASS":
            reject("C17_CLOSURE_AUDIT_VERDICT_NOT_PASS", "%s" % report.get("verdict"), "verdict")
        if report.get("independence_level") != "LEVEL_A":
            reject("C17_CLOSURE_AUDIT_NOT_INDEPENDENT", "%s" % report.get("independence_level"), "independence_level")
        if report.get("execution_mode") != requirements.get("execution_mode"):
            reject("C17_CLOSURE_AUDIT_INVALID", "execution_mode does not match the cycle", "execution_mode")
        for key, expected in current.items():
            if expected is None:
                continue
            if _as_dict(request.get("input_hashes")).get(key) != expected:
                reject("C17_CLOSURE_AUDIT_INPUT_STALE", "request %s" % key, "input_hashes.%s" % key)
            if _as_dict(report.get("input_hashes")).get(key) != expected:
                reject("C17_CLOSURE_AUDIT_INPUT_STALE", "report %s" % key, "input_hashes.%s" % key)
        for item in _as_list(request.get("package_files")):
            if not isinstance(item, dict):
                reject("C17_CLOSURE_AUDIT_INVALID", "package_files must contain objects")
                continue
            path = item.get("path")
            if not isinstance(path, str) or not is_safe_relpath(path):
                reject("C17_CLOSURE_AUDIT_PACKAGE_STALE", "unsafe package path %r" % (path,))
                continue
            target = cycle.path / path
            if not target.is_file():
                reject("C17_CLOSURE_AUDIT_PACKAGE_STALE", "%s is missing" % path)
            elif sha256_file(target) != item.get("sha256") or target.stat().st_size != item.get("bytes"):
                reject("C17_CLOSURE_AUDIT_PACKAGE_STALE", "%s changed since the audit" % path)
        results = [item for item in _as_list(report.get("closure_results")) if isinstance(item, dict)]
        if not results:
            reject("C17_CLOSURE_AUDIT_EMPTY", "closure_results must not be empty", "closure_results")
        requested = _idset(request.get("finding_ids"))
        if production:
            acceptance_path = cycle.review_dir(candidate) / "acceptance.json"
            if not acceptance_path.is_file():
                reject("C17_CLOSURE_AUDIT_NOT_ACCEPTED", "acceptance.json is missing")
            else:
                try:
                    acceptance, _ = read_json_strict(acceptance_path)
                except InputError:
                    acceptance = None
                if not isinstance(acceptance, dict) or acceptance.get("decision") != "ACCEPTED":
                    reject("C17_CLOSURE_AUDIT_NOT_ACCEPTED", "the audit was not accepted")
                elif acceptance.get("report_sha256") != sha256_file(cycle.review_dir(candidate) / "review-report.json"):
                    reject("C17_CLOSURE_AUDIT_NOT_ACCEPTED", "the acceptance binds another report")
        if not valid:
            continue
        for item in results:
            finding_id = item.get("finding_id")
            if not isinstance(finding_id, str) or not finding_id:
                reject("C17_CLOSURE_AUDIT_INVALID", "closure_results entries need a finding_id")
                continue
            if finding_id not in requested:
                reject("C17_CLOSURE_AUDIT_UNREQUESTED", "%s was not part of the audit request" % finding_id)
                continue
            records.setdefault(finding_id, item)
    return records


def _check_closed_findings(
    result: dict,
    cycle: Cycle,
    report: dict,
    report_label: str,
    *,
    store: SchemaStore | None = None,
) -> None:
    """A P0/P1 finding may only be CLOSED by a valid, independent, accepted closure audit."""
    closed = [
        finding
        for finding in _as_list(report.get("findings"))
        if isinstance(finding, dict) and finding.get("severity") in BLOCKING_SEVERITIES and finding.get("status") == "CLOSED"
    ]
    if not closed:
        return
    records = _closure_audit_records(result, cycle, store=store)
    map_sha = cycle.text["map"].sha256 if "map" in cycle.text else None
    for finding in closed:
        finding_id = str(finding.get("finding_id"))
        record = records.get(finding_id)
        if record is None:
            add_error(result, "C17_CLOSED_WITHOUT_CLOSURE_AUDIT: %s" % finding_id, file=report_label, field="findings")
            continue
        if record.get("status") != "CLOSED":
            add_error(result, "C17_CLOSURE_AUDIT_NOT_CLOSED: %s" % finding_id, file=report_label, field="findings")
        old, new = record.get("old_learning_map_sha256"), record.get("new_learning_map_sha256")
        if old == new:
            add_error(result, "C17_CLOSURE_AUDIT_WRONG_VERSION: %s" % finding_id, file=report_label, field="findings")
        if map_sha is not None and new != map_sha:
            add_error(result, "C17_CLOSURE_AUDIT_STALE: %s" % finding_id, file=report_label, field="findings")
        evidence_ref = record.get("evidence_ref")
        if not isinstance(evidence_ref, str) or not is_safe_relpath(evidence_ref):
            add_error(result, "C17_CLOSURE_AUDIT_EVIDENCE_MISSING: %s" % finding_id, file=report_label, field="findings")
            continue
        candidates = [cycle.path / evidence_ref, Path.cwd() / evidence_ref, SKILL_ROOT / evidence_ref]
        if not any(candidate.is_file() for candidate in candidates):
            add_error(result, "C17_CLOSURE_AUDIT_EVIDENCE_MISSING: %s" % evidence_ref, file=report_label, field="findings")


def _check_review_acceptance(result: dict, cycle: Cycle, request_id: str | None, report_label: str) -> None:
    """Production reviews are accepted through the controlled entry, not by hand."""
    if request_id is None:
        add_error(result, "G3_REVIEW_NOT_ACCEPTED: a review request id is required", file=CYCLE_FILES["review"])
        return
    path = cycle.review_dir(request_id) / "acceptance.json"
    if not path.is_file():
        add_error(result, "G3_REVIEW_NOT_ACCEPTED: acceptance.json is missing", file=CYCLE_FILES["review"])
        return
    try:
        acceptance, _ = read_json_strict(path)
    except InputError as exc:
        add_error(result, "G3_REVIEW_NOT_ACCEPTED: %s" % exc, file=CYCLE_FILES["review"])
        return
    if not isinstance(acceptance, dict) or acceptance.get("decision") != "ACCEPTED":
        add_error(result, "G3_REVIEW_NOT_ACCEPTED: decision is not ACCEPTED", file=CYCLE_FILES["review"])
        return
    report_path = cycle.review_dir(request_id) / "review-report.json"
    if report_path.is_file() and acceptance.get("report_sha256") != sha256_file(report_path):
        add_error(result, "G3_REVIEW_ACCEPTANCE_STALE", file=CYCLE_FILES["review"], field="report_sha256")


# --------------------------------------------------------------------------
# gates
# --------------------------------------------------------------------------


def gate_g1(result: dict, cycle: Cycle, *, store: SchemaStore) -> None:
    require_file(result, cycle, "requirements", "policy")
    validate_schemas(result, cycle, store, "requirements", "policy")
    check_requirements(result, cycle)
    check_policy(result, cycle)
    requirements = _as_dict(cycle.json.get("requirements"))
    if not requirements.get("included_scope"):
        add_error(result, "G1_SCOPE_EMPTY", file=cycle.label("requirements"), field="included_scope")
    result["data"]["gate"] = "G1"


def gate_g2_r1(result: dict, cycle: Cycle, *, store: SchemaStore) -> None:
    require_file(result, cycle, "requirements", "policy", "evidence", "claims", "gaps")
    validate_schemas(result, cycle, store, "evidence", "claims", "gaps")
    check_execution_mode(result, cycle)
    check_claims(result, cycle)
    claims = [claim for claim in _as_list(_as_dict(cycle.json.get("claims")).get("claims")) if isinstance(claim, dict)]
    evidence = [item for item in _as_list(_as_dict(cycle.json.get("evidence")).get("evidence")) if isinstance(item, dict)]
    if not claims:
        add_error(result, "G2R1_NO_CLAIM_RECORDED", file=cycle.label("claims"), field="claims")
    if not evidence:
        add_error(result, "G2R1_NO_EVIDENCE_RECORDED", file=cycle.label("evidence"), field="evidence")
    result["data"]["gate"] = "G2-R1"


def gate_g2_r2(result: dict, cycle: Cycle, *, store: SchemaStore, transitions: Transitions) -> None:
    gate_g2_r1(result, cycle, store=store)
    check_scope(result, cycle)
    check_architecture(result, cycle)
    workflow = _as_dict(cycle.json.get("workflow"))
    passed = [
        event
        for event in workflow.get("state_history") or []
        if (event.get("gate_results") or {}).get("G2-R1") == "PASS"
        and event.get("from_state") in ("RESEARCH_PHASE1", "EVIDENCE_PHASE1")
    ]
    if not passed:
        add_error(result, "G2R2_ROUND_ONE_NOT_RECORDED", file=cycle.label("workflow"), field="state_history")
    result["data"]["gate"] = "G2-R2"


def gate_g2(result: dict, cycle: Cycle, *, store: SchemaStore, transitions: Transitions) -> None:
    # Round one must already be recorded on the edge that left EVIDENCE_PHASE1;
    # round two is evaluated here, and the caller records this outcome.
    gate_g2_r2(result, cycle, store=store, transitions=transitions)
    require_file(result, cycle, "requirements", "policy", "architecture", "scope")
    validate_schemas(result, cycle, store, "requirements", "policy", "architecture", "scope")
    claims = records(cycle, "claims", "claims")
    plan = non_core_sample(document(cycle, "policy"), claims)
    result["data"]["sampling_plan"] = plan
    required = plan["required_sample"]
    if required:
        if plan["executed_sample"] < required:
            add_error(
                result,
                "G2_NONCORE_SAMPLE_INSUFFICIENT: %d of %d non-core claims carry an executed verification"
                % (plan["executed_sample"], required),
                file=cycle.label("claims"),
                field="claims",
            )
        minimum_nodes = min(2, plan["non_core_node_count"])
        if required >= 2 and minimum_nodes and len(plan["sampled_nodes"]) < minimum_nodes:
            add_error(
                result,
                "G2_NONCORE_SAMPLE_NOT_STRATIFIED: the sample covers %d of at least %d non-core nodes"
                % (len(plan["sampled_nodes"]), minimum_nodes),
                file=cycle.label("claims"),
                field="claims",
            )
    result["data"]["gate"] = "G2"


def review_entries(cycle: Cycle) -> list[tuple[str, dict, dict]]:
    """Return ``(request_id, request, report)`` for every directory holding both files."""
    entries: list[tuple[str, dict, dict]] = []
    for request_id in cycle.reviews:
        pair = _load_review_pair(cycle, request_id)
        if pair is None:
            continue
        entries.append((request_id, pair[0], pair[1]))
    return entries


def _review_round_number(cycle: Cycle, request_id: str) -> tuple[int, str | None]:
    """Read a request's persisted review round, defaulting legacy requests to round one."""
    path = cycle.review_dir(request_id) / "review-round.json"
    if not path.is_file():
        return 1, None
    try:
        document, _text = read_json_strict(path)
    except InputError as error:
        return 1, "G3_STANDARD_REVIEW_ROUND_INVALID: %s: %s" % (request_id, error)
    if not isinstance(document, dict):
        return 1, "G3_STANDARD_REVIEW_ROUND_INVALID: %s must be a JSON object" % request_id
    if document.get("request_id") != request_id:
        return 1, "G3_STANDARD_REVIEW_ROUND_INVALID: %s request_id mismatch" % request_id
    review_round = document.get("review_round")
    if not isinstance(review_round, int) or isinstance(review_round, bool) or review_round < 1:
        return 1, "G3_STANDARD_REVIEW_ROUND_INVALID: %s review_round must be a positive integer" % request_id
    return review_round, None


def current_standard_review_entries(
    cycle: Cycle,
) -> tuple[list[tuple[str, dict, dict]], list[str]]:
    """Return blind reviews from the latest completed review round.

    A remediation round supersedes earlier blind reviews for G3 aggregation.
    Every historical report remains on disk, but only the current round may
    contribute verdicts or consensus scores.  Requests without a round sidecar
    are legacy round-one attempts.
    """
    blind_entries: list[tuple[int, tuple[str, dict, dict]]] = []
    problems: list[str] = []
    for entry in review_entries(cycle):
        request_id, request, report = entry
        if request.get("review_type") != "BLIND_REVIEW" or report.get("review_type") != "BLIND_REVIEW":
            continue
        review_round, problem = _review_round_number(cycle, request_id)
        if problem:
            problems.append(problem)
        blind_entries.append((review_round, entry))
    if not blind_entries:
        return [], problems
    latest_round = max(item[0] for item in blind_entries)
    entries = [entry for review_round, entry in blind_entries if review_round == latest_round]
    return entries, problems


def _report_total(report: dict) -> float | None:
    total = _as_dict(report.get("scores")).get("total")
    return float(total) if _is_number(total) else None


def _blocking_finding_ids(report: dict) -> list[str]:
    return [
        _ident(item.get("finding_id"))
        for item in _as_list(report.get("findings"))
        if isinstance(item, dict) and item.get("severity") in BLOCKING_SEVERITIES
    ]


def _calibration_timestamp(value: Any) -> Any:
    """Parse the timestamp forms used by the calibration records.

    A malformed value yields ``None`` so the gate can report a locatable
    ``G3_STANDARD_CALIBRATION_REQUIRED`` problem instead of escaping as an
    input-structure error (round-4 finding R4-P2-01).
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.strptime(value.replace("Z", "+00:00"), "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return None


CALIBRATION_REQUIRED_ROLES = (
    "metrics",
    "attestation",
    "protocol",
    "truth_map",
    "frozen_verdicts",
    "frozen_inputs",
    "raw_records_index",
)
CALIBRATION_BATCH_FILES = ("verdicts", "run", "raw_transcript")
CALIBRATION_ATTESTATION_STEPS = ("reviewers_ran", "verdicts_frozen", "rescored")


def _calibration_bundle(cycle: Cycle, result_value: dict) -> tuple[dict | None, str | None]:
    """Load and verify the self-describing evidence bundle of a calibration result.

    Returns ``(facts, problem)``.  ``facts`` carries the resolved directory,
    manifest, roles and per-batch file paths.

    Round-4 finding R4-P1-02 requires every required evidence file to be
    registered in ``manifest.files`` exactly once, together with its real byte
    size and SHA-256.  Missing files, duplicated registration rows, stale bytes
    or unregistered evidence are rejected here instead of being trusted.
    """
    base_ref = str(result_value.get("bundle_manifest") or "")
    if not base_ref or not is_safe_relpath(base_ref):
        return None, "bundle_manifest must be a safe relative path"
    evidence_ref = str(result_value.get("evidence_ref") or "")
    if not evidence_ref or not is_safe_relpath(evidence_ref):
        return None, "evidence_ref must be a safe relative path"
    result_dir = (cycle.path / evidence_ref).parent
    manifest_path = result_dir / base_ref
    if not manifest_path.is_file():
        return None, "bundle manifest %s does not exist" % base_ref
    try:
        manifest, _text = read_json_strict(manifest_path)
    except InputError as error:
        return None, "bundle manifest unreadable: %s" % error
    if not isinstance(manifest, dict):
        return None, "bundle manifest must be a JSON object"
    version = manifest.get("calibration_set_version")
    if not isinstance(version, str) or not version:
        return None, "bundle manifest must declare calibration_set_version"
    roles = _as_dict(manifest.get("roles"))
    role_paths: list[str] = []
    for role in CALIBRATION_REQUIRED_ROLES:
        relative = roles.get(role)
        if not isinstance(relative, str) or not is_safe_relpath(relative):
            return None, "bundle role %s is not a safe relative path" % role
        if not (result_dir / relative).is_file():
            return None, "bundle role %s file %s is missing" % (role, relative)
        role_paths.append(relative)
    if len(set(role_paths)) != len(role_paths):
        return None, "bundle roles must reference distinct files"
    raw_batches = _as_list(manifest.get("batches"))
    if len(raw_batches) != 6:
        return None, "bundle must carry the six reviewer batches, found %d" % len(raw_batches)
    batches: list[dict] = []
    batch_ids: list[str] = []
    batch_paths: list[str] = []
    for batch in raw_batches:
        if not isinstance(batch, dict):
            return None, "bundle batch entry must be an object"
        batch_id = batch.get("batch_id")
        if not isinstance(batch_id, str) or not batch_id:
            return None, "bundle batch entry must carry a batch_id"
        batch_ids.append(batch_id)
        paths: dict[str, str] = {}
        for key in CALIBRATION_BATCH_FILES:
            relative = batch.get(key)
            if not isinstance(relative, str) or not is_safe_relpath(relative):
                return None, "bundle batch %s %s is not a safe relative path" % (batch_id, key)
            if not (result_dir / relative).is_file():
                return None, "bundle batch %s %s file is missing" % (batch_id, key)
            paths[key] = relative
            batch_paths.append(relative)
        batches.append({"batch_id": batch_id, **paths})
    if len(set(batch_ids)) != len(batch_ids):
        return None, "bundle batch_id values must be distinct"
    if len(set(batch_paths)) != len(batch_paths):
        return None, "bundle batch files must be distinct"
    required_paths = role_paths + batch_paths
    declared = _as_list(manifest.get("files"))
    if not declared:
        return None, "bundle manifest must list its files"
    registered: dict[str, dict] = {}
    for entry in declared:
        if not isinstance(entry, dict):
            return None, "bundle file entry must be an object"
        relative = entry.get("path")
        if not isinstance(relative, str) or not is_safe_relpath(relative):
            return None, "bundle file path must be a safe relative path: %r" % (relative,)
        if relative in registered:
            return None, "bundle manifest registers %s more than once" % relative
        target = result_dir / relative
        if not target.is_file():
            return None, "bundle file is missing: %s" % relative
        if sha256_file(target) != entry.get("sha256"):
            return None, "bundle file changed: %s" % relative
        if target.stat().st_size != entry.get("bytes"):
            return None, "bundle file size changed: %s" % relative
        registered[relative] = entry
    missing = [path for path in required_paths if path not in registered]
    if missing:
        return None, "bundle manifest does not register required evidence: %s" % ", ".join(sorted(missing))
    extra = [path for path in registered if path not in set(required_paths)]
    if extra:
        return None, "bundle manifest registers undeclared evidence: %s" % ", ".join(sorted(extra))
    facts = {
        "dir": result_dir,
        "manifest": manifest,
        "roles": roles,
        "batches": batches,
        "version": version,
    }
    return facts, None


def _calibration_metrics_problem(
    facts: dict,
    result_value: dict,
    policy: dict,
    tier: str,
) -> str | None:
    """Recompute the four calibration metrics from the bundled verdicts/truth.

    Round-4 finding R4-P1-01: the actual sample counts must come from unique
    truth-map samples and per-batch verdicts, then be reconciled with the
    declared ``sample_counts`` and the tier minimums.  Duplicate sample IDs,
    incomplete batch coverage and dimension hits outside P0/P1 findings are
    rejected.  Dimension agreement keeps the original protocol denominator of
    all defect samples.
    """
    result_dir = facts["dir"]
    roles = facts["roles"]
    batches = facts["batches"]
    try:
        truth, _text = read_json_strict(result_dir / str(roles.get("truth_map")))
    except InputError as error:
        return "bundled truth map unreadable: %s" % error
    if not isinstance(truth, dict):
        return "bundled truth map must be a JSON object"
    truth_by_id: dict[str, dict] = {}
    for entry in _as_list(truth.get("samples")):
        if not isinstance(entry, dict):
            return "truth map sample entry must be an object"
        sample_id = entry.get("sample_id")
        if not isinstance(sample_id, str) or not sample_id:
            return "truth map sample is missing a sample_id"
        if sample_id in truth_by_id:
            return "truth map repeats sample %s" % sample_id
        kind = entry.get("kind")
        if kind not in {"defect", "clean"}:
            return "truth map sample %s has unknown kind %r" % (sample_id, kind)
        if kind == "defect":
            if not isinstance(entry.get("dimension"), str) or not entry.get("dimension"):
                return "truth map defect %s is missing a dimension" % sample_id
            if entry.get("severity") not in {"P0", "P1", "P2", "P3"}:
                return "truth map defect %s has unknown severity %r" % (sample_id, entry.get("severity"))
        truth_by_id[sample_id] = entry
    if not truth_by_id:
        return "bundled truth map carries no samples"
    verdicts_by_id: dict[str, dict] = {}
    for batch in batches:
        try:
            payload, _text = read_json_strict(result_dir / batch["verdicts"])
        except InputError as error:
            return "bundled verdict file %s unreadable: %s" % (batch["verdicts"], error)
        if not isinstance(payload, dict):
            return "bundled verdict file must be a JSON object"
        if payload.get("batch_id") != batch["batch_id"]:
            return "verdict file %s declares batch_id %r, expected %s" % (
                batch["verdicts"],
                payload.get("batch_id"),
                batch["batch_id"],
            )
        samples = _as_list(payload.get("samples"))
        if not samples:
            return "verdict file of batch %s carries no samples" % batch["batch_id"]
        batch_sample_ids: set[str] = set()
        for item in samples:
            if not isinstance(item, dict):
                return "verdict sample entry must be an object"
            sample_id = item.get("sample_id")
            if not isinstance(sample_id, str) or not sample_id:
                return "verdict sample is missing a sample_id"
            if sample_id in batch_sample_ids:
                return "batch %s repeats sample %s" % (batch["batch_id"], sample_id)
            batch_sample_ids.add(sample_id)
            if sample_id in verdicts_by_id:
                return "sample %s appears in more than one batch" % sample_id
            verdict = item.get("verdict")
            if verdict not in {"PASS", "NEEDS_REVISION"}:
                return "sample %s has unknown verdict %r" % (sample_id, verdict)
            findings = _as_list(item.get("findings"))
            for finding in findings:
                if not isinstance(finding, dict):
                    return "sample %s finding must be an object" % sample_id
                dimension = finding.get("dimension")
                if not isinstance(dimension, str) or not dimension:
                    return "sample %s finding is missing a dimension" % sample_id
                if finding.get("severity") not in {"P0", "P1", "P2", "P3"}:
                    return "sample %s finding has unknown severity %r" % (sample_id, finding.get("severity"))
            blocking = [
                finding
                for finding in findings
                if isinstance(finding, dict) and finding.get("severity") in BLOCKING_SEVERITIES
            ]
            expected_verdict = "NEEDS_REVISION" if blocking else "PASS"
            if verdict != expected_verdict:
                return "sample %s verdict %r is inconsistent with its P0/P1 findings (%s)" % (
                    sample_id,
                    verdict,
                    expected_verdict,
                )
            verdicts_by_id[sample_id] = item
    truth_ids = set(truth_by_id)
    verdict_ids = set(verdicts_by_id)
    if verdict_ids != truth_ids:
        missing = sorted(truth_ids - verdict_ids)
        extra = sorted(verdict_ids - truth_ids)
        parts: list[str] = []
        if missing:
            parts.append("missing %d (%s)" % (len(missing), ", ".join(missing[:5])))
        if extra:
            parts.append("unknown %d (%s)" % (len(extra), ", ".join(extra[:5])))
        return "verdict coverage differs from the truth map: " + "; ".join(parts)
    defects = sorted(sid for sid, entry in truth_by_id.items() if entry.get("kind") == "defect")
    cleans = sorted(sid for sid, entry in truth_by_id.items() if entry.get("kind") == "clean")
    declared = _as_dict(result_value.get("sample_counts"))
    declared_defect = declared.get("defect")
    declared_clean = declared.get("clean")
    declared_total = declared.get("total")
    if not all(
        isinstance(value, int) and not isinstance(value, bool)
        for value in (declared_defect, declared_clean, declared_total)
    ):
        return "sample_counts must carry integer defect/clean/total values"
    if declared_defect != len(defects):
        return "declared defect sample count %d differs from the %d unique truth samples" % (
            declared_defect,
            len(defects),
        )
    if declared_clean != len(cleans):
        return "declared clean sample count %d differs from the %d unique truth samples" % (
            declared_clean,
            len(cleans),
        )
    if declared_total != len(truth_by_id):
        return "declared total sample count %d differs from the %d unique truth samples" % (
            declared_total,
            len(truth_by_id),
        )
    required_defect = _as_dict(policy.get("calibration_min_defect_samples")).get(tier)
    required_clean = _as_dict(policy.get("calibration_min_clean_samples")).get(tier)
    if _is_number(required_defect) and len(defects) < int(required_defect):
        return "actual defect sample count %d is below the tier minimum %s" % (len(defects), required_defect)
    if _is_number(required_clean) and len(cleans) < int(required_clean):
        return "actual clean sample count %d is below the tier minimum %s" % (len(cleans), required_clean)
    detected = [sid for sid in defects if verdicts_by_id[sid].get("verdict") == "NEEDS_REVISION"]
    dimension_hits = 0
    for sample_id in detected:
        truth_dimension = str(truth_by_id[sample_id].get("dimension")).upper()
        for finding in _as_list(verdicts_by_id[sample_id].get("findings")):
            if not isinstance(finding, dict):
                continue
            if finding.get("severity") not in BLOCKING_SEVERITIES:
                continue
            if str(finding.get("dimension")).upper() == truth_dimension:
                dimension_hits += 1
                break
    false_positives = [sid for sid in cleans if verdicts_by_id[sid].get("verdict") == "NEEDS_REVISION"]
    clean_p0: set[str] = set()
    for sample_id in cleans:
        for finding in _as_list(verdicts_by_id[sample_id].get("findings")):
            if isinstance(finding, dict) and finding.get("severity") == "P0":
                clean_p0.add(sample_id)
    computed = {
        "defect_recall": round(len(detected) / len(defects), 4),
        "dimension_agreement": round(dimension_hits / len(defects), 4),
        "clean_false_positive_rate": round(len(false_positives) / len(cleans), 4) if cleans else 0.0,
        "clean_p0_false_positives": len(clean_p0),
    }
    metrics = _as_dict(result_value.get("metrics"))
    for key, value in computed.items():
        declared_value = metrics.get(key)
        if not _is_number(declared_value):
            return "declared metric %s is not a number" % key
        if abs(float(declared_value) - float(value)) > 0.0001:
            return "declared %s %.4f differs from recomputed %.4f" % (key, float(declared_value), value)
    if computed["defect_recall"] < CALIBRATION_THRESHOLDS["defect_recall_min"]:
        return "recomputed defect_recall %.4f is below the frozen threshold" % computed["defect_recall"]
    if computed["dimension_agreement"] < CALIBRATION_THRESHOLDS["dimension_agreement_min"]:
        return "recomputed dimension_agreement %.4f is below the frozen threshold" % computed[
            "dimension_agreement"
        ]
    if computed["clean_false_positive_rate"] > CALIBRATION_THRESHOLDS["clean_false_positive_rate_max"]:
        return "recomputed clean_false_positive_rate %.4f exceeds the frozen threshold" % computed[
            "clean_false_positive_rate"
        ]
    if computed["clean_p0_false_positives"] > CALIBRATION_THRESHOLDS["clean_p0_false_positives_max"]:
        return "recomputed clean_p0_false_positives exceeds the frozen threshold"
    return None


def _calibration_frozen_problem(facts: dict, result_value: dict) -> str | None:
    """Bind every batch verdict/run/raw transcript to the frozen records.

    Round-4 finding R4-P1-02: the frozen-verdict record must be checked against
    the actual per-batch verdict and run bytes (size and SHA-256), the run's
    reviewer identity and input-tree hash, the raw reviewer transcripts, the
    frozen input inventory and the freeze/score time chain.
    """
    result_dir = facts["dir"]
    roles = facts["roles"]
    batches = facts["batches"]
    try:
        frozen_verdicts, _text = read_json_strict(result_dir / str(roles.get("frozen_verdicts")))
    except InputError as error:
        return "bundled frozen verdicts manifest unreadable: %s" % error
    if not isinstance(frozen_verdicts, dict):
        return "bundled frozen verdicts manifest must be a JSON object"
    frozen_at = _calibration_timestamp(frozen_verdicts.get("created_at"))
    scored_at = _calibration_timestamp(result_value.get("scored_at"))
    if frozen_at is None:
        return "frozen verdicts created_at is missing or not a valid timestamp"
    if scored_at is None:
        return "calibration scored_at is missing or not a valid timestamp"
    if not frozen_at < scored_at:
        return "frozen verdicts must precede the calibration scoring (strict order required)"
    frozen_batches = _as_list(frozen_verdicts.get("frozen_batches"))
    if frozen_verdicts.get("batch_count") != len(batches):
        return "frozen verdicts batch_count %r differs from the %d bundled batches" % (
            frozen_verdicts.get("batch_count"),
            len(batches),
        )
    if len(frozen_batches) != len(batches):
        return "frozen verdicts carry %d batches, the bundle carries %d" % (len(frozen_batches), len(batches))
    frozen_by_id: dict[str, dict] = {}
    for entry in frozen_batches:
        if not isinstance(entry, dict):
            return "frozen batch entry must be an object"
        batch_id = entry.get("batch_id")
        if not isinstance(batch_id, str) or not batch_id:
            return "frozen batch entry is missing a batch_id"
        if batch_id in frozen_by_id:
            return "frozen verdicts repeat batch %s" % batch_id
        for key in ("verdicts_sha256", "run_sha256", "input_tree_sha256", "reviewer_run_id"):
            if not isinstance(entry.get(key), str) or not entry.get(key):
                return "frozen batch %s is missing %s" % (batch_id, key)
        if not isinstance(entry.get("verdicts_bytes"), int) or isinstance(entry.get("verdicts_bytes"), bool):
            return "frozen batch %s is missing verdicts_bytes" % batch_id
        frozen_by_id[batch_id] = entry
    bundled_batch_ids = {batch["batch_id"] for batch in batches}
    if set(frozen_by_id) != bundled_batch_ids:
        return "frozen verdicts do not cover exactly the bundled batches"
    raw_by_path: dict[str, str] = {}
    for entry in _as_list(result_value.get("raw_records")):
        if not isinstance(entry, dict):
            return "raw_records entry must be an object"
        relative = entry.get("path")
        if not isinstance(relative, str) or not is_safe_relpath(relative):
            return "raw_records path must be a safe relative path"
        if relative in raw_by_path:
            return "raw_records repeats %s" % relative
        target = result_dir / relative
        if not target.is_file():
            return "raw record %s is missing" % relative
        actual_sha = sha256_file(target)
        if actual_sha != entry.get("sha256"):
            return "raw record changed: %s" % relative
        raw_by_path[relative] = actual_sha
    expected_raw = {batch["raw_transcript"] for batch in batches}
    if set(raw_by_path) != expected_raw:
        return "raw_records must register exactly the six batch transcripts"
    run_ids: list[str] = []
    latest_end = None
    for batch in batches:
        batch_id = batch["batch_id"]
        frozen = frozen_by_id[batch_id]
        verdicts_path = result_dir / batch["verdicts"]
        if sha256_file(verdicts_path) != frozen["verdicts_sha256"]:
            return "verdict bytes of batch %s differ from the frozen record" % batch_id
        if verdicts_path.stat().st_size != frozen["verdicts_bytes"]:
            return "verdict size of batch %s differs from the frozen record" % batch_id
        run_path = result_dir / batch["run"]
        if sha256_file(run_path) != frozen["run_sha256"]:
            return "run record of batch %s differs from the frozen record" % batch_id
        try:
            run, _text = read_json_strict(run_path)
        except InputError as error:
            return "bundled run record of batch %s unreadable: %s" % (batch_id, error)
        if not isinstance(run, dict):
            return "bundled run record must be a JSON object"
        if run.get("batch_id") != batch_id:
            return "run record of batch %s declares batch_id %r" % (batch_id, run.get("batch_id"))
        run_id = str(run.get("reviewer_run_id") or "")
        if run_id != frozen["reviewer_run_id"]:
            return "run record of batch %s names reviewer_run_id %r, frozen record names %r" % (
                batch_id,
                run_id,
                frozen["reviewer_run_id"],
            )
        run_ids.append(run_id)
        tree = run.get("input_tree_sha256")
        if tree != frozen["input_tree_sha256"]:
            return "run record of batch %s input tree differs from the frozen record" % batch_id
        expected_tree = frozen.get("expected_input_tree_sha256")
        if expected_tree is not None and expected_tree != tree:
            return "frozen batch %s expected input tree differs from its recorded tree" % batch_id
        if frozen.get("input_tree_matches") is False:
            return "frozen batch %s records an input tree mismatch" % batch_id
        started = _calibration_timestamp(run.get("started_at"))
        ended = _calibration_timestamp(run.get("ended_at"))
        if started is None or ended is None:
            return "run record of batch %s has a missing or invalid timestamp" % batch_id
        if started > ended:
            return "run record of batch %s starts after it ends" % batch_id
        if ended > frozen_at:
            return "a reviewer run ended after the verdicts were frozen"
        if ended == frozen_at:
            return "a reviewer run ended exactly when the verdicts were frozen (strict order required)"
        if latest_end is None or ended > latest_end:
            latest_end = ended
        raw_sha = raw_by_path[batch["raw_transcript"]]
        if sha256_file(result_dir / batch["raw_transcript"]) != raw_sha:
            return "raw transcript of batch %s changed after registration" % batch_id
    if len(set(run_ids)) != len(run_ids):
        return "bundled reviewer_run_id values must be distinct"
    try:
        frozen_inputs, _text = read_json_strict(result_dir / str(roles.get("frozen_inputs")))
    except InputError as error:
        return "bundled frozen inputs manifest unreadable: %s" % error
    if not isinstance(frozen_inputs, dict):
        return "bundled frozen inputs manifest must be a JSON object"
    frozen_files = _as_list(frozen_inputs.get("files"))
    if not frozen_files:
        return "frozen inputs manifest must list its files"
    frozen_paths: list[str] = []
    total_bytes = 0
    for entry in frozen_files:
        if not isinstance(entry, dict):
            return "frozen input entry must be an object"
        relative = entry.get("path")
        if not isinstance(relative, str) or not is_safe_relpath(relative):
            return "frozen input path must be a safe relative path"
        if not isinstance(entry.get("bytes"), int) or isinstance(entry.get("bytes"), bool):
            return "frozen input %s is missing integer bytes" % relative
        sha = entry.get("sha256")
        if not isinstance(sha, str) or len(sha) != 64:
            return "frozen input %s is missing its SHA-256" % relative
        frozen_paths.append(relative)
        total_bytes += entry["bytes"]
    if len(set(frozen_paths)) != len(frozen_paths):
        return "frozen inputs manifest repeats a path"
    if frozen_inputs.get("file_count") != len(frozen_files):
        return "frozen inputs file_count differs from the listed files"
    if frozen_inputs.get("total_bytes") != total_bytes:
        return "frozen inputs total_bytes differs from the listed files"
    if frozen_inputs.get("protocol_sha256") != sha256_file(result_dir / str(roles.get("protocol"))):
        return "frozen inputs protocol hash differs from the bundled protocol"
    for problem in (
        _calibration_session_problem(facts, result_value),
        _calibration_attestation_problem(facts, result_value),
        _calibration_scoring_inputs_problem(facts, result_value),
    ):
        if problem:
            return problem
    return None


def _calibration_reconstruct_writes(raw_text: str, suffix: str) -> tuple[str | None, str | None, str | None]:
    """Replay a reviewer transcript's write/edit calls for one target file.

    Round-5 finding R5-P1-01: G3 must prove the bundled run/verdict bytes were
    produced by the raw reviewer session, not merely that both artefacts exist.
    The transcript is the DSH session archive, so a file is reconstructed by
    applying its ``write`` call followed by the literal ``edit`` calls in order.
    Returns ``(content, session_id, problem)``; ``content`` is ``None`` when the
    transcript never wrote the file.
    """
    content: str | None = None
    session_id: str | None = None
    for number, line in enumerate(raw_text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            return None, None, "raw transcript is not valid JSONL at line %d" % number
        if not isinstance(record, dict):
            return None, None, "raw transcript record %d is not an object" % number
        if record.get("type") == "session":
            value = record.get("id")
            if isinstance(value, str) and value:
                session_id = value
            continue
        if record.get("type") != "tool/call":
            continue
        data = _as_dict(record.get("data"))
        name = data.get("name")
        arguments: Any = data.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                continue
        if not isinstance(arguments, dict):
            continue
        target = arguments.get("file_path")
        if not isinstance(target, str):
            continue
        if not target.replace("\\", "/").endswith("/" + suffix):
            continue
        if name == "write":
            value = arguments.get("content")
            if isinstance(value, str):
                content = value
        elif name == "edit" and content is not None:
            old = arguments.get("old_string")
            new = arguments.get("new_string")
            if isinstance(old, str) and isinstance(new, str) and content.count(old) == 1:
                content = content.replace(old, new)
    return content, session_id, None


def _calibration_session_problem(facts: dict, result_value: dict) -> str | None:
    """Round-5 finding R5-P1-01: bind raw sessions to batches, runs and freezes.

    The bundled raw-record index is the extraction record that maps a batch to
    its reviewer session and transcript bytes.  Here G3 checks that mapping and
    replays each transcript's writes so the bundled run/verdicts must be exactly
    the bytes the reviewer wrote, with the frozen ``reviewer_run_id``.
    """
    result_dir = facts["dir"]
    roles = facts["roles"]
    batches = facts["batches"]
    try:
        frozen, _text = read_json_strict(result_dir / str(roles.get("frozen_verdicts")))
        index, _text = read_json_strict(result_dir / str(roles.get("raw_records_index")))
    except InputError as error:
        return "bundled calibration binding record unreadable: %s" % error
    if not isinstance(frozen, dict):
        return "bundled frozen verdicts manifest must be a JSON object"
    if not isinstance(index, dict):
        return "raw record index must be a JSON object"
    frozen_at = _calibration_timestamp(frozen.get("created_at"))
    scored_at = _calibration_timestamp(result_value.get("scored_at"))
    extracted_at = _calibration_timestamp(index.get("extracted_at"))
    if frozen_at is None:
        return "frozen verdicts created_at is missing or not a valid timestamp"
    if scored_at is None:
        return "calibration scored_at is missing or not a valid timestamp"
    if extracted_at is None:
        return "raw record index extracted_at is missing or not a valid timestamp"
    if _calibration_timestamp(index.get("frozen_verdicts_created_at")) != frozen_at:
        return "raw record index frozen_verdicts_created_at differs from the frozen verdicts"
    if not frozen_at <= extracted_at <= scored_at:
        return "raw record index extraction time is outside the freeze..score interval"
    frozen_by_id: dict[str, dict] = {}
    for entry in _as_list(frozen.get("frozen_batches")):
        if isinstance(entry, dict) and isinstance(entry.get("batch_id"), str):
            frozen_by_id[entry["batch_id"]] = entry
    entries = _as_list(index.get("batches"))
    if len(entries) != len(batches):
        return "raw record index carries %d batches, the bundle carries %d" % (len(entries), len(batches))
    index_by_id: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            return "raw record index batch entry must be an object"
        batch_id = entry.get("batch_id")
        if not isinstance(batch_id, str) or not batch_id:
            return "raw record index batch entry must carry a batch_id"
        if batch_id in index_by_id:
            return "raw record index repeats batch %s" % batch_id
        index_by_id[batch_id] = entry
    if set(index_by_id) != {batch["batch_id"] for batch in batches}:
        return "raw record index does not cover exactly the bundled batches"
    index_dir = (result_dir / str(roles.get("raw_records_index"))).parent
    for batch in batches:
        batch_id = batch["batch_id"]
        entry = index_by_id[batch_id]
        transcript = result_dir / batch["raw_transcript"]
        transcript_entry = _as_dict(entry.get("transcript"))
        relative = transcript_entry.get("path")
        if not isinstance(relative, str) or not is_safe_relpath(relative):
            return "raw record index transcript path of batch %s is invalid" % batch_id
        if (index_dir / relative).resolve() != transcript.resolve():
            return "raw record index transcript of batch %s does not point at %s" % (
                batch_id,
                batch["raw_transcript"],
            )
        if transcript_entry.get("sha256") != sha256_file(transcript):
            return "raw record index transcript hash of batch %s differs from the transcript" % batch_id
        if transcript_entry.get("bytes") != transcript.stat().st_size:
            return "raw record index transcript size of batch %s differs from the transcript" % batch_id
        session_id = entry.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return "raw record index batch %s is missing its session_id" % batch_id
        try:
            raw_text = read_text_file(transcript).text
        except InputError as error:
            return "raw transcript of batch %s unreadable: %s" % (batch_id, error)
        run_content, transcript_session, problem = _calibration_reconstruct_writes(raw_text, "run.json")
        if problem:
            return "raw transcript of batch %s: %s" % (batch_id, problem)
        if transcript_session != session_id:
            return "raw transcript of batch %s belongs to session %r, the index records %r" % (
                batch_id,
                transcript_session,
                session_id,
            )
        if run_content is None:
            return "raw transcript of batch %s does not contain the reviewer run record" % batch_id
        if run_content.encode("utf-8") != (result_dir / batch["run"]).read_bytes():
            return "run record of batch %s is not the bytes written in its raw transcript" % batch_id
        try:
            run_value = json.loads(run_content)
        except json.JSONDecodeError:
            return "run record of batch %s is not valid JSON" % batch_id
        if not isinstance(run_value, dict):
            return "run record of batch %s must be a JSON object" % batch_id
        frozen_entry = frozen_by_id.get(batch_id) or {}
        if run_value.get("reviewer_run_id") != frozen_entry.get("reviewer_run_id"):
            return "run record of batch %s names reviewer_run_id %r, the frozen record names %r" % (
                batch_id,
                run_value.get("reviewer_run_id"),
                frozen_entry.get("reviewer_run_id"),
            )
        verdicts_content, _session, problem = _calibration_reconstruct_writes(raw_text, "verdicts.json")
        if problem:
            return "raw transcript of batch %s: %s" % (batch_id, problem)
        if verdicts_content is None:
            return "raw transcript of batch %s does not contain the reviewer verdicts" % batch_id
        if verdicts_content.encode("utf-8") != (result_dir / batch["verdicts"]).read_bytes():
            return "verdicts of batch %s are not the bytes written in its raw transcript" % batch_id
    return None


def _calibration_attestation_problem(facts: dict, result_value: dict) -> str | None:
    """Round-5 finding R5-P1-01: cross-check the attestation step record.

    The attestation proves the review → freeze → score order and names the
    frozen verdict/run bytes per batch.  The freeze/score timestamps must be
    strictly ordered, agree with the frozen verdict record and the calibration
    result, and every named byte hash must equal the bundled artefact.
    """
    result_dir = facts["dir"]
    roles = facts["roles"]
    batches = facts["batches"]
    try:
        attestation, _text = read_json_strict(result_dir / str(roles.get("attestation")))
        index, _text = read_json_strict(result_dir / str(roles.get("raw_records_index")))
        frozen, _text = read_json_strict(result_dir / str(roles.get("frozen_verdicts")))
    except InputError as error:
        return "bundled calibration attestation unreadable: %s" % error
    if not isinstance(attestation, dict):
        return "calibration attestation must be a JSON object"
    if not isinstance(index, dict) or not isinstance(frozen, dict):
        return "bundled calibration binding record must be a JSON object"
    steps = _as_list(attestation.get("steps"))
    if len(steps) != len(CALIBRATION_ATTESTATION_STEPS):
        return "attestation must carry the three ordered steps, found %d" % len(steps)
    by_order: dict[int, dict] = {}
    for step in steps:
        if not isinstance(step, dict):
            return "attestation step must be an object"
        order = step.get("order")
        if not isinstance(order, int) or isinstance(order, bool) or order not in {1, 2, 3}:
            return "attestation step order must be 1, 2 or 3, found %r" % (order,)
        if order in by_order:
            return "attestation repeats step order %d" % order
        expected_name = CALIBRATION_ATTESTATION_STEPS[order - 1]
        if step.get("step") != expected_name:
            return "attestation step %d must be %s, found %r" % (order, expected_name, step.get("step"))
        by_order[order] = step
    reviews = by_order[1]
    review_start = _calibration_timestamp(reviews.get("earliest_start"))
    review_end = _calibration_timestamp(reviews.get("latest_end"))
    if review_start is None or review_end is None:
        return "attestation reviewer step has a missing or invalid timestamp"
    if review_start > review_end:
        return "attestation reviewer step starts after it ends"
    frozen_at = _calibration_timestamp(by_order[2].get("created_at"))
    scored_at = _calibration_timestamp(by_order[3].get("started_at"))
    if frozen_at is None or scored_at is None:
        return "attestation freeze or score step has a missing or invalid timestamp"
    if frozen_at != _calibration_timestamp(frozen.get("created_at")):
        return "attestation freeze time differs from the frozen verdicts created_at"
    if scored_at != _calibration_timestamp(result_value.get("scored_at")):
        return "attestation score time differs from the calibration scored_at"
    if not review_end < frozen_at < scored_at:
        return "attestation times are not strictly ordered review < freeze < scoring"
    index_entries = [entry for entry in _as_list(index.get("batches")) if isinstance(entry, dict)]
    starts = [_calibration_timestamp(entry.get("started_at")) for entry in index_entries]
    ends = [_calibration_timestamp(entry.get("ended_at")) for entry in index_entries]
    if any(value is None for value in starts) or any(value is None for value in ends):
        return "raw record index batch times are missing or invalid"
    if len(starts) != len(batches):
        return "raw record index batch count differs from the bundled batches"
    if review_start != min(starts) or review_end != max(ends):
        return "attestation reviewer window differs from the raw record index"
    records = _as_list(by_order[2].get("frozen_verdict_records"))
    expected: dict[tuple[str, str], Path] = {}
    for batch in batches:
        expected[(batch["batch_id"], "verdicts.json")] = result_dir / batch["verdicts"]
        expected[(batch["batch_id"], "run.json")] = result_dir / batch["run"]
    seen: set[tuple[str, str]] = set()
    for record in records:
        if not isinstance(record, dict):
            return "attestation frozen record entry must be an object"
        batch_id = record.get("batch_id")
        file_value = record.get("file")
        if not isinstance(batch_id, str) or not isinstance(file_value, str):
            return "attestation frozen record must carry batch_id and file"
        key = (batch_id, file_value.replace("\\", "/").rsplit("/", 1)[-1])
        if key not in expected:
            return "attestation frozen record does not match a bundled batch: %s %s" % key
        if key in seen:
            return "attestation repeats frozen record %s %s" % key
        seen.add(key)
        actual = sha256_file(expected[key])
        if record.get("sha256") != actual:
            return "attestation frozen record hash of %s %s differs from the bundled file" % key
        if record.get("expected_sha256") != actual:
            return "attestation expected hash of %s %s differs from the bundled file" % key
        if record.get("matches") is not True:
            return "attestation frozen record %s %s is not marked as matching" % key
    if seen != set(expected):
        return "attestation frozen records do not cover exactly the six batches"
    return None


def _calibration_scoring_inputs_problem(facts: dict, result_value: dict) -> str | None:
    """Round-5 finding R5-P1-01: cross-check the scoring record's input hashes.

    ``metrics.json`` records the frozen-input, frozen-verdict and truth-map
    hashes used for scoring.  G3 compares those declarations with the bundled
    bytes and the frozen per-batch identities, so the scoring record cannot
    point at different evidence than the gate verifies.
    """
    result_dir = facts["dir"]
    roles = facts["roles"]
    batches = facts["batches"]
    try:
        metrics, _text = read_json_strict(result_dir / str(roles.get("metrics")))
        frozen, _text = read_json_strict(result_dir / str(roles.get("frozen_verdicts")))
    except InputError as error:
        return "bundled scoring record unreadable: %s" % error
    if not isinstance(metrics, dict) or not isinstance(frozen, dict):
        return "bundled scoring record must be a JSON object"
    if metrics.get("calibration_set_version") != result_value.get("calibration_set_version"):
        return "metrics calibration_set_version differs from the calibration result"
    if metrics.get("status") != "PASS_WITH_EVIDENCE":
        return "metrics status is not PASS_WITH_EVIDENCE"
    if _calibration_timestamp(metrics.get("scored_at")) != _calibration_timestamp(result_value.get("scored_at")):
        return "metrics scored_at differs from the calibration result"
    if metrics.get("dimension_agreement_denominator") != CALIBRATION_DENOMINATOR:
        return "metrics dimension_agreement_denominator must be %s" % CALIBRATION_DENOMINATOR
    if _as_dict(metrics.get("thresholds")) != CALIBRATION_THRESHOLDS:
        return "metrics thresholds differ from the frozen calibration thresholds"
    if _as_dict(metrics.get("sample_counts")) != _as_dict(result_value.get("sample_counts")):
        return "metrics sample_counts differ from the calibration result"
    declared_metrics = _as_dict(metrics.get("metrics"))
    result_metrics = _as_dict(result_value.get("metrics"))
    for key in ("defect_recall", "dimension_agreement", "clean_false_positive_rate", "clean_p0_false_positives"):
        left = declared_metrics.get(key)
        right = result_metrics.get(key)
        if not _is_number(left) or not _is_number(right) or abs(float(left) - float(right)) > 0.0001:
            return "metrics %s differs from the calibration result" % key
    checks = _as_dict(metrics.get("checks"))
    for key in (
        "all_samples_scored",
        "frozen_inputs_verified",
        "frozen_verdicts_verified",
        "raw_records_verified",
        "truth_map_verified",
        "frozen_before_scoring",
    ):
        if checks.get(key) is not True:
            return "metrics check %s is not true" % key
    inputs = _as_dict(metrics.get("inputs"))
    for field_name, role in (
        ("frozen_inputs_sha256", "frozen_inputs"),
        ("frozen_verdicts_sha256", "frozen_verdicts"),
        ("truth_map_sha256", "truth_map"),
        ("protocol_sha256", "protocol"),
        ("raw_records_index_sha256", "raw_records_index"),
    ):
        actual = sha256_file(result_dir / str(roles.get(role)))
        if inputs.get(field_name) != actual:
            return "metrics inputs %s differs from the bundled %s" % (field_name, role)
    if inputs.get("batch_count") != len(batches):
        return "metrics inputs batch_count differs from the bundled batches"
    declared_batches = _as_list(inputs.get("frozen_batch_hashes"))
    if len(declared_batches) != len(batches):
        return "metrics inputs carry %d frozen batch hashes, expected %d" % (len(declared_batches), len(batches))
    frozen_by_id: dict[str, dict] = {}
    for entry in _as_list(frozen.get("frozen_batches")):
        if isinstance(entry, dict) and isinstance(entry.get("batch_id"), str):
            frozen_by_id[entry["batch_id"]] = entry
    declared_by_id: dict[str, dict] = {}
    for entry in declared_batches:
        if not isinstance(entry, dict) or not isinstance(entry.get("batch_id"), str):
            return "metrics inputs frozen_batch_hashes entry must carry a batch_id"
        if entry["batch_id"] in declared_by_id:
            return "metrics inputs repeat batch %s" % entry["batch_id"]
        declared_by_id[entry["batch_id"]] = entry
    if set(declared_by_id) != {batch["batch_id"] for batch in batches}:
        return "metrics inputs frozen_batch_hashes do not cover exactly the bundled batches"
    for batch in batches:
        batch_id = batch["batch_id"]
        entry = declared_by_id[batch_id]
        frozen_entry = frozen_by_id.get(batch_id) or {}
        actual_verdicts = sha256_file(result_dir / batch["verdicts"])
        if entry.get("verdicts_sha256") != actual_verdicts:
            return "metrics inputs verdict hash of batch %s differs from the bundled verdicts" % batch_id
        if frozen_entry.get("verdicts_sha256") != actual_verdicts:
            return "frozen verdict hash of batch %s differs from the bundled verdicts" % batch_id
        if entry.get("reviewer_run_id") != frozen_entry.get("reviewer_run_id"):
            return "metrics inputs reviewer_run_id of batch %s differs from the frozen record" % batch_id
        if entry.get("input_tree_sha256") != frozen_entry.get("input_tree_sha256"):
            return "metrics inputs input_tree_sha256 of batch %s differs from the frozen record" % batch_id
        if entry.get("isolation_level") != frozen_entry.get("isolation_level"):
            return "metrics inputs isolation_level of batch %s differs from the frozen record" % batch_id
    return None


def _calibration_binding_problem(cycle: Cycle, report: dict, policy: dict) -> str | None:
    """Validate a Standard review report's calibration binding end to end.

    The round-4 re-check found that G3 trusted the ``calibration`` block of the
    review report and the declared sample counts.  Here the result file is
    parsed, its version/status/metrics are checked against the frozen contract,
    and the actual unique samples and evidence hash chain are recomputed from
    the bundle (R4-P1-01 / R4-P1-02).  Every failure is returned as a locatable
    reason for ``G3_STANDARD_CALIBRATION_REQUIRED``.
    """
    tier = str(policy.get("scope_tier"))
    required = _as_dict(policy.get("calibration_required_by_tier")).get(tier)
    if not required:
        return None
    calibration = _as_dict(report.get("calibration"))
    if calibration.get("status") != "PASS_WITH_EVIDENCE":
        return "calibration status is not PASS_WITH_EVIDENCE"
    set_version = calibration.get("calibration_set_version")
    if not isinstance(set_version, str) or not set_version:
        return "calibration_set_version is missing"
    evidence_ref = calibration.get("evidence_ref")
    if not isinstance(evidence_ref, str) or not is_safe_relpath(evidence_ref):
        return "evidence_ref must be a cycle-relative path"
    target = cycle.path / evidence_ref
    if not target.is_file():
        return "evidence file %s does not exist" % evidence_ref
    try:
        result_value, _text = read_json_strict(target)
    except InputError as error:
        return "evidence file unreadable: %s" % error
    if not isinstance(result_value, dict):
        return "calibration result must be a JSON object"
    if result_value.get("calibration_set_version") != set_version:
        return "calibration_set_version differs from the review report"
    if result_value.get("status") != "PASS_WITH_EVIDENCE":
        return "referenced calibration status is %r" % (result_value.get("status"),)
    if result_value.get("dimension_agreement_denominator") != CALIBRATION_DENOMINATOR:
        return "dimension_agreement_denominator must be %s" % CALIBRATION_DENOMINATOR
    thresholds = _as_dict(result_value.get("thresholds"))
    if thresholds != CALIBRATION_THRESHOLDS:
        return "thresholds differ from the frozen calibration thresholds"
    facts, bundle_problem = _calibration_bundle(cycle, result_value)
    if bundle_problem:
        return bundle_problem
    assert facts is not None
    if facts["version"] != set_version:
        return "bundle calibration_set_version differs from the review report"
    metrics_problem = _calibration_metrics_problem(facts, result_value, policy, tier)
    if metrics_problem:
        return metrics_problem
    frozen_problem = _calibration_frozen_problem(facts, result_value)
    if frozen_problem:
        return frozen_problem
    return None


def load_standard_adjudication(cycle: Cycle, threshold: float) -> tuple[dict | None, list[str]]:
    """Read and validate ``05-review/standard-adjudication.json``.

    The clarification keeps human arbitration as a decision record: it fixes
    the consensus method when the automated rules cannot converge, and it may
    not be used to lower the release threshold.
    """
    path = cycle.path / STANDARD_ADJUDICATION_FILE
    if not path.is_file():
        return None, []
    try:
        value, _text = read_json_strict(path)
    except InputError as error:
        return None, ["G3_STANDARD_ADJUDICATION_INVALID: %s" % error]
    if not isinstance(value, dict):
        return None, ["G3_STANDARD_ADJUDICATION_INVALID: %s must be a JSON object" % STANDARD_ADJUDICATION_FILE]
    problems: list[str] = []
    if value.get("decision") not in {"ACCEPT_CONSENSUS", "OVERRIDE_TO_HUMAN_SCORE"}:
        problems.append(
            "G3_STANDARD_ADJUDICATION_INVALID: decision must be ACCEPT_CONSENSUS or OVERRIDE_TO_HUMAN_SCORE"
        )
    if not isinstance(value.get("actor"), str) or not value.get("actor"):
        problems.append("G3_STANDARD_ADJUDICATION_INVALID: actor must be a non-empty string")
    if not isinstance(value.get("decided_at"), str) or not value.get("decided_at"):
        problems.append("G3_STANDARD_ADJUDICATION_INVALID: decided_at must be a timestamp string")
    rationale = value.get("rationale")
    if not isinstance(rationale, str) or not rationale.strip():
        problems.append("G3_STANDARD_ADJUDICATION_INVALID: rationale must be non-empty")
    evidence_ref = value.get("evidence_ref")
    if not isinstance(evidence_ref, str) or not evidence_ref or not is_safe_relpath(evidence_ref):
        problems.append("G3_STANDARD_ADJUDICATION_INVALID: evidence_ref must be a cycle-relative path")
    elif not (cycle.path / evidence_ref).is_file():
        problems.append("G3_STANDARD_ADJUDICATION_EVIDENCE_MISSING: %s" % evidence_ref)
    score = value.get("consensus_score")
    if not _is_number(score):
        problems.append("G3_STANDARD_ADJUDICATION_INVALID: consensus_score must be a number")
    elif float(score) < threshold:
        problems.append(
            "G3_STANDARD_ADJUDICATION_SCORE_BELOW_THRESHOLD: %.1f < %.1f" % (float(score), threshold)
        )
    return (value if not problems else None), problems


def _standard_g3(
    result: dict,
    cycle: Cycle,
    *,
    store: SchemaStore,
    request_id: str | None,
    policy: dict,
) -> dict:
    """P4-2: aggregate independent Standard blind reviews into a consensus.

    Eligibility and independence are checked first, then the score spread
    decides whether a third review or a human adjudication is required, and the
    consensus score is compared with the unchanged release threshold.
    """
    label = CYCLE_FILES["review"]
    all_blind_ids = {
        entry[0]
        for entry in review_entries(cycle)
        if entry[1].get("review_type") == "BLIND_REVIEW" and entry[2].get("review_type") == "BLIND_REVIEW"
    }
    entries, round_problems = current_standard_review_entries(cycle)
    for problem in round_problems:
        add_error(result, problem, file=label, field="review_round")
    if request_id is not None and request_id not in all_blind_ids:
        add_error(result, "G3_STANDARD_REVIEW_REQUEST_NOT_FOUND: %s" % request_id, file=label)
    if request_id is not None and request_id not in {entry[0] for entry in entries}:
        add_error(result, "G3_STANDARD_REVIEW_REQUEST_NOT_CURRENT: %s" % request_id, file=label)
    summaries: list[dict] = []
    for review_request_id, request, report in entries:
        summary = {
            "request_id": review_request_id,
            "reviewer_run_id": report.get("reviewer_run_id"),
            "verdict": report.get("verdict"),
            "scores_total": _report_total(report),
            "calibration_status": _as_dict(report.get("calibration")).get("status"),
            "independence_level": report.get("independence_level"),
            "blocking_findings": _blocking_finding_ids(report),
        }
        summaries.append(summary)
        check_review(
            result,
            cycle,
            review_request_id,
            store=store,
            require_blind=True,
            require_full_coverage=True,
        )
        calibration_problem = _calibration_binding_problem(cycle, report, policy)
        if calibration_problem:
            add_error(
                result,
                "G3_STANDARD_CALIBRATION_REQUIRED: %s %s" % (review_request_id, calibration_problem),
                file=label,
                field="calibration",
            )
        missing = [
            category
            for category in STANDARD_EXCLUDED_CATEGORIES
            if category not in _idset(request.get("excluded_input_categories"))
        ]
        if missing:
            add_error(
                result,
                "G3_STANDARD_REVIEW_INPUT_NOT_EXCLUDED: %s does not exclude %s"
                % (review_request_id, ", ".join(missing)),
                file=label,
                field="excluded_input_categories",
            )
    if len(entries) < 2:
        add_error(
            result,
            "G3_STANDARD_REVIEW_MISSING: at least two independent blind reviews are required, found %d"
            % len(entries),
            file=label,
        )
    run_ids = [summary["reviewer_run_id"] for summary in summaries if summary.get("reviewer_run_id")]
    if len(set(run_ids)) != len(run_ids):
        add_error(
            result,
            "G3_STANDARD_REVIEWS_NOT_INDEPENDENT: reviewer_run_id values must be distinct",
            file=label,
            field="reviewer_run_id",
        )
    threshold = policy.get("release_threshold")
    threshold_value = float(threshold) if _is_number(threshold) else 100.0
    delta_limit = policy.get("score_delta_third_review_threshold")
    delta_limit_value = float(delta_limit) if _is_number(delta_limit) else 5.0
    spread_limit = policy.get("score_spread_escalation_threshold")
    spread_limit_value = float(spread_limit) if _is_number(spread_limit) else 10.0
    totals = [summary["scores_total"] for summary in summaries if summary.get("scores_total") is not None]
    standard: dict = {"reviews": summaries, "threshold": threshold_value}
    verdicts = [summary.get("verdict") for summary in summaries]
    if any(verdict != "PASS" for verdict in verdicts):
        add_error(result, "G3_STANDARD_REVIEW_NOT_PASSED: %s" % sorted({str(item) for item in verdicts}), file=label)
    adjudication_required = False
    third_required = False
    method: str | None = None
    consensus: float | None = None
    if len(totals) >= 2:
        ordered = sorted(totals)
        delta = ordered[-1] - ordered[0]
        standard["delta"] = delta
        if delta > delta_limit_value:
            third_required = True
            if len(totals) < 3:
                add_error(
                    result,
                    "G3_STANDARD_THIRD_REVIEW_REQUIRED: total delta %.1f exceeds %.1f with only %d reviews"
                    % (delta, delta_limit_value, len(totals)),
                    file=label,
                )
        if len(totals) >= 3:
            spread = ordered[-1] - ordered[0]
            standard["spread"] = spread
            method = "MEDIAN"
            median_all = float(statistics.median(ordered))
            consensus = median_all
            # Clarification §3: after a third review the scores must converge.
            # Convergence means the spread stays within the escalation limit and
            # no round deviates from the median by more than the delta limit.
            max_deviation = max(abs(total - median_all) for total in ordered)
            standard["max_deviation"] = max_deviation
            converged = spread <= spread_limit_value and max_deviation <= delta_limit_value
            standard["converged"] = converged
            if not converged:
                adjudication_required = True
        elif not third_required:
            method = "MEAN"
            consensus = sum(ordered) / len(ordered)
        blocking_counts = [len(summary["blocking_findings"]) for summary in summaries]
        if any(count > 0 for count in blocking_counts) and any(count == 0 for count in blocking_counts):
            adjudication_required = True
    standard["third_review_required"] = third_required
    standard["adjudication_required"] = adjudication_required
    adjudication, problems = load_standard_adjudication(cycle, threshold_value)
    for condition in problems:
        add_error(result, condition, file=STANDARD_ADJUDICATION_FILE)
    if adjudication_required and adjudication is None:
        add_error(
            result,
            "G3_STANDARD_HUMAN_ADJUDICATION_REQUIRED: %s must record a valid human adjudication"
            % STANDARD_ADJUDICATION_FILE,
            file=label,
        )
    if adjudication is not None and not problems:
        method = "HUMAN"
        consensus = float(adjudication.get("consensus_score"))
        standard["adjudication"] = {
            "decision": adjudication.get("decision"),
            "actor": adjudication.get("actor"),
            "consensus_score": consensus,
        }
    if consensus is not None:
        standard["consensus_method"] = method
        standard["consensus_score"] = consensus
        if consensus < threshold_value:
            add_error(
                result,
                "G3_STANDARD_CONSENSUS_BELOW_THRESHOLD: %.1f < %.1f" % (consensus, threshold_value),
                file=label,
            )
    return standard


def gate_g3(result: dict, cycle: Cycle, *, store: SchemaStore, request_id: str | None = None) -> None:
    require_file(
        result,
        cycle,
        "requirements",
        "policy",
        "evidence",
        "claims",
        "gaps",
        "architecture",
        "scope",
        "map",
        "workflow",
        "manifest",
    )
    validate_schemas(
        result,
        cycle,
        store,
        "requirements",
        "policy",
        "evidence",
        "claims",
        "gaps",
        "architecture",
        "scope",
        "workflow",
        "manifest",
    )
    check_requirements(result, cycle)
    check_policy(result, cycle)
    check_execution_mode(result, cycle)
    check_scope(result, cycle)
    check_architecture(result, cycle)
    check_claims(result, cycle)
    check_map(result, cycle, store=store)
    check_manifest(result, cycle)
    check_workflow(result, cycle, Transitions())
    if not request_id and not cycle.reviews:
        from roadmap_reuse import REUSE_RECORD, inherited_g3

        if (cycle.path / REUSE_RECORD).is_file():
            try:
                inherited = inherited_g3(cycle, store)
            except (InputError, ValueError, TypeError, KeyError, OSError) as error:
                add_error(result, str(error), file=REUSE_RECORD)
                return
            if inherited is not None:
                result["data"].update(gate="G3", review=inherited)
                return
    policy = _as_dict(cycle.json.get("policy"))
    profile = policy.get("review_profile")
    if profile == "STANDARD_DUAL_REVIEW":
        standard = _standard_g3(result, cycle, store=store, request_id=request_id, policy=policy)
        result["data"]["review"] = {
            "request_id": request_id,
            "present": bool(standard["reviews"]),
            "verdict": "PASS" if standard.get("consensus_score") is not None else "MISSING",
            "standard": standard,
        }
    elif profile == "DEEP_SHARDED_DUAL_REVIEW":
        deep_summary = _deep_g3(result, cycle, store=store, policy=policy)
        result["data"]["review"] = {
            "request_id": request_id,
            "present": bool(deep_summary.get("present")),
            "verdict": "PASS" if deep_summary.get("ok") else "FAIL",
            "deep": deep_summary,
        }
    else:
        resolved_request = request_id or _blind_request_id(cycle)
        review = check_review(
            result,
            cycle,
            resolved_request,
            store=store,
            require_blind=True,
            require_full_coverage=True,
        )
        result["data"]["review"] = review
        if not review.get("present"):
            add_error(result, "G3_REVIEW_REPORT_REQUIRED", file=CYCLE_FILES["review"])
        elif review.get("verdict") != "PASS":
            add_error(
                result,
                "G3_REVIEW_NOT_PASSED: %s" % review.get("verdict"),
                file=CYCLE_FILES["review"],
            )
    result["data"]["gate"] = "G3"


# ---------------------------------------------------------------------------
# P5 Deep: shard plan, final text freeze, packages, adjudications, and G3
# ---------------------------------------------------------------------------

DEEP_PLAN_REL = "05-review/deep-shard-plan.json"
DEEP_PLAN_META_REL = "05-review/deep-shard-plan.metadata.json"
DEEP_PLAN_HISTORY_REL = "05-review/deep-shard-plan-history"
DEEP_FREEZE_REL = "05-review/final-text.freeze.json"
DEEP_FREEZE_HISTORY_REL = "05-review/final-text-history"
DEEP_PACKAGES_REL = "05-review/deep-packages"
DEEP_ADJUDICATIONS_REL = "05-review/deep-adjudications"


def _int_field(obj: Mapping[str, Any], key: str) -> int | None:
    value = obj.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def scope_kind(scope_payload: Any) -> str:
    if not isinstance(scope_payload, Mapping):
        raise DeepContractError("CONTRACT_INVALID", "review_scope must be an object")
    kind = scope_payload.get("kind")
    if kind not in ("SHARD", "GLOBAL"):
        raise DeepContractError("CONTRACT_INVALID", "review_scope.kind must be SHARD or GLOBAL")
    return kind


def scope_key(review_scope: Any) -> str:
    kind = scope_kind(review_scope)
    if kind == "GLOBAL":
        return "global"
    shard_id = review_scope.get("shard_id")
    if not isinstance(shard_id, str) or not shard_id:
        raise DeepContractError("CONTRACT_INVALID", "SHARD scope requires shard_id")
    return shard_id if shard_id.startswith("shard-") else "shard-" + shard_id


def scope_score(scores: Any, kind: str) -> Fraction:
    """Weighted scope score on the 0..100 scale: sum(W_d * s_d) / block denominator."""
    if kind not in BLOCK_DIMENSIONS:
        raise DeepContractError("CONTRACT_INVALID", "unknown scope kind %r" % kind)
    if not isinstance(scores, Mapping):
        raise DeepContractError("G3_DEEP_SCOPE_REPORT_INVALID", "scope_scores must be an object")
    total = Fraction(0)
    for name in BLOCK_DIMENSIONS[kind]:
        if name not in scores:
            raise DeepContractError(
                "G3_DEEP_SCOPE_REPORT_INVALID", "scope_scores missing dimension %s" % name
            )
        value = fraction(scores[name])
        if value < 0 or value > 100:
            raise DeepContractError(
                "G3_DEEP_SCOPE_REPORT_INVALID", "scope_scores.%s out of range" % name
            )
        total += DIMENSION_WEIGHTS[name] * value
    extra = set(scores) - set(BLOCK_DIMENSIONS[kind])
    if extra:
        raise DeepContractError(
            "G3_DEEP_SCOPE_REPORT_INVALID",
            "scope_scores contains dimensions outside %s block: %s" % (kind, sorted(extra)),
        )
    return total / SCOPE_DENOMINATOR[kind]


def aggregation_final(
    plan: Mapping[str, Any],
    shard_scope_scores: Mapping[str, Fraction],
    global_scope_value: Fraction,
) -> Fraction:
    """Exact release score: (48/100)*local + (52/100)*global."""
    shards = plan.get("shards") or []
    numerator_total = Fraction(0)
    for shard in shards:
        shard_id = shard.get("shard_id")
        canonical = shard_id if str(shard_id).startswith("shard-") else "shard-" + str(shard_id)
        score = shard_scope_scores.get(canonical)
        if score is None:
            score = shard_scope_scores.get(str(shard_id))
        if score is None:
            raise DeepContractError(
                "G3_DEEP_REPORTS_INSUFFICIENT", "shard %r has no consensus scope score" % shard_id
            )
        numerator_total += int(shard.get("weight_numerator", 0)) * score
    denominator = int((plan.get("aggregation") or {}).get("weight_denominator", 0) or 0)
    if denominator <= 0:
        denominator = sum(int(shard.get("weight_numerator", 0)) for shard in shards)
    if denominator <= 0:
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "weight_denominator must be positive")
    local = numerator_total / denominator
    return LOCAL_WEIGHT * local + GLOBAL_WEIGHT * global_scope_value


def risk_factor(value: Any) -> Decimal:
    if not isinstance(value, str) or not value:
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "risk_factor must be a decimal string")
    try:
        dec = Decimal(value)
    except InvalidOperation as exc:
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "risk_factor is not a decimal") from exc
    if not dec.is_finite():
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "risk_factor must be finite")
    if dec < RISK_MIN or dec > RISK_MAX:
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "risk_factor outside policy bounds")
    scaled = dec * 1_000_000
    if scaled != scaled.to_integral_value():
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "risk_factor must not exceed six decimal places"
        )
    return dec


def validate_aggregation_block(plan: Mapping[str, Any], policy: Mapping[str, Any] | None = None) -> None:
    aggregation = plan.get("aggregation")
    if not isinstance(aggregation, Mapping):
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "missing aggregation block")
    if aggregation.get("method") != APPROVED_DIMENSION_BLOCK:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "aggregation.method must be APPROVED_DIMENSION_BLOCK"
        )
    weights = aggregation.get("dimension_weights")
    if not isinstance(weights, Mapping) or dict(weights) != DIMENSION_WEIGHTS:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "dimension_weights differ from the approved block"
        )
    blocks = aggregation.get("block_dimensions")
    if not isinstance(blocks, Mapping):
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "missing block_dimensions")
    for kind, expected in BLOCK_DIMENSIONS.items():
        got = blocks.get(kind)
        if not isinstance(got, list) or tuple(got) != expected:
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID", "block_dimensions.%s differ from the approved block" % kind
            )
    if aggregation.get("scope_denominator") != SCOPE_DENOMINATOR:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "scope_denominator must be {SHARD: 48, GLOBAL: 52}"
        )
    if aggregation.get("release_threshold") != 90:
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "release_threshold must be 90")
    if aggregation.get("comparison") != EXACT_RATIONAL_COMPARISON:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "aggregation.comparison must be exact rational"
        )
    if aggregation.get("display_rounding") != HALF_UP_DISPLAY:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "aggregation.display_rounding must be HALF_UP_TENTH"
        )
    if aggregation.get("unreported_weight_policy") != INCOMPLETE_POLICY:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "unreported_weight_policy must be INCOMPLETE_NO_REALLOCATION"
        )
    if policy is not None:
        if policy.get("deep_dimension_weights_version") != WEIGHTS_VERSION:
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID",
                "policy deep_dimension_weights_version differs from the plan block",
            )
        try:
            weights_min = Decimal(str(policy.get("deep_shard_risk_factor_min", "0.1")))
            weights_max = Decimal(str(policy.get("deep_shard_risk_factor_max", "1.0")))
        except InvalidOperation as exc:
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID", "policy risk factor bounds are not decimal"
            ) from exc
        if not weights_min.is_finite() or not weights_max.is_finite() or weights_min <= 0 or weights_max < weights_min:
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID", "policy risk factor bounds are empty or reversed"
            )
        for shard in plan.get("shards") or []:
            rf = risk_factor(shard.get("risk_factor"))
            if rf < weights_min or rf > weights_max:
                raise DeepContractError(
                    "G3_DEEP_SHARD_PLAN_INVALID",
                    "risk_factor for %s is outside the policy bounds" % shard.get("shard_id"),
                )


def validate_plan_shards(
    plan: Mapping[str, Any], *, architecture: Mapping[str, Any] | None = None
) -> dict[str, Mapping[str, Any]]:
    shards = plan.get("shards")
    if not isinstance(shards, list) or not 3 <= len(shards) <= 8:
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "plan must contain 3..8 shards")
    arch_types: dict[str, str] = {}
    if isinstance(architecture, Mapping) and isinstance(architecture.get("nodes"), list):
        for node in architecture["nodes"]:
            if isinstance(node, Mapping) and isinstance(node.get("id"), str):
                arch_types[node["id"]] = str(node.get("type") or "")
    seen: dict[str, Mapping[str, Any]] = {}
    node_owner: dict[str, str] = {}
    for shard in shards:
        if not isinstance(shard, Mapping):
            raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "shard entry must be an object")
        shard_id = shard.get("shard_id")
        if not isinstance(shard_id, str) or not shard_id:
            raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "shard_id must be a non-empty string")
        if shard_id in seen:
            raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "duplicate shard_id %r" % shard_id)
        seen[shard_id] = shard
        count = _int_field(shard, "knowledge_point_count")
        if count is None or count < 1:
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID", "knowledge_point_count must be >= 1 for %s" % shard_id
            )
        nodes = shard.get("node_ids")
        if not isinstance(nodes, list) or not nodes:
            raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "node_ids must be non-empty")
        if len(set(nodes)) != len(nodes):
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID", "node_ids contain duplicates in %s" % shard_id
            )
        for node in nodes:
            if not isinstance(node, str) or not node:
                raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "node id must be a string")
            if node in node_owner:
                raise DeepContractError(
                    "G3_DEEP_SHARD_PLAN_INVALID",
                    "node %s appears in both %s and %s" % (node, node_owner[node], shard_id),
                )
            node_owner[node] = shard_id
        if arch_types:
            kp_in_shard = sum(1 for nid in nodes if arch_types.get(nid) == "knowledge_point")
            if count != kp_in_shard:
                raise DeepContractError(
                    "G3_DEEP_SHARD_PLAN_INVALID",
                    "knowledge_point_count (%d) must equal knowledge_point nodes (%d) in %s (excluding structural nodes)"
                    % (count, kp_in_shard, shard_id),
                )
        rf = risk_factor(shard.get("risk_factor"))
        numerator = _int_field(shard, "weight_numerator")
        expected = count * int(rf * 1_000_000)
        if numerator is None or numerator != expected:
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID",
                "weight_numerator must equal knowledge_point_count * int(risk_factor*1e6) for %s"
                % shard_id,
            )
        deps = shard.get("boundary_dependencies", [])
        if not isinstance(deps, list):
            raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "boundary_dependencies must be a list")
        for dep in deps:
            if not isinstance(dep, str) or not dep:
                raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "dependency must be a string")
    if arch_types and set(node_owner) != set(arch_types):
        missing = sorted(set(arch_types) - set(node_owner))
        extra = sorted(set(node_owner) - set(arch_types))
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID",
            "shard node_ids do not cover architecture nodes (missing=%s extra=%s)" % (missing, extra),
        )
    aggregation = plan.get("aggregation") or {}
    if aggregation.get("weight_denominator") != sum(
        int(shard.get("weight_numerator", 0)) for shard in shards
    ):
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "aggregation.weight_denominator must equal the sum of weights"
        )
    global_review = plan.get("global_review")
    if not isinstance(global_review, Mapping):
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "missing global_review block")
    checks = global_review.get("required_checks")
    if not isinstance(checks, list) or sorted(checks) != sorted(GLOBAL_CHECKS):
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "global_review.required_checks must list the five checks"
        )
    assigned = global_review.get("assigned_node_ids")
    if not isinstance(assigned, list) or set(assigned) != set(node_owner):
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID",
            "global_review.assigned_node_ids must equal the union of shard node ids",
        )
    for shard in shards:
        own = set(str(node) for node in shard.get("node_ids") or [])
        for dep in shard.get("boundary_dependencies") or []:
            if dep not in node_owner:
                raise DeepContractError(
                    "G3_DEEP_SHARD_PLAN_INVALID", "dependency %s is not a known node id" % dep
                )
            if dep in own:
                raise DeepContractError(
                    "G3_DEEP_SHARD_PLAN_INVALID",
                    "dependency %s must be owned by another shard" % dep,
                )
    return seen


def validate_plan(
    plan: Mapping[str, Any],
    policy: Mapping[str, Any] | None = None,
    *,
    architecture: Mapping[str, Any] | None = None,
) -> None:
    if plan.get("schema_version") != "1.5":
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "plan schema_version must be 1.5")
    validate_aggregation_block(plan, policy)
    validate_plan_shards(plan, architecture=architecture)
    hashes = plan.get("input_hashes")
    if not isinstance(hashes, Mapping):
        raise DeepContractError("G3_DEEP_SHARD_PLAN_INVALID", "missing input_hashes")
    for key in (
        "requirements_sha256",
        "architecture_sha256",
        "scope_sha256",
        "quality_policy_sha256",
        "learning_map_sha256",
        "final_text_freeze_sha256",
    ):
        value = hashes.get(key)
        if not isinstance(value, str) or not is_sha256(value):
            raise DeepContractError(
                "G3_DEEP_SHARD_PLAN_INVALID", "input_hashes.%s must be a sha256 string" % key
            )
    if "shard_plan_sha256" in hashes:
        raise DeepContractError(
            "G3_DEEP_SHARD_PLAN_INVALID", "input_hashes must not contain a self-referential plan hash"
        )
    binding = plan.get("g1_binding")
    if not isinstance(binding, Mapping):
        raise DeepContractError("G3_DEEP_GATE_DECISION_MISSING", "missing g1_binding")
    for key in (
        "confirmation_evidence_ref",
        "confirmed_at",
        "quality_policy_sha256",
        "policy_version",
    ):
        if not isinstance(binding.get(key), str) or not binding[key]:
            raise DeepContractError("G3_DEEP_GATE_DECISION_MISSING", "g1_binding.%s is required" % key)
    for key in ("deep_report_scope_min_enabled", "deep_scope_consensus_min_enabled"):
        if not isinstance(binding.get(key), bool):
            raise DeepContractError("G3_DEEP_GATE_DECISION_MISSING", "g1_binding.%s must be boolean" % key)
    approvals = plan.get("approval_hashes")
    if not isinstance(approvals, Mapping):
        raise DeepContractError("G3_DEEP_APPROVAL_MISSING", "missing approval_hashes")
    for key in (
        "architecture_request_sha256",
        "architecture_report_sha256",
        "architecture_sha256",
        "scope_sha256",
    ):
        value = approvals.get(key)
        if not isinstance(value, str) or not is_sha256(value):
            raise DeepContractError(
                "G3_DEEP_APPROVAL_MISSING", "approval_hashes.%s must be a sha256 string" % key
            )


def validate_g1_binding(
    binding: Mapping[str, Any],
    policy: Mapping[str, Any],
    *,
    requirements: Mapping[str, Any] | None = None,
) -> list[dict[str, str]]:
    problems: list[dict[str, str]] = []
    for key in ("deep_report_scope_min_enabled", "deep_scope_consensus_min_enabled"):
        if not isinstance(policy.get(key), bool) or not isinstance(binding.get(key), bool):
            problems.append(
                {"code": "G3_DEEP_GATE_DECISION_MISSING", "detail": "%s decision boolean is missing" % key}
            )
        elif binding.get(key) != policy.get(key):
            problems.append(
                {
                    "code": "G3_DEEP_G1_BINDING_MISMATCH",
                    "detail": "g1_binding.%s differs from the frozen policy" % key,
                }
            )
    if not policy.get("_quality_policy_sha256"):
        problems.append(
            {
                "code": "G3_DEEP_G1_BINDING_MISMATCH",
                "detail": "cycle root quality-policy.json bytes unavailable (bypass files are ignored)",
            }
        )
    elif binding.get("quality_policy_sha256") != policy.get("_quality_policy_sha256"):
        problems.append(
            {
                "code": "G3_DEEP_G1_BINDING_MISMATCH",
                "detail": "g1_binding.quality_policy_sha256 differs from cycle root quality-policy.json bytes",
            }
        )
    if binding.get("policy_version") != policy.get("policy_version"):
        problems.append(
            {
                "code": "G3_DEEP_G1_BINDING_MISMATCH",
                "detail": "g1_binding.policy_version differs from quality-policy.json",
            }
        )
    if isinstance(requirements, Mapping):
        conf = requirements.get("confirmation")
        if not isinstance(conf, Mapping) or conf.get("decision") != "ACCEPTED":
            problems.append(
                {
                    "code": "G3_DEEP_GATE_DECISION_MISSING",
                    "detail": "requirements.confirmation ACCEPTED decision is missing",
                }
            )
        else:
            if conf.get("confirmed_at") and binding.get("confirmed_at") != conf.get("confirmed_at"):
                problems.append(
                    {
                        "code": "G3_DEEP_G1_BINDING_MISMATCH",
                        "detail": "g1_binding.confirmed_at differs from requirements.confirmation",
                    }
                )
            if conf.get("evidence_ref") and binding.get("confirmation_evidence_ref") != conf.get("evidence_ref"):
                problems.append(
                    {
                        "code": "G3_DEEP_G1_BINDING_MISMATCH",
                        "detail": "g1_binding.confirmation_evidence_ref differs from requirements.confirmation",
                    }
                )
            conf_hashes = conf.get("input_hashes")
            if isinstance(conf_hashes, Mapping) and conf_hashes.get("quality_policy_sha256"):
                if conf_hashes["quality_policy_sha256"] != policy.get("_quality_policy_sha256"):
                    problems.append(
                        {
                            "code": "G3_DEEP_G1_BINDING_MISMATCH",
                            "detail": "requirements.confirmation quality_policy_sha256 differs from cycle root policy",
                        }
                    )
    return problems


def validate_freeze_record(
    record: Mapping[str, Any], learning_map_bytes: bytes, *, for_g3: bool = False
) -> None:
    if record.get("status") != "FROZEN":
        raise DeepContractError(
            "G3_DEEP_FINAL_TEXT_NOT_FROZEN" if for_g3 else "DEEP_FINAL_TEXT_NOT_FROZEN",
            "final text freeze status must be FROZEN",
        )
    digest = hashlib.sha256(learning_map_bytes).hexdigest()
    stale_code = "G3_DEEP_FINAL_TEXT_STALE" if for_g3 else "DEEP_FINAL_TEXT_STALE"
    if record.get("learning_map_sha256") != digest:
        raise DeepContractError(stale_code, "freeze record does not match current learning map bytes")
    if record.get("learning_map_bytes") != len(learning_map_bytes):
        raise DeepContractError(stale_code, "freeze record byte count does not match")


def package_payload_sha256(package: Mapping[str, Any]) -> str:
    payload = {
        key: value
        for key, value in package.items()
        if key not in ("package_payload_sha256", "payload_sha256")
    }
    return hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def package_path(base: Any, key: str, plan_sha256: str) -> Path:
    if len(plan_sha256) < 12:
        raise DeepContractError("CONTRACT_INVALID", "plan_sha256 must be at least 12 characters")
    return Path(base) / key / plan_sha256[:12] / "package.json"


def adjudication_path(base: Any, key: str, plan_sha256: str) -> Path:
    if len(plan_sha256) < 12:
        raise DeepContractError("CONTRACT_INVALID", "plan_sha256 must be at least 12 characters")
    return Path(base) / key / (plan_sha256[:12] + ".json")


def validate_adjudication(
    adjudication: Mapping[str, Any],
    *,
    scope: str,
    plan_sha256: str,
    freeze_sha256: str,
    learning_map_sha256: str,
    package_payload_sha256_value: str,
    package_file_sha256_value: str | None = None,
    expected_request_hashes: Mapping[str, str] | None = None,
    expected_report_hashes: Mapping[str, str] | None = None,
    release_threshold: Fraction = RELEASE_THRESHOLD,
    for_g3: bool = False,
) -> None:
    stale_code = "G3_DEEP_ADJUDICATION_STALE" if for_g3 else "DEEP_ADJUDICATION_CONFLICT"
    expected = {
        "scope": scope,
        "plan_sha256": plan_sha256,
        "final_text_freeze_sha256": freeze_sha256,
        "learning_map_sha256": learning_map_sha256,
        "package_payload_sha256": package_payload_sha256_value,
    }
    for key, value in expected.items():
        if adjudication.get(key) != value:
            raise DeepContractError(
                stale_code, "adjudication.%s does not match the bound artifacts" % key
            )
    if package_file_sha256_value is not None and adjudication.get("package_file_sha256") is not None:
        if adjudication.get("package_file_sha256") != package_file_sha256_value:
            raise DeepContractError(stale_code, "adjudication.package_file_sha256 does not match package file")
    if expected_request_hashes is not None and isinstance(adjudication.get("request_sha256"), list):
        rids = adjudication.get("request_ids") or []
        req_shas = adjudication.get("request_sha256") or []
        if len(rids) != len(req_shas):
            raise DeepContractError(stale_code, "adjudication.request_sha256 length mismatch")
        for rid, rsha in zip(rids, req_shas):
            if rid in expected_request_hashes and expected_request_hashes[rid] != rsha:
                raise DeepContractError(stale_code, "adjudication request_sha256 stale for %s" % rid)
    if expected_report_hashes is not None and isinstance(adjudication.get("report_sha256"), list):
        rids = adjudication.get("request_ids") or []
        rep_shas = adjudication.get("report_sha256") or []
        if len(rids) == len(rep_shas):
            for rid, rsha in zip(rids, rep_shas):
                if rid in expected_report_hashes and expected_report_hashes[rid] != rsha:
                    raise DeepContractError(stale_code, "adjudication report_sha256 stale for %s" % rid)
    decision = adjudication.get("decision")
    if decision not in ("HUMAN", "MEAN", "MEDIAN", "ACCEPT_CONSENSUS", "OVERRIDE_TO_HUMAN_SCORE"):
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "adjudication.decision must be ACCEPT_CONSENSUS/OVERRIDE_TO_HUMAN_SCORE/HUMAN/MEAN/MEDIAN",
        )
    score = ratio_fraction(adjudication.get("scope_score"))
    if score < 0 or score > 100:
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "adjudication scope_score out of range")
    is_human = decision in ("HUMAN", "ACCEPT_CONSENSUS", "OVERRIDE_TO_HUMAN_SCORE") or (
        adjudication.get("consensus_method") == "HUMAN"
    )
    if is_human and not passes_release_threshold(score, release_threshold):
        raise DeepContractError(
            "G3_DEEP_HUMAN_ADJUDICATION_REQUIRED" if for_g3 else "DEEP_ADJUDICATION_BELOW_THRESHOLD",
            "HUMAN adjudication score %s is below release threshold 90" % display_value(score),
        )


def expected_package_payload(plan: Mapping[str, Any], scope_kind_value: str, scope_ref: Any) -> dict[str, Any]:
    """Deterministic package payload: the exact reviewed material, no host paths."""
    payload: dict[str, Any] = {
        "kind": "DEEP_REVIEW_PACKAGE",
        "schema_version": "1.0",
        "review_scope": {"kind": scope_kind_value},
        "plan_sha256": hashlib.sha256(canonical_json_bytes(plan)).hexdigest(),
        "input_hashes": dict(plan.get("input_hashes") or {}),
    }
    if scope_kind_value == "SHARD":
        payload["shard_id"] = scope_ref
        payload["reviewed_node_ids"] = list(
            (next((s for s in plan.get("shards", []) if s.get("shard_id") == scope_ref), {})).get(
                "node_ids", []
            )
        )
    else:
        payload["global_checks"] = list(GLOBAL_CHECKS)
    return payload


def finding_fingerprint(finding: Mapping[str, Any]) -> str:
    """Stable cross-report P0/P1 fingerprint (§4.2 item 6; D-NEG-57)."""
    node_id = str(finding.get("node_id") or "")
    claim_text = str(
        finding.get("claim_text")
        or finding.get("claim_text_normalized")
        or finding.get("problem")
        or finding.get("description")
        or finding.get("summary")
        or ""
    )
    category = str(finding.get("category") or finding.get("dimension") or finding.get("finding_type") or "")
    raw = "%s|%s|%s" % (node_id, normalize_text(claim_text), category)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def detect_p0_p1_divergence(reports: Sequence[Mapping[str, Any]]) -> list[str]:
    """Return fingerprints where one report flags P0/P1 while another flags P2 or omits it."""
    if len(reports) < 2:
        return []
    per_report: list[dict[str, str]] = []
    all_fps: set[str] = set()
    for report in reports:
        mapping: dict[str, str] = {}
        for finding in report.get("findings") or []:
            if not isinstance(finding, Mapping):
                continue
            sev = str(finding.get("severity") or "")
            if sev not in ("P0", "P1", "P2"):
                continue
            fp = finding_fingerprint(finding)
            all_fps.add(fp)
            if fp not in mapping or sev in ("P0", "P1"):
                mapping[fp] = sev
        per_report.append(mapping)
    divergent: list[str] = []
    for fp in sorted(all_fps):
        has_blocking = any(m.get(fp) in ("P0", "P1") for m in per_report)
        has_nonblocking_or_absent = any(m.get(fp) not in ("P0", "P1") for m in per_report)
        if has_blocking and has_nonblocking_or_absent:
            divergent.append(fp)
    return divergent


def derive_deep_architecture_approval(
    pairs: Sequence[Mapping[str, Any]],
    *,
    actual_arch_sha: str | None = None,
    actual_scope_sha: str | None = None,
    for_g3: bool = False,
) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """Single shared C-approval derivation rule (§4.1 item 5): latest accepted_at + request_id asc; FAIL never falls back."""
    code_missing = "G3_DEEP_APPROVAL_MISSING" if for_g3 else "DEEP_PLAN_APPROVAL_MISSING"
    code_not_pass = "G3_DEEP_APPROVAL_NOT_PASS" if for_g3 else "DEEP_PLAN_APPROVAL_NOT_PASS"
    code_stale = "G3_DEEP_APPROVAL_STALE" if for_g3 else "DEEP_PLAN_APPROVAL_STALE"
    candidates: list[tuple[str, str, Mapping[str, Any]]] = []
    for item in pairs:
        req = item.get("request") or {}
        rep = item.get("report") or {}
        if req.get("review_type") != "ARCHITECTURE_REVIEW":
            continue
        acc = item.get("acceptance")
        if not isinstance(acc, Mapping) or acc.get("decision") != "ACCEPTED":
            continue
        accepted_at = str(acc.get("accepted_at") or rep.get("created_at") or "")
        candidates.append((accepted_at, str(item.get("request_id") or ""), item))
    if not candidates:
        return None, _problem(code_missing, "no accepted architecture review (C) record found")
    candidates.sort(key=lambda entry: (entry[0], entry[1]))
    accepted_at, rid, latest = candidates[-1]
    acc = latest.get("acceptance") if isinstance(latest.get("acceptance"), Mapping) else {}
    verdict = (acc.get("report_verdict") or acc.get("verdict") or (latest.get("report") or {}).get("verdict"))
    if verdict != "PASS":
        return None, _problem(
            code_not_pass,
            "latest accepted architecture review %s has verdict %r (no fallback to older PASS)" % (rid, verdict),
        )
    req_hashes = (latest.get("request") or {}).get("input_hashes") or {}
    arch_sha = req_hashes.get("architecture_sha256")
    scope_sha = req_hashes.get("scope_sha256")
    if actual_arch_sha is not None and arch_sha != actual_arch_sha:
        return None, _problem(
            code_stale,
            "latest architecture approval %s binds stale architecture_sha256" % rid,
        )
    if actual_scope_sha is not None and scope_sha != actual_scope_sha:
        return None, _problem(
            code_stale,
            "latest architecture approval %s binds stale scope_sha256" % rid,
        )
    return {
        "request_id": rid,
        "request_sha256": latest.get("request_sha256"),
        "report_sha256": latest.get("report_sha256"),
        "architecture_sha256": arch_sha,
        "scope_sha256": scope_sha,
        "accepted_at": accepted_at,
    }, None


def _problem(code: str, detail: str) -> dict[str, str]:
    return {"code": code, "detail": detail}


def _report_scope(report: Mapping[str, Any]) -> tuple[str, str] | None:
    scope = report.get("review_scope")
    if not isinstance(scope, Mapping):
        return None
    try:
        kind = scope_kind(scope)
        key = scope_key(scope)
    except DeepContractError:
        return None
    return kind, key


def _integration_problems(report: Mapping[str, Any]) -> list[dict[str, str]]:
    checks = report.get("integration_checks")
    if not isinstance(checks, list):
        return [_problem("G3_DEEP_GLOBAL_CHECK_FAILED", "global report lacks integration_checks")]
    problems: list[dict[str, str]] = []
    seen: dict[str, str] = {}
    for item in checks:
        if not isinstance(item, Mapping):
            problems.append(_problem("G3_DEEP_GLOBAL_CHECK_FAILED", "integration check must be an object"))
            continue
        check_id = item.get("check_id")
        status = item.get("status")
        if not isinstance(check_id, str) or not check_id:
            problems.append(_problem("G3_DEEP_GLOBAL_CHECK_FAILED", "integration check_id missing"))
            continue
        if check_id in seen:
            problems.append(
                _problem("G3_DEEP_GLOBAL_CHECK_FAILED", "duplicate integration check %s" % check_id)
            )
        seen[check_id] = str(status)
        if status != "PASS":
            problems.append(
                _problem("G3_DEEP_GLOBAL_CHECK_FAILED", "integration check %s is %s" % (check_id, status))
            )
    for required in GLOBAL_CHECKS:
        if required not in seen:
            problems.append(
                _problem("G3_DEEP_GLOBAL_CHECK_FAILED", "integration check %s is missing" % required)
            )
    return problems


def _consensus_vector(
    values: Sequence[Mapping[str, Any]], kind: str
) -> tuple[dict[str, Fraction], Fraction]:
    dimensions: dict[str, Fraction] = {}
    for name in BLOCK_DIMENSIONS[kind]:
        dimensions[name] = median([fraction(item[name]) for item in values])
    return dimensions, scope_score(dimensions, kind)


def _converge_scope_scores(
    scores: Sequence[Fraction],
    raw_scope_vectors: Sequence[Mapping[str, Any]] | None = None,
    kind: str = "SHARD",
) -> tuple[Fraction | None, str, list[dict[str, str]]]:
    """Return (consensus, method, problems) using the frozen convergence rules."""
    if len(scores) < 2:
        return None, "", [
            _problem(
                "G3_DEEP_REPORTS_INSUFFICIENT",
                "a scope needs at least two PASS reports",
            )
        ]
    spread = max(scores) - min(scores)
    if spread <= 5 and len(scores) == 2:
        return mean(scores), "MEAN", []
    if len(scores) == 2:
        return None, "", [
            _problem(
                "G3_DEEP_THIRD_ROUND_INCOMPLETE",
                "two PASS reports diverge by more than 5 points; a third blind review is required",
            )
        ]
    median_value = median(scores)
    overall = max(scores) - min(scores)
    deviation = max(abs(value - median_value) for value in scores)
    if overall <= 10 and deviation <= 5:
        if raw_scope_vectors:
            _, vec_score = _consensus_vector(raw_scope_vectors, kind)
            return vec_score, "MEDIAN", []
        return median_value, "MEDIAN", []
    return None, "", [
        _problem(
            "G3_DEEP_HUMAN_ADJUDICATION_REQUIRED",
            "three PASS reports did not converge within the frozen tolerance",
        )
    ]


def _review_totals(reports: Sequence[Mapping[str, Any]], kind: str) -> list[Fraction]:
    totals: list[Fraction] = []
    for report in reports:
        if report.get("scores") is not None:
            raise DeepContractError("G3_DEEP_SCOPE_REPORT_INVALID", "Deep A/B report scores must be null")
        computed = scope_score(report.get("scope_scores"), kind)
        if report.get("scope_score") is not None:
            declared = ratio_fraction(report.get("scope_score"))
            if declared != computed:
                raise DeepContractError(
                    "G3_DEEP_SCOPE_REPORT_INVALID",
                    "report declared scope_score %s differs from recomputed %s"
                    % (display_value(declared), display_value(computed)),
                )
        totals.append(computed)
    return totals


def deep_g3(cycle_data: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate the 8-step Deep G3 contract (§4.6) on loaded cycle data."""
    problems: list[dict[str, str]] = []
    data: dict[str, Any] = {"present": False, "shards": {}, "problems": problems}
    policy = cycle_data.get("policy") or {}

    # Step 4a (highest-priority pending gate when present)
    pending_info = cycle_data.get("pending") or {}
    if pending_info.get("acceptance"):
        problems.append(
            _problem(
                "G3_DEEP_ACCEPTANCE_STALE",
                "DEEP_ACCEPTANCE_MISMATCH: unresolved Deep acceptance pending transaction",
            )
        )
        return data
    if pending_info.get("binding") or pending_info.get("root"):
        problems.append(
            _problem(
                "G3_DEEP_ACCEPTANCE_STALE",
                "DEEP_CURRENT_BINDING_FAILED: unresolved ordinary binding/root pending transaction",
            )
        )
        return data

    # Step 1: Plan & manifest
    plan = cycle_data.get("plan")
    if not isinstance(plan, Mapping):
        problems.append(_problem("G3_DEEP_SHARD_PLAN_INVALID", "deep shard plan is missing"))
        return data
    plan_sha256 = cycle_data.get("plan_sha256") or ""
    data["present"] = True
    data["plan_sha256"] = plan_sha256
    architecture = cycle_data.get("architecture")
    try:
        validate_plan(plan, policy, architecture=architecture if isinstance(architecture, Mapping) else None)
    except DeepContractError as exc:
        problems.append(exc.as_problem())

    # Step 2: Final text freeze
    freeze = cycle_data.get("freeze")
    if not isinstance(freeze, Mapping):
        problems.append(_problem("G3_DEEP_FINAL_TEXT_NOT_FROZEN", "final text freeze record is missing"))
    else:
        learning_map = cycle_data.get("learning_map") or {}
        if not isinstance(learning_map.get("bytes"), bytes) or not isinstance(learning_map.get("sha256"), str):
            problems.append(_problem("G3_DEEP_FINAL_TEXT_NOT_FROZEN", "learning map bytes are unavailable"))
        else:
            try:
                validate_freeze_record(freeze, learning_map["bytes"], for_g3=True)
            except DeepContractError as exc:
                problems.append(exc.as_problem())

    # Step 3: G1 binding
    binding = plan.get("g1_binding")
    requirements = cycle_data.get("requirements")
    if isinstance(binding, Mapping):
        problems.extend(
            validate_g1_binding(
                binding, policy, requirements=requirements if isinstance(requirements, Mapping) else None
            )
        )
    else:
        problems.append(_problem("G3_DEEP_GATE_DECISION_MISSING", "plan is missing g1_binding"))

    # Step 4b/4c/9: acceptance records, commit chain, current-binding, and C approval
    for issue in cycle_data.get("acceptance_problems") or []:
        problems.append(_problem("G3_DEEP_ACCEPTANCE_STALE", "DEEP_ACCEPTANCE_MISMATCH: %s" % issue))
    for issue in cycle_data.get("binding_problems") or []:
        problems.append(_problem("G3_DEEP_ACCEPTANCE_STALE", "DEEP_CURRENT_BINDING_FAILED: %s" % issue))

    actual = cycle_data.get("actual_input_hashes") or {}
    approvals = plan.get("approval_hashes") or {}
    approval = cycle_data.get("architecture_approval")
    approval_problem = cycle_data.get("architecture_approval_problem")
    if approval_problem is not None:
        problems.append(approval_problem)
    elif not isinstance(approval, Mapping):
        problems.append(_problem("G3_DEEP_APPROVAL_MISSING", "no PASS architecture review is available"))
    else:
        for plan_key, approval_key in (
            ("architecture_request_sha256", "request_sha256"),
            ("architecture_report_sha256", "report_sha256"),
            ("architecture_sha256", "architecture_sha256"),
            ("scope_sha256", "scope_sha256"),
        ):
            if approvals.get(plan_key) != approval.get(approval_key):
                problems.append(
                    _problem(
                        "G3_DEEP_PLAN_STALE",
                        "plan approval_hashes.%s does not match the latest PASS architecture review" % plan_key,
                    )
                )

    plan_hashes = plan.get("input_hashes") or {}
    for key in (
        "requirements_sha256",
        "architecture_sha256",
        "scope_sha256",
        "quality_policy_sha256",
        "learning_map_sha256",
        "final_text_freeze_sha256",
    ):
        expected = actual.get(key)
        if expected is not None and plan_hashes.get(key) != expected:
            problems.append(_problem("G3_DEEP_PLAN_STALE", "plan input hash %s is stale" % key))
    freeze_sha = cycle_data.get("freeze_sha256")
    if freeze_sha is not None and plan_hashes.get("final_text_freeze_sha256") != freeze_sha:
        problems.append(_problem("G3_DEEP_PLAN_STALE", "plan input hash final_text_freeze_sha256 is stale"))

    # Step 5: Expected package payloads & outer package map
    expected_packages: dict[str, str] = {}
    if cycle_data.get("plan_bytes"):
        for shard in plan.get("shards") or []:
            sid = shard.get("shard_id")
            key = sid if str(sid).startswith("shard-") else "shard-" + str(sid)
            expected_packages[key] = package_payload_sha256(expected_package_payload(plan, "SHARD", sid))
        expected_packages["global"] = package_payload_sha256(expected_package_payload(plan, "GLOBAL", None))
    package_file_hashes: Mapping[str, str] = cycle_data.get("package_file_hashes") or {}

    # Step 6: Group reports, check profile/scope, qualification, coverage, global checks, P0/P1 divergence
    reviews = [item for item in (cycle_data.get("reviews") or []) if isinstance(item, Mapping)]
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for item in reviews:
        req = item.get("request")
        report = item.get("report")
        if not isinstance(report, Mapping):
            continue
        if report.get("review_type") != "BLIND_REVIEW":
            continue
        if isinstance(req, Mapping):
            if (
                req.get("review_profile") != report.get("review_profile")
                or req.get("review_scope") != report.get("review_scope")
                or req.get("shard_id") != report.get("shard_id")
                or "package_files" in report
            ):
                problems.append(
                    _problem(
                        "REVIEW_REPORT_PROFILE_MISMATCH",
                        "request and report profile/scope mismatch for %s" % item.get("request_id"),
                    )
                )
                continue
        scope = _report_scope(report)
        if scope is None:
            problems.append(
                _problem(
                    "G3_DEEP_SCOPE_REPORT_INVALID",
                    "report %s lacks a valid review_scope" % item.get("request_id"),
                )
            )
            continue
        grouped.setdefault(scope[1], []).append(item)

    arch_types: dict[str, str] = {}
    if isinstance(architecture, Mapping) and isinstance(architecture.get("nodes"), list):
        for node in architecture["nodes"]:
            if isinstance(node, Mapping) and isinstance(node.get("id"), str):
                arch_types[node["id"]] = str(node.get("type") or "")

    shard_node_map: dict[str, set[str]] = {}
    required_keys: list[str] = []
    for shard in plan.get("shards") or []:
        sid = str(shard.get("shard_id"))
        key = sid if sid.startswith("shard-") else "shard-" + sid
        required_keys.append(key)
        shard_node_map[key] = set(str(n) for n in (shard.get("node_ids") or []))
    required_keys.append("global")
    all_plan_nodes = set(str(n) for n in ((plan.get("global_review") or {}).get("assigned_node_ids") or []))

    enforce_qual = bool(cycle_data.get("enforce_qualification", False))
    enforce_cov = bool(cycle_data.get("enforce_coverage", False))

    for key in required_keys:
        present = grouped.get(key) or []
        passed = [
            item
            for item in present
            if isinstance(item.get("report"), Mapping) and item["report"].get("verdict") == "PASS"
        ]
        # Detect pending third-round request without PASS/report (D-NEG-43)
        unaccepted_third = [
            item
            for item in present
            if item.get("review_round") == 3
            and (not isinstance(item.get("report"), Mapping) or item["report"].get("verdict") != "PASS")
        ]
        data["shards"][key] = {"reports": len(present), "passed": len(passed)}
        if unaccepted_third:
            problems.append(
                _problem("G3_DEEP_THIRD_ROUND_INCOMPLETE", "scope %s round-3 review lacks accepted PASS report" % key)
            )
        if len(passed) < 2:
            problems.append(
                _problem(
                    "G3_DEEP_REPORTS_INSUFFICIENT",
                    "scope %s requires at least 2 PASS reports (found %d)" % (key, len(passed)),
                )
            )
            continue

        kind = "GLOBAL" if key == "global" else "SHARD"
        expected_payload = expected_packages.get(key)
        expected_nodes = all_plan_nodes if kind == "GLOBAL" else shard_node_map.get(key, set())

        # Qualification & independence check (§4.2 item 4; D-NEG-35)
        run_ids: list[str] = []
        for item in passed:
            report = item["report"]
            rid = item.get("request_id")
            if expected_payload is not None and report.get("package_payload_sha256") != expected_payload:
                problems.append(
                    _problem(
                        "G3_DEEP_PACKAGE_STALE",
                        "scope %s report %s payload hash differs from the reviewed package" % (key, rid),
                    )
                )
            if item.get("package_problem"):
                problems.append(_problem("G3_DEEP_PACKAGE_STALE", str(item["package_problem"])))
            run_id = report.get("reviewer_run_id")
            if isinstance(run_id, str) and run_id:
                run_ids.append(run_id)
            if enforce_qual:
                if (
                    report.get("execution_mode") != "PRODUCTION"
                    or report.get("independence_level") != "LEVEL_A"
                    or report.get("attestation_level") not in ("ATTESTED_BY_HOST", "HOST_LOGGED")
                    or not isinstance(report.get("run_evidence_ref"), str)
                    or not str(report.get("run_evidence_ref")).strip()
                ):
                    problems.append(
                        _problem(
                            "G3_DEEP_QUALIFICATION_INVALID",
                            "scope %s report %s fails PRODUCTION/LEVEL_A/attestation/run_evidence_ref qualification"
                            % (key, rid),
                        )
                    )
        if enforce_qual and len(set(run_ids)) != len(passed):
            problems.append(
                _problem(
                    "G3_DEEP_QUALIFICATION_INVALID",
                    "scope %s reports do not have distinct reviewer_run_id values" % key,
                )
            )

        # Assigned & checked coverage (§4.2 item 3; D-NEG-28..32, 56)
        if enforce_cov:
            checked_counts: dict[str, int] = {}
            union_checked: set[str] = set()
            for item in passed:
                report = item["report"]
                req = item.get("request") or {}
                rid = item.get("request_id")
                assigned_req = set(str(n) for n in (req.get("assigned_node_ids") or []))
                if expected_nodes and assigned_req and not assigned_req.issubset(expected_nodes):
                    problems.append(
                        _problem(
                            "G3_DEEP_SCOPE_REPORT_INVALID",
                            "scope %s request %s assigned_node_ids escape scope" % (key, rid),
                        )
                    )
                audit = report.get("claim_coverage_audit") or {}
                assigned_rep = set(str(n) for n in (audit.get("assigned_node_ids") or []))
                checked_rep = set(str(n) for n in (audit.get("checked_node_ids") or []))
                if assigned_rep and not assigned_rep.issubset(checked_rep):
                    problems.append(
                        _problem(
                            "G3_DEEP_COVERAGE_INCOMPLETE",
                            "scope %s report %s assigned_node_ids not subset of checked_node_ids" % (key, rid),
                        )
                    )
                if kind == "GLOBAL" and expected_nodes and checked_rep != expected_nodes:
                    problems.append(
                        _problem(
                            "G3_DEEP_COVERAGE_INCOMPLETE",
                            "global report %s checked_node_ids do not cover all architecture nodes" % rid,
                        )
                    )
                union_checked.update(checked_rep)
                for nid in checked_rep:
                    checked_counts[nid] = checked_counts.get(nid, 0) + 1
            if kind == "SHARD" and expected_nodes:
                if union_checked != expected_nodes:
                    problems.append(
                        _problem(
                            "G3_DEEP_COVERAGE_INCOMPLETE",
                            "scope %s checked_node_ids union does not equal shard node_ids" % key,
                        )
                    )
                for nid in sorted(expected_nodes):
                    ntype = arch_types.get(nid, "knowledge_point")
                    min_needed = 2 if ntype == "knowledge_point" else 1
                    if checked_counts.get(nid, 0) < min_needed:
                        problems.append(
                            _problem(
                                "G3_DEEP_COVERAGE_INCOMPLETE",
                                "scope %s node %s (%s) checked by %d < %d reports"
                                % (key, nid, ntype, checked_counts.get(nid, 0), min_needed),
                            )
                        )

        try:
            totals = _review_totals([item["report"] for item in passed], kind)
        except DeepContractError as exc:
            problems.append(exc.as_problem())
            continue
        for total in totals:
            if total < 0 or total > 100:
                problems.append(
                    _problem("G3_DEEP_SCOPE_REPORT_INVALID", "scope %s score out of range" % key)
                )
        # D19: per-report scope minimum
        if policy.get("deep_report_scope_min_enabled"):
            for total in totals:
                if not passes_release_threshold(total):
                    problems.append(
                        _problem(
                            "G3_DEEP_REPORT_SCOPE_BELOW_THRESHOLD",
                            "scope %s report score %s is below 90" % (key, display_value(total)),
                        )
                    )
        if kind == "GLOBAL":
            for item in passed:
                problems.extend(_integration_problems(item["report"]))

        # P0/P1 fingerprint divergence (§4.2 item 6; D-NEG-57)
        p01_div = detect_p0_p1_divergence([item["report"] for item in passed])

        adjudication = (cycle_data.get("adjudications") or {}).get(key)
        consensus: Fraction | None = None
        if isinstance(adjudication, Mapping):
            try:
                req_sha_map = {str(i.get("request_id")): str(i.get("request_sha256") or "") for i in present}
                rep_sha_map = {str(i.get("request_id")): str(i.get("report_sha256") or "") for i in present}
                validate_adjudication(
                    adjudication,
                    scope=key,
                    plan_sha256=plan_sha256,
                    freeze_sha256=str((plan.get("input_hashes") or {}).get("final_text_freeze_sha256", "")),
                    learning_map_sha256=str((plan.get("input_hashes") or {}).get("learning_map_sha256", "")),
                    package_payload_sha256_value=expected_payload or "",
                    package_file_sha256_value=package_file_hashes.get(key),
                    expected_request_hashes=req_sha_map,
                    expected_report_hashes=rep_sha_map,
                    for_g3=True,
                )
                consensus = ratio_fraction(adjudication.get("scope_score"))
                data["shards"][key]["adjudication"] = adjudication.get("decision")
                data["shards"][key]["consensus_method"] = "HUMAN"
            except DeepContractError as exc:
                problems.append(exc.as_problem())
        else:
            if p01_div:
                problems.append(
                    _problem(
                        "G3_DEEP_P0_P1_UNRESOLVED",
                        "scope %s has unresolved P0/P1 finding divergence (%d fingerprints)" % (key, len(p01_div)),
                    )
                )
            consensus, method, convergence_problems = _converge_scope_scores(
                totals,
                raw_scope_vectors=[item["report"].get("scope_scores") or {} for item in passed],
                kind=kind,
            )
            problems.extend(convergence_problems)
            if consensus is not None:
                data["shards"][key]["consensus_method"] = method

        if consensus is not None:
            data["shards"][key]["scope_score"] = ratio_payload(consensus)
            if policy.get("deep_scope_consensus_min_enabled") and not passes_release_threshold(consensus):
                problems.append(
                    _problem(
                        "G3_DEEP_SCOPE_ELIGIBILITY_BELOW_THRESHOLD",
                        "scope %s consensus %s is below 90" % (key, display_value(consensus)),
                    )
                )

    # Step 8: Final weighted aggregation & exact release threshold
    shard_scores: dict[str, Fraction] = {}
    for shard in plan.get("shards") or []:
        sid = str(shard.get("shard_id"))
        key = sid if sid.startswith("shard-") else "shard-" + sid
        entry = data["shards"].get(key) or {}
        if isinstance(entry.get("scope_score"), Mapping):
            shard_scores[key] = ratio_fraction(entry["scope_score"])
    global_entry = data["shards"].get("global") or {}
    if isinstance(global_entry.get("scope_score"), Mapping):
        global_score = ratio_fraction(global_entry["scope_score"])
        try:
            final = aggregation_final(plan, shard_scores, global_score)
        except DeepContractError as exc:
            problems.append(exc.as_problem())
        else:
            data["final_score"] = ratio_payload(final)
            data["final_display"] = display_value(final)
            if not passes_release_threshold(final):
                problems.append(
                    _problem(
                        "G3_DEEP_FINAL_BELOW_THRESHOLD",
                        "release score %s is below 90" % display_value(final),
                    )
                )
    else:
        problems.append(_problem("G3_DEEP_REPORTS_INSUFFICIENT", "global consensus score is unavailable"))
    data["ok"] = not problems
    return data


def _deep_read_exact(path: Path) -> dict:
    return load_json_exact(path)


def _deep_file_sha(path: Path) -> str | None:
    return sha256_file(path) if path.is_file() else None


def _deep_policy_view(cycle: Cycle, policy: dict) -> dict:
    view = dict(policy)
    if "policy" in cycle.text:
        view["_quality_policy_sha256"] = cycle.text["policy"].sha256
    return view


def _deep_pairs(cycle: Cycle) -> list[dict]:
    pairs: list[dict] = []
    manifest = _as_dict(cycle.json.get("manifest"))
    manifest_map = {
        str(a.get("path")): a for a in _as_list(manifest.get("artifacts")) if isinstance(a, dict)
    }
    for request_id in cycle.reviews:
        directory = cycle.review_dir(request_id)
        request_path = directory / "review-request.json"
        report_path = directory / "review-report.json"
        acceptance_path = directory / "acceptance.json"
        round_path = directory / "review-round.json"
        if not request_path.is_file():
            continue
        try:
            request = load_json_exact(request_path)
        except (OSError, DeepContractError):
            continue
        if not isinstance(request, dict):
            continue
        report = None
        if report_path.is_file():
            try:
                loaded_rep = load_json_exact(report_path)
                if isinstance(loaded_rep, dict):
                    report = loaded_rep
            except (OSError, DeepContractError):
                report = None
        acceptance = None
        if acceptance_path.is_file():
            try:
                loaded_acc = load_json_exact(acceptance_path)
                if isinstance(loaded_acc, dict):
                    acceptance = loaded_acc
            except (OSError, DeepContractError):
                acceptance = None
        review_round = 1
        if round_path.is_file():
            try:
                loaded_round, _ = read_json_strict(round_path)
                if isinstance(loaded_round, dict) and isinstance(loaded_round.get("review_round"), int):
                    review_round = loaded_round["review_round"]
            except InputError:
                pass

        pkg_problem: str | None = None
        if request.get("review_type") == "BLIND_REVIEW" and request.get("review_profile") == DEEP_PROFILE:
            pkg_files = request.get("package_files")
            if not isinstance(pkg_files, list) or not pkg_files:
                pkg_problem = "request %s lacks package_files" % request_id
            else:
                first = pkg_files[0]
                pkg_rel = first.get("path") if isinstance(first, dict) else None
                if not isinstance(pkg_rel, str) or not is_safe_relpath(pkg_rel):
                    pkg_problem = "request %s package path invalid" % request_id
                else:
                    pkg_full = cycle.path / pkg_rel
                    if not pkg_full.is_file():
                        pkg_problem = "request %s package file missing: %s" % (request_id, pkg_rel)
                    else:
                        raw_pkg = pkg_full.read_bytes()
                        if sha256_bytes(raw_pkg) != first.get("sha256") or len(raw_pkg) != first.get("bytes"):
                            pkg_problem = "request %s package outer sha256/bytes mismatch" % request_id
                        else:
                            m_entry = manifest_map.get(pkg_rel)
                            if m_entry is not None and (
                                m_entry.get("sha256") != sha256_bytes(raw_pkg) or m_entry.get("bytes") != len(raw_pkg)
                            ):
                                pkg_problem = "manifest package outer hash mismatch for %s" % pkg_rel
                            else:
                                try:
                                    pkg_obj = loads_exact(raw_pkg.decode("utf-8"))
                                    if isinstance(pkg_obj, dict) and isinstance(pkg_obj.get("payload"), dict):
                                        if pkg_obj.get("package_payload_sha256") != package_payload_sha256(pkg_obj["payload"]):
                                            pkg_problem = "package payload_sha256 mismatch in %s" % pkg_rel
                                except (UnicodeDecodeError, DeepContractError):
                                    pkg_problem = "package JSON invalid: %s" % pkg_rel

        pairs.append(
            {
                "request_id": request_id,
                "request": request,
                "report": report,
                "acceptance": acceptance,
                "review_round": review_round,
                "request_sha256": sha256_file(request_path),
                "report_sha256": sha256_file(report_path) if report_path.is_file() else None,
                "package_problem": pkg_problem,
            }
        )
    return pairs


def _deep_adjudications(cycle: Cycle) -> tuple[dict, list[dict]]:
    root = cycle.path / DEEP_ADJUDICATIONS_REL
    found: dict[str, dict] = {}
    problems: list[dict] = []
    if not root.is_dir():
        return found, problems
    for path in sorted(root.glob("*/*.json")):
        if path.parent.name == "history" or "history" in path.relative_to(root).parts:
            continue
        if path.name == "scores.json":
            continue
        key = path.parent.name
        try:
            payload = _deep_read_exact(path)
        except (OSError, DeepContractError) as exc:
            problems.append(
                {
                    "code": "DEEP_ADJUDICATION_CONFLICT",
                    "detail": "unreadable adjudication %s: %s" % (path.name, exc),
                }
            )
            continue
        if not isinstance(payload, dict) or "scope_score" not in payload or "plan_sha256" not in payload:
            continue
        if key in found:
            problems.append(
                {
                    "code": "DEEP_ADJUDICATION_CONFLICT",
                    "detail": "duplicate adjudication for scope %s" % key,
                }
            )
            continue
        found[key] = payload
    return found, problems


def _deep_cycle_data(cycle: Cycle, policy: dict) -> tuple[dict, list[dict]]:
    problems: list[dict] = []
    pending_info = {
        "acceptance": (cycle.path / ACCEPTANCE_PENDING_FILE).is_file(),
        "binding": (cycle.path / BINDING_JOURNAL_FILE).is_file(),
        "root": (cycle.path / ROOT_PENDING_FILE).is_file(),
    }

    # Verify manifest has unique canonical SHARD_PLAN (D-NEG-12)
    manifest = _as_dict(cycle.json.get("manifest"))
    plan_entries = [
        item
        for item in _as_list(manifest.get("artifacts"))
        if isinstance(item, dict) and item.get("artifact_type") == "SHARD_PLAN"
    ]
    plan_path = cycle.path / DEEP_PLAN_REL
    plan = None
    plan_sha = None
    if len(plan_entries) > 1:
        problems.append(_problem("G3_DEEP_SHARD_PLAN_INVALID", "manifest has duplicate SHARD_PLAN entries"))
    elif len(plan_entries) == 1 and plan_entries[0].get("path") != DEEP_PLAN_REL:
        problems.append(
            _problem(
                "G3_DEEP_SHARD_PLAN_INVALID",
                "manifest SHARD_PLAN path %r must equal %s" % (plan_entries[0].get("path"), DEEP_PLAN_REL),
            )
        )
    if plan_path.is_file():
        try:
            resolved_plan = ensure_no_redirect(plan_path, cycle.path, strict=True)
            plan = _deep_read_exact(resolved_plan)
            plan_sha = sha256_file(resolved_plan)
            if len(plan_entries) == 1 and (
                plan_entries[0].get("sha256") != plan_sha
                or plan_entries[0].get("bytes") != resolved_plan.stat().st_size
            ):
                problems.append(
                    _problem("G3_DEEP_SHARD_PLAN_INVALID", "manifest SHARD_PLAN digest/bytes differs from file")
                )
        except (OSError, DeepContractError) as exc:
            problems.append(_problem("G3_DEEP_SHARD_PLAN_INVALID", "unreadable or escaped plan: %s" % exc))

    freeze_path = cycle.path / DEEP_FREEZE_REL
    freeze = None
    freeze_sha = None
    if freeze_path.is_file():
        try:
            freeze = _deep_read_exact(freeze_path)
            freeze_sha = sha256_file(freeze_path)
        except (OSError, DeepContractError) as exc:
            problems.append(_problem("G3_DEEP_FINAL_TEXT_NOT_FROZEN", "unreadable freeze: %s" % exc))

    learning_map_path = cycle.path / CYCLE_FILES["map"]
    learning_map_bytes = learning_map_path.read_bytes() if learning_map_path.is_file() else b""
    pairs = _deep_pairs(cycle)
    actual = {
        "requirements_sha256": cycle.text["requirements"].sha256 if "requirements" in cycle.text else None,
        "architecture_sha256": cycle.text["architecture"].sha256 if "architecture" in cycle.text else None,
        "scope_sha256": cycle.text["scope"].sha256 if "scope" in cycle.text else None,
        "quality_policy_sha256": cycle.text["policy"].sha256 if "policy" in cycle.text else None,
        "learning_map_sha256": cycle.text["map"].sha256 if "map" in cycle.text else None,
        "final_text_freeze_sha256": freeze_sha,
    }

    # Step 4b/4c/9: check Deep A/B/C acceptance dual-hashes, commit chain, and current-binding
    acceptance_problems: list[str] = []
    binding_problems: list[str] = []
    requirements = _as_dict(cycle.json.get("requirements"))
    is_prod = requirements.get("execution_mode") == "PRODUCTION"
    for item in pairs:
        req = item["request"]
        rep = item["report"]
        acc = item["acceptance"]
        if req.get("review_profile") != DEEP_PROFILE:
            continue
        if req.get("review_type") not in ("BLIND_REVIEW", "ARCHITECTURE_REVIEW"):
            continue
        if acc is None:
            if is_prod and rep is not None:
                acceptance_problems.append("acceptance.json missing for %s" % item["request_id"])
            continue
        if acc.get("decision") != "ACCEPTED":
            acceptance_problems.append("acceptance decision != ACCEPTED for %s" % item["request_id"])
        if acc.get("request_sha256") != item["request_sha256"]:
            acceptance_problems.append("acceptance request_sha256 mismatch for %s" % item["request_id"])
        if item["report_sha256"] and acc.get("report_sha256") != item["report_sha256"]:
            acceptance_problems.append("acceptance report_sha256 mismatch for %s" % item["request_id"])

    commit_chain, commit_issues = load_deep_commit_chain(cycle.path)
    acceptance_problems.extend(commit_issues)

    cur_binding = read_current_binding(cycle.path)
    if commit_chain or cur_binding is not None:
        m_path = cycle.file("manifest")
        w_path = cycle.file("workflow")
        if cur_binding is None:
            binding_problems.append("05-review/acceptances/current-binding.json is missing while Deep commits exist")
        else:
            if commit_chain and cur_binding.get("latest_commit_sha256") != commit_chain[-1]["sha256"]:
                binding_problems.append("current-binding latest_commit_sha256 differs from latest commit")
            if m_path.is_file() and (
                cur_binding.get("manifest_sha256") != sha256_file(m_path)
                or cur_binding.get("manifest_bytes") != m_path.stat().st_size
            ):
                binding_problems.append("current-binding manifest_sha256/bytes differs from manifest.json")
            if w_path.is_file() and (
                cur_binding.get("workflow_sha256") != sha256_file(w_path)
                or cur_binding.get("workflow_bytes") != w_path.stat().st_size
            ):
                binding_problems.append("current-binding workflow_sha256/bytes differs from workflow-state.json")

    approval, approval_problem = derive_deep_architecture_approval(
        pairs,
        actual_arch_sha=actual["architecture_sha256"],
        actual_scope_sha=actual["scope_sha256"],
        for_g3=True,
    )
    adjudications, adjudication_problems = _deep_adjudications(cycle)
    problems.extend(adjudication_problems)

    package_file_hashes: dict[str, str] = {}
    if isinstance(plan, dict) and plan_sha:
        for shard in plan.get("shards") or []:
            sid = str(shard.get("shard_id"))
            key = sid if sid.startswith("shard-") else "shard-" + sid
            pp = package_path(cycle.path / DEEP_PACKAGES_REL, key, plan_sha)
            if pp.is_file():
                package_file_hashes[key] = sha256_file(pp)
        gp = package_path(cycle.path / DEEP_PACKAGES_REL, "global", plan_sha)
        if gp.is_file():
            package_file_hashes["global"] = sha256_file(gp)

    data = {
        "policy": _deep_policy_view(cycle, policy),
        "requirements": requirements,
        "architecture": _as_dict(cycle.json.get("architecture")),
        "plan": plan,
        "plan_sha256": plan_sha,
        "plan_bytes": (plan_path.stat().st_size if plan_path.is_file() else 0),
        "freeze": freeze,
        "freeze_sha256": freeze_sha,
        "learning_map": (
            {
                "bytes": learning_map_bytes,
                "sha256": cycle.text["map"].sha256 if "map" in cycle.text else None,
            }
            if learning_map_bytes
            else {}
        ),
        "actual_input_hashes": actual,
        "architecture_approval": approval,
        "architecture_approval_problem": approval_problem,
        "reviews": pairs,
        "adjudications": adjudications,
        "pending": pending_info,
        "acceptance_problems": acceptance_problems,
        "binding_problems": binding_problems,
        "package_file_hashes": package_file_hashes,
        "enforce_qualification": is_prod,
        "enforce_coverage": True,
    }
    return data, problems


def _deep_g3(result: dict, cycle: Cycle, *, store: SchemaStore, policy: dict) -> dict:
    """Evaluate the 8-step Deep G3 contract and attach the machine-readable summary."""
    data, pre_problems = _deep_cycle_data(cycle, policy)
    problems: list[dict[str, str]] = []

    # Step 4a pending first-error priority
    pending_info = data.get("pending") or {}
    if pending_info.get("acceptance"):
        problems.append(
            _problem(
                "G3_DEEP_ACCEPTANCE_STALE",
                "DEEP_ACCEPTANCE_MISMATCH: unresolved Deep acceptance pending transaction",
            )
        )
        for problem in problems:
            add_error(result, "%s: %s" % (problem["code"], problem["detail"]), file=DEEP_PLAN_REL)
        return {"present": False, "shards": {}, "problems": problems, "ok": False}
    if pending_info.get("binding") or pending_info.get("root"):
        problems.append(
            _problem(
                "G3_DEEP_ACCEPTANCE_STALE",
                "DEEP_CURRENT_BINDING_FAILED: unresolved binding or root pending transaction",
            )
        )
        for problem in problems:
            add_error(result, "%s: %s" % (problem["code"], problem["detail"]), file=DEEP_PLAN_REL)
        return {"present": False, "shards": {}, "problems": problems, "ok": False}

    problems.extend(pre_problems)
    plan = data.get("plan")
    if plan is not None and store is not None:
        for message in store.errors("deep-shard-plan", plan):
            problems.append(_problem("G3_DEEP_SHARD_PLAN_INVALID", "SCHEMA: %s" % message))
    freeze = data.get("freeze")
    if freeze is not None and store is not None:
        for message in store.errors("deep-final-text-freeze", freeze):
            problems.append(_problem("G3_DEEP_FINAL_TEXT_NOT_FROZEN", "SCHEMA: %s" % message))
    for item in data.get("reviews") or []:
        if store is not None:
            for message in store.errors("review-request", item["request"]):
                problems.append(
                    _problem("G3_DEEP_PACKAGE_STALE", "REVIEW_REQUEST_INVALID %s: %s" % (item["request_id"], message))
                )
            if item.get("report") is not None:
                for message in store.errors("review-report", item["report"]):
                    problems.append(
                        _problem(
                            "G3_DEEP_SCOPE_REPORT_INVALID",
                            "REVIEW_REPORT_INVALID %s: %s" % (item["request_id"], message),
                        )
                    )
        # Reuse Standard calibration verification for Deep blind reviews (D-NEG-36)
        rep = item.get("report")
        if (
            isinstance(rep, dict)
            and rep.get("review_type") == "BLIND_REVIEW"
            and rep.get("verdict") == "PASS"
            and _as_dict(policy.get("calibration_required_by_tier")).get("Deep", True)
        ):
            cal_problem = _calibration_binding_problem(cycle, rep, policy)
            if cal_problem is not None:
                problems.append(_problem("G3_STANDARD_CALIBRATION_REQUIRED", "%s: %s" % (item["request_id"], cal_problem)))

    report = deep_g3(data)
    problems.extend(report.get("problems") or [])
    for problem in problems:
        add_error(result, "%s: %s" % (problem["code"], problem["detail"]), file=DEEP_PLAN_REL)
    report["problems"] = problems
    report["ok"] = not problems
    return report


def check_deep_cycle_consistency(result: dict, cycle: Cycle, store: SchemaStore) -> None:
    """Contract-validator Deep consistency hook (§3.1 item 12)."""
    policy = _as_dict(cycle.json.get("policy"))
    is_deep = policy.get("review_profile") == DEEP_PROFILE or policy.get("scope_tier") == "Deep"
    plan_path = cycle.path / DEEP_PLAN_REL
    freeze_path = cycle.path / DEEP_FREEZE_REL
    if plan_path.is_file():
        try:
            plan = load_json_exact(plan_path)
            for message in store.errors("deep-shard-plan", plan):
                add_error(result, "SCHEMA: %s" % message, file=DEEP_PLAN_REL)
        except (OSError, DeepContractError) as exc:
            add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: %s" % exc, file=DEEP_PLAN_REL)
    if freeze_path.is_file():
        try:
            freeze = load_json_exact(freeze_path)
            for message in store.errors("deep-final-text-freeze", freeze):
                add_error(result, "SCHEMA: %s" % message, file=DEEP_FREEZE_REL)
        except (OSError, DeepContractError) as exc:
            add_error(result, "DEEP_FINAL_TEXT_NOT_FROZEN: %s" % exc, file=DEEP_FREEZE_REL)
    if not is_deep:
        return
    commit_chain, commit_issues = load_deep_commit_chain(cycle.path)
    for issue in commit_issues:
        add_error(result, "DEEP_ACCEPTANCE_MISMATCH: %s" % issue, file=CURRENT_BINDING_FILE)
    cur = read_current_binding(cycle.path)
    if cur is not None:
        m_path = cycle.file("manifest")
        w_path = cycle.file("workflow")
        if m_path.is_file() and (
            cur.get("manifest_sha256") != sha256_file(m_path) or cur.get("manifest_bytes") != m_path.stat().st_size
        ):
            add_error(
                result,
                "DEEP_CURRENT_BINDING_FAILED: current-binding manifest_sha256/bytes mismatch",
                file=CURRENT_BINDING_FILE,
            )
        if w_path.is_file() and (
            cur.get("workflow_sha256") != sha256_file(w_path) or cur.get("workflow_bytes") != w_path.stat().st_size
        ):
            add_error(
                result,
                "DEEP_CURRENT_BINDING_FAILED: current-binding workflow_sha256/bytes mismatch",
                file=CURRENT_BINDING_FILE,
            )
        if commit_chain and cur.get("latest_commit_sha256") != commit_chain[-1]["sha256"]:
            add_error(
                result,
                "DEEP_CURRENT_BINDING_FAILED: current-binding latest_commit_sha256 mismatch",
                file=CURRENT_BINDING_FILE,
            )


def case_name(cycle: Cycle) -> str:
    """Return the confirmed case name: requirements.title up to the first separator.

    ``HTTP 缓存机制（Standard 六方向）`` therefore yields ``HTTP 缓存机制``.
    """
    requirements = cycle.json.get("requirements")
    title = requirements.get("title") if isinstance(requirements, dict) else None
    name = title.strip() if isinstance(title, str) else ""
    for separator in CASE_NAME_SEPARATORS:
        position = name.find(separator)
        if position > 0:
            name = name[:position]
            break
    name = re.sub(r'[\\/:*?"<>|]', "-", name.strip())
    return name or cycle.path.name


def deliverable_html_name(cycle: Cycle) -> str:
    """Return the formal page filename for the current release version."""
    return "%s%s" % (case_name(cycle), DELIVERABLE_SUFFIX)


def release_root(cycle: Cycle) -> Path:
    """Return the release-version root that holds the formal page (the cycle dir)."""
    return cycle.path


def sidecar_html_path(cycle: Cycle, page: Path) -> str:
    """Return the page path relative to the generated project root."""
    try:
        return page.resolve().relative_to(cycle.path.parents[1].resolve()).as_posix()
    except ValueError:
        return page.name


def deliverable_html_path(cycle: Cycle) -> Path:
    """Return the formal page location: ``<release-root>/<case name>系统化学习图谱.html``."""
    return release_root(cycle) / deliverable_html_name(cycle)


DELIVERY_LAYOUT_RELEASE_ROOT = "release-root"
DELIVERY_LAYOUT_PROJECT_ROOT = "project-root"
DELIVERY_LAYOUT_CYCLE = "cycle"
DELIVERY_LAYOUTS = (DELIVERY_LAYOUT_RELEASE_ROOT, DELIVERY_LAYOUT_PROJECT_ROOT, DELIVERY_LAYOUT_CYCLE)


def load_sidecar(cycle: Cycle) -> dict | None:
    """Return the page metadata sidecar, or ``None`` when it is absent/invalid."""
    path = cycle.path / CYCLE_FILES["sidecar"]
    if not path.is_file():
        return None
    try:
        value, _ = read_json_strict(path)
    except Exception:  # noqa: BLE001 - a corrupt sidecar must not crash resolution
        return None
    return value if isinstance(value, dict) else None


def project_release_layout(cycle: Cycle) -> str | None:
    """Return the project-level release layout marker, if the project records one."""
    project_file = cycle.path.parents[1] / "project.json"
    if not project_file.is_file():
        return None
    try:
        value, _ = read_json_strict(project_file)
    except Exception:  # noqa: BLE001
        return None
    layout = value.get("release_layout") if isinstance(value, dict) else None
    return layout if isinstance(layout, str) else None


def formal_html_path(cycle: Cycle) -> Path:
    """Return the declared (or expected) formal page path at the release-version root."""
    sidecar = load_sidecar(cycle)
    declared = sidecar.get("html_path") if sidecar else None
    if isinstance(declared, str) and declared:
        relative = Path(declared)
        if not relative.is_absolute() and ".." not in relative.parts:
            return (cycle.path.parents[1] / relative).resolve()
    return deliverable_html_path(cycle)


def delivery_layout(cycle: Cycle) -> str:
    """Return which delivery layout a cycle uses.

    The versioned project marker and a sidecar that declares ``release-root`` are
    authoritative: their formal page must exist, so a leftover copy in an earlier
    location is never mistaken for the deliverable.  Frozen historical cycles
    without either marker keep the two read-only fallback locations.
    """
    formal = formal_html_path(cycle)
    if formal.is_file():
        return DELIVERY_LAYOUT_RELEASE_ROOT
    sidecar = load_sidecar(cycle)
    if sidecar is not None and sidecar.get("html_location") == DELIVERY_LAYOUT_RELEASE_ROOT:
        return DELIVERY_LAYOUT_RELEASE_ROOT
    if project_release_layout(cycle) == "versioned":
        return DELIVERY_LAYOUT_RELEASE_ROOT
    if (cycle.path.parents[1] / "learning-map.html").is_file():
        return DELIVERY_LAYOUT_PROJECT_ROOT
    if (cycle.path / CYCLE_FILES["html"]).is_file():
        return DELIVERY_LAYOUT_CYCLE
    return DELIVERY_LAYOUT_RELEASE_ROOT


def resolve_html_path(cycle: Cycle) -> tuple[Path, bool]:
    """Return ``(page, historical)`` for a cycle.

    The formal page lives at the release-version root
    (``<release-root>/<case name>系统化学习图谱.html``).  Two earlier layouts stay
    readable because their bytes are frozen evidence: the fifth-round
    ``<project-root>/learning-map.html`` and the original
    ``06-web/learning-map.html``.  A cycle that already uses the versioned layout
    never falls back: callers must reject the missing formal page instead.
    """
    layout = delivery_layout(cycle)
    if layout == DELIVERY_LAYOUT_RELEASE_ROOT:
        return formal_html_path(cycle), False
    if layout == DELIVERY_LAYOUT_PROJECT_ROOT:
        return cycle.path.parents[1] / "learning-map.html", True
    return cycle.path / CYCLE_FILES["html"], True


VERIFICATION_DIRECTORY = "verification"
DEFAULT_RENDER_REPORT = "render-verification.json"
DEFAULT_EXPORT_REPORT = "export-verification.json"


def cycle_release_entry(cycle: Cycle) -> dict | None:
    """Return the ``releases/index.json`` entry for this cycle, if one exists."""
    project_root = cycle.path.parents[1]
    try:
        index = load_release_index(project_root)
    except InputError:
        return None
    if not isinstance(index, dict):
        return None
    try:
        relative = cycle.path.relative_to(project_root / "releases").as_posix()
    except ValueError:
        return None
    for entry in index.get("cycles") or []:
        if isinstance(entry, dict) and entry.get("path") == relative:
            return entry
    return None


def frozen_release_reason(cycle: Cycle) -> str | None:
    """Return why the cycle's published bytes are read-only, or ``None`` if writable.

    Only a versioned project's ACTIVE release accepts new artifacts.  The two
    historical layouts are frozen evidence; so is every ARCHIVED release version
    and any legacy index entry that does not name a release version.
    """
    if project_release_layout(cycle) != "versioned":
        return "the project uses the historical read-only delivery layout"
    entry = cycle_release_entry(cycle)
    if entry is None:
        return "the cycle is not registered in releases/index.json"
    status = entry.get("status")
    if status != "ACTIVE":
        return "release version %s is %s" % (entry.get("release_version"), status)
    if not entry.get("release_version"):
        return "the release index entry does not name a release version"
    return None


def _normal_path(path: Path) -> str:
    """Return an absolute, case-normalised path string for link comparisons."""
    return os.path.normcase(os.path.abspath(str(path)))


def _directory_is_real(directory: Path) -> bool:
    """Return False when ``directory`` is (or sits behind) a link/junction redirect.

    A report written under ``<project>/verification/`` must really land in that
    directory.  A Windows directory junction is transparent to ``Path.resolve()``
    when the *target* is resolved, so the allowed directory itself is checked:
    its final component must not redirect elsewhere.
    """
    if not directory.exists():
        return True
    if not directory.is_dir():
        return False
    try:
        real = directory.resolve()
        parent_real = directory.parent.resolve()
    except OSError:
        return False
    return _normal_path(real) == _normal_path(parent_real / directory.name)


def _lands_inside(target: Path, directory: Path) -> bool:
    """True when ``target`` is lexically under ``directory`` and really lands there."""
    if not _directory_is_real(directory):
        return False
    lexical = Path(os.path.abspath(str(target)))
    base = Path(os.path.abspath(str(directory)))
    if not lexical.is_relative_to(base):
        return False
    try:
        return Path(target).resolve().is_relative_to(directory.resolve())
    except OSError:
        return False


def report_target_owner(target: Path) -> Path | None:
    """Return the generated project directory that owns ``target``, if any.

    Walk the parents of the resolved target and stop at the first directory that
    carries a generated-project marker (``project.json`` or
    ``releases/index.json``).  Paths outside every generated project return
    ``None`` and are ordinary external destinations.
    """
    resolved = Path(target).resolve()
    for parent in resolved.parents:
        if (parent / "project.json").is_file() or (parent / "releases" / "index.json").is_file():
            return parent
    return None


def report_target_freeze_reason(cycle: Cycle, target: Path) -> str | None:
    """Return why writing a report to ``target`` would touch frozen release bytes.

    The decision follows the actual write target instead of the input cycle: an
    ACTIVE release version may not be used to overwrite another release version's
    ``07-validation`` evidence, and a historical-layout project may not have its
    project-root delivery page or cycle tree overwritten either.
    """
    project_root = cycle.path.parents[1]
    project_resolved = project_root.resolve()
    raw = Path(target)
    resolved = raw.resolve()
    owner = report_target_owner(resolved)
    if owner is not None and owner.resolve() != project_resolved:
        if _lands_inside(raw, owner / VERIFICATION_DIRECTORY):
            return None
        return (
            "REPORT_PATH_FROZEN: %s resolves inside the frozen delivery of project %s; "
            "write the report outside it or under a real %s/"
            % (resolved.as_posix(), owner.name, VERIFICATION_DIRECTORY)
        )
    if project_release_layout(cycle) != "versioned":
        if not resolved.is_relative_to(project_resolved):
            return None
        if _lands_inside(raw, project_root / VERIFICATION_DIRECTORY):
            return None
        return (
            "REPORT_PATH_FROZEN: %s resolves inside the frozen historical delivery of %s; "
            "write the report outside the project or under a real %s/"
            % (resolved.as_posix(), project_root.name, VERIFICATION_DIRECTORY)
        )
    releases_root = project_resolved / "releases"
    if not resolved.is_relative_to(releases_root):
        return None
    active_entry = cycle_release_entry(cycle)
    if isinstance(active_entry, dict) and active_entry.get("status") == "ACTIVE":
        active_path = active_entry.get("path")
        if active_path:
            active_dir = (releases_root / str(active_path)).resolve()
            if resolved.is_relative_to(active_dir):
                return None
    label = "the release index"
    try:
        index = load_release_index(project_root)
    except InputError:
        index = {}
    for entry in (index or {}).get("cycles") or []:
        if not isinstance(entry, dict):
            continue
        version_dir = (releases_root / str(entry.get("path"))).resolve()
        if resolved.is_relative_to(version_dir):
            label = "release version %s" % (entry.get("release_version") or entry.get("path"))
            break
    return (
        "REPORT_PATH_FROZEN: %s is inside frozen release %s; write the report outside it"
        % (resolved.as_posix(), label)
    )


def external_verification_path(cycle: Cycle, filename: str) -> Path:
    """Return the report path used when a frozen release must not be written to."""
    project_root = cycle.path.parents[1]
    entry = cycle_release_entry(cycle)
    tag = (entry or {}).get("release_version") or cycle.path.name
    return project_root / VERIFICATION_DIRECTORY / str(tag) / filename


def verification_report_path(
    cycle: Cycle, filename: str, requested: Path | None
) -> tuple[Path | None, bool, str | None]:
    """Resolve a verification report path, protecting frozen release bytes.

    Returns ``(path, external, problem)``.  For a frozen release the default path
    moves outside the release tree, and an explicit ``--report`` inside that tree
    is refused.  Active release versions keep writing ``07-validation`` as before.
    """
    frozen = frozen_release_reason(cycle) is not None
    default = cycle.path / CYCLE_FILES["validation"] / filename
    if requested is None:
        if not frozen:
            return default, False, None
        candidate = external_verification_path(cycle, filename)
        problem = report_target_freeze_reason(cycle, candidate)
        if problem is not None:
            return (None, frozen, problem)
        return candidate, frozen, None
    problem = report_target_freeze_reason(cycle, Path(requested))
    if problem is not None:
        return (None, frozen, problem)
    return Path(requested), frozen, None



def gate_g4(result: dict, cycle: Cycle, *, store: SchemaStore, allow_degradation: bool = False) -> None:
    gate_g3(result, cycle, store=store)
    html_path, historical_html = resolve_html_path(cycle)
    html_label = sidecar_html_path(cycle, html_path)
    sidecar_path = cycle.path / CYCLE_FILES["sidecar"]
    if not html_path.is_file():
        add_error(result, "G4_HTML_MISSING: %s" % html_label, file=html_label)
        return
    if historical_html:
        add_warning(
            result,
            "G4_LEGACY_HTML_LOCATION: %s uses an earlier delivery layout; the page is frozen evidence and was not moved"
            % html_label,
        )
    if not sidecar_path.is_file():
        add_error(result, "G4_SIDECAR_MISSING", file=CYCLE_FILES["sidecar"])
        return
    sidecar, _ = read_json_strict(sidecar_path)
    if not isinstance(sidecar, dict):
        add_error(result, "G4_SIDECAR_INVALID: %s must be a JSON object" % CYCLE_FILES["sidecar"], file=CYCLE_FILES["sidecar"])
        return
    expected = {
        "requirements_sha256": cycle.text.get("requirements").sha256 if cycle.text.get("requirements") else None,
        "architecture_sha256": cycle.text.get("architecture").sha256 if cycle.text.get("architecture") else None,
        "learning_map_sha256": cycle.text.get("map").sha256 if cycle.text.get("map") else None,
        "html_sha256": sha256_file(html_path),
    }
    if "html_path" in sidecar and sidecar.get("html_path") != html_label:
        add_error(result, "G4_SIDECAR_BINDING_DIFFERS: html_path", file=CYCLE_FILES["sidecar"], field="html_path")
    if sidecar.get("review_status") != "G3_PASS":
        add_error(result, "G4_HTML_NOT_FROM_G3", file=CYCLE_FILES["sidecar"], field="review_status")
    for key, value in expected.items():
        if value is not None and sidecar.get(key) != value:
            add_error(result, "G4_SIDECAR_BINDING_DIFFERS: %s" % key, file=CYCLE_FILES["sidecar"], field=key)
    render = _read_validation(cycle, "render-verification.json")
    export = _read_validation(cycle, "export-verification.json")
    for name, document in (("render", render), ("export", export)):
        if document is not None and not isinstance(document, dict):
            add_error(
                result,
                "G4_%s_VERIFICATION_INVALID: verification report must be a JSON object" % name.upper(),
                file="%s/%s-verification.json" % (CYCLE_FILES["validation"], name),
            )
            continue
        if document is None:
            add_error(result, "G4_%s_VERIFICATION_MISSING" % name.upper(), file="%s/%s-verification.json" % (CYCLE_FILES["validation"], name))
            continue
        if not document.get("ok"):
            add_error(result, "G4_%s_VERIFICATION_FAILED" % name.upper(), file="%s/%s-verification.json" % (CYCLE_FILES["validation"], name))
        if document.get("html_sha256") != expected["html_sha256"]:
            stale_code = "G4_RENDER_VERIFICATION_STALE" if name == "render" else "G4_EXPORT_VERIFICATION_STALE"
            add_error(result, stale_code, file="%s/%s-verification.json" % (CYCLE_FILES["validation"], name))
    if render is not None:
        policy = _as_dict(cycle.json.get("policy"))
        render_file = "%s/render-verification.json" % CYCLE_FILES["validation"]
        features = _as_dict(render.get("features"))
        result["data"]["features"] = features
        missing_keys = [feature for feature in FEATURES if feature not in features]
        if missing_keys:
            add_error(
                result,
                "G4_FEATURE_SET_INCOMPLETE: %s" % ", ".join(missing_keys),
                file=render_file,
                field="features",
            )
        not_applicable = [feature for feature in BROWSER_FEATURES if features.get(feature) == "NOT_APPLICABLE"]
        if not_applicable:
            add_error(
                result,
                "G4_BROWSER_FEATURE_NOT_APPLICABLE: %s" % ", ".join(not_applicable),
                file=render_file,
                field="features",
            )
        not_executed = [feature for feature in BROWSER_FEATURES if features.get(feature) == "NOT_EXECUTED"]
        if not_executed:
            requirement = policy.get("browser_test_requirement")
            if requirement == "REQUIRED":
                add_error(
                    result,
                    "G4_BROWSER_NOT_EXECUTED: policy requires an executed browser check (%s)" % ", ".join(not_executed),
                    file=render_file,
                    field="features",
                )
            elif requirement == "MANUAL_ALLOWED":
                add_warning(
                    result,
                    "browser features were not executed and the policy allows manual acceptance: %s" % ", ".join(not_executed),
                )
            else:
                _require_degradation_confirmation(result, cycle, expected["html_sha256"], not_executed, policy, render_file)
        failing = sorted(
            key
            for key, value in features.items()
            if value not in {"PASS", "NOT_APPLICABLE", "NOT_EXECUTED"}
        )
        if failing:
            if allow_degradation:
                _require_degradation_confirmation(result, cycle, expected["html_sha256"], failing, policy, render_file)
                result["data"]["degraded_features"] = failing
            else:
                add_error(
                    result,
                    "G4_FEATURES_NOT_PASSING: %s" % ", ".join(failing),
                    file=render_file,
                    field="features",
                )
    if render is not None:
        _check_browser_evidence(
            result,
            cycle,
            render,
            _as_dict(render.get("features")),
            _as_dict(cycle.json.get("policy")),
            expected["html_sha256"],
            "%s/render-verification.json" % CYCLE_FILES["validation"],
        )
    result["data"]["gate"] = "G4"


def _check_browser_evidence(
    result: dict,
    cycle: Cycle,
    render: dict,
    features: dict,
    policy: dict,
    html_sha256: str,
    render_file: str,
) -> None:
    """A render report may not claim browser verification it did not record."""
    claimed = [feature for feature in BROWSER_FEATURES if features.get(feature) == "PASS"]
    verified = render.get("browser_verified") is True
    status = render.get("browser_evidence_status")
    execution = render.get("execution")
    binding_ok = False
    if verified:
        binding_ok = _browser_binding_is_current(result, cycle, render, html_sha256, render_file, claimed)
    elif claimed:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: %s claim PASS while browser_verified is false" % ", ".join(claimed),
            file=render_file,
            field="features",
        )
    if claimed and status != "APPLIED":
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: browser_evidence_status is %r while %s claim PASS"
            % (status, ", ".join(claimed)),
            file=render_file,
            field="browser_evidence_status",
        )
    if claimed and execution != "STATIC_AND_BROWSER":
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: execution is %r while %s claim PASS" % (execution, ", ".join(claimed)),
            file=render_file,
            field="execution",
        )
    if policy.get("browser_test_requirement") == "REQUIRED" and claimed and not (verified and binding_ok):
        add_error(
            result,
            "G4_BROWSER_NOT_EXECUTED: the policy requires a browser run bound to the current page",
            file=render_file,
            field="browser_verified",
        )


def _browser_binding_is_current(
    result: dict,
    cycle: Cycle,
    render: dict,
    html_sha256: str,
    render_file: str,
    claimed: list[str],
) -> bool:
    """Re-read the evidence file so a hand-edited report cannot fake a run."""
    binding = _as_dict(render.get("browser_evidence_file"))
    path_value = binding.get("path")
    if not isinstance(path_value, str) or not path_value:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_MISSING: the render report does not bind a browser evidence file",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    candidates = [Path(path_value), cycle.path / path_value, Path.cwd() / path_value, SKILL_ROOT / path_value]
    target = next((candidate for candidate in candidates if candidate.is_file()), None)
    if target is None:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_MISSING: %s does not exist" % path_value,
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    if sha256_file(target) != binding.get("sha256") or target.stat().st_size != binding.get("bytes"):
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_FILE_STALE: %s changed after verification" % path_value,
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    try:
        evidence, _ = read_json_strict(target)
    except InputError as exc:
        add_error(result, "G4_BROWSER_EVIDENCE_INVALID: %s" % exc, file=render_file, field="browser_evidence_file")
        return False
    if not isinstance(evidence, dict):
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INVALID: the evidence file must be a JSON object",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    checked_at = evidence.get("checked_at")
    checked_at_valid = isinstance(checked_at, str) and bool(checked_at.strip())
    if checked_at_valid:
        normalized = checked_at.strip()
        if normalized.endswith("Z"):
            normalized = normalized[:-1] + "+00:00"
        try:
            datetime.fromisoformat(normalized)
        except ValueError:
            checked_at_valid = False
    if not checked_at_valid:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INVALID: checked_at must be an ISO-8601 string",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    if evidence.get("html_sha256") != html_sha256:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_STALE: the evidence does not bind the current page",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    evidence_features = _as_dict(evidence.get("features"))
    for feature in claimed:
        if evidence_features.get(feature) != "PASS":
            add_error(
                result,
                "G4_BROWSER_EVIDENCE_INCONSISTENT: %s is not recorded as PASS in the evidence file" % feature,
                file=render_file,
                field="features",
            )
            return False
    if evidence_features.get("H10") == "PASS":
        viewports = {str(item) for item in _as_list(evidence.get("viewports"))}
        missing = [viewport for viewport in REQUIRED_VIEWPORTS if viewport not in viewports]
        if missing:
            add_error(
                result,
                "G4_BROWSER_EVIDENCE_INCOMPLETE: missing viewports %s" % ", ".join(missing),
                file=render_file,
                field="browser_evidence_file",
            )
            return False
    return True


def _require_degradation_confirmation(
    result: dict,
    cycle: Cycle,
    html_sha256: str,
    features: list[str],
    policy: dict,
    render_file: str,
) -> None:
    """Acceptance of a degraded page needs a recorded, specific user decision."""
    path = cycle.path / CYCLE_FILES["validation"] / DEGRADATION_FILE
    listed = ", ".join(features)
    if not path.is_file():
        add_error(result, "G4_DEGRADATION_CONFIRMATION_MISSING: %s" % listed, file=render_file, field="features")
        return
    try:
        confirmation, _ = read_json_strict(path)
    except InputError as exc:
        add_error(result, "G4_DEGRADATION_NOT_CONFIRMED: %s" % exc, file=render_file, field="features")
        return
    if not isinstance(confirmation, dict):
        add_error(result, "G4_DEGRADATION_NOT_CONFIRMED: confirmation is not a JSON object", file=render_file, field="features")
        return
    if confirmation.get("decision") != "ACCEPTED" or confirmation.get("confirmed_by") != "USER":
        add_error(result, "G4_DEGRADATION_NOT_CONFIRMED: decision must be ACCEPTED by USER", file=render_file, field="decision")
    if confirmation.get("html_sha256") != html_sha256:
        add_error(result, "G4_DEGRADATION_STALE: the confirmation does not bind this page", file=render_file, field="html_sha256")
    confirmed = set(_as_list(confirmation.get("features")))
    uncovered = [feature for feature in features if feature not in confirmed]
    if uncovered:
        add_error(
            result,
            "G4_DEGRADATION_NOT_CONFIRMED: %s has no recorded user confirmation" % ", ".join(uncovered),
            file=render_file,
            field="features",
        )
    allowed = set(_as_list(policy.get("allowed_degradations")))
    if any(feature in BROWSER_FEATURES for feature in features) and "BROWSER_NOT_EXECUTED" not in allowed:
        add_error(
            result,
            "G4_DEGRADATION_NOT_ALLOWED_BY_POLICY: BROWSER_NOT_EXECUTED is not an allowed degradation",
            file=render_file,
            field="features",
        )


def _read_validation(cycle: Cycle, name: str) -> dict | None:
    path = cycle.path / CYCLE_FILES["validation"] / name
    if not path.is_file():
        return None
    value, _ = read_json_strict(path)
    return value
