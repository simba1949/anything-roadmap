#!/usr/bin/env python3
"""Prove the page can restore learning-map.md byte for byte.

Compares the embedded payload with the Markdown source: size, SHA-256, BOM,
newline style and trailing newline.  The export path never re-serialises text.
Exit codes: 0 verified, 1 failed, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import (  # noqa: E402
    DEFAULT_EXPORT_REPORT,
    load_cycle,
    resolve_html_path,
    sidecar_html_path,
    verification_report_path,
)
from roadmap_document import parse_learning_map_text  # noqa: E402
from roadmap_html import derived_downloads, extract_payload  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    InputError,
    RoadmapError,
    add_cycle_arguments,
    add_error,
    add_warning,
    atomic_write_json,
    bind_input,
    cycle_argument,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    now_iso,
    read_text_file,
    sha256_bytes,
    sha256_file,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_cycle_arguments(parser)
    parser.add_argument("--html", type=Path, help="only the resolved formal page is accepted (historical layouts stay readable)")
    parser.add_argument("--report", type=Path, help="report path (defaults to 07-validation/export-verification.json)")
    parser.add_argument("--output", type=Path, help="write the script_result JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = new_result("EXPORT_VERIFIED")
        cycle = load_cycle(cycle_argument(args))
        resolved_html, _ = resolve_html_path(cycle)
        html_path = resolved_html
        html_label = sidecar_html_path(cycle, html_path)
        if args.html is not None and args.html.resolve() != resolved_html.resolve():
            add_error(
                result,
                "EXPORT_HTML_NOT_FORMAL: --html must be the resolved formal page %s" % html_label,
                file=html_label,
            )
            return finish(result, output=args.output, code="EXPORT_FAILED")
        source_path = cycle.file("map")
        report_path, external_report, report_problem = verification_report_path(
            cycle, DEFAULT_EXPORT_REPORT, args.report
        )
        if report_problem is not None:
            add_error(result, report_problem, file=html_label)
            return finish(result, output=args.output, code="EXPORT_FAILED")
        assert report_path is not None
        if external_report:
            add_warning(
                result,
                "REPORT_OUTSIDE_FROZEN_RELEASE: the frozen release is read-only; the verification report goes to %s"
                % report_path.as_posix(),
            )
        report: dict[str, Any] = {
            "schema_version": "1.0",
            "checked_at": now_iso(),
            "html": html_label,
            "source": "04-learning-map/learning-map.md",
            "encoding": "base64",
            "errors": [],
        }
        bind_input(result, "html", html_path) if html_path.is_file() else None
        if not html_path.is_file():
            add_error(result, "EXPORT_HTML_MISSING: %s" % html_label, file=html_label)
        if not source_path.is_file():
            add_error(result, "EXPORT_SOURCE_MISSING", file="04-learning-map/learning-map.md")
        if result["ok"]:
            report["html_sha256"] = sha256_file(html_path)
            source = read_text_file(source_path)
            page = html_path.read_text(encoding="utf-8")
            try:
                payload = extract_payload(page)
            except (ValueError, InputError) as error:
                add_error(result, "EXPORT_PAYLOAD_INVALID: %s" % error, file=html_label)
                payload = None
            if payload is not None:
                exported = payload["bytes_data"]
                report.update(
                    {
                        "source_sha256": source.sha256,
                        "exported_sha256": sha256_bytes(exported),
                        "source_bytes": source.size,
                        "exported_bytes": len(exported),
                        "declared_bytes": payload.get("bytes"),
                        "declared_sha256": payload.get("sha256"),
                        "source_bom": source.bom,
                        "exported_bom": exported.startswith(b"\xef\xbb\xbf"),
                        "encoding_check": "EXACT_BYTES",
                    }
                )
                restored = _describe(exported)
                report["newline"] = restored["newline"]
                report["trailing_newline"] = restored["trailing_newline"]
                if source.size != len(exported):
                    add_error(
                        result,
                        "EXPORT_SIZE_DIFFERS: %d != %d" % (source.size, len(exported)),
                        file=html_label,
                    )
                if source.sha256 != report["exported_sha256"]:
                    add_error(result, "EXPORT_SHA_DIFFERS", file=html_label)
                if payload.get("sha256") != source.sha256:
                    add_error(result, "EXPORT_DECLARED_HASH_DIFFERS", file=html_label)
                if payload.get("bytes") != source.size:
                    add_error(result, "EXPORT_DECLARED_SIZE_DIFFERS", file=html_label)
                if bool(source.bom) != report["exported_bom"]:
                    add_error(result, "EXPORT_BOM_DIFFERS", file=html_label)
                if restored["newline"] != source.newline:
                    add_error(result, "EXPORT_NEWLINE_DIFFERS", file=html_label)
                if restored["trailing_newline"] != source.trailing_newline:
                    add_error(result, "EXPORT_TRAILING_NEWLINE_DIFFERS", file=html_label)
                requirements = cycle.json.get("requirements") or {}
                export_options = requirements.get("web_exports") or {}
                if "downloads" in payload or export_options.get("masterpath") or export_options.get("knowledge_base"):
                    document = parse_learning_map_text(source)
                    title = str((document.front_matter or {}).get("title") or requirements.get("title") or "Learning Map")
                    try:
                        expected = derived_downloads(document, requirements, title)
                    except RoadmapError as error:
                        add_error(result, str(error), file=html_label)
                    else:
                        matches = payload.get("downloads") == expected
                        report["derived_exports"] = {
                            "ok": matches,
                            "files": [file["filename"] for group in expected.values() for file in group],
                        }
                        if not matches:
                            add_error(result, "EXPORT_DERIVED_PROJECTION_DIFFERS", file=html_label)
        report["ok"] = result["ok"]
        report["errors"] = [entry["condition"] for entry in result["errors"]]
        report_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(report_path, report)
        result["data"].update(
            {
                "html_sha256": report.get("html_sha256"),
                "source_sha256": report.get("source_sha256"),
                "exported_sha256": report.get("exported_sha256"),
                "source_bytes": report.get("source_bytes"),
                "report": report_path.as_posix(),
            }
        )
        return finish(result, output=args.output, code=None if result["ok"] else "EXPORT_FAILED")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def _describe(data: bytes) -> dict:
    head = data[:3]
    body = data[3:] if head == b"\xef\xbb\xbf" else data
    if b"\r\n" in body:
        newline = "\r\n"
    elif b"\r" in body:
        newline = "\r"
    else:
        newline = "\n"
    return {"newline": newline, "trailing_newline": body.endswith(b"\n") or body.endswith(b"\r")}


if __name__ == "__main__":
    raise SystemExit(main())
