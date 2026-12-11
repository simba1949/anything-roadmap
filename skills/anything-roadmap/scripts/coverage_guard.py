#!/usr/bin/env python3
"""C14 element-model coverage guard.

Single validation entry point used both by the build pipeline and by the
negative-sample harness. Prints JSON to stdout (default) and exits non-zero on
any violation. Never writes files unless --out is given.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from strict_json import DuplicateKeyError, load_json_strict  # noqa: E402

ELEMENT_STATUSES = {"MATCHED", "UNCOVERED"}
ROW_STATUSES = {"COVERED", "PARTIALLY_COVERED", "UNCOVERED", "UNEVALUATED"}


def _err(code: str, detail: str) -> dict:
    return {"code": code, "detail": detail}


def validate(coverage: dict, claims_registry: dict) -> dict:
    errors: list[dict] = []
    rows = coverage.get("rows")
    if not isinstance(rows, list) or not rows:
        return {"ok": False, "errors": [_err("ROWS_MISSING", "coverage.rows missing or empty")], "totals": {}}
    claims = {c.get("claim_id"): c for c in claims_registry.get("claims") or []}
    core_ids = {cid for cid, c in claims.items() if (c.get("criticality") or "").lower() == "core"}

    seen: dict[str, str] = {}
    totals = {
        "rows": 0,
        "elements": 0,
        "elements_matched": 0,
        "elements_uncovered": 0,
        "facets": 0,
        "covered": 0,
        "partial": 0,
        "uncovered": 0,
        "unevaluated": 0,
    }
    used_core: set[str] = set()

    for row in rows:
        totals["rows"] += 1
        node = row.get("node_id")
        oi = row.get("outcome_index")
        label = f"{node}[{oi}]"
        elems = row.get("elements") or []
        if not isinstance(elems, list):
            errors.append(_err("ROW_ELEMENTS_INVALID", f"{label} elements is not a list"))
            continue
        totals["elements"] += len(elems)
        ids_m: list[str] = []
        ids_u: list[str] = []
        matched_elem_ids: set[str] = set()
        uncovered_elem_ids: set[str] = set()
        elem_texts: list[str] = []
        for el in elems:
            eid = el.get("element_id")
            if not isinstance(eid, str) or not eid:
                errors.append(_err("ELEMENT_ID_MISSING", f"{label} has element without element_id"))
                continue
            if eid in seen:
                errors.append(_err("DUPLICATE_ELEMENT_ID", f"{eid} used by {seen[eid]} and {label}"))
            seen[eid] = label
            text = el.get("element")
            if not isinstance(text, str) or not text.strip():
                errors.append(_err("ELEMENT_TEXT_MISSING", f"{eid} has no element text"))
            else:
                expected_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
                if el.get("content_sha256") != expected_sha:
                    errors.append(_err("ELEMENT_CONTENT_HASH_MISMATCH", f"{eid} content_sha256 != sha256(element)"))
                expected_suffix = hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
                if not eid.endswith("-" + expected_suffix):
                    errors.append(_err("ELEMENT_ID_HASH_MISMATCH", f"{eid} suffix != sha1(element)[:10]"))
            elem_texts.append(text)
            status = el.get("status")
            if status not in ELEMENT_STATUSES:
                errors.append(_err("ELEMENT_STATUS_INVALID", f"{eid} status={status!r}"))
                continue
            mids = el.get("matched_claim_ids") or []
            if not isinstance(mids, list):
                errors.append(_err("CLAIM_REF_INVALID", f"{eid} matched_claim_ids is not a list"))
                mids = []
            for cid in mids:
                if cid not in claims:
                    errors.append(_err("UNKNOWN_CLAIM_REF", f"{eid} references unknown claim {cid}"))
                elif cid in core_ids:
                    used_core.add(cid)
            if status == "MATCHED":
                if not mids:
                    errors.append(_err("ELEMENT_WITHOUT_CLAIM", f"{eid} MATCHED but has no claim reference"))
                matched_elem_ids.add(eid)
                ids_m.append(eid)
                totals["elements_matched"] += 1
            else:
                if mids:
                    errors.append(_err("ELEMENT_STATUS_CONFLICT", f"{eid} UNCOVERED but has claims {mids}"))
                uncovered_elem_ids.add(eid)
                ids_u.append(eid)
                totals["elements_uncovered"] += 1
            eids = el.get("matched_evidence_ids")
            if eids is not None:
                if not isinstance(eids, list):
                    errors.append(_err("ELEMENT_EVIDENCE_INVALID", f"{eid} matched_evidence_ids is not a list"))
                else:
                    for ev in eids:
                        if not any(ev in ((claims.get(cid) or {}).get("evidence_ids") or []) for cid in mids):
                            errors.append(_err("ELEMENT_EVIDENCE_UNBOUND", f"{eid} evidence {ev} not bound to its claims"))

        part_m = row.get("element_ids_matched")
        part_u = row.get("element_ids_uncovered")
        if not isinstance(part_m, list):
            errors.append(_err("PARTITION_INVALID", f"{label} element_ids_matched is not a list"))
            part_m = []
        if not isinstance(part_u, list):
            errors.append(_err("PARTITION_INVALID", f"{label} element_ids_uncovered is not a list"))
            part_u = []
        for name, seq in (("matched", part_m), ("uncovered", part_u)):
            dup = {x for x in seq if seq.count(x) > 1}
            if dup:
                errors.append(_err("DUPLICATE_ELEMENT_IN_PARTITION", f"{label} {name} partition repeats {sorted(dup)}"))
        set_m, set_u = set(part_m), set(part_u)
        if set_m & set_u:
            errors.append(_err("ELEMENT_IN_BOTH_PARTITIONS", f"{label} ids in both partitions: {sorted(set_m & set_u)}"))
        unknown = (set_m | set_u) - (matched_elem_ids | uncovered_elem_ids)
        if unknown:
            errors.append(_err("UNKNOWN_ELEMENT_IN_PARTITION", f"{label} partition contains unknown ids {sorted(unknown)}"))
        missing = (matched_elem_ids - set_m) | (uncovered_elem_ids - set_u)
        if missing:
            errors.append(_err("ELEMENT_MISSING_FROM_PARTITION", f"{label} partition misses ids {sorted(missing)}"))
        swapped = (matched_elem_ids & set_u) | (uncovered_elem_ids & set_m)
        if swapped:
            errors.append(_err("ELEMENT_PARTITION_SWAPPED", f"{label} partition swapped ids {sorted(swapped)}"))

        facets = row.get("facets") or []
        evaluable = row.get("evaluable_facets") or []
        if list(facets) != elem_texts:
            errors.append(_err("FACET_PROJECTION_MISMATCH", f"{label} facets field does not mirror element texts"))
        if len(evaluable) != len(elems):
            errors.append(_err("FACET_EVALUABLE_MISMATCH", f"{label} evaluable={len(evaluable)} elements={len(elems)}"))
        exp_matched_f = [el.get("element") for el in elems if el.get("status") == "MATCHED"]
        exp_uncov_f = [el.get("element") for el in elems if el.get("status") == "UNCOVERED"]
        if list(row.get("matched_facets") or []) != exp_matched_f:
            errors.append(_err("MATCHED_FACET_PROJECTION_MISMATCH", f"{label} matched_facets mismatch"))
        if list(row.get("uncovered_facets") or []) != exp_uncov_f:
            errors.append(_err("UNCOVERED_FACET_PROJECTION_MISMATCH", f"{label} uncovered_facets mismatch"))
        if row.get("element_count") != len(elems):
            errors.append(_err("ELEMENT_COUNT_MISMATCH", f"{label} element_count={row.get('element_count')} actual={len(elems)}"))
        if row.get("elements_matched_count") != len(matched_elem_ids):
            errors.append(_err("MATCHED_COUNT_MISMATCH", f"{label} elements_matched_count mismatch"))
        if row.get("elements_uncovered_count") != len(uncovered_elem_ids):
            errors.append(_err("UNCOVERED_COUNT_MISMATCH", f"{label} elements_uncovered_count mismatch"))
        derived = (
            "UNEVALUATED"
            if not elems
            else "COVERED"
            if len(uncovered_elem_ids) == 0
            else "UNCOVERED"
            if len(matched_elem_ids) == 0
            else "PARTIALLY_COVERED"
        )
        if row.get("coverage_status") != derived:
            errors.append(_err("ROW_STATUS_MISMATCH", f"{label} status={row.get('coverage_status')!r} derived={derived!r}"))
        if row.get("coverage_satisfied") is not (derived == "COVERED"):
            errors.append(_err("ROW_SATISFIED_MISMATCH", f"{label} coverage_satisfied inconsistent"))
        if derived not in ROW_STATUSES:
            errors.append(_err("ROW_STATUS_INVALID", f"{label} derived {derived!r}"))
        facets_n = len(facets)
        totals["facets"] += facets_n
        totals[{"COVERED": "covered", "PARTIALLY_COVERED": "partial", "UNCOVERED": "uncovered", "UNEVALUATED": "unevaluated"}[derived]] += 1

    summary = coverage.get("summary") or {}
    expect = {
        "outcome_count": totals["rows"],
        "covered_count": totals["covered"],
        "partial_count": totals["partial"],
        "uncovered_count": totals["uncovered"],
        "unevaluated_count": totals["unevaluated"],
        "facets_total": totals["facets"],
        "facets_evaluable": totals["facets"],
        "facets_unclassified": 0,
        "facets_matched": totals["elements_matched"],
        "facets_uncovered": totals["elements_uncovered"],
        "core_claim_count": len(core_ids),
        "total_claim_count": len(claims),
        "matched_core_claim_count": len(used_core),
    }
    for key, want in expect.items():
        got = summary.get(key)
        if got != want:
            errors.append(_err("SUMMARY_MISMATCH", f"summary.{key}={got!r} expected {want!r}"))
    unmatched = summary.get("unmatched_core_claims")
    if unmatched is not None:
        if not isinstance(unmatched, list):
            errors.append(_err("SUMMARY_MISMATCH", "summary.unmatched_core_claims must be a list"))
        else:
            listed = {u.get("claim_id") if isinstance(u, dict) else u for u in unmatched}
            left = core_ids - used_core
            if listed != left:
                errors.append(_err("UNMATCHED_SET_MISMATCH", f"unmatched={sorted(x for x in listed if x)} expected {sorted(left)}"))
    for key, value in (coverage.get("regression_checks") or {}).items():
        if key in ("c7_counterexample", "c8_empty_facet_regression", "c13_element_model", "c14_negative_samples", "c14c_scope_alignment") and value is None:
            errors.append(_err("REGRESSION_MISSING", f"regression_checks.{key} is null"))
    totals["core_claim_count"] = len(core_ids)
    totals["total_claim_count"] = len(claims)
    totals["matched_core_claim_count"] = len(used_core)
    digest = hashlib.sha256(json.dumps(coverage, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return {"ok": not errors, "errors": errors, "totals": totals, "coverage_sha256": digest}


def scope_uncovered_tags(coverage: dict, architecture: dict) -> dict[str, list[str]]:
    """Per-scope uncovered element tags, restricted to knowledge-point rows.

    Module/topic rows are structural navigation only and are NOT counted in the
    scope-level statistic; this is the boundary declared in every scope reason.
    """
    nodes = {n.get("id"): n for n in architecture.get("nodes") or []}
    per: dict[str, list[str]] = {}
    for row in coverage.get("rows") or []:
        if row.get("node_type") != "knowledge_point":
            continue
        meta = nodes.get(row.get("node_id")) or {}
        scopes = meta.get("scope_ids") or []
        for el in row.get("elements") or []:
            if el.get("status") != "UNCOVERED":
                continue
            short = str(el.get("element_id") or "").rsplit("-", 1)[0]
            tag = f"{row.get('node_id')}[{row.get('outcome_index')}].{short.split('.')[-1]}"
            for sc in scopes:
                per.setdefault(sc, []).append(tag)
    return {k: sorted(v) for k, v in per.items()}


def scope_facts(coverage: dict, architecture: dict) -> dict[str, dict]:
    """Per-scope deduplicated knowledge-point facts (C14c-R01)."""
    nodes = {n.get("id"): n for n in architecture.get("nodes") or []}
    facts: dict[str, dict] = {}
    for node_id, node in nodes.items():
        if node.get("type") != "knowledge_point":
            continue
        for sc in node.get("scope_ids") or []:
            item = facts.setdefault(
                sc, {"kp_ids": set(), "rows": 0, "matched": 0, "matched_tags": [], "uncovered_tags": []}
            )
            item["kp_ids"].add(node_id)
    for row in coverage.get("rows") or []:
        if row.get("node_type") != "knowledge_point":
            continue
        meta = nodes.get(row.get("node_id")) or {}
        for sc in meta.get("scope_ids") or []:
            item = facts.setdefault(
                sc, {"kp_ids": set(), "rows": 0, "matched": 0, "matched_tags": [], "uncovered_tags": []}
            )
            item["rows"] += 1
            for el in row.get("elements") or []:
                short = str(el.get("element_id") or "").rsplit("-", 1)[0]
                tag = f"{row.get('node_id')}[{row.get('outcome_index')}].{short.split('.')[-1]}"
                if el.get("status") == "MATCHED":
                    item["matched"] += 1
                    item["matched_tags"].append(tag)
                elif el.get("status") == "UNCOVERED":
                    item["uncovered_tags"].append(tag)
    for item in facts.values():
        item["kp_ids"] = sorted(item["kp_ids"])
        item["matched_tags"] = sorted(item["matched_tags"])
        item["uncovered_tags"] = sorted(item["uncovered_tags"])
    return facts


ELEMENT_TAG_RE = re.compile(r"[A-Z][A-Z0-9]*-[A-Z0-9-]*\[\d+\]\.e\d+")


def validate_scope(scope: dict, coverage: dict, architecture: dict) -> dict:
    errors: list[dict] = []
    per = scope_uncovered_tags(coverage, architecture)
    facts = scope_facts(coverage, architecture)
    declarations = [d for d in scope.get("dispositions") or []]
    if not declarations:
        errors.append(_err("SCOPE_DISPOSITIONS_MISSING", "scope-disposition.dispositions missing or empty"))
    for d in declarations:
        sc = d.get("scope_id")
        reason = d.get("reason") or ""
        found = per.get(sc, [])
        if found and "完整覆盖" in reason:
            errors.append(
                _err(
                    "SCOPE_COMPLETE_CLAIM_CONFLICT",
                    f"{sc} reason claims 完整覆盖 but has {len(found)} uncovered knowledge-point elements: {found[:4]}",
                )
            )
        m = re.search(r"仍有\s*(\d+)\s*个未覆盖要素", reason)
        if m:
            declared = int(m.group(1))
            if declared != len(found):
                errors.append(_err("SCOPE_UNCOVERED_COUNT_MISMATCH", f"{sc} reason says {declared}, computed {len(found)}"))
            if found and found[0] not in reason:
                errors.append(_err("SCOPE_EXAMPLE_MISMATCH", f"{sc} first example {found[0]} missing from reason"))
        elif found:
            errors.append(_err("SCOPE_UNCOVERED_UNDISCLOSED", f"{sc} has {len(found)} uncovered elements but no count disclosure"))
        fact = facts.get(sc) or {"kp_ids": [], "rows": 0, "matched": 0, "matched_tags": [], "uncovered_tags": []}
        kp_m = re.search(r"知识点\s*[:：]\s*(\d+)\s*个", reason)
        if not kp_m:
            errors.append(_err("SCOPE_KP_COUNT_UNDECLARED", f"{sc} missing deduplicated knowledge-point count"))
        elif int(kp_m.group(1)) != len(fact["kp_ids"]):
            errors.append(
                _err(
                    "SCOPE_KP_COUNT_MISMATCH",
                    f"{sc} reason says {int(kp_m.group(1))} knowledge points, deduplicated {len(fact['kp_ids'])}: {fact['kp_ids']}",
                )
            )
        row_m = re.search(r"学习结果行\s*[:：]?\s*(\d+)\s*条", reason)
        if not row_m:
            errors.append(_err("SCOPE_ROW_COUNT_UNDECLARED", f"{sc} missing learning-outcome row count"))
        elif int(row_m.group(1)) != fact["rows"]:
            errors.append(
                _err("SCOPE_ROW_COUNT_MISMATCH", f"{sc} reason says {int(row_m.group(1))} rows, computed {fact['rows']}")
            )
        matched_counts = {
            int(a or b)
            for a, b in re.findall(r"已匹配要素\s*[:：]\s*(\d+)\s*个|(\d+)\s*个已匹配要素", reason)
        }
        if not matched_counts:
            errors.append(_err("SCOPE_MATCHED_COUNT_UNDECLARED", f"{sc} missing matched-element count"))
        for declared in sorted(matched_counts):
            if declared != fact["matched"]:
                errors.append(
                    _err(
                        "SCOPE_MATCHED_COUNT_MISMATCH",
                        f"{sc} reason says {declared} matched elements, computed {fact['matched']}",
                    )
                )
        valid_tags = set(fact["matched_tags"]) | set(fact["uncovered_tags"])
        for tag in sorted(set(ELEMENT_TAG_RE.findall(reason))):
            if tag not in valid_tags:
                errors.append(_err("SCOPE_EXAMPLE_UNKNOWN", f"{sc} declares element {tag} which is not in this scope"))
        if "知识点级未覆盖" in reason:
            section = reason.split("知识点级未覆盖", 1)[1].split("模块/主题", 1)[0]
            for tag in ELEMENT_TAG_RE.findall(section):
                if tag not in set(fact["uncovered_tags"]):
                    errors.append(
                        _err("SCOPE_UNCOVERED_EXAMPLE_MISMATCH", f"{sc} lists {tag} as uncovered but it is not uncovered")
                    )
        if found:
            if "知识点级" not in reason:
                errors.append(_err("SCOPE_LEVEL_UNDECLARED", f"{sc} missing 知识点级 wording"))
            if "模块/主题" not in reason:
                errors.append(_err("SCOPE_BOUNDARY_UNDECLARED", f"{sc} missing 模块/主题 boundary wording"))
        if "已验证" not in reason:
            errors.append(_err("SCOPE_VERIFIED_CONTENT_UNDECLARED", f"{sc} missing 已验证 content wording"))
    return {
        "ok": not errors,
        "errors": errors,
        "scope_uncovered_counts": {d.get("scope_id"): len(per.get(d.get("scope_id"), [])) for d in declarations},
        "scope_uncovered_examples": per,
        "scope_knowledge_points": {sc: len(f.get("kp_ids") or []) for sc, f in facts.items()},
        "scope_rows": {sc: f.get("rows") for sc, f in facts.items()},
        "scope_matched": {sc: f.get("matched") for sc, f in facts.items()},
    }


def input_error(path: str, exc: Exception) -> int:
    """F-136-01: duplicate keys are an input error, never a last-value win.

    The guard keeps its JSON-on-stdout contract for semantic results.  A
    malformed or ambiguous input is reported once on stderr as
    ``INPUT_ERROR: <path>: duplicate object key '<key>' at <json path>`` and
    exits 2, before ``validate``/``validate_scope`` run a single check.
    """
    if isinstance(exc, DuplicateKeyError):
        row = exc.duplicates[0]
        detail = (
            f"{path}: duplicate object key {row['key']!r} at {row['path']} "
            f"(line {row['line']}; first line {row['first_line']})"
        )
    else:
        detail = f"{path}: {type(exc).__name__}: {exc}"
    print(f"INPUT_ERROR: {detail}", file=sys.stderr)
    print(
        json.dumps(
            {"ok": False, "input_error": True, "errors": [_err("INPUT_ERROR", detail)]},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 2


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="C14 element-model coverage guard (read-only)")
    ap.add_argument("--coverage", required=True)
    ap.add_argument("--claims", required=True)
    ap.add_argument("--scope", default="")
    ap.add_argument("--architecture", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args(argv)
    if args.scope and not args.architecture:
        ap.error("--scope requires --architecture")
    current = args.coverage
    try:
        cov = load_json_strict(Path(args.coverage))[0]
        current = args.claims
        claims = load_json_strict(Path(args.claims))[0]
        scope = None
        arch = None
        if args.scope:
            current = args.scope
            scope = load_json_strict(Path(args.scope))[0]
            current = args.architecture
            arch = load_json_strict(Path(args.architecture))[0]
    except DuplicateKeyError as exc:
        return input_error(exc.source, exc)
    except (OSError, ValueError) as exc:
        return input_error(current, exc)
    result = validate(cov, claims)
    if args.scope:
        scope_result = validate_scope(scope, cov, arch)
        result["ok"] = bool(result["ok"] and scope_result["ok"])
        result["errors"] = (result.get("errors") or []) + scope_result["errors"]
        result["scope_uncovered_counts"] = scope_result["scope_uncovered_counts"]
        result["scope_uncovered_examples"] = scope_result["scope_uncovered_examples"]
        result["scope_knowledge_points"] = scope_result["scope_knowledge_points"]
        result["scope_rows"] = scope_result["scope_rows"]
        result["scope_matched"] = scope_result["scope_matched"]
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    else:
        print(text)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
