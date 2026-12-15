#!/usr/bin/env python3
"""Evaluate one quality gate (G1, G2-R1, G2-R2, G2, G3 or G4).

Read-only: gate results are printed and optionally written, never stored into
the cycle.  Exit codes: 0 passed, 1 failed, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import (  # noqa: E402
    gate_g1,
    gate_g2,
    gate_g2_r1,
    gate_g2_r2,
    gate_g3,
    gate_g4,
    load_cycle,
    report_target_freeze_reason,
)
from roadmap_reuse import CHOICES, STRATEGIES, plan  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    InputError,
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    SchemaStore,
    Transitions,
    add_cycle_arguments,
    bind_input,
    cycle_argument,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    read_json_strict,
)

GATES = ("G1", "G2-R1", "G2-R2", "G2", "G3", "G4")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cycle_arguments(parser)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--gate", choices=GATES)
    mode.add_argument("--plan-reuse", action="store_true", help="inspect approvals and plan stage execution without changing the cycle")
    mode.add_argument("--preflight", action="store_true", help="evaluate G1-G4 readiness in one read-only pass and report the next required step")
    parser.add_argument("--strategy", choices=STRATEGIES)
    parser.add_argument("--rerun", action="append", choices=CHOICES, help="stage or role to run again; repeat for multiple targets")
    parser.add_argument("--directive", help="user instruction or its reference, for the task record")
    parser.add_argument("--baseline", type=Path, help="historical cycle to compare against current inputs")
    parser.add_argument("--invalid-evidence", action="append", help="known invalid or withdrawn evidence ID")
    parser.add_argument("--invalidated", action="append", choices=("G2", "G3", "G4"), help="known invalid stage approval, e.g. a new page security defect")
    parser.add_argument("--after-plan", type=Path, help="previous plan in the same task")
    parser.add_argument("--executed", action="append", help="unit=registered-run-evidence relative to the current cycle")
    parser.add_argument("--request-id", help="review request id to evaluate for G3/G4")
    parser.add_argument("--allow-degradation", action="store_true", help="accept degraded HTML features as warnings")
    parser.add_argument("--output", type=Path, help="write the script_result JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        reuse_args = (args.strategy, args.rerun, args.directive, args.baseline, args.invalid_evidence, args.after_plan,
                      args.executed, args.invalidated)
        if args.plan_reuse:
            if args.request_id or args.allow_degradation:
                raise InputError("STAGE_REUSE_GATE_FLAGS_NOT_SUPPORTED")
            return plan_reuse(args)
        if any(reuse_args):
            raise InputError("STAGE_REUSE_FLAGS_REQUIRE_PLAN_REUSE")
        if args.preflight:
            return run_preflight(args)
        result = new_result("GATE_PASSED")
        store = SchemaStore()
        cycle = load_cycle(cycle_argument(args))
        transitions = Transitions()
        bind_input(result, "workflow-transitions", transitions.path)
        if args.gate == "G1":
            gate_g1(result, cycle, store=store)
        elif args.gate == "G2-R1":
            gate_g2_r1(result, cycle, store=store)
        elif args.gate == "G2-R2":
            gate_g2_r2(result, cycle, store=store, transitions=transitions)
        elif args.gate == "G2":
            gate_g2(result, cycle, store=store, transitions=transitions)
        elif args.gate == "G3":
            gate_g3(result, cycle, store=store, request_id=args.request_id)
        elif args.gate == "G4":
            gate_g4(
                result,
                cycle,
                store=store,
                request_id=args.request_id,
                allow_degradation=args.allow_degradation,
            )
        result["data"].setdefault("gate", args.gate)
        return finish(result, output=args.output, code=None if result["ok"] else "GATE_FAILED")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def run_preflight(args: argparse.Namespace) -> int:
    """Run G1..G4 read-only probes in sequence and summarize cycle readiness."""
    result = new_result("PREFLIGHT_COMPLETE")
    store = SchemaStore()
    cycle = load_cycle(cycle_argument(args))
    transitions = Transitions()
    bind_input(result, "workflow-transitions", transitions.path)
    runners = (
        ("G1", lambda p: gate_g1(p, cycle, store=store)),
        ("G2-R1", lambda p: gate_g2_r1(p, cycle, store=store)),
        ("G2-R2", lambda p: gate_g2_r2(p, cycle, store=store, transitions=transitions)),
        ("G2", lambda p: gate_g2(p, cycle, store=store, transitions=transitions)),
        ("G3", lambda p: gate_g3(p, cycle, store=store, request_id=args.request_id)),
        ("G4", lambda p: gate_g4(p, cycle, store=store, request_id=args.request_id, allow_degradation=args.allow_degradation)),
    )
    gates_summary: dict[str, dict] = {}
    first_failing: str | None = None
    for name, fn in runners:
        probe = new_result("GATE_PROBE")
        fn(probe)
        passed = bool(probe["ok"] and not probe["errors"])
        gates_summary[name] = {
            "ok": passed,
            "error_count": len(probe["errors"]),
            "warning_count": len(probe["warnings"]),
            "sample_errors": [e.get("condition") for e in probe["errors"][:5]],
        }
        if not passed and first_failing is None:
            first_failing = name
    workflow_raw = cycle.json.get("workflow")
    workflow: dict[str, Any] = workflow_raw if isinstance(workflow_raw, dict) else {}
    policy_raw = cycle.json.get("policy")
    policy: dict[str, Any] = policy_raw if isinstance(policy_raw, dict) else {}
    result["data"].update(
        {
            "current_state": workflow.get("current_state"),
            "scope_tier": policy.get("scope_tier"),
            "review_profile": policy.get("review_profile"),
            "gates": gates_summary,
            "first_failing_gate": first_failing,
            "all_passed": first_failing is None,
            "next_action": (
                "All gates G1-G4 passed; ready to finalize release."
                if first_failing is None
                else f"Resolve {first_failing} errors before advancing."
            ),
        }
    )
    return finish(result, output=args.output)


def plan_reuse(args: argparse.Namespace) -> int:
    if args.release_version and not args.project:
        raise InputError("--release-version requires --project")
    cycle = load_cycle(cycle_argument(args)) if args.cycle or args.project else None
    previous = None
    baseline_path = args.baseline
    if args.after_plan:
        previous, _ = read_json_strict(args.after_plan)
        if (not isinstance(previous, dict) or previous.get("code") != "STAGE_REUSE_PLANNED"
                or not isinstance(previous.get("data"), dict) or args.strategy or args.rerun or args.directive):
            raise InputError("STAGE_REUSE_CONTINUATION_REQUIRES_PRIOR_PLAN")
        recorded_path = previous["data"].get("baseline")
        if baseline_path and recorded_path and baseline_path.resolve() != Path(recorded_path):
            raise InputError("STAGE_REUSE_CONTINUATION_BASELINE_DIFFERS")
        baseline_path = baseline_path or recorded_path
    if args.executed and not args.after_plan:
        raise InputError("STAGE_REUSE_EXECUTION_REQUIRES_PRIOR_PLAN")
    baseline = load_cycle(Path(baseline_path)) if baseline_path else None
    if args.output:
        target = args.output.resolve()
        if target.exists():
            raise InputError("STAGE_REUSE_REPORT_WOULD_OVERWRITE: " + str(target))
        for context in [item for item in (cycle, baseline) if item is not None]:
            issue = report_target_freeze_reason(context, target)
            if issue or (target.is_relative_to(context.path) and
                         (context.json.get("workflow") or {}).get("current_state") in {
                             "COMPLETED", "COMPLETED_WITH_DEGRADATION", "CANCELLED"
                         }):
                raise InputError(issue or "STAGE_REUSE_REPORT_INSIDE_FINAL_CYCLE")
    result = new_result("STAGE_REUSE_PLANNED")
    result["data"] = plan(cycle, baseline, strategy=args.strategy, rerun=args.rerun, directive=args.directive,
                          invalid_evidence=args.invalid_evidence, previous=previous, executed=args.executed,
                          invalidated=args.invalidated)
    result["data"]["started_at"] = (
        previous["data"].get("started_at", previous["checked_at"]) if previous else result["checked_at"]
    )
    return finish(result, output=args.output)


if __name__ == "__main__":
    raise SystemExit(main())
