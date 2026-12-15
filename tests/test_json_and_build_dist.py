"""Regression tests for strict JSON parsers and build_skill_dist --clean safety (Items 3 & 4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import build_skill_dist as bsd
import calibration as cal
import roadmap_runtime as rt


@pytest.mark.parametrize("bad_text", ['{"a": 1, "a": 2}', '{"x": NaN}', '{"x": Infinity}', "\ufeff{}"])
def test_exact_json_rejects_dups_bom_and_nonfinite(tmp_path: Path, bad_text: str) -> None:
    with pytest.raises(rt.DeepContractError):
        rt.loads_exact(bad_text)

    bad_file = tmp_path / "bad.json"
    bad_file.write_bytes(bad_text.encode("utf-8"))
    with pytest.raises(rt.DeepContractError):
        rt.load_json_exact(bad_file)
    with pytest.raises(rt.DeepContractError):
        rt._read_binding_json(bad_file)


@pytest.mark.parametrize("bad_bytes", [b'{"x": NaN}', b'{"x": Infinity}', b'{"x": -Infinity}', b'{"a": 1, "a": 2}', b"\xef\xbb\xbf{}"])
def test_calibration_decode_rejects_nonfinite_dups_and_bom(bad_bytes: bytes) -> None:
    with pytest.raises(ValueError):
        cal.decode(bad_bytes)


@pytest.mark.parametrize(
    "unsafe_rel",
    [".", "skills", "scripts", "docs", "examples", "tests", ".git", "temp", "scripts/sub"],
)
def test_build_skill_dist_protects_repo_dirs(unsafe_rel: str) -> None:
    target = (bsd.REPO_ROOT / unsafe_rel).resolve()
    result = rt.new_result("SKILL_DIST_BUILD_FAILED")
    bsd.build(result, target, clean=True)
    assert not result["ok"]
    assert any("SKILL_DIST_UNSAFE_OUTPUT" in e["condition"] for e in result["errors"])


def test_build_skill_dist_rejects_regular_file_out_and_unsafe_report(tmp_path: Path) -> None:
    regular_file = tmp_path / "not_a_dir.txt"
    regular_file.write_text("keep me", encoding="utf-8")
    code = bsd.main(["--out", str(regular_file), "--clean"])
    assert code == 1
    assert regular_file.read_text(encoding="utf-8") == "keep me"

    out_dir = tmp_path / "dist_out"
    code2 = bsd.main(["--out", str(out_dir), "--output", str(out_dir / "report.json")])
    assert code2 == 1
    assert not (out_dir / "report.json").exists()

    skills_report = bsd.SKILL_SOURCE / "bad-report.json"
    code3 = bsd.main(["--out", str(out_dir), "--output", str(skills_report)])
    assert code3 == 1
    assert not skills_report.exists()


def test_build_skill_dist_positive_and_validate_distribution(tmp_path: Path) -> None:
    import validate_skill_dist as vsd

    dist_dir = tmp_path / "dist_ok"
    build_report = tmp_path / "dist-build-report.json"
    val_report = tmp_path / "dist-val-report.json"

    assert bsd.main(["--out", str(dist_dir), "--clean", "--output", str(build_report)]) == 0
    built = json.loads(build_report.read_text(encoding="utf-8"))
    assert built["ok"] is True
    assert built["code"] == "SKILL_DIST_BUILT"
    assert (dist_dir / "skill-distribution.json").is_file()

    assert vsd.main(["--distribution", str(dist_dir), "--output", str(val_report)]) == 0
    validated = json.loads(val_report.read_text(encoding="utf-8"))
    assert validated["ok"] is True
    assert validated["code"] == "SKILL_DIST_VALID"
