#!/usr/bin/env python3
"""Validate the approved learning architecture: nodes, parent axes, DAG, scope.

Read-only.  Checks C02 (node scope references) and C04 (graph shape).
Exit codes: 0 passed, 1 check failed, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import (  # noqa: E402
    _dfs_order,
    check_architecture,
    check_scope,
    document,
    load_cycle,
    records,
    require_file,
    validate_schemas,
)
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    SchemaStore,
    bind_input,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
)
from roadmap_runtime import add_cycle_arguments, cycle_argument  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cycle_arguments(parser)
    parser.add_argument("--output", type=Path, help="write the script_result JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = new_result("ARCHITECTURE_VALID")
        store = SchemaStore()
        cycle = load_cycle(cycle_argument(args))
        require_file(result, cycle, "requirements", "policy", "architecture", "scope")
        for name in ("requirements", "policy", "architecture", "scope"):
            if name in cycle.text:
                bind_input(result, name, cycle.file(name))
        validate_schemas(result, cycle, store, "requirements", "policy", "architecture", "scope")
        check_scope(result, cycle)
        check_architecture(result, cycle)
        architecture = document(cycle, "architecture")
        nodes = records(cycle, "architecture", "nodes")
        result["data"].update(
            {
                "architecture_id": architecture.get("architecture_id"),
                "architecture_version": architecture.get("architecture_version"),
                "node_count": len(nodes),
                "module_count": sum(1 for node in nodes if node.get("type") == "module"),
                "topic_count": sum(1 for node in nodes if node.get("type") == "topic"),
                "knowledge_point_count": sum(1 for node in nodes if node.get("type") == "knowledge_point"),
                "prerequisite_edges": sum(len(node.get("prerequisites") or []) for node in nodes),
                "module_order": [str(node.get("id")) for node in nodes if node.get("parent_id") is None],
                "learning_path_order": _dfs_order(nodes),
                "scope_count": len(records(cycle, "requirements", "included_scope")),
                "disposition_count": len(records(cycle, "scope", "dispositions")),
            }
        )
        return finish(result, output=args.output, code=None if result["ok"] else "ARCHITECTURE_INVALID")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


if __name__ == "__main__":
    raise SystemExit(main())
