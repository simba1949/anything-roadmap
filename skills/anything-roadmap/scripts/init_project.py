#!/usr/bin/env python3
"""Create a project and its first release cycle after G1 has passed.

Writes exactly the files that belong to the control entry point: project.json,
releases/index.json, the cycle tree, an initial manifest and workflow-state.
It refuses to overwrite an existing project, cycle or active-cycle slot.
Exit codes: 0 created, 1 contract violated, 2 bad input, 3 missing dependency.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "runtime"))

from roadmap_checks import CYCLE_FILES, calibration_deviation_errors  # noqa: E402
from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    TEMPLATE_DIR,
    RoadmapError,
    SchemaStore,
    Transitions,
    add_error,
    atomic_write_bytes,
    atomic_write_json,
    bind_input,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    normalize_text,
    now_iso,
    next_release_version,
    read_json_strict,
    release_index_path,
    release_version_directory,
    requirements_payload_sha256,
    sha256_bytes,
    sha256_file,
    transaction_id,
    validate_release_version,
)

TRANSITIONS_EVENTS = (
    ("DRAFT_INTAKE", "AWAITING_CONFIRMATION"),
    ("AWAITING_CONFIRMATION", "REQUIREMENT_CONFIRMED"),
    ("REQUIREMENT_CONFIRMED", "PROJECT_INITIALIZED"),
)
EMPTY_DIRECTORIES = ("01-research", "03-architecture", "04-learning-map", "05-review", "06-web", "07-validation")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", required=True, type=Path, help="project root directory (outside this repository)")
    parser.add_argument("--slug", required=True, help="project slug, lowercase words with hyphens")
    parser.add_argument("--title", required=True, help="project title")
    parser.add_argument("--requirements", required=True, type=Path, help="confirmed requirements.json")
    parser.add_argument("--policy", type=Path, help="confirmed quality-policy.json (defaults to the Lite template)")
    parser.add_argument("--parent-cycle", help="parent release cycle id for a change request")
    parser.add_argument(
        "--release-version",
        help="release version (MAJOR.MINOR.PATCH); defaults to the next patch after the highest recorded version",
    )
    parser.add_argument(
        "--archive-active",
        action="store_true",
        help="archive the previous ACTIVE release cycle instead of refusing a second release version",
    )
    parser.add_argument("--archive-reason", help="reason recorded when --archive-active archives the previous cycle")
    parser.add_argument("--output", type=Path, help="write the script_result JSON here")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = new_result("INITIALIZED")
        store = SchemaStore()
        transitions = Transitions()
        project_root = args.project.resolve()

        requirements_value, requirements_file = read_json_strict(args.requirements)
        policy_path = args.policy or (TEMPLATE_DIR / "quality-policy.lite.json")
        policy_bytes = policy_path.read_bytes()
        policy_value, _ = read_json_strict(policy_path)
        for name, value in (("requirements", requirements_value), ("quality-policy", policy_value)):
            bind_input(result, name, requirements_file.path if name == "requirements" else policy_path)
            for message in store.errors(name, value):
                add_error(result, "SCHEMA: %s" % message, file=name)
        check_requirements_gate(result, requirements_value, policy_bytes, policy_value)
        if not result["ok"]:
            return finish(result, output=args.output, code="INIT_FAILED")

        project_file = project_root / "project.json"
        index_path = release_index_path(project_root)
        created_at = now_iso()
        project_root.mkdir(parents=True, exist_ok=True)
        index_path.parent.mkdir(exist_ok=True)
        index = {"schema_version": "1.0", "project_id": args.slug, "active_cycle_id": None, "cycles": []}
        if project_file.is_file():
            existing, _ = read_json_strict(project_file)
            if existing.get("slug") != args.slug:
                raise RoadmapError("project.json belongs to slug %r" % existing.get("slug"))
            if index_path.is_file():
                index, _ = read_json_strict(index_path)
            active_entries = [cycle for cycle in index.get("cycles") or [] if cycle.get("status") == "ACTIVE"]
            if active_entries:
                if not args.archive_active:
                    add_error(
                        result,
                        "INIT_RELEASE_ACTIVE: release cycle %s is still ACTIVE; close it or pass --archive-active before creating another release version"
                        % active_entries[0].get("release_cycle_id"),
                        file="releases",
                        field="active_cycle_id",
                    )
                    return finish(result, output=args.output, code="INIT_FAILED")
                for entry in active_entries:
                    entry["status"] = "ARCHIVED"
                    entry["archived_at"] = created_at
                    entry["archive_reason"] = args.archive_reason or "superseded by a new release version"
                index["active_cycle_id"] = None
        version = (
            validate_release_version(args.release_version)
            if args.release_version is not None
            else next_release_version(index)
        )
        for entry in index.get("cycles") or []:
            if isinstance(entry, dict) and entry.get("release_version") == version:
                add_error(
                    result,
                    "INIT_RELEASE_VERSION_EXISTS: release version %s already exists in %s"
                    % (version, index_path.name),
                    file="releases",
                    field="release_version",
                )
                return finish(result, output=args.output, code="INIT_FAILED")
        cycle_id = "cycle-%02d-%s" % (len(index.get("cycles") or []) + 1, args.slug)
        cycle_root = release_version_directory(project_root, version)
        if cycle_root.exists():
            add_error(
                result,
                "INIT_RELEASE_DIRECTORY_EXISTS: release version directory already exists: %s" % cycle_root,
                file="releases",
                field="release_version",
            )
            return finish(result, output=args.output, code="INIT_FAILED")
        cycle_root.mkdir(parents=True)
        (cycle_root / ".write-lock").write_bytes(b"")
        for name in EMPTY_DIRECTORIES:
            (cycle_root / name).mkdir()
        requirements_bytes = requirements_file.data
        payload_sha = requirements_payload_sha256(requirements_value)
        policy_sha = sha256_bytes(policy_bytes)
        transaction_id_value = transaction_id("init", cycle_id, payload_sha, policy_sha)
        _write_cycle_document(cycle_root, "requirements", requirements_bytes)
        _write_cycle_document(cycle_root, "policy", policy_bytes)
        empty_documents = {
            "evidence": {
                "schema_version": "1.0",
                "release_cycle_id": cycle_id,
                "execution_mode": requirements_value["execution_mode"],
                "evidence": [],
            },
            "claims": {
                "schema_version": "1.0",
                "release_cycle_id": cycle_id,
                "execution_mode": requirements_value["execution_mode"],
                "claims": [],
            },
            "gaps": {"schema_version": "1.0", "release_cycle_id": cycle_id, "gaps": []},
        }
        for name, document in empty_documents.items():
            atomic_write_json(cycle_root / CYCLE_FILES[name], document)

        artifacts = []
        for name, artifact_type, producer in (
            ("requirements", "REQUIREMENTS", "anything-roadmap-intake"),
            ("policy", "POLICY", "anything-roadmap-intake"),
            ("evidence", "EVIDENCE", "anything-roadmap"),
            ("claims", "EVIDENCE", "anything-roadmap"),
            ("gaps", "OTHER", "anything-roadmap"),
        ):
            path = cycle_root / CYCLE_FILES[name]
            artifacts.append(
                {
                    "path": CYCLE_FILES[name],
                    "sha256": sha256_file(path),
                    "bytes": path.stat().st_size,
                    "producer_skill": producer,
                    "registered_at": created_at,
                    "artifact_type": artifact_type,
                }
            )
        manifest = {
            "schema_version": "1.0",
            "release_cycle_id": cycle_id,
            "manifest_version": 1,
            "path_base": "release_cycle",
            "transaction_id": transaction_id_value,
            "artifacts": artifacts,
            "updated_at": created_at,
        }
        atomic_write_json(cycle_root / CYCLE_FILES["manifest"], manifest)
        manifest_sha = sha256_file(cycle_root / CYCLE_FILES["manifest"])

        history = []
        for index_number, (source, target) in enumerate(TRANSITIONS_EVENTS, start=1):
            if not transitions.is_allowed(source, target):
                raise RoadmapError("workflow contract forbids %s -> %s" % (source, target))
            gate_results = {"G1": "PASS"} if index_number >= 2 else {}
            history.append(
                {
                    "event_id": "EV-%03d" % index_number,
                    "from_state": source,
                    "to_state": target,
                    "actor": "anything-roadmap",
                    "occurred_at": created_at,
                    "input_hashes": {"requirements_payload_sha256": payload_sha, "quality_policy_sha256": policy_sha},
                    "gate_results": gate_results,
                    "reason": "G1 confirmed requirement; initialize the release cycle",
                }
            )
        workflow = {
            "schema_version": "1.0",
            "release_cycle_id": cycle_id,
            "current_state": "PROJECT_INITIALIZED",
            "previous_state": "REQUIREMENT_CONFIRMED",
            "resume_state": None,
            "blocked_from_state": None,
            "blocked_reason": None,
            "state_history": history,
            "last_transition": history[-1],
            "manifest_sha256": manifest_sha,
            "transaction_id": transaction_id_value,
            "updated_at": created_at,
        }
        atomic_write_json(cycle_root / CYCLE_FILES["workflow"], workflow)

        project = {
            "project_id": args.slug,
            "slug": args.slug,
            "title": args.title,
            "releases_index": "releases/index.json",
            "release_layout": "versioned",
            "release_version": version,
            "created_at": created_at,
        }
        if not project_file.is_file():
            atomic_write_json(project_file, project)
        index.setdefault("schema_version", "1.0")
        index.setdefault("project_id", args.slug)
        index["cycles"].append(
            {
                "release_cycle_id": cycle_id,
                "release_version": version,
                "parent_cycle_id": args.parent_cycle,
                "path": "releases-%s" % version,
                "status": "ACTIVE",
                "created_at": created_at,
            }
        )
        index["active_cycle_id"] = cycle_id
        atomic_write_json(index_path, index)

        result["data"].update(
            {
                "project": project_root.as_posix(),
                "release_cycle_id": cycle_id,
                "release_version": version,
                "releases_index": index_path.as_posix(),
                "cycle_path": cycle_root.as_posix(),
                "transaction_id": transaction_id_value,
                "artifacts": [artifact["path"] for artifact in artifacts],
            }
        )
        return finish(result, output=args.output, code=None if result["ok"] else "INIT_FAILED")
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=args.output)
    except RoadmapError as error:
        return fail_fast(error)


def check_requirements_gate(
    result: dict,
    requirements: dict,
    policy_bytes: bytes,
    policy: dict | None = None,
) -> None:
    """Apply the G1 confirmation gate before any project byte is written.

    Every diagnostic goes through ``add_error``: that sets ``ok`` to false and
    records a complete error object, so ``main`` refuses with a normal
    ``INIT_FAILED`` script_result before it creates the project tree, the
    manifest or the workflow state.  Asserting the refusal in ``finish`` (or
    relying on the malformed-input fallback) is not enough: by then the cycle
    already exists and the workflow already records ``G1=PASS``.
    """
    if not isinstance(requirements, dict):
        add_error(result, "G1_REQUIREMENTS_NOT_OBJECT", file="requirements", field="confirmation")
        return
    confirmation = requirements.get("confirmation")
    if not isinstance(confirmation, dict):
        confirmation = {}
    if confirmation.get("decision") != "ACCEPTED":
        add_error(
            result,
            "G1_CONFIRMATION_NOT_ACCEPTED",
            file="requirements",
            field="confirmation.decision",
        )
    hashes = confirmation.get("input_hashes")
    if not isinstance(hashes, dict):
        hashes = {}
    if hashes.get("requirements_payload_sha256") != requirements_payload_sha256(requirements):
        add_error(
            result,
            "C01_PAYLOAD_HASH_DIFFERS",
            file="requirements",
            field="confirmation.input_hashes",
        )
    if hashes.get("quality_policy_sha256") != sha256_bytes(policy_bytes):
        add_error(
            result,
            "C01_POLICY_HASH_DIFFERS",
            file="requirements",
            field="confirmation.input_hashes",
        )
    language = requirements.get("language")
    if not normalize_text(language if isinstance(language, str) else ""):
        add_error(result, "G1_LANGUAGE_EMPTY", file="requirements", field="language")
    if isinstance(policy, dict):
        for condition, field in calibration_deviation_errors(requirements, policy):
            add_error(result, condition, file="quality-policy", field=field)


def _write_cycle_document(cycle_root: Path, name: str, data: bytes) -> None:
    path = cycle_root / CYCLE_FILES[name]
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(path, data)


if __name__ == "__main__":
    raise SystemExit(main())
