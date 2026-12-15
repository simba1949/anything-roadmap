"""Regression tests for Markdown, HTML rendering, verify_render, and check_navigation (Items 8, 9, 10)."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

import roadmap_document as rd
import roadmap_html as rh
import roadmap_markdown as rmd
import roadmap_runtime as rt
import verify_render as vr


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _sample_cycle(tmp_path: Path, *, crlf: bool = False, active: bool = False, extra_kp_body: str = "") -> tuple[Path, Path]:
    if active:
        project_root = tmp_path / "proj"
        cycle_dir = project_root / "releases" / "releases-0.0.1"
        _write_json(
            project_root / "project.json",
            {
                "schema_version": "1.0",
                "project_id": "html-demo",
                "slug": "html-demo",
                "title": "HTML Demo",
                "releases_index": "releases/index.json",
                "release_layout": "versioned",
                "release_version": "0.0.1",
                "created_at": "2026-12-14T00:00:00+08:00",
            },
        )
        _write_json(
            project_root / "releases" / "index.json",
            {
                "schema_version": "1.0",
                "cycles": [
                    {
                        "release_version": "0.0.1",
                        "status": "ACTIVE",
                        "path": "releases-0.0.1",
                    }
                ],
            },
        )
    else:
        cycle_dir = tmp_path / "cycle"
    cycle_dir.mkdir(parents=True, exist_ok=True)
    policy = json.loads((rt.TEMPLATE_DIR / "quality-policy.lite.json").read_text(encoding="utf-8"))
    _write_json(cycle_dir / "quality-policy.json", policy)
    policy_sha = rt.sha256_file(cycle_dir / "quality-policy.json")

    req_payload = {
        "schema_version": "1.0",
        "requirements_id": "req-1",
        "project_id": "html-demo",
        "title": "HTML Demo",
        "learning_object_type": "domain",
        "learner_background": "Dev",
        "goals": ["Test HTML"],
        "depth": "basic",
        "target_version": "1.0",
        "as_of_date": "2026-12-14",
        "language": "zh-CN",
        "time_budget_hours": 10,
        "estimated_work": "10h",
        "scope_tier": "Lite",
        "execution_mode": "PRODUCTION",
        "included_scope": [{"scope_id": "sc-1", "description": "Core", "required": True}],
        "excluded_scope": [],
    }
    req = {
        **req_payload,
        "confirmation": {
            "kind": "USER",
            "decision": "ACCEPTED",
            "actor": "tester",
            "text": "ok",
            "confirmed_at": "2026-12-14T00:00:00+08:00",
            "evidence_ref": "confirm.txt",
            "input_hashes": {
                "requirements_payload_sha256": rt.requirements_payload_sha256(req_payload),
                "quality_policy_sha256": policy_sha,
            },
        },
    }
    _write_json(cycle_dir / "00-requirements/requirements.json", req)
    req_sha = rt.sha256_file(cycle_dir / "00-requirements/requirements.json")

    nodes: list[dict[str, Any]] = [
        {
            "id": "mod.1",
            "type": "module",
            "title": "Module 1",
            "parent_id": None,
            "priority": "core",
            "child_ids": ["kp.1"],
            "prerequisites": [],
            "related_nodes": [],
            "scope_ids": ["sc-1"],
            "learning_outcomes": ["Mod outcome"],
        },
        {
            "id": "kp.1",
            "type": "knowledge_point",
            "title": "Point 1",
            "parent_id": "mod.1",
            "priority": "core",
            "child_ids": [],
            "prerequisites": [],
            "related_nodes": [],
            "scope_ids": ["sc-1"],
            "learning_outcomes": ["KP outcome"],
            "selection_rationale": "Core KP",
            "practice_tasks": [{"task": "Practice", "rubric": "Pass"}],
        },
    ]
    arch = {
        "schema_version": "1.0",
        "architecture_id": "arch-1",
        "architecture_version": "1.0",
        "requirements_sha256": req_sha,
        "nodes": nodes,
    }
    _write_json(cycle_dir / "03-architecture/learning-architecture.json", arch)
    arch_sha = rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json")

    _write_json(
        cycle_dir / "02-evidence/evidence-ledger.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-html", "execution_mode": "PRODUCTION", "evidence": []},
    )
    _write_json(
        cycle_dir / "02-evidence/claims-registry.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-html",
            "execution_mode": "PRODUCTION",
            "claims": [
                {
                    "claim_id": "CLM-1",
                    "node_id": "kp.1",
                    "claim_text": "Regex digit pattern works reliably.",
                    "criticality": "core",
                    "verification_mode": "LIVE_ORIGINAL",
                    "verification_status": "VERIFIED",
                    "evidence_ids": [],
                }
            ],
        },
    )
    _write_json(
        cycle_dir / "02-evidence/research-gap-register.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-html", "gaps": []},
    )

    fm = {
        "schema_version": "1.0",
        "map_id": "map-1",
        "map_version": "1.0",
        "title": "HTML Demo",
        "learning_object_type": "domain",
        "scope_level": "lite",
        "language": "zh-CN",
        "requirements_id": "req-1",
        "requirements_sha256": req_sha,
        "architecture_id": "arch-1",
        "architecture_sha256": arch_sha,
    }
    mod_meta: dict[str, Any] = {**nodes[0], "evidence_ids": [], "claim_ids": []}
    kp_meta: dict[str, Any] = {**nodes[1], "evidence_ids": [], "claim_ids": ["CLM-1"]}
    md_text = (
        "---\n" + json.dumps(fm, ensure_ascii=False, indent=2) + "\n---\n\n"
        "# Module 1\n```roadmap-node\n" + json.dumps(mod_meta, ensure_ascii=False, indent=2) + "\n```\n\n"
        "模块导读包含 **[`code_link`](https://en.wikipedia.org/wiki/Python_(programming_language))** 与 [内链](#node-kp.1)。\n\n"
        "## Point 1\n```roadmap-node\n" + json.dumps(kp_meta, ensure_ascii=False, indent=2) + "\n```\n\n"
        "**概念**\n\n"
        "重点关注 **`regex_code`** 与表格：\n\n"
        "| 符号 | 示例 | 说明 |\n"
        "| --- | --- | --- |\n"
        "| \\d+ | C:\\Users\\demo\\a.py | 竖线转义 a\\|b |\n\n"
        "#### 练习与延展\n\n"
        "这段练习不应混入 concise 切片。\n\n"
        + extra_kp_body
        + "> [!CLAIM:CLM-1]\n"
        "> Regex digit pattern works reliably.\n"
    )
    if crlf:
        md_text = md_text.replace("\n", "\r\n")
    map_path = cycle_dir / "04-learning-map/learning-map.md"
    map_path.parent.mkdir(parents=True, exist_ok=True)
    map_path.write_bytes(md_text.encode("utf-8"))

    doc = rd.parse_learning_map(map_path)
    html_text = rh.render_html(
        doc,
        req,
        policy,
        None,
        built_at="2026-12-14T00:00:00+08:00",
        evidence=json.loads((cycle_dir / "02-evidence/evidence-ledger.json").read_text(encoding="utf-8")),
        claims_registry=json.loads((cycle_dir / "02-evidence/claims-registry.json").read_text(encoding="utf-8")),
        scope_disposition=None,
    )
    html_path = cycle_dir / "HTML Demo系统化学习图谱.html"
    html_path.write_bytes(html_text.encode("utf-8"))
    return cycle_dir, html_path


def test_shared_markdown_table_links_and_inline_counts(tmp_path: Path) -> None:
    assert rmd.split_table_row(r"| \d+ | C:\Users\a | x\|y |") == [r"\d+", r"C:\Users\a", "x|y"]
    assert rmd.count_inline_markdown("**`code`** and [`link`](https://example.com/a_(b)) and [n](#node-kp.1)") == {
        "strong": 1,
        "links": 2,
        "inline_code": 2,
    }

    cycle_dir, html_path = _sample_cycle(tmp_path)
    html_text = html_path.read_text(encoding="utf-8")
    assert r"\d+" in html_text
    assert r"C:\Users\demo\a.py" in html_text
    assert "x|y" not in html_text and "a|b" in html_text
    assert 'href="https://en.wikipedia.org/wiki/Python_(programming_language)"' in html_text
    assert 'href="#node-kp.1"' in html_text
    assert "<strong><code>regex_code</code></strong>" in html_text

    report_path = tmp_path / "render-report.json"
    code = vr.main(["--cycle", str(cycle_dir), "--html", str(html_path), "--output", str(report_path)])
    assert code == 0
    rep = json.loads(report_path.read_text(encoding="utf-8"))
    assert rep["ok"] is True
    assert rep["data"]["markdown_render_counts"]["mismatches"] == []


def test_verify_render_rejects_data_text_shell_and_out_of_scope_claim(tmp_path: Path) -> None:
    cycle_1, html_1 = _sample_cycle(tmp_path / "case1")
    html_text = html_1.read_text(encoding="utf-8")

    # 1) Non-empty data-text inside node-body must fail even if visible text exists
    html_1.write_bytes(html_text.replace('<div class="node-body">', '<div class="node-body" data-text="shell">', 1).encode("utf-8"))
    out_shell = tmp_path / "shell-report.json"
    assert vr.main(["--cycle", str(cycle_1), "--html", str(html_1), "--output", str(out_shell)]) == 1
    rep_shell = json.loads(out_shell.read_text(encoding="utf-8"))
    assert any("RENDER_DATA_TEXT_SHELL" in e["condition"] for e in rep_shell["errors"])

    # 2) Claim text moved outside li[data-claim-id] must fail RENDER_CLAIM_TEXT_MISSING
    cycle_2, html_2 = _sample_cycle(tmp_path / "case2")
    claim_text = "Regex digit pattern works reliably."
    assert claim_text in html_text
    moved_text = html_text.replace(claim_text, "", 1).replace(
        '<li class="claim" data-claim-id="CLM-1"',
        f'<p>{claim_text}</p><li class="claim" data-claim-id="CLM-1"',
        1,
    )
    html_2.write_bytes(moved_text.encode("utf-8"))
    out_moved = tmp_path / "moved-report.json"
    assert vr.main(["--cycle", str(cycle_2), "--html", str(html_2), "--output", str(out_moved)]) == 1
    rep = json.loads(out_moved.read_text(encoding="utf-8"))
    assert any("RENDER_CLAIM_TEXT_MISSING" in e["condition"] for e in rep["errors"])

    # 3) Claim placed in wrong <article> or outside <article> must fail RENDER_CLAIM_CONTAINER_MISMATCH
    claim_match = re.search(r'<li class="claim" data-claim-id="CLM-1"[^>]*>.*?</li>', html_text)
    assert claim_match is not None
    claim_li = claim_match.group(0)

    cycle_wrong_art, html_wrong_art = _sample_cycle(tmp_path / "case_wrong_art")
    wrong_art_html = html_text.replace(claim_li, "", 1).replace(
        '<div class="node-body">',
        '<div class="node-body"><ul class="claims">' + claim_li + "</ul>",
        1,
    )
    html_wrong_art.write_bytes(wrong_art_html.encode("utf-8"))
    out_wrong_art = tmp_path / "wrong-art-report.json"
    assert vr.main(["--cycle", str(cycle_wrong_art), "--html", str(html_wrong_art), "--output", str(out_wrong_art)]) == 1
    rep_wrong_art = json.loads(out_wrong_art.read_text(encoding="utf-8"))
    assert any("RENDER_CLAIM_CONTAINER_MISMATCH" in e["condition"] for e in rep_wrong_art["errors"])

    cycle_outside, html_outside = _sample_cycle(tmp_path / "case_outside")
    outside_html = html_text.replace(claim_li, "", 1).replace(
        "</main>",
        '<ul class="claims">' + claim_li + "</ul></main>",
        1,
    )
    html_outside.write_bytes(outside_html.encode("utf-8"))
    out_outside = tmp_path / "outside-report.json"
    assert vr.main(["--cycle", str(cycle_outside), "--html", str(html_outside), "--output", str(out_outside)]) == 1
    rep_outside = json.loads(out_outside.read_text(encoding="utf-8"))
    assert any("RENDER_CLAIM_CONTAINER_MISMATCH" in e["condition"] for e in rep_outside["errors"])


def test_verify_render_csp_and_runtime_script_strict_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hist_js = "/* historical runtime v1 */"
    hist_hash = hashlib.sha256(hist_js.encode("utf-8")).hexdigest().upper()
    hist_csp = vr._csp_for_script_hex(hist_hash)
    legacy_js = "/* legacy runtime v0 */"
    legacy_hash = hashlib.sha256(legacy_js.encode("utf-8")).hexdigest().upper()
    other_csp = vr._csp_for_script_hex("0" * 64)

    monkeypatch.setattr(vr, "EXPORT_RUNTIME_HASHES", frozenset({hist_hash, vr.RUNTIME_SCRIPT_SHA256}))
    monkeypatch.setattr(vr, "LEGACY_RUNTIME_SCRIPT_SHA256", legacy_hash)

    # 1) Historical cycle: matching script hash + CSP passes; any mismatch fails
    cycle_hist, html_hist = _sample_cycle(tmp_path / "hist_ok", active=False)
    base_html = html_hist.read_text(encoding="utf-8")
    assert rh.SCRIPT in base_html
    assert rh._attr(vr.EXPECTED_CSP) in base_html

    hist_ok_html = base_html.replace(rh.SCRIPT, hist_js, 1).replace(rh._attr(vr.EXPECTED_CSP), rh._attr(hist_csp), 1)
    html_hist.write_bytes(hist_ok_html.encode("utf-8"))
    out_hist_ok = tmp_path / "hist-ok.json"
    assert vr.main(["--cycle", str(cycle_hist), "--html", str(html_hist), "--output", str(out_hist_ok)]) == 0

    # Mix historical script A with current/legacy/other CSP -> must fail RENDER_CSP_CONTRACT_INVALID
    for bad_csp in (vr.EXPECTED_CSP, vr.LEGACY_CSP, other_csp):
        html_hist.write_bytes(hist_ok_html.replace(rh._attr(hist_csp), rh._attr(bad_csp), 1).encode("utf-8"))
        out_bad = tmp_path / "hist-bad.json"
        assert vr.main(["--cycle", str(cycle_hist), "--html", str(html_hist), "--output", str(out_bad)]) == 1
        rep_bad = json.loads(out_bad.read_text(encoding="utf-8"))
        assert any("RENDER_CSP_CONTRACT_INVALID" in e["condition"] for e in rep_bad["errors"])

    # Historical LEGACY_RUNTIME_SCRIPT_SHA256 + LEGACY_CSP passes (pre-derived-exports payload); + hist_csp fails
    payload_match = re.search(
        r'(<script[^>]*id="learning-map-source"[^>]*>)(.*?)(</script>)',
        base_html,
        re.DOTALL,
    )
    assert payload_match is not None
    legacy_payload = json.loads(payload_match.group(2))
    legacy_payload.pop("downloads", None)
    legacy_payload_json = json.dumps(legacy_payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    legacy_ok_html = (
        base_html[: payload_match.start(2)]
        + legacy_payload_json
        + base_html[payload_match.end(2) :]
    ).replace(rh.SCRIPT, legacy_js, 1).replace(rh._attr(vr.EXPECTED_CSP), rh._attr(vr.LEGACY_CSP), 1)
    html_hist.write_bytes(legacy_ok_html.encode("utf-8"))
    assert vr.main(["--cycle", str(cycle_hist), "--html", str(html_hist), "--output", str(out_hist_ok)]) == 0
    html_hist.write_bytes(legacy_ok_html.replace(rh._attr(vr.LEGACY_CSP), rh._attr(hist_csp), 1).encode("utf-8"))
    assert vr.main(["--cycle", str(cycle_hist), "--html", str(html_hist), "--output", str(out_hist_ok)]) == 1

    # 2) Active cycle: current script + EXPECTED_CSP passes, historical script+CSP is rejected
    cycle_active, html_active = _sample_cycle(tmp_path / "active", active=True)
    out_active = tmp_path / "active-ok.json"
    assert vr.main(["--cycle", str(cycle_active), "--html", str(html_active), "--output", str(out_active)]) == 0

    active_base = html_active.read_text(encoding="utf-8")
    html_active.write_bytes(active_base.replace(rh.SCRIPT, hist_js, 1).replace(rh._attr(vr.EXPECTED_CSP), rh._attr(hist_csp), 1).encode("utf-8"))
    out_active_bad = tmp_path / "active-bad.json"
    assert vr.main(["--cycle", str(cycle_active), "--html", str(html_active), "--output", str(out_active_bad)]) == 1
    rep_active_bad = json.loads(out_active_bad.read_text(encoding="utf-8"))
    assert any("RENDER_RUNTIME_SCRIPT_DIFFERS" in e["condition"] for e in rep_active_bad["errors"])
    assert any("RENDER_CSP_CONTRACT_INVALID" in e["condition"] for e in rep_active_bad["errors"])


def test_malformed_and_unsafe_markdown_urls_and_table_boundaries(tmp_path: Path) -> None:
    for bad_target in (
        "http://",
        "https://",
        "mailto:bad",
        "mailto:javascript:alert(1)",
        "mailto:javascript:alert(1)@example.com",
        "javascript:alert(1)",
        "https://example.com:99999/x",
        "https:\\\\evil.com",
    ):
        assert not rmd.is_allowed_inline_target(bad_target), bad_target
    for good_target in ("https://example.com/a_(b)", "http://127.0.0.1:8080/x", "mailto:user@example.com", "#node-kp.1"):
        assert rmd.is_allowed_inline_target(good_target), good_target

    extra = (
        "无效链接保持纯文本：[bad1](http://) / [bad2](mailto:bad) / "
        "[bad3](mailto:javascript:alert(1)) / [bad4](javascript:alert(1))\n\n"
        "| A | B |\n"
        "| --- | --- |\n"
        "| 1 | 2 |\n"
        "```text\n"
        "| not | table |\n"
        "```\n"
        "| C | D |\n"
        "| --- | --- |\n"
        "| 3 | 4 |\n"
        "#### | Subheading | Pipe |\n\n"
    )
    cycle_dir, html_path = _sample_cycle(tmp_path / "urls_tables", extra_kp_body=extra)
    html_text = html_path.read_text(encoding="utf-8")
    for bad_href in ('href="http://"', 'href="mailto:bad"', 'href="mailto:javascript:alert(1)"', 'href="javascript:alert(1)"'):
        assert bad_href not in html_text
    assert "[bad1](http://)" in html_text
    assert "[bad2](mailto:bad)" in html_text
    assert "[bad3](mailto:javascript:alert(1))" in html_text

    out_report = tmp_path / "url-table-report.json"
    assert vr.main(["--cycle", str(cycle_dir), "--html", str(html_path), "--output", str(out_report)]) == 0
    rep = json.loads(out_report.read_text(encoding="utf-8"))
    assert rep["data"]["markdown_render_counts"]["mismatches"] == []


def test_roadmap_html_rem_dialog_theme_top_level_and_concise_slices(tmp_path: Path) -> None:
    assert "font: 1rem/1.72 var(--sans);" in rh.STYLE
    assert "body { font-size: 0.9375rem; }" in rh.STYLE
    assert "isClickOutsideDialog(nodeDialog, event)" in rh.SCRIPT
    assert "document.documentElement.getAttribute('data-theme')" in rh.SCRIPT

    # Preview timeline includes parent_id is None non-module nodes
    doc = rd.MapDocument(
        file=rt.TextFile(path=tmp_path / "m.md", data=b"", text="", bom=False, newline="\n", trailing_newline=True),
        front_matter={},
        headings=[],
        nodes=[
            rd.NodeEntry(
                node={"id": "top-kp", "type": "knowledge_point", "title": "Top KP", "parent_id": None},
                heading=rd.Heading(level=1, title="Top KP", line=1),
                body=[],
            )
        ],
        claims=[],
        errors=[],
    )
    preview_html = rh._module_timeline(doc.nodes, preview=True)
    assert "top-kp" in preview_html

    # CRLF + #### subheading boundary in derived_downloads concise mode
    cycle_dir, _ = _sample_cycle(tmp_path, crlf=True)
    parsed = rd.parse_learning_map(cycle_dir / "04-learning-map/learning-map.md")
    downloads = rh.derived_downloads(parsed, {"web_exports": {"knowledge_base": ["concise"]}}, "HTML Demo")
    import base64
    import io
    import zipfile
    zip_bytes = base64.b64decode(downloads["knowledge-base"][0]["data"])
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        content = zf.read(zf.namelist()[0]).decode("utf-8")
    assert "\r" not in content
    assert "**概念**" in content
    assert "这段练习不应混入 concise 切片" not in content


def test_check_navigation_mjs_syntax_and_selectors() -> None:
    mjs = Path(__file__).resolve().parents[1] / "skills/anything-roadmap/scripts/check_navigation.mjs"
    text = mjs.read_text(encoding="utf-8")
    assert "CSS.escape" in text
    assert "--source" in text
    assert 'await key("Escape", "Escape", 27);' in text
    assert 'await key("k", "KeyK", 75, 2);' in text
    assert '#search-input").focus()' not in text
    if shutil.which("node"):
        proc = subprocess.run(["node", "--check", str(mjs)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        for bad_args in (
            ["a.html", "chrome.exe", "out", "--source"],
            ["a.html", "chrome.exe", "out", "--source", ""],
            ["a.html", "chrome.exe", "out", "--source="],
            ["a.html", "chrome.exe", "out", "--unknown-flag"],
        ):
            bad_proc = subprocess.run(["node", str(mjs), *bad_args], capture_output=True, text=True)
            assert bad_proc.returncode == 2, (bad_args, bad_proc.returncode, bad_proc.stderr)
