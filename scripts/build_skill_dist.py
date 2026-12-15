#!/usr/bin/env python3
"""Build the candidate Skill distribution source for ``npx skills add <source>``.

The repository keeps the nine skills in ``skills/``; the orchestrator directory
(``skills/anything-roadmap``) also carries the runtime assets the skills need to
actually run: ``scripts/``, ``shared/runtime``, ``shared/schemas``,
``shared/contracts``, ``shared/templates`` and ``docs/specs``.

This tool copies that tree byte for byte into ``--out`` so the installer
discovers exactly the nine skills, validates every copied SKILL.md and records
the exact bytes in a manifest a reviewer can reproduce.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILL_SOURCE = REPO_ROOT / "skills"
RUNTIME_DIR = SKILL_SOURCE / "anything-roadmap" / "shared" / "runtime"
if str(RUNTIME_DIR) not in sys.path:
    sys.path.insert(0, str(RUNTIME_DIR))
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

from roadmap_runtime import (  # noqa: E402
    MALFORMED_INPUT_EXCEPTIONS,
    RoadmapError,
    add_error,
    add_warning,
    bind_input,
    dump_json_text,
    fail_fast,
    fail_malformed,
    finish,
    new_result,
    now_iso,
    sha256_file,
)
from validate_skill_dist import (  # noqa: E402
    EXPECTED_SKILLS,
    run_validation,
)

ORCHESTRATOR = "anything-roadmap"
MANIFEST_NAME = "skill-distribution.json"
GENERATOR_ID = "anything-roadmap/skill-dist v2"

SKIP_NAMES = {"__pycache__", ".pytest_cache"}


def available_skills(result: Dict[str, Any]) -> List[str]:
    """Return the skill directories present in the repository source tree."""

    if not SKILL_SOURCE.is_dir():
        add_error(
            result,
            "SKILL_DIST_SOURCE_MISSING: %s is not a directory" % SKILL_SOURCE,
            file="skills",
        )
        return []
    names = [
        entry.name
        for entry in sorted(SKILL_SOURCE.iterdir(), key=lambda item: item.name)
        if (entry / "SKILL.md").is_file()
    ]
    missing = [name for name in EXPECTED_SKILLS if name not in names]
    if missing:
        add_error(
            result,
            "SKILL_DIST_EXPECTED_SKILL_MISSING: %s" % ", ".join(missing),
            file="skills",
        )
    unexpected = [name for name in names if name not in EXPECTED_SKILLS]
    if unexpected:
        add_error(
            result,
            "SKILL_DIST_UNEXPECTED_SKILL: %s is not one of the nine skills"
            % ", ".join(unexpected),
            file="skills",
        )
    return [name for name in names if name in EXPECTED_SKILLS]


def iter_files(root: Path) -> List[Path]:
    """Return every regular file under ``root`` in deterministic order."""

    files = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_NAMES for part in path.relative_to(root).parts):
            continue
        files.append(path)
    return files


def build(result: Dict[str, Any], out: Path, clean: bool) -> None:
    skills = available_skills(result)
    if result["errors"]:
        return

    probe = new_result("SKILL_DIST_SOURCE_INVALID")
    run_validation(
        probe,
        mode="development",
        root=SKILL_SOURCE,
        tool_root=SKILL_SOURCE / ORCHESTRATOR,
        forbid_paths=[],
    )
    if probe["errors"]:
        for error in probe["errors"]:
            add_error(
                result,
                "SKILL_DIST_SOURCE_INVALID: %s" % error.get("condition", "unknown"),
                file=error.get("file") or "skills",
            )
        return

    repo_root = REPO_ROOT.resolve()
    temp_root = (repo_root / "temp").resolve()
    resolved_out = out.resolve()
    protected_dirs = [
        SKILL_SOURCE.resolve(),
        (repo_root / "scripts").resolve(),
        (repo_root / "docs").resolve(),
        (repo_root / "examples").resolve(),
        (repo_root / "tests").resolve(),
        (repo_root / ".git").resolve(),
    ]
    unsafe_reason: Optional[str] = None
    if resolved_out == repo_root or resolved_out in repo_root.parents:
        unsafe_reason = "SKILL_DIST_UNSAFE_OUTPUT: %s overlaps repository root %s" % (resolved_out, repo_root)
    if unsafe_reason is None:
        for protected in protected_dirs:
            if resolved_out == protected or resolved_out in protected.parents or protected in resolved_out.parents:
                unsafe_reason = "SKILL_DIST_UNSAFE_OUTPUT: %s overlaps protected path %s" % (resolved_out, protected)
                break
    if unsafe_reason is None and repo_root in resolved_out.parents:
        if resolved_out == temp_root or temp_root not in resolved_out.parents:
            unsafe_reason = (
                "SKILL_DIST_UNSAFE_OUTPUT: repository outputs must stay inside %s (got %s)"
                % (temp_root, resolved_out)
            )
    if unsafe_reason is not None:
        add_error(result, unsafe_reason, file=str(out))
        return
    if out.exists() and not out.is_dir():
        add_error(
            result,
            "SKILL_DIST_INVALID_OUTPUT: %s exists and is not a directory" % out,
            file=str(out),
        )
        return
    if out.exists() and any(out.iterdir()):
        if not clean:
            add_error(
                result,
                "SKILL_DIST_OUTPUT_EXISTS: %s is not empty; pass --clean to replace it" % out,
                file=str(out),
            )
            return
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    files: List[Dict[str, Any]] = []
    total_bytes = 0
    for source_file in iter_files(SKILL_SOURCE):
        relative = source_file.relative_to(SKILL_SOURCE).as_posix()
        target = out / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, target)
        digest = sha256_file(target)
        size = target.stat().st_size
        files.append({"path": relative, "sha256": digest, "bytes": size})
        total_bytes += size

    manifest_skills: List[Dict[str, Any]] = []
    for name in skills:
        copied_skill = out / name / "SKILL.md"
        manifest_skills.append(
            {
                "name": name,
                "skill_md": {
                    "sha256": sha256_file(copied_skill),
                    "bytes": copied_skill.stat().st_size,
                },
            }
        )

    output_probe = new_result("SKILL_DIST_OUTPUT_INVALID")
    run_validation(
        output_probe,
        mode="distribution",
        root=out,
        tool_root=out / ORCHESTRATOR,
        forbid_paths=[],
    )
    if output_probe["errors"]:
        for error in output_probe["errors"]:
            add_error(
                result,
                "SKILL_DIST_OUTPUT_INVALID: %s" % error.get("condition", "unknown"),
                file=error.get("file") or str(out),
            )
        return

    digest_lines = [
        "%s:%s" % (entry["path"], entry["sha256"])
        for entry in sorted(files, key=lambda item: item["path"])
    ]
    distribution_sha256 = hashlib.sha256("\n".join(digest_lines).encode("utf-8")).hexdigest()

    manifest = {
        "schema_version": "1.0",
        "generator": GENERATOR_ID,
        "generated_at": now_iso(),
        "source": {
            "repository": "anything-roadmap",
            "skills_directory": "skills",
            "tool_root": "skills/anything-roadmap",
        },
        "distribution": {
            "root": ".",
            "orchestrator_skill": ORCHESTRATOR,
            "skills": len(manifest_skills),
            "files": len(files),
            "bytes": total_bytes,
            "distribution_sha256": distribution_sha256,
        },
        "skills": sorted(manifest_skills, key=lambda item: item["name"]),
        "files": sorted(files, key=lambda item: item["path"]),
        "notes": [
            "Every file is copied byte for byte from skills/; nothing is generated here.",
            "The installer copies each skill directory recursively, so the orchestrator "
            "directory carries the scripts, runtime, schemas, contracts, templates and specs.",
            "Do not add a root SKILL.md to this tree: the installer would treat the whole "
            "source as a single skill.",
        ],
    }
    (out / MANIFEST_NAME).write_text(dump_json_text(manifest), encoding="utf-8", newline="\n")

    copied_assets = sum(1 for entry in files if str(entry["path"]).startswith(ORCHESTRATOR + "/"))
    result["data"].update(
        {
            "source_root": str(SKILL_SOURCE),
            "distribution_root": str(out),
            "skills": [skill["name"] for skill in manifest_skills],
            "files": len(files),
            "orchestrator_files": copied_assets,
            "bytes": total_bytes,
            "distribution_sha256": distribution_sha256,
            "manifest": str(out / MANIFEST_NAME),
        }
    )
    result["code"] = "SKILL_DIST_BUILT"
    add_warning(
        result,
        "The generated tree is a static distribution source; installation and host loading "
        "still have to be verified with npx skills add and a fresh host session.",
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="output directory for the distribution")
    parser.add_argument(
        "--clean", action="store_true", help="replace the output directory if it is not empty"
    )
    parser.add_argument("--output", help="write the result JSON to this path")
    args = parser.parse_args(argv)

    result = new_result("SKILL_DIST_BUILD_FAILED")
    output = Path(args.output) if args.output else None
    try:
        out = Path(args.out).resolve()
        if output is not None:
            resolved_output = output.resolve()
            resolved_skills = SKILL_SOURCE.resolve()
            if (
                resolved_output == out
                or out in resolved_output.parents
                or resolved_output == resolved_skills
                or resolved_skills in resolved_output.parents
            ):
                add_error(
                    result,
                    "SKILL_DIST_UNSAFE_REPORT_PATH: --output %s must not be inside --out or skills/"
                    % output,
                    file=str(output),
                )
                return finish(result, output=None)
        bind_input(result, "skills_source", SKILL_SOURCE)
        build(result, out, args.clean)
        return finish(result, output=output)
    except RoadmapError as error:
        return fail_fast(error)
    except MALFORMED_INPUT_EXCEPTIONS as error:
        return fail_malformed(error, output=output)


if __name__ == "__main__":
    sys.exit(main())
