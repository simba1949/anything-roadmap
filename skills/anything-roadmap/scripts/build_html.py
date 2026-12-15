#!/usr/bin/env python3
"""Build the learner-facing page at <release-version-root>/<case name>系统化学习图谱.html.

The page is the formal deliverable of the release version: it sits at the root of
the version directory that also holds ``06-web/`` for build metadata.  The
confirmed case name comes from the frozen requirements title.  Revalidates G3
first and refuses stale reviews, missing reports or an unapproved map.  The page
is a derived artifact: this entry never advances the shared workflow state and
never rewrites learning-map.md.  Only the metadata sidecar (inside the cycle)
records the binding hashes.  A raw copy is created at ``06-web/learning-map.html``
when absent and preserved byte-for-byte otherwise; earlier-layout pages are never
deleted, and ``--html-out``/``--sidecar-out`` cannot redirect the formal delivery.
Exit codes: 0 built, 1 refused, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import (  # noqa: E402
    deliverable_html_name,
    deliverable_html_path,
    frozen_release_reason,
    gate_g3,
    load_cycle,
    release_root,
    sidecar_html_path,
)
from roadmap_document import parse_learning_map  # noqa: E402
from roadmap_html import render_html  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    SchemaStore,
    add_cycle_arguments,
    add_error,
    add_warning,
    atomic_write_bytes,
    atomic_write_text,
    bind_input,
    cycle_argument,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    now_iso,
    sha256_bytes,
)

GENERATOR = "anything-roadmap/web-builder 2.3"
RAW_HTML_RELATIVE = "06-web/learning-map.html"
SIDECAR_RELATIVE = "06-web/learning-map.metadata.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cycle_arguments(parser)
    parser.add_argument("--request-id", help="accepted review request id used for the build")
    parser.add_argument("--html-out", type=Path, help="only the formal release page path is accepted")
    parser.add_argument("--sidecar-out", type=Path, help="only the cycle sidecar path is accepted")
    parser.add_argument(
        "--fixture-demo",
        action="store_true",
        help="build a demonstration page for an OFFLINE_FIXTURE cycle whose review can never pass (never releasable)",
    )
    parser.add_argument("--output", type=Path, help="write the script_result JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = new_result("HTML_BUILT")
        store = SchemaStore()
        cycle = load_cycle(cycle_argument(args))
        frozen_reason = frozen_release_reason(cycle)
        if frozen_reason is not None:
            add_error(
                result,
                "BUILD_HTML_CYCLE_FROZEN: %s; rebuilding would rewrite frozen evidence" % frozen_reason,
                file="06-web/learning-map.metadata.json",
            )
            return finish(result, output=args.output, code="BUILD_REFUSED")
        gate_g3(result, cycle, store=store, request_id=args.request_id)
        demo = bool(args.fixture_demo)
        if demo:
            _apply_fixture_demo(result, cycle)
        document = parse_learning_map(cycle.file("map")) if "map" not in cycle.missing else None
        if document is None:
            add_error(result, "BUILD_MAP_MISSING", file="04-learning-map/learning-map.md")
        else:
            for error in document.errors:
                add_error(result, error["condition"], file="04-learning-map/learning-map.md", node_id=error.get("node_id"), claim_id=error.get("claim_id"))
        if not result["ok"]:
            return finish(result, output=args.output, code="BUILD_REFUSED")
        assert document is not None
        review = result["data"].get("review") or {}
        report = review.get("report") or {}
        request = review.get("request") or {}
        built_at = now_iso()
        page = render_html(
            document,
            cycle.json.get("requirements") or {},
            cycle.json.get("policy") or {},
            report,
            built_at=built_at,
            evidence=cycle.json.get("evidence"),
            claims_registry=cycle.json.get("claims"),
            gaps=cycle.json.get("gaps"),
            scope_disposition=cycle.json.get("scope"),
        )
        page_bytes = page.encode("utf-8")
        version_root = release_root(cycle)
        formal_path = deliverable_html_path(cycle)
        html_path = formal_path
        sidecar_path = cycle.path / SIDECAR_RELATIVE
        if args.html_out is not None:
            candidate = args.html_out.resolve()
            project_root = version_root.parents[1]
            if candidate == formal_path.resolve():
                html_path = formal_path
            elif candidate.is_relative_to(project_root.resolve()):
                add_error(
                    result,
                    "BUILD_HTML_OUT_SIDE_CHANNEL: --html-out must be the formal release page %s"
                    % sidecar_html_path(cycle, formal_path),
                    file=deliverable_html_name(cycle),
                )
            else:
                add_error(
                    result,
                    "BUILD_HTML_OUTSIDE_RELEASE_ROOT: %s"
                    % sidecar_html_path(cycle, candidate),
                    file=deliverable_html_name(cycle),
                )
        if args.sidecar_out is not None:
            candidate = args.sidecar_out.resolve()
            if candidate != sidecar_path.resolve():
                add_error(
                    result,
                    "BUILD_SIDECAR_OUT_SIDE_CHANNEL: --sidecar-out must be %s" % SIDECAR_RELATIVE,
                    file=SIDECAR_RELATIVE,
                )
        if not result["ok"]:
            return finish(result, output=args.output, code="BUILD_REFUSED")
        if not html_path.resolve().is_relative_to(version_root.resolve()):
            add_error(
                result,
                "BUILD_HTML_OUTSIDE_RELEASE_ROOT: %s" % sidecar_html_path(cycle, html_path),
                file=deliverable_html_name(cycle),
            )
            return finish(result, output=args.output, code="BUILD_REFUSED")
        html_path.parent.mkdir(parents=True, exist_ok=True)
        sidecar_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path = version_root / RAW_HTML_RELATIVE
        raw_written = False
        legacy_project_page = cycle.path.parents[1] / "learning-map.html"
        if raw_path.is_file():
            add_warning(
                result,
                "RAW_HTML_PRESERVED: %s already exists and is kept byte-for-byte" % RAW_HTML_RELATIVE,
            )
            raw_bytes = raw_path.read_bytes()
            if raw_bytes != page_bytes:
                add_warning(
                    result,
                    "RAW_HTML_DIFFERS_FROM_FORMAL: %s is the earlier raw page; the formal page records the current build"
                    % RAW_HTML_RELATIVE,
                )
        else:
            raw_path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_bytes(raw_path, page_bytes)
            raw_written = True
        if legacy_project_page.is_file():
            add_warning(
                result,
                "LEGACY_HTML_PRESERVED: %s uses an earlier layout and is kept as frozen evidence"
                % sidecar_html_path(cycle, legacy_project_page),
            )
        atomic_write_bytes(html_path, page_bytes)
        sidecar = {
            "schema_version": "1.0",
            "release_cycle_id": (cycle.json.get("workflow") or {}).get("release_cycle_id"),
            "requirements_sha256": _sha(cycle, "requirements"),
            "architecture_sha256": _sha(cycle, "architecture"),
            "learning_map_sha256": _sha(cycle, "map"),
            "html_sha256": sha256_bytes(page_bytes),
            "html_bytes": len(page_bytes),
            "html_path": sidecar_html_path(cycle, html_path),
            "html_location": "release-root",
            "raw_html_path": sidecar_html_path(cycle, raw_path),
            "raw_html_sha256": sha256_bytes(raw_path.read_bytes()),
            "raw_html_bytes": len(raw_path.read_bytes()),
            "raw_html_written": raw_written,
            "review_status": "FIXTURE_DEMO" if demo else "G3_PASS",
            "review_request_id": review.get("request_id") or request.get("request_id"),
            "review_report_id": report.get("review_id"),
            "node_count": len(document.nodes),
            "claim_count": len(document.claims),
            "generator": GENERATOR,
            "built_at": built_at,
        }
        import json as _json

        atomic_write_text(sidecar_path, _json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n")
        bind_input(result, "learning-map", cycle.file("map"))
        bind_input(result, "html", html_path)
        result["data"].update(
            {
                "html": html_path.as_posix(),
                "html_sha256": sidecar["html_sha256"],
                "html_bytes": sidecar["html_bytes"],
                "sidecar": sidecar_path.as_posix(),
                "node_count": sidecar["node_count"],
                "claim_count": sidecar["claim_count"],
                "review_request_id": sidecar["review_request_id"],
            }
        )
        return finish(result, output=args.output)
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def _sha(cycle, name: str) -> str | None:
    document = cycle.text.get(name)
    return document.sha256 if document else None


def _apply_fixture_demo(result: dict, cycle) -> None:
    """Allow a demonstration build when the review cannot pass by contract.

    C09 forbids an OFFLINE_FIXTURE review from carrying a PASS verdict, so a
    fixture cycle can never satisfy G3.  This mode keeps every machine check and
    only downgrades the review-verdict errors to warnings; the sidecar records
    review_status FIXTURE_DEMO, which gate_g4 always rejects.
    """
    requirements = cycle.json.get("requirements") or {}
    if requirements.get("execution_mode") != "OFFLINE_FIXTURE":
        add_error(result, "FIXTURE_DEMO_REQUIRES_OFFLINE_FIXTURE", file="00-requirements/requirements.json")
        return
    review_errors = [item for item in result["errors"] if str(item["condition"]).startswith("G3_REVIEW")]
    others = [item for item in result["errors"] if not str(item["condition"]).startswith("G3_REVIEW")]
    result["errors"] = others
    result["ok"] = not others
    for item in review_errors:
        add_warning(result, "fixture demo build accepted review gap: %s" % item["condition"])
    add_warning(
        result,
        "FIXTURE_DEMO_BUILD: the sidecar records review_status FIXTURE_DEMO; gate G4 rejects this page and it can never be released",
    )


if __name__ == "__main__":
    raise SystemExit(main())
