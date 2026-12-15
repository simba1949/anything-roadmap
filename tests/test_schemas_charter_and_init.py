"""Regression tests for project.json schema, init_project pre-mkdir checks, charter gates, and Deep schemas (Items 5, 6, 7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import init_project
import roadmap_checks as checks
import roadmap_runtime as rt


def _write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _lite_policy(*, version: str = "2.0.0") -> dict:
    p = json.loads((rt.TEMPLATE_DIR / "quality-policy.lite.json").read_text(encoding="utf-8"))
    p["policy_version"] = version
    return p


def _confirmed_req(policy_bytes: bytes, *, slug: str = "demo-proj") -> dict:
    payload = {
        "schema_version": "1.0",
        "requirements_id": "req-1",
        "project_id": slug,
        "title": "Demo",
        "learning_object_type": "domain",
        "learner_background": "Dev",
        "goals": ["Learn"],
        "depth": "basic",
        "target_version": "1.0",
        "as_of_date": "2026-12-14",
        "language": "zh-CN",
        "time_budget_hours": 10,
        "estimated_work": "10h",
        "scope_tier": "Lite",
        "execution_mode": "PRODUCTION",
        "included_scope": [{"scope_id": "sc-1", "description": "Core", "required": True}],
        "excluded_scope": [],
    }
    return {
        **payload,
        "confirmation": {
            "kind": "USER",
            "decision": "ACCEPTED",
            "actor": "tester",
            "text": "ok",
            "confirmed_at": "2026-12-14T00:00:00+08:00",
            "evidence_ref": "confirm.txt",
            "input_hashes": {
                "requirements_payload_sha256": rt.requirements_payload_sha256(payload),
                "quality_policy_sha256": rt.sha256_bytes(policy_bytes),
            },
        },
    }


def test_project_schema_and_init_project_pre_mkdir_validation(tmp_path: Path) -> None:
    store = rt.SchemaStore()
    valid_project = {
        "schema_version": "1.0",
        "project_id": "demo-proj",
        "slug": "demo-proj",
        "title": "Demo",
        "releases_index": "releases/index.json",
        "release_layout": "versioned",
        "release_version": "0.0.1",
        "created_at": "2026-12-14T00:00:00+08:00",
    }
    assert store.definition_errors("common", "project", valid_project) == []
    assert store.definition_errors("common", "project", {**valid_project, "release_version": "bad"}) != []

    policy_path = _write_json(tmp_path / "policy.json", _lite_policy(version="2.1.0"))
    req_path = _write_json(tmp_path / "req.json", _confirmed_req(policy_path.read_bytes()))

    # Bad slug must fail BEFORE creating project directory
    bad_proj_dir = tmp_path / "should_not_exist"
    code = init_project.main([
        "--project", str(bad_proj_dir),
        "--slug", "Bad_Slug!",
        "--title", "Demo",
        "--requirements", str(req_path),
        "--policy", str(policy_path),
    ])
    assert code == 1
    assert not bad_proj_dir.exists()

    # Valid init writes schema_version and passes schema validation
    good_proj_dir = tmp_path / "good_proj"
    code = init_project.main([
        "--project", str(good_proj_dir),
        "--slug", "demo-proj",
        "--title", "Demo",
        "--requirements", str(req_path),
        "--policy", str(policy_path),
    ])
    assert code == 0
    written_project = json.loads((good_proj_dir / "project.json").read_text(encoding="utf-8"))
    assert written_project["schema_version"] == "1.0"
    assert store.definition_errors("common", "project", written_project) == []


def test_quality_policy_v2_pattern_and_workflow_contract_active() -> None:
    store = rt.SchemaStore()
    p21 = _lite_policy(version="2.1.0")
    assert store.errors("quality-policy", p21) == []

    contract = json.loads(rt.CONTRACT_PATH.read_text(encoding="utf-8"))
    assert contract["status"] == "ACTIVE"
    assert "proposed_additions" not in contract
    t = rt.Transitions()
    assert t.is_allowed("RESEARCH_PHASE2", "ARCHITECTURE_DESIGN")
    assert t.guard("EVIDENCE_PHASE2", "ARCHITECTURE_DESIGN") == "ARCHITECTURE_FEEDBACK_RECORDED"
    assert "G3" in t.invalidations("RESEARCH_PHASE2", "ARCHITECTURE_DESIGN")


def test_deep_report_schema_branches_and_calibration_v2() -> None:
    store = rt.SchemaStore()
    base_report: dict[str, Any] = {
        "schema_version": "1.0",
        "review_id": "rev-1",
        "request_id": "req-1",
        "review_type": "BLIND_REVIEW",
        "review_profile": "DEEP_SHARDED_DUAL_REVIEW",
        "reviewer_run_id": "run-1",
        "execution_mode": "PRODUCTION",
        "independence_level": "LEVEL_A",
        "attestation_level": "HOST_LOGGED",
        "isolation_level": "READ_ONLY_PACKAGE",
        "run_evidence_ref": "05-review/req-1/run.log",
        "input_hashes": {
            "requirements_sha256": "a" * 64,
            "architecture_sha256": "b" * 64,
            "quality_policy_sha256": "c" * 64,
            "learning_map_sha256": "d" * 64,
        },
        "scores": None,
        "review_scope": {"kind": "SHARD", "shard_id": "s1"},
        "shard_id": "s1",
        "scope_scores": {
            "knowledge_accuracy": 95,
            "depth_explanation": 95,
            "teaching_practice": 95,
            "evidence_traceability": 95,
        },
        "scope_score": {"num": 95, "den": 1},
        "package_payload_sha256": "e" * 64,
        "findings": [],
        "claim_coverage_audit": {
            "assigned_node_ids": ["n1"],
            "checked_node_ids": ["n1"],
            "unregistered_core_claim_count": 0,
            "coverage_complete": True,
        },
        "source_spotchecks": [],
        "calibration": {
            "policy": "BEST_EFFORT",
            "status": "INCONCLUSIVE",
            "reason": "NONE",
            "model": "gpt-5",
            "evidence_level": "NONE",
            "minimum_level": "E2",
            "limitations": "limited",
            "calibration_set_version": None,
            "evidence_ref": None,
        },
        "adjudication": {"round_number": 1, "peer_score": None, "score_delta": None, "third_review_required": False, "consensus_method": None, "consensus_score": None},
        "closure_results": [],
        "verdict": "PASS",
        "created_at": "2026-12-14T00:00:00+08:00",
    }
    assert store.errors("review-report", base_report) == []

    # Branch A forbids integration_checks, requires review_scope.shard_id and scope_score
    bad_a1 = {**base_report, "integration_checks": []}
    assert store.errors("review-report", bad_a1) != []
    bad_a2 = {**base_report, "review_scope": {"kind": "SHARD"}}
    assert store.errors("review-report", bad_a2) != []
    bad_a3 = {k: v for k, v in base_report.items() if k != "scope_score"}
    assert store.errors("review-report", bad_a3) != []

    # Calibration partial v2 fields rejected
    bad_cal = {**base_report, "calibration": {"policy": "BEST_EFFORT", "status": "INCONCLUSIVE", "calibration_set_version": None, "evidence_ref": None}}
    assert store.errors("review-report", bad_cal) != []

    # Branch D (Deep CLOSURE_AUDIT) forbids Deep shard/score fields
    closure_base = {
        **{k: v for k, v in base_report.items() if k not in ("review_scope", "shard_id", "scope_scores", "scope_score", "package_payload_sha256")},
        "review_type": "CLOSURE_AUDIT",
        "adjudication": {"round_number": None, "peer_score": None, "score_delta": None, "third_review_required": False, "consensus_method": None, "consensus_score": None},
        "closure_results": [
            {
                "finding_id": "F-1",
                "status": "CLOSED",
                "old_learning_map_sha256": "a" * 64,
                "new_learning_map_sha256": "b" * 64,
                "evidence_ref": "05-review/diff.txt",
            }
        ],
    }
    assert store.errors("review-report", closure_base) == []
    assert store.errors("review-report", {**closure_base, "scope_score": {"num": 90, "den": 1}}) != []


def test_charter_c04_remediation_charter_audit_and_core_kp(tmp_path: Path) -> None:
    cycle_dir = tmp_path / "cycle"
    cycle_dir.mkdir()
    policy_v2 = _lite_policy(version="2.0.0")
    policy_bytes = (json.dumps(policy_v2, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _write_json(cycle_dir / "quality-policy.json", policy_v2)
    req = _confirmed_req(policy_bytes)
    _write_json(cycle_dir / "00-requirements/requirements.json", req)
    req_sha = rt.sha256_file(cycle_dir / "00-requirements/requirements.json")

    # Dangling remediation_node_ids fails C04
    arch: dict[str, Any] = {
        "schema_version": "1.0",
        "architecture_id": "arch-1",
        "architecture_version": "1.0",
        "requirements_sha256": req_sha,
        "nodes": [
            {
                "id": "kp-1",
                "type": "knowledge_point",
                "title": "KP 1",
                "parent_id": None,
                "priority": "core",
                "child_ids": [],
                "prerequisites": [],
                "related_nodes": [],
                "scope_ids": ["sc-1"],
                "learning_outcomes": ["Out 1"],
                "practice_tasks": [{"task": "t", "rubric": "r", "remediation_node_ids": ["ghost-node"]}],
            }
        ],
    }
    _write_json(cycle_dir / "03-architecture/learning-architecture.json", arch)
    cycle = checks.load_cycle(cycle_dir)
    res = rt.new_result("ARCH")
    checks.check_architecture(res, cycle)
    assert any("C04_REMEDIATION_NODE_DANGLING" in e["condition"] for e in res["errors"])

    # Core KP missing selection_rationale / practice_tasks fails check_map on Policy 2.0.0
    arch["nodes"][0].pop("practice_tasks")
    _write_json(cycle_dir / "03-architecture/learning-architecture.json", arch)
    arch_sha = rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json")
    _write_json(
        cycle_dir / "02-evidence/claims-registry.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-demo", "execution_mode": "PRODUCTION", "claims": []},
    )
    fm = {
        "schema_version": "1.0",
        "map_id": "map-1",
        "map_version": "1.0",
        "title": "Demo",
        "learning_object_type": "domain",
        "scope_level": "lite",
        "language": "zh-CN",
        "requirements_id": "req-1",
        "requirements_sha256": req_sha,
        "architecture_id": "arch-1",
        "architecture_sha256": arch_sha,
    }
    node_meta: dict[str, Any] = {**arch["nodes"][0], "evidence_ids": [], "claim_ids": []}
    map_md = (
        "---\n" + json.dumps(fm, ensure_ascii=False, indent=2) + "\n---\n\n"
        "## KP 1\n```roadmap-node\n" + json.dumps(node_meta, ensure_ascii=False, indent=2) + "\n```\n\nBody.\n"
    )
    (cycle_dir / "04-learning-map").mkdir(parents=True, exist_ok=True)
    (cycle_dir / "04-learning-map/learning-map.md").write_text(map_md, encoding="utf-8")

    cycle = checks.load_cycle(cycle_dir)
    map_res = rt.new_result("MAP")
    checks.check_map(map_res, cycle)
    conds = [e["condition"] for e in map_res["errors"]]
    assert "C05_CORE_SELECTION_RATIONALE_MISSING" in conds
    assert "C05_CORE_PRACTICE_TASKS_MISSING" in conds

    # Legacy Policy 1.0.0 keeps compatibility
    _write_json(cycle_dir / "quality-policy.json", _lite_policy(version="1.0.0"))
    cycle_v1 = checks.load_cycle(cycle_dir)
    map_res_v1 = rt.new_result("MAP")
    checks.check_map(map_res_v1, cycle_v1)
    assert map_res_v1["ok"], map_res_v1["errors"]

    # Policy 2.0.0 charter_audit check on BLIND_REVIEW PASS
    assert checks._charter_audit_problems({"review_type": "BLIND_REVIEW", "verdict": "PASS"}, policy_v2)
    assert checks._charter_audit_problems(
        {
            "review_type": "BLIND_REVIEW",
            "verdict": "PASS",
            "charter_audit": {"systematic_learning": "PASS", "pareto_80_20": "FAIL", "whole_before_part": "PASS", "truth_seeking": "PASS"},
        },
        policy_v2,
    )
    assert checks._charter_audit_problems(
        {
            "review_type": "BLIND_REVIEW",
            "verdict": "PASS",
            "charter_audit": {"systematic_learning": "PASS", "pareto_80_20": "PASS", "whole_before_part": "PASS", "truth_seeking": "PASS"},
        },
        policy_v2,
    ) == []
    assert checks._charter_audit_problems({"review_type": "BLIND_REVIEW", "verdict": "PASS"}, _lite_policy(version="1.0.0")) == []
