#!/usr/bin/env python3
"""Validate learning-map.md against the approved architecture and Claim registry.

Checks C05 (projection equals architecture), C06 (Claim membership/text) and
the approved Markdown syntax (front matter, roadmap-node blocks, Claim blocks).
Read-only.  Exit codes: 0 passed, 1 check failed, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import check_map, load_cycle, require_file, validate_schemas  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    SchemaStore,
    atomic_write_json,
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
    parser.add_argument(
        "--projection-out",
        type=Path,
        help="optionally write the derived projection JSON (never the source of truth)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = new_result("MAP_VALID")
        store = SchemaStore()
        cycle = load_cycle(cycle_argument(args))
        require_file(result, cycle, "requirements", "policy", "architecture", "claims", "map")
        for name in ("requirements", "policy", "architecture", "claims", "map"):
            if name in cycle.text:
                bind_input(result, name, cycle.file(name))
        validate_schemas(result, cycle, store, "requirements", "policy", "architecture", "claims")
        projection = check_map(result, cycle, store=store)
        if projection is not None:
            result["data"].update(
                {
                    "map_id": projection.get("front_matter", {}).get("map_id"),
                    "map_version": projection.get("front_matter", {}).get("map_version"),
                    "node_count": len(projection.get("nodes") or []),
                    "claim_count": len(projection.get("claim_blocks") or []),
                    "map_sha256": projection.get("source_binding", {}).get("sha256"),
                }
            )
            if args.projection_out:
                atomic_write_json(args.projection_out, projection)
                result["data"]["projection_written"] = args.projection_out.as_posix()
        else:
            result["data"]["node_count"] = 0
        return finish(result, output=args.output, code=None if result["ok"] else "MAP_INVALID")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


if __name__ == "__main__":
    raise SystemExit(main())
