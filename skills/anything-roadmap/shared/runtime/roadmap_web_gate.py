"""HTML delivery layout resolution, frozen release guards and G4 verification gate.

Extracted from roadmap_checks.py to keep G4 delivery/web verification cohesive
while roadmap_checks re-exports every public symbol for full backward compatibility.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, TypeGuard

from roadmap_runtime import (
    BROWSER_FEATURES,
    FEATURES,
    InputError,
    SchemaStore,
    add_error,
    add_warning,
    is_safe_relpath,
    load_release_index,
    read_json_strict,
    sha256_file,
    valid_checked_at,
)

DELIVERABLE_SUFFIX = "系统化学习图谱.html"
CASE_NAME_SEPARATORS = ("（", "(", "：", ":", " - ", " — ", "—", "｜", "|")
DELIVERY_LAYOUT_RELEASE_ROOT = "release-root"
DELIVERY_LAYOUT_PROJECT_ROOT = "project-root"
DELIVERY_LAYOUT_CYCLE = "cycle"
DELIVERY_LAYOUTS = (DELIVERY_LAYOUT_RELEASE_ROOT, DELIVERY_LAYOUT_PROJECT_ROOT, DELIVERY_LAYOUT_CYCLE)

VERIFICATION_DIRECTORY = "verification"
DEFAULT_RENDER_REPORT = "render-verification.json"
DEFAULT_EXPORT_REPORT = "export-verification.json"
DEGRADATION_FILE = "degradation-confirmation.json"

_CYCLE_HTML = "06-web/learning-map.html"
_CYCLE_SIDECAR = "06-web/learning-map.metadata.json"
_CYCLE_MAP = "04-learning-map/learning-map.md"
_CYCLE_VALIDATION = "07-validation"


def _as_dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _is_number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def case_name(cycle) -> str:
    """Return the confirmed case name: requirements.title up to the first separator.

    ``HTTP 缓存机制（Standard 六方向）`` therefore yields ``HTTP 缓存机制``.
    """
    requirements = cycle.json.get("requirements")
    title = requirements.get("title") if isinstance(requirements, dict) else None
    name = title.strip() if isinstance(title, str) else ""
    for separator in CASE_NAME_SEPARATORS:
        position = name.find(separator)
        if position > 0:
            name = name[:position]
            break
    name = re.sub(r'[\\/:*?"<>|]', "-", name.strip())
    return name or cycle.path.name


def deliverable_html_name(cycle) -> str:
    """Return the formal page filename for the current release version."""
    return "%s%s" % (case_name(cycle), DELIVERABLE_SUFFIX)


def release_root(cycle) -> Path:
    """Return the release-version root that holds the formal page (the cycle dir)."""
    return cycle.path


def sidecar_html_path(cycle, page: Path) -> str:
    """Return the page path relative to the generated project root."""
    try:
        return page.resolve().relative_to(cycle.path.parents[1].resolve()).as_posix()
    except ValueError:
        return page.name


def deliverable_html_path(cycle) -> Path:
    """Return the formal page location: ``<release-root>/<case name>系统化学习图谱.html``."""
    return release_root(cycle) / deliverable_html_name(cycle)


def load_sidecar(cycle) -> dict | None:
    """Return the page metadata sidecar, or ``None`` when it is absent/invalid."""
    path = cycle.path / _CYCLE_SIDECAR
    if not path.is_file():
        return None
    try:
        value, _ = read_json_strict(path)
    except Exception:  # noqa: BLE001 - a corrupt sidecar must not crash resolution
        return None
    return value if isinstance(value, dict) else None


def project_release_layout(cycle) -> str | None:
    """Return the project-level release layout marker, if the project records one."""
    project_file = cycle.path.parents[1] / "project.json"
    if not project_file.is_file():
        return None
    try:
        value, _ = read_json_strict(project_file)
    except Exception:  # noqa: BLE001
        return None
    layout = value.get("release_layout") if isinstance(value, dict) else None
    return layout if isinstance(layout, str) else None


def formal_html_path(cycle) -> Path:
    """Resolve the confirmed name independently of untrusted build metadata."""
    return deliverable_html_path(cycle)


def delivery_layout(cycle) -> str:
    """Return which delivery layout a cycle uses.

    The versioned project marker and a sidecar that declares ``release-root`` are
    authoritative: their formal page must exist, so a leftover copy in an earlier
    location is never mistaken for the deliverable.  Frozen historical cycles
    without either marker keep the two read-only fallback locations.
    """
    formal = formal_html_path(cycle)
    if formal.is_file():
        return DELIVERY_LAYOUT_RELEASE_ROOT
    sidecar = load_sidecar(cycle)
    if sidecar is not None and sidecar.get("html_location") == DELIVERY_LAYOUT_RELEASE_ROOT:
        return DELIVERY_LAYOUT_RELEASE_ROOT
    if project_release_layout(cycle) == "versioned":
        return DELIVERY_LAYOUT_RELEASE_ROOT
    if (cycle.path.parents[1] / "learning-map.html").is_file():
        return DELIVERY_LAYOUT_PROJECT_ROOT
    if (cycle.path / _CYCLE_HTML).is_file():
        return DELIVERY_LAYOUT_CYCLE
    return DELIVERY_LAYOUT_RELEASE_ROOT


def resolve_html_path(cycle) -> tuple[Path, bool]:
    """Return ``(page, historical)`` for a cycle.

    The formal page lives at the release-version root
    (``<release-root>/<case name>系统化学习图谱.html``).  Two earlier layouts stay
    readable because their bytes are frozen evidence: the fifth-round
    ``<project-root>/learning-map.html`` and the original
    ``06-web/learning-map.html``.  A cycle that already uses the versioned layout
    never falls back: callers must reject the missing formal page instead.
    """
    layout = delivery_layout(cycle)
    if layout == DELIVERY_LAYOUT_RELEASE_ROOT:
        return formal_html_path(cycle), False
    if layout == DELIVERY_LAYOUT_PROJECT_ROOT:
        return cycle.path.parents[1] / "learning-map.html", True
    return cycle.path / _CYCLE_HTML, True


def cycle_release_entry(cycle) -> dict | None:
    """Return the ``releases/index.json`` entry for this cycle, if one exists."""
    project_root = cycle.path.parents[1]
    try:
        index = load_release_index(project_root)
    except InputError:
        return None
    if not isinstance(index, dict):
        return None
    try:
        relative = cycle.path.relative_to(project_root / "releases").as_posix()
    except ValueError:
        return None
    for entry in index.get("cycles") or []:
        if isinstance(entry, dict) and entry.get("path") == relative:
            return entry
    return None


def frozen_release_reason(cycle) -> str | None:
    """Return why the cycle's published bytes are read-only, or ``None`` if writable.

    Only a versioned project's ACTIVE release accepts new artifacts.  The two
    historical layouts are frozen evidence; so is every ARCHIVED release version
    and any legacy index entry that does not name a release version.
    """
    if project_release_layout(cycle) != "versioned":
        return "the project uses the historical read-only delivery layout"
    entry = cycle_release_entry(cycle)
    if entry is None:
        return "the cycle is not registered in releases/index.json"
    status = entry.get("status")
    if status != "ACTIVE":
        return "release version %s is %s" % (entry.get("release_version"), status)
    if not entry.get("release_version"):
        return "the release index entry does not name a release version"
    return None


def _normal_path(path: Path) -> str:
    """Return an absolute, case-normalised path string for link comparisons."""
    return os.path.normcase(os.path.abspath(str(path)))


def _directory_is_real(directory: Path) -> bool:
    """Return False when ``directory`` is (or sits behind) a link/junction redirect."""
    if not directory.exists():
        return True
    if not directory.is_dir():
        return False
    try:
        real = directory.resolve()
        parent_real = directory.parent.resolve()
    except OSError:
        return False
    return _normal_path(real) == _normal_path(parent_real / directory.name)


def _lands_inside(target: Path, directory: Path) -> bool:
    """True when ``target`` is lexically under ``directory`` and really lands there."""
    if not _directory_is_real(directory):
        return False
    lexical = Path(os.path.abspath(str(target)))
    base = Path(os.path.abspath(str(directory)))
    if not lexical.is_relative_to(base):
        return False
    try:
        return Path(target).resolve().is_relative_to(directory.resolve())
    except OSError:
        return False


def report_target_owner(target: Path) -> Path | None:
    """Return the generated project directory that owns ``target``, if any."""
    resolved = Path(target).resolve()
    for parent in resolved.parents:
        if (parent / "project.json").is_file() or (parent / "releases" / "index.json").is_file():
            return parent
    return None


def report_target_freeze_reason(cycle, target: Path) -> str | None:
    """Return why writing a report to ``target`` would touch frozen release bytes."""
    project_root = cycle.path.parents[1]
    project_resolved = project_root.resolve()
    raw = Path(target)
    resolved = raw.resolve()
    owner = report_target_owner(resolved)
    if owner is not None and owner.resolve() != project_resolved:
        if _lands_inside(raw, owner / VERIFICATION_DIRECTORY):
            return None
        return (
            "REPORT_PATH_FROZEN: %s resolves inside the frozen delivery of project %s; "
            "write the report outside it or under a real %s/"
            % (resolved.as_posix(), owner.name, VERIFICATION_DIRECTORY)
        )
    if project_release_layout(cycle) != "versioned":
        if not resolved.is_relative_to(project_resolved):
            return None
        if _lands_inside(raw, project_root / VERIFICATION_DIRECTORY):
            return None
        return (
            "REPORT_PATH_FROZEN: %s resolves inside the frozen historical delivery of %s; "
            "write the report outside the project or under a real %s/"
            % (resolved.as_posix(), project_root.name, VERIFICATION_DIRECTORY)
        )
    releases_root = project_resolved / "releases"
    if not resolved.is_relative_to(releases_root):
        return None
    active_entry = cycle_release_entry(cycle)
    if isinstance(active_entry, dict) and active_entry.get("status") == "ACTIVE":
        active_path = active_entry.get("path")
        if active_path:
            active_dir = (releases_root / str(active_path)).resolve()
            if resolved.is_relative_to(active_dir):
                return None
    label = "the release index"
    try:
        index = load_release_index(project_root)
    except InputError:
        index = {}
    for entry in (index or {}).get("cycles") or []:
        if not isinstance(entry, dict):
            continue
        version_dir = (releases_root / str(entry.get("path"))).resolve()
        if resolved.is_relative_to(version_dir):
            label = "release version %s" % (entry.get("release_version") or entry.get("path"))
            break
    return (
        "REPORT_PATH_FROZEN: %s is inside frozen release %s; write the report outside it"
        % (resolved.as_posix(), label)
    )


def external_verification_path(cycle, filename: str) -> Path:
    """Return the report path used when a frozen release must not be written to."""
    project_root = cycle.path.parents[1]
    entry = cycle_release_entry(cycle)
    tag = (entry or {}).get("release_version") or cycle.path.name
    return project_root / VERIFICATION_DIRECTORY / str(tag) / filename


def verification_report_path(
    cycle, filename: str, requested: Path | None
) -> tuple[Path | None, bool, str | None]:
    """Resolve a verification report path, protecting frozen release bytes."""
    frozen = frozen_release_reason(cycle) is not None
    default = cycle.path / _CYCLE_VALIDATION / filename
    if requested is None:
        if not frozen:
            return default, False, None
        candidate = external_verification_path(cycle, filename)
        problem = report_target_freeze_reason(cycle, candidate)
        if problem is not None:
            return (None, frozen, problem)
        return candidate, frozen, None
    problem = report_target_freeze_reason(cycle, Path(requested))
    if problem is not None:
        return (None, frozen, problem)
    return Path(requested), frozen, None


def gate_g4(
    result: dict,
    cycle,
    *,
    store: SchemaStore,
    request_id: str | None = None,
    allow_degradation: bool = False,
    require_no_degradation: bool = False,
    require_degradation_confirmation: bool = False,
) -> None:
    from roadmap_checks import gate_g3, records

    gate_g3(result, cycle, store=store, request_id=request_id)
    result["data"]["gate"] = "G4"
    html_path, historical_html = resolve_html_path(cycle)
    legacy_compat = historical_html or (frozen_release_reason(cycle) is not None)
    html_label = sidecar_html_path(cycle, html_path)
    sidecar_path = cycle.path / _CYCLE_SIDECAR
    if not html_path.is_file():
        add_error(result, "G4_HTML_MISSING: %s" % html_label, file=html_label)
        return
    if historical_html:
        add_warning(
            result,
            "G4_LEGACY_HTML_LOCATION: %s uses an earlier delivery layout; the page is frozen evidence and was not moved"
            % html_label,
        )
    if not sidecar_path.is_file():
        add_error(result, "G4_SIDECAR_MISSING", file=_CYCLE_SIDECAR)
        return
    try:
        sidecar, _ = read_json_strict(sidecar_path)
    except InputError as exc:
        add_error(result, "G4_SIDECAR_INVALID: %s" % exc, file=_CYCLE_SIDECAR)
        return
    if not isinstance(sidecar, dict):
        add_error(result, "G4_SIDECAR_INVALID: %s must be a JSON object" % _CYCLE_SIDECAR, file=_CYCLE_SIDECAR)
        return
    expected: dict[str, Any] = {
        "requirements_sha256": cycle.text.get("requirements").sha256 if cycle.text.get("requirements") else None,
        "architecture_sha256": cycle.text.get("architecture").sha256 if cycle.text.get("architecture") else None,
        "learning_map_sha256": cycle.text.get("map").sha256 if cycle.text.get("map") else None,
        "html_sha256": sha256_file(html_path),
    }
    from web_evidence import architecture_inventory

    nodes = records(cycle, "architecture", "nodes")
    node_ids, edges = architecture_inventory(nodes)
    claim_count = len(cycle.map.claims) if cycle.map else 0
    if not historical_html:
        expected.update(html_location=DELIVERY_LAYOUT_RELEASE_ROOT, node_count=len(node_ids), claim_count=claim_count)
        if html_path.resolve() != cycle.path.resolve() / deliverable_html_name(cycle):
            add_error(result, "G4_HTML_LOCATION_INVALID", file=html_label)
        expected.update(
            html_bytes=html_path.stat().st_size,
            release_cycle_id=_as_dict(cycle.json.get("workflow")).get("release_cycle_id"),
        )
    if (not historical_html or "html_path" in sidecar) and sidecar.get("html_path") != html_label:
        add_error(result, "G4_SIDECAR_BINDING_DIFFERS: html_path", file=_CYCLE_SIDECAR, field="html_path")
    if sidecar.get("review_status") != "G3_PASS":
        add_error(result, "G4_HTML_NOT_FROM_G3", file=_CYCLE_SIDECAR, field="review_status")
    for key, value in expected.items():
        if value is not None and sidecar.get(key) != value:
            add_error(result, "G4_SIDECAR_BINDING_DIFFERS: %s" % key, file=_CYCLE_SIDECAR, field=key)
    render = None
    export = None
    validation_bad: set[str] = set()
    for name in ("render", "export"):
        filename = "%s-verification.json" % name
        report_file = "%s/%s" % (_CYCLE_VALIDATION, filename)
        try:
            loaded = _read_validation(cycle, filename)
        except InputError as exc:
            add_error(result, "G4_%s_VERIFICATION_INVALID: %s" % (name.upper(), exc), file=report_file)
            validation_bad.add(name)
            continue
        if name == "render":
            render = loaded
        else:
            export = loaded
    for name, document in (("render", render), ("export", export)):
        if name in validation_bad:
            continue
        if document is not None and not isinstance(document, dict):
            add_error(
                result,
                "G4_%s_VERIFICATION_INVALID: verification report must be a JSON object" % name.upper(),
                file="%s/%s-verification.json" % (_CYCLE_VALIDATION, name),
            )
            continue
        if document is None:
            add_error(
                result,
                "G4_%s_VERIFICATION_MISSING" % name.upper(),
                file="%s/%s-verification.json" % (_CYCLE_VALIDATION, name),
            )
            continue
        if document.get("ok") is not True or document.get("errors") != []:
            add_error(
                result,
                "G4_%s_VERIFICATION_FAILED" % name.upper(),
                file="%s/%s-verification.json" % (_CYCLE_VALIDATION, name),
            )
        recorded = document.get("html")
        matches = recorded == html_label or (
            isinstance(recorded, str)
            and Path(recorded).is_absolute()
            and recorded.replace(chr(92), "/").endswith("/" + html_label)
        )
        if not historical_html and not matches:
            add_error(
                result,
                "G4_REPORT_HTML_PATH_DIFFERS",
                file=f"07-validation/{name}-verification.json",
                field="html",
            )
        if document.get("html_sha256") != expected["html_sha256"]:
            stale_code = "G4_RENDER_VERIFICATION_STALE" if name == "render" else "G4_EXPORT_VERIFICATION_STALE"
            add_error(result, stale_code, file="%s/%s-verification.json" % (_CYCLE_VALIDATION, name))
    source = cycle.text.get("map")
    if isinstance(export, dict) and source is not None and not historical_html:
        from roadmap_html import derived_downloads, extract_payload

        export_file = "07-validation/export-verification.json"
        fields = {"source": _CYCLE_MAP, "encoding_check": "EXACT_BYTES", "encoding": "base64"}
        for prefix in ("source", "exported", "declared"):
            fields[prefix + "_sha256"] = source.sha256
            fields[prefix + "_bytes"] = source.size
        for key, value in fields.items():
            if export.get(key) != value:
                add_error(result, "G4_EXPORT_BINDING_DIFFERS: " + key, file=export_file, field=key)
        if "derived_exports" in export and _as_dict(export["derived_exports"]).get("ok") is not True:
            add_error(result, "G4_EXPORT_DERIVED_FAILED", file=export_file)
        try:
            payload = extract_payload(html_path.read_text(encoding="utf8"))
            if (
                payload["bytes_data"] != source.data
                or payload.get("bytes") != source.size
                or payload.get("sha256") != source.sha256
            ):
                raise ValueError("payload or declaration differs from current Markdown")
            requirements = _as_dict(cycle.json.get("requirements"))
            options = _as_dict(requirements.get("web_exports"))
            if cycle.map and ("downloads" in payload or options.get("masterpath") or options.get("knowledge_base")):
                title = str((cycle.map.front_matter or {}).get("title") or requirements.get("title") or "Learning Map")
                downloads = derived_downloads(cycle.map, requirements, title)
                files = [f["filename"] for group in downloads.values() for f in group]
                if payload.get("downloads") != downloads or _as_dict(export.get("derived_exports")).get("files") != files:
                    add_error(result, "G4_EXPORT_DERIVED_FAILED", file=export_file)
        except (ValueError, AttributeError, TypeError, InputError, KeyError) as exc:
            add_error(result, "G4_EXPORT_PAYLOAD_INVALID: " + str(exc), file=html_label)
    if isinstance(render, dict):
        policy = _as_dict(cycle.json.get("policy"))
        render_file = "%s/render-verification.json" % _CYCLE_VALIDATION
        features = _as_dict(render.get("features"))
        result["data"]["features"] = features
        if not historical_html:
            threshold = policy.get("html_text_coverage_threshold", 0.98)
            counts = {
                "node_count": len(node_ids),
                "claim_count": claim_count,
                "edge_count": len(edges),
                "path_count": len(node_ids),
            }
            for key, count in counts.items():
                if type(render.get(key)) is not int or render[key] != count:
                    add_error(result, f"G4_RENDER_COUNT_DIFFERS: {key} expected {count}", file=render_file, field=key)
            from roadmap_html import (
                CSP as EXPECTED_CSP,
                LEGACY_CSP,
                HISTORICAL_RUNTIME_SCRIPT_HASHES,
                csp_for_script_hex,
            )

            expected_csps = (
                {EXPECTED_CSP, LEGACY_CSP} | {csp_for_script_hex(h) for h in HISTORICAL_RUNTIME_SCRIPT_HASHES}
                if legacy_compat
                else {EXPECTED_CSP}
            )
            csp = _as_dict(render.get("csp_contract"))
            expected_csp_val = csp.get("expected")
            if (
                csp.get("ok") is not True
                or not isinstance(expected_csp_val, str)
                or expected_csp_val not in expected_csps
                or csp.get("observed") != [expected_csp_val]
                or render.get("unclosed_script_count") != 0
                or render.get("stray_script_end_count") != 0
                or any(
                    render.get(k) != []
                    for k in ("meta_navigation", "css_violations", "url_violations", "dynamic_svg_attributes")
                )
            ):
                add_error(result, "G4_RENDER_CONTRACT_INVALID", file=render_file)
            coverage = render.get("text_coverage")
            path_order_errors = render.get("path_order_errors")
            path_order_invalid = (
                path_order_errors not in (None, [])
                if legacy_compat
                else path_order_errors != []
            )
            if (
                not _is_number(coverage)
                or not _is_number(threshold)
                or not threshold <= coverage <= 1
                or _as_dict(render.get("markdown_render_counts")).get("mismatches") != []
                or render.get("body_blocks_missing") != []
                or render.get("missing_edges") != []
                or render.get("extra_edges") != []
                or path_order_invalid
            ):
                add_error(result, "G4_RENDER_COVERAGE_INVALID", file=render_file)
            for feature in FEATURES:
                if feature not in BROWSER_FEATURES and features.get(feature) in ("NOT_EXECUTED", "NOT_APPLICABLE"):
                    add_error(result, "G4_STATIC_FEATURE_UNVERIFIED: " + feature, file=render_file, field="features")
        missing_keys = [feature for feature in FEATURES if feature not in features]
        if missing_keys:
            add_error(
                result,
                "G4_FEATURE_SET_INCOMPLETE: %s" % ", ".join(missing_keys),
                file=render_file,
                field="features",
            )
        not_applicable = [feature for feature in BROWSER_FEATURES if features.get(feature) == "NOT_APPLICABLE"]
        if not_applicable:
            add_error(
                result,
                "G4_BROWSER_FEATURE_NOT_APPLICABLE: %s" % ", ".join(not_applicable),
                file=render_file,
                field="features",
            )
        not_executed = [feature for feature in BROWSER_FEATURES if features.get(feature) == "NOT_EXECUTED"]
        degraded = False
        if not_executed:
            degraded = True
            requirement = policy.get("browser_test_requirement")
            if requirement == "REQUIRED":
                add_error(
                    result,
                    "G4_BROWSER_NOT_EXECUTED: policy requires an executed browser check (%s)" % ", ".join(not_executed),
                    file=render_file,
                    field="features",
                )
            elif requirement == "MANUAL_ALLOWED":
                add_warning(
                    result,
                    "browser features were not executed and the policy allows manual acceptance: %s"
                    % ", ".join(not_executed),
                )
            else:
                _require_degradation_confirmation(result, cycle, expected["html_sha256"], not_executed, policy, render_file)
        failing = sorted(
            key
            for key, value in features.items()
            if value not in ("PASS", "NOT_APPLICABLE", "NOT_EXECUTED")
        )
        if failing:
            degraded = True
            if allow_degradation:
                _require_degradation_confirmation(result, cycle, expected["html_sha256"], failing, policy, render_file)
                result["data"]["degraded_features"] = failing
            else:
                add_error(
                    result,
                    "G4_FEATURES_NOT_PASSING: %s" % ", ".join(failing),
                    file=render_file,
                    field="features",
                )
        result["data"]["degraded"] = degraded
        if require_no_degradation and degraded:
            add_error(
                result,
                "G4_DEGRADATION_NOT_ALLOWED_FOR_COMPLETED: degraded cycle must transition to COMPLETED_WITH_DEGRADATION",
                file=render_file,
                field="features",
            )
        if require_degradation_confirmation and not degraded:
            _require_degradation_confirmation(result, cycle, expected["html_sha256"], [], policy, render_file)
    if isinstance(render, dict):
        _check_browser_evidence(
            result,
            cycle,
            render,
            _as_dict(render.get("features")),
            _as_dict(cycle.json.get("policy")),
            expected["html_sha256"],
            "%s/render-verification.json" % _CYCLE_VALIDATION,
        )


def _check_browser_evidence(
    result: dict,
    cycle,
    render: dict,
    features: dict,
    policy: dict,
    html_sha256: str,
    render_file: str,
) -> None:
    """A render report may not claim browser verification it did not record."""
    claimed = [feature for feature in BROWSER_FEATURES if features.get(feature) == "PASS"]
    verified = render.get("browser_verified") is True
    status = render.get("browser_evidence_status")
    execution = render.get("execution")
    binding_ok = False
    if verified:
        binding_ok = _browser_binding_is_current(result, cycle, render, html_sha256, render_file, claimed)
    elif claimed:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: %s claim PASS while browser_verified is false" % ", ".join(claimed),
            file=render_file,
            field="features",
        )
    if claimed and status != "APPLIED":
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: browser_evidence_status is %r while %s claim PASS"
            % (status, ", ".join(claimed)),
            file=render_file,
            field="browser_evidence_status",
        )
    if claimed and execution != "STATIC_AND_BROWSER":
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: execution is %r while %s claim PASS" % (execution, ", ".join(claimed)),
            file=render_file,
            field="execution",
        )
    if policy.get("browser_test_requirement") == "REQUIRED" and claimed and not (verified and binding_ok):
        add_error(
            result,
            "G4_BROWSER_NOT_EXECUTED: the policy requires a browser run bound to the current page",
            file=render_file,
            field="browser_verified",
        )


def _browser_binding_is_current(
    result: dict,
    cycle,
    render: dict,
    html_sha256: str,
    render_file: str,
    claimed: list[str],
) -> bool:
    """Re-read the evidence file so a hand-edited report cannot fake a run."""
    from roadmap_checks import records

    binding = _as_dict(render.get("browser_evidence_file"))
    path_value = binding.get("path")
    if not isinstance(path_value, str) or not path_value:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_MISSING: the render report does not bind a browser evidence file",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    target = (cycle.path / path_value).resolve() if is_safe_relpath(path_value) else None
    if target is None or not target.is_relative_to(cycle.path.resolve()) or not target.is_file():
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_MISSING: %s does not exist" % path_value,
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    try:
        evidence, raw = read_json_strict(target)
    except InputError as exc:
        add_error(result, "G4_BROWSER_EVIDENCE_INVALID: %s" % exc, file=render_file, field="browser_evidence_file")
        return False
    if raw.sha256 != binding.get("sha256") or raw.size != binding.get("bytes"):
        add_error(result, "G4_BROWSER_EVIDENCE_FILE_STALE", file=render_file, field="browser_evidence_file")
        return False
    if not isinstance(evidence, dict):
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INVALID: the evidence file must be a JSON object",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    if not valid_checked_at(evidence.get("checked_at")):
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INVALID: checked_at must be an ISO-8601 string",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    if evidence.get("html_sha256") != html_sha256:
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_STALE: the evidence does not bind the current page",
            file=render_file,
            field="browser_evidence_file",
        )
        return False
    evidence_features = _as_dict(evidence.get("features"))
    for feature in claimed:
        if evidence_features.get(feature) != "PASS":
            add_error(
                result,
                "G4_BROWSER_EVIDENCE_INCONSISTENT: %s is not recorded as PASS in the evidence file" % feature,
                file=render_file,
                field="features",
            )
            return False
    from web_evidence import browser_problem

    historical_compat = resolve_html_path(cycle)[1] or (frozen_release_reason(cycle) is not None)
    problem = browser_problem(
        evidence,
        cycle.text.get("map"),
        records(cycle, "architecture", "nodes"),
        historical=historical_compat,
    )
    if any(
        status != evidence_features.get(key)
        for key, status in _as_dict(render.get("features")).items()
        if key in evidence_features
    ):
        problem = "feature summary differs from browser observations"
    if problem or ("browser_evidence" in render and render["browser_evidence"] != evidence):
        add_error(
            result,
            "G4_BROWSER_EVIDENCE_INCONSISTENT: " + (problem or "embedded evidence differs"),
            file=render_file,
            field="browser_evidence",
        )
        return False
    return True


def _require_degradation_confirmation(
    result: dict,
    cycle,
    html_sha256: str,
    features: list[str],
    policy: dict,
    render_file: str,
) -> None:
    """Acceptance of a degraded page needs a recorded, specific user decision."""
    path = cycle.path / _CYCLE_VALIDATION / DEGRADATION_FILE
    listed = ", ".join(features)
    if not path.is_file():
        add_error(result, "G4_DEGRADATION_CONFIRMATION_MISSING: %s" % listed, file=render_file, field="features")
        return
    try:
        confirmation, _ = read_json_strict(path)
    except InputError as exc:
        add_error(result, "G4_DEGRADATION_NOT_CONFIRMED: %s" % exc, file=render_file, field="features")
        return
    if not isinstance(confirmation, dict):
        add_error(
            result,
            "G4_DEGRADATION_NOT_CONFIRMED: confirmation is not a JSON object",
            file=render_file,
            field="features",
        )
        return
    if confirmation.get("decision") != "ACCEPTED" or confirmation.get("confirmed_by") != "USER":
        add_error(result, "G4_DEGRADATION_NOT_CONFIRMED: decision must be ACCEPTED by USER", file=render_file, field="decision")
    if confirmation.get("html_sha256") != html_sha256:
        add_error(result, "G4_DEGRADATION_STALE: the confirmation does not bind this page", file=render_file, field="html_sha256")
    confirmed = set(_as_list(confirmation.get("features")))
    uncovered = [feature for feature in features if feature not in confirmed]
    if uncovered:
        add_error(
            result,
            "G4_DEGRADATION_NOT_CONFIRMED: %s has no recorded user confirmation" % ", ".join(uncovered),
            file=render_file,
            field="features",
        )
    allowed = set(_as_list(policy.get("allowed_degradations")))
    if any(feature in BROWSER_FEATURES for feature in features) and "BROWSER_NOT_EXECUTED" not in allowed:
        add_error(
            result,
            "G4_DEGRADATION_NOT_ALLOWED_BY_POLICY: BROWSER_NOT_EXECUTED is not an allowed degradation",
            file=render_file,
            field="features",
        )


def _read_validation(cycle, name: str) -> dict | None:
    path = cycle.path / _CYCLE_VALIDATION / name
    if not path.is_file():
        return None
    value, _ = read_json_strict(path)
    return value
