"""Round 2 regression tests covering HTML workbench UX, schemas, hardening, and cleanup."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

import build_html as bh
import contract_validator as cv
import roadmap_checks as checks
import roadmap_document as rd
import roadmap_html as rh
import roadmap_runtime as rt
import roadmap_web_gate as rwg
import update_state as us
import verify_export as ve
import verify_render as vr


ROUND1_SCRIPT_SHA256 = "1F4CC86CFBF30B7CFCDD522ACD07EFA958C2F59C8BA5FA52CA4BFA26FEEF31BC"


def _write_json(path: Path, payload: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _find_chrome() -> str | None:
    for candidate in (
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def _build_three_level_cycle(
    tmp_path: Path,
    *,
    active: bool = True,
    cr_only_map: bool = False,
    include_charter: bool = True,
    nested_fence_examples: bool = False,
) -> tuple[Path, Path, Path]:
    project_root = tmp_path / "proj"
    cycle_dir = project_root / "releases" / "releases-0.0.1" if active else tmp_path / "hist_cycle"
    cycle_dir.mkdir(parents=True, exist_ok=True)
    if active:
        _write_json(
            project_root / "project.json",
            {
                "schema_version": "1.0",
                "project_id": "r2-demo",
                "slug": "r2-demo",
                "title": "Round 2 Demo",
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
                "project_id": "r2-demo",
                "active_cycle_id": "cycle-01-r2",
                "cycles": [
                    {
                        "release_cycle_id": "cycle-01-r2",
                        "release_version": "0.0.1",
                        "parent_cycle_id": None,
                        "status": "ACTIVE",
                        "path": "releases-0.0.1",
                        "created_at": "2026-12-14T00:00:00+08:00",
                    }
                ],
            },
        )

    policy = json.loads((rt.TEMPLATE_DIR / "quality-policy.lite.json").read_text(encoding="utf-8"))
    _write_json(cycle_dir / "quality-policy.json", policy)
    policy_sha = rt.sha256_file(cycle_dir / "quality-policy.json")

    req_payload = {
        "schema_version": "1.0",
        "requirements_id": "req-r2",
        "project_id": "r2-demo",
        "title": "Round 2 Demo",
        "learning_object_type": "domain",
        "learner_background": "Dev",
        "goals": ["Verify Round 2 closed loop"],
        "depth": "basic",
        "target_version": "1.0",
        "as_of_date": "2026-12-14",
        "language": "zh-CN",
        "time_budget_hours": 4,
        "estimated_work": "4h",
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
            "title": "Module One",
            "parent_id": None,
            "priority": "core",
            "child_ids": ["topic.1"],
            "prerequisites": [],
            "related_nodes": [],
            "scope_ids": ["sc-1"],
            "learning_outcomes": ["Understand Module One"],
        },
        {
            "id": "topic.1",
            "type": "topic",
            "title": "Topic One",
            "parent_id": "mod.1",
            "priority": "core",
            "child_ids": ["kp.1"],
            "prerequisites": [],
            "related_nodes": [],
            "scope_ids": ["sc-1"],
            "learning_outcomes": ["Understand Topic One"],
        },
        {
            "id": "kp.1",
            "type": "knowledge_point",
            "title": "Point One",
            "parent_id": "topic.1",
            "priority": "core",
            "child_ids": [],
            "prerequisites": [],
            "related_nodes": [],
            "scope_ids": ["sc-1"],
            "learning_outcomes": ["Master Point One"],
            **(
                {
                    "selection_rationale": "High leverage core point",
                    "diagnostic_check": "Can you explain X before reading?",
                    "practice_tasks": [
                        {"task": "Write sample code", "rubric": "Passes test", "remediation_node_ids": ["topic.1"]}
                    ],
                    "transfer_task": "Apply X to another domain",
                    "review_checkpoints": ["Review after 24h"],
                }
                if include_charter
                else {}
            ),
        },
    ]
    arch = {
        "schema_version": "1.0",
        "architecture_id": "arch-r2",
        "architecture_version": "1.0",
        "requirements_sha256": req_sha,
        "nodes": nodes,
    }
    _write_json(cycle_dir / "03-architecture/learning-architecture.json", arch)
    arch_sha = rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json")

    _write_json(
        cycle_dir / "02-evidence/evidence-ledger.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-r2",
            "execution_mode": "PRODUCTION",
            "evidence": [
                {
                    "evidence_id": "EV-1",
                    "title": "Official Spec",
                    "author_or_organization": "Org",
                    "source_type": "OFFICIAL_DOC",
                    "url": "https://example.com/spec",
                    "published_at": "2026-01-01",
                    "updated_at": "2026-01-01",
                    "accessed_at": "2026-12-14T00:00:00+08:00",
                    "version": "1.0",
                    "relevant_section": "Sec 1",
                    "authority_level": "PRIMARY",
                    "independence_group": "grp-1",
                    "retrieval_method": "API",
                    "retrieved_content_sha256": "b" * 64,
                    "verification_status": "VERIFIED",
                    "notes": "Verified against official spec",
                }
            ],
        },
    )
    _write_json(
        cycle_dir / "02-evidence/claims-registry.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-r2",
            "execution_mode": "PRODUCTION",
            "claims": [
                {
                    "claim_id": "CLM-1",
                    "node_id": "kp.1",
                    "claim_text": "Point One verified invariant holds.",
                    "criticality": "core",
                    "verification_mode": "LIVE_ORIGINAL",
                    "verification_status": "VERIFIED",
                    "evidence_ids": ["EV-1"],
                    "verified_at": "2026-12-14T00:00:00+08:00",
                    "verification_assurance_level": "LEVEL_A",
                    "attestation_level": "HOST_LOGGED",
                    "rechecked_sources": [
                        {
                            "evidence_id": "EV-1",
                            "url": "https://example.com/spec",
                            "accessed_at": "2026-12-14T00:00:00+08:00",
                            "retrieved_content_sha256": "b" * 64,
                            "support_location": "Sec 1",
                            "notes": "Confirmed",
                        }
                    ],
                    "verification_notes": "Checked directly",
                }
            ],
        },
    )
    _write_json(
        cycle_dir / "02-evidence/research-gap-register.json",
        {"schema_version": "1.0", "release_cycle_id": "cycle-01-r2", "gaps": []},
    )
    _write_json(
        cycle_dir / "03-architecture/scope-disposition.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-r2",
            "dispositions": [
                {
                    "scope_id": "sc-1",
                    "status": "VERIFIED_COVERAGE",
                    "node_ids": ["mod.1", "topic.1", "kp.1"],
                    "gap_ids": [],
                    "reason": "Covered by 3-level hierarchy",
                    "confirmation": None,
                }
            ],
        },
    )

    fm = {
        "schema_version": "1.0",
        "map_id": "map-r2",
        "map_version": "1.0",
        "title": "Round 2 Demo",
        "learning_object_type": "domain",
        "scope_level": "lite",
        "language": "zh-CN",
        "requirements_id": "req-r2",
        "requirements_sha256": req_sha,
        "architecture_id": "arch-r2",
        "architecture_sha256": arch_sha,
    }
    m_meta: dict[str, Any] = {**nodes[0], "evidence_ids": [], "claim_ids": []}
    t_meta: dict[str, Any] = {**nodes[1], "evidence_ids": [], "claim_ids": []}
    k_meta: dict[str, Any] = {**nodes[2], "evidence_ids": ["EV-1"], "claim_ids": ["CLM-1"]}
    md_text = (
        "---\n" + json.dumps(fm, ensure_ascii=False, indent=2) + "\n---\n\n"
        "## Module One\n```roadmap-node\n" + json.dumps(m_meta, ensure_ascii=False, indent=2) + "\n```\n\nModule body.\n\n"
        "### Topic One\n```roadmap-node\n" + json.dumps(t_meta, ensure_ascii=False, indent=2) + "\n```\n\nTopic body.\n\n"
        "#### Point One\n```roadmap-node\n" + json.dumps(k_meta, ensure_ascii=False, indent=2) + "\n```\n\n"
        "Point body with **`inline_code`** and code block:\n\n"
        "```python\nprint('hello')\n```\n\n"
        "```\nplain\n```\n\n"
        + (
            "四反引号普通围栏内嵌 roadmap-node 示例：\n\n"
            "````markdown\n"
            "```roadmap-node\n"
            "{\n"
            '  "id": "sample.demo",\n'
            '  "diagnostic_check": "示例诊断问题",\n'
            '  "practice_tasks": ["示例练习"]\n'
            "}\n"
            "```\n"
            "````\n\n"
            "波浪号围栏嵌套示例：\n\n"
            "~~~~text\n"
            "~~~roadmap-node\n"
            '{"id": "sample.tilde", "diagnostic_check": "示例", "practice_tasks": ["t"]}\n'
            "~~~\n"
            "~~~~\n\n"
            if nested_fence_examples
            else ""
        )
        + "> [!CLAIM:CLM-1]\n"
        "> Point One verified invariant holds.\n"
    )
    if cr_only_map:
        md_text = md_text.replace("\n", "\r")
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
        scope_disposition=json.loads((cycle_dir / "03-architecture/scope-disposition.json").read_text(encoding="utf-8")),
    )
    html_path = cycle_dir / "Round 2 Demo系统化学习图谱.html"
    html_path.write_bytes(html_text.encode("utf-8"))
    return project_root, cycle_dir, html_path


def test_charter_order_three_level_nav_breadcrumbs_code_copy_and_stats(tmp_path: Path) -> None:
    _, cycle_dir, html_path = _build_three_level_cycle(tmp_path)
    html = html_path.read_text(encoding="utf-8")

    # 1. Pre-diagnosis precedes .node-body, post-charter follows .node-body
    kp_start = html.index('id="node-kp.1"')
    kp_end = html.index("</article>", kp_start)
    kp_slice = html[kp_start:kp_end]
    pre_pos = kp_slice.index("charter-pre-panel")
    body_pos = kp_slice.index('<div class="node-body">')
    post_pos = kp_slice.index("charter-post-panel")
    assert pre_pos < body_pos < post_pos
    assert "High leverage core point" in kp_slice[:body_pos]
    assert "Can you explain X before reading?" in kp_slice[:body_pos]
    assert 'data-check-key="kp.1:practice:0"' in kp_slice[post_pos:]
    assert 'data-check-key="kp.1:review:0"' in kp_slice[post_pos:]
    assert "仅保存在当前浏览器" in kp_slice[post_pos:]

    # 2. 3-level sidebar directory and clickable breadcrumbs
    assert 'class="nav-node topic-nav-toggle"' in html
    assert 'data-nav-level="topic"' in html
    assert 'id="nav-children-node-topic.1" hidden' in html
    assert 'class="meta-chip meta-breadcrumb"' in kp_slice
    assert '<a class="meta-link" href="#node-mod.1">' in kp_slice
    assert '<a class="meta-link" href="#node-topic.1">' in kp_slice

    # 3. Progress sync hooks & _stats None guard
    assert 'data-module-meta="mod.1"' in html
    assert 'data-module-progress="mod.1"' in html
    assert 'id="learning-path-progress"' in html
    assert 'class="path-status" hidden' in html
    empty_stats = rh._stats([], rd.parse_learning_map(cycle_dir / "04-learning-map/learning-map.md"), {})
    assert "None" not in empty_stats
    assert "—" in empty_stats

    # 4. Code block language badge + copy button + prose width + claim status styles
    assert '<span class="code-lang">python</span>' in kp_slice
    assert '<span class="code-lang">text</span>' in kp_slice
    assert '<button type="button" class="code-copy" aria-label="复制代码">复制</button>' in kp_slice
    assert "max-width: 70ch;" in rh.STYLE
    assert '.claim-badge[data-status="UNVERIFIED"]' in rh.STYLE
    assert '.claim-badge[data-status="DISPUTED"]' in rh.STYLE

    # 5. H06/H07 safe DOM highlight + keyboard + fallback + syntax check via node
    assert "innerHTML" not in rh.SCRIPT
    if shutil.which("node"):
        js_file = tmp_path / "runtime.js"
        js_file.write_text(rh.SCRIPT, encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr

    # 6. verify_render passes cleanly without inline_code mismatch on fenced code blocks
    render_out = tmp_path / "render-out.json"
    assert vr.main(["--cycle", str(cycle_dir), "--html", str(html_path), "--output", str(render_out)]) == 0
    rep = json.loads(render_out.read_text(encoding="utf-8"))
    assert rep["data"]["markdown_render_counts"]["mismatches"] == []
    assert rep["data"]["markdown_render_counts"]["actual_by_node"]["kp.1"]["inline_code"] == 1


def test_h06_search_debounce_outside_click_refocus_and_keyboard_behavior(tmp_path: Path) -> None:
    if not shutil.which("node"):
        pytest.skip("Node.js is required for runtime script behavior tests")

    _, _, html_path = _build_three_level_cycle(tmp_path / "vm")
    html_text = html_path.read_text(encoding="utf-8")
    # Extract the runtime <script> block (last script element in the built page)
    script_matches = re.findall(r"<script>([\s\S]*?)</script>", html_text)
    assert len(script_matches) == 1
    runtime_script = script_matches[0]
    payload_match = re.search(
        r'<script type="application/json" id="learning-map-source"[^>]*>([\s\S]*?)</script>',
        html_text,
    )
    assert payload_match is not None
    payload_json = payload_match.group(1)

    vm_driver = tmp_path / "test_runtime_vm.mjs"
    vm_driver.write_text(
        f"""
import assert from "node:assert/strict";
import vm from "node:vm";
import {{ setTimeout as delay }} from "node:timers/promises";

function makeClassList(el) {{
  const set = new Set();
  return {{
    add: (...cls) => cls.forEach(c => set.add(c)),
    remove: (...cls) => cls.forEach(c => set.delete(c)),
    toggle: (c, force) => {{
      const next = force === undefined ? !set.has(c) : Boolean(force);
      if (next) set.add(c); else set.delete(c);
      return next;
    }},
    contains: c => set.has(c),
    _set: set,
  }};
}}

function createNode(tagName, id = null, attrs = {{}}, textContent = "") {{
  const el = {{
    tagName: tagName.toUpperCase(),
    id,
    attrs: {{ ...attrs }},
    children: [],
    parentNode: null,
    hidden: false,
    value: "",
    checked: false,
    open: false,
    style: {{}},
    dataset: {{}},
    _text: textContent,
    listeners: new Map(),
    classList: null,
    get href() {{ return this.attrs.href || ""; }},
    set href(v) {{ this.attrs.href = String(v); }},
    get textContent() {{
      if (this.children.length === 0) return this._text;
      return this._text + this.children.map(c => c.textContent).join("");
    }},
    set textContent(v) {{
      this.children = [];
      this._text = String(v ?? "");
    }},
    setAttribute(k, v) {{
      this.attrs[k] = String(v);
      if (k === "id") this.id = String(v);
      if (k === "data-roadmap-view") this.dataset.roadmapView = String(v);
    }},
    getAttribute(k) {{
      return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
    }},
    removeAttribute(k) {{ delete this.attrs[k]; }},
    hasAttribute(k) {{ return Object.prototype.hasOwnProperty.call(this.attrs, k); }},
    appendChild(child) {{
      child.parentNode = this;
      this.children.push(child);
      return child;
    }},
    removeChild(child) {{
      const idx = this.children.indexOf(child);
      if (idx >= 0) {{ this.children.splice(idx, 1); child.parentNode = null; }}
      return child;
    }},
    prepend(child) {{
      child.parentNode = this;
      this.children.unshift(child);
    }},
    replaceChildren(...nodes) {{
      this.children = [];
      this._text = "";
      for (const n of nodes) this.appendChild(n);
    }},
    contains(other) {{
      let cur = other;
      while (cur) {{
        if (cur === this) return true;
        cur = cur.parentNode;
      }}
      return false;
    }},
    addEventListener(type, fn) {{
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }},
    dispatchEvent(event) {{
      const evt = {{
        target: this,
        defaultPrevented: false,
        button: 0,
        preventDefault() {{ this.defaultPrevented = true; }},
        ...event,
      }};
      for (const fn of this.listeners.get(evt.type) || []) fn(evt);
      let cur = this.parentNode;
      while (cur) {{
        for (const fn of cur.listeners.get(evt.type) || []) fn(evt);
        cur = cur.parentNode;
      }}
      doc.dispatchToDoc(evt);
      return !evt.defaultPrevented;
    }},
    focus() {{
      doc.activeElement = this;
      this.dispatchEvent({{ type: "focus" }});
    }},
    select() {{}},
    click() {{
      if (this.tagName === "A" && this.attrs.href) {{
        this.dispatchEvent({{ type: "click" }});
      }} else {{
        this.dispatchEvent({{ type: "click" }});
      }}
    }},
    scrollIntoView() {{}},
    matches(sel) {{
      if (sel === "[data-nav-toggle]") return this.hasAttribute("data-nav-toggle");
      if (sel === ".charter-check-input[data-check-key]") {{
        return this.classList.contains("charter-check-input") && this.hasAttribute("data-check-key");
      }}
      return false;
    }},
    closest(sel) {{
      let cur = this;
      while (cur) {{
        if (sel === "button.code-copy" && cur.tagName === "BUTTON" && cur.classList.contains("code-copy")) return cur;
        if (sel === ".code-block" && cur.classList.contains("code-block")) return cur;
        if (sel === "button.node-detail" && cur.tagName === "BUTTON" && cur.classList.contains("node-detail")) return cur;
        if (sel === 'a[href^="#"]' && cur.tagName === "A" && (cur.getAttribute("href") || "").startsWith("#")) return cur;
        if (sel === "a.module-map-link" && cur.tagName === "A" && cur.classList.contains("module-map-link")) return cur;
        cur = cur.parentNode;
      }}
      return null;
    }},
    querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }},
    querySelectorAll(sel) {{
      const results = [];
      const visit = node => {{
        for (const child of node.children) {{
          if (matchesSelector(child, sel)) results.push(child);
          visit(child);
        }}
      }};
      visit(this);
      return results;
    }},
  }};
  el.classList = makeClassList(el);
  if (attrs.class) attrs.class.split(/\\s+/).filter(Boolean).forEach(c => el.classList.add(c));
  return el;
}}

function matchesSelector(el, sel) {{
  if (sel.includes(",")) return sel.split(",").some(part => matchesSelector(el, part.trim()));
  if (sel === ".node[data-node-id]") return el.classList.contains("node") && el.hasAttribute("data-node-id");
  if (sel === ".node-body") return el.classList.contains("node-body");
  if (sel === ".node-header h2" || sel === ".node-header h3" || sel === ".node-header h4") {{
    return ["H2", "H3", "H4"].includes(el.tagName) && el.parentNode?.classList.contains("node-header");
  }}
  if (sel === "[data-workspace-panel]") return el.hasAttribute("data-workspace-panel");
  if (sel === "#sidebar-links a") return el.tagName === "A" && el.parentNode?.id === "sidebar-links";
  if (sel === "[data-nav-toggle]") return el.hasAttribute("data-nav-toggle");
  if (sel === "[data-download-group]") return el.hasAttribute("data-download-group");
  if (sel === ".progress-toggle") return el.classList.contains("progress-toggle");
  if (sel === ".charter-check-input[data-check-key]") return el.classList.contains("charter-check-input") && el.hasAttribute("data-check-key");
  if (sel === "[data-nav-target]") return el.hasAttribute("data-nav-target");
  if (sel === "[data-module-progress]") return el.hasAttribute("data-module-progress");
  if (sel === "#domain-map [data-module-meta]") return el.hasAttribute("data-module-meta");
  if (sel === "#learning-path-list li[data-path-node-id]") return el.tagName === "LI" && el.hasAttribute("data-path-node-id");
  if (sel === ".current") return el.classList.contains("current");
  if (sel === ".skip") return el.classList.contains("skip");
  if (sel === "ul") return el.tagName === "UL";
  if (sel === "a[data-jump-node-id]") return el.tagName === "A" && el.hasAttribute("data-jump-node-id");
  if (sel === "mark") return el.tagName === "MARK";
  if (sel === "pre code") return el.tagName === "CODE" && el.parentNode?.tagName === "PRE";
  if (sel === "dialog[open]") return el.tagName === "DIALOG" && el.open;
  return false;
}}

const docEl = createNode("html", null, {{ "data-roadmap-map-id": "map-r2" }});
const body = createNode("body");
docEl.appendChild(body);
const skip = createNode("a", null, {{ class: "skip", href: "#content" }});
const overview = createNode("header", "overview");
const locationEl = createNode("span", "location", {{}}, "首页");
const searchRoot = createNode("div", "search");
const searchInput = createNode("input", "search-input");
const searchResults = createNode("div", "search-results");
searchResults.hidden = true;
const searchCount = createNode("span", "search-count");
const searchUl = createNode("ul");
searchResults.appendChild(searchCount);
searchResults.appendChild(searchUl);
searchRoot.appendChild(searchInput);
searchRoot.appendChild(searchResults);

const layout = createNode("div", null, {{ class: "layout" }});
const sidebar = createNode("aside", "sidebar");
const sidebarLinks = createNode("nav", "sidebar-links");
sidebar.appendChild(sidebarLinks);
const content = createNode("main", "content");
const domainMap = createNode("section", "domain-map", {{ "data-workspace-panel": "domain-map" }});
const learningContent = createNode("section", "learning-content", {{ "data-workspace-panel": "nodes" }});
const learningPath = createNode("section", "learning-path", {{ "data-workspace-panel": "learning-path" }});
const pathList = createNode("ol", "learning-path-list");
learningPath.appendChild(pathList);
const dependencies = createNode("section", "dependencies", {{ "data-workspace-panel": "dependencies" }});

function makeArticle(id, type, parentId, title, bodyText) {{
  const art = createNode("article", "node-" + id, {{
    class: "node",
    "data-node-id": id,
    "data-node-type": type,
    "data-parent-id": parentId || "",
  }});
  const header = createNode("div", null, {{ class: "node-header" }});
  const h = createNode(type === "module" ? "h2" : (type === "topic" ? "h3" : "h4"), null, {{}}, title);
  header.appendChild(h);
  const b = createNode("div", null, {{ class: "node-body" }}, bodyText);
  art.appendChild(header);
  art.appendChild(b);
  return art;
}}
const modArt = makeArticle("mod.1", "module", null, "Module One", "Module body");
const topArt = makeArticle("topic.1", "topic", "mod.1", "Topic One", "Topic body");
const kpArt = makeArticle("kp.1", "knowledge_point", "topic.1", "Point One", "Point body with inline_code");
const codeBlock = createNode("div", null, {{ class: "code-block" }});
const copyBtn = createNode("button", null, {{ class: "code-copy" }}, "复制");
const pre = createNode("pre");
const code = createNode("code", null, {{}}, "print('hello')");
pre.appendChild(code);
codeBlock.appendChild(copyBtn);
codeBlock.appendChild(pre);
kpArt.appendChild(codeBlock);

learningContent.appendChild(modArt);
learningContent.appendChild(topArt);
learningContent.appendChild(kpArt);
content.appendChild(domainMap);
content.appendChild(learningContent);
content.appendChild(learningPath);
content.appendChild(dependencies);
layout.appendChild(sidebar);
layout.appendChild(content);

const directoryDialog = createNode("dialog", "directory-dialog");
const drawerOpen = createNode("button", "drawer-open");
const exportDialog = createNode("dialog", "export-dialog");
const nodeDialog = createNode("dialog", "node-dialog");
const nodeDialogTitle = createNode("span", "node-dialog-title");
const nodeDialogBody = createNode("div", "node-dialog-body");
const nodeDialogClose = createNode("button", "node-dialog-close");
const themeToggle = createNode("button", "theme-toggle");
const payloadNode = createNode("script", "learning-map-source", {{}}, {json.dumps(payload_json)});

[skip, overview, locationEl, searchRoot, layout, directoryDialog, drawerOpen,
 exportDialog, nodeDialog, nodeDialogTitle, nodeDialogBody, nodeDialogClose,
 themeToggle, payloadNode].forEach(n => body.appendChild(n));

let copiedText = null;
const docListeners = new Map();
const doc = {{
  documentElement: docEl,
  body,
  activeElement: body,
  addEventListener(type, fn) {{
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  }},
  dispatchToDoc(evt) {{
    for (const fn of docListeners.get(evt.type) || []) fn(evt);
  }},
  getElementById(id) {{
    const all = [docEl];
    const find = n => {{
      if (n.id === id) return n;
      for (const c of n.children) {{
        const hit = find(c);
        if (hit) return hit;
      }}
      return null;
    }};
    return find(docEl);
  }},
  querySelector(sel) {{ return docEl.querySelector(sel); }},
  querySelectorAll(sel) {{ return docEl.querySelectorAll(sel); }},
  createElement(tag) {{ return createNode(tag); }},
  createTextNode(txt) {{ return createNode("#text", null, {{}}, txt); }},
  execCommand(cmd) {{
    if (cmd === "copy") {{
      copiedText = body.children.find(c => c.tagName === "TEXTAREA")?.value || null;
      return true;
    }}
    return false;
  }},
}};

const win = {{
  document: doc,
  navigator: {{}},
  localStorage: {{
    getItem() {{ throw new Error("SecurityError"); }},
    setItem() {{ throw new Error("SecurityError"); }},
  }},
  location: {{ hash: "#domain-map" }},
  history: {{ pushState(_s, _t, url) {{ win.location.hash = url; }} }},
  scrollX: 0,
  scrollY: 0,
  scrollTo() {{}},
  setTimeout,
  clearTimeout,
  matchMedia() {{ return {{ matches: false, addEventListener() {{}} }}; }},
  addEventListener() {{}},
}};
win.window = win;
vm.runInNewContext({json.dumps(runtime_script)}, win);

// 1. Enter search, type keyword, click outside BEFORE 90ms debounce fires -> must stay hidden
searchInput.focus();
searchInput.value = "kp.1";
searchInput.dispatchEvent({{ type: "input" }});
assert.equal(searchResults.hidden, true);
doc.activeElement = body;
locationEl.dispatchEvent({{ type: "click" }});
await delay(160);
assert.equal(searchResults.hidden, true, "Pending debounce timer must not reopen search results after outside click");

// 2. Refocus input with existing keyword -> re-expands with <mark> highlight
searchInput.focus();
assert.equal(searchResults.hidden, false);
assert.ok(searchResults.querySelectorAll("mark").length >= 1);

// 3. Click outside while expanded -> closes
doc.activeElement = body;
locationEl.dispatchEvent({{ type: "click" }});
assert.equal(searchResults.hidden, true);

// 4. Refocus -> re-expands -> ArrowDown / ArrowUp / ArrowDown / Enter navigates to #node-kp.1
searchInput.focus();
assert.equal(searchResults.hidden, false);
searchInput.dispatchEvent({{ type: "keydown", key: "ArrowDown" }});
assert.equal(searchInput.getAttribute("aria-activedescendant"), "search-opt-0");
assert.equal(searchResults.querySelectorAll("a[data-jump-node-id]")[0].getAttribute("aria-selected"), "true");
searchInput.dispatchEvent({{ type: "keydown", key: "ArrowUp" }});
assert.equal(searchResults.querySelectorAll("a[data-jump-node-id]")[0].getAttribute("aria-selected"), "true");
searchInput.dispatchEvent({{ type: "keydown", key: "ArrowDown" }});
searchInput.dispatchEvent({{ type: "keydown", key: "Enter" }});
assert.equal(win.location.hash, "#node-kp.1");
assert.equal(searchResults.hidden, true);

// 5. Escape clears & hides; localStorage fallback + execCommand copy fallback + 40-item truncation
searchInput.focus();
searchInput.value = "kp.1";
searchInput.dispatchEvent({{ type: "keydown", key: "Escape" }});
assert.equal(searchInput.value, "");
assert.equal(searchResults.hidden, true);

themeToggle.click();
assert.equal(docEl.getAttribute("data-theme"), "light");
copyBtn.click();
assert.equal(copiedText, "print('hello')");
assert.equal(copyBtn.textContent, "已复制");

// 6. Multi-hit ArrowDown/ArrowUp wrap + >40-item truncation hint
for (let i = 2; i <= 45; i++) {{
  learningContent.appendChild(makeArticle("extra." + i, "knowledge_point", "topic.1", "Point Extra " + i, "bulk_hit"));
}}
win.location.hash = "#domain-map";
const win2 = {{ ...win, location: {{ hash: "#domain-map" }}, history: {{ pushState(_s, _t, url) {{ win2.location.hash = url; }} }} }};
win2.window = win2;
vm.runInNewContext({json.dumps(runtime_script)}, win2);
searchInput.focus();
searchInput.value = "bulk_hit";
win2.__roadmapSearch("bulk_hit");
assert.equal(searchCount.textContent, "仅展示前 40 条，共 44 条（总 47 个节点）");
assert.equal(searchResults.querySelectorAll("a[data-jump-node-id]").length, 40);
searchInput.dispatchEvent({{ type: "keydown", key: "ArrowDown" }});
assert.equal(searchInput.getAttribute("aria-activedescendant"), "search-opt-0");
searchInput.dispatchEvent({{ type: "keydown", key: "ArrowUp" }});
assert.equal(searchInput.getAttribute("aria-activedescendant"), "search-opt-39");
searchInput.dispatchEvent({{ type: "keydown", key: "ArrowDown" }});
assert.equal(searchInput.getAttribute("aria-activedescendant"), "search-opt-0");
""",
        encoding="utf-8",
    )
    vm_proc = subprocess.run(["node", str(vm_driver)], capture_output=True, text=True)
    assert vm_proc.returncode == 0, vm_proc.stdout + "\n" + vm_proc.stderr

    # Real Chrome CDP check when Chrome is installed
    chrome = _find_chrome()
    if chrome:
        navigation_script = Path(__file__).resolve().parents[1] / "skills/anything-roadmap/scripts/check_navigation.mjs"
        cdp_driver = tmp_path / "test_h06_chrome.mjs"
        cdp_driver.write_text(
            f"""
import assert from "node:assert/strict";
import {{ spawn }} from "node:child_process";
import http from "node:http";
import {{ mkdtemp, readFile, rm }} from "node:fs/promises";
import path from "node:path";
import {{ setTimeout as delay }} from "node:timers/promises";
import {{ pathToFileURL }} from "node:url";
import {{ buildChromiumLaunchArgs }} from {json.dumps(navigation_script.as_uri())};

const htmlUrl = pathToFileURL({json.dumps(str(html_path))}).href;
const profile = await mkdtemp(path.join({json.dumps(str(tmp_path))}, "cdp-h06-"));
const chrome = spawn({json.dumps(chrome)}, buildChromiumLaunchArgs([
  "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
  "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
  "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
  "--user-data-dir=" + profile, "about:blank"
], {{ platform: process.platform }}), {{ stdio: "ignore", windowsHide: true }});
let socket;
let closeBrowser;
const exited = new Promise(r => chrome.once("exit", r));
try {{
  const deadline = Date.now() + 6000;
  let port;
  while (Date.now() < deadline && !port) {{
    try {{
      port = (await readFile(path.join(profile, "DevToolsActivePort"), "utf8")).match(/^\\d+/)?.[0];
    }} catch {{}}
    if (!port) await delay(50);
  }}
  assert.ok(port, "Chrome DevTools port missing");
  const targets = await new Promise((resolve, reject) => {{
    http.get("http://127.0.0.1:" + port + "/json/list", response => {{
      let raw = "";
      response.setEncoding("utf8");
      response.on("data", chunk => raw += chunk);
      response.on("end", () => {{
        try {{ resolve(JSON.parse(raw)); }} catch (error) {{ reject(error); }}
      }});
    }}).on("error", reject);
  }});
  socket = new WebSocket(targets.find(t => t.type === "page").webSocketDebuggerUrl);
  await new Promise(res => socket.addEventListener("open", res, {{ once: true }}));
  let seq = 0;
  const pending = new Map();
  socket.addEventListener("message", e => {{
    const m = JSON.parse(e.data);
    pending.get(m.id)?.(m);
  }});
  const send = (method, params = {{}}) => new Promise((resolve, reject) => {{
    const id = ++seq;
    const t = setTimeout(() => reject(new Error("CDP timeout: " + method)), 6000);
    pending.set(id, m => {{ clearTimeout(t); pending.delete(id); m.error ? reject(new Error(m.error.message)) : resolve(m.result); }});
    socket.send(JSON.stringify({{ id, method, params }}));
  }});
  closeBrowser = () => socket.send(JSON.stringify({{ id: ++seq, method: "Browser.close" }}));
  const read = async (fn, ...args) => {{
    const r = await send("Runtime.evaluate", {{
      expression: "(" + fn.toString() + ")(..." + JSON.stringify(args) + ")",
      returnByValue: true,
    }});
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  }};
  const click = async sel => {{
    const pt = await read(s => {{
      const el = document.querySelector(s);
      el?.scrollIntoView({{ block: "center", behavior: "instant" }});
      const r = el?.getBoundingClientRect();
      return r ? {{ x: r.left + r.width / 2, y: r.top + r.height / 2 }} : null;
    }}, sel);
    assert.ok(pt, "Missing clickable " + sel);
    for (const type of ["mousePressed", "mouseReleased"]) {{
      await send("Input.dispatchMouseEvent", {{ type, ...pt, button: "left", clickCount: 1 }});
    }}
  }};
  const key = async (k, code, vk, modifiers = 0) => {{
    for (const type of ["keyDown", "keyUp"]) {{
      await send("Input.dispatchKeyEvent", {{ type, key: k, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk, modifiers }});
    }}
  }};

  await send("Runtime.enable");
  await send("Page.enable");
  await send("Page.navigate", {{ url: htmlUrl + "#domain-map" }});
  for (let i = 0; i < 60 && !(await read(() => Boolean(window.__roadmapSearch))); i++) await delay(50);

  // Pending debounce timer (<90ms) + click outside -> wait 180ms -> must stay hidden
  await key("k", "KeyK", 75, 2);
  await send("Input.insertText", {{ text: "kp.1" }});
  await click("#location");
  await delay(180);
  assert.equal(await read(() => document.querySelector("#search-results").hidden), true);

  // Refocus #search-input -> re-expands -> expanded outside click -> closes -> refocus -> ArrowDown/Enter
  await click("#search-input");
  assert.equal(await read(() => !document.querySelector("#search-results").hidden), true);
  assert.ok((await read(() => document.querySelectorAll("#search-results mark").length)) >= 1);
  await click("#location");
  assert.equal(await read(() => document.querySelector("#search-results").hidden), true);
  await click("#search-input");
  assert.equal(await read(() => !document.querySelector("#search-results").hidden), true);
  await key("ArrowDown", "ArrowDown", 40);
  assert.equal(await read(() => document.querySelector("#search-results a[aria-selected='true']")?.id), "search-opt-0");
  await key("Enter", "Enter", 13);
  assert.equal(await read(() => location.hash), "#node-kp.1");
  assert.equal(await read(() => document.querySelector("#search-results").hidden), true);
}} finally {{
  closeBrowser?.();
  await Promise.race([exited, delay(3000)]);
  socket?.close();
  if (chrome.exitCode === null) {{
    chrome.kill();
    await Promise.race([exited, delay(3000)]);
  }}
  for (let attempt = 0; attempt < 20; attempt++) {{
    try {{
      await rm(profile, {{ recursive: true, force: true }});
      break;
    }} catch (error) {{
      if (!["EBUSY", "EPERM", "ENOTEMPTY"].includes(error?.code) || attempt === 19) throw error;
      await delay(250);
    }}
  }}
}}
""",
            encoding="utf-8",
        )
        cdp_proc = subprocess.run(["node", str(cdp_driver)], capture_output=True, text=True)
        assert cdp_proc.returncode == 0, cdp_proc.stdout + "\n" + cdp_proc.stderr


def test_check_navigation_charter_panel_gate_positive_negative_and_compat(tmp_path: Path) -> None:
    if not shutil.which("node"):
        pytest.skip("Node.js is required for check_navigation.mjs behavior tests")

    _, full_cycle, full_html = _build_three_level_cycle(tmp_path / "full", include_charter=True)
    _, plain_cycle, plain_html = _build_three_level_cycle(tmp_path / "plain", include_charter=False)
    full_md = full_cycle / "04-learning-map/learning-map.md"
    plain_md = plain_cycle / "04-learning-map/learning-map.md"
    check_nav_mjs = Path(__file__).resolve().parents[1] / "skills/anything-roadmap/scripts/check_navigation.mjs"

    node_driver = tmp_path / "test_charter_gate.mjs"
    node_driver.write_text(
        f"""
import assert from "node:assert/strict";
import {{ readFile }} from "node:fs/promises";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(str(check_nav_mjs))}).href);
const fullMd = await readFile({json.dumps(str(full_md))}, "utf8");
const plainMd = await readFile({json.dumps(str(plain_md))}, "utf8");
const fullExp = mod.parseCharterExpectations(fullMd);
const plainExp = mod.parseCharterExpectations(plainMd);

assert.deepEqual(fullExp["kp.1"], {{ expectPre: true, expectPost: true }});
assert.deepEqual(plainExp["kp.1"], {{ expectPre: false, expectPost: false }});

function buildMockDoc({{ hasPre, hasPost, order = ["pre", "body", "post"], dataPre = hasPre, dataPost = hasPost }}) {{
  const children = [];
  const makeChild = cls => ({{
    cls,
    compareDocumentPosition(other) {{
      const a = children.indexOf(this);
      const b = children.indexOf(other);
      if (a < 0 || b < 0 || a === b) return 0;
      return a < b ? 4 : 2;
    }},
  }});
  for (const kind of order) {{
    if (kind === "pre" && hasPre) children.push(makeChild(".charter-pre-panel"));
    if (kind === "body") children.push(makeChild(".node-body"));
    if (kind === "post" && hasPost) children.push(makeChild(".charter-post-panel"));
  }}
  const article = {{
    id: "node-kp.1",
    dataset: {{
      nodeId: "kp.1",
      ...(dataPre ? {{ charterPre: "true" }} : {{}}),
      ...(dataPost ? {{ charterPost: "true" }} : {{}}),
    }},
    querySelector(sel) {{ return children.find(c => c.cls === sel) || null; }},
  }};
  return {{
    getElementById(id) {{ return id === "node-kp.1" ? article : null; }},
    querySelectorAll() {{ return [article]; }},
  }};
}}

// 1. Positive full charter
assert.equal(mod.evaluateCharterPanels("kp.1", fullExp, false, buildMockDoc({{ hasPre: true, hasPost: true }}), 4).ok, true);
// 2a. Missing pre panel
const noPre = mod.evaluateCharterPanels("kp.1", fullExp, false, buildMockDoc({{ hasPre: false, hasPost: true, dataPre: false }}), 4);
assert.equal(noPre.ok, false);
assert.ok(noPre.errors.some(e => e.includes(".charter-pre-panel")));
// 2b. Missing post panel
const noPost = mod.evaluateCharterPanels("kp.1", fullExp, false, buildMockDoc({{ hasPre: true, hasPost: false, dataPost: false }}), 4);
assert.equal(noPost.ok, false);
assert.ok(noPost.errors.some(e => e.includes(".charter-post-panel")));
// 2c. Reversed order (post before body, pre after body)
const swapped = mod.evaluateCharterPanels("kp.1", fullExp, false, buildMockDoc({{ hasPre: true, hasPost: true, order: ["post", "body", "pre"] }}), 4);
assert.equal(swapped.ok, false);
assert.ok(swapped.errors.length >= 2);
// 3. Plain/historical compatibility (no charter fields -> pass without --require-charter, fail with --require-charter)
assert.equal(mod.evaluateCharterPanels("kp.1", plainExp, false, buildMockDoc({{ hasPre: false, hasPost: false }}), 4).ok, true);
assert.equal(mod.evaluateCharterPanels("kp.1", plainExp, true, buildMockDoc({{ hasPre: false, hasPost: false }}), 4).ok, false);
""",
        encoding="utf-8",
    )
    node_proc = subprocess.run(["node", str(node_driver)], capture_output=True, text=True)
    assert node_proc.returncode == 0, node_proc.stdout + "\n" + node_proc.stderr

    chrome = _find_chrome()
    if chrome:
        # Verify real Chrome DOM mutations (positive, 3 negatives, compat) + real check_navigation.mjs CLI failure
        cdp_charter = tmp_path / "test_charter_chrome.mjs"
        cdp_charter.write_text(
            f"""
import assert from "node:assert/strict";
import {{ spawn }} from "node:child_process";
import http from "node:http";
import {{ mkdtemp, readFile, rm }} from "node:fs/promises";
import path from "node:path";
import {{ setTimeout as delay }} from "node:timers/promises";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(str(check_nav_mjs))}).href);
const fullExp = mod.parseCharterExpectations(await readFile({json.dumps(str(full_md))}, "utf8"));
const plainExp = mod.parseCharterExpectations(await readFile({json.dumps(str(plain_md))}, "utf8"));
const fullUrl = pathToFileURL({json.dumps(str(full_html))}).href;
const plainUrl = pathToFileURL({json.dumps(str(plain_html))}).href;

const profile = await mkdtemp(path.join({json.dumps(str(tmp_path))}, "cdp-charter-"));
const chrome = spawn({json.dumps(chrome)}, mod.buildChromiumLaunchArgs([
  "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
  "--no-default-browser-check", "--disable-extensions", "--disable-background-networking",
  "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0",
  "--user-data-dir=" + profile, "about:blank"
], {{ platform: process.platform }}), {{ stdio: "ignore", windowsHide: true }});
let socket;
let closeBrowser;
const exited = new Promise(r => chrome.once("exit", r));
try {{
  const deadline = Date.now() + 6000;
  let port;
  while (Date.now() < deadline && !port) {{
    try {{
      port = (await readFile(path.join(profile, "DevToolsActivePort"), "utf8")).match(/^\\d+/)?.[0];
    }} catch {{}}
    if (!port) await delay(50);
  }}
  assert.ok(port, "Chrome DevTools port missing");
  const targets = await new Promise((resolve, reject) => {{
    http.get("http://127.0.0.1:" + port + "/json/list", response => {{
      let raw = "";
      response.setEncoding("utf8");
      response.on("data", chunk => raw += chunk);
      response.on("end", () => {{
        try {{ resolve(JSON.parse(raw)); }} catch (error) {{ reject(error); }}
      }});
    }}).on("error", reject);
  }});
  socket = new WebSocket(targets.find(t => t.type === "page").webSocketDebuggerUrl);
  await new Promise(res => socket.addEventListener("open", res, {{ once: true }}));
  let seq = 0;
  const pending = new Map();
  socket.addEventListener("message", e => {{
    const m = JSON.parse(e.data);
    pending.get(m.id)?.(m);
  }});
  const send = (method, params = {{}}) => new Promise((resolve, reject) => {{
    const id = ++seq;
    const t = setTimeout(() => reject(new Error("CDP timeout: " + method)), 6000);
    pending.set(id, m => {{ clearTimeout(t); pending.delete(id); m.error ? reject(new Error(m.error.message)) : resolve(m.result); }});
    socket.send(JSON.stringify({{ id, method, params }}));
  }});
  closeBrowser = () => socket.send(JSON.stringify({{ id: ++seq, method: "Browser.close" }}));
  const read = async (fn, ...args) => {{
    const r = await send("Runtime.evaluate", {{
      expression: "(" + fn.toString() + ")(..." + JSON.stringify(args) + ")",
      returnByValue: true,
    }});
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  }};
  const load = async url => {{
    await send("Page.navigate", {{ url }});
    for (let i = 0; i < 60 && !(await read(() => Boolean(window.__roadmapSearch))); i++) await delay(50);
  }};

  await send("Runtime.enable");
  await send("Page.enable");

  await load(fullUrl + "?v=0#node-kp.1");
  assert.equal((await read(mod.evaluateCharterPanels, "kp.1", fullExp, false)).ok, true);

  // Neg a: remove .charter-pre-panel
  await read(() => document.getElementById("node-kp.1").querySelector(".charter-pre-panel").remove());
  const negPre = await read(mod.evaluateCharterPanels, "kp.1", fullExp, false);
  assert.equal(negPre.ok, false);

  // Neg b: remove .charter-post-panel
  await load(fullUrl + "?v=1#node-kp.1");
  await read(() => document.getElementById("node-kp.1").querySelector(".charter-post-panel").remove());
  const negPost = await read(mod.evaluateCharterPanels, "kp.1", fullExp, false);
  assert.equal(negPost.ok, false);

  // Neg c: swap relative order of pre/post panels around .node-body
  await load(fullUrl + "?v=2#node-kp.1");
  await read(() => {{
    const art = document.getElementById("node-kp.1");
    const pre = art.querySelector(".charter-pre-panel");
    const body = art.querySelector(".node-body");
    const post = art.querySelector(".charter-post-panel");
    art.insertBefore(post, body);
    art.insertBefore(pre, body.nextSibling);
  }});
  const negOrder = await read(mod.evaluateCharterPanels, "kp.1", fullExp, false);
  assert.equal(negOrder.ok, false);

  // Compat: plain page without charter fields passes without --require-charter and fails with it
  await load(plainUrl + "#node-kp.1");
  assert.equal((await read(mod.evaluateCharterPanels, "kp.1", plainExp, false)).ok, true);
  assert.equal((await read(mod.evaluateCharterPanels, "kp.1", plainExp, true)).ok, false);
}} finally {{
  closeBrowser?.();
  await Promise.race([exited, delay(3000)]);
  socket?.close();
  if (chrome.exitCode === null) {{
    chrome.kill();
    await Promise.race([exited, delay(3000)]);
  }}
  for (let attempt = 0; attempt < 20; attempt++) {{
    try {{
      await rm(profile, {{ recursive: true, force: true }});
      break;
    }} catch (error) {{
      if (!["EBUSY", "EPERM", "ENOTEMPTY"].includes(error?.code) || attempt === 19) throw error;
      await delay(250);
    }}
  }}
}}
""",
            encoding="utf-8",
        )
        cdp_charter_proc = subprocess.run(["node", str(cdp_charter)], capture_output=True, text=True)
        assert cdp_charter_proc.returncode == 0, cdp_charter_proc.stdout + "\n" + cdp_charter_proc.stderr

        # Real CLI negative invocation: strip .charter-pre-panel from HTML copy and verify exit code 1
        tampered_html = tmp_path / "tampered-no-pre.html"
        full_text = full_html.read_text(encoding="utf-8")
        tampered_text, count = re.subn(
            r'<aside class="charter-panel charter-pre-panel"[\s\S]*?</aside>',
            "",
            full_text,
            count=1,
        )
        assert count == 1
        tampered_html.write_text(tampered_text, encoding="utf-8")
        cli_proc = subprocess.run(
            [
                "node",
                str(check_nav_mjs),
                str(tampered_html),
                chrome,
                str(tmp_path / "cli-neg-evidence"),
                "--source",
                str(full_md),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert cli_proc.returncode == 1, cli_proc.stderr
        cli_report = json.loads(cli_proc.stdout)
        assert cli_report["ok"] is False
        assert any(".charter-pre-panel" in (vp.get("interaction_error") or "") for vp in cli_report["viewports"])


def test_check_navigation_nested_fence_examples_are_ignored_and_cli_gate_holds(tmp_path: Path) -> None:
    """P1: code examples nested inside an outer fence must never become formal node expectations."""
    if not shutil.which("node"):
        pytest.skip("Node.js is required for check_navigation.mjs behavior tests")

    _, cycle_dir, html_path = _build_three_level_cycle(tmp_path / "nested", nested_fence_examples=True)
    map_path = cycle_dir / "04-learning-map/learning-map.md"
    map_text = map_path.read_bytes().decode("utf-8")
    # The nested examples really are inside the approved Markdown body.
    assert "````markdown" in map_text and '"id": "sample.demo"' in map_text
    assert "~~~~text" in map_text and '"id": "sample.tilde"' in map_text
    # roadmap_document.py keeps them as body code blocks rather than formal nodes.
    document = rd.parse_learning_map(map_path)
    assert document.errors == []
    assert sorted(document.node_map) == ["kp.1", "mod.1", "topic.1"]

    check_nav_mjs = Path(__file__).resolve().parents[1] / "skills/anything-roadmap/scripts/check_navigation.mjs"

    # Fence semantics copied from roadmap_document.py: front matter is skipped, any fence
    # character and length >= 3 opens a block, and a block only closes on the same character
    # at >= the opening length with nothing but whitespace after it.
    fence_cases = [
        [
            "four-backtick outer fence swallows the inner three-backtick node example",
            "---\n{}\n---\n\n````markdown\n```roadmap-node\n"
            '{"id": "sample.demo", "diagnostic_check": "y"}\n```\n````\n',
            [],
        ],
        [
            "tilde outer fence swallows the inner node example",
            "~~~~\n~~~roadmap-node\n" '{"id": "sample.tilde"}\n~~~\n~~~~\n',
            [],
        ],
        [
            "top-level node fence with padded indentation and trailing spaces still parses",
            "   ````roadmap-node\n" '{"id": "top.1", "diagnostic_check": "y"}\n' "   ````   \n",
            ["top.1"],
        ],
        [
            "node fence closed by a longer fence is accepted",
            "~~~roadmap-node\n" '{"id": "top.2"}\n' "~~~~~\n",
            ["top.2"],
        ],
        [
            "closing fence with trailing content does not close the block",
            "```roadmap-node\n" '{"id": "top.3"}\n' "```js\n" '{"id": "inner.3"}\n' "```\n",
            [],
        ],
        [
            "tilde fence is not closed by a backtick fence",
            "~~~roadmap-node\n" '{"id": "top.4"}\n' "```\n",
            [],
        ],
        [
            "front matter block is skipped before scanning fences",
            "---\n" '{"note": "````markdown"}\n' "---\n",
            [],
        ],
    ]
    cases_json = json.dumps(fence_cases, ensure_ascii=False)

    parser_driver = tmp_path / "test_fence_expectations.mjs"
    parser_driver.write_text(
        f"""
import assert from "node:assert/strict";
import {{ readFile }} from "node:fs/promises";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(str(check_nav_mjs))}).href);
const nested = mod.parseCharterExpectations(await readFile({json.dumps(str(map_path))}, "utf8"));
assert.deepEqual(Object.keys(nested).sort(), ["kp.1", "mod.1", "topic.1"]);
assert.deepEqual(nested["kp.1"], {{ expectPre: true, expectPost: true }});
assert.equal(nested["sample.demo"], undefined);
assert.equal(nested["sample.tilde"], undefined);

const cases = {cases_json};
for (const [label, text, keys] of cases) {{
  const parsed = mod.parseCharterExpectations(text);
  assert.deepEqual(Object.keys(parsed).sort(), keys, label);
}}
""",
        encoding="utf-8",
    )
    parser_proc = subprocess.run(["node", str(parser_driver)], capture_output=True, text=True)
    assert parser_proc.returncode == 0, parser_proc.stdout + "\n" + parser_proc.stderr

    chrome = _find_chrome()
    if not chrome:
        pytest.skip("Chrome is required for the real five-viewport check_navigation.mjs CLI runs")

    def run_cli(html: Path, evidence: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["node", str(check_nav_mjs), str(html), chrome, str(tmp_path / evidence), "--source", str(map_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    # a. Positive: the nested fence examples must not be mistaken for formal nodes.
    positive = run_cli(html_path, "cli-positive-evidence")
    assert positive.returncode == 0, positive.stdout + "\n" + positive.stderr
    positive_report = json.loads(positive.stdout)
    assert positive_report["ok"] is True
    assert positive_report["features"]["H05"] == "PASS"
    assert len(positive_report["viewports"]) == 5
    assert "sample.demo" not in positive.stdout and "sample.tilde" not in positive.stdout
    assert all(vp["charterCheck"]["ok"] is True for vp in positive_report["viewports"])
    assert all(vp["charterCheck"]["errors"] == [] for vp in positive_report["viewports"])

    full_text = html_path.read_text(encoding="utf-8")
    pre_match = re.search(r'<aside class="charter-panel charter-pre-panel"[\s\S]*?</aside>\n', full_text)
    post_match = re.search(r'<aside class="charter-panel charter-post-panel"[\s\S]*?</aside>\n', full_text)
    assert pre_match is not None and post_match is not None
    pre_block = pre_match.group(0)

    # b1. Negative: drop .charter-pre-panel -> exit 1, H05 FAIL.
    no_pre = tmp_path / "neg-no-pre.html"
    no_pre.write_text(full_text[: pre_match.start()] + full_text[pre_match.end() :], encoding="utf-8", newline="\n")
    proc = run_cli(no_pre, "cli-neg-pre-evidence")
    assert proc.returncode == 1, proc.stdout + "\n" + proc.stderr
    report = json.loads(proc.stdout)
    assert report["ok"] is False and report["features"]["H05"] == "FAIL"
    assert any(".charter-pre-panel" in (vp.get("interaction_error") or "") for vp in report["viewports"])

    # b2. Negative: drop .charter-post-panel -> exit 1, H05 FAIL.
    no_post = tmp_path / "neg-no-post.html"
    no_post.write_text(full_text[: post_match.start()] + full_text[post_match.end() :], encoding="utf-8", newline="\n")
    proc = run_cli(no_post, "cli-neg-post-evidence")
    assert proc.returncode == 1, proc.stdout + "\n" + proc.stderr
    report = json.loads(proc.stdout)
    assert report["ok"] is False and report["features"]["H05"] == "FAIL"
    assert any(".charter-post-panel" in (vp.get("interaction_error") or "") for vp in report["viewports"])

    # b3. Negative: move .charter-pre-panel behind .node-body (panel order reversed) -> exit 1, H05 FAIL.
    without_pre = full_text[: pre_match.start()] + full_text[pre_match.end() :]
    post_start = without_pre.index('<aside class="charter-panel charter-post-panel"')
    swapped = tmp_path / "neg-swapped.html"
    swapped.write_text(without_pre[:post_start] + pre_block + without_pre[post_start:], encoding="utf-8", newline="\n")
    proc = run_cli(swapped, "cli-neg-swap-evidence")
    assert proc.returncode == 1, proc.stdout + "\n" + proc.stderr
    report = json.loads(proc.stdout)
    assert report["ok"] is False and report["features"]["H05"] == "FAIL"
    assert any("must precede .node-body" in (vp.get("interaction_error") or "") for vp in report["viewports"])


def test_five_new_gate_schemas_positive_and_negative() -> None:
    store = rt.SchemaStore()
    for name in (
        "learning-map-metadata",
        "render-verification",
        "export-verification",
        "degradation-confirmation",
        "acceptance",
    ):
        assert name in store.schemas

    h = "a" * 64
    ts = "2026-12-14T00:00:00+08:00"

    meta_ok = {
        "schema_version": "1.0",
        "release_cycle_id": "c-1",
        "requirements_sha256": h,
        "architecture_sha256": h,
        "learning_map_sha256": h,
        "html_sha256": h,
        "html_bytes": 123,
        "html_path": "releases/releases-0.0.1/Demo系统化学习图谱.html",
        "html_location": "release-root",
        "review_status": "G3_PASS",
        "node_count": 3,
        "claim_count": 1,
        "generator": bh.GENERATOR,
        "built_at": ts,
    }
    assert store.errors("learning-map-metadata", meta_ok) == []
    assert store.errors("learning-map-metadata", {**meta_ok, "extra": 1}) != []

    render_ok = {
        "schema_version": "1.0",
        "checked_at": ts,
        "html": "releases/releases-0.0.1/Demo系统化学习图谱.html",
        "html_sha256": h,
        "features": {f: "PASS" for f in rt.FEATURES},
        "errors": [],
        "execution": "STATIC_CONTRACT",
        "browser_verified": False,
        "ok": True,
    }
    assert store.errors("render-verification", render_ok) == []
    assert store.errors("render-verification", {**render_ok, "features": {"H01": "MAYBE"}}) != []

    export_ok = {
        "schema_version": "1.0",
        "checked_at": ts,
        "html": "releases/releases-0.0.1/Demo系统化学习图谱.html",
        "source": "04-learning-map/learning-map.md",
        "encoding": "base64",
        "errors": [],
        "ok": True,
        "source_sha256": h,
        "exported_sha256": h,
        "source_bytes": 100,
        "exported_bytes": 100,
        "encoding_check": "EXACT_BYTES",
        "newline": "\n",
        "trailing_newline": True,
    }
    assert store.errors("export-verification", export_ok) == []
    assert store.errors("export-verification", {**export_ok, "encoding": "utf8"}) != []

    deg_ok = {
        "schema_version": "1.0",
        "decision": "ACCEPTED",
        "confirmed_by": "USER",
        "html_sha256": h,
        "features": ["H06", "H07", "H10"],
        "confirmed_at": ts,
    }
    assert store.errors("degradation-confirmation", deg_ok) == []
    assert store.errors("degradation-confirmation", {**deg_ok, "features": ["H99"]}) != []

    acc_ok = {
        "schema_version": "1.0",
        "request_id": "req-1",
        "accepted_at": ts,
        "decision": "ACCEPTED",
        "report_sha256": h,
        "verdict": "PASS",
        "scores_total": 95,
        "input_hashes": {
            "requirements_sha256": h,
            "architecture_sha256": h,
            "quality_policy_sha256": h,
            "learning_map_sha256": h,
        },
    }
    assert store.errors("acceptance", acc_ok) == []
    assert store.errors("acceptance", {**acc_ok, "verdict": "BOGUS"}) != []


def test_round1_runtime_hash_compat_and_verify_export_cr_and_extract_payload(tmp_path: Path) -> None:
    assert ROUND1_SCRIPT_SHA256 in vr.EXPORT_RUNTIME_HASHES
    assert ROUND1_SCRIPT_SHA256 in rh.HISTORICAL_RUNTIME_SCRIPT_HASHES

    _, hist_cycle, hist_html = _build_three_level_cycle(tmp_path / "hist", active=False)
    r1_csp = vr._csp_for_script_hex(ROUND1_SCRIPT_SHA256)
    assert r1_csp in vr.ACCEPTED_HISTORICAL_CSPS
    assert vr._expected_csps_for_runtime(ROUND1_SCRIPT_SHA256, legacy_compat=True) == (r1_csp,)
    assert vr._expected_csps_for_runtime(ROUND1_SCRIPT_SHA256, legacy_compat=False) == (vr.EXPECTED_CSP,)

    hist_out = tmp_path / "hist-render.json"
    assert vr.main(["--cycle", str(hist_cycle), "--html", str(hist_html), "--output", str(hist_out)]) == 0
    assert json.loads(hist_out.read_text(encoding="utf-8"))["ok"] is True

    # CR-only trailing newline in verify_export.py
    assert ve._describe(b"abc\r") == {"newline": "\r", "trailing_newline": True}
    assert ve._describe(b"abc") == {"newline": "\n", "trailing_newline": False}
    _, cr_cycle, cr_html = _build_three_level_cycle(tmp_path / "cr_only", active=True, cr_only_map=True)
    exp_out = tmp_path / "cr-export.json"
    assert ve.main(["--cycle", str(cr_cycle), "--html", str(cr_html), "--output", str(exp_out)]) == 0

    # extract_payload missing '>' raises InputError and verify_export fails safely with exit code 1
    bad_html_text = '<script id="learning-map-source" type="application/json"'
    with pytest.raises(rt.InputError):
        rh.extract_payload(bad_html_text)
    cr_html.write_text(bad_html_text, encoding="utf-8")
    bad_exp_out = tmp_path / "bad-export.json"
    assert ve.main(["--cycle", str(cr_cycle), "--html", str(cr_html), "--output", str(bad_exp_out)]) == 1
    bad_exp = json.loads(bad_exp_out.read_text(encoding="utf-8"))
    assert any("EXPORT_PAYLOAD_INVALID" in e["condition"] for e in bad_exp["errors"])


def test_web_gate_malformed_json_and_bogus_csp_expected(tmp_path: Path) -> None:
    _, cycle_dir, html_path = _build_three_level_cycle(tmp_path, active=True)
    # Build minimal G3-passed acceptance + sidecar
    h_req = rt.sha256_file(cycle_dir / "00-requirements/requirements.json")
    h_arch = rt.sha256_file(cycle_dir / "03-architecture/learning-architecture.json")
    h_map = rt.sha256_file(cycle_dir / "04-learning-map/learning-map.md")
    h_html = rt.sha256_file(html_path)
    _write_json(
        cycle_dir / "06-web/learning-map.metadata.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-r2",
            "requirements_sha256": h_req,
            "architecture_sha256": h_arch,
            "learning_map_sha256": h_map,
            "html_sha256": h_html,
            "html_bytes": html_path.stat().st_size,
            "html_path": "releases/releases-0.0.1/Round 2 Demo系统化学习图谱.html",
            "html_location": "release-root",
            "review_status": "G3_PASS",
            "node_count": 3,
            "claim_count": 1,
            "generator": bh.GENERATOR,
            "built_at": "2026-12-14T00:00:00+08:00",
        },
    )

    # Generate valid render & export reports first
    assert vr.main(["--cycle", str(cycle_dir), "--html", str(html_path)]) == 0
    assert ve.main(["--cycle", str(cycle_dir), "--html", str(html_path)]) == 0

    store = rt.SchemaStore()
    checks.load_cycle(cycle_dir)

    # 1. Tamper render-verification.json csp_contract.expected to a bogus string matching observed
    render_path = cycle_dir / "07-validation/render-verification.json"
    render_obj = json.loads(render_path.read_text(encoding="utf-8"))
    assert store.errors("render-verification", render_obj) == []
    export_obj = json.loads((cycle_dir / "07-validation/export-verification.json").read_text(encoding="utf-8"))
    assert store.errors("export-verification", export_obj) == []

    tampered = {**render_obj, "csp_contract": {"expected": "bogus", "observed": ["bogus"], "ok": True}}
    _write_json(render_path, tampered)
    res_csp = rt.new_result("G4")
    # Run gate_g4 (ignore G3 review errors, verify G4_RENDER_CONTRACT_INVALID is caught)
    rwg.gate_g4(res_csp, checks.load_cycle(cycle_dir), store=store)
    assert any("G4_RENDER_CONTRACT_INVALID" in e["condition"] for e in res_csp["errors"])

    # 2. Malformed render-verification.json (duplicate key) is caught cleanly as InputError -> G4_RENDER_VERIFICATION_INVALID
    render_path.write_text('{"ok": true, "ok": false}', encoding="utf-8")
    res_mal = rt.new_result("G4")
    rwg.gate_g4(res_mal, checks.load_cycle(cycle_dir), store=store)
    assert any("G4_RENDER_VERIFICATION_INVALID" in e["condition"] for e in res_mal["errors"])


def test_contract_validator_project_args_and_recovery_lock_reason(tmp_path: Path) -> None:
    proj_root, cycle_dir, _ = _build_three_level_cycle(tmp_path, active=True)
    # Build minimal manifest + workflow-state so contract_validator validate passes with --project/--release-version
    man = {
        "schema_version": "1.0",
        "release_cycle_id": "cycle-01-r2",
        "manifest_version": 1,
        "path_base": "release_cycle",
        "transaction_id": "a" * 32,
        "artifacts": [],
        "updated_at": "2026-12-14T00:00:00+08:00",
    }
    _write_json(cycle_dir / "manifest.json", man)
    ev: dict[str, Any] = {
        "event_id": "EV-001",
        "from_state": None,
        "to_state": "AUTHORING",
        "actor": "anything-roadmap",
        "occurred_at": "2026-12-14T00:00:00+08:00",
        "input_hashes": {},
        "gate_results": {},
        "reason": "init",
    }
    _write_json(
        cycle_dir / "workflow-state.json",
        {
            "schema_version": "1.0",
            "release_cycle_id": "cycle-01-r2",
            "current_state": "AUTHORING",
            "previous_state": None,
            "resume_state": None,
            "blocked_from_state": None,
            "blocked_reason": None,
            "state_history": [ev],
            "last_transition": ev,
            "manifest_sha256": rt.sha256_file(cycle_dir / "manifest.json"),
            "transaction_id": "a" * 32,
            "updated_at": "2026-12-14T00:00:00+08:00",
        },
    )
    cv_out = tmp_path / "cv.json"
    assert cv.main(["validate", "--project", str(proj_root), "--release-version", "0.0.1", "--output", str(cv_out)]) == 0
    assert not hasattr(cv, "check_state_domains")

    # Recovery subcommands accept both --lock-reason and --reason, and reject missing/conflicting reasons (exit 2)
    assert us.main(["recover-binding", "--cycle", str(cycle_dir), "--dry-run", "--force-lock", "--lock-reason", "stale"]) == 0
    assert us.main(["recover-binding", "--cycle", str(cycle_dir), "--dry-run", "--force-lock", "--reason", "stale"]) == 0
    acc_lr_out = tmp_path / "acc-lr.json"
    acc_r_out = tmp_path / "acc-r.json"
    assert us.main(["recover-acceptance", "--cycle", str(cycle_dir), "--dry-run", "--force-lock", "--lock-reason", "stale", "--output", str(acc_lr_out)]) == 1
    assert us.main(["recover-acceptance", "--cycle", str(cycle_dir), "--dry-run", "--force-lock", "--reason", "stale", "--output", str(acc_r_out)]) == 1
    assert json.loads(acc_lr_out.read_text(encoding="utf-8"))["code"] == "DEEP_RECOVERY_REJECTED"
    assert json.loads(acc_r_out.read_text(encoding="utf-8"))["code"] == "DEEP_RECOVERY_REJECTED"
    for subcmd in ("recover-binding", "recover-acceptance"):
        assert us.main([subcmd, "--cycle", str(cycle_dir), "--dry-run", "--force-lock"]) == 2
        assert us.main([subcmd, "--cycle", str(cycle_dir), "--dry-run", "--force-lock", "--lock-reason", "a", "--reason", "b"]) == 2


def test_static_hardening_malformed_inputs_report_errors_without_crashing(tmp_path: Path) -> None:
    policy_result = rt.new_result("POLICY")
    policy_cycle = checks.Cycle(
        path=tmp_path,
        json={
            "policy": {
                "score_weights": {"a": 100},
                "core_claim_verification_rate": 1,
                "score_bands": [{"min_fraction": None, "max_fraction": 1}],
                "scope_tier": "Lite",
                "review_profile": "LITE_SINGLE_REVIEW",
            },
            "requirements": {},
        },
    )
    checks.check_policy(policy_result, policy_cycle)
    conditions = {error["condition"] for error in policy_result["errors"]}
    assert any(condition.startswith("C03_SCORE_BAND_INVALID") for condition in conditions)

    workflow_result = rt.new_result("WORKFLOW")
    event: dict[str, Any] = {
        "from_state": "AUTHORING",
        "to_state": None,
        "actor": "anything-roadmap",
        "occurred_at": "2026-12-14T00:00:00+08:00",
        "input_hashes": {},
        "gate_results": {},
        "reason": "malformed",
    }
    workflow_cycle = checks.Cycle(
        path=tmp_path,
        json={
            "workflow": {
                "current_state": None,
                "state_history": [event],
                "last_transition": event,
            }
        },
    )
    checks.check_workflow(workflow_result, workflow_cycle, rt.Transitions())
    workflow_conditions = {error["condition"] for error in workflow_result["errors"]}
    assert any(condition.startswith("C11_ILLEGAL_TRANSITION: AUTHORING -> None") for condition in workflow_conditions)


def test_expected_package_payload_tolerates_malformed_shards() -> None:
    assert checks.expected_package_payload({"shards": None}, "SHARD", "s1")["reviewed_node_ids"] == []
    payload = checks.expected_package_payload(
        {"shards": [None, {"shard_id": "s1", "node_ids": ["kp-1"]}]},
        "SHARD",
        "s1",
    )
    assert payload["reviewed_node_ids"] == ["kp-1"]
    assert checks.expected_package_payload(
        {"shards": [{"shard_id": "s1", "node_ids": None}]},
        "SHARD",
        "s1",
    )["reviewed_node_ids"] == []


def test_check_policy_mixed_invalid_score_bands_reports_all_diagnostics(tmp_path: Path) -> None:
    valid_policy = json.loads((rt.TEMPLATE_DIR / "quality-policy.lite.json").read_text(encoding="utf-8"))
    valid_result = rt.new_result("POLICY")
    checks.check_policy(
        valid_result,
        checks.Cycle(path=tmp_path, json={"policy": valid_policy, "requirements": {}}),
    )
    assert valid_result["errors"] == []

    mixed_policy = json.loads(json.dumps(valid_policy))
    mixed_policy["score_bands"] = [
        {"label": "low", "min_fraction": 0, "max_fraction": 0.8},
        {"label": "inverted", "min_fraction": 0.8, "max_fraction": 0.6},
        {"label": "invalid", "min_fraction": 0.6, "max_fraction": None},
    ]
    mixed_result = rt.new_result("POLICY")
    checks.check_policy(
        mixed_result,
        checks.Cycle(path=tmp_path, json={"policy": mixed_policy, "requirements": {}}),
    )
    conditions = [error["condition"] for error in mixed_result["errors"]]
    assert conditions == [
        "C03_SCORE_BAND_INVALID: band fractions must be numbers",
        "C03_SCORE_BANDS_NOT_COVERING_UNIT_INTERVAL",
        "C03_SCORE_BAND_INVERTED",
    ]


def test_chromium_launch_args_merge_windows_lockout_features(tmp_path: Path) -> None:
    """Windows-only lockout protection must merge with existing --disable-features."""
    if not shutil.which("node"):
        pytest.skip("Node.js is required for launch-argument tests")
    check_nav_mjs = Path(__file__).resolve().parents[1] / "skills/anything-roadmap/scripts/check_navigation.mjs"
    driver = tmp_path / "test_launch_args.mjs"
    driver.write_text(
        f"""
import assert from "node:assert/strict";
import {{ pathToFileURL }} from "node:url";

const mod = await import(pathToFileURL({json.dumps(str(check_nav_mjs))}).href);
const lockout = ["AutofillAiWalletPrivatePasses", "AutofillAmbientAutofill"];
assert.equal(mod.WINDOWS_CHROMIUM_LOCKOUT_ARG, "--disable-features=" + lockout.join(","));

const features = args => {{
  const switches = args.filter(arg => typeof arg === "string" && arg.startsWith("--disable-features="));
  assert.equal(switches.length, 1, "expected exactly one --disable-features switch");
  return switches[0].slice("--disable-features=".length).split(",").filter(Boolean);
}};

const base = [
  "--headless=new", "--no-sandbox",
  "--disable-features=ExistingA,ExistingB",
  "about:blank",
];
const windows = mod.buildChromiumLaunchArgs(base, {{ platform: "win32" }});
const windowsFeatures = features(windows);
for (const feature of ["ExistingA", "ExistingB", ...lockout]) {{
  assert.ok(windowsFeatures.includes(feature), "missing feature " + feature);
}}
assert.equal(new Set(windowsFeatures).size, windowsFeatures.length);
for (const arg of ["--headless=new", "--no-sandbox", "about:blank"]) {{
  assert.ok(windows.includes(arg), "lost launch argument " + arg);
}}
assert.deepEqual(base, [
  "--headless=new", "--no-sandbox",
  "--disable-features=ExistingA,ExistingB",
  "about:blank",
], "input arguments must not be mutated");

const merged = mod.buildChromiumLaunchArgs([
  "--disable-features=Alpha",
  "--user-data-dir=profile",
  "--disable-features=Beta,Alpha",
  "--disable-features=",
], {{ platform: "win32" }});
const mergedFeatures = features(merged);
assert.deepEqual(mergedFeatures.filter(feature => feature === "Alpha"), ["Alpha"]);
assert.ok(mergedFeatures.includes("Beta"));
assert.equal(new Set(mergedFeatures).size, mergedFeatures.length);
assert.ok(merged.includes("--user-data-dir=profile"));

const alreadyProtected = mod.buildChromiumLaunchArgs([
  "--disable-features=AutofillAmbientAutofill,AutofillAiWalletPrivatePasses",
], {{ platform: "win32" }});
assert.deepEqual(features(alreadyProtected).sort(), [...lockout].sort());

for (const platform of ["linux", "darwin"]) {{
  const unchanged = mod.buildChromiumLaunchArgs(base, {{ platform }});
  assert.deepEqual(unchanged, base, platform + " must preserve launch arguments");
  assert.ok(unchanged.every(arg => !arg.includes("AutofillAiWalletPrivatePasses") &&
    !arg.includes("AutofillAmbientAutofill")));
}}
""",
        encoding="utf-8",
    )
    proc = subprocess.run(["node", str(driver)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + "\n" + proc.stderr
