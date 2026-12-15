"""Native single-turn blind review. Trust host-owned logs, never paths from a cycle."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid


def session_file(host, sid):
    if str(uuid.UUID(sid)) != sid:
        raise ValueError("invalid session id")
    if host == "codex":
        root = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "sessions"
        pattern = "*/*/*/rollout-*-" + sid + ".jsonl"
    elif host == "claude":
        root = Path(os.getenv("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
        pattern = "*/" + sid + ".jsonl"
    else:
        raise ValueError("unknown host")
    matches = list(root.glob(pattern))
    if len(matches) != 1 or not matches[0].resolve().is_relative_to(root.resolve()):
        raise ValueError("native session unavailable or ambiguous")
    return matches[0]


def active_model(host):
    sid = os.getenv("CODEX_THREAD_ID" if host == "codex" else "CLAUDE_CODE_SESSION_ID")
    if not sid:
        return "", ""
    # Only retain model metadata from the active session.
    model = effort = ""
    with session_file(host, sid).open(encoding="utf8") as stream:
        for line in stream:
            if '"turn_context"' not in line and '"assistant"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if host == "codex" and row.get("type") == "turn_context":
                model = row["payload"]["model"]
                effort = row["payload"].get("effort") or ""
            if host == "claude" and row.get("type") == "assistant":
                model = row["message"].get("model", "")
    return model, effort


def identity():
    host = os.getenv("ROADMAP_NATIVE_HOST") or (
        "claude" if os.getenv("CLAUDECODE") or os.getenv("CLAUDE_CODE_SESSION_ID") else
        "codex" if os.getenv("CODEX_THREAD_ID") else "")
    model = os.getenv("ROADMAP_REVIEW_MODEL", "").strip()
    effort = os.getenv("CLAUDE_CODE_EFFORT_LEVEL", "") if host == "claude" else ""
    if host and not model:
        model, inferred = active_model(host)
        effort = inferred or effort
        if not model and host == "claude":
            model = os.getenv("ANTHROPIC_MODEL", "")
    return host, model, os.getenv("ROADMAP_REVIEW_EFFORT", effort)


def executable(host):
    if host == "codex":
        app = os.getenv("CODEX_APP_RUNTIME_CLI_PATH")
        if app and Path(app).is_file():
            return app
    return shutil.which(host) if host in ("codex", "claude") else None


def prompt(request):
    return json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def read_session(request, sid, *, anchor_time=None):
    b = request["binding"]
    host = b["host"]
    path = session_file(host, sid)
    data = path.read_bytes()
    events = [json.loads(line) for line in data.splitlines() if line.strip()]
    users, answers, models, stamps = [], [], set(), []
    if host == "codex":
        meta = [e["payload"] for e in events if e["type"] == "session_meta"]
        if len(meta) != 1 or meta[0]["id"] != sid or meta[0].get("forked_from_id"):
            raise ValueError("not a fresh session")
        if meta[0].get("source") != "exec":
            raise ValueError("unexpected native origin")
    modern = any(e.get("type") == "event_msg" and e["payload"].get("type") == "item_completed"
                 and e["payload"].get("item", {}).get("type") == "UserMessage" for e in events)
    for event in events:
        kind = event.get("type")
        if host == "codex":
            item = event.get("payload", {})
            if kind == "turn_context":
                models.add(item["model"])
                if b["effort"] and item.get("effort") != b["effort"]:
                    raise ValueError("reasoning effort mismatch")
            if kind == "response_item" and "call" in item.get("type", ""):
                raise ValueError("tool use in blind review")
            if modern:
                if kind != "response_item" or item.get("type") != "message":
                    continue
                role = item["role"]
                if role not in ("user", "assistant") or item.get("phase") == "commentary":
                    continue
                text = "".join(c["text"] for c in item["content"])
                if role == "user" and not users and text.startswith("# AGENTS.md instructions for "):
                    continue
                (users if role == "user" else answers).append(text)
            else:
                if kind != "event_msg" or item.get("type") not in ("user_message", "agent_message"):
                    continue
                if item.get("phase") == "commentary":
                    continue
                target = users if item["type"] == "user_message" else answers
                target.append(item["message"])
        else:
            if kind not in ("user", "assistant"):
                continue
            if event.get("sessionId") != sid or event.get("isSidechain"):
                raise ValueError("unexpected session")
            item = event["message"]
            content = item["content"]
            if isinstance(content, list):
                if any(c["type"] not in ("text", "thinking", "redacted_thinking") for c in content):
                    raise ValueError("tool use in blind review")
                content = "".join(c["text"] for c in content if c["type"] == "text")
            if kind == "assistant":
                models.add(item["model"])
            if not content:
                continue
            (users if kind == "user" else answers).append(content)
        stamps.append(datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00")).timestamp())
    now = time.time() if anchor_time is None else float(anchor_time)
    if (models != {b["model"]} or users != [prompt(request)] or len(answers) != 1
            or not stamps or not now - 90 * 86400 <= stamps[0] <= stamps[-1] <= now + 5):
        raise ValueError("unverified native input, model, time or final output")
    return dict(session=sid, log_sha256=hashlib.sha256(data).hexdigest(),
                transcript=answers[0], binding=b, started=stamps[0], ended=stamps[-1])


def launch(request, folder, save):
    b = request["binding"]
    host = b["host"]
    cmd = [executable(host)]
    if not cmd[0]:
        raise ValueError("native executable unavailable")
    if host == "codex":
        cmd += ["exec", "--json", "--skip-git-repo-check", "--sandbox", "read-only",
                "--ignore-user-config", "--model", b["model"]]
        if b["effort"]:
            cmd += ["-c", "model_reasoning_effort=" + json.dumps(b["effort"])]
        cmd += ["-"]
    else:
        sid = str(uuid.uuid4())
        save(folder / "session", sid.encode())
        cmd += ["-p", "--session-id", sid, "--output-format", "json", "--tools", "",
                "--strict-mcp-config", "--model", b["model"]]
        if b["effort"]:
            cmd += ["--effort", b["effort"]]
    env = {k: v for k, v in os.environ.items() if not k.startswith("ROADMAP_")
           and k not in ("CLAUDECODE", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDE_CODE_SESSION_ID")}
    if host == "codex":
        env.pop("OPENAI_API_KEY", None)
        env.pop("CODEX_API_KEY", None)
        login = subprocess.run([cmd[0], "login", "status"], capture_output=True, env=env, timeout=20)
        if login.returncode or b"chatgpt" not in (login.stderr + login.stdout).lower():
            raise ValueError("native ChatGPT login unavailable")
    with tempfile.TemporaryDirectory(dir=folder) as cwd:
        try:
            proc = subprocess.run(cmd, input=prompt(request).encode(), env=env, cwd=cwd,
                                  capture_output=True, timeout=900)
        except subprocess.TimeoutExpired as exc:
            save(folder / "stdout", exc.stdout or b"")
            save(folder / "stderr", exc.stderr or b"")
            raise
    save(folder / "stdout", proc.stdout)
    save(folder / "stderr", proc.stderr)
    save(folder / "exit", str(proc.returncode).encode())
    if proc.returncode:
        raise ValueError("native process exit %s" % proc.returncode)
    return replay(request, folder, save)


def replay(request, folder, save):
    """Reconcile only original host stdout against an independently located session."""
    if ((folder / "exit").read_bytes() != b"0"
            or (folder / "request.json").read_bytes() != prompt(request).encode()):
        raise ValueError("unmatched or failed run")
    stdout = (folder / "stdout").read_bytes()
    if request["binding"]["host"] == "codex":
        events = [json.loads(line) for line in stdout.splitlines() if line]
        if events[-1]["type"] != "turn.completed":
            raise ValueError("unfinished turn")
        sid, = [e["thread_id"] for e in events if e["type"] == "thread.started"]
        text, = [e["item"]["text"] for e in events if e["type"] == "item.completed"
                 and e["item"]["type"] == "agent_message" and e["item"].get("phase") != "commentary"]
    else:
        output = json.loads(stdout)
        sid = output["session_id"]
        if (folder / "session").read_text() != sid or output.get("is_error"):
            raise ValueError("Claude execution failed")
        text = output["result"]
    transcript = folder / "transcript"
    if not transcript.exists():
        save(transcript, text.encode())
    if transcript.read_bytes() != text.encode():
        raise ValueError("frozen transcript differs")
    record = read_session(request, sid)
    if record["transcript"] != text:
        raise ValueError("stdout and host transcript differ")
    return record
