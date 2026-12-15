"""Regression tests for update_state operations, schema checks in validate_claims/map, and validate_skill_dist (Item 11)."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
import pytest

import roadmap_checks as checks
import roadmap_runtime as rt
import update_state as us
import validate_claims
import validate_map
import validate_skill_dist as vsd


def _write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _init_standard_cycle(tmp_path: Path, *, state: str = "REVIEWING") -> Path:
    cycle_dir = tmp_path / "cycle"
    cycle_dir.mkdir(parents=True)
    (cycle_dir / ".write-lock").write_bytes(b"")
    policy = json.loads((rt.TEMPLATE_DIR / "quality-policy.standard.json").read_text(encoding="utf-8"))
    _write_json(cycle_dir / "quality-policy.json", policy)
    policy_sha = rt.sha256_file(cycle_dir / "quality-policy.json")

    req_payload = {
        "schema_version": "1.0",
        "requirements_id": "req-1",
        "project_id": "proj-1",
        "title": "Std",
        "learning_object_type": "domain",
        "learner_background": "Dev",
        "goals": ["Learn"],
        "depth": "basic",
        "target_version": "1.0",
        "as_of_date": "2026-12-14",
        "language": "zh-CN",
        "time_budget_hours": 10,
        "estimated_work": "10h",
        "scope_tier": "Standard",
        "execution_mode": "PRODUCTION",
        "included_scope": [{"scope_id": "sc-1", "description": "Core", "required": True}],
        "excluded_scope": [],
    }
    req = {
        **req_payload,
        "confirmation": {
            "kind": "USER",
            "decision": "ACCEPTED",
            "actor": "tester",
            "text": "ok",
            "confirmed_at": "2026-12-14T00:00:00+08:00",
            "evidence_ref": "confirm.txt",
            "input_hashes": {
                "requirements_payload_sha256": rt.requirements_payload_sha256(req_payload),
                "quality_policy_sha256": policy_sha,
            },
        },
    }
    _write_json(cycle_dir / "00-requirements/requirements.json", req)
    _write_json(
        cycle_dir / "02-evidence/evidence-ledger.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-proj", "execution_mode": "PRODUCTION", "evidence": []},
    )
    _write_json(
        cycle_dir / "02-evidence/claims-registry.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-proj", "execution_mode": "PRODUCTION", "claims": []},
    )
    _write_json(
        cycle_dir / "02-evidence/research-gap-register.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-proj", "gaps": []},
    )
    _write_json(
        cycle_dir / "03-architecture/learning-architecture.json",
        {
            "schema_version": "1.0",
            "architecture_id": "arch-1",
            "architecture_version": "1.0",
            "requirements_sha256": rt.sha256_file(cycle_dir / "00-requirements/requirements.json"),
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
                }
            ],
        },
    )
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
    msha = rt.sha256_file(cycle_dir / "manifest.json")
    ev = {
        "event_id": "EV-001",
        "from_state": "AUTHORING",
        "to_state": state,
        "actor": "anything-roadmap",
        "occurred_at": "2026-12-14T00:00:00+08:00",
        "input_hashes": {},
        "gate_results": {},
        "reason": "init",
    }
    workflow = {
        "schema_version": "1.0",
        "release_cycle_id": "cycle-01-proj",
        "current_state": state,
        "previous_state": "AUTHORING",
        "resume_state": None,
        "blocked_from_state": None,
        "blocked_reason": None,
        "state_history": [ev],
        "last_transition": ev,
        "manifest_sha256": msha,
        "transaction_id": "a" * 32,
        "updated_at": "2026-12-14T00:00:00+08:00",
    }
    _write_json(cycle_dir / "workflow-state.json", workflow)
    return cycle_dir


def test_guard_satisfied_exact_match_only() -> None:
    assert us._guard_satisfied("ARCHITECTURE_BASELINE_APPROVED", {"ARCHITECTURE_BASELINE_APPROVED": "PASS"})
    assert not us._guard_satisfied("ARCHITECTURE_BASELINE_APPROVED", {"ARCHITECTURE": "PASS"})
    assert us._guard_satisfied("G2-R1_PASS", {"G2-R1": "PASS"})
    assert not us._guard_satisfied("G2-R1_PASS", {"G2": "PASS"})


def test_standard_register_adjudication_dry_run_and_tx_forwarding(tmp_path: Path) -> None:
    cycle_dir = _init_standard_cycle(tmp_path)
    ev_path = cycle_dir / "05-review/adj-evidence.md"
    ev_path.parent.mkdir(parents=True, exist_ok=True)
    ev_path.write_text("evidence\n", encoding="utf-8")

    out_dry = tmp_path / "dry.json"
    code = us.main([
        "register-adjudication",
        "--cycle", str(cycle_dir),
        "--decision", "OVERRIDE_TO_HUMAN_SCORE",
        "--actor", "reviewer",
        "--consensus-score", "92",
        "--evidence-ref", "05-review/adj-evidence.md",
        "--rationale", "justified",
        "--dry-run",
        "--output", str(out_dry),
    ])
    assert code == 0
    assert not (cycle_dir / checks.STANDARD_ADJUDICATION_FILE).exists()
    assert json.loads(out_dry.read_text(encoding="utf-8"))["data"]["dry_run"] is True

    txid = "b" * 32
    code2 = us.main([
        "register-adjudication",
        "--cycle", str(cycle_dir),
        "--decision", "OVERRIDE_TO_HUMAN_SCORE",
        "--actor", "reviewer",
        "--consensus-score", "92",
        "--evidence-ref", "05-review/adj-evidence.md",
        "--rationale", "justified",
        "--transaction-id", txid,
    ])
    assert code2 == 0
    assert (cycle_dir / checks.STANDARD_ADJUDICATION_FILE).is_file()
    wf = json.loads((cycle_dir / "workflow-state.json").read_text(encoding="utf-8"))
    assert wf["transaction_id"] == txid


def test_recover_supports_non_transition_and_paused_resume(tmp_path: Path) -> None:
    store = rt.SchemaStore()
    transitions = rt.Transitions()

    # 1) Non-transition commit (history length unchanged)
    cycle_dir = _init_standard_cycle(tmp_path / "non_trans", state="AUTHORING")
    cycle = checks.load_cycle(cycle_dir)
    wf = dict(cycle.json["workflow"])
    man = dict(cycle.json["manifest"])
    next_man = {**man, "manifest_version": 2, "transaction_id": "c" * 32}
    next_man_sha = rt.sha256_bytes(rt.dump_json_text(next_man).encode("utf-8"))
    next_wf = {**wf, "manifest_sha256": next_man_sha, "transaction_id": "c" * 32}
    res = rt.new_result("RECOVER")
    us._revalidate_candidate(res, cycle, store, transitions, next_wf, next_man, {"artifact_bindings": []})
    assert res["ok"], res["errors"]

    # 2) PAUSED -> previous state resume commit
    p_dir = _init_standard_cycle(tmp_path / "paused", state="PAUSED")
    p_wf = json.loads((p_dir / "workflow-state.json").read_text(encoding="utf-8"))
    pause_ev = {
        "event_id": "EV-002",
        "from_state": "RESEARCH_PHASE1",
        "to_state": "PAUSED",
        "actor": "anything-roadmap",
        "occurred_at": "2026-12-14T00:01:00+08:00",
        "input_hashes": {},
        "gate_results": {},
        "reason": "pause",
    }
    p_wf.update({
        "current_state": "PAUSED",
        "previous_state": "RESEARCH_PHASE1",
        "resume_state": "RESEARCH_PHASE1",
        "state_history": p_wf["state_history"] + [pause_ev],
        "last_transition": pause_ev,
    })
    _write_json(p_dir / "workflow-state.json", p_wf)
    p_cycle = checks.load_cycle(p_dir)
    resume_ev = {
        "event_id": "EV-003",
        "from_state": "PAUSED",
        "to_state": "RESEARCH_PHASE1",
        "actor": "anything-roadmap",
        "occurred_at": "2026-12-14T00:02:00+08:00",
        "input_hashes": {},
        "gate_results": {},
        "reason": "resume",
    }
    next_p_man = {**p_cycle.json["manifest"], "manifest_version": 2, "transaction_id": "d" * 32}
    next_p_wf = {
        **p_wf,
        "current_state": "RESEARCH_PHASE1",
        "previous_state": "PAUSED",
        "resume_state": None,
        "state_history": p_wf["state_history"] + [resume_ev],
        "last_transition": resume_ev,
        "manifest_sha256": rt.sha256_bytes(rt.dump_json_text(next_p_man).encode("utf-8")),
        "transaction_id": "d" * 32,
    }
    res2 = rt.new_result("RECOVER")
    us._revalidate_candidate(res2, p_cycle, store, transitions, next_p_wf, next_p_man, {"artifact_bindings": []})
    assert res2["ok"], res2["errors"]


def test_reuse_artifacts_error_code_and_dynamic_next_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Refusal returns STAGE_REUSE_REFUSED instead of STAGE_ARTIFACTS_REUSED
    out_fail = tmp_path / "refused.json"
    code = us.main([
        "reuse-artifacts",
        "--cycle", str(tmp_path / "missing_cycle"),
        "--from-cycle", str(tmp_path / "missing_parent"),
        "--through", "G2",
        "--directive", "ref",
        "--output", str(out_fail),
    ])
    assert code == 1
    assert json.loads(out_fail.read_text(encoding="utf-8"))["code"] == "STAGE_REUSE_REFUSED"

    # Dynamic next_state when current_state is MARKDOWN_APPROVED / HTML_BUILDING
    c_dir = _init_standard_cycle(tmp_path / "proj_child" / "cycle_a", state="MARKDOWN_APPROVED")
    p_dir = _init_standard_cycle(tmp_path / "proj_parent" / "cycle_p", state="COMPLETED")
    monkeypatch.setattr(us, "carry_forward", lambda *a, **kw: {})
    monkeypatch.setattr(us, "_register_artifacts", lambda *a, **kw: None)
    out_ok = tmp_path / "external_reports" / "reused_ok.json"
    out_ok.parent.mkdir(parents=True, exist_ok=True)
    args = argparse.Namespace(
        cycle=c_dir, project=None, version=None, from_cycle=p_dir,
        through="G4", keep=None, directive="ref", output=out_ok,
    )
    assert us.reuse_artifacts(args) == 0
    assert json.loads(out_ok.read_text(encoding="utf-8"))["data"]["next_state"] == "HTML_BUILDING"


def _write_valid_map(cycle_dir: Path) -> None:
    req_sha = rt.sha256_file(cycle_dir / "00-requirements/requirements.json")
    arch_sha = rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json")
    fm = {
        "schema_version": "1.0",
        "map_id": "map-1",
        "map_version": "1.0",
        "title": "Std",
        "learning_object_type": "domain",
        "scope_level": "standard",
        "language": "zh-CN",
        "requirements_id": "req-1",
        "requirements_sha256": req_sha,
        "architecture_id": "arch-1",
        "architecture_sha256": arch_sha,
    }
    node_meta = {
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
        "selection_rationale": "Core",
        "practice_tasks": [{"task": "Practice", "rubric": "Pass"}],
        "evidence_ids": [],
        "claim_ids": [],
    }
    (cycle_dir / "04-learning-map").mkdir(parents=True, exist_ok=True)
    (cycle_dir / "04-learning-map/learning-map.md").write_text(
        "---\n" + json.dumps(fm, ensure_ascii=False, indent=2) + "\n---\n\n"
        "# KP 1\n\n```roadmap-node\n" + json.dumps(node_meta, ensure_ascii=False, indent=2) + "\n```\n\nBody.\n",
        encoding="utf-8",
    )


def test_validate_claims_enforces_architecture_schema(tmp_path: Path) -> None:
    cycle_dir = _init_standard_cycle(tmp_path / "claims_bad_arch")
    _write_json(cycle_dir / "03-architecture/learning-architecture.json", {"bad": True})
    out_path = tmp_path / "claims-report.json"
    assert validate_claims.main(["--cycle", str(cycle_dir), "--output", str(out_path)]) == 1
    rep = json.loads(out_path.read_text(encoding="utf-8"))
    assert rep["code"] == "CLAIMS_INVALID"
    assert any(
        e["condition"].startswith("SCHEMA:") and e.get("file") == "03-architecture/learning-architecture.json"
        for e in rep["errors"]
    )


def test_validate_map_enforces_policy_schema(tmp_path: Path) -> None:
    cycle_dir = _init_standard_cycle(tmp_path / "map_bad_policy")
    _write_valid_map(cycle_dir)
    _write_json(cycle_dir / "quality-policy.json", {"bad": True})
    out_path = tmp_path / "map-report.json"
    assert validate_map.main(["--cycle", str(cycle_dir), "--output", str(out_path)]) == 1
    rep = json.loads(out_path.read_text(encoding="utf-8"))
    assert rep["code"] == "MAP_INVALID"
    assert any(
        e["condition"].startswith("SCHEMA:") and e.get("file") == "quality-policy.json"
        for e in rep["errors"]
    )
    assert not any(e.get("file") == "03-architecture/learning-architecture.json" for e in rep["errors"])


def test_validate_skill_dist_checks_orphans_and_horizontal_rules(tmp_path: Path) -> None:
    assert "mjs" in vsd.KNOWN_EXTENSIONS and "html" in vsd.KNOWN_EXTENSIONS
    # --development passes on repo
    res = rt.new_result("SKILL_DIST_INVALID")
    vsd.run_validation(res, mode="development", root=vsd.SKILL_SOURCE, tool_root=vsd.SKILL_SOURCE / "anything-roadmap", forbid_paths=[])
    assert res["ok"], res["errors"]

    # Orphan file in copied tree fails development mode
    copy_skills = tmp_path / "skills_copy"
    shutil.copytree(vsd.SKILL_SOURCE, copy_skills, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    (copy_skills / "anything-roadmap" / "orphan.py").write_text("x=1\n", encoding="utf-8")
    res_orphan = rt.new_result("SKILL_DIST_INVALID")
    vsd.run_validation(res_orphan, mode="development", root=copy_skills, tool_root=copy_skills / "anything-roadmap", forbid_paths=[])
    assert not res_orphan["ok"]
    assert any("SKILL_DIST_MANIFEST_UNEXPECTED" in e["condition"] for e in res_orphan["errors"])

    # Horizontal rule `---` inside SKILL.md body keeps content before `---`
    skill_dir = tmp_path / "fake_skill_root" / "anything-roadmap-intake"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: anything-roadmap-intake\ndescription: Intake test skill for horizontal rule.\n---\n\n"
        "`python scripts/init_project.py --project <p> --slug <s> --title <t> --requirements <r> --policy <pol>`\n\n---\n\nTail\n",
        encoding="utf-8",
    )
    res_hr = rt.new_result("SKILL_DIST_INVALID")
    vsd.validate_skill(res_hr, skill_dir, vsd.SKILL_SOURCE / "anything-roadmap", [])
    assert not any("SKILL_INIT_HANDOFF" in e["condition"] for e in res_hr["errors"])
