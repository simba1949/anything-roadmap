#!/usr/bin/env python3
"""Validate Claim/Evidence consistency (C06 claims, C08 support, C09 mode).

Reports the non-core sampling plan as data; executing that sample is a
Verifier responsibility and has no machine field in the P2 contracts.
Read-only.  Exit codes: 0 passed, 1 check failed, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import (  # noqa: E402
    check_claims,
    check_execution_mode,
    load_cycle,
    records,
    require_file,
    sampling_plan,
    validate_schemas,
)
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    SchemaStore,
    add_warning,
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
        result = new_result("CLAIMS_VALID")
        store = SchemaStore()
        cycle = load_cycle(cycle_argument(args))
        require_file(result, cycle, "requirements", "policy", "architecture", "claims", "evidence", "gaps")
        for name in ("requirements", "policy", "architecture", "claims", "evidence", "gaps"):
            if name in cycle.text:
                bind_input(result, name, cycle.file(name))
        validate_schemas(result, cycle, store, "requirements", "policy", "evidence", "claims", "gaps")
        check_execution_mode(result, cycle)
        plan = check_claims(result, cycle)
        claims = records(cycle, "claims", "claims")
        evidence = records(cycle, "evidence", "evidence")
        verified = [claim for claim in claims if claim.get("verification_status") == "VERIFIED"]
        result["data"].update(
            {
                "claim_count": len(claims),
                "core_claim_count": plan["core_claim_count"],
                "verified_claim_count": len(verified),
                "evidence_count": len(evidence),
                "verified_evidence_count": sum(1 for item in evidence if item.get("verification_status") == "VERIFIED"),
                "sampling_plan": plan,
            }
        )
        if plan["non_core_claim_count"]:
            add_warning(
                result,
                "non-core sampling target is %d of %d claims; record the executed sample in the Verifier report"
                % (plan["required_sample"], plan["non_core_claim_count"]),
            )
        add_warning(result, "machine checks cannot prove semantic support; they prove declared, re-checked source binding")
        return finish(result, output=args.output, code=None if result["ok"] else "CLAIMS_INVALID")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


if __name__ == "__main__":
    raise SystemExit(main())
