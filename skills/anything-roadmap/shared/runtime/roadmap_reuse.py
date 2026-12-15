"""Stage reuse decisions. Approval stays with the existing gates and state machine."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

from roadmap_checks import (
    CYCLE_FILES, Cycle, check_manifest, check_review, check_workflow, cycle_release_entry, document,
    deliverable_html_path, gate_g1, gate_g2, gate_g3, gate_g4, load_cycle, records, resolve_html_path,
    sidecar_html_path, validate_schemas,
)
from roadmap_runtime import (
    ACCEPTANCE_PENDING_FILE, BINDING_JOURNAL_FILE, ROOT_PENDING_FILE, InputError, RoadmapError,
    SchemaStore, Transitions, dump_json_text, is_safe_relpath, new_result, read_json_strict,
    requirements_payload_sha256, resolve_release_cycle, sha256_bytes, sha256_file,
)

STRATEGIES = ("AUTO_REUSE", "FORCE_RERUN", "FULL_REBUILD")
STAGES = {
    "G1": ("intake",),
    "G2": ("research", "verify-evidence", "architecture"),
    "G3": ("author", "review"),
    "G4": ("build-html", "validate-html"),
}
ROLES = {
    "intake": "intake", "research": "evidence-researcher", "verify-evidence": "evidence-verifier",
    "architecture": "architect", "author": "map-author", "review": "map-reviewer",
    "build-html": "web-builder", "validate-html": "web-validator",
}
CHOICES = (*STAGES, *ROLES)
INPUTS = (
    "requirements", "policy", "evidence", "claims", "gaps", "architecture", "scope", "map",
    "html", "sidecar", "render", "export",
)
GATE_INPUTS = {"G1": INPUTS[:2], "G2": INPUTS[:7], "G3": INPUTS[:8], "G4": INPUTS}
APPROVAL_TARGETS = {
    "G2": {"AUTHORING"},
    "G3": {"MARKDOWN_APPROVED", "HTML_BUILDING"},
    "G4": {"COMPLETED", "COMPLETED_WITH_DEGRADATION"},
}
FOLLOW_UP = {"research": "verify-evidence", "author": "review", "build-html": "validate-html"}
INVALID_EVIDENCE = {"OUTDATED", "DISPUTED", "CONTRADICTED", "UNSUPPORTED"}
REUSE_RECORD = "01-research/stage-reuse-source.json"
PROBLEMS = (RoadmapError, OSError, ValueError, TypeError, KeyError, AttributeError)


def paths(cycle: Cycle) -> dict[str, Path]:
    output = {name: cycle.file(name) for name in INPUTS if name in CYCLE_FILES}
    output["html"] = resolve_html_path(cycle)[0]
    output["render"] = cycle.file("validation") / "render-verification.json"
    output["export"] = cycle.file("validation") / "export-verification.json"
    return output


def fingerprints(cycle: Cycle | None) -> dict:
    if cycle is None:
        return {}
    return {
        name: sha256_file(path) for name, path in paths(cycle).items()
        if path.is_file() and (name == "html" or path.resolve().is_relative_to(cycle.path))
    }


def approved_input_hashes(cycle: Cycle, gate: str) -> dict:
    """Add exact input hashes to new gate events using the existing hash map."""
    if gate not in GATE_INPUTS:
        return {}
    hashes = fingerprints(cycle)
    return {
        name + "_sha256": hashes[name] for name in GATE_INPUTS.get(gate, ()) if name in hashes
    }


def approval_event(cycle: Cycle, gate: str) -> dict:
    events = document(cycle, "workflow").get("state_history", [])
    if not isinstance(events, list):
        return {}
    for event in reversed(events):
        if not isinstance(event, dict):
            continue
        if gate in event.get("invalidated", []):
            return {}
        if event.get("to_state") in APPROVAL_TARGETS[gate] and event.get("gate_results", {}).get(gate) == "PASS":
            return event
    return {}


def manifest_entries(cycle: Cycle) -> dict:
    return {entry["path"]: entry for entry in records(cycle, "manifest", "artifacts") if "path" in entry}


def _relative_paths(cycle: Cycle, gate: str) -> list[str]:
    return [
        path.relative_to(cycle.path).as_posix() for name, path in paths(cycle).items()
        if name in GATE_INPUTS[gate] and path.is_relative_to(cycle.path)
    ]


def _is_web(relative: str) -> bool:
    return relative.startswith(("06-web/", "07-validation/")) or relative.endswith(".html")


def _is_pending(cycle: Cycle) -> bool:
    return any((cycle.path / name).exists() for name in (ROOT_PENDING_FILE, BINDING_JOURNAL_FILE, ACCEPTANCE_PENDING_FILE))


def _probe(cycle: Cycle, gate: str, store: SchemaStore, transitions: Transitions, review: dict | None = None) -> list[str]:
    result = new_result()
    try:
        if gate == "G1":
            gate_g1(result, cycle, store=store)
        else:
            validate_schemas(result, cycle, store, "manifest", "workflow")
            check_workflow(result, cycle, transitions)
            if _is_pending(cycle):
                return ["STAGE_REUSE_PENDING_TRANSACTION"]
            if not result["ok"]:
                return [item["condition"] for item in result["errors"]]
            if gate in {"G2", "G3"}:
                # A draft web repair cannot invalidate the already-approved Markdown.
                manifest = document(cycle, "manifest")
                relevant = _relative_paths(cycle, gate)
                scoped = [
                    entry for entry in records(cycle, "manifest", "artifacts")
                    if (entry.get("path") in relevant if gate == "G2" else not _is_web(entry.get("path", "")))
                ]
                cycle = replace(cycle, json={**cycle.json, "manifest": {**manifest, "artifacts": scoped}})
            if gate == "G2":
                check_manifest(result, cycle)
                gate_g2(result, cycle, store=store, transitions=transitions)
            elif gate == "G3":
                gate_g3(result, cycle, store=store)
            else:
                gate_g4(result, cycle, store=store)
    except PROBLEMS as error:
        return ["STAGE_REUSE_UNREADABLE: " + str(error)]
    if review is not None and result["ok"]:
        review.update(result["data"].get("review", {}))
    return [item["condition"] for item in result["errors"]]


def _approved(cycle: Cycle, gate: str, event: dict, hashes: dict, *, review_files: dict) -> list[str]:
    if not event:
        return ["STAGE_APPROVAL_NOT_FOUND"]
    names = GATE_INPUTS[gate]
    if not all(name in hashes for name in names):
        return ["STAGE_APPROVED_FILE_MISSING"]
    bound = event.get("input_hashes", {})
    if bound.get("requirements_sha256") != hashes["requirements"]:
        return ["STAGE_APPROVAL_REQUIREMENTS_CHANGED"]
    if "policy_sha256" in bound:
        return [
            "STAGE_APPROVAL_HASH_DIFFERS: " + name for name in names
            if bound.get(name + "_sha256") != hashes[name]
        ]
    # Legacy events bind the manifest at approval time. A later registration is
    # safe only where the same inputs were explicitly rechecked downstream.
    approval_at = datetime.fromisoformat(event["occurred_at"].replace("Z", "+00:00"))
    manifest = manifest_entries(cycle)
    for relative in _relative_paths(cycle, gate):
        entry = manifest.get(relative)
        if not entry or entry.get("sha256") != sha256_file(cycle.path / relative):
            return ["STAGE_APPROVAL_UNBOUND: " + relative]
        registered = datetime.fromisoformat(entry["registered_at"].replace("Z", "+00:00"))
        if registered > approval_at and not (gate == "G2" and review_files.get(relative) == entry["sha256"]):
            return ["STAGE_APPROVAL_INPUT_REGISTERED_LATER: " + relative]
    return []


def _changed_since_registration(cycle: Cycle | None, hashes: dict) -> set[str]:
    if cycle is None:
        return set()
    registered = manifest_entries(cycle)
    changed = set()
    for name, path in paths(cycle).items():
        if not path.is_relative_to(cycle.path):
            continue
        entry = registered.get(path.relative_to(cycle.path).as_posix())
        if entry and entry.get("sha256") != hashes.get(name):
            changed.add(name)
    return changed


def inspect(cycle: Cycle | None) -> dict:
    if cycle is None:
        return {}
    store, transitions = SchemaStore(), Transitions()
    hashes = fingerprints(cycle)
    proofs = {}
    review_files: dict[str, str] = {}
    for gate in reversed(STAGES):
        approval = (
            document(cycle, "requirements").get("confirmation") or {}
            if gate == "G1" else approval_event(cycle, gate)
        )
        if not isinstance(approval, dict):
            approval = {}
        review: dict[str, Any] = {}
        problems = _probe(cycle, gate, store, transitions, review) if approval else []
        try:
            if gate != "G1" and not problems:
                problems = _approved(cycle, gate, approval, hashes, review_files=review_files)
            if gate == "G3" and not problems and not review.get("reused_from"):
                request_ids = [item["request_id"] for item in review.get("standard", {}).get("reviews", [])
                               if item.get("request_id")]
                if review.get("request_id"):
                    request_ids.append(review["request_id"])
                for request_id in dict.fromkeys(request_ids):
                    request, _ = read_json_strict(cycle.review_dir(request_id) / "review-request.json")
                    review_files.update({item["path"]: item["sha256"] for item in request.get("package_files", [])})
        except PROBLEMS as error:
            problems = ["STAGE_APPROVAL_UNREADABLE: " + str(error)]
        passed = bool(approval) and not problems
        if gate == "G3" and not passed:
            review_files.clear()
        proofs[gate] = {
            "passed": passed, "problems": problems, "cycle": str(cycle.path),
            "release_cycle_id": document(cycle, "workflow").get("release_cycle_id"),
            "approval_event": approval.get("event_id"),
            "approved_at": approval.get("occurred_at") or approval.get("confirmed_at"),
            "applicable_inputs": {key: hashes[key] for key in GATE_INPUTS[gate] if key in hashes},
            "records": _relative_paths(cycle, gate),
            "approval_source": "requirements confirmation" if gate == "G1" else CYCLE_FILES["workflow"],
            "review_source": CYCLE_FILES["review"] if gate == "G3" else (
                CYCLE_FILES["validation"] if gate == "G4" else None
            ),
            "scope": {key: document(cycle, "requirements").get(key) for key in ("target_version", "as_of_date", "scope_tier")},
            "policy": {key: document(cycle, "policy").get(key) for key in ("policy_version", "review_profile", "assurance_tier", "calibration_policy")},
        }
    return proofs


def _expanded(targets: list[str]) -> set[str]:
    selected: set[str] = set()
    for target in targets:
        selected.update(STAGES.get(target, (target,)))
    return selected


def _work_needed(existing: set, passed: set, changed: set, evidence_affected: bool, new_requirements: bool) -> set:
    needed: set[str] = set()
    if "G1" not in passed or changed & {"requirements", "policy"}:
        needed.add("intake")
    if "G2" not in passed or changed & set(INPUTS[:7]) or evidence_affected:
        if "evidence" not in existing or new_requirements:
            needed.add("research")
        if "G2" not in passed or evidence_affected or changed & {"requirements", "policy", "evidence", "claims", "gaps"}:
            needed.add("verify-evidence")
        if "architecture" not in existing or changed & {"requirements", "architecture", "scope"}:
            needed.add("architecture")
    if "G3" not in passed or changed & set(INPUTS[:8]) or evidence_affected:
        if "map" not in existing or changed & {"requirements", "architecture"}:
            needed.add("author")
        needed.add("review")
    if "G4" not in passed or changed or evidence_affected:
        if "html" not in existing or changed & (set(INPUTS[:8]) | {"html", "sidecar"}):
            needed.add("build-html")
        needed.add("validate-html")
    return needed


def plan(cycle: Cycle | None, baseline: Cycle | None, *, strategy: str | None = None,
         rerun: list[str] | None = None, directive: str | None = None,
         invalid_evidence: list[str] | None = None, previous: dict | None = None,
         executed: list[str] | None = None, invalidated: list[str] | None = None) -> dict:
    previous = previous or {}
    if previous:
        strategy = previous["data"]["strategy"]
        rerun = previous["data"]["requested_reruns"]
        directive = previous["data"]["directive_source"]
        if invalid_evidence is None:
            invalid_evidence = previous["data"]["invalid_evidence_ids"]
        if invalidated is None:
            invalidated = previous["data"].get("invalidated_stages")
    baseline = baseline or cycle
    explicit_strategy = strategy is not None or bool(rerun)
    policy_cycle = cycle or baseline
    settings = document(policy_cycle, "policy").get("stage_reuse", {}) if policy_cycle else {}
    if policy_cycle is not None and settings and _probe(policy_cycle, "G1", SchemaStore(), Transitions()):
        settings = {}
    strategy = strategy or ("FORCE_RERUN" if rerun else settings.get("strategy", "AUTO_REUSE"))
    requested = rerun or (settings.get("rerun", []) if strategy == "FORCE_RERUN" else [])
    if strategy not in STRATEGIES or set(requested) - set(CHOICES):
        raise InputError("STAGE_REUSE_UNKNOWN_STRATEGY_OR_SCOPE")
    if (strategy == "FORCE_RERUN") != bool(requested):
        raise InputError("STAGE_REUSE_SCOPE_REQUIRED_FOR_FORCE_RERUN_ONLY")
    forced = set(ROLES) if strategy == "FULL_REBUILD" else _expanded(requested)
    directive_source = directive or ("explicit CLI" if explicit_strategy else "project policy" if settings else "default")
    forced_reason = "CONFIRMED_POLICY" if directive_source == "project policy" else "USER_REQUEST"
    # These actions require a fresh downstream check even if outputs match.
    fresh = forced | {FOLLOW_UP[role] for role in forced if role in FOLLOW_UP}
    current_bytes, historical_bytes = fingerprints(cycle), fingerprints(baseline)
    initial_bytes = previous.get("data", {}).get("baseline_inputs", historical_bytes)
    existing_inputs = set(current_bytes) | set(historical_bytes)
    source_input = baseline or cycle
    scope_cycle = cycle or baseline
    if cycle and baseline and document(cycle, "requirements").get("project_id") != document(baseline, "requirements").get("project_id"):
        raise InputError("STAGE_REUSE_PROJECT_DIFFERS")
    changed = {key for key in current_bytes.keys() & historical_bytes.keys()
               if current_bytes[key] != historical_bytes[key]}
    changed.update(key for key in current_bytes.keys() & initial_bytes.keys() if current_bytes[key] != initial_bytes[key])
    changed.update(_changed_since_registration(cycle, current_bytes))
    initial_requirements = previous.get("data", {}).get("requirements_payload_sha256") or (
        requirements_payload_sha256(document(baseline, "requirements")) if baseline else None
    )
    new_requirements = "requirements" in changed and (
        (baseline is cycle and not previous) or
        (cycle is not None and requirements_payload_sha256(document(cycle, "requirements")) != initial_requirements)
    )
    if source_input:
        known_evidence = {entry.get("evidence_id"): entry for entry in records(source_input, "evidence", "evidence")}
    else:
        known_evidence = {}
    invalid = set(invalid_evidence or [])
    if invalid - known_evidence.keys():
        raise InputError("STAGE_REUSE_UNKNOWN_EVIDENCE: " + ", ".join(sorted(invalid - known_evidence.keys())))
    if scope_cycle:
        current_sources = records(scope_cycle, "evidence", "evidence")
        invalid.update(entry["evidence_id"] for entry in current_sources
                       if entry.get("evidence_id") and entry.get("verification_status") in INVALID_EVIDENCE
                       and (known_evidence.get(entry["evidence_id"], {}).get("verification_status") == "VERIFIED"
                            or entry.get("verification_status") == "OUTDATED"))
    affected = ([
        claim["claim_id"] for claim in records(source_input, "claims", "claims")
        if claim.get("claim_id") and invalid.intersection(claim.get("evidence_ids", ()))
    ] if source_input else [])
    core_affected = bool(source_input and any(
        claim.get("criticality") == "core" and claim.get("claim_id") in affected
        for claim in records(source_input, "claims", "claims")
    ))
    proofs = inspect(baseline)
    # A valid checkpoint already earned in the target takes precedence.
    live = inspect(cycle) if cycle and baseline and cycle.path != baseline.path else proofs
    completed = _recorded_execution(cycle, previous, executed or [])
    if cycle is not None and {"research", "verify-evidence"}.intersection(completed) and live.get("G2", {}).get("passed"):
        resolved = {entry.get("evidence_id") for entry in records(cycle, "evidence", "evidence")
                    if entry.get("verification_status") == "VERIFIED"}
        if "verify-evidence" in completed:
            invalid -= resolved
            if not invalid:
                affected = []
                core_affected = False
    invalidated_set = set(invalidated or [])
    if "validate-html" in completed and live.get("G4", {}).get("passed"):
        invalidated_set.discard("G4")
    explicit_invalid = set().union(*(
        {gate for gate in STAGES if gate >= invalid_gate} for invalid_gate in invalidated_set
    ))
    needed = _work_needed(existing_inputs,
                          {gate for gate, proof in proofs.items() if proof["passed"]} - explicit_invalid,
                          changed, bool(invalid), new_requirements)
    if "G4" in invalidated_set:
        needed.add("build-html")
    if core_affected:
        needed.update(("research", "verify-evidence"))
    stage_results = []
    steps = []
    waiting_for: list[str] = []
    next_gate = None
    genuinely_new_cycle = bool(cycle and baseline and cycle.path != baseline.path)
    for gate, units in STAGES.items():
        historical = proofs.get(gate, {})
        candidate = live.get(gate, {})
        proof = candidate if candidate.get("passed") else historical
        incompatibility = sorted(changed.intersection(GATE_INPUTS[gate])) if proof is historical else []
        source_affected = bool(invalid) and gate != "G1"
        valid = bool(proof.get("passed")) and not incompatibility and not source_affected and gate not in explicit_invalid
        own_inputs = {"G1": ("requirements",), "G2": ("evidence", "architecture"), "G3": ("map",), "G4": ("html",)}
        present = bool(set(own_inputs[gate]) & (current_bytes.keys() | historical_bytes.keys()))
        if valid:
            validity = "REUSABLE"
        elif source_affected:
            validity = "PARTIALLY_REUSABLE"
        elif not present:
            validity = "NOT_AVAILABLE"
        else:
            validity = "INVALIDATED"
        before = list(waiting_for)
        work = set(units) & (fresh | needed)
        if valid:
            work = set(units) & fresh
        if not valid and not work:
            work.add(units[-1])
        work -= completed.keys()
        if work & forced:
            decision = "FORCE_RERUN"
        elif work and (valid or source_affected or work != set(units)):
            decision = "PARTIAL_RERUN"
        elif work:
            decision = "EXECUTE"
        else:
            decision = "PARTIAL_RERUN" if before else "REUSE"
        for unit in units:
            if unit in completed:
                steps.append({
                    "stage": gate, "unit": unit, "skill": "anything-roadmap-" + ROLES[unit],
                    "decision": "FORCE_RERUN" if unit in forced else "EXECUTE",
                    "execution": "REEXECUTED" if unit in fresh or proofs.get(gate, {}).get("passed") else "EXECUTED",
                    "evidence": completed[unit], "wait_for": [], "reason": "REGISTERED_NEW_RUN_EVIDENCE",
                })
            elif unit in work:
                mode = ("FORCE_RERUN" if unit in forced else "EXECUTE")
                steps.append({
                    "stage": gate, "unit": unit, "skill": "anything-roadmap-" + ROLES[unit],
                    "decision": mode, "execution": "PENDING", "wait_for": list(waiting_for),
                    "reason": forced_reason if unit in forced else (
                        "FRESH_DEPENDENT_CHECK" if unit in fresh else "APPROVAL_MISSING_OR_STALE"
                    ),
                })
                waiting_for.append(unit)
            else:
                # A verified Markdown or HTML can be the unchanged input to a
                # requested fresh review or validation within the same stage.
                reusable_input = (unit == "author" and "map" in existing_inputs and not changed.intersection(INPUTS[:8])) or (
                    unit == "build-html" and "html" in existing_inputs and not changed.intersection(INPUTS[:10])
                )
                ready = (valid or reusable_input) and not waiting_for
                steps.append({
                    "stage": gate, "unit": unit, "skill": "anything-roadmap-" + ROLES[unit],
                    "decision": "REUSE" if ready else "PARTIAL_RERUN",
                    "execution": "REUSED" if ready else "PENDING",
                    "wait_for": list(waiting_for), "reason": "CURRENT_APPROVAL" if valid and ready else (
                        "UNCHANGED_INPUT" if ready else "CHECK_DEPENDENCIES"
                    ),
                })
        stage_results.append({
            "gate": gate, "validity": validity, "decision": decision, "approval": proof or None,
            "changed_inputs": incompatibility, "wait_for": before,
            "reason": forced_reason if set(units) & forced else (
                "EVIDENCE_RECHECK_REQUIRED" if source_affected else "EXPLICIT_INVALIDATION" if gate in explicit_invalid else (
                    "UPSTREAM_RECHECK_PENDING" if before else ("CURRENT_APPROVAL" if valid else "APPROVAL_MISSING_OR_STALE")
                )
            ),
        })
        if not valid and not work and set(units).intersection(completed):
            if not waiting_for:
                next_gate = next_gate or gate
            waiting_for.append(gate)
    return {
        "strategy": strategy, "requested_reruns": list(requested), "completed": completed,
        "directive_source": directive_source,
        "cycle": str(cycle.path) if cycle else None, "baseline": str(baseline.path) if baseline else None,
        "workflow_state": document(cycle, "workflow").get("current_state") if cycle else None,
        "resume_state": document(cycle, "workflow").get("resume_state") if cycle else None,
        "inputs": current_bytes, "baseline_inputs": initial_bytes, "changed_inputs": sorted(changed),
        "requirements_payload_sha256": initial_requirements,
        "invalid_evidence_ids": sorted(invalid), "affected_claim_ids": sorted(affected),
        "affected_node_ids": sorted({claim["node_id"] for claim in records(source_input, "claims", "claims")
                                     if claim.get("claim_id") in affected and claim.get("node_id")}) if source_input else [],
        "invalidated_stages": sorted(invalidated_set),
        "stages": stage_results, "steps": steps,
        "requires_current_cycle_gates": genuinely_new_cycle,
        "next_unit": next((item["unit"] for item in steps if item["execution"] == "PENDING" and
                           not item["wait_for"] and item["decision"] in {"EXECUTE", "FORCE_RERUN"}), None),
        "next_gate": next_gate,
        "requires_new_cycle_for_writes": bool(cycle and waiting_for and
            document(cycle, "workflow").get("current_state") in {"COMPLETED", "COMPLETED_WITH_DEGRADATION", "CANCELLED"}),
    }


def _recorded_execution(cycle: Cycle | None, previous: dict, executed: list[str]) -> dict:
    if not executed and not previous.get("data", {}).get("completed"):
        return {}
    if not previous or cycle is None:
        raise InputError("STAGE_REUSE_EXECUTION_REQUIRES_PLAN_AND_CYCLE")
    boundary = datetime.fromisoformat(previous["data"].get("started_at", previous["checked_at"]).replace("Z", "+00:00"))
    result = {}
    if any("=" not in item for item in executed):
        raise InputError("STAGE_REUSE_EXECUTION_INVALID")
    for unit, relative in {
        **{key: record["path"] for key, record in previous["data"].get("completed", {}).items()},
        **dict(item.split("=", 1) for item in executed),
    }.items():
        if unit not in ROLES or not is_safe_relpath(relative):
            raise InputError("STAGE_REUSE_EXECUTION_INVALID: " + unit)
        entry = manifest_entries(cycle).get(relative, {})
        path = cycle.path / relative
        recorded_at = entry.get("registered_at")
        if (not recorded_at or datetime.fromisoformat(recorded_at.replace("Z", "+00:00")) <= boundary
                or not path.resolve().is_relative_to(cycle.path) or not path.is_file()
                or entry.get("sha256") != sha256_file(path)
                or entry.get("producer_skill") != "anything-roadmap-" + ROLES[unit]):
            raise InputError("STAGE_REUSE_NEW_RUN_EVIDENCE_REQUIRED: " + unit)
        if unit == "review":
            if relative != "05-review/%s/review-report.json" % path.parent.name:
                raise InputError("STAGE_REUSE_REVIEW_REQUIRES_FRESH_ACCEPTED_REQUEST")
            report, _ = read_json_strict(path)
            acceptance, _ = read_json_strict(path.with_name("acceptance.json"))
            request, _ = read_json_strict(path.with_name("review-request.json"))
            if (report.get("review_type") != "BLIND_REVIEW" or acceptance.get("decision") != "ACCEPTED"
                    or acceptance.get("report_sha256") != entry["sha256"]
                    or request.get("release_cycle_id") != document(cycle, "workflow").get("release_cycle_id")
                    or datetime.fromisoformat(request["created_at"].replace("Z", "+00:00")) <= boundary
                    or not (report.get("reviewer_run_id") or report.get("run_evidence_ref"))):
                raise InputError("STAGE_REUSE_REVIEW_REQUIRES_FRESH_ACCEPTED_REQUEST")
            probe = new_result()
            check_review(probe, cycle, request["request_id"], store=SchemaStore(), require_blind=True)
            if not probe["ok"]:
                raise InputError("STAGE_REUSE_REVIEW_EVIDENCE_REJECTED")
        elif unit == "build-html":
            sidecar = document(cycle, "sidecar")
            if (relative != CYCLE_FILES["sidecar"] or sidecar.get("reused_from") or not sidecar.get("built_at")
                    or datetime.fromisoformat(sidecar["built_at"].replace("Z", "+00:00")) <= boundary
                    or sidecar.get("html_sha256") != fingerprints(cycle).get("html")):
                raise InputError("STAGE_REUSE_BUILD_REQUIRES_FRESH_SIDECAR")
        elif unit == "validate-html":
            render, _ = read_json_strict(path)
            if (relative != "07-validation/render-verification.json" or render.get("reuse_source")
                    or datetime.fromisoformat(render["checked_at"].replace("Z", "+00:00")) <= boundary
                    or _probe(cycle, "G4", SchemaStore(), Transitions())):
                raise InputError("STAGE_REUSE_VALIDATION_REQUIRES_FRESH_PASS")
        result[unit] = {"path": relative, "sha256": entry["sha256"], "registered_at": recorded_at}
    return result


def reuse_parent(cycle: Cycle, parent: Cycle, *, write: bool = False) -> dict:
    child_entry, parent_entry = cycle_release_entry(cycle), cycle_release_entry(parent)
    if not child_entry or not parent_entry or cycle.path.parent != parent.path.parent:
        raise InputError("STAGE_REUSE_REQUIRES_SAME_VERSIONED_PROJECT")
    if (write and child_entry.get("status") != "ACTIVE") or child_entry.get("parent_cycle_id") != parent_entry.get("release_cycle_id"):
        raise InputError("STAGE_REUSE_REQUIRES_ACTIVE_REGISTERED_CHILD")
    try:
        child_version, parent_version = (
            tuple(map(int, entry["release_version"].split("."))) for entry in (child_entry, parent_entry)
        )
    except PROBLEMS as error:
        raise InputError("STAGE_REUSE_INVALID_VERSION") from error
    if parent_version >= child_version:
        raise InputError("STAGE_REUSE_PARENT_MUST_PRECEDE_CHILD")
    return parent_entry


def carry_forward(cycle: Cycle, parent: Cycle, *, through: str, keep: str | None, directive: str) -> dict:
    """Return files for the existing controlled batch writer. Do not copy approvals."""
    parent_entry = reuse_parent(cycle, parent, write=True)
    state = document(cycle, "workflow").get("current_state")
    web_only = state in {"MARKDOWN_APPROVED", "HTML_BUILDING"} and (keep == "html" or through == "G4")
    if state != "PROJECT_INITIALIZED" and not web_only:
        raise InputError("STAGE_REUSE_IMPORT_REQUIRES_PROJECT_INITIALIZED_OR_APPROVED_WEB_INPUT")
    record_path = REUSE_RECORD if not web_only else "01-research/stage-reuse-web-source.json"
    if (cycle.path / record_path).exists():
        raise InputError("STAGE_REUSE_ALREADY_IMPORTED")
    source = inspect(parent)
    current, historical = fingerprints(cycle), fingerprints(parent)
    if not source["G1"]["passed"] or any(current.get(key) != historical.get(key) for key in INPUTS[:2]):
        raise InputError("STAGE_REUSE_REQUIREMENTS_OR_POLICY_INCOMPATIBLE")
    expired = [entry["evidence_id"] for entry in records(parent, "evidence", "evidence")
               if entry.get("verification_status") == "OUTDATED"]
    if expired:
        raise InputError("STAGE_REUSE_SOURCE_EVIDENCE_OUTDATED: " + ", ".join(expired))
    if not source[through]["passed"]:
        raise InputError("STAGE_REUSE_SOURCE_NOT_APPROVED: " + through)
    if keep == "map" and not source["G3"]["passed"]:
        raise InputError("STAGE_REUSE_SOURCE_INPUT_NOT_APPROVED: " + keep)
    if keep == "html" and through != "G3":
        raise InputError("STAGE_REUSE_HTML_REQUIRES_G3")
    if keep == "html":
        sidecar = document(parent, "sidecar")
        bindings = {"requirements": "requirements_sha256", "architecture": "architecture_sha256",
                    "map": "learning_map_sha256", "html": "html_sha256"}
        if (sidecar.get("review_status") != "G3_PASS" or not historical.get("html")
                or sidecar.get("html_path") not in (None, sidecar_html_path(parent, resolve_html_path(parent)[0]))
                or any(historical.get(name) != sidecar.get(field) for name, field in bindings.items())):
            raise InputError("STAGE_REUSE_HTML_INPUT_UNBOUND")
    if web_only and (not inspect(cycle)["G3"]["passed"] or any(
            current.get(key) != historical.get(key) for key in GATE_INPUTS["G3"]
    )):
        raise InputError("STAGE_REUSE_CURRENT_G3_OR_INPUTS_INCOMPATIBLE")
    if through == "G4" and document(parent, "workflow").get("current_state") != "COMPLETED":
        raise InputError("STAGE_REUSE_WEB_APPROVAL_REQUIRES_NON_DEGRADED_SOURCE")
    approval_scope = "G3" if through == "G4" else through
    carried = set(GATE_INPUTS[approval_scope]) - {"requirements", "policy"} if not web_only else set()
    if keep:
        carried.add(keep)
    if through == "G4":
        carried.add("html")
    files = {}
    source_paths = paths(parent)
    for name in INPUTS:
        if name not in carried:
            continue
        destination = deliverable_html_path(cycle) if name == "html" else paths(cycle)[name]
        data = source_paths[name].read_bytes()
        if sha256_bytes(data) != historical[name]:
            raise InputError("STAGE_REUSE_SOURCE_CHANGED: " + name)
        files[destination.relative_to(cycle.path).as_posix()] = data
    for relative, entry in manifest_entries(parent).items():
        if (relative.startswith("04-learning-map/") and "map" in carried
                and relative not in files and is_safe_relpath(relative)):
            path = parent.path / relative
            if not path.resolve().is_relative_to(parent.path) or sha256_file(path) != entry["sha256"]:
                raise InputError("STAGE_REUSE_SOURCE_CHANGED: " + relative)
            files[relative] = path.read_bytes()
    if "html" in carried:
        sidecar = document(parent, "sidecar").copy()
        sidecar = {key: value for key, value in sidecar.items() if not key.startswith("raw_html_")}
        sidecar.update(release_cycle_id=document(cycle, "workflow")["release_cycle_id"],
                       html_path=sidecar_html_path(cycle, deliverable_html_path(cycle)),
                       reused_from=parent_entry["release_cycle_id"])
        files[CYCLE_FILES["sidecar"]] = dump_json_text(sidecar).encode()
    if through == "G4":
        _carry_web_reports(cycle, parent, source_paths, files)
    files[record_path] = dump_json_text({
        "strategy": "AUTO_REUSE", "decision": "REUSE", "execution": "REUSED",
        "directive_source": directive, "through": approval_scope, "web_approval_reused": through == "G4",
        "parent_release_version": parent_entry["release_version"],
        "parent_cycle_id": parent_entry["release_cycle_id"],
        "approved_inputs": {name: historical[name] for name in GATE_INPUTS[through]},
        "approval_events": {gate: source[gate]["approval_event"] for gate in STAGES if gate <= through},
        "files": {relative: sha256_bytes(data) for relative, data in files.items()},
    }).encode()
    empty_ledgers = {CYCLE_FILES["evidence"]: "evidence", CYCLE_FILES["claims"]: "claims", CYCLE_FILES["gaps"]: "gaps"}
    for relative in files:
        path = cycle.path / relative
        if not path.resolve().is_relative_to(cycle.path):
            raise InputError("STAGE_REUSE_IMPORT_WOULD_OVERWRITE: " + relative)
        if path.exists():
            key = empty_ledgers.get(relative)
            blank = {"schema_version": "1.0", "release_cycle_id": document(cycle, "workflow")["release_cycle_id"],
                     key: []}
            if key in {"evidence", "claims"}:
                blank["execution_mode"] = document(cycle, "requirements")["execution_mode"]
            if (not key or document(cycle, key) != blank
                    or manifest_entries(cycle).get(relative, {}).get("sha256") != sha256_file(path)):
                raise InputError("STAGE_REUSE_IMPORT_WOULD_OVERWRITE: " + relative)
    # The existing batch writer and recovery journal operate on UTF-8 text.
    for relative, data in files.items():
        try:
            data.decode("utf-8")
        except UnicodeError as error:
            raise InputError("STAGE_REUSE_NON_TEXT_ASSET: " + relative) from error
    return files


def _carry_web_reports(cycle: Cycle, parent: Cycle, source_paths: dict, files: dict) -> None:
    """Copy the measured evidence, preserving its timestamp, hashes and verdict."""
    render, _ = read_json_strict(source_paths["render"])
    export, _ = read_json_strict(source_paths["export"])
    if "browser_evidence_file" in render:
        binding = render["browser_evidence_file"]
        source = (parent.path / binding["path"]).resolve()
        if not source.is_relative_to(parent.path):
            raise InputError("STAGE_REUSE_BROWSER_EVIDENCE_NOT_PORTABLE")
        evidence = source.read_bytes()
        if sha256_bytes(evidence) != binding["sha256"] or len(evidence) != binding["bytes"]:
            raise InputError("STAGE_REUSE_BROWSER_EVIDENCE_CHANGED")
        new_path = "07-validation/reused-browser-evidence.json"
        files[new_path] = evidence
        binding["path"] = new_path
    for name, report in (("render", render), ("export", export)):
        report.update(html=sidecar_html_path(cycle, deliverable_html_path(cycle)),
                      reuse_source=document(parent, "workflow")["release_cycle_id"])
        files[source_paths[name].relative_to(parent.path).as_posix()] = dump_json_text(report).encode()


def inherited_g3(cycle: Cycle, store: SchemaStore) -> dict | None:
    """Validate a carried approval against its original cycle, never as a new review."""
    path = cycle.path / REUSE_RECORD
    if not path.is_file() or cycle.reviews:
        return None
    value, record = read_json_strict(path)
    if not isinstance(value, dict) or value.get("through") != "G3":
        return None
    if manifest_entries(cycle).get(REUSE_RECORD, {}).get("sha256") != record.sha256:
        raise InputError("STAGE_REUSE_UNREGISTERED_APPROVAL")
    parent = load_cycle(resolve_release_cycle(cycle.path.parents[1], value["parent_release_version"]))
    entry = reuse_parent(cycle, parent)
    actual = fingerprints(cycle)
    old = fingerprints(parent)
    if entry["release_cycle_id"] != value.get("parent_cycle_id") or any(
        actual.get(name) is None or actual.get(name) != old.get(name) or actual.get(name) != value["approved_inputs"].get(name)
        for name in GATE_INPUTS["G3"]
    ):
        raise InputError("STAGE_REUSE_APPROVAL_INPUTS_CHANGED")
    if approval_event(parent, "G3").get("event_id") != value["approval_events"].get("G3"):
        raise InputError("STAGE_REUSE_APPROVAL_EVENT_CHANGED")
    review: dict[str, Any] = {}
    problems = _probe(parent, "G3", store, Transitions(), review)
    if problems:
        raise InputError("STAGE_REUSE_PARENT_G3_FAILED: " + ", ".join(problems))
    return {
        **review, "execution": "REUSED",
        "reused_from": entry["release_cycle_id"], "source_approval_event": value["approval_events"]["G3"],
    }
