"""Regression tests for calibration identity, 90-day anchor, and native_review (Item 2)."""

from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

import calibration as cal
import native_review as nr
import roadmap_checks as checks
import roadmap_runtime as rt
import update_state as us


def _policy() -> dict:
    return cal.decode((rt.TEMPLATE_DIR / "quality-policy.standard.json").read_bytes())


def _write_codex_session(codex_home: Path, sid: str, request_obj: dict, model: str, effort: str, ts1: str, ts2: str) -> None:
    session_dir = codex_home / "sessions" / "2026" / "12" / "14"
    session_dir.mkdir(parents=True, exist_ok=True)
    path = session_dir / f"rollout-2026-12-14-{sid}.jsonl"
    events = [
        {"timestamp": ts1, "type": "session_meta", "payload": {"id": sid, "source": "exec"}},
        {"timestamp": ts1, "type": "turn_context", "payload": {"model": model, "effort": effort}},
        {"timestamp": ts1, "type": "event_msg", "payload": {"type": "user_message", "message": nr.prompt(request_obj)}},
        {"timestamp": ts2, "type": "event_msg", "payload": {"type": "agent_message", "message": "{}"}},
    ]
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")


def test_native_read_session_allows_same_second_completion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    codex_home = tmp_path / "codex_home"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    sid = str(uuid.uuid4())
    request_obj = {"binding": {"host": "codex", "model": "gpt-5", "effort": "high"}, "samples": {}}
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_codex_session(codex_home, sid, request_obj, "gpt-5", "high", now_iso, now_iso)
    rec = nr.read_session(request_obj, sid)
    assert rec["started"] == rec["ended"]


def test_calibration_problem_blocks_recorded_downgrade_under_active_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codex_home = tmp_path / "codex_home"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("ROADMAP_CALIBRATION_REGISTRY", str(tmp_path / "reg"))
    for var in ("ROADMAP_NATIVE_HOST", "ROADMAP_REVIEW_MODEL", "ROADMAP_REVIEW_EFFORT", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)

    policy = _policy()
    active_sid = str(uuid.uuid4())
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_codex_session(codex_home, active_sid, {"binding": {"host": "codex", "model": "gpt-5", "effort": "high"}}, "gpt-5", "high", now_iso, now_iso)
    monkeypatch.setenv("CODEX_THREAD_ID", active_sid)

    # Craft a downgraded E2 evidence bundle claiming gpt-4o-mini / low effort.
    ctx_downgraded = cal.context(policy, "E2", host="codex", model="gpt-4o-mini", effort="low", config="default")
    gold = ctx_downgraded[1]
    perfect = {k: {"severity": v["severity"], "dimension": v["dimension"], "reason": "ok"} for k, v in gold.items()}
    downgraded_sid = str(uuid.uuid4())
    session_dir = codex_home / "sessions" / "2026" / "12" / "14"
    (session_dir / f"rollout-2026-12-14-{downgraded_sid}.jsonl").write_text(
        "\n".join(
            json.dumps(e)
            for e in [
                {"timestamp": now_iso, "type": "session_meta", "payload": {"id": downgraded_sid, "source": "exec"}},
                {"timestamp": now_iso, "type": "turn_context", "payload": {"model": "gpt-4o-mini", "effort": "low"}},
                {"timestamp": now_iso, "type": "event_msg", "payload": {"type": "user_message", "message": nr.prompt(ctx_downgraded[0])}},
                {"timestamp": now_iso, "type": "event_msg", "payload": {"type": "agent_message", "message": json.dumps(perfect, ensure_ascii=False)}},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    record = nr.read_session(ctx_downgraded[0], downgraded_sid)
    raw = cal.encode(record)
    cycle = tmp_path / "cycle"
    block = cal.disclosure(policy, "EXECUTED", "PASS_WITH_EVIDENCE", raw, ctx_downgraded)
    cal.save(cycle / block["evidence_ref"], raw)

    # Active Codex session (gpt-5/high) must reject the downgraded evidence instead of trusting recorded fields.
    issue = cal.problem(policy, cycle, block)
    assert issue is not None

    # Cold/offline verification without active host session validates the exact recorded binding.
    monkeypatch.delenv("CODEX_THREAD_ID")
    assert cal.problem(policy, cycle, block) is None


def test_historical_cycle_90_day_anchor_and_uppercase_py_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    codex_home = tmp_path / "codex_home"
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("ROADMAP_CALIBRATION_REGISTRY", str(tmp_path / "reg"))
    for var in ("ROADMAP_NATIVE_HOST", "ROADMAP_REVIEW_MODEL", "ROADMAP_REVIEW_EFFORT", "CODEX_THREAD_ID", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID"):
        monkeypatch.delenv(var, raising=False)

    lite_policy = cal.decode((rt.TEMPLATE_DIR / "quality-policy.lite.json").read_bytes())
    lite_policy["calibration_policy"] = "REQUIRED"
    ctx = cal.context(lite_policy, "E2", host="codex", model="gpt-5", effort="high", config="default")
    gold = ctx[1]
    perfect = {k: {"severity": v["severity"], "dimension": v["dimension"], "reason": "ok"} for k, v in gold.items()}

    # Evidence created 120 days ago, accepted 119 days ago (1 day after calibration).
    old_ts = time.time() - 120 * 86400
    acc_ts = old_ts + 3600
    old_iso = datetime.fromtimestamp(old_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    acc_iso = datetime.fromtimestamp(acc_ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sid = str(uuid.uuid4())
    _write_codex_session(codex_home, sid, ctx[0], "gpt-5", "high", old_iso, old_iso)
    # Overwrite agent answer with valid transcript
    session_file = next(codex_home.rglob(f"*{sid}.jsonl"))
    lines = session_file.read_text(encoding="utf-8").splitlines()
    lines[-1] = json.dumps({"timestamp": old_iso, "type": "event_msg", "payload": {"type": "agent_message", "message": json.dumps(perfect, ensure_ascii=False)}})
    session_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    record = nr.read_session(ctx[0], sid, anchor_time=acc_ts)
    raw = cal.encode(record)
    cycle_dir = tmp_path / "cycle"
    block = cal.disclosure(lite_policy, "EXECUTED", "PASS_WITH_EVIDENCE", raw, ctx)
    cal.save(cycle_dir / block["evidence_ref"], raw)

    # Current-round (unaccepted) check fails 90-day freshness window.
    assert cal.problem(lite_policy, cycle_dir, block) is not None

    # Build a full Lite cycle with 120-day-old calibration and 119-day-old report/acceptance.
    cal_block = block

    def _wjson(path: Path, payload: object) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        path.write_bytes(data)
        return data

    def _artifact(rel: str, atype: str, producer: str) -> dict:
        target = cycle_dir / rel
        return {
            "path": rel,
            "sha256": rt.sha256_file(target),
            "bytes": target.stat().st_size,
            "producer_skill": producer,
            "registered_at": acc_iso,
            "artifact_type": atype,
        }

    cal.save(cycle_dir / cal_block["evidence_ref"], raw)
    (cycle_dir / ".write-lock").write_bytes(b"")
    policy_bytes = _wjson(cycle_dir / "quality-policy.json", lite_policy)
    req_payload = {
        "schema_version": "1.0",
        "requirements_id": "req-1",
        "project_id": "cal-demo",
        "title": "Cal Demo",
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
    req_obj = {
        **req_payload,
        "confirmation": {
            "kind": "USER",
            "decision": "ACCEPTED",
            "actor": "tester",
            "text": "ok",
            "confirmed_at": acc_iso,
            "evidence_ref": "confirm.txt",
            "input_hashes": {
                "requirements_payload_sha256": rt.requirements_payload_sha256(req_payload),
                "quality_policy_sha256": rt.sha256_bytes(policy_bytes),
            },
        },
    }
    _wjson(cycle_dir / "00-requirements/requirements.json", req_obj)
    _wjson(
        cycle_dir / "02-evidence/evidence-ledger.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-cal", "execution_mode": "PRODUCTION", "evidence": []},
    )
    _wjson(
        cycle_dir / "02-evidence/claims-registry.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-cal", "execution_mode": "PRODUCTION", "claims": []},
    )
    _wjson(
        cycle_dir / "02-evidence/research-gap-register.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-cal", "gaps": []},
    )
    node = {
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
    }
    _wjson(
        cycle_dir / "03-architecture/learning-architecture.json",
        {
            "schema_version": "1.0",
            "architecture_id": "arch-1",
            "architecture_version": "1.0",
            "requirements_sha256": rt.sha256_file(cycle_dir / "00-requirements/requirements.json"),
            "nodes": [node],
        },
    )
    _wjson(
        cycle_dir / "03-architecture/scope-disposition.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-cal",
            "dispositions": [
                {
                    "scope_id": "sc-1",
                    "status": "VERIFIED_COVERAGE",
                    "node_ids": ["kp-1"],
                    "gap_ids": [],
                    "reason": "covered",
                    "confirmation": None,
                }
            ],
        },
    )
    fm = {
        "schema_version": "1.0",
        "map_id": "map-1",
        "map_version": "1.0",
        "title": "Cal Demo",
        "learning_object_type": "domain",
        "scope_level": "lite",
        "language": "zh-CN",
        "requirements_id": "req-1",
        "requirements_sha256": rt.sha256_file(cycle_dir / "00-requirements/requirements.json"),
        "architecture_id": "arch-1",
        "architecture_sha256": rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json"),
    }
    node_meta = {**node, "evidence_ids": [], "claim_ids": []}
    map_path = cycle_dir / "04-learning-map/learning-map.md"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_text(
        "---\n" + json.dumps(fm, ensure_ascii=False, indent=2) + "\n---\n\n"
        "## KP 1\n```roadmap-node\n" + json.dumps(node_meta, ensure_ascii=False, indent=2) + "\n```\n\nBody.\n",
        encoding="utf-8",
    )
    input_hashes = {
        "requirements_sha256": rt.sha256_file(cycle_dir / "00-requirements/requirements.json"),
        "architecture_sha256": rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json"),
        "quality_policy_sha256": rt.sha256_file(cycle_dir / "quality-policy.json"),
        "learning_map_sha256": rt.sha256_file(map_path),
    }
    rep_dir = cycle_dir / "05-review" / "rev-1"
    req_rev = {
        "schema_version": "1.0",
        "request_id": "rev-1",
        "release_cycle_id": "cycle-01-cal",
        "review_type": "BLIND_REVIEW",
        "review_profile": "LITE_SINGLE_REVIEW",
        "execution_mode": "PRODUCTION",
        "assigned_node_ids": ["kp-1"],
        "input_hashes": input_hashes,
        "package_files": [
            {
                "path": "04-learning-map/learning-map.md",
                "sha256": input_hashes["learning_map_sha256"],
                "bytes": map_path.stat().st_size,
            }
        ],
        "excluded_input_categories": ["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"],
        "finding_ids": [],
        "calibration": cal_block,
        "created_at": old_iso,
    }
    _wjson(rep_dir / "review-request.json", req_rev)
    report_obj = {
        "schema_version": "1.0",
        "review_id": "r-1",
        "request_id": "rev-1",
        "review_type": "BLIND_REVIEW",
        "review_profile": "LITE_SINGLE_REVIEW",
        "reviewer_run_id": "run-1",
        "execution_mode": "PRODUCTION",
        "independence_level": "LEVEL_A",
        "attestation_level": "HOST_LOGGED",
        "isolation_level": "READ_ONLY_PACKAGE",
        "run_evidence_ref": "05-review/rev-1/run.log",
        "input_hashes": input_hashes,
        "scores": {k: int(v) for k, v in lite_policy["score_weights"].items()} | {"total": 100},
        "findings": [],
        "claim_coverage_audit": {
            "assigned_node_ids": ["kp-1"],
            "checked_node_ids": ["kp-1"],
            "unregistered_core_claim_count": 0,
            "coverage_complete": True,
        },
        "source_spotchecks": [],
        "calibration": cal_block,
        "charter_audit": {
            "systematic_learning": "PASS",
            "pareto_80_20": "PASS",
            "whole_before_part": "PASS",
            "truth_seeking": "PASS",
        },
        "adjudication": {
            "round_number": 1,
            "peer_score": None,
            "score_delta": None,
            "third_review_required": False,
            "consensus_method": None,
            "consensus_score": None,
        },
        "closure_results": [],
        "verdict": "PASS",
        "created_at": acc_iso,
    }
    _wjson(rep_dir / "review-report.json", report_obj)
    (rep_dir / "run.log").write_text("ok\n", encoding="utf-8")

    manifest = {
        "schema_version": "1.0",
        "release_cycle_id": "cycle-01-cal",
        "manifest_version": 1,
        "path_base": "release_cycle",
        "transaction_id": "a" * 32,
        "artifacts": [_artifact("05-review/rev-1/review-request.json", "REVIEW_REQUEST", "anything-roadmap")],
        "updated_at": acc_iso,
    }
    _wjson(cycle_dir / "manifest.json", manifest)
    ev_active: dict[str, Any] = {
        "event_id": "EV-001",
        "from_state": None,
        "to_state": "REVIEWING",
        "actor": "anything-roadmap",
        "occurred_at": acc_iso,
        "input_hashes": {},
        "gate_results": {},
        "reason": "reviewing",
    }
    _wjson(
        cycle_dir / "workflow-state.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-cal",
            "current_state": "REVIEWING",
            "previous_state": None,
            "resume_state": None,
            "blocked_from_state": None,
            "blocked_reason": None,
            "state_history": [ev_active],
            "last_transition": ev_active,
            "manifest_sha256": rt.sha256_file(cycle_dir / "manifest.json"),
            "transaction_id": "a" * 32,
            "updated_at": acc_iso,
        },
    )

    # Active cycle executes accept-review first; even with accepted_at=acc_iso, active gate_g3 must STILL reject >90-day calibration.
    assert us.main(["accept-review", "--cycle", str(cycle_dir), "--request-id", "rev-1"]) == 0
    acc_file = rep_dir / "acceptance.json"
    acc_payload = json.loads(acc_file.read_text(encoding="utf-8"))
    acc_payload["accepted_at"] = acc_iso
    acc_bytes = us.canonical_json_bytes(acc_payload)
    acc_file.write_bytes(acc_bytes)
    man_obj = json.loads((cycle_dir / "manifest.json").read_text(encoding="utf-8"))
    for entry in man_obj["artifacts"]:
        if entry["path"] == "05-review/rev-1/acceptance.json":
            entry["sha256"] = rt.sha256_bytes(acc_bytes)
            entry["bytes"] = len(acc_bytes)
    _wjson(cycle_dir / "manifest.json", man_obj)
    wf_active = json.loads((cycle_dir / "workflow-state.json").read_text(encoding="utf-8"))
    wf_active["manifest_sha256"] = rt.sha256_file(cycle_dir / "manifest.json")
    _wjson(cycle_dir / "workflow-state.json", wf_active)

    store = rt.SchemaStore()
    active_cycle = checks.load_cycle(cycle_dir)
    assert checks._calibration_binding_problem(active_cycle, report_obj, lite_policy) is not None
    res_active = rt.new_result("G3_ACTIVE")
    checks.gate_g3(res_active, active_cycle, store=store, request_id="rev-1")
    assert not res_active["ok"]
    assert any("G3_CALIBRATION" in e["condition"] for e in res_active["errors"])

    # Terminal historical cycle re-verification anchors to manifest-registered acceptance.json and passes gate_g3.
    wf_done = json.loads((cycle_dir / "workflow-state.json").read_text(encoding="utf-8"))
    ev_done: dict[str, Any] = {
        "event_id": "EV-002",
        "from_state": None,
        "to_state": "COMPLETED",
        "actor": "anything-roadmap",
        "occurred_at": acc_iso,
        "input_hashes": {},
        "gate_results": {},
        "reason": "completed",
    }
    wf_done.update(
        {
            "current_state": "COMPLETED",
            "state_history": [ev_done],
            "last_transition": ev_done,
            "updated_at": acc_iso,
        }
    )
    _wjson(cycle_dir / "workflow-state.json", wf_done)
    hist_cycle = checks.load_cycle(cycle_dir)
    assert checks._calibration_binding_problem(hist_cycle, report_obj, lite_policy) is None
    res_hist = rt.new_result("G3_HIST")
    checks.gate_g3(res_hist, hist_cycle, store=store, request_id="rev-1")
    assert res_hist["ok"], res_hist["errors"]

    # Uppercase .PY runner detection on Windows in calibration.execute
    runner = tmp_path / "FAKE_HOST.PY"
    runner.write_text("import sys; sys.exit(2)\n", encoding="utf-8")
    monkeypatch.setenv("ROADMAP_CALIBRATION_RUNNER", str(runner))
    e3_ctx = (dict(ctx[0], binding=dict(ctx[0]["binding"], level="E3")), gold, None)
    run_folder = tmp_path / "run_out"
    run_folder.mkdir()
    with pytest.raises(ValueError, match="HOST_EXIT_2"):
        cal.execute(e3_ctx, run_folder)


def test_policy_v2_1_0_calibration_deviation_errors_and_check_policy(tmp_path: Path) -> None:
    std_210 = _policy()
    std_210["policy_version"] = "2.1.0"
    assert checks.calibration_deviation_errors({}, std_210) == []

    std_bad = dict(std_210, calibration_policy="OPTIONAL")
    assert checks.calibration_deviation_errors({}, std_bad) == [
        ("C03_CALIBRATION_POLICY_INVALID", "calibration_policy")
    ]

    lite_210 = cal.decode((rt.TEMPLATE_DIR / "quality-policy.lite.json").read_bytes())
    lite_210["policy_version"] = "2.1.0"
    assert checks.calibration_deviation_errors({}, lite_210) == []

    lite_bad = dict(lite_210, calibration_min_defect_samples={"Lite": 10})
    assert checks.calibration_deviation_errors({}, lite_bad) == [
        ("C03_CALIBRATION_MINIMUM", "calibration_min_defect_samples")
    ]

    # Full check_policy passes on valid 2.1.0 Standard and fails on invalid 2.1.0 Lite
    cycle_ok = tmp_path / "std210"
    cycle_ok.mkdir()
    p_bytes = cal.encode(std_210)
    (cycle_ok / "quality-policy.json").write_bytes(p_bytes)
    (cycle_ok / "00-requirements").mkdir()
    (cycle_ok / "00-requirements/requirements.json").write_text(
        json.dumps({"scope_tier": "Standard", "execution_mode": "PRODUCTION", "confirmation": {"decision": "ACCEPTED", "kind": "USER"}}),
        encoding="utf-8",
    )
    res_ok = rt.new_result("POL_OK")
    checks.check_policy(res_ok, checks.load_cycle(cycle_ok))
    assert res_ok["ok"], res_ok["errors"]

    cycle_bad = tmp_path / "lite210_bad"
    cycle_bad.mkdir()
    (cycle_bad / "quality-policy.json").write_bytes(cal.encode(lite_bad))
    (cycle_bad / "00-requirements").mkdir()
    (cycle_bad / "00-requirements/requirements.json").write_text(
        json.dumps({"scope_tier": "Lite", "execution_mode": "PRODUCTION", "confirmation": {"decision": "ACCEPTED", "kind": "USER"}}),
        encoding="utf-8",
    )
    res_bad = rt.new_result("POL_BAD")
    checks.check_policy(res_bad, checks.load_cycle(cycle_bad))
    assert not res_bad["ok"]
    assert any("C03_CALIBRATION_MINIMUM" in e["condition"] for e in res_bad["errors"])
