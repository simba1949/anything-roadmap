#!/usr/bin/env python3
"""Validate machine contracts: strict JSON, schemas, path rules, state domains.

Read-only.  Never edits a release cycle or the construction state.
Exit codes: 0 all checks passed, 1 check failed, 2 bad input/arguments,
3 missing environment dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import CYCLE_FILES, SCHEMA_FOR, load_cycle  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    CONTRACT_PATH,
    RoadmapError,
    SchemaStore,
    add_error,
    add_warning,
    bind_input,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    read_json_strict,
)

CYCLE_DOCUMENTS = (
    "requirements",
    "policy",
    "evidence",
    "claims",
    "gaps",
    "architecture",
    "scope",
    "manifest",
    "workflow",
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="validate every machine file in a release cycle")
    validate.add_argument("--cycle", required=True, type=Path)
    validate.add_argument("--output", type=Path)

    single = commands.add_parser("file", help="validate one JSON file against one schema")
    single.add_argument("--path", required=True, type=Path)
    single.add_argument("--schema", required=True)
    single.add_argument("--output", type=Path)

    schemas = commands.add_parser("schemas", help="meta-validate the local schema registry")
    schemas.add_argument("--output", type=Path)

    construction = commands.add_parser("development-state", help="validate the construction state file")
    construction.add_argument("--path", required=True, type=Path)
    construction.add_argument("--output", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "validate":
            return validate_cycle(args)
        if args.command == "file":
            return validate_file(args)
        if args.command == "schemas":
            return validate_schemas(args)
        return validate_development_state(args)
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def validate_cycle(args: argparse.Namespace) -> int:
    result = new_result("CONTRACT_VALID")
    store = SchemaStore()
    cycle = load_cycle(args.cycle)
    bind_input(result, "workflow-transitions", CONTRACT_PATH)
    for name in CYCLE_DOCUMENTS:
        if name in cycle.missing:
            add_warning(result, "optional machine file is absent: %s" % cycle.missing[name])
            continue
        value = cycle.json[name]
        schema_name = SCHEMA_FOR.get(name)
        if schema_name is None:
            continue
        bind_input(result, name, cycle.file(name))
        for message in store.errors(schema_name, value):
            add_error(result, "SCHEMA: %s" % message, file=cycle.label(name))
    map_path = cycle.file("map")
    if map_path.is_file():
        from roadmap_document import parse_learning_map

        document = parse_learning_map(map_path)
        for error in document.errors:
            add_error(result, error["condition"], file=CYCLE_FILES["map"], field=error.get("field"), node_id=error.get("node_id"), claim_id=error.get("claim_id"))
    else:
        add_warning(result, "learning-map.md is absent")
    check_contract_files(result)
    check_state_domains(result)
    _check_cross_file_contracts(result, cycle, store)
    result["data"]["cycle"] = cycle.path.as_posix()
    result["data"]["checked_documents"] = [name for name in CYCLE_DOCUMENTS if name not in cycle.missing]
    return finish(result, output=args.output, code=None if result["ok"] else "CONTRACT_INVALID")


def _check_cross_file_contracts(result: dict, cycle, store: SchemaStore) -> None:
    if not cycle.json:
        return
    from roadmap_checks import (
        check_architecture,
        check_claims,
        check_deep_cycle_consistency,
        check_execution_mode,
        check_manifest,
        check_map,
        check_policy,
        check_requirements,
        check_scope,
        check_workflow,
    )
    from roadmap_runtime import Transitions

    check_requirements(result, cycle)
    check_policy(result, cycle)
    check_execution_mode(result, cycle)
    check_scope(result, cycle)
    check_architecture(result, cycle)
    check_claims(result, cycle)
    check_map(result, cycle, store=store)
    check_manifest(result, cycle)
    check_workflow(result, cycle, Transitions())
    check_deep_cycle_consistency(result, cycle, store)


def validate_file(args: argparse.Namespace) -> int:
    result = new_result("CONTRACT_VALID")
    store = SchemaStore()
    if args.schema not in store.schemas:
        raise RoadmapError("unknown schema %r; known: %s" % (args.schema, ", ".join(sorted(store.schemas))))
    value, document = read_json_strict(args.path)
    bind_input(result, "file", document.path)
    for message in store.errors(args.schema, value):
        add_error(result, "SCHEMA: %s" % message, file=args.path.name)
    result["data"]["schema"] = args.schema
    return finish(result, output=args.output, code=None if result["ok"] else "CONTRACT_INVALID")


def validate_schemas(args: argparse.Namespace) -> int:
    result = new_result("SCHEMAS_VALID")
    store = SchemaStore()
    for name, schema in sorted(store.schemas.items()):
        try:
            store._Draft202012Validator.check_schema(schema)  # noqa: SLF001 - intentional meta check
        except Exception as error:  # noqa: BLE001 - report any meta-schema failure
            add_error(result, "META_SCHEMA_INVALID: %s" % error, file="shared/schemas/%s.schema.json" % name)
    check_transition_contract(result)
    result["data"]["schemas"] = sorted(store.schemas)
    return finish(result, output=args.output, code=None if result["ok"] else "SCHEMAS_INVALID")


def validate_development_state(args: argparse.Namespace) -> int:
    result = new_result("DEVELOPMENT_STATE_VALID")
    store = SchemaStore()
    value, document = read_json_strict(args.path)
    bind_input(result, "development-state", document.path)
    for message in store.errors("development-state", value):
        add_error(result, "SCHEMA: %s" % message, file=args.path.name)
    forbidden = ("current_state", "previous_state", "resume_state", "blocked_from_state", "last_transition", "state_history")
    for key in forbidden:
        if key in value:
            add_error(result, "STATE_DOMAIN_LEAK: %s" % key, file=args.path.name, field=key)
    return finish(result, output=args.output, code=None if result["ok"] else "DEVELOPMENT_STATE_INVALID")


def check_contract_files(result: dict) -> None:
    check_transition_contract(result)


def check_transition_contract(result: dict) -> None:
    raw, _ = read_json_strict(CONTRACT_PATH)
    store = SchemaStore()
    states = list(raw.get("states") or [])
    enum = store.schemas["common"]["$defs"]["runtime_state"]["enum"]
    if set(states) != set(enum):
        add_error(result, "STATE_ENUM_SYNC_FAILED", file=str(CONTRACT_PATH))
    for source, targets in (raw.get("cycle_transitions") or {}).items():
        if source not in states:
            add_error(result, "TRANSITION_UNKNOWN_SOURCE: %s" % source, file=str(CONTRACT_PATH))
        for target in targets:
            if target not in states:
                add_error(result, "TRANSITION_UNKNOWN_TARGET: %s -> %s" % (source, target), file=str(CONTRACT_PATH))
    cross_cycle = raw.get("cross_cycle_transitions") or []
    for entry in cross_cycle:
        if not isinstance(entry, dict):
            add_error(result, "CROSS_CYCLE_MALFORMED: %s" % (entry,), file=str(CONTRACT_PATH))
            continue
        source = entry.get("from_state")
        target = entry.get("new_request_state")
        if source not in states:
            add_error(result, "CROSS_CYCLE_UNKNOWN_SOURCE: %s" % source, file=str(CONTRACT_PATH))
        if target not in states:
            add_error(result, "CROSS_CYCLE_UNKNOWN_TARGET: %s" % target, file=str(CONTRACT_PATH))
        if entry.get("old_cycle_mutable") is not False:
            add_error(result, "CROSS_CYCLE_OLD_MUTABLE: %s" % source, file=str(CONTRACT_PATH))
    for entry in raw.get("proposed_additions") or []:
        if not isinstance(entry, dict):
            add_error(result, "PROPOSED_EDGE_MALFORMED", file=str(CONTRACT_PATH))
            continue
        if entry.get("from_state") not in states or entry.get("to_state") not in states:
            add_error(
                result,
                "PROPOSED_EDGE_UNKNOWN_STATE: %s -> %s" % (entry.get("from_state"), entry.get("to_state")),
                file=str(CONTRACT_PATH),
            )
        if entry.get("from_state") in ("COMPLETED", "COMPLETED_WITH_DEGRADATION", "CANCELLED"):
            add_error(result, "PROPOSED_EDGE_FROM_TERMINAL", file=str(CONTRACT_PATH))
    terminal = ("COMPLETED", "COMPLETED_WITH_DEGRADATION", "CANCELLED")
    for state in terminal:
        if raw.get("cycle_transitions", {}).get(state):
            add_error(result, "TERMINAL_STATE_MUTABLE: %s" % state, file=str(CONTRACT_PATH))
    result["data"]["contract"] = {
        "states": len(states),
        "edges": sum(len(value) for value in (raw.get("cycle_transitions") or {}).values()),
        "cross_cycle_edges": len(cross_cycle),
        "proposed_edges": len(raw.get("proposed_additions") or []),
    }


def workspace_root() -> Path:
    """Return the development workspace root that holds ``docs/DEVELOPMENT-STATE.json``.

    The installed skill is self-contained, so the workspace is discovered from the
    current working directory instead of the skill location.
    """
    current = Path.cwd()
    for candidate in (current, *current.parents):
        if (candidate / "docs" / "DEVELOPMENT-STATE.json").is_file():
            return candidate
    return current


def check_state_domains(result: dict) -> None:
    """Machine files must not carry fields from the other state domain."""
    runtime_fields = ("current_state", "previous_state", "resume_state", "state_history", "last_transition")
    construction_fields = ("checkpoint_a", "checkpoint_b", "development_phase")
    workspace = workspace_root()
    development = workspace / "docs" / "DEVELOPMENT-STATE.json"
    if development.is_file():
        value, _ = read_json_strict(development)
        for key in runtime_fields:
            if key in value:
                add_error(result, "STATE_DOMAIN_LEAK: development-state.%s" % key, file="docs/DEVELOPMENT-STATE.json")
    for path in (workspace / "docs" / "audits").glob("*.json"):
        try:
            value, _ = read_json_strict(path)
        except Exception:  # noqa: BLE001 - audit snapshots are not all self-describing
            continue
        if isinstance(value, dict) and "workflow-state" in value and isinstance(value["workflow-state"], dict):
            for key in construction_fields:
                if key in value["workflow-state"]:
                    add_error(result, "STATE_DOMAIN_LEAK: audit workflow-state.%s" % key, file=path.name)


if __name__ == "__main__":
    raise SystemExit(main())
