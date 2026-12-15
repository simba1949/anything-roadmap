#!/usr/bin/env python3
"""The only controlled entry that writes workflow-state.json and manifest.json.

Sub-commands:
  transition           append one legal state transition (guards checked and re-run)
  register             register or refresh one artifact binding in the manifest
  reuse-artifacts      carry approved bytes into a new active child cycle
  prepare-review       freeze a review package into a review-request.json
  accept-review        accept a review report through the controlled entry
  register-adjudication record a human adjudication (Standard legacy or Deep HUMAN)
  freeze-final-text    freeze exact final learning-map bytes (Deep)
  prepare-deep-shards  validate and register the Deep shard plan
  inspect-binding      read-only classifier for ordinary binding journal state
  recover-binding      replay or abort an interrupted ordinary transaction (B0-B7/BX)
  inspect-acceptance   read-only inspector for Deep acceptance records and commits
  recover-acceptance   replay an interrupted Deep acceptance transaction (S0-S10/X)
  recover              resolve an interrupted legacy pending-update.json transaction

Exit codes: 0 done, 1 refused, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import (  # noqa: E402
    CYCLE_FILES,
    DEEP_ADJUDICATIONS_REL,
    DEEP_FREEZE_HISTORY_REL,
    DEEP_FREEZE_REL,
    DEEP_PACKAGES_REL,
    DEEP_PLAN_HISTORY_REL,
    DEEP_PLAN_META_REL,
    DEEP_PLAN_REL,
    REVIEW_FORBIDDEN,
    STANDARD_ADJUDICATION_FILE,
    adjudication_path,
    check_review,
    derive_deep_architecture_approval,
    expected_package_payload,
    frozen_release_reason,
    gate_g1,
    gate_g2,
    gate_g2_r1,
    gate_g2_r2,
    gate_g3,
    gate_g4,
    guard_gate_key,
    load_cycle,
    package_path,
    package_payload_sha256,
    report_target_freeze_reason,
    scope_key,
    validate_g1_binding,
    validate_plan,
)
from roadmap_reuse import approved_input_hashes, carry_forward  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    ACCEPTANCE_PENDING_FILE,
    ARTIFACT_TYPES,
    BINDING_JOURNAL_FILE,
    CURRENT_BINDING_FILE,
    DEEP_PROFILE,
    EMPTY_SHA256,
    FINAL_STATES,
    LOCK_FILE,
    MALFORMED_INPUT_EXCEPTIONS,
    ROLE,
    ROOT_PENDING_FILE,
    SCOPE_DENOMINATOR,
    CycleLock,
    DeepContractError,
    InputError,
    RoadmapError,
    SchemaStore,
    Transitions,
    _atomic_stage_persist,
    _find_commit_for_request,
    _verify_binding_chain_on_disk,
    _verify_s10_acceptance,
    add_cycle_arguments,
    add_error,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    bind_input,
    build_closure_identity_args,
    build_current_binding_document,
    build_transition_identity_args,
    canonical_json_bytes,
    classify_binding,
    cycle_argument,
    derive_deep_acceptance_plan,
    display_value,
    dump_json_text,
    fail_fast,
    fail_malformed,
    finish,
    fraction,
    inspect_acceptance_state,
    is_id,
    is_safe_relpath,
    is_txid,
    journal_payload,
    load_journal,
    load_json_exact,
    load_registered_shard_plan,
    new_result,
    nfc_no_control,
    norm_closure_request_id,
    norm_cycle_rel_path,
    norm_scope_key,
    now_iso,
    passes_release_threshold,
    persist_stage,
    ratio_payload,
    read_json_strict,
    recover_acceptance_state,
    recover_binding as engine_recover_binding,
    remove_journal,
    request_identity,
    resolve_cycle_binding_context,
    resolve_plan_scope_block,
    safe_relpath,
    sha256_bytes,
    sha256_file,
    transaction_id,
    validate_scores_file_bytes,
    write_journal,
)

PENDING_FILE = ROOT_PENDING_FILE
LEGACY_LOCK_FILE = "write-lock.json"
FAULT_ENV = "ROADMAP_FAULT_STAGE"
RESUMABLE = ("PAUSED", "BLOCKED")
REVIEW_TYPES = ("BLIND_REVIEW", "CLOSURE_AUDIT", "ARCHITECTURE_REVIEW")
DEEP_PROFILE_VALUE = DEEP_PROFILE


class InterruptedTransaction(RoadmapError):
    """A simulated or real interruption that intentionally keeps the pending record."""

    exit_code = 1
    code = "TRANSACTION_INTERRUPTED"


def _add_ordinary_tx_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--transaction-id", help="explicit 32-hex transaction id for idempotent resume")
    parser.add_argument("--dry-run", action="store_true", help="validate without creating lock or writing files")
    parser.add_argument("--force-lock", action="store_true", help="force takeover of a stale foreign/legacy lock")
    parser.add_argument("--lock-reason", help="mandatory reason when --force-lock is passed on ordinary write entries")


def _require_ordinary_lock_reason(args: argparse.Namespace) -> None:
    if getattr(args, "force_lock", False):
        reason = getattr(args, "lock_reason", None)
        if not isinstance(reason, str) or not reason.strip():
            raise InputError("--force-lock on ordinary write entries requires --lock-reason (business --reason cannot authorize takeover)")


def _validate_explicit_txid(value: str | None) -> str | None:
    if value is None:
        return None
    if not is_txid(value):
        raise InputError("--transaction-id must be 32 lowercase hex characters: %r" % value)
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    transition_p = commands.add_parser("transition", help="append one legal transition")
    add_cycle_arguments(transition_p)
    transition_p.add_argument("--to", required=True, help="target runtime state")
    transition_p.add_argument("--actor", default="anything-roadmap", help="acting skill")
    transition_p.add_argument("--reason", required=True)
    transition_p.add_argument("--gate", action="append", default=[], metavar="NAME=RESULT")
    transition_p.add_argument("--resume-state", help="state to resume to (required for PAUSED/BLOCKED)")
    transition_p.add_argument("--blocked-from", help="state that blocked (defaults to the current state)")
    transition_p.add_argument("--blocked-reason")
    transition_p.add_argument("--feedback-ref", help="existing architecture feedback record for a rollback edge")
    _add_ordinary_tx_args(transition_p)
    transition_p.add_argument("--output", type=Path)

    register_p = commands.add_parser("register", help="register an artifact in the manifest")
    add_cycle_arguments(register_p)
    register_p.add_argument("--path", required=True, help="cycle-relative artifact path")
    register_p.add_argument("--artifact-type", required=True, choices=ARTIFACT_TYPES)
    register_p.add_argument("--producer", required=True, choices=ROLE)
    _add_ordinary_tx_args(register_p)
    register_p.add_argument("--output", type=Path)

    reuse_p = commands.add_parser("reuse-artifacts", help="carry approved parent artifacts into the initialized child")
    add_cycle_arguments(reuse_p)
    reuse_p.add_argument("--from-cycle", type=Path, required=True)
    reuse_p.add_argument("--through", choices=("G2", "G3", "G4"), required=True)
    reuse_p.add_argument("--keep", choices=("map", "html"), help="retain the bytes for a fresh review or validation")
    reuse_p.add_argument("--directive", required=True, help="reference to the current confirmed intent")
    reuse_p.add_argument("--output", type=Path)

    recover_p = commands.add_parser("recover", help="resolve or report an interrupted legacy pending-update transaction")
    add_cycle_arguments(recover_p)
    recover_p.add_argument("--output", type=Path)

    prepare_p = commands.add_parser("prepare-review", help="freeze a review package")
    add_cycle_arguments(prepare_p)
    prepare_p.add_argument("--request-id", required=True)
    prepare_p.add_argument("--review-type", required=True, choices=REVIEW_TYPES)
    prepare_p.add_argument("--review-profile", help="defaults to the policy profile")
    prepare_p.add_argument("--assigned-node-ids", default="", help="comma separated node ids")
    prepare_p.add_argument("--package", action="append", default=[], metavar="PATH")
    prepare_p.add_argument("--finding-ids", default="", help="comma separated finding ids")
    prepare_p.add_argument("--review-scope", choices=("SHARD", "GLOBAL"), help="Deep review scope")
    prepare_p.add_argument("--shard-id", help="Deep shard id for a SHARD scope")
    prepare_p.add_argument(
        "--review-round",
        type=int,
        default=1,
        help="review round recorded in a sidecar file (bounded by policy.review_attempt_limit)",
    )
    prepare_p.add_argument("--output", type=Path)

    freeze_p = commands.add_parser("freeze-final-text", help="freeze the exact final learning-map bytes")
    add_cycle_arguments(freeze_p)
    freeze_p.add_argument("--actor", default="user", help="person or role freezing the text")
    freeze_p.add_argument("--replace", action="store_true", help="archive and replace an existing freeze")
    freeze_p.add_argument("--output", type=Path)

    shards_p = commands.add_parser("prepare-deep-shards", help="validate and register the Deep shard plan")
    add_cycle_arguments(shards_p)
    shards_p.add_argument("--plan", required=True, help="path to the deep-shard-plan.json candidate")
    shards_p.add_argument("--actor", default="anything-roadmap")
    shards_p.add_argument("--replace", action="store_true", help="replace a plan when no A/B review is accepted")
    shards_p.add_argument("--reason", help="reason recorded when replacing a shard plan")
    shards_p.add_argument("--output", type=Path)

    accept_p = commands.add_parser("accept-review", help="accept a review report")
    add_cycle_arguments(accept_p)
    accept_p.add_argument("--request-id", required=True)
    accept_p.add_argument("--review-type", choices=REVIEW_TYPES, help="optional explicit review_type check")
    _add_ordinary_tx_args(accept_p)
    accept_p.add_argument("--output", type=Path)

    adjudication_p = commands.add_parser(
        "register-adjudication",
        help="record a human adjudication (Standard legacy or Deep HUMAN)",
    )
    add_cycle_arguments(adjudication_p)
    adjudication_p.add_argument(
        "--decision",
        required=True,
        choices=("ACCEPT_CONSENSUS", "OVERRIDE_TO_HUMAN_SCORE"),
    )
    adjudication_p.add_argument("--actor", required=True, help="person or role that decided")
    adjudication_p.add_argument("--consensus-score", type=float)
    adjudication_p.add_argument("--scope", help="Deep scope key: global or shard-<id>")
    adjudication_p.add_argument("--scores-file", help="Deep shard/global score JSON (cycle-relative)")
    adjudication_p.add_argument("--round", dest="adjudication_round", type=int, default=None, help="Deep adjudication round (>=1)")
    adjudication_p.add_argument("--request-id", action="append", default=[], help="bound review request id (repeatable)")
    adjudication_p.add_argument("--replace", action="store_true", help="replace an existing Deep adjudication")
    adjudication_p.add_argument("--reason", help="business reason when --replace is passed")
    adjudication_p.add_argument("--evidence-ref", required=True, help="cycle-relative evidence path")
    adjudication_p.add_argument("--rationale", required=True)
    _add_ordinary_tx_args(adjudication_p)
    adjudication_p.add_argument("--output", type=Path)

    inspect_binding_p = commands.add_parser(
        "inspect-binding", help="classify the on-disk ordinary-transaction recovery state"
    )
    add_cycle_arguments(inspect_binding_p)
    inspect_binding_p.add_argument("--output", type=Path)

    recover_binding_p = commands.add_parser(
        "recover-binding", help="replay or abort an interrupted ordinary transaction from the binding journal"
    )
    add_cycle_arguments(recover_binding_p)
    recover_binding_p.add_argument("--transaction-id")
    recover_binding_p.add_argument("--resume", action="store_true", help="resume the interrupted transaction")
    recover_binding_p.add_argument("--abort", action="store_true", help="abort an untouched transaction")
    recover_binding_p.add_argument("--dry-run", action="store_true", help="report the state without writing")
    recover_binding_p.add_argument("--force-lock", action="store_true", help="take over a stale lock")
    recover_binding_p.add_argument("--lock-reason", help="mandatory reason when --force-lock is passed on recovery entries")
    recover_binding_p.add_argument("--reason", help="deprecated alias for --lock-reason on recovery entries")
    recover_binding_p.add_argument("--output", type=Path)

    inspect_acc_p = commands.add_parser(
        "inspect-acceptance", help="inspect Deep acceptance records, commits, and recovery status (read-only)"
    )
    add_cycle_arguments(inspect_acc_p)
    inspect_acc_p.add_argument("--request-id", help="specific review request id to inspect")
    inspect_acc_p.add_argument("--output", type=Path)

    recover_acc_p = commands.add_parser(
        "recover-acceptance", help="replay an interrupted Deep acceptance transaction (S0-S10/X)"
    )
    add_cycle_arguments(recover_acc_p)
    recover_acc_p.add_argument("--request-id", help="review request id to recover")
    recover_acc_p.add_argument("--transaction-id", help="expected 32-hex transaction id")
    recover_acc_p.add_argument("--dry-run", action="store_true")
    recover_acc_p.add_argument("--force-lock", action="store_true", help="take over a stale lock")
    recover_acc_p.add_argument("--lock-reason", help="mandatory reason when --force-lock is passed on recovery entries")
    recover_acc_p.add_argument("--reason", help="deprecated alias for --lock-reason on recovery entries")
    recover_acc_p.add_argument("--output", type=Path)
    return parser


def _resolve_cycle_for_entry(args: argparse.Namespace, result: dict) -> tuple[Any, dict | None] | None:
    """Resolve cycle enforcing <project>/releases boundary (D-NEG-100/105)."""
    try:
        _proj, cycle_path, entry = resolve_cycle_binding_context(
            cycle=getattr(args, "cycle", None),
            project=getattr(args, "project", None),
            release_version=getattr(args, "release_version", None),
        )
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
        return None
    return load_cycle(cycle_path), entry


def _binding_state(result: dict, state: dict) -> None:
    visible = {key: value for key, value in state.items() if key != "journal"}
    result["data"].update(visible)
    journal = state.get("journal")
    if isinstance(journal, dict):
        result["data"]["journal_transaction_id"] = journal.get("transaction_id")
        result["data"]["journal_kind"] = journal.get("kind")
        result["data"]["journal_stage"] = journal.get("stage")


def inspect_binding(args: argparse.Namespace) -> int:
    result = new_result("BINDING_INSPECTED")
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="BINDING_INSPECTION_FAILED")
    cycle, _ = resolved
    try:
        state = classify_binding(cycle.path)
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
        return finish(result, output=args.output, code="BINDING_INSPECTION_FAILED")
    _binding_state(result, state)
    return finish(result, output=args.output)


def _resolve_recovery_lock_reason(args: argparse.Namespace, subcommand: str) -> str | None:
    lock_reason = getattr(args, "lock_reason", None)
    reason = getattr(args, "reason", None)
    lr_clean = lock_reason.strip() if isinstance(lock_reason, str) else ""
    r_clean = reason.strip() if isinstance(reason, str) else ""
    if lr_clean and r_clean and lr_clean != r_clean:
        raise InputError("--lock-reason and --reason differ on %s" % subcommand)
    chosen = lr_clean or r_clean
    if getattr(args, "force_lock", False) and not chosen:
        raise InputError("--force-lock on %s requires --lock-reason or --reason" % subcommand)
    return chosen or None


def recover_binding(args: argparse.Namespace) -> int:
    result = new_result("BINDING_RECOVERED")
    if args.resume and args.abort:
        raise InputError("--resume and --abort are mutually exclusive")
    lock_reason = _resolve_recovery_lock_reason(args, "recover-binding")
    explicit_txid = _validate_explicit_txid(args.transaction_id)
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    cycle, _ = resolved

    # Read-only pre-flight BEFORE acquiring OS lock (§3.3 8.2 item 1)
    if (cycle.path / ACCEPTANCE_PENDING_FILE).is_file():
        add_error(
            result,
            "DEEP_RECOVERY_REQUIRED: a Deep acceptance pending record exists; run recover-acceptance first",
            file=ACCEPTANCE_PENDING_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REQUIRED")

    journal_path = cycle.path / BINDING_JOURNAL_FILE
    if args.dry_run or not journal_path.is_file():
        if args.dry_run:
            try:
                state = classify_binding(cycle.path)
            except DeepContractError as error:
                add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
                return finish(result, output=args.output, code=error.code)
            _binding_state(result, state)
            result["data"]["dry_run"] = True
            if state["state"] == "BX":
                add_error(result, "DEEP_CURRENT_BINDING_FAILED: BX state cannot recover", file=BINDING_JOURNAL_FILE)
                return finish(result, output=args.output, code="DEEP_CURRENT_BINDING_FAILED")
            return finish(result, output=args.output)
        # No binding journal on disk -> read-only B0/B7/BINDING_NO_INTENT check (no lock!)
        outcome = engine_recover_binding(
            cycle.path,
            resume=args.resume,
            abort=args.abort,
            transaction_id=explicit_txid,
            fault=os.environ.get(FAULT_ENV, ""),
        )
        result["data"].update(outcome)
        if not outcome.get("ok"):
            add_error(result, "%s: %s" % (outcome.get("code"), outcome.get("detail")))
            return finish(result, output=args.output, code=str(outcome.get("code") or "DEEP_RECOVERY_REJECTED"))
        return finish(result, output=args.output, code=str(outcome.get("code") or "NO_PENDING_TRANSACTION"))

    # Read-only journal structural validation before lock creation
    try:
        journal = load_journal(cycle.path)
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
        return finish(result, output=args.output, code=error.code)
    assert journal is not None
    if explicit_txid is not None and journal["transaction_id"] != explicit_txid:
        add_error(
            result,
            "DEEP_RECOVERY_REJECTED: TRANSACTION_CONFLICT: explicit transaction id differs from journal id",
            file=BINDING_JOURNAL_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    pre_state = classify_binding(cycle.path)["state"]
    if pre_state == "BX" and not args.abort:
        add_error(
            result,
            "DEEP_CURRENT_BINDING_FAILED: B6 requires GLOBAL_FILES_WRITTEN; journal is at %s" % journal["stage"],
            file=BINDING_JOURNAL_FILE,
        )
        return finish(result, output=args.output, code="DEEP_CURRENT_BINDING_FAILED")

    try:
        with CycleLock(
            cycle.path,
            purpose="recover-binding",
            force=args.force_lock,
            reason=lock_reason,
            transaction_id=journal["transaction_id"],
        ) as lock:
            outcome = engine_recover_binding(
                cycle.path,
                resume=args.resume,
                abort=args.abort,
                transaction_id=explicit_txid,
                fault=os.environ.get(FAULT_ENV, ""),
                lock=lock,
            )
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=LOCK_FILE)
        return finish(result, output=args.output, code=error.code)
    result["data"].update(outcome)
    if not outcome.get("ok"):
        add_error(result, "%s: %s" % (outcome.get("code"), outcome.get("detail")))
        return finish(result, output=args.output, code=str(outcome.get("code") or "DEEP_RECOVERY_REJECTED"))
    return finish(result, output=args.output, code=str(outcome.get("code") or "TRANSACTION_RECOVERED"))


def inspect_acceptance(args: argparse.Namespace) -> int:
    result = new_result("ACCEPTANCE_INSPECTED")
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    cycle, _ = resolved
    info = inspect_acceptance_state(cycle.path, request_id=getattr(args, "request_id", None))
    result["data"].update(info)
    if not info.get("ok"):
        add_error(result, "%s: %s" % (info.get("code"), info.get("detail")), file=CURRENT_BINDING_FILE)
        return finish(result, output=args.output, code=str(info.get("code") or "DEEP_ACCEPTANCE_MISMATCH"))
    return finish(result, output=args.output)


def recover_acceptance(args: argparse.Namespace) -> int:
    result = new_result("ACCEPTANCE_RECOVERED")
    lock_reason = _resolve_recovery_lock_reason(args, "recover-acceptance")
    explicit_txid = _validate_explicit_txid(args.transaction_id)
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    cycle, _ = resolved

    # Read-only pre-flight BEFORE touching .write-lock (§3.3 8.2 item 1 & D-POS-48):
    # S0 / X / ordinary pending / S10 / --dry-run must NEVER create or open .write-lock!
    probe = recover_acceptance_state(
        cycle.path,
        request_id=args.request_id,
        transaction_id=explicit_txid,
        dry_run=True,
    )
    if args.dry_run or not probe.get("ok") or probe.get("state") == "S10":
        result["data"].update(probe)
        if not probe.get("ok"):
            add_error(result, "%s: %s" % (probe.get("code"), probe.get("detail")), file=ACCEPTANCE_PENDING_FILE)
            return finish(result, output=args.output, code=str(probe.get("code") or "DEEP_RECOVERY_REJECTED"))
        return finish(result, output=args.output, code=str(probe.get("code") or "TRANSACTION_RECOVERED"))

    try:
        with CycleLock(
            cycle.path,
            purpose="recover-acceptance",
            force=args.force_lock,
            reason=lock_reason,
            transaction_id=explicit_txid,
        ) as lock:
            outcome = recover_acceptance_state(
                cycle.path,
                request_id=args.request_id,
                transaction_id=explicit_txid,
                dry_run=False,
                lock=lock,
                fault=os.environ.get(FAULT_ENV, ""),
            )
            outcome["lock_takeover"] = lock.lock_takeover
            outcome["forced"] = lock.forced
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=LOCK_FILE)
        return finish(result, output=args.output, code=error.code)
    result["data"].update(outcome)
    if not outcome.get("ok"):
        add_error(result, "%s: %s" % (outcome.get("code"), outcome.get("detail")), file=ACCEPTANCE_PENDING_FILE)
        return finish(result, output=args.output, code=str(outcome.get("code") or "DEEP_RECOVERY_REJECTED"))
    return finish(result, output=args.output, code=str(outcome.get("code") or "TRANSACTION_RECOVERED"))


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "transition":
            return transition(args)
        if args.command == "register":
            return register(args)
        if args.command == "reuse-artifacts":
            return reuse_artifacts(args)
        if args.command == "prepare-review":
            return prepare_review(args)
        if args.command == "accept-review":
            return accept_review(args)
        if args.command == "register-adjudication":
            return register_adjudication(args)
        if args.command == "freeze-final-text":
            return freeze_final_text(args)
        if args.command == "prepare-deep-shards":
            return prepare_deep_shards(args)
        if args.command == "inspect-binding":
            return inspect_binding(args)
        if args.command == "recover-binding":
            return recover_binding(args)
        if args.command == "inspect-acceptance":
            return inspect_acceptance(args)
        if args.command == "recover-acceptance":
            return recover_acceptance(args)
        return recover(args)
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def _try_same_id_resume(
    *,
    result: dict,
    cycle,
    index_entry: dict | None,
    entry_name: str,
    subcommand: str,
    identity: dict[str, Any],
    explicit_txid: str | None,
    args: argparse.Namespace,
    is_deep: bool,
    refuse_code: str,
) -> int | None:
    """Handle §3.3 8.5 / 8.5a pending priority, identity check, and built-in resume.

    Returns an exit code if the request was either resumed to B7 or rejected
    before creating a new transaction; returns ``None`` if no pending exists
    and normal transaction creation should proceed.
    """
    if (cycle.path / ACCEPTANCE_PENDING_FILE).is_file():
        add_error(
            result,
            "DEEP_RECOVERY_REQUIRED: unresolved Deep acceptance pending; run recover-acceptance first",
            file=ACCEPTANCE_PENDING_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REQUIRED")

    journal_path = cycle.path / BINDING_JOURNAL_FILE
    if not journal_path.is_file():
        if (cycle.path / PENDING_FILE).is_file():
            add_error(result, "PENDING_TRANSACTION_UNRESOLVED: run recover before writing", file=PENDING_FILE)
            return finish(result, output=args.output, code=refuse_code)
        return None

    # Step 1: validate formal nested fields BEFORE identity checks (P5-R35-01 / P5-R36-01)
    try:
        journal = load_journal(cycle.path)
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
        return finish(result, output=args.output, code=error.code)
    assert journal is not None

    # Step 2: cycle ownership check
    expected_cycle_id = (
        (index_entry or {}).get("release_cycle_id")
        or (cycle.json.get("workflow") or {}).get("release_cycle_id")
        or cycle.path.name
    )
    if journal["release_cycle_id"] != expected_cycle_id:
        add_error(
            result,
            "DEEP_RECOVERY_REJECTED: TRANSACTION_CONFLICT: binding journal belongs to cycle %s, not %s"
            % (journal["release_cycle_id"], expected_cycle_id),
            file=BINDING_JOURNAL_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")

    # Step 3: explicit txid must match journal txid when given
    if explicit_txid is not None and explicit_txid != journal["transaction_id"]:
        add_error(
            result,
            "DEEP_RECOVERY_REJECTED: TRANSACTION_CONFLICT: explicit transaction_id differs from journal",
            file=BINDING_JOURNAL_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")

    # Step 4: request identity match (entry + subcommand + args_canonical + request_sha256)
    recorded_req = journal["request"]
    identity_matches = (
        recorded_req.get("entry") == entry_name
        and recorded_req.get("subcommand") == subcommand
        and recorded_req.get("args_canonical") == identity["args_canonical"]
        and recorded_req.get("request_sha256") == identity["request_sha256"]
    )
    if not identity_matches:
        if not is_deep and explicit_txid is None:
            # Preserve legacy P4 regression contract (test_repair_regressions) on non-Deep cycles
            add_error(result, "PENDING_TRANSACTION_UNRESOLVED: run recover before writing", file=PENDING_FILE)
            return finish(result, output=args.output, code=refuse_code)
        add_error(
            result,
            "DEEP_RECOVERY_REJECTED: TRANSACTION_CONFLICT: request identity differs from pending binding journal",
            file=BINDING_JOURNAL_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")

    # Identity matches! Built-in same-ID resume (ZERO new ID generation!)
    result["data"]["transaction_id"] = journal["transaction_id"]
    result["data"]["resumed"] = True
    result["data"]["request_sha256"] = identity["request_sha256"]
    result["data"]["args_canonical"] = identity["args_canonical"]
    if getattr(args, "dry_run", False):
        result["data"]["dry_run"] = True
        _binding_state(result, classify_binding(cycle.path))
        return finish(result, output=args.output)

    try:
        with CycleLock(
            cycle.path,
            purpose=subcommand,
            force=bool(getattr(args, "force_lock", False)),
            reason=getattr(args, "lock_reason", None),
            transaction_id=journal["transaction_id"],
        ) as lock:
            outcome = engine_recover_binding(
                cycle.path,
                resume=True,
                transaction_id=journal["transaction_id"],
                fault=os.environ.get(FAULT_ENV, ""),
                lock=lock,
            )
            outcome["lock_takeover"] = lock.lock_takeover
            outcome["forced"] = lock.forced
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=LOCK_FILE)
        return finish(result, output=args.output, code=error.code)
    result["data"].update(outcome)
    if not outcome.get("ok"):
        add_error(result, "%s: %s" % (outcome.get("code"), outcome.get("detail")), file=BINDING_JOURNAL_FILE)
        return finish(result, output=args.output, code=str(outcome.get("code") or "DEEP_RECOVERY_REJECTED"))
    return finish(result, output=args.output)


def transition(args: argparse.Namespace) -> int:
    result = new_result("STATE_UPDATED")
    _require_ordinary_lock_reason(args)
    explicit_txid = _validate_explicit_txid(args.transaction_id)
    store = SchemaStore()
    transitions = Transitions()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    cycle, index_entry = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")

    policy = _deep_policy(cycle)
    is_deep = policy.get("review_profile") == DEEP_PROFILE_VALUE
    identity_args = build_transition_identity_args(
        to=args.to,
        actor=args.actor,
        reason=args.reason,
        gates=args.gate,
        resume_state=args.resume_state,
        blocked_from=args.blocked_from,
        blocked_reason=args.blocked_reason,
        feedback_ref=args.feedback_ref,
        cycle_root=cycle.path,
    )
    req_identity = request_identity("update-state", "transition", identity_args)
    resumed = _try_same_id_resume(
        result=result,
        cycle=cycle,
        index_entry=index_entry,
        entry_name="update-state",
        subcommand="transition",
        identity=req_identity,
        explicit_txid=explicit_txid,
        args=args,
        is_deep=is_deep,
        refuse_code="STATE_UPDATE_REFUSED",
    )
    if resumed is not None:
        return resumed

    workflow = cycle.json["workflow"]
    manifest = cycle.json["manifest"]
    _require_clean_writes(result, cycle, allow_final=True)
    if not result["ok"]:
        return finish(result, output=args.output, code="STATE_UPDATE_REFUSED")
    current = workflow.get("current_state")
    gate_results = _parse_gates(args.gate, result)
    target = args.to
    if target not in transitions.states:
        raise RoadmapError("unknown runtime state %r" % target)
    if args.actor not in ROLE:
        raise RoadmapError("actor must be one of the nine skills: %r" % args.actor)

    resuming = current in RESUMABLE and not transitions.is_allowed(current, target)
    if resuming:
        last = workflow.get("last_transition") or {}
        recorded_resume = workflow.get("resume_state")
        if target != recorded_resume:
            add_error(result, "C11_RESUME_TARGET_DIFFERS", file=CYCLE_FILES["workflow"], field="resume_state")
        elif last.get("to_state") != current or last.get("from_state") != target:
            add_error(
                result,
                "C11_RESUME_EDGE_ILLEGAL: %s -> %s" % (last.get("from_state"), last.get("to_state")),
                file=CYCLE_FILES["workflow"],
                field="state_history",
            )
    else:
        if current in FINAL_STATES:
            add_error(result, "CROSS_CYCLE_REQUIRES_NEW_REQUEST", file=CYCLE_FILES["workflow"], field="current_state")
        elif not transitions.is_allowed(current, target):
            add_error(
                result,
                "ILLEGAL_EDGE: %s -> %s" % (current, target),
                file=CYCLE_FILES["workflow"],
                field="current_state",
            )
        guard = transitions.guard(current, target)
        if guard:
            _evaluate_guard_gate(result, cycle, store, transitions, guard, gate_results)
        if guard and not _guard_satisfied(guard, gate_results):
            add_error(result, "GUARD_NOT_SATISFIED: %s" % guard, file=CYCLE_FILES["workflow"], field="state_history")
        if transitions.requires_feedback_record(current, target):
            if not args.feedback_ref:
                add_error(result, "ARCHITECTURE_FEEDBACK_RECORD_REQUIRED", file=CYCLE_FILES["workflow"])
            else:
                feedback = cycle.path / safe_relpath(args.feedback_ref)
                if not feedback.is_file():
                    add_error(result, "ARCHITECTURE_FEEDBACK_RECORD_MISSING: %s" % args.feedback_ref)

    resume_state = None
    blocked_from = None
    blocked_reason = None
    if target in RESUMABLE:
        resume_state = args.resume_state
        if not resume_state or resume_state not in transitions.states:
            add_error(result, "C11_RESUME_STATE_REQUIRED", file=CYCLE_FILES["workflow"], field="resume_state")
        elif resume_state in set(RESUMABLE) | set(FINAL_STATES):
            add_error(result, "C11_RESUME_STATE_ILLEGAL: %s" % resume_state, file=CYCLE_FILES["workflow"], field="resume_state")
        elif resume_state != current:
            add_error(
                result,
                "C11_RESUME_NOT_BOUND_TO_PREVIOUS: resume_state %s != current_state %s" % (resume_state, current),
                file=CYCLE_FILES["workflow"],
                field="resume_state",
            )
        if target == "BLOCKED":
            blocked_from = args.blocked_from or current
            if blocked_from != current:
                add_error(
                    result,
                    "C11_BLOCKED_ORIGIN_DIFFERS: blocked_from %s != current_state %s" % (blocked_from, current),
                    file=CYCLE_FILES["workflow"],
                    field="blocked_from_state",
                )
            blocked_reason = args.blocked_reason
            if not blocked_reason:
                add_error(result, "C11_BLOCKED_REASON_REQUIRED", file=CYCLE_FILES["workflow"], field="blocked_reason")
    elif args.resume_state or args.blocked_reason:
        add_error(result, "C11_RESUME_FIELDS_NOT_ALLOWED", file=CYCLE_FILES["workflow"])

    if not result["ok"]:
        return finish(result, output=args.output, code="STATE_UPDATE_REFUSED")
    if args.dry_run:
        result["data"].update(
            {
                "dry_run": True,
                "from_state": current,
                "to_state": target,
                "args_canonical": req_identity["args_canonical"],
                "request_sha256": req_identity["request_sha256"],
            }
        )
        return finish(result, output=args.output)

    stamp = now_iso()
    event_id = "EV-%03d" % (len(workflow.get("state_history") or []) + 1)
    gate = guard_gate_key(guard) if not resuming and guard else None
    transaction_id_value = explicit_txid or transaction_id("transition", current, target, event_id)
    invalidated = transitions.invalidations(current, target) if not resuming else []
    event = {
        "event_id": event_id,
        "from_state": current,
        "to_state": target,
        "actor": args.actor,
        "occurred_at": stamp,
        "input_hashes": {
            "manifest_sha256": sha256_file(cycle.file("manifest")),
            "requirements_sha256": cycle.text["requirements"].sha256 if "requirements" in cycle.text else None,
            **(approved_input_hashes(cycle, gate) if gate and gate_results.get(gate) == "PASS" else {}),
        },
        "gate_results": gate_results,
        "reason": args.reason,
    }
    if invalidated:
        event["invalidated"] = invalidated
    if not resuming and transitions.requires_feedback_record(current, target) and args.feedback_ref:
        event["feedback_ref"] = safe_relpath(args.feedback_ref)
    event["input_hashes"] = {key: value for key, value in event["input_hashes"].items() if value}
    next_workflow = dict(workflow)
    next_workflow.update(
        {
            "current_state": target,
            "previous_state": current,
            "resume_state": resume_state,
            "blocked_from_state": blocked_from,
            "blocked_reason": blocked_reason,
            "state_history": list(workflow.get("state_history") or []) + [event],
            "last_transition": event,
            "transaction_id": transaction_id_value,
            "updated_at": stamp,
        }
    )
    next_manifest = dict(manifest)
    next_manifest.update(
        {
            "transaction_id": transaction_id_value,
            "manifest_version": int(manifest.get("manifest_version") or 1) + 1,
            "updated_at": stamp,
        }
    )
    _commit(
        result,
        store,
        cycle,
        next_manifest,
        next_workflow,
        transaction_id_value,
        journal_kind="STATE_TRANSITION",
        req_identity=req_identity,
        force_lock=args.force_lock,
        lock_reason=args.lock_reason,
    )
    result["data"].update(
        {
            "release_cycle_id": workflow.get("release_cycle_id"),
            "from_state": current,
            "to_state": target,
            "event_id": event["event_id"],
            "transaction_id": transaction_id_value,
            "request_sha256": req_identity["request_sha256"],
            "invalidated": invalidated,
        }
    )
    return finish(result, output=args.output, code=None if result["ok"] else "STATE_UPDATE_REFUSED")


def reuse_artifacts(args: argparse.Namespace) -> int:
    result = new_result("STAGE_ARTIFACTS_REUSED")
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="STAGE_REUSE_REFUSED")
    cycle, _ = resolved
    parent = load_cycle(args.from_cycle)
    if args.output:
        output = args.output.resolve()
        if output.exists() or output.is_relative_to(parent.path) or output.is_relative_to(cycle.path):
            raise InputError("STAGE_REUSE_IMPORT_REPORT_REQUIRES_NEW_EXTERNAL_PATH")
        issue = report_target_freeze_reason(cycle, output)
        if issue:
            raise InputError(issue)
    _require_clean_writes(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="STAGE_REUSE_REFUSED")
    current_state = (cycle.json.get("workflow") or {}).get("current_state")
    if current_state == "MARKDOWN_APPROVED":
        next_state = "HTML_BUILDING"
    elif current_state == "HTML_BUILDING":
        next_state = "HTML_VALIDATING"
    else:
        next_state = "RESEARCH_PHASE1"
    files = carry_forward(cycle, parent, through=args.through, keep=args.keep, directive=args.directive)
    entries = [(path, "OTHER", "anything-roadmap") for path in files]
    known_inputs = {cycle.label(name): value.sha256 for name, value in cycle.text.items()}
    _register_artifacts(result, store, cycle, entries,
                        business=[{"path": path, "data": data, "reuse_base_sha256": known_inputs.get(path)}
                                  for path, data in files.items()])
    if result["ok"]:
        result["data"].update({"through": args.through, "parent": str(parent.path), "execution": "REUSED",
                               "files": list(files), "next_state": next_state})
    return finish(result, output=args.output, code=None if result["ok"] else "STAGE_REUSE_REFUSED")


def register(args: argparse.Namespace) -> int:
    result = new_result("ARTIFACT_REGISTERED")
    _require_ordinary_lock_reason(args)
    explicit_txid = _validate_explicit_txid(args.transaction_id)
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="REGISTRATION_REFUSED")
    cycle, _ = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    relative = safe_relpath(args.path)
    if relative in (CYCLE_FILES["manifest"], CYCLE_FILES["workflow"]):
        add_error(
            result,
            "C13_MANIFEST_HASH_CYCLE: %s cannot be registered as an artifact" % relative,
            file=CYCLE_FILES["manifest"],
            field="artifacts",
        )
        return finish(result, output=args.output, code="REGISTRATION_REFUSED")
    path = cycle.path / relative
    if not path.is_file():
        raise RoadmapError("artifact does not exist: %s" % relative)
    workflow = cycle.json["workflow"]
    manifest = cycle.json["manifest"]
    _require_clean_writes(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="REGISTRATION_REFUSED")
    if args.dry_run:
        result["data"].update({"dry_run": True, "path": relative})
        return finish(result, output=args.output)
    stamp = now_iso()
    transaction_id_value = explicit_txid or transaction_id("register", relative, sha256_file(path))
    entry = {
        "path": relative,
        "sha256": sha256_file(path),
        "bytes": path.stat().st_size,
        "producer_skill": args.producer,
        "registered_at": stamp,
        "artifact_type": args.artifact_type,
    }
    artifacts = [item for item in manifest.get("artifacts") or [] if item.get("path") != relative]
    artifacts.append(entry)
    next_manifest = dict(manifest)
    next_manifest.update(
        {
            "transaction_id": transaction_id_value,
            "manifest_version": int(manifest.get("manifest_version") or 1) + 1,
            "artifacts": artifacts,
            "updated_at": stamp,
        }
    )
    next_workflow = dict(workflow)
    next_workflow.update({"transaction_id": transaction_id_value, "updated_at": stamp})
    _commit(
        result,
        store,
        cycle,
        next_manifest,
        next_workflow,
        transaction_id_value,
        force_lock=args.force_lock,
        lock_reason=args.lock_reason,
    )
    result["data"].update(
        {"artifact": entry, "transaction_id": transaction_id_value, "manifest_version": next_manifest["manifest_version"]}
    )
    return finish(result, output=args.output, code=None if result["ok"] else "REGISTRATION_REFUSED")


def recover(args: argparse.Namespace) -> int:
    """Resolve an interrupted legacy pending-update.json transaction under CycleLock."""
    result = new_result("NOTHING_TO_RECOVER")
    cycle = load_cycle(cycle_argument(args))
    if not (cycle.path / PENDING_FILE).is_file():
        result["data"]["status"] = "NO_PENDING_TRANSACTION"
        return finish(result, output=args.output)
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    try:
        with CycleLock(cycle.path, purpose="recover") as lock:
            return _recover_locked(args, result, lock)
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=LOCK_FILE)
        return finish(result, output=args.output, code="PENDING_TRANSACTION_UNRESOLVED")


def _recover_locked(args: argparse.Namespace, result: dict, lock: CycleLock) -> int:
    cycle = load_cycle(cycle_argument(args))
    pending_path = cycle.path / PENDING_FILE
    if not pending_path.is_file():
        result["data"]["status"] = "NO_PENDING_TRANSACTION"
        return finish(result, output=args.output)
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    pending, _ = read_json_strict(pending_path)
    if not isinstance(pending, dict):
        add_error(
            result,
            "PENDING_TRANSACTION_UNRESOLVED: pending-update.json must contain a JSON object",
            file=PENDING_FILE,
        )
        return finish(result, output=args.output, code="PENDING_TRANSACTION_UNRESOLVED")
    bind_input(result, "pending-update", pending_path)
    store = SchemaStore()
    transitions = Transitions()
    workflow_raw = cycle.json.get("workflow")
    workflow: dict[str, Any] = workflow_raw if isinstance(workflow_raw, dict) else {}
    manifest_raw = cycle.json.get("manifest")
    manifest: dict[str, Any] = manifest_raw if isinstance(manifest_raw, dict) else {}
    workflow_sha = sha256_file(cycle.file("workflow"))
    manifest_sha = sha256_file(cycle.file("manifest"))
    previous_state_sha = pending.get("previous_state_sha256")
    previous_manifest_sha = pending.get("previous_manifest_sha256")
    txid = pending.get("transaction_id")
    result["data"]["transaction_id"] = txid
    if workflow_sha == previous_state_sha and manifest_sha == previous_manifest_sha:
        lock.verify()
        pending_path.unlink()
        remove_journal(cycle.path)
        result["data"]["status"] = "ROLLED_BACK"
        return finish(result, output=args.output, code="TRANSACTION_ROLLED_BACK")
    next_state = pending.get("next_state")
    next_manifest = pending.get("next_manifest")
    next_manifest_sha = None
    if isinstance(next_manifest, dict):
        next_manifest_sha = sha256_bytes(dump_json_text(next_manifest).encode("utf-8"))
    candidate_ready = (
        isinstance(next_state, dict)
        and next_manifest_sha is not None
        and manifest_sha == next_manifest_sha
        and workflow_sha == previous_state_sha
        and next_state.get("manifest_sha256") == next_manifest_sha
        and next_state.get("transaction_id") == txid
        and isinstance(next_manifest, dict)
        and next_manifest.get("transaction_id") == txid
    )
    if candidate_ready:
        assert isinstance(next_state, dict) and isinstance(next_manifest, dict)
        _revalidate_candidate(result, cycle, store, transitions, next_state, next_manifest, pending)
        if not result["ok"]:
            result["data"]["status"] = "MANUAL_RESOLUTION_REQUIRED"
            return finish(result, output=args.output, code="PENDING_TRANSACTION_UNRESOLVED")
        lock.verify()
        atomic_write_json(cycle.file("workflow"), next_state)
        # Keep current-binding.json synchronized when recovering via legacy recover
        journal_path = cycle.path / BINDING_JOURNAL_FILE
        if journal_path.is_file():
            try:
                journal = load_journal(cycle.path)
                if journal and journal.get("transaction_id") == txid:
                    atomic_write_text(
                        cycle.path / CURRENT_BINDING_FILE,
                        journal["target"]["binding_canonical_text"],
                    )
            except DeepContractError:
                pass
        pending_path.unlink()
        remove_journal(cycle.path)
        result["data"]["status"] = "COMMIT_COMPLETED_BY_RECOVERY"
        return finish(result, output=args.output, code="TRANSACTION_COMMITTED_BY_RECOVERY")
    if workflow.get("transaction_id") == manifest.get("transaction_id") == txid:
        lock.verify()
        pending_path.unlink()
        remove_journal(cycle.path)
        result["data"]["status"] = "COMMIT_CONFIRMED"
        return finish(result, output=args.output, code="TRANSACTION_COMMITTED")
    add_error(result, "PENDING_TRANSACTION_UNRESOLVED", file=PENDING_FILE)
    result["data"].update(
        {
            "status": "MANUAL_RESOLUTION_REQUIRED",
            "workflow_sha256": workflow_sha,
            "manifest_sha256": manifest_sha,
        }
    )
    return finish(result, output=args.output, code="PENDING_TRANSACTION_UNRESOLVED")


def _revalidate_candidate(
    result: dict,
    cycle,
    store: SchemaStore,
    transitions: Transitions,
    next_state: dict,
    next_manifest: dict,
    pending: dict,
) -> None:
    for name, document in (("manifest", next_manifest), ("workflow-state", next_state)):
        for message in store.errors(name, document):
            add_error(result, "SCHEMA: %s" % message, file=name)
    changed = []
    for binding in _as_list(pending.get("artifact_bindings")):
        if not isinstance(binding, dict):
            changed.append("<malformed binding>")
            continue
        relative = binding.get("path")
        if not isinstance(relative, str) or not is_safe_relpath(relative):
            changed.append(str(relative))
            continue
        target = cycle.path / relative
        if (
            not target.is_file()
            or sha256_file(target) != binding.get("sha256")
            or target.stat().st_size != binding.get("bytes")
        ):
            changed.append(relative)
    if changed:
        add_error(
            result,
            "C13_RECOVERY_ARTIFACTS_CHANGED: the cycle changed after the transaction was prepared (%s)"
            % ", ".join(sorted(set(changed))[:6]),
            file=PENDING_FILE,
            field="artifact_bindings",
        )
    history_raw = next_state.get("state_history")
    history: list[Any] = history_raw if isinstance(history_raw, list) else []
    recorded_raw = cycle.json.get("workflow")
    recorded: dict[str, Any] = recorded_raw if isinstance(recorded_raw, dict) else {}
    current_history_raw = recorded.get("state_history")
    current_history: list[Any] = current_history_raw if isinstance(current_history_raw, list) else []
    last = history[-1] if history and isinstance(history[-1], dict) else {}
    if not last:
        add_error(
            result,
            "C11_HISTORY_MISMATCH: the candidate has no state history",
            file=PENDING_FILE,
            field="next_state.state_history",
        )
    else:
        if next_state.get("last_transition") != last:
            add_error(
                result,
                "C11_HISTORY_MISMATCH: last_transition is not the last history entry",
                file=PENDING_FILE,
                field="next_state.state_history",
            )
        if next_state.get("current_state") != last.get("to_state"):
            add_error(
                result,
                "C11_HISTORY_MISMATCH: current_state does not match the last transition target",
                file=PENDING_FILE,
                field="next_state.state_history",
            )
    if len(history) == len(current_history):
        if history != current_history:
            add_error(
                result,
                "C11_HISTORY_MISMATCH: non-transition candidate rewrote recorded history",
                file=PENDING_FILE,
                field="next_state.state_history",
            )
        for state_field in (
            "current_state",
            "previous_state",
            "resume_state",
            "blocked_from_state",
            "blocked_reason",
            "last_transition",
        ):
            if next_state.get(state_field) != recorded.get(state_field):
                add_error(
                    result,
                    "C11_HISTORY_MISMATCH: non-transition candidate modified %s" % state_field,
                    file=PENDING_FILE,
                    field="next_state.%s" % state_field,
                )
        return
    if len(history) != len(current_history) + 1:
        add_error(
            result,
            "C11_HISTORY_MISMATCH: the candidate must append at most one transition to the recorded history",
            file=PENDING_FILE,
            field="next_state.state_history",
        )
        return
    for before, after in zip(current_history, history):
        if before != after:
            add_error(
                result,
                "C11_HISTORY_MISMATCH: the candidate rewrote already recorded history",
                file=PENDING_FILE,
                field="next_state.state_history",
            )
            break
    source = last.get("from_state") if isinstance(last.get("from_state"), str) else None
    target = last.get("to_state") if isinstance(last.get("to_state"), str) else None
    if (
        source is not None and target is not None
        and source in transitions.dynamic_resume and not transitions.is_allowed(source, target)
    ):
        prev_last_raw = recorded.get("last_transition")
        prev_last: dict[str, Any] = prev_last_raw if isinstance(prev_last_raw, dict) else {}
        recorded_resume = recorded.get("resume_state")
        if (
            target != recorded_resume
            or target in set(transitions.dynamic_resume) | set(FINAL_STATES)
            or prev_last.get("to_state") != source
            or prev_last.get("from_state") != target
        ):
            add_error(
                result,
                "C11_RESUME_EDGE_ILLEGAL: %s -> %s does not match recorded pause/block origin" % (source, target),
                file=PENDING_FILE,
                field="next_state.last_transition",
            )
            return
        resume_guard = transitions.guard(target, source)
        if not resume_guard:
            return
        prev_gates_raw = prev_last.get("gate_results")
        prev_gates: dict[str, Any] = prev_gates_raw if isinstance(prev_gates_raw, dict) else {}
        if prev_gates.get(guard_gate_key(resume_guard)) != "PASS":
            add_error(
                result,
                "C11_RESUME_GUARD_STALE: %s" % resume_guard,
                file=PENDING_FILE,
                field="next_state.last_transition",
            )
            return
        candidate = replace(cycle, json={**cycle.json, "workflow": next_state})
        measured = dict(prev_gates)
        if _run_gate(result, candidate, store, transitions, resume_guard, measured) is False:
            add_error(
                result,
                "GUARD_GATE_FAILED: %s no longer holds for the pending resume" % guard_gate_key(resume_guard),
                file=PENDING_FILE,
                field="next_state.last_transition",
            )
        return
    if source is None or target is None or not transitions.is_allowed(source, target):
        add_error(
            result,
            "ILLEGAL_EDGE: the pending %s -> %s transition is not allowed by the contract" % (source, target),
            file=PENDING_FILE,
            field="next_state.last_transition",
        )
        return
    guard = transitions.guard(source, target)
    if not guard:
        return
    candidate = replace(cycle, json={**cycle.json, "workflow": next_state})
    recorded_gates_raw = last.get("gate_results")
    recorded_gates: dict[str, Any] = recorded_gates_raw if isinstance(recorded_gates_raw, dict) else {}
    measured = dict(recorded_gates)
    if _run_gate(result, candidate, store, transitions, guard, measured) is False:
        add_error(
            result,
            "GUARD_GATE_FAILED: %s no longer holds for the pending transition" % guard_gate_key(guard),
            file=PENDING_FILE,
            field="next_state.last_transition",
        )


def prepare_review(args: argparse.Namespace) -> int:
    result = new_result("REVIEW_PREPARED")
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    cycle, _ = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    _require_clean_writes(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    if not is_id(args.request_id):
        add_error(result, "REVIEW_REQUEST_ID_INVALID: %s" % args.request_id, file=CYCLE_FILES["review"])
    requirements = cycle.json.get("requirements") or {}
    policy = cycle.json.get("policy") or {}
    attempt_limit = policy.get("review_attempt_limit")
    max_round = attempt_limit if isinstance(attempt_limit, int) and not isinstance(attempt_limit, bool) and attempt_limit >= 1 else 8
    if args.review_round < 1 or args.review_round > max_round:
        add_error(
            result,
            "REVIEW_ROUND_OUT_OF_RANGE: review_round %d must be between 1 and %d" % (args.review_round, max_round),
            file=CYCLE_FILES["review"],
            field="review_round",
        )
    profile = args.review_profile or policy.get("review_profile")
    if profile != policy.get("review_profile"):
        add_error(
            result,
            "C14_REVIEW_PROFILE_DIFFERS: %s != %s" % (profile, policy.get("review_profile")),
            file=CYCLE_FILES["policy"],
            field="review_profile",
        )
    if not requirements.get("execution_mode"):
        add_error(result, "REVIEW_REQUIREMENTS_MISSING", file=CYCLE_FILES["requirements"])
    deep_route = _prepare_deep_review(args, result, store, cycle, policy, requirements)
    if deep_route is not None:
        return deep_route
    request_dir = cycle.review_dir(args.request_id) if is_id(args.request_id) else None
    if request_dir is not None and request_dir.exists():
        add_error(result, "REVIEW_REQUEST_EXISTS: %s" % args.request_id, file=CYCLE_FILES["review"])
    package = []
    for raw in args.package or []:
        try:
            relative = safe_relpath(raw)
        except RoadmapError as error:
            add_error(result, "C07_REVIEW_PACKAGE_PATH_UNSAFE: %s" % error, file=CYCLE_FILES["review"])
            continue
        if args.review_type == "BLIND_REVIEW" and REVIEW_FORBIDDEN.search(relative):
            add_error(result, "C14_FORBIDDEN_REVIEW_INPUT: %s" % relative, file=CYCLE_FILES["review"], field="package_files")
            continue
        path = cycle.path / relative
        if not path.is_file():
            add_error(result, "C07_REVIEW_PACKAGE_FILE_MISSING: %s" % relative, file=CYCLE_FILES["review"], field="package_files")
            continue
        package.append({"path": relative, "sha256": sha256_file(path), "bytes": path.stat().st_size})
    if not package:
        add_error(result, "C14_REVIEW_PACKAGE_EMPTY: at least one frozen input is required", file=CYCLE_FILES["review"], field="package_files")
    nodes = {
        node.get("id")
        for node in _as_list((cycle.json.get("architecture") or {}).get("nodes"))
        if isinstance(node, dict)
    }
    assigned = [item.strip() for item in (args.assigned_node_ids or "").split(",") if item.strip()]
    if not assigned:
        if profile == DEEP_PROFILE_VALUE and args.review_type == "ARCHITECTURE_REVIEW":
            assigned = sorted(str(n) for n in nodes if n is not None)
        else:
            add_error(result, "C16_ASSIGNED_NODE_EMPTY: no node assigned to the review", file=CYCLE_FILES["review"])
    unknown = [item for item in assigned if item not in nodes]
    if unknown:
        add_error(result, "C16_ASSIGNED_NODE_ABSENT: %s" % ", ".join(unknown), file=CYCLE_FILES["review"], field="assigned_node_ids")
    findings = [item.strip() for item in (args.finding_ids or "").split(",") if item.strip()]
    input_hashes = _current_hashes(cycle)
    if profile == DEEP_PROFILE_VALUE and args.review_type == "ARCHITECTURE_REVIEW":
        if "scope" in cycle.text:
            input_hashes["scope_sha256"] = cycle.text["scope"].sha256
    request = {
        "schema_version": "1.0",
        "request_id": args.request_id,
        "release_cycle_id": (cycle.json.get("workflow") or {}).get("release_cycle_id"),
        "review_type": args.review_type,
        "review_profile": profile,
        "execution_mode": requirements.get("execution_mode"),
        "assigned_node_ids": assigned,
        "input_hashes": input_hashes,
        "package_files": package,
        "excluded_input_categories": (
            ["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"]
            if args.review_type in ("BLIND_REVIEW", "ARCHITECTURE_REVIEW") and profile == DEEP_PROFILE_VALUE
            else (["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"] if args.review_type == "BLIND_REVIEW" else [])
        ),
        "finding_ids": findings,
        "created_at": now_iso(),
    }
    cal_raw: bytes | None = None
    if (result["ok"] and not getattr(args, "dry_run", False)
            and request["review_type"] == "BLIND_REVIEW" and "calibration_policy" in policy):
        from calibration import resolve_bundle
        cal_block, cal_raw = resolve_bundle(policy)
        request["calibration"] = result["data"]["calibration"] = cal_block
    for message in store.errors("review-request", request):
        add_error(result, "REVIEW_REQUEST_INVALID: %s" % message, file=CYCLE_FILES["review"])
    if not result["ok"] or request_dir is None:
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    relative = "%s/%s/review-request.json" % (CYCLE_FILES["review"], args.request_id)
    relative_round = "%s/%s/review-round.json" % (CYCLE_FILES["review"], args.request_id)
    round_doc = {
        "schema_version": "1.0",
        "request_id": args.request_id,
        "review_round": args.review_round,
        "created_at": now_iso(),
    }
    reg_entries = [
        (relative, "REVIEW_REQUEST", "anything-roadmap"),
        (relative_round, "OTHER", "anything-roadmap"),
    ]
    reg_business = [
        {"path": relative, "data": dump_json_text(request).encode("utf-8")},
        {"path": relative_round, "data": dump_json_text(round_doc).encode("utf-8")},
    ]
    cal_ref = (request.get("calibration") or {}).get("evidence_ref")
    if cal_raw is not None and isinstance(cal_ref, str) and cal_ref:
        reg_entries.append((cal_ref, "OTHER", "anything-roadmap"))
        reg_business.append({"path": cal_ref, "data": cal_raw})
    _register_artifacts(result, store, cycle, reg_entries, business=reg_business)
    result["data"].update(
        {
            "request_id": args.request_id,
            "review_type": args.review_type,
            "review_profile": profile,
            "review_round": args.review_round,
            "package_files": package,
            "assigned_node_ids": assigned,
            "request_path": relative,
            "review_round_path": relative_round,
        }
    )
    return finish(result, output=args.output, code="REVIEW_PREPARED" if result["ok"] else "REVIEW_PREPARATION_REFUSED")


def accept_review(args: argparse.Namespace) -> int:
    result = new_result("REVIEW_ACCEPTED")
    _require_ordinary_lock_reason(args)
    explicit_txid = _validate_explicit_txid(args.transaction_id)
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    cycle, index_entry = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    _require_cycle_mutable(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")

    policy = _deep_policy(cycle)
    is_deep_profile = policy.get("review_profile") == DEEP_PROFILE_VALUE
    rid = norm_closure_request_id(args.request_id)
    directory = cycle.review_dir(rid)
    request_path = directory / "review-request.json"
    report_path = directory / "review-report.json"

    # Determine review_type (for Deep routing) BEFORE mutating anything
    req_obj: dict[str, Any] | None = None
    if request_path.is_file():
        try:
            loaded_req, _ = read_json_strict(request_path)
            if isinstance(loaded_req, dict):
                req_obj = loaded_req
        except InputError:
            req_obj = None
    req_type = req_obj.get("review_type") if isinstance(req_obj, dict) else getattr(args, "review_type", None)

    # Route 1: Deep A/B/C acceptance (11-step commit sequence + S1-S10 idempotency)
    if is_deep_profile and req_type in ("BLIND_REVIEW", "ARCHITECTURE_REVIEW"):
        return _accept_deep_review_abc(args, result, store, cycle, rid, request_path, report_path)

    # Route 2: Deep Closure Audit (D) - ordinary transaction with 8.5a identity & manifest sha256/bytes pre-check
    if is_deep_profile and (req_type == "CLOSURE_AUDIT" or getattr(args, "review_type", None) == "CLOSURE_AUDIT"):
        return _accept_deep_closure(args, result, store, cycle, index_entry, rid, explicit_txid)

    # Route 3: Legacy Lite/Standard (E) - keep P4 baseline contract untouched
    _require_clean_writes(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")
    if not request_path.is_file():
        add_error(result, "REVIEW_REQUEST_MISSING: %s" % rid, file=CYCLE_FILES["review"])
    if not report_path.is_file():
        add_error(result, "REVIEW_REPORT_MISSING: %s" % rid, file=CYCLE_FILES["review"])
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")
    check_review(result, cycle, rid, store=store, check_acceptance=False)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")
    report, _ = read_json_strict(report_path)
    acceptance = {
        "schema_version": "1.0",
        "request_id": rid,
        "accepted_at": now_iso(),
        "decision": "ACCEPTED",
        "calibration": report.get("calibration"),
        "report_sha256": sha256_file(report_path),
        "verdict": report.get("verdict"),
        "scores_total": (report.get("scores") or {}).get("total"),
        "input_hashes": report.get("input_hashes"),
    }
    if args.dry_run:
        result["data"].update({"dry_run": True, "request_id": rid})
        return finish(result, output=args.output)
    acceptance_bytes = canonical_json_bytes(acceptance)
    acceptance_rel = "%s/%s/acceptance.json" % (CYCLE_FILES["review"], rid)
    relative = "%s/%s/review-report.json" % (CYCLE_FILES["review"], rid)
    _register_artifacts(
        result,
        store,
        cycle,
        [
            (acceptance_rel, "OTHER", "anything-roadmap"),
            (relative, "REVIEW_REPORT", "anything-roadmap-map-reviewer"),
        ],
        business=[{"path": acceptance_rel, "data": acceptance_bytes}],
    )
    result["data"].update(
        {
            "request_id": rid,
            "verdict": report.get("verdict"),
            "scores_total": acceptance["scores_total"],
            "acceptance_path": (directory / "acceptance.json").as_posix(),
            "report_path": relative,
        }
    )
    return finish(result, output=args.output, code="REVIEW_ACCEPTED" if result["ok"] else "REVIEW_REJECTED")


def _accept_deep_closure(
    args: argparse.Namespace,
    result: dict,
    store: SchemaStore,
    cycle,
    index_entry: dict | None,
    rid: str,
    explicit_txid: str | None,
) -> int:
    """Deep Closure Audit (D) via §3.1 item 4(e) & §3.3 8.5a ordinary transaction."""
    try:
        closure_args = build_closure_identity_args(
            cycle.path, rid, explicit_review_type=getattr(args, "review_type", None)
        )
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=CYCLE_FILES["review"])
        return finish(result, output=args.output, code=error.code)
    req_identity = request_identity("update-state", "accept-review", closure_args)
    resumed = _try_same_id_resume(
        result=result,
        cycle=cycle,
        index_entry=index_entry,
        entry_name="update-state",
        subcommand="accept-review",
        identity=req_identity,
        explicit_txid=explicit_txid,
        args=args,
        is_deep=True,
        refuse_code="REVIEW_REJECTED",
    )
    if resumed is not None:
        return resumed

    directory = cycle.review_dir(rid)
    report_path = directory / "review-report.json"
    if not report_path.is_file():
        add_error(result, "REVIEW_REPORT_MISSING: %s" % rid, file=CYCLE_FILES["review"])
        return finish(result, output=args.output, code="REVIEW_REJECTED")
    check_review(result, cycle, rid, store=store, check_acceptance=False)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")
    if args.dry_run:
        result["data"].update(
            {
                "dry_run": True,
                "request_id": rid,
                "args_canonical": req_identity["args_canonical"],
                "request_sha256": req_identity["request_sha256"],
            }
        )
        return finish(result, output=args.output)
    report, _ = read_json_strict(report_path)
    acceptance = {
        "schema_version": "1.0",
        "request_id": rid,
        "accepted_at": now_iso(),
        "decision": "ACCEPTED",
        "calibration": report.get("calibration"),
        "report_sha256": sha256_file(report_path),
        "verdict": report.get("verdict"),
        "scores_total": (report.get("scores") or {}).get("total"),
        "input_hashes": report.get("input_hashes"),
    }
    acceptance_bytes = canonical_json_bytes(acceptance)
    acceptance_rel = "%s/%s/acceptance.json" % (CYCLE_FILES["review"], rid)
    report_rel = "%s/%s/review-report.json" % (CYCLE_FILES["review"], rid)
    _register_artifacts(
        result,
        store,
        cycle,
        [
            (acceptance_rel, "OTHER", "anything-roadmap"),
            (report_rel, "REVIEW_REPORT", "anything-roadmap-map-reviewer"),
        ],
        business=[{"path": acceptance_rel, "data": acceptance_bytes}],
        journal_kind="CLOSURE_ACCEPTANCE",
        req_identity=req_identity,
        explicit_txid=explicit_txid,
        request_id_for_binding=rid,
        force_lock=args.force_lock,
        lock_reason=args.lock_reason,
    )
    result["data"].update(
        {
            "request_id": rid,
            "review_type": "CLOSURE_AUDIT",
            "verdict": report.get("verdict"),
            "request_sha256": req_identity["request_sha256"],
            "acceptance_path": acceptance_rel,
            "report_path": report_rel,
        }
    )
    return finish(result, output=args.output, code="REVIEW_ACCEPTED" if result["ok"] else "REVIEW_REJECTED")


def _accept_deep_review_abc(
    args: argparse.Namespace,
    result: dict,
    store: SchemaStore,
    cycle,
    rid: str,
    request_path: Path,
    report_path: Path,
) -> int:
    """Deep A/B/C acceptance (§3.3 8.3/8.8/8.9): zero-write S10 idempotency + S1-S9 refusal + 11-step commit."""
    # Read-only pending checks BEFORE touching .write-lock!
    if (cycle.path / ACCEPTANCE_PENDING_FILE).is_file():
        add_error(
            result,
            "DEEP_RECOVERY_REQUIRED: unresolved Deep acceptance pending; run recover-acceptance",
            file=ACCEPTANCE_PENDING_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REQUIRED")
    if (cycle.path / BINDING_JOURNAL_FILE).is_file() or (cycle.path / PENDING_FILE).is_file():
        add_error(
            result,
            "PENDING_TRANSACTION_UNRESOLVED: ordinary pending exists; resolve before accepting review",
            file=PENDING_FILE,
        )
        return finish(result, output=args.output, code="PENDING_TRANSACTION_UNRESOLVED")

    acc_path = cycle.review_dir(rid) / "acceptance.json"
    if acc_path.is_file():
        commit_rec, chain_problems = _find_commit_for_request(cycle.path, rid)
        if commit_rec is None and not chain_problems:
            # S1: acceptance written without pending/commit -> must use recover-acceptance
            add_error(
                result,
                "DEEP_RECOVERY_REQUIRED: acceptance.json exists without commit (S1); run recover-acceptance",
                file=CYCLE_FILES["review"],
            )
            return finish(result, output=args.output, code="DEEP_RECOVERY_REQUIRED")
        ok_s10, code_s10, detail_s10 = _verify_s10_acceptance(cycle.path, rid)
        if not ok_s10:
            add_error(result, "%s: %s" % (code_s10, detail_s10), file="%s/%s/acceptance.json" % (CYCLE_FILES["review"], rid))
            return finish(result, output=args.output, code=code_s10)
        # S10 idempotent zero-write return (NO lock created/opened/touched!)
        result["data"].update(
            {
                "request_id": rid,
                "already_accepted": True,
                "state": "S10",
                "commit_sha256": commit_rec["sha256"] if commit_rec else None,
            }
        )
        return finish(result, output=args.output, code="REVIEW_ALREADY_ACCEPTED")

    if not request_path.is_file():
        add_error(result, "REVIEW_REQUEST_MISSING: %s" % rid, file=CYCLE_FILES["review"])
    if not report_path.is_file():
        add_error(result, "REVIEW_REPORT_MISSING: %s" % rid, file=CYCLE_FILES["review"])
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")

    check_review(result, cycle, rid, store=store, check_acceptance=False)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_REJECTED")

    # Verify workflow.manifest_sha256 == disk manifest before writing
    if cycle.json["workflow"].get("manifest_sha256") != cycle.text["manifest"].sha256:
        add_error(
            result,
            "C13_STATE_MANIFEST_BINDING_STALE: workflow-state.json does not bind current manifest",
            file=CYCLE_FILES["workflow"],
        )
        return finish(result, output=args.output, code="REVIEW_REJECTED")

    if args.dry_run:
        result["data"].update({"dry_run": True, "request_id": rid})
        return finish(result, output=args.output)

    req_raw = request_path.read_bytes()
    rep_raw = report_path.read_bytes()
    report, _ = read_json_strict(report_path)
    request_obj, _ = read_json_strict(request_path)
    fault = os.environ.get(FAULT_ENV, "")

    try:
        with CycleLock(
            cycle.path,
            purpose="accept-review",
            force=args.force_lock,
            reason=args.lock_reason,
        ) as lock:
            # Re-read disk control files under OS lock
            manifest_raw = cycle.file("manifest").read_bytes()
            workflow_raw = cycle.file("workflow").read_bytes()
            manifest_obj, _ = read_json_strict(cycle.file("manifest"))
            workflow_obj, _ = read_json_strict(cycle.file("workflow"))
            binding_path = cycle.path / CURRENT_BINDING_FILE
            base_binding_sha = sha256_file(binding_path) if binding_path.is_file() else EMPTY_SHA256

            stamp = now_iso()
            txid = transaction_id("accept-deep", rid, sha256_bytes(req_raw), sha256_bytes(rep_raw))
            acceptance = {
                "schema_version": "1.0",
                "request_id": rid,
                "transaction_id": txid,
                "accepted_at": stamp,
                "decision": "ACCEPTED",
                "report_verdict": report.get("verdict"),
                "calibration": report.get("calibration"),
                "verdict": report.get("verdict"),
                "review_profile": request_obj.get("review_profile"),
                "review_type": request_obj.get("review_type"),
                "request_sha256": sha256_bytes(req_raw),
                "request_bytes": len(req_raw),
                "report_sha256": sha256_bytes(rep_raw),
                "report_bytes": len(rep_raw),
                "base_manifest_sha256": sha256_bytes(manifest_raw),
                "base_workflow_sha256": sha256_bytes(workflow_raw),
                "base_binding_sha256": base_binding_sha,
                "scores_total": (report.get("scores") or {}).get("total"),
                "scope_score": report.get("scope_score"),
                "input_hashes": report.get("input_hashes"),
            }
            if request_obj.get("review_scope") is not None:
                acceptance["review_scope"] = request_obj.get("review_scope")
            acc_bytes = canonical_json_bytes(acceptance)
            lock.verify()
            atomic_write_bytes(acc_path, acc_bytes)
            if fault == "after-acceptance":
                raise InterruptedTransaction("FAULT_INJECTED: interrupted after acceptance.json (S1)")

            pending = derive_deep_acceptance_plan(
                cycle.path,
                request_id=rid,
                acceptance=acceptance,
                acceptance_bytes=acc_bytes,
                manifest=manifest_obj,
                workflow=workflow_obj,
                committed_at=stamp,
            )
            pending_path = cycle.path / ACCEPTANCE_PENDING_FILE
            lock.verify()
            atomic_write_bytes(pending_path, canonical_json_bytes(pending))
            if fault == "after-pending":
                raise InterruptedTransaction("FAULT_INJECTED: interrupted after acceptance pending (S2)")

            outcome = recover_acceptance_state(
                cycle.path,
                request_id=rid,
                transaction_id=txid,
                dry_run=False,
                lock=lock,
                fault=fault,
            )
            if outcome.get("code") == "TRANSACTION_INTERRUPTED":
                raise InterruptedTransaction("FAULT_INJECTED: %s" % outcome.get("detail"))
            if not outcome.get("ok"):
                add_error(result, "%s: %s" % (outcome.get("code"), outcome.get("detail")), file=ACCEPTANCE_PENDING_FILE)
                return finish(result, output=args.output, code=str(outcome.get("code") or "REVIEW_REJECTED"))
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=LOCK_FILE)
        return finish(result, output=args.output, code=error.code)

    result["data"].update(
        {
            "request_id": rid,
            "transaction_id": txid,
            "verdict": report.get("verdict"),
            "report_verdict": report.get("verdict"),
            "request_sha256": sha256_bytes(req_raw),
            "report_sha256": sha256_bytes(rep_raw),
            "acceptance_path": acc_path.as_posix(),
            "report_path": "%s/%s/review-report.json" % (CYCLE_FILES["review"], rid),
            "final_manifest_sha256": outcome.get("final_manifest_sha256"),
            "final_workflow_sha256": outcome.get("final_workflow_sha256"),
            "final_binding_sha256": outcome.get("final_binding_sha256"),
            "commit_sha256": outcome.get("commit_sha256"),
        }
    )
    return finish(result, output=args.output, code="REVIEW_ACCEPTED")


def register_adjudication(args: argparse.Namespace) -> int:
    """Record a human adjudication (Standard legacy OR Deep HUMAN mutually exclusive)."""
    result = new_result("ADJUDICATION_REGISTERED")
    _require_ordinary_lock_reason(args)
    explicit_txid = _validate_explicit_txid(args.transaction_id)
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_RECOVERY_REJECTED")
    cycle, index_entry = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    _require_cycle_mutable(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="ADJUDICATION_REFUSED")
    policy = _deep_policy(cycle)
    is_deep = policy.get("review_profile") == DEEP_PROFILE_VALUE

    # §3.1 item 4(c): strict mutual exclusion between Deep HUMAN and legacy Lite/Standard routes (exit 2)
    if is_deep:
        if not args.scope:
            raise InputError("Deep register-adjudication requires --scope")
        if args.consensus_score is not None:
            raise InputError("--consensus-score is forbidden on Deep register-adjudication (use --scores-file)")
        return _register_deep_adjudication(args, result, store, cycle, index_entry, explicit_txid)

    if args.scope is not None:
        raise InputError("--scope is only allowed on Deep cycles")
    if args.scores_file is not None or args.adjudication_round is not None:
        raise InputError("--scores-file and --round are only allowed on Deep cycles")
    if args.consensus_score is None:
        raise InputError("legacy Standard register-adjudication requires --consensus-score")

    # Legacy P4 Standard route (unchanged contract)
    _require_clean_writes(result, cycle)
    if not result["ok"]:
        return finish(result, output=args.output, code="ADJUDICATION_REFUSED")
    if policy.get("review_profile") != "STANDARD_DUAL_REVIEW":
        add_error(
            result,
            "STANDARD_ADJUDICATION_TIER_DIFFERS: human adjudication requires the Standard review profile",
            file=CYCLE_FILES["policy"],
            field="review_profile",
        )
    threshold = policy.get("release_threshold")
    threshold_value = (
        float(threshold) if isinstance(threshold, (int, float)) and not isinstance(threshold, bool) else 100.0
    )
    if not args.actor.strip():
        add_error(result, "STANDARD_ADJUDICATION_ACTOR_EMPTY", file=STANDARD_ADJUDICATION_FILE, field="actor")
    try:
        evidence_ref = safe_relpath(args.evidence_ref)
    except RoadmapError as error:
        evidence_ref = None
        add_error(
            result,
            "C07_ADJUDICATION_EVIDENCE_UNSAFE: %s" % error,
            file=STANDARD_ADJUDICATION_FILE,
            field="evidence_ref",
        )
    if evidence_ref and not (cycle.path / evidence_ref).is_file():
        add_error(
            result,
            "C07_ADJUDICATION_EVIDENCE_MISSING: %s" % evidence_ref,
            file=STANDARD_ADJUDICATION_FILE,
            field="evidence_ref",
        )
    if not args.rationale.strip():
        add_error(
            result,
            "STANDARD_ADJUDICATION_RATIONALE_EMPTY",
            file=STANDARD_ADJUDICATION_FILE,
            field="rationale",
        )
    if args.consensus_score < threshold_value:
        add_error(
            result,
            "G3_STANDARD_ADJUDICATION_SCORE_BELOW_THRESHOLD: %.1f < %.1f"
            % (args.consensus_score, threshold_value),
            file=STANDARD_ADJUDICATION_FILE,
            field="consensus_score",
        )
    if not result["ok"]:
        return finish(result, output=args.output, code="ADJUDICATION_REFUSED")
    if args.dry_run:
        result["data"].update(
            {
                "dry_run": True,
                "adjudication_path": STANDARD_ADJUDICATION_FILE,
                "decision": args.decision,
                "consensus_score": args.consensus_score,
            }
        )
        return finish(result, output=args.output)
    document = {
        "schema_version": "1.0",
        "release_cycle_id": (cycle.json.get("workflow") or {}).get("release_cycle_id"),
        "decision": args.decision,
        "actor": args.actor.strip(),
        "decided_at": now_iso(),
        "consensus_score": args.consensus_score,
        "evidence_ref": evidence_ref,
        "rationale": args.rationale.strip(),
    }
    path = cycle.path / STANDARD_ADJUDICATION_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    document_bytes = canonical_json_bytes(document)
    _register_artifacts(
        result,
        store,
        cycle,
        [(STANDARD_ADJUDICATION_FILE, "OTHER", "anything-roadmap")],
        business=[{"path": STANDARD_ADJUDICATION_FILE, "data": document_bytes}],
        explicit_txid=explicit_txid,
        force_lock=args.force_lock,
        lock_reason=args.lock_reason,
    )
    result["data"].update(
        {
            "adjudication_path": STANDARD_ADJUDICATION_FILE,
            "decision": args.decision,
            "consensus_score": args.consensus_score,
        }
    )
    return finish(
        result,
        output=args.output,
        code="ADJUDICATION_REGISTERED" if result["ok"] else "ADJUDICATION_REFUSED",
    )


def _deep_policy(cycle) -> dict:
    policy = cycle.json.get("policy") if isinstance(cycle.json.get("policy"), dict) else {}
    return policy


def _deep_policy_view(cycle, policy: dict | None = None) -> dict:
    view = dict(_deep_policy(cycle) if policy is None else policy)
    if "policy" in cycle.text:
        view["_quality_policy_sha256"] = cycle.text["policy"].sha256
    return view


def _deep_require_tier(result: dict, cycle) -> bool:
    if _deep_policy(cycle).get("review_profile") != DEEP_PROFILE_VALUE:
        add_error(
            result,
            "DEEP_TIER_REQUIRED: this command requires the Deep review profile",
            file=CYCLE_FILES["policy"],
            field="review_profile",
        )
        return False
    return True


def _deep_accepted_ab_review_ids(cycle) -> list[str]:
    """Return accepted Deep A/B blind review IDs (accepted C never locks plan/freeze replacement)."""
    accepted: list[str] = []
    for request_id in cycle.reviews:
        directory = cycle.review_dir(request_id)
        acc_path = directory / "acceptance.json"
        req_path = directory / "review-request.json"
        if not acc_path.is_file() or not req_path.is_file():
            continue
        try:
            acc, _ = read_json_strict(acc_path)
            req, _ = read_json_strict(req_path)
        except InputError:
            continue
        if (
            isinstance(acc, dict)
            and acc.get("decision") == "ACCEPTED"
            and isinstance(req, dict)
            and req.get("review_type") == "BLIND_REVIEW"
            and req.get("review_profile") == DEEP_PROFILE_VALUE
        ):
            accepted.append(request_id)
    return accepted


def _deep_collect_pairs(cycle) -> list[dict]:
    pairs: list[dict] = []
    for request_id in cycle.reviews:
        directory = cycle.review_dir(request_id)
        request_path = directory / "review-request.json"
        report_path = directory / "review-report.json"
        acc_path = directory / "acceptance.json"
        if not request_path.is_file() or not report_path.is_file():
            continue
        try:
            req = load_json_exact(request_path)
            rep = load_json_exact(report_path)
        except (OSError, DeepContractError):
            continue
        if not isinstance(req, dict) or not isinstance(rep, dict):
            continue
        acc = None
        if acc_path.is_file():
            try:
                loaded = load_json_exact(acc_path)
                if isinstance(loaded, dict):
                    acc = loaded
            except (OSError, DeepContractError):
                acc = None
        pairs.append(
            {
                "request_id": request_id,
                "request": req,
                "report": rep,
                "acceptance": acc,
                "request_sha256": sha256_file(request_path),
                "report_sha256": sha256_file(report_path),
            }
        )
    return pairs


def _deep_actual_hashes(cycle) -> dict:
    freeze_path = cycle.path / DEEP_FREEZE_REL
    return {
        "requirements_sha256": cycle.text["requirements"].sha256 if "requirements" in cycle.text else None,
        "architecture_sha256": cycle.text["architecture"].sha256 if "architecture" in cycle.text else None,
        "scope_sha256": cycle.text["scope"].sha256 if "scope" in cycle.text else None,
        "quality_policy_sha256": cycle.text["policy"].sha256 if "policy" in cycle.text else None,
        "learning_map_sha256": cycle.text["map"].sha256 if "map" in cycle.text else None,
        "final_text_freeze_sha256": sha256_file(freeze_path) if freeze_path.is_file() else None,
    }


def _deep_add_contract_error(result: dict, path: str, error: Exception) -> None:
    code = getattr(error, "code", "DEEP_CONTRACT_INVALID")
    detail = getattr(error, "detail", str(error))
    add_error(result, "%s: %s" % (code, detail), file=path)


def _deep_load_freeze(cycle) -> tuple[dict | None, str | None]:
    path = cycle.path / DEEP_FREEZE_REL
    if not path.is_file():
        return None, None
    try:
        record = load_json_exact(path)
    except (OSError, DeepContractError):
        return None, None
    return record, sha256_file(path)


def freeze_final_text(args: argparse.Namespace) -> int:
    """Freeze exact current learning-map.md bytes (P5 Deep)."""
    result = new_result("FINAL_TEXT_FROZEN")
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="FINAL_TEXT_FREEZE_REFUSED")
    cycle, _ = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    _require_clean_writes(result, cycle)
    if not _deep_require_tier(result, cycle):
        return finish(result, output=args.output, code="FINAL_TEXT_FREEZE_REFUSED")
    map_path = cycle.path / CYCLE_FILES["map"]
    if not map_path.is_file():
        add_error(result, "DEEP_FINAL_TEXT_NOT_FROZEN: %s is missing" % CYCLE_FILES["map"], file=CYCLE_FILES["map"])
    if not result["ok"]:
        return finish(result, output=args.output, code="FINAL_TEXT_FREEZE_REFUSED")
    data = map_path.read_bytes()
    digest = sha256_bytes(data)
    freeze_path = cycle.path / DEEP_FREEZE_REL
    existing, existing_sha = _deep_load_freeze(cycle)
    entries: list[tuple[str, str, str]] = []
    business: list[dict] = []
    if existing is not None:
        if existing.get("learning_map_sha256") == digest and existing.get("learning_map_bytes") == len(data):
            result["data"].update(
                {
                    "already_frozen": True,
                    "learning_map_sha256": digest,
                    "freeze_path": DEEP_FREEZE_REL,
                    "freeze_sha256": existing_sha,
                }
            )
            return finish(result, output=args.output, code="FINAL_TEXT_ALREADY_FROZEN")
        if _deep_accepted_ab_review_ids(cycle):
            add_error(
                result,
                "DEEP_PLAN_REPLACEMENT_LOCKED: an accepted Deep A/B review already pins this freeze",
                file=DEEP_FREEZE_REL,
            )
        if not args.replace:
            add_error(
                result,
                "DEEP_FINAL_TEXT_FROZEN_REFUSED: a different final text is already frozen; pass --replace",
                file=DEEP_FREEZE_REL,
            )
        if not result["ok"]:
            return finish(result, output=args.output, code="FINAL_TEXT_FREEZE_REFUSED")
        old_bytes = freeze_path.read_bytes()
        history_rel = "%s/%s/final-text.freeze.json" % (DEEP_FREEZE_HISTORY_REL, str(existing_sha))
        entries.append((history_rel, "OTHER", "anything-roadmap"))
        business.append({"path": history_rel, "data": old_bytes})

    record = {
        "schema_version": "1.0",
        "release_cycle_id": (cycle.json.get("workflow") or {}).get("release_cycle_id"),
        "learning_map_sha256": digest,
        "learning_map_bytes": len(data),
        "frozen_at": now_iso(),
        "frozen_by": args.actor.strip() or "user",
        "status": "FROZEN",
    }
    for message in store.errors("deep-final-text-freeze", record):
        add_error(result, "DEEP_FINAL_TEXT_FROZEN_REFUSED: %s" % message, file=DEEP_FREEZE_REL)
    if not result["ok"]:
        return finish(result, output=args.output, code="FINAL_TEXT_FREEZE_REFUSED")
    freeze_bytes = canonical_json_bytes(record)
    entries.append((DEEP_FREEZE_REL, "FINAL_TEXT_FREEZE", "anything-roadmap"))
    business.append({"path": DEEP_FREEZE_REL, "data": freeze_bytes})
    _register_artifacts(result, store, cycle, entries, business=business)
    result["data"].update(
        {
            "learning_map_sha256": digest,
            "learning_map_bytes": len(data),
            "freeze_path": DEEP_FREEZE_REL,
            "freeze_sha256": sha256_bytes(freeze_bytes),
            "replaced": existing is not None,
        }
    )
    return finish(result, output=args.output, code="FINAL_TEXT_FROZEN" if result["ok"] else "FINAL_TEXT_FREEZE_REFUSED")


def _deep_read_plan_source(result: dict, raw: str) -> dict | None:
    path = Path(raw)
    if not path.is_file():
        add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: plan file not found: %s" % raw, file=DEEP_PLAN_REL)
        return None
    try:
        plan = load_json_exact(path)
    except (OSError, DeepContractError) as exc:
        add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: %s" % exc, file=DEEP_PLAN_REL)
        return None
    if not isinstance(plan, dict):
        add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: plan must be a JSON object", file=DEEP_PLAN_REL)
        return None
    return plan


def prepare_deep_shards(args: argparse.Namespace) -> int:
    """Validate and register the frozen Deep shard plan (§4.1)."""
    result = new_result("DEEP_SHARDS_PREPARED")
    store = SchemaStore()
    resolved = _resolve_cycle_for_entry(args, result)
    if resolved is None:
        return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")
    cycle, _ = resolved
    if "workflow" in cycle.missing or "manifest" in cycle.missing:
        raise RoadmapError("cycle has no workflow-state.json or manifest.json")
    _require_clean_writes(result, cycle)
    if not _deep_require_tier(result, cycle):
        return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")
    freeze, _freeze_sha = _deep_load_freeze(cycle)
    if freeze is None:
        add_error(result, "DEEP_FINAL_TEXT_NOT_FROZEN: freeze final text before preparing shards", file=DEEP_FREEZE_REL)
    plan = _deep_read_plan_source(result, args.plan)
    if plan is None or not result["ok"]:
        return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")
    for message in store.errors("deep-shard-plan", plan):
        add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: SCHEMA: %s" % message, file=DEEP_PLAN_REL)
    policy_view = _deep_policy_view(cycle)
    architecture = cycle.json.get("architecture") if isinstance(cycle.json.get("architecture"), dict) else None
    try:
        validate_plan(plan, policy_view, architecture=architecture)
    except DeepContractError as exc:
        _deep_add_contract_error(result, DEEP_PLAN_REL, exc)
    actual = _deep_actual_hashes(cycle)
    plan_hashes = plan.get("input_hashes") or {}
    for key, value in actual.items():
        if value is not None and plan_hashes.get(key) != value:
            add_error(
                result,
                "G3_DEEP_PLAN_STALE: input_hashes.%s does not match the current cycle bytes" % key,
                file=DEEP_PLAN_REL,
                field="input_hashes.%s" % key,
            )
    binding = plan.get("g1_binding")
    requirements = cycle.json.get("requirements") if isinstance(cycle.json.get("requirements"), dict) else None
    if isinstance(binding, dict):
        for problem in validate_g1_binding(binding, policy_view, requirements=requirements):
            add_error(result, "%s: %s" % (problem["code"], problem["detail"]), file=DEEP_PLAN_REL)
    pairs = _deep_collect_pairs(cycle)
    approval, approval_problem = derive_deep_architecture_approval(
        pairs,
        actual_arch_sha=actual["architecture_sha256"],
        actual_scope_sha=actual["scope_sha256"],
        for_g3=False,
    )
    approvals = plan.get("approval_hashes") or {}
    if approval_problem is not None:
        add_error(result, "%s: %s" % (approval_problem["code"], approval_problem["detail"]), file=DEEP_PLAN_REL)
    elif approval is not None:
        for plan_key, approval_key in (
            ("architecture_request_sha256", "request_sha256"),
            ("architecture_report_sha256", "report_sha256"),
            ("architecture_sha256", "architecture_sha256"),
            ("scope_sha256", "scope_sha256"),
        ):
            if approvals.get(plan_key) != approval.get(approval_key):
                add_error(
                    result,
                    "DEEP_PLAN_APPROVAL_STALE: approval_hashes.%s does not match latest PASS architecture review"
                    % plan_key,
                    file=DEEP_PLAN_REL,
                    field="approval_hashes.%s" % plan_key,
                )
    if not result["ok"]:
        return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")

    plan_bytes = canonical_json_bytes(plan)
    plan_sha = sha256_bytes(plan_bytes)
    target = cycle.path / DEEP_PLAN_REL
    replaced = False
    entries: list[tuple[str, str, str]] = []
    business: list[dict] = []
    if target.is_file():
        old_sha = sha256_file(target)
        if args.replace and _deep_accepted_ab_review_ids(cycle):
            add_error(
                result,
                "DEEP_PLAN_REPLACEMENT_LOCKED: an accepted Deep A/B review pins the current plan",
                file=DEEP_PLAN_REL,
            )
            return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")
        if old_sha == plan_sha:
            result["data"].update({"plan_sha256": plan_sha, "already_prepared": True, "plan_path": DEEP_PLAN_REL})
            return finish(result, output=args.output, code="DEEP_SHARDS_ALREADY_PREPARED")
        if _deep_accepted_ab_review_ids(cycle):
            add_error(
                result,
                "DEEP_PLAN_REPLACEMENT_LOCKED: an accepted Deep A/B review pins the current plan",
                file=DEEP_PLAN_REL,
            )
            return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")
        if not args.replace:
            add_error(
                result,
                "DEEP_PLAN_REPLACEMENT_LOCKED: a different plan exists; pass --replace to archive and replace it",
                file=DEEP_PLAN_REL,
            )
            return finish(result, output=args.output, code="DEEP_SHARDS_REFUSED")
        replaced = True
        old_bytes = target.read_bytes()
        hist_rel = "%s/%s.json" % (DEEP_PLAN_HISTORY_REL, old_sha[:12])
        entries.append((hist_rel, "OTHER", "anything-roadmap"))
        business.append({"path": hist_rel, "data": old_bytes})

    stamp = now_iso()
    metadata = {
        "schema_version": "1.0",
        "plan_sha256": plan_sha,
        "bytes": len(plan_bytes),
        "prepared_at": stamp,
        "prepared_by": args.actor.strip() or "anything-roadmap",
    }
    if replaced and getattr(args, "reason", None):
        metadata["replace_reason"] = str(args.reason).strip()
    metadata_bytes = canonical_json_bytes(metadata)
    entries.extend(
        [
            (DEEP_PLAN_REL, "SHARD_PLAN", "anything-roadmap"),
            (DEEP_PLAN_META_REL, "OTHER", "anything-roadmap"),
        ]
    )
    business.extend(
        [
            {"path": DEEP_PLAN_REL, "data": plan_bytes},
            {"path": DEEP_PLAN_META_REL, "data": metadata_bytes},
        ]
    )
    try:
        _register_artifacts(result, store, cycle, entries, business=business)
    except OSError as exc:
        add_error(result, "DEEP_PLAN_WRITE_FAILED: %s" % exc, file=DEEP_PLAN_REL)
    result["data"].update(
        {
            "plan_path": DEEP_PLAN_REL,
            "plan_sha256": plan_sha,
            "plan_bytes": len(plan_bytes),
            "metadata_path": DEEP_PLAN_META_REL,
            "replaced": replaced,
            "shards": [item.get("shard_id") for item in plan.get("shards") or []],
        }
    )
    return finish(result, output=args.output, code="DEEP_SHARDS_PREPARED" if result["ok"] else "DEEP_SHARDS_REFUSED")


def _deep_plan_for_review(result: dict, cycle):
    plan_path = cycle.path / DEEP_PLAN_REL
    if not plan_path.is_file():
        add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: %s is missing" % DEEP_PLAN_REL, file=DEEP_PLAN_REL)
        return None, None
    try:
        plan = load_json_exact(plan_path)
    except (OSError, DeepContractError) as exc:
        add_error(result, "G3_DEEP_SHARD_PLAN_INVALID: %s" % exc, file=DEEP_PLAN_REL)
        return None, None
    return plan, sha256_file(plan_path)


def _deep_scope_from_args(args, plan) -> tuple[str, str]:
    kind = (getattr(args, "review_scope", None) or "").upper()
    shard_id = getattr(args, "shard_id", None) or ""
    if not kind and shard_id:
        kind = "SHARD"
    if kind not in ("SHARD", "GLOBAL"):
        raise RoadmapError("--review-scope SHARD|GLOBAL is required for Deep blind reviews")
    if kind == "GLOBAL":
        return kind, "global"
    if not shard_id:
        raise RoadmapError("--shard-id is required for a SHARD review scope")
    known = {item.get("shard_id"): item for item in plan.get("shards") or []}
    if shard_id not in known:
        raise RoadmapError("unknown shard id %r" % shard_id)
    return kind, shard_id if shard_id.startswith("shard-") else "shard-" + shard_id


def _deep_shard_ref(plan: dict, scope_key_value: str) -> str:
    ids = [str(item.get("shard_id")) for item in plan.get("shards") or []]
    if scope_key_value in ids:
        return scope_key_value
    return scope_key_value[len("shard-"):] if scope_key_value.startswith("shard-") else scope_key_value


def _prepare_deep_review(args, result: dict, store: SchemaStore, cycle, policy: dict, requirements: dict) -> int | None:
    if policy.get("review_profile") != DEEP_PROFILE_VALUE:
        return None
    if args.review_type != "BLIND_REVIEW":
        return None
    plan, plan_sha = _deep_plan_for_review(result, cycle)
    freeze, freeze_sha = _deep_load_freeze(cycle)
    if freeze is None:
        add_error(result, "DEEP_FINAL_TEXT_NOT_FROZEN: freeze the final text before preparing shard reviews", file=DEEP_FREEZE_REL)
    if plan is None or not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    try:
        kind, key = _deep_scope_from_args(args, plan)
    except RoadmapError as error:
        add_error(result, "DEEP_REVIEW_SCOPE_INVALID: %s" % error, file=CYCLE_FILES["review"])
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    policy_view = _deep_policy_view(cycle, policy)
    architecture = cycle.json.get("architecture") if isinstance(cycle.json.get("architecture"), dict) else None
    try:
        validate_plan(plan, policy_view, architecture=architecture)
    except DeepContractError as exc:
        _deep_add_contract_error(result, DEEP_PLAN_REL, exc)
    actual = _deep_actual_hashes(cycle)
    plan_hashes = plan.get("input_hashes") or {}
    for name, value in actual.items():
        if value is not None and plan_hashes.get(name) != value:
            add_error(result, "G3_DEEP_PLAN_STALE: input_hashes.%s is stale" % name, file=DEEP_PLAN_REL)
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")

    scope_ref = None if kind == "GLOBAL" else _deep_shard_ref(plan, key)
    payload = expected_package_payload(plan, kind, scope_ref)
    payload_sha = package_payload_sha256(payload)
    pkg_path = package_path(cycle.path / DEEP_PACKAGES_REL, key, plan_sha)
    package_rel = pkg_path.relative_to(cycle.path).as_posix()
    # Deterministic immutable package document (no volatile timestamp so reuse is byte-identical, D-POS-18 / D-NEG-20)
    package_document: dict[str, Any] = {
        "schema_version": "1.0",
        "kind": "DEEP_REVIEW_PACKAGE",
        "review_scope": {"kind": kind},
        "plan_sha256": plan_sha,
        "final_text_freeze_sha256": freeze_sha,
        "learning_map_sha256": actual.get("learning_map_sha256"),
        "package_payload_sha256": payload_sha,
        "payload": payload,
    }
    if kind == "SHARD":
        package_document["shard_id"] = scope_ref
    package_bytes = canonical_json_bytes(package_document)
    if pkg_path.is_file():
        existing_bytes = pkg_path.read_bytes()
        if existing_bytes != package_bytes:
            add_error(
                result,
                "DEEP_PACKAGE_IMMUTABLE: %s already exists with different bytes" % package_rel,
                file=package_rel,
            )
            return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    request_dir = cycle.review_dir(args.request_id)
    if request_dir.exists():
        add_error(result, "REVIEW_REQUEST_EXISTS: %s" % args.request_id, file=CYCLE_FILES["review"])
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")

    extra_entries: list[tuple[str, str, str]] = []
    extra_business: list[dict] = []
    package_files = [{"path": package_rel, "sha256": sha256_bytes(package_bytes), "bytes": len(package_bytes)}]
    seen_paths = {package_rel}

    # For GLOBAL packages, generate deterministic coverage-matrix.json (§4.4)
    if kind == "GLOBAL":
        matrix_doc = {
            "schema_version": "1.0",
            "plan_sha256": plan_sha,
            "learning_map_sha256": actual.get("learning_map_sha256"),
            "shards": [
                {
                    "shard_id": s.get("shard_id"),
                    "node_ids": list(s.get("node_ids") or []),
                    "knowledge_point_count": s.get("knowledge_point_count"),
                }
                for s in (plan.get("shards") or [])
            ],
        }
        matrix_bytes = canonical_json_bytes(matrix_doc)
        matrix_rel = (pkg_path.parent / "coverage-matrix.json").relative_to(cycle.path).as_posix()
        extra_entries.append((matrix_rel, "OTHER", "anything-roadmap"))
        extra_business.append({"path": matrix_rel, "data": matrix_bytes})
        package_files.append({"path": matrix_rel, "sha256": sha256_bytes(matrix_bytes), "bytes": len(matrix_bytes)})
        seen_paths.add(matrix_rel)

    # Per-request access log outside package payload (§3.1 item 3)
    access_rel = (pkg_path.parent / "access" / ("%s.json" % args.request_id)).relative_to(cycle.path).as_posix()
    access_doc = {
        "schema_version": "1.0",
        "request_id": args.request_id,
        "scope": key,
        "plan_sha256": plan_sha,
        "package_path": package_rel,
        "package_sha256": sha256_bytes(package_bytes),
        "created_at": now_iso(),
        "reads": [],
    }
    extra_entries.append((access_rel, "OTHER", "anything-roadmap"))
    extra_business.append({"path": access_rel, "data": canonical_json_bytes(access_doc)})

    for raw in args.package or []:
        try:
            relative = safe_relpath(raw)
        except RoadmapError as error:
            add_error(result, "C07_REVIEW_PACKAGE_PATH_UNSAFE: %s" % error, file=CYCLE_FILES["review"])
            continue
        if REVIEW_FORBIDDEN.search(relative):
            add_error(
                result,
                "C14_FORBIDDEN_REVIEW_INPUT: %s" % relative,
                file=CYCLE_FILES["review"],
                field="package_files",
            )
            continue
        if relative in seen_paths:
            continue
        path = cycle.path / relative
        if not path.is_file():
            add_error(result, "C07_REVIEW_PACKAGE_FILE_MISSING: %s" % relative, file=CYCLE_FILES["review"])
            continue
        seen_paths.add(relative)
        package_files.append({"path": relative, "sha256": sha256_file(path), "bytes": path.stat().st_size})

    scope_payload: dict[str, Any] = {"kind": kind}
    if kind == "SHARD":
        scope_payload["shard_id"] = scope_ref
    assigned = (
        [item.strip() for item in (args.assigned_node_ids or "").split(",") if item.strip()]
        if args.assigned_node_ids
        else []
    )
    if not assigned:
        if kind == "SHARD":
            assigned = list(
                next(item.get("node_ids") or [] for item in plan.get("shards") or [] if item.get("shard_id") == scope_ref)
            )
        else:
            assigned = list((plan.get("global_review") or {}).get("assigned_node_ids") or [])
    input_hashes = dict(_current_hashes(cycle))
    input_hashes.update(
        {
            "shard_plan_sha256": plan_sha,
            "final_text_freeze_sha256": freeze_sha,
            "scope_sha256": actual.get("scope_sha256"),
        }
    )
    request: dict[str, Any] = {
        "schema_version": "1.0",
        "request_id": args.request_id,
        "release_cycle_id": (cycle.json.get("workflow") or {}).get("release_cycle_id"),
        "review_type": "BLIND_REVIEW",
        "review_profile": profile_value(policy),
        "execution_mode": requirements.get("execution_mode"),
        "assigned_node_ids": assigned,
        "input_hashes": input_hashes,
        "package_files": package_files,
        "excluded_input_categories": ["AUTHOR_PROCESS", "PREVIOUS_SCORES", "PEER_REPORTS"],
        "finding_ids": [item.strip() for item in (args.finding_ids or "").split(",") if item.strip()],
        "created_at": now_iso(),
        "review_scope": scope_payload,
    }
    if kind == "SHARD":
        request["shard_id"] = scope_ref
    cal_raw: bytes | None = None
    if (result["ok"] and not getattr(args, "dry_run", False)
            and request["review_type"] == "BLIND_REVIEW" and "calibration_policy" in policy):
        from calibration import resolve_bundle
        cal_block, cal_raw = resolve_bundle(policy)
        request["calibration"] = result["data"]["calibration"] = cal_block
    for message in store.errors("review-request", request):
        add_error(result, "REVIEW_REQUEST_INVALID: %s" % message, file=CYCLE_FILES["review"])
    if not result["ok"]:
        return finish(result, output=args.output, code="REVIEW_PREPARATION_REFUSED")
    round_document = {
        "schema_version": "1.0",
        "request_id": args.request_id,
        "review_round": args.review_round,
        "created_at": now_iso(),
    }
    request_rel = "%s/%s/review-request.json" % (CYCLE_FILES["review"], args.request_id)
    round_rel = "%s/%s/review-round.json" % (CYCLE_FILES["review"], args.request_id)
    entries = [
        (package_rel, "OTHER", "anything-roadmap"),
        *extra_entries,
        (request_rel, "REVIEW_REQUEST", "anything-roadmap"),
        (round_rel, "OTHER", "anything-roadmap"),
    ]
    business = [
        {"path": package_rel, "data": package_bytes},
        *extra_business,
        {"path": request_rel, "data": canonical_json_bytes(request)},
        {"path": round_rel, "data": canonical_json_bytes(round_document)},
    ]
    cal_ref = (request.get("calibration") or {}).get("evidence_ref")
    if cal_raw is not None and isinstance(cal_ref, str) and cal_ref:
        entries.append((cal_ref, "OTHER", "anything-roadmap"))
        business.append({"path": cal_ref, "data": cal_raw})
    _register_artifacts(result, store, cycle, entries, business=business)
    result["data"].update(
        {
            "request_id": args.request_id,
            "review_profile": DEEP_PROFILE_VALUE,
            "review_scope": scope_payload,
            "package_path": package_rel,
            "package_payload_sha256": payload_sha,
            "review_round": args.review_round,
            "assigned_node_ids": assigned,
            "request_path": request_rel,
        }
    )
    return finish(result, output=args.output, code="REVIEW_PREPARED" if result["ok"] else "REVIEW_PREPARATION_REFUSED")


def profile_value(policy: dict) -> str:
    return str(policy.get("review_profile"))


def _register_deep_adjudication(
    args: argparse.Namespace,
    result: dict,
    store: SchemaStore,
    cycle,
    index_entry: dict | None,
    explicit_txid: str | None,
) -> int:
    """Deep HUMAN adjudication (§3.1 item 4 + §3.3 8.5a)."""
    if (cycle.path / ACCEPTANCE_PENDING_FILE).is_file():
        add_error(
            result,
            "DEEP_RECOVERY_REQUIRED: unresolved Deep acceptance pending; run recover-acceptance first",
            file=ACCEPTANCE_PENDING_FILE,
        )
        return finish(result, output=args.output, code="DEEP_RECOVERY_REQUIRED")

    # Step 0a: If a binding journal exists, validate its formal nested fields BEFORE identity checks (D-NEG-109)
    if (cycle.path / BINDING_JOURNAL_FILE).is_file():
        try:
            load_journal(cycle.path)
        except DeepContractError as error:
            add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
            return finish(result, output=args.output, code=error.code)

    # Step 0b: Normalize CLI business arguments & verify SHARD_PLAN (canonical path + resolve + sha256 + bytes)
    scope = norm_scope_key(args.scope)
    if args.reason is not None and not args.replace:
        add_error(result, "DEEP_ADJUDICATION_CONFLICT: --reason requires --replace", file=DEEP_ADJUDICATIONS_REL)
        return finish(result, output=args.output, code="DEEP_ADJUDICATION_CONFLICT")
    round_num = 2 if args.adjudication_round is None else int(args.adjudication_round)
    if round_num < 1:
        raise InputError("--round must be an integer >= 1")
    actor_norm = nfc_no_control(args.actor, "actor").strip()
    rationale_norm = nfc_no_control(args.rationale, "rationale").strip()
    if not actor_norm or not rationale_norm:
        raise InputError("--actor and --rationale must be non-empty")
    reason_norm = nfc_no_control(args.reason, "reason") if args.reason is not None else None
    evidence_rel = norm_cycle_rel_path(args.evidence_ref, cycle.path, "evidence-ref")
    if not (cycle.path / evidence_rel).is_file():
        add_error(
            result,
            "DEEP_ADJUDICATION_CONFLICT: evidence file missing: %s" % evidence_rel,
            file=DEEP_ADJUDICATIONS_REL,
        )
        return finish(result, output=args.output, code="DEEP_ADJUDICATION_CONFLICT")

    raw_rids = [norm_closure_request_id(item) for item in (args.request_id or [])]
    if len(set(raw_rids)) != len(raw_rids):
        raise InputError("duplicate --request-id in register-adjudication")
    sorted_rids = sorted(raw_rids)

    if not args.scores_file:
        raise InputError("Deep register-adjudication requires --scores-file")
    scores_rel = norm_cycle_rel_path(args.scores_file, cycle.path, "scores-file")
    scores_path = cycle.path / scores_rel

    # Load and validate SHARD_PLAN (D-NEG-103/104/106)
    try:
        plan, plan_sha, _plan_raw = load_registered_shard_plan(cycle.path)
        block_kind, scope_ref = resolve_plan_scope_block(plan, scope)
    except DeepContractError as exc:
        add_error(result, "%s: %s" % (exc.code, exc.detail), file=DEEP_PLAN_REL)
        return finish(result, output=args.output, code=exc.code)

    if not scores_path.is_file():
        add_error(
            result,
            "DEEP_ADJUDICATION_CONFLICT: scores file missing: %s" % scores_rel,
            file=DEEP_ADJUDICATIONS_REL,
        )
        return finish(result, output=args.output, code="DEEP_ADJUDICATION_CONFLICT")

    # Strict two-pass scores-file validation (D-NEG-97③④⑤, D-NEG-99, D-NEG-107)
    scores_raw = scores_path.read_bytes()
    try:
        scores_obj, exact_score, decode_events = validate_scores_file_bytes(scores_raw, block_kind)
    except DeepContractError as exc:
        if exc.decode_events is not None:
            result["data"]["decode_events"] = exc.decode_events
        add_error(result, "%s: %s" % (exc.code, exc.detail), file=scores_rel)
        return finish(result, output=args.output, code=exc.code)
    result["data"]["decode_events"] = decode_events

    # Build §3.3 8.5a canonical identity BEFORE generating any new transaction_id!
    identity_args = {
        "actor": actor_norm,
        "decision": args.decision,
        "evidence_ref": evidence_rel,
        "rationale": rationale_norm,
        "reason": reason_norm,
        "replace": bool(args.replace),
        "request_ids": sorted_rids,
        "round": round_num,
        "scope": scope,
        "scores_file": {
            "bytes": len(scores_raw),
            "path": scores_rel,
            "sha256": sha256_bytes(scores_raw),
        },
    }
    req_identity = request_identity("update-state", "register-adjudication", identity_args)
    result["data"]["args_canonical"] = req_identity["args_canonical"]
    result["data"]["request_sha256"] = req_identity["request_sha256"]

    # Check pending journal / built-in same-ID resume (D-POS-59/60/61/63, D-NEG-95/96/97①②)
    resumed = _try_same_id_resume(
        result=result,
        cycle=cycle,
        index_entry=index_entry,
        entry_name="update-state",
        subcommand="register-adjudication",
        identity=req_identity,
        explicit_txid=explicit_txid,
        args=args,
        is_deep=True,
        refuse_code="DEEP_RECOVERY_REJECTED",
    )
    if resumed is not None:
        return resumed

    if not passes_release_threshold(exact_score):
        add_error(
            result,
            "DEEP_ADJUDICATION_BELOW_THRESHOLD: HUMAN score %s is below 90" % display_value(exact_score),
            file=DEEP_ADJUDICATIONS_REL,
        )
        return finish(result, output=args.output, code="DEEP_ADJUDICATION_BELOW_THRESHOLD")

    freeze, freeze_sha = _deep_load_freeze(cycle)
    if freeze is None or freeze_sha is None:
        add_error(result, "DEEP_FINAL_TEXT_NOT_FROZEN: final text freeze record missing", file=DEEP_FREEZE_REL)
        return finish(result, output=args.output, code="DEEP_FINAL_TEXT_NOT_FROZEN")

    actual = _deep_actual_hashes(cycle)
    canonical_scope = "global" if block_kind == "GLOBAL" else (scope_ref if scope_ref.startswith("shard-") else "shard-" + scope_ref)
    payload_sha = package_payload_sha256(
        expected_package_payload(plan, block_kind, None if block_kind == "GLOBAL" else scope_ref)
    )
    pkg_full = package_path(cycle.path / DEEP_PACKAGES_REL, canonical_scope, plan_sha)
    package_file_sha = sha256_file(pkg_full) if pkg_full.is_file() else ""

    bound_rids: list[str] = list(sorted_rids)
    if not bound_rids:
        for req_id in cycle.reviews:
            req_p = cycle.review_dir(req_id) / "review-request.json"
            if not req_p.is_file():
                continue
            try:
                req_doc, _ = read_json_strict(req_p)
            except InputError:
                continue
            if not isinstance(req_doc, dict) or req_doc.get("review_type") != "BLIND_REVIEW":
                continue
            rscope = req_doc.get("review_scope") or {}
            try:
                rkey = scope_key(rscope)
            except DeepContractError:
                continue
            if rkey == canonical_scope:
                bound_rids.append(req_id)
        bound_rids = sorted(set(bound_rids))

    bound_req_shas: list[str] = []
    bound_rep_shas: list[str] = []
    for req_id in bound_rids:
        req_p = cycle.review_dir(req_id) / "review-request.json"
        rep_p = cycle.review_dir(req_id) / "review-report.json"
        if req_p.is_file():
            bound_req_shas.append(sha256_file(req_p))
        if rep_p.is_file():
            bound_rep_shas.append(sha256_file(rep_p))

    adj_target = adjudication_path(cycle.path / DEEP_ADJUDICATIONS_REL, canonical_scope, plan_sha)
    adj_rel = adj_target.relative_to(cycle.path).as_posix()
    entries: list[tuple[str, str, str]] = []
    business: list[dict] = []
    if adj_target.is_file():
        if not args.replace:
            add_error(
                result,
                "DEEP_ADJUDICATION_CONFLICT: %s already exists (pass --replace to archive and replace)" % adj_rel,
                file=adj_rel,
            )
            return finish(result, output=args.output, code="DEEP_ADJUDICATION_CONFLICT")
        old_bytes = adj_target.read_bytes()
        old_sha = sha256_bytes(old_bytes)
        hist_rel = "%s/%s/history/%s.json" % (DEEP_ADJUDICATIONS_REL, canonical_scope, old_sha[:12])
        entries.append((hist_rel, "OTHER", "anything-roadmap"))
        business.append({"path": hist_rel, "data": old_bytes})

    record = {
        "schema_version": "1.0",
        "scope": canonical_scope,
        "scope_denominator": SCOPE_DENOMINATOR[block_kind],
        "plan_sha256": plan_sha,
        "final_text_freeze_sha256": freeze_sha,
        "learning_map_sha256": actual.get("learning_map_sha256"),
        "package_payload_sha256": payload_sha,
        "package_file_sha256": package_file_sha,
        "request_ids": bound_rids,
        "request_sha256": bound_req_shas,
        "report_sha256": bound_rep_shas,
        "round": round_num,
        "consensus_method": "HUMAN",
        "dimension_scores": {
            name: ratio_payload(fraction(val)) for name, val in scores_obj["dimension_scores"].items()
        },
        "scope_score": ratio_payload(exact_score),
        "decision": args.decision,
        "rationale": rationale_norm,
        "actor": actor_norm,
        "evidence_ref": evidence_rel,
        "scores_file": identity_args["scores_file"],
        "decided_at": now_iso(),
    }
    if args.dry_run:
        result["data"].update(
            {
                "dry_run": True,
                "adjudication_path": adj_rel,
                "scope": canonical_scope,
                "scope_score": record["scope_score"],
                "decision": args.decision,
            }
        )
        return finish(result, output=args.output)

    entries.append((adj_rel, "OTHER", "anything-roadmap"))
    business.append({"path": adj_rel, "data": canonical_json_bytes(record)})
    _register_artifacts(
        result,
        store,
        cycle,
        entries,
        business=business,
        journal_kind="ADJUDICATION_REGISTRATION",
        req_identity=req_identity,
        explicit_txid=explicit_txid,
        force_lock=args.force_lock,
        lock_reason=args.lock_reason,
    )
    result["data"].update(
        {
            "adjudication_path": adj_rel,
            "scope": canonical_scope,
            "scope_score": record["scope_score"],
            "decision": args.decision,
        }
    )
    return finish(
        result,
        output=args.output,
        code="ADJUDICATION_REGISTERED" if result["ok"] else "ADJUDICATION_REFUSED",
    )


def _register_artifacts(
    result: dict,
    store: SchemaStore,
    cycle,
    entries: list[tuple[str, str, str]],
    *,
    business: list[dict] | None = None,
    journal_kind: str = "STATE_TRANSITION",
    req_identity: dict[str, Any] | None = None,
    explicit_txid: str | None = None,
    request_id_for_binding: str | None = None,
    force_lock: bool = False,
    lock_reason: str | None = None,
) -> None:
    manifest = cycle.json["manifest"]
    workflow = cycle.json["workflow"]
    business = list(business or [])
    written = {item["path"]: item["data"] for item in business}
    missing = [
        relative
        for relative, _, _ in entries
        if relative not in written and not (cycle.path / relative).is_file()
    ]
    if missing:
        for relative in missing:
            add_error(result, "ARTIFACT_MISSING: %s" % relative, file=CYCLE_FILES["manifest"])
        return
    stamp = now_iso()
    seed_paths = ",".join(sorted(relative for relative, _, _ in entries))
    transaction_id_value = explicit_txid or transaction_id("register", seed_paths, stamp)
    replaced = {relative for relative, _, _ in entries}
    artifacts = [item for item in manifest.get("artifacts") or [] if item.get("path") not in replaced]
    for relative, artifact_type, producer in entries:
        if relative in written:
            data = written[relative]
            artifact_sha = sha256_bytes(data)
            artifact_bytes = len(data)
        else:
            path = cycle.path / relative
            artifact_sha = sha256_file(path)
            artifact_bytes = path.stat().st_size
        artifacts.append(
            {
                "path": relative,
                "sha256": artifact_sha,
                "bytes": artifact_bytes,
                "producer_skill": producer,
                "registered_at": stamp,
                "artifact_type": artifact_type,
            }
        )
    next_manifest = dict(manifest)
    next_manifest.update(
        {
            "transaction_id": transaction_id_value,
            "manifest_version": int(manifest.get("manifest_version") or 1) + 1,
            "artifacts": artifacts,
            "updated_at": stamp,
        }
    )
    next_workflow = dict(workflow)
    next_workflow.update({"transaction_id": transaction_id_value, "updated_at": stamp})
    _commit(
        result,
        store,
        cycle,
        next_manifest,
        next_workflow,
        transaction_id_value,
        journal_kind=journal_kind,
        business=business,
        req_identity=req_identity,
        request_id_for_binding=request_id_for_binding,
        force_lock=force_lock,
        lock_reason=lock_reason,
    )
    result["data"]["transaction_id"] = transaction_id_value


def _current_hashes(cycle) -> dict:
    return {
        "requirements_sha256": cycle.text["requirements"].sha256 if "requirements" in cycle.text else None,
        "architecture_sha256": cycle.text["architecture"].sha256 if "architecture" in cycle.text else None,
        "quality_policy_sha256": cycle.text["policy"].sha256 if "policy" in cycle.text else None,
        "learning_map_sha256": cycle.text["map"].sha256 if "map" in cycle.text else None,
    }


def _as_list(value: object) -> list:
    return list(value) if isinstance(value, list) else []


def _require_cycle_mutable(result: dict, cycle, *, allow_final: bool = False) -> None:
    project_root = cycle.path.parents[1] if len(cycle.path.parents) >= 2 else None
    has_project_meta = bool(
        project_root
        and ((project_root / "project.json").is_file() or (project_root / "releases" / "index.json").is_file())
    )
    if has_project_meta:
        frozen = frozen_release_reason(cycle)
        if frozen is not None:
            add_error(result, frozen, file=CYCLE_FILES["workflow"])
    if not allow_final:
        workflow = cycle.json.get("workflow") or {}
        if workflow.get("current_state") in FINAL_STATES:
            add_error(
                result,
                "CROSS_CYCLE_REQUIRES_NEW_REQUEST: a completed or cancelled cycle cannot be modified",
                file=CYCLE_FILES["workflow"],
                field="current_state",
            )


def _require_clean_writes(result: dict, cycle, *, allow_final: bool = False) -> None:
    _require_cycle_mutable(result, cycle, allow_final=allow_final)
    if (cycle.path / ACCEPTANCE_PENDING_FILE).exists():
        add_error(
            result,
            "DEEP_RECOVERY_REQUIRED: run recover-acceptance before writing",
            file=ACCEPTANCE_PENDING_FILE,
        )
    if (cycle.path / PENDING_FILE).exists():
        add_error(result, "PENDING_TRANSACTION_UNRESOLVED: run recover before writing", file=PENDING_FILE)
    if (cycle.path / BINDING_JOURNAL_FILE).exists():
        add_error(
            result,
            "PENDING_TRANSACTION_UNRESOLVED: a binding journal is present; run recover-binding first",
            file=BINDING_JOURNAL_FILE,
        )
    if "workflow" not in cycle.text or "manifest" not in cycle.text:
        return
    workflow = cycle.json.get("workflow") or {}
    manifest = cycle.json.get("manifest") or {}
    if workflow.get("manifest_sha256") != cycle.text["manifest"].sha256:
        add_error(
            result,
            "C13_STATE_MANIFEST_BINDING_STALE: workflow-state.json does not bind the current manifest",
            file=CYCLE_FILES["workflow"],
            field="manifest_sha256",
        )
    if workflow.get("transaction_id") != manifest.get("transaction_id"):
        add_error(
            result,
            "C13_STATE_MANIFEST_BINDING_STALE: workflow and manifest transactions differ",
            file=CYCLE_FILES["workflow"],
            field="transaction_id",
        )


def _binding_journal_for_commit(
    cycle,
    manifest_text: str,
    next_workflow: dict,
    txid: str,
    journal_kind: str,
    business: list[dict] | None = None,
    req_identity: dict[str, Any] | None = None,
    request_id_for_binding: str | None = None,
) -> dict:
    manifest_path = cycle.file("manifest")
    workflow_path = cycle.file("workflow")
    manifest_bytes_base = manifest_path.read_bytes()
    workflow_bytes_base = workflow_path.read_bytes()
    workflow_text = dump_json_text(next_workflow)
    manifest_bytes_next = manifest_text.encode("utf-8")
    workflow_bytes_next = workflow_text.encode("utf-8")
    manifest_sha = sha256_bytes(manifest_bytes_next)
    workflow_sha = sha256_bytes(workflow_bytes_next)
    binding_path = cycle.path / CURRENT_BINDING_FILE
    base_binding_sha = sha256_file(binding_path) if binding_path.is_file() else EMPTY_SHA256
    completed_at = str(next_workflow.get("updated_at") or now_iso())
    binding_document = build_current_binding_document(
        cycle_path=cycle.path,
        transaction_id=txid,
        manifest_bytes=manifest_bytes_next,
        workflow_bytes=workflow_bytes_next,
        kind=journal_kind,
        completed_at=completed_at,
        request_id=request_id_for_binding,
    )
    binding_text = canonical_json_bytes(binding_document).decode("utf-8")
    base = {
        "manifest_sha256": sha256_bytes(manifest_bytes_base),
        "manifest_bytes": len(manifest_bytes_base),
        "workflow_sha256": sha256_bytes(workflow_bytes_base),
        "workflow_bytes": len(workflow_bytes_base),
        "binding_sha256": base_binding_sha,
    }
    target = {
        "manifest_sha256": manifest_sha,
        "manifest_bytes": len(manifest_bytes_next),
        "workflow_sha256": workflow_sha,
        "workflow_bytes": len(workflow_bytes_next),
        "binding_sha256": sha256_bytes(binding_text.encode("utf-8")),
        "manifest_canonical_text": manifest_text,
        "workflow_canonical_text": workflow_text,
        "binding_canonical_text": binding_text,
    }
    if req_identity is None:
        args_text = canonical_json_bytes({"journal_kind": journal_kind, "transaction_id": txid}).decode("utf-8")
        req_identity = {
            "entry": "update-state",
            "subcommand": "commit",
            "args_canonical": args_text,
            "request_sha256": sha256_bytes(args_text.encode("utf-8")),
        }
    return journal_payload(
        transaction_id=txid,
        cycle_name=cycle.json.get("workflow", {}).get("release_cycle_id") or cycle.path.name,
        kind=journal_kind,
        stage="INTENT_WRITTEN",
        created_at=completed_at,
        base=base,
        business=list(business or []),
        target=target,
        request=req_identity,
        root_pending_expected=txid,
    )


def _business_journal_item(cycle, item: dict) -> dict:
    relative = item["path"]
    data = item["data"]
    target_sha = sha256_bytes(data)
    current = cycle.path / relative
    if current.is_file():
        base_bytes = current.read_bytes()
        exists_before = True
        base_sha = sha256_bytes(base_bytes)
        base_size = len(base_bytes)
    else:
        exists_before = False
        base_sha = None
        base_size = None
    return {
        "path": relative,
        "exists_before": exists_before,
        "base_sha256": base_sha,
        "base_bytes": base_size,
        "target_sha256": target_sha,
        "target_bytes": len(data),
        "canonical_text": data.decode("utf-8"),
    }


def _commit(
    result: dict,
    store: SchemaStore,
    cycle,
    next_manifest: dict,
    next_workflow: dict,
    txid: str,
    journal_kind: str = "STATE_TRANSITION",
    business: list[dict] | None = None,
    req_identity: dict[str, Any] | None = None,
    request_id_for_binding: str | None = None,
    force_lock: bool = False,
    lock_reason: str | None = None,
) -> None:
    manifest_path = cycle.file("manifest")
    workflow_path = cycle.file("workflow")
    pending_path = cycle.path / PENDING_FILE
    if pending_path.exists():
        add_error(result, "PENDING_TRANSACTION_UNRESOLVED: run recover before writing", file=PENDING_FILE)
        return
    if (cycle.path / BINDING_JOURNAL_FILE).exists():
        add_error(
            result,
            "PENDING_TRANSACTION_UNRESOLVED: a binding journal is present; run recover-binding first",
            file=BINDING_JOURNAL_FILE,
        )
        return
    expected = {
        "manifest": cycle.text["manifest"].sha256 if "manifest" in cycle.text else None,
        "workflow": cycle.text["workflow"].sha256 if "workflow" in cycle.text else None,
    }
    try:
        with CycleLock(
            cycle.path,
            purpose="commit",
            force=force_lock,
            reason=lock_reason,
            transaction_id=txid,
        ) as lock:
            result["data"]["lock_takeover"] = lock.lock_takeover
            result["data"]["forced"] = lock.forced
            _commit_locked(
                result,
                store,
                cycle,
                next_manifest,
                next_workflow,
                txid,
                journal_kind,
                list(business or []),
                manifest_path,
                workflow_path,
                pending_path,
                expected,
                lock,
                req_identity,
                request_id_for_binding,
            )
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=LOCK_FILE)


def _commit_locked(
    result: dict,
    store: SchemaStore,
    cycle,
    next_manifest: dict,
    next_workflow: dict,
    txid: str,
    journal_kind: str,
    business: list[dict],
    manifest_path: Path,
    workflow_path: Path,
    pending_path: Path,
    expected: dict,
    lock: CycleLock,
    req_identity: dict[str, Any] | None,
    request_id_for_binding: str | None,
) -> None:
    for name, path in (("manifest", manifest_path), ("workflow", workflow_path)):
        if expected[name] is not None and sha256_file(path) != expected[name]:
            add_error(
                result,
                "C13_CONCURRENT_MODIFICATION: %s changed after this entry read it" % CYCLE_FILES[name],
                file=CYCLE_FILES[name],
            )
            return
    manifest_text = dump_json_text(next_manifest)
    next_workflow["manifest_sha256"] = sha256_bytes(manifest_text.encode("utf-8"))
    for name, document in (("manifest", next_manifest), ("workflow-state", next_workflow)):
        for message in store.errors(name, document):
            add_error(result, "SCHEMA: %s" % message, file=name)
    if not result["ok"]:
        return
    journal_items = [_business_journal_item(cycle, item) for item in business]
    for item, recorded in zip(business, journal_items):
        if "reuse_base_sha256" in item and item["reuse_base_sha256"] != recorded["base_sha256"]:
            add_error(result, "STAGE_REUSE_IMPORT_CHANGED_UNDER_LOCK: " + item["path"], file=item["path"])
            return
    try:
        journal = _binding_journal_for_commit(
            cycle,
            manifest_text,
            next_workflow,
            txid,
            journal_kind,
            journal_items,
            req_identity=req_identity,
            request_id_for_binding=request_id_for_binding,
        )
    except DeepContractError as error:
        add_error(result, "%s: %s" % (error.code, error.detail), file=BINDING_JOURNAL_FILE)
        return
    pending = {
        "schema_version": "1.0",
        "transaction_id": txid,
        "previous_state_sha256": sha256_file(workflow_path),
        "previous_manifest_sha256": sha256_file(manifest_path),
        "next_state": next_workflow,
        "next_manifest": next_manifest,
        "artifact_bindings": [
            {"path": artifact["path"], "sha256": artifact["sha256"], "bytes": artifact["bytes"]}
            for artifact in next_manifest.get("artifacts") or []
        ],
        "prepared_at": now_iso(),
    }
    fault = os.environ.get(FAULT_ENV, "")

    # Step ②: write binding intent journal & root pending BEFORE any business write!
    lock.verify()
    write_journal(cycle.path, journal)
    lock.verify()
    atomic_write_json(pending_path, pending)
    if fault == "after-intent":
        raise InterruptedTransaction("FAULT_INJECTED: interrupted after intent written (B1a)")

    # Step ③: write business artifacts sequentially
    for index, item in enumerate(business, start=1):
        lock.verify()
        destination = cycle.path / item["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(destination, item["data"])
        if fault == "after-business-%d" % index:
            raise InterruptedTransaction("FAULT_INJECTED: interrupted after business file %d (B1b)" % index)
    if fault == "after-last-business":
        raise InterruptedTransaction("FAULT_INJECTED: interrupted after last business before stage update (B1c)")

    # Step ④: advance stage BUSINESS_WRITTEN
    lock.verify()
    journal = persist_stage(cycle.path, journal, "BUSINESS_WRITTEN")

    # Step ⑤: replace manifest
    lock.verify()
    atomic_write_text(manifest_path, manifest_text)
    if fault == "after-manifest":
        raise InterruptedTransaction(
            "FAULT_INJECTED: the manifest was replaced and the pending record is retained for recovery"
        )
    lock.verify()
    journal = persist_stage(cycle.path, journal, "MANIFEST_REPLACED")

    # Step ⑥: replace workflow
    lock.verify()
    atomic_write_json(workflow_path, next_workflow)
    if fault == "after-workflow":
        raise InterruptedTransaction("FAULT_INJECTED: interrupted after workflow (B3b)")
    lock.verify()
    journal = persist_stage(cycle.path, journal, "WORKFLOW_REPLACED")

    # Step ⑦: replace current-binding.json
    if fault == "after-global-files":
        add_error(
            result,
            "DEEP_CURRENT_BINDING_FAILED: injected failure refreshing current-binding.json; binding journal retained",
            file=CURRENT_BINDING_FILE,
        )
        return
    lock.verify()
    atomic_write_text(cycle.path / CURRENT_BINDING_FILE, journal["target"]["binding_canonical_text"])
    if fault == "after-binding":
        raise InterruptedTransaction("FAULT_INJECTED: interrupted after current-binding (B4b)")

    # Step ⑧: pre-cleanup on-disk chain verification + atomic GLOBAL_FILES_WRITTEN stage
    chain_ok, chain_detail = _verify_binding_chain_on_disk(cycle.path, journal)
    if not chain_ok:
        add_error(result, "DEEP_CURRENT_BINDING_FAILED: %s" % chain_detail, file=CURRENT_BINDING_FILE)
        return
    lock.verify()
    try:
        _atomic_stage_persist(cycle.path / BINDING_JOURNAL_FILE, journal, fault=fault)
    except OSError as exc:
        add_error(result, "DEEP_RECOVERY_REJECTED: STAGE_PERSIST_FAILED: %s" % exc, file=BINDING_JOURNAL_FILE)
        return

    # Step ⑨ & ⑩: delete root pending FIRST, then delete binding journal
    lock.verify()
    pending_path.unlink(missing_ok=True)
    if fault in ("after-root-pending-deleted", "between-deletes"):
        raise InterruptedTransaction("FAULT_INJECTED: interrupted between deleting root pending and journal (B6)")
    lock.verify()
    remove_journal(cycle.path)


def _parse_gates(values: list[str], result: dict) -> dict:
    gates = {}
    for value in values:
        name, separator, outcome = value.partition("=")
        if not separator or not name or not outcome:
            add_error(result, "BAD_GATE_ARGUMENT: %s" % value, field="--gate")
            continue
        gates[name.strip()] = outcome.strip().upper()
    return gates


def _guard_satisfied(guard: str, gate_results: dict) -> bool:
    expected_key = guard_gate_key(guard)
    return gate_results.get(guard) == "PASS" or gate_results.get(expected_key) == "PASS"


def _gate_runners(cycle, store: SchemaStore, transitions: Transitions, guard: str | None = None) -> dict:
    def run_g4(probe: dict) -> None:
        if guard == "G4_PASS_NO_DEGRADATION":
            gate_g4(probe, cycle, store=store, allow_degradation=False, require_no_degradation=True)
        elif guard == "G4_PASS_AND_EXPLICIT_RELEASE_DEGRADATION_CONFIRMATION":
            gate_g4(probe, cycle, store=store, allow_degradation=True, require_degradation_confirmation=True)
        else:
            gate_g4(probe, cycle, store=store)

    return {
        "G1": lambda probe: gate_g1(probe, cycle, store=store),
        "G2-R1": lambda probe: gate_g2_r1(probe, cycle, store=store),
        "G2-R2": lambda probe: gate_g2_r2(probe, cycle, store=store, transitions=transitions),
        "G2": lambda probe: gate_g2(probe, cycle, store=store, transitions=transitions),
        "G3": lambda probe: gate_g3(probe, cycle, store=store),
        "G4": run_g4,
    }


def _run_gate(result: dict, cycle, store, transitions, guard: str, gate_results: dict) -> bool | None:
    gate_id = guard_gate_key(guard)
    runner = _gate_runners(cycle, store, transitions, guard=guard).get(gate_id)
    if runner is None:
        return None
    probe = new_result("GATE_PROBE")
    runner(probe)
    if gate_id in ("G3", "G4") and "review" in probe["data"]:
        result["data"]["review"] = probe["data"]["review"]
    passed = probe["ok"] and not probe["errors"]
    gate_results[gate_id] = "PASS" if passed else "FAIL"
    if not passed:
        for item in probe["errors"]:
            result["errors"].append(item)
        result["ok"] = False
    for message in probe["warnings"]:
        if message not in result["warnings"]:
            result["warnings"].append(message)
    return passed


def _evaluate_guard_gate(result: dict, cycle, store, transitions, guard: str, gate_results: dict) -> None:
    if _run_gate(result, cycle, store, transitions, guard, gate_results) is False:
        add_error(
            result,
            "GUARD_GATE_FAILED: %s" % guard_gate_key(guard),
            file=CYCLE_FILES["workflow"],
            field="state_history",
        )


if __name__ == "__main__":
    raise SystemExit(main())
