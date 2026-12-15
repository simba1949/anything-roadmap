"""Validate raw check_navigation output and archived split-session evidence."""
from __future__ import annotations

from typing import cast

REQUIRED_SESSIONS = {(1440, 900, 100), (1024, 768, 100), (390, 844, 100),
                     (320, 720, 100), (390, 844, 150)}


def architecture_inventory(nodes: list[dict]) -> tuple[set[str], set[tuple[str, str]]]:
    ids = {str(node.get("id")) for node in nodes}
    edges = {(str(node.get("id")), str(target)) for node in nodes
             for target in (node.get("prerequisites") or []) if isinstance(target, str)}
    return ids, edges


def _ordered_children_map(
    nodes: list[dict],
) -> tuple[list[str], dict[str, list[str]], dict[str, str | None], dict[str, str]]:
    """Return (roots, children_of, parent_of, type_of) following approved outline order."""
    by_id: dict[str, dict] = {}
    parent_of: dict[str, str | None] = {}
    type_of: dict[str, str] = {}
    roots: list[str] = []
    fallback_children: dict[str, list[str]] = {}
    for node in nodes:
        nid = str(node.get("id"))
        by_id[nid] = node
        type_of[nid] = str(node.get("type") or "")
        pid = node.get("parent_id")
        parent_of[nid] = str(pid) if pid is not None else None
    for node in nodes:
        nid = str(node.get("id"))
        pid = parent_of[nid]
        if pid is None or pid not in by_id:
            roots.append(nid)
        else:
            fallback_children.setdefault(pid, []).append(nid)
    children_of: dict[str, list[str]] = {}
    for nid, node in by_id.items():
        fb = fallback_children.get(nid, [])
        fb_set = set(fb)
        ordered: list[str] = []
        seen: set[str] = set()
        for raw in node.get("child_ids") or []:
            cid = str(raw)
            if cid in fb_set and cid not in seen:
                ordered.append(cid)
                seen.add(cid)
        for cid in fb:
            if cid not in seen:
                ordered.append(cid)
                seen.add(cid)
        if ordered:
            children_of[nid] = ordered
    return roots, children_of, parent_of, type_of


def root_module_map(nodes: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Return (ordered_root_ids, node_id -> top_level_root_id) following architecture order."""
    parent_of: dict[str, str | None] = {}
    roots: list[str] = []
    for node in nodes:
        nid = str(node.get("id"))
        pid = node.get("parent_id")
        parent_of[nid] = str(pid) if pid is not None else None
        if pid is None:
            roots.append(nid)
    root_of: dict[str, str] = {}
    for nid in parent_of:
        cur = nid
        seen: set[str] = set()
        while parent_of.get(cur) is not None and parent_of[cur] in parent_of and cur not in seen:
            seen.add(cur)
            cur = str(parent_of[cur])
        root_of[nid] = cur
    return roots, root_of


def learning_path_order_errors(order: list[str], nodes: list[dict]) -> list[str]:
    """Validate that a learning path is a single progressive order with no container inversion or interleaving."""
    ids, edges = architecture_inventory(nodes)
    errors: list[str] = []
    if len(order) != len(ids) or set(order) != ids:
        errors.append("path does not cover approved nodes exactly once")
        return errors
    positions = {nid: idx for idx, nid in enumerate(order)}
    for node_id, dep_id in sorted(edges):
        if dep_id not in positions or positions[dep_id] >= positions[node_id]:
            errors.append(f"prerequisite violation: {dep_id} must precede {node_id}")
    roots, children_of, parent_of, type_of = _ordered_children_map(nodes)
    for nid, pid in parent_of.items():
        if pid is not None and pid in positions and positions[pid] >= positions[nid]:
            errors.append(f"hierarchy violation: parent {pid} must precede child {nid}")
    _, root_of = root_module_map(nodes)
    compressed_roots: list[str] = []
    for nid in order:
        r = root_of.get(nid, nid)
        if not compressed_roots or compressed_roots[-1] != r:
            compressed_roots.append(r)
    seen_roots: set[str] = set()
    interleaved: list[str] = []
    for r in compressed_roots:
        if r in seen_roots and r not in interleaved:
            interleaved.append(r)
        seen_roots.add(r)
    has_modules = any(type_of.get(r) == "module" for r in roots)
    if interleaved:
        errors.append(
            "%s interleaving detected: %s split across non-contiguous segments (%s)"
            % ("module" if has_modules else "section", ", ".join(interleaved), " -> ".join(compressed_roots))
        )
    elif compressed_roots != roots:
        errors.append(
            "%s order reversed: path order %s differs from outline order %s"
            % ("module" if has_modules else "outline", " -> ".join(compressed_roots), " -> ".join(roots))
        )

    def _subtree(container_id: str) -> set[str]:
        members: set[str] = set()
        stack = [container_id]
        while stack:
            cur = stack.pop()
            if cur in members:
                continue
            members.add(cur)
            stack.extend(children_of.get(cur, []))
        return members

    root_set = set(roots)
    for nid in order:
        if nid not in children_of:
            continue
        if nid not in root_set:
            sub = _subtree(nid)
            sub_positions = [positions[x] for x in sub]
            if max(sub_positions) - min(sub_positions) + 1 != len(sub):
                kind = type_of.get(nid) or "container"
                errors.append(
                    f"{kind} interleaving detected: {nid} split across non-contiguous segments"
                )
        expected_children = children_of[nid]
        if len(expected_children) > 1:
            actual_children = sorted(expected_children, key=lambda cid: positions[cid])
            if actual_children != expected_children:
                kind = "topic" if any(type_of.get(cid) == "topic" for cid in expected_children) else "child"
                errors.append(
                    f"{kind} order reversed under {nid}: path order {' -> '.join(actual_children)} "
                    f"differs from outline order {' -> '.join(expected_children)}"
                )
    return errors


def browser_problem(evidence: dict, source, nodes: list[dict], *, historical: bool = False) -> str | None:
    """Return the first contradictory observation, never inferring execution from labels."""
    views = evidence.get("viewports")
    if not isinstance(views, list) or not views:
        return "missing viewport observations"
    if historical and "sessions" not in evidence and all(isinstance(v, str) for v in views):
        if evidence.get("ok", True) is not True or evidence.get("remoteRequests") or evidence.get("runtimeErrors"):
            return "historical browser run failed"
        if not {"1440x900", "1024x768", "390x844"}.issubset(views):
            return "missing historical viewport"
        return None
    if evidence.get("ok") is not True or evidence.get("error"):
        return "browser run did not succeed"
    if evidence.get("remoteRequests") != [] or evidence.get("runtimeErrors") != []:
        return "remote requests or runtime errors are present or unreported"
    if source is None or evidence.get("source_sha256") != source.sha256:
        return "Markdown source hash differs"
    features = evidence.get("features")
    if not isinstance(features, dict) or any(features.get(f"H{i:02}") != "PASS" for i in range(1, 12)):
        return "browser feature results are incomplete or contradictory"
    sessions = evidence.get("sessions", views)
    if not isinstance(sessions, list) or not sessions:
        return "missing sessions"
    ids, edges = architecture_inventory(nodes)
    parent_of = {str(n.get("id")): (str(n["parent_id"]) if n.get("parent_id") is not None else None) for n in nodes}
    type_of = {str(n.get("id")): str(n.get("type") or "") for n in nodes}
    modules = sum(n.get("type") == "module" for n in nodes)
    topics = sum(n.get("type") == "topic" for n in nodes)
    expected = {"articles": len(ids), "pathCount": len(ids), "pathDeclared": len(ids),
                "topics": topics, "topicRows": topics, "modules": modules, "moduleRows": modules,
                "dependencies": len(edges)}
    observed: set[tuple[int, int, int]] = set()
    for session in sessions:
        if not isinstance(session, dict):
            return "viewport labels alone cannot establish a browser session"
        raw_key = tuple(session.get(k) for k in ("width", "height", "scale"))
        if not all(type(n) is int and n > 0 for n in raw_key):
            return "invalid session dimensions"
        key = cast(tuple[int, int, int], raw_key)
        observed.add(key)
        if any(session.get(k) != "PASS" for k in ("home_transition", "panel_switching", "interaction", "themeToggle")):
            return f"{key} navigation, theme or interaction failed"
        if session.get("module_layout") not in ("PASS", "NOT_APPLICABLE"):
            return f"{key} module layout failed"
        home, roster, theme = (session.get(k) for k in ("home", "roster", "defaultTheme"))
        if not isinstance(home, dict) or type(home.get("statsCount")) is not int or home["statsCount"] < 5:
            return f"{key} missing home statistics"
        if not isinstance(theme, dict) or theme.get("theme") != "dark":
            return f"{key} default theme differs"
        if not isinstance(roster, dict) or any(
            type(roster.get(k)) is not int or roster[k] != value for k, value in expected.items()
        ):
            return f"{key} roster or path coverage differs"
        if modules and session.get("module_layout") != "PASS":
            return f"{key} module layout was not checked"
        order = roster.get("pathOrder")
        if (not isinstance(order, list) or len(order) != len(ids)
                or not all(isinstance(x, str) for x in order) or set(order) != ids):
            return f"{key} path does not cover approved nodes exactly once"
        positions = {node: i for i, node in enumerate(order)}
        if roster.get("topology") is not True or any(
            dep not in positions or positions[dep] >= positions[node] for node, dep in edges
        ):
            return f"{key} path violates prerequisites"
        if not historical:
            order_issues = learning_path_order_errors(order, nodes)
            if order_issues:
                return f"{key} {order_issues[0]}"
        search = session.get("search")
        state = session.get("searchState")
        active = state.get("activeNodes") if isinstance(state, dict) else None
        if (not isinstance(state, dict) or not isinstance(search, dict)
                or search.get("visible") is not True or not isinstance(active, list) or len(active) != 1):
            return f"{key} search did not select a single result"
        query = search.get("query")
        if (not isinstance(query, str) or query not in ids or active != ["node-" + query]
                or state.get("hash") != "#node-" + query):
            return f"{key} selected node and search target differ"
        current_nodes = state.get("currentNodes")
        if not isinstance(current_nodes, list) or not current_nodes or not all(isinstance(x, str) for x in current_nodes):
            return f"{key} selected node and search target differ"
        chain: set[str] = set()
        cursor: str | None = query
        while cursor is not None and cursor not in chain:
            chain.add(cursor)
            cursor = parent_of.get(cursor)
        parent_id = parent_of.get(query)
        direct_in_sidebar = (
            parent_id is None
            or type_of.get(query) in ("module", "topic")
            or type_of.get(parent_id) == "module"
        )
        if not set(current_nodes).issubset(chain):
            return f"{key} selected node and search target differ"
        if direct_in_sidebar and query not in current_nodes:
            return f"{key} selected node and search target differ"
        if not direct_in_sidebar and query not in current_nodes and parent_id not in current_nodes:
            return f"{key} selected node and search target differ"
        download = session.get("download")
        if (not isinstance(download, dict) or download.get("exact") is not True
                or download.get("bytes") != source.size or download.get("sha256") != source.sha256):
            return f"{key} download does not match Markdown"
    if "sessions" in evidence:
        labels = {f"{w}x{h}" for w, h, _ in observed}
        if not all(isinstance(v, str) for v in views) or set(views) != labels:
            return "viewport labels disagree with sessions"
    if not REQUIRED_SESSIONS.issubset(observed):
        return f"missing sessions {sorted(REQUIRED_SESSIONS - observed)}"
    return None
