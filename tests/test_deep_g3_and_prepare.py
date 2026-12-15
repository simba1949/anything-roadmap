"""Regression tests for Deep G3 gate, _prepare_deep_review, and _deep_pairs (Item 1)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import roadmap_checks as checks
import roadmap_runtime as rt
import update_state as us


def _write_json(path: Path, payload: object) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def _base_policy() -> dict:
    path = rt.TEMPLATE_DIR / "quality-policy.deep.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _make_deep_cycle(tmp_path: Path, *, mode: str = "PRODUCTION") -> tuple[Path, dict, dict, bytes]:
    cycle_dir = tmp_path / "cycle"
    cycle_dir.mkdir(parents=True)
    (cycle_dir / ".write-lock").write_bytes(b"")

    policy = _base_policy()
    policy_bytes = _write_json(cycle_dir / "quality-policy.json", policy)
    policy_sha = rt.sha256_bytes(policy_bytes)

    req_payload = {
        "schema_version": "1.0",
        "requirements_id": "req-1",
        "project_id": "proj-1",
        "title": "Deep Test",
        "learning_object_type": "domain",
        "learner_background": "Engineers",
        "goals": ["Learn Deep"],
        "depth": "advanced",
        "target_version": "1.0",
        "as_of_date": "2026-12-14",
        "language": "zh-CN",
        "time_budget_hours": 10,
        "estimated_work": "10h",
        "scope_tier": "Deep",
        "execution_mode": mode,
        "included_scope": [{"scope_id": "sc-1", "description": "Core", "required": True}],
        "excluded_scope": [],
    }
    payload_sha = rt.requirements_payload_sha256(req_payload)
    requirements = {
        **req_payload,
        "confirmation": {
            "kind": "USER" if mode == "PRODUCTION" else "FIXTURE",
            "decision": "ACCEPTED",
            "actor": "tester",
            "text": "ok",
            "confirmed_at": "2026-12-14T00:00:00+08:00",
            "evidence_ref": "00-requirements/confirm.txt",
            "input_hashes": {
                "requirements_payload_sha256": payload_sha,
                "quality_policy_sha256": policy_sha,
            },
        },
    }
    req_bytes = _write_json(cycle_dir / "00-requirements/requirements.json", requirements)

    arch = {
        "schema_version": "1.0",
        "architecture_id": "arch-1",
        "architecture_version": "1.0",
        "requirements_sha256": rt.sha256_bytes(req_bytes),
        "nodes": [
            {
                "id": f"kp-{i}",
                "type": "knowledge_point",
                "title": f"KP {i}",
                "parent_id": None,
                "priority": "core",
                "child_ids": [],
                "prerequisites": [],
                "related_nodes": [],
                "scope_ids": ["sc-1"],
                "learning_outcomes": [f"Outcome {i}"],
                "selection_rationale": "Core",
                "practice_tasks": [{"task": "Do it", "rubric": "Done"}],
            }
            for i in range(1, 7)
        ],
    }
    _write_json(cycle_dir / "03-architecture/learning-architecture.json", arch)
    _write_json(
        cycle_dir / "03-architecture/scope-disposition.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-proj",
            "dispositions": [
                {
                    "scope_id": "sc-1",
                    "status": "VERIFIED_COVERAGE",
                    "node_ids": [f"kp-{i}" for i in range(1, 7)],
                    "gap_ids": [],
                    "reason": "covered",
                    "confirmation": None,
                }
            ],
        },
    )
    _write_json(
        cycle_dir / "02-evidence/evidence-ledger.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-proj", "execution_mode": mode, "evidence": []},
    )
    _write_json(
        cycle_dir / "02-evidence/claims-registry.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-proj", "execution_mode": mode, "claims": []},
    )
    _write_json(
        cycle_dir / "02-evidence/research-gap-register.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-proj", "gaps": []},
    )
    map_bytes = b"# Map\n"
    (cycle_dir / "04-learning-map").mkdir(parents=True, exist_ok=True)
    (cycle_dir / "04-learning-map/learning-map.md").write_bytes(map_bytes)

    manifest = {
        "schema_version": "1.0",
        "release_cycle_id": "cycle-01-proj",
        "manifest_version": 1,
        "path_base": "release_cycle",
        "transaction_id": "a" * 32,
        "artifacts": [],
        "updated_at": "2026-12-14T00:00:00+08:00",
    }
    _write_json(cycle_dir / "manifest.json", manifest)
    manifest_sha = rt.sha256_file(cycle_dir / "manifest.json")
    workflow = {
        "schema_version": "1.0",
        "release_cycle_id": "cycle-01-proj",
        "current_state": "REVIEWING",
        "previous_state": "AUTHORING",
        "resume_state": None,
        "blocked_from_state": None,
        "blocked_reason": None,
        "state_history": [
            {
                "event_id": "EV-001",
                "from_state": "AUTHORING",
                "to_state": "REVIEWING",
                "actor": "anything-roadmap",
                "occurred_at": "2026-12-14T00:00:00+08:00",
                "input_hashes": {},
                "gate_results": {},
                "reason": "review",
            }
        ],
        "last_transition": {
            "event_id": "EV-001",
            "from_state": "AUTHORING",
            "to_state": "REVIEWING",
            "actor": "anything-roadmap",
            "occurred_at": "2026-12-14T00:00:00+08:00",
            "input_hashes": {},
            "gate_results": {},
            "reason": "review",
        },
        "manifest_sha256": manifest_sha,
        "transaction_id": "a" * 32,
        "updated_at": "2026-12-14T00:00:00+08:00",
    }
    _write_json(cycle_dir / "workflow-state.json", workflow)

    freeze_doc = {
        "schema_version": "1.0",
        "status": "FROZEN",
        "frozen_at": "2026-12-14T00:00:00+08:00",
        "frozen_by": "tester",
        "learning_map_path": "04-learning-map/learning-map.md",
        "learning_map_sha256": rt.sha256_bytes(map_bytes),
        "learning_map_bytes": len(map_bytes),
    }
    _write_json(cycle_dir / "05-review/final-text.freeze.json", freeze_doc)

    return cycle_dir, policy, arch, map_bytes


def _build_plan_and_approval(cycle_dir: Path, policy: dict) -> tuple[dict, str, dict, str]:
    c_req = {
        "schema_version": "1.0",
        "request_id": "c-req-1",
        "release_cycle_id": "cycle-01-proj",
        "review_type": "ARCHITECTURE_REVIEW",
        "review_profile": rt.DEEP_PROFILE,
        "execution_mode": "PRODUCTION",
        "assigned_node_ids": [f"kp-{i}" for i in range(1, 7)],
        "input_hashes": {
            "requirements_sha256": rt.sha256_file(cycle_dir / "00-requirements/requirements.json"),
            "architecture_sha256": rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json"),
            "quality_policy_sha256": rt.sha256_file(cycle_dir / "quality-policy.json"),
            "learning_map_sha256": rt.sha256_file(cycle_dir / "04-learning-map/learning-map.md"),
            "scope_sha256": rt.sha256_file(cycle_dir / "03-architecture/scope-disposition.json"),
        },
        "package_files": [{"path": "03-architecture/learning-architecture.json", "sha256": rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json"), "bytes": (cycle_dir / "03-architecture/learning-architecture.json").stat().st_size}],
        "excluded_input_categories": ["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"],
        "finding_ids": [],
        "created_at": "2026-12-14T00:00:00+08:00",
    }
    _write_json(cycle_dir / "05-review/c-req-1/review-request.json", c_req)
    c_rep = {
        "schema_version": "1.0",
        "review_id": "rev-c-1",
        "request_id": "c-req-1",
        "review_type": "ARCHITECTURE_REVIEW",
        "review_profile": rt.DEEP_PROFILE,
        "reviewer_run_id": "run-c-1",
        "execution_mode": "PRODUCTION",
        "independence_level": "LEVEL_A",
        "attestation_level": "HOST_LOGGED",
        "isolation_level": "READ_ONLY_PACKAGE",
        "run_evidence_ref": "05-review/c-req-1/evidence.log",
        "input_hashes": c_req["input_hashes"],
        "scores": None,
        "findings": [],
        "claim_coverage_audit": {
            "assigned_node_ids": [f"kp-{i}" for i in range(1, 7)],
            "checked_node_ids": [f"kp-{i}" for i in range(1, 7)],
            "unregistered_core_claim_count": 0,
            "coverage_complete": True,
        },
        "source_spotchecks": [],
        "calibration": {"calibration_set_version": None, "status": "INCONCLUSIVE", "evidence_ref": None},
        "adjudication": {"round_number": None, "peer_score": None, "score_delta": None, "third_review_required": False, "consensus_method": None, "consensus_score": None},
        "closure_results": [],
        "verdict": "PASS",
        "created_at": "2026-12-14T00:01:00+08:00",
    }
    _write_json(cycle_dir / "05-review/c-req-1/review-report.json", c_rep)
    _write_json(
        cycle_dir / "05-review/c-req-1/acceptance.json",
        {
            "schema_version": "1.0",
            "request_id": "c-req-1",
            "accepted_at": "2026-12-14T00:02:00+08:00",
            "decision": "ACCEPTED",
            "request_sha256": rt.sha256_file(cycle_dir / "05-review/c-req-1/review-request.json"),
            "report_sha256": rt.sha256_file(cycle_dir / "05-review/c-req-1/review-report.json"),
            "verdict": "PASS",
            "scores_total": None,
            "input_hashes": c_req["input_hashes"],
        },
    )

    shards = [
        {"shard_id": "s1", "title": "Shard 1", "node_ids": ["kp-1", "kp-2"], "knowledge_point_count": 2, "risk_factor": "1.0", "weight_numerator": 2000000, "boundary_dependencies": []},
        {"shard_id": "s2", "title": "Shard 2", "node_ids": ["kp-3", "kp-4"], "knowledge_point_count": 2, "risk_factor": "1.0", "weight_numerator": 2000000, "boundary_dependencies": []},
        {"shard_id": "s3", "title": "Shard 3", "node_ids": ["kp-5", "kp-6"], "knowledge_point_count": 2, "risk_factor": "1.0", "weight_numerator": 2000000, "boundary_dependencies": []},
    ]
    plan: dict[str, Any] = {
        "schema_version": "1.5",
        "release_cycle_id": "cycle-01-proj",
        "shards": shards,
        "global_review": {
            "required_checks": list(rt.GLOBAL_CHECKS),
            "assigned_node_ids": [f"kp-{i}" for i in range(1, 7)],
        },
        "g1_binding": {
            "confirmation_evidence_ref": "00-requirements/confirm.txt",
            "confirmed_at": "2026-12-14T00:00:00+08:00",
            "policy_version": policy["policy_version"],
            "quality_policy_sha256": rt.sha256_file(cycle_dir / "quality-policy.json"),
            "deep_report_scope_min_enabled": True,
            "deep_scope_consensus_min_enabled": False,
        },
        "approval_hashes": {
            "architecture_request_sha256": rt.sha256_file(cycle_dir / "05-review/c-req-1/review-request.json"),
            "architecture_report_sha256": rt.sha256_file(cycle_dir / "05-review/c-req-1/review-report.json"),
            "architecture_sha256": rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json"),
            "scope_sha256": rt.sha256_file(cycle_dir / "03-architecture/scope-disposition.json"),
            "accepted_at": "2026-12-14T00:02:00+08:00",
        },
        "aggregation": {
            "method": rt.APPROVED_DIMENSION_BLOCK,
            "dimension_weights": dict(rt.DIMENSION_WEIGHTS),
            "block_dimensions": {k: list(v) for k, v in rt.BLOCK_DIMENSIONS.items()},
            "scope_denominator": dict(rt.SCOPE_DENOMINATOR),
            "weight_denominator": 6000000,
            "release_threshold": 90,
            "comparison": rt.EXACT_RATIONAL_COMPARISON,
            "display_rounding": rt.HALF_UP_DISPLAY,
            "unreported_weight_policy": rt.INCOMPLETE_POLICY,
        },
        "input_hashes": {
            "requirements_sha256": rt.sha256_file(cycle_dir / "00-requirements/requirements.json"),
            "architecture_sha256": rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json"),
            "scope_sha256": rt.sha256_file(cycle_dir / "03-architecture/scope-disposition.json"),
            "quality_policy_sha256": rt.sha256_file(cycle_dir / "quality-policy.json"),
            "learning_map_sha256": rt.sha256_file(cycle_dir / "04-learning-map/learning-map.md"),
            "final_text_freeze_sha256": rt.sha256_file(cycle_dir / "05-review/final-text.freeze.json"),
        },
    }
    _write_json(cycle_dir / "05-review/deep-shard-plan.json", plan)
    plan_sha = rt.sha256_file(cycle_dir / "05-review/deep-shard-plan.json")
    approval = {
        "request_sha256": plan["approval_hashes"]["architecture_request_sha256"],
        "report_sha256": plan["approval_hashes"]["architecture_report_sha256"],
        "architecture_sha256": plan["approval_hashes"]["architecture_sha256"],
        "scope_sha256": plan["approval_hashes"]["scope_sha256"],
    }
    return plan, plan_sha, approval, rt.sha256_file(cycle_dir / "05-review/final-text.freeze.json")


def test_prepare_deep_review_rejects_forbidden_package(tmp_path: Path) -> None:
    cycle_dir, policy, _, _ = _make_deep_cycle(tmp_path)
    _build_plan_and_approval(cycle_dir, policy)
    (cycle_dir / "05-review/author-process-notes.md").write_text("leak", encoding="utf-8")
    cycle = checks.load_cycle(cycle_dir)
    result = rt.new_result("REVIEW_PREPARED")
    store = rt.SchemaStore()
    args = SimpleNamespace(
        request_id="req-forbidden-1",
        review_type="BLIND_REVIEW",
        review_scope="SHARD",
        shard_id="s1",
        package=["05-review/author-process-notes.md"],
        assigned_node_ids="",
        finding_ids="",
        output=None,
        dry_run=True,
    )
    us._prepare_deep_review(args, result, store, cycle, policy, cycle.json["requirements"])
    assert not result["ok"]
    assert any("C14_FORBIDDEN_REVIEW_INPUT" in e["condition"] for e in result["errors"])


def test_deep_pairs_checks_all_package_files_for_forbidden_input(tmp_path: Path) -> None:
    cycle_dir, policy, _, _ = _make_deep_cycle(tmp_path)
    plan, plan_sha, _, freeze_sha = _build_plan_and_approval(cycle_dir, policy)
    pkg_path = checks.package_path(cycle_dir / checks.DEEP_PACKAGES_REL, "shard-s1", plan_sha)
    payload = checks.expected_package_payload(plan, "SHARD", "s1")
    _write_json(
        pkg_path,
        {
            "schema_version": "1.0",
            "kind": "DEEP_REVIEW_PACKAGE",
            "review_scope": {"kind": "SHARD", "shard_id": "s1"},
            "shard_id": "s1",
            "plan_sha256": plan_sha,
            "final_text_freeze_sha256": freeze_sha,
            "learning_map_sha256": rt.sha256_file(cycle_dir / "04-learning-map/learning-map.md"),
            "package_payload_sha256": checks.package_payload_sha256(payload),
            "payload": payload,
        },
    )
    extra_forbidden = cycle_dir / "05-review/peer-report-leak.json"
    _write_json(extra_forbidden, {"score": 99})
    req = {
        "schema_version": "1.0",
        "request_id": "req-s1-1",
        "release_cycle_id": "cycle-01-proj",
        "review_type": "BLIND_REVIEW",
        "review_profile": rt.DEEP_PROFILE,
        "execution_mode": "PRODUCTION",
        "assigned_node_ids": ["kp-1", "kp-2"],
        "input_hashes": {
            **plan["input_hashes"],
            "shard_plan_sha256": plan_sha,
        },
        "package_files": [
            {"path": pkg_path.relative_to(cycle_dir).as_posix(), "sha256": rt.sha256_file(pkg_path), "bytes": pkg_path.stat().st_size},
            {"path": "05-review/peer-report-leak.json", "sha256": rt.sha256_file(extra_forbidden), "bytes": extra_forbidden.stat().st_size},
        ],
        "excluded_input_categories": ["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"],
        "finding_ids": [],
        "created_at": "2026-12-14T00:03:00+08:00",
        "review_scope": {"kind": "SHARD", "shard_id": "s1"},
        "shard_id": "s1",
    }
    _write_json(cycle_dir / "05-review/req-s1-1/review-request.json", req)
    cycle = checks.load_cycle(cycle_dir)
    pairs = checks._deep_pairs(cycle)
    pair = next(item for item in pairs if item["request_id"] == "req-s1-1")
    assert pair["package_problem"] is not None
    assert "C14_FORBIDDEN_REVIEW_INPUT" in pair["package_problem"]


def _make_scope_report(
    request_id: str,
    kind: str,
    shard_id: str | None,
    plan: dict,
    plan_sha: str,
    *,
    run_id: str,
    verdict: str = "PASS",
    exec_mode: str = "PRODUCTION",
    findings: list | None = None,
    unregistered_core: int = 0,
    coverage_complete: bool = True,
    charter_audit: dict | None = None,
) -> tuple[dict, dict]:
    scope = {"kind": kind}
    if shard_id:
        scope["shard_id"] = shard_id
    assigned = (
        next(s["node_ids"] for s in plan["shards"] if s["shard_id"] == shard_id)
        if kind == "SHARD"
        else plan["global_review"]["assigned_node_ids"]
    )
    payload = checks.expected_package_payload(plan, kind, shard_id)
    payload_sha = checks.package_payload_sha256(payload)
    req = {
        "schema_version": "1.0",
        "request_id": request_id,
        "release_cycle_id": "cycle-01-proj",
        "review_type": "BLIND_REVIEW",
        "review_profile": rt.DEEP_PROFILE,
        "execution_mode": exec_mode,
        "assigned_node_ids": assigned,
        "input_hashes": {
            **plan["input_hashes"],
            "shard_plan_sha256": plan_sha,
        },
        "package_files": [{"path": "04-learning-map/learning-map.md", "sha256": plan["input_hashes"]["learning_map_sha256"], "bytes": 6}],
        "excluded_input_categories": ["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"],
        "finding_ids": [],
        "created_at": "2026-12-14T00:05:00+08:00",
        "review_scope": scope,
    }
    if shard_id:
        req["shard_id"] = shard_id
    if kind == "SHARD":
        scope_scores = {k: 95 for k in rt.BLOCK_DIMENSIONS["SHARD"]}
        integration = None
    else:
        scope_scores = {k: 95 for k in rt.BLOCK_DIMENSIONS["GLOBAL"]}
        integration = [
            {"check_id": cid, "status": "PASS", "finding_ids": [], "summary": "ok", "evidence_ref": "04-learning-map/learning-map.md"}
            for cid in rt.GLOBAL_CHECKS
        ]
    rep = {
        "schema_version": "1.0",
        "review_id": "rev-" + request_id,
        "request_id": request_id,
        "review_type": "BLIND_REVIEW",
        "review_profile": rt.DEEP_PROFILE,
        "reviewer_run_id": run_id,
        "execution_mode": exec_mode,
        "independence_level": "LEVEL_A",
        "attestation_level": "HOST_LOGGED",
        "isolation_level": "READ_ONLY_PACKAGE",
        "run_evidence_ref": f"05-review/{request_id}/run.log",
        "input_hashes": {k: plan["input_hashes"][k] for k in ("requirements_sha256", "architecture_sha256", "quality_policy_sha256", "learning_map_sha256")},
        "scores": None,
        "review_scope": scope,
        "scope_scores": scope_scores,
        "scope_score": {"num": 95, "den": 1},
        "package_payload_sha256": payload_sha,
        "findings": findings or [],
        "claim_coverage_audit": {
            "assigned_node_ids": assigned,
            "checked_node_ids": assigned,
            "unregistered_core_claim_count": unregistered_core,
            "coverage_complete": coverage_complete,
        },
        "source_spotchecks": [],
        "calibration": {"calibration_set_version": None, "status": "INCONCLUSIVE", "evidence_ref": None},
        "adjudication": {"round_number": 1, "peer_score": None, "score_delta": None, "third_review_required": False, "consensus_method": None, "consensus_score": None},
        "closure_results": [],
        "charter_audit": charter_audit or {
            "systematic_learning": "PASS",
            "pareto_80_20": "PASS",
            "whole_before_part": "PASS",
            "truth_seeking": "PASS",
        },
        "verdict": verdict,
        "created_at": "2026-12-14T00:06:00+08:00",
    }
    if shard_id:
        rep["shard_id"] = shard_id
    if integration is not None:
        rep["integration_checks"] = integration
    return req, rep


def _build_valid_cycle_data(tmp_path: Path, *, mode: str = "PRODUCTION") -> tuple[Path, dict, dict, str, dict[str, Any]]:
    cycle_dir, policy, arch, map_bytes = _make_deep_cycle(tmp_path, mode=mode)
    plan, plan_sha, approval, freeze_sha = _build_plan_and_approval(cycle_dir, policy)
    reviews = []
    for scope_key, kind, sid in (("shard-s1", "SHARD", "s1"), ("shard-s2", "SHARD", "s2"), ("shard-s3", "SHARD", "s3"), ("global", "GLOBAL", None)):
        for idx in (1, 2):
            rid = f"{scope_key}-r{idx}"
            req, rep = _make_scope_report(rid, kind, sid, plan, plan_sha, run_id=f"run-{rid}", exec_mode=mode)
            _write_json(cycle_dir / f"05-review/{rid}/review-request.json", req)
            _write_json(cycle_dir / f"05-review/{rid}/review-report.json", rep)
            reviews.append({"request_id": rid, "request": req, "report": rep, "review_round": 1})
    cycle_data: dict[str, Any] = {
        "policy": {**policy, "_quality_policy_sha256": plan["input_hashes"]["quality_policy_sha256"]},
        "requirements": json.loads((cycle_dir / "00-requirements/requirements.json").read_text(encoding="utf-8")),
        "architecture": arch,
        "plan": plan,
        "plan_sha256": plan_sha,
        "plan_bytes": (cycle_dir / "05-review/deep-shard-plan.json").stat().st_size,
        "freeze": json.loads((cycle_dir / "05-review/final-text.freeze.json").read_text(encoding="utf-8")),
        "freeze_sha256": freeze_sha,
        "learning_map": {"bytes": map_bytes, "sha256": rt.sha256_bytes(map_bytes)},
        "actual_input_hashes": plan["input_hashes"],
        "architecture_approval": approval,
        "architecture_approval_problem": None,
        "reviews": reviews,
        "adjudications": {},
        "pending": {},
        "acceptance_problems": [],
        "binding_problems": [],
        "package_file_hashes": {},
        "enforce_qualification": False,
        "enforce_coverage": True,
    }
    return cycle_dir, policy, plan, plan_sha, cycle_data


def test_prepare_deep_shards_rejects_null_node_ids_and_accepts_valid_plan(tmp_path: Path) -> None:
    cycle_dir, policy, _, _ = _make_deep_cycle(tmp_path)
    plan, _, _, _ = _build_plan_and_approval(cycle_dir, policy)
    target = cycle_dir / "05-review/deep-shard-plan.json"
    original = target.read_bytes()

    bad = json.loads(json.dumps(plan))
    bad["shards"][0]["node_ids"] = None
    bad_path = tmp_path / "bad-plan.json"
    _write_json(bad_path, bad)
    bad_out = tmp_path / "bad-out.json"
    code = us.main(
        ["prepare-deep-shards", "--cycle", str(cycle_dir), "--plan", str(bad_path), "--output", str(bad_out)]
    )
    assert code == 1
    bad_result = json.loads(bad_out.read_text(encoding="utf-8"))
    assert bad_result["ok"] is False
    assert bad_result["code"] == "DEEP_SHARDS_REFUSED"
    conditions = [error["condition"] for error in bad_result["errors"]]
    assert any(
        condition.startswith("G3_DEEP_SHARD_PLAN_INVALID: SCHEMA: deep-shard-plan/shards/0/node_ids:")
        for condition in conditions
    )
    assert "G3_DEEP_SHARD_PLAN_INVALID: node_ids must be non-empty" in conditions
    assert target.read_bytes() == original

    valid_path = tmp_path / "valid-plan.json"
    _write_json(valid_path, plan)
    target.unlink()
    ok_out = tmp_path / "ok-out.json"
    code_ok = us.main(
        ["prepare-deep-shards", "--cycle", str(cycle_dir), "--plan", str(valid_path), "--output", str(ok_out)]
    )
    assert code_ok == 0
    ok_result = json.loads(ok_out.read_text(encoding="utf-8"))
    assert ok_result["ok"] is True
    assert ok_result["code"] == "DEEP_SHARDS_PREPARED"
    assert ok_result["data"]["shards"] == ["s1", "s2", "s3"]
    assert target.is_file()


def test_deep_g3_ignores_superseded_blind_reviews(tmp_path: Path) -> None:
    _, _, plan, plan_sha, cycle_data = _build_valid_cycle_data(tmp_path)
    stale_req, stale_rep = _make_scope_report("stale-r1", "SHARD", "s1", plan, "0" * 64, run_id="stale-run", verdict="NEEDS_REVISION")
    stale_req["input_hashes"]["final_text_freeze_sha256"] = "1" * 64
    cycle_data["reviews"].append({"request_id": "stale-r1", "request": stale_req, "report": stale_rep, "review_round": 3})
    out = checks.deep_g3(cycle_data)
    assert out["problems"] == []


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        ("open_p0", "C17_BLOCKING_FINDING_OPEN"),
        ("unregistered_core", "C17_UNREGISTERED_CORE_ASSERTION"),
        ("incomplete_cov", "C16_REVIEW_COVERAGE_INCOMPLETE"),
        ("fixture_pass", "C09_FIXTURE_CANNOT_PASS"),
        ("self_closed_p1", "C17_CLOSED_WITHOUT_CLOSURE_AUDIT"),
    ],
)
def test_deep_g3_enforces_c17_c16_c09_checks(tmp_path: Path, mutator: str, expected_code: str) -> None:
    mode = "OFFLINE_FIXTURE" if mutator == "fixture_pass" else "PRODUCTION"
    cycle_dir, policy, plan, plan_sha, cycle_data = _build_valid_cycle_data(tmp_path, mode=mode)
    target = cycle_data["reviews"][0]["report"]
    if mutator == "open_p0":
        target["findings"] = [
            {"finding_id": "F-01", "severity": "P0", "category": "FACTUAL", "location": "kp-1", "description": "bad", "status": "OPEN"}
        ]
    elif mutator == "unregistered_core":
        target["claim_coverage_audit"]["unregistered_core_claim_count"] = 2
    elif mutator == "incomplete_cov":
        target["claim_coverage_audit"]["coverage_complete"] = False
    elif mutator == "self_closed_p1":
        target["findings"] = [
            {"finding_id": "F-02", "severity": "P1", "category": "FACTUAL", "location": "kp-1", "description": "self closed", "status": "CLOSED"}
        ]
    _write_json(cycle_dir / f"05-review/{target['request_id']}/review-report.json", target)

    if mutator == "self_closed_p1":
        cycle = checks.load_cycle(cycle_dir)
        cycle_data["reviews"] = []
        result = rt.new_result("GATE")
        store = rt.SchemaStore()
        summary = checks._deep_g3(result, cycle, store=store, policy=policy)
        codes = {p["code"] for p in summary["problems"]}
        assert expected_code in codes
        assert not result["ok"]
    else:
        out = checks.deep_g3(cycle_data)
        codes = {p["code"] for p in out["problems"]}
        assert expected_code in codes
