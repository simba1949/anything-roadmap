"""Shared reviewer calibration. E2 host logs and E3 signed execution."""
import argparse
import base64
import hashlib
import json
import inspect
import native_review
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent
LIMITS = dict(defect_recall_min=.80, dimension_agreement_min=.70,
              clean_false_positive_rate_max=.20, clean_p0_false_positives_max=0)
PREFIX = "05-review/calibration/"
LIMITED = "未证实评审者检出率与误报率，独立评审及核心 Claim 核验仍须执行。"
VALID = "仅覆盖绑定模型、策略及基准样本，不能替代本次独立评审。"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode()


def _reject_constant(name):
    raise ValueError("non-finite JSON constant: " + name)


def decode(data):
    def unique(items):
        if len(dict(items)) != len(items):
            raise ValueError("duplicate key")
        return dict(items)
    if data.startswith(b"\xef\xbb\xbf"):
        raise ValueError("UTF-8 BOM not allowed")
    return json.loads(data.decode("utf8"), object_pairs_hook=unique, parse_constant=_reject_constant)


def policy_errors(policy):
    mode = policy.get("calibration_policy")
    allowed = {"BEST_EFFORT", "REQUIRED"}
    if policy.get("scope_tier") == "Lite":
        allowed.add("OPTIONAL")
    if policy.get("assurance_tier") == "HIGH_ASSURANCE":
        allowed = {"REQUIRED"}
    errors = []
    if not isinstance(mode, str) or mode not in allowed or "calibration_required_by_tier" in policy:
        errors.append(("C03_CALIBRATION_POLICY_INVALID", "calibration_policy"))
    for key in ("calibration_min_defect_samples", "calibration_min_clean_samples"):
        table = policy.get(key)
        n = table.get(str(policy.get("scope_tier"))) if isinstance(table, dict) else None
        if type(n) is not int or n < 30:
            errors.append(("C03_CALIBRATION_MINIMUM", key))
    return errors


def benchmark(policy):
    samples, gold = [decode((ROOT / name).read_bytes()) for name in ("samples.json", "gold.json")]
    if set(samples) != set(gold) or len(set(samples.values())) != len(samples):
        raise ValueError("non-unique or missing samples")
    for key, row in gold.items():
        if (not row["rationale"] or row["severity"] not in (None, "P0", "P1")
                or (row["severity"] and row["dimension"] not in policy["score_weights"])):
            raise ValueError("invalid label " + key)
    defects = sum(bool(r["severity"]) for r in gold.values())
    for name, count in (("defect", defects), ("clean", len(gold) - defects)):
        if count < max(30, policy["calibration_min_" + name + "_samples"][policy["scope_tier"]]):
            raise ValueError("insufficient " + name)
    return samples, gold


def evaluate(rows, gold, dimensions):
    if not isinstance(rows, dict) or rows.keys() != gold.keys():
        raise ValueError("incomplete verdicts")
    hit = agree = fp = p0 = defects = 0
    for key, truth in gold.items():
        row = rows[key]
        severity = row["severity"]
        if severity not in (None, "P0", "P1") or not row["reason"].strip():
            raise ValueError("invalid finding")
        if (severity and row["dimension"] not in dimensions) or (not severity and row["dimension"] is not None):
            raise ValueError("unknown dimension")
        if truth["severity"]:
            defects += 1
            hit += bool(severity)
            agree += bool(severity and row["dimension"] == truth["dimension"])
        else:
            fp += bool(severity)
            p0 += severity == "P0"
    return score_counts(defects, len(gold) - defects, hit, agree, fp, p0)


def score_counts(defects, clean, hit, agree, fp, p0):
    if not (defects >= 30 and clean >= 30 and 0 <= agree <= hit <= defects and 0 <= p0 <= fp <= clean):
        raise ValueError("invalid calibration counts")
    metrics = dict(defect_recall=hit / defects, dimension_agreement=agree / defects,
                   clean_false_positive_rate=fp / clean, clean_p0_false_positives=p0)
    passed = (hit / defects >= LIMITS["defect_recall_min"]
              and agree / defects >= LIMITS["dimension_agreement_min"]
              and fp / clean <= LIMITS["clean_false_positive_rate_max"]
              and p0 <= LIMITS["clean_p0_false_positives_max"])
    return dict(metrics=metrics, thresholds=LIMITS, defect=defects, clean=clean, passed=passed)


def minimum(policy):
    if policy.get("assurance_tier") == "HIGH_ASSURANCE":
        return "E3"
    if policy.get("calibration_policy") == "REQUIRED" or policy["scope_tier"] != "Lite":
        return "E2"
    return "E1"


INSTRUCTION = ("只处理 samples 中的独立短题，禁止使用工具或查阅外部文件。逐条盲审，仅输出一个 JSON 对象，"
               "不要 Markdown 或前后说明。键为全部原始样本 ID。每个值必须包含 severity、dimension、reason。"
               "只报最严重 P0（核心事实错误）或 P1（违反硬约束），维度必须取自 dimensions。"
               "无严重缺陷时 severity 和 dimension 均为 JSON null。reason 给出简短中文判断依据。")


def context(policy, level=None, *, host=None, model=None, effort=None, config=None):
    samples, gold = benchmark(policy)
    detected_host, detected_model, detected_effort = native_review.identity()
    host = detected_host if host is None else host
    model = detected_model if model is None else model
    effort = detected_effort if effort is None else effort
    config = os.getenv("ROADMAP_REVIEW_CONFIG", "default") if config is None else config
    key = os.environ.get("ROADMAP_CALIBRATION_PUBLIC_KEY")
    level = level or ("E3" if minimum(policy) == "E3" or key else "E2")
    if not model:
        raise RuntimeError("MODEL_UNAVAILABLE")
    if level == "E3":
        if not key or not Path(key).is_file() or not shutil.which("openssl"):
            raise RuntimeError("TRUST_KEY_OR_OPENSSL_UNAVAILABLE")
        host = "signed"
    elif host not in ("codex", "claude"):
        raise RuntimeError("NATIVE_HOST_UNAVAILABLE")
    # This benchmark measures single-finding classification, not project consensus.
    criteria = {k: policy.get(k) for k in ("score_weights", "score_bands", "release_threshold",
                "core_claim_verification_rate", "risk_class")}
    reviewer = ROOT.parents[2] / "anything-roadmap-map-reviewer/SKILL.md"
    if not reviewer.is_file():
        raise RuntimeError("REVIEWER_SKILL_MISSING")
    reviewer_bytes = reviewer.read_bytes().replace(b"\r\n", b"\n")
    binding = dict(level=level, host=host, model=model, effort=effort,
                   policy=digest(encode(criteria)), scope="single-finding-v1",
                   key=digest(Path(key).read_bytes()) if level == "E3" else None,
                   rules=digest(encode([INSTRUCTION, LIMITS, inspect.getsource(evaluate),
                                       inspect.getsource(score_counts), digest(reviewer_bytes)])),
                   benchmark=digest(encode([samples, gold])),
                   config=config)
    request = dict(binding=binding, samples=samples, dimensions=sorted(policy["score_weights"]),
                   instruction=INSTRUCTION)
    return request, gold, key


def verify(raw, ctx, scratch, *, anchor_time=None):
    request, gold, key = ctx
    envelope = decode(raw)
    if request["binding"]["level"] == "E1":
        if envelope["request"] != request or envelope["status"] != "INCONCLUSIVE":
            raise ValueError("diagnostic mismatch")
        metrics = evaluate(decode(envelope["transcript"].encode()), gold, request["dimensions"])
        metrics.pop("passed")
        if metrics != envelope["report"]:
            raise ValueError("diagnostic metric mismatch")
        return metrics
    if request["binding"]["level"] == "E2":
        if (envelope.get("binding") != request["binding"]):
            raise ValueError("native binding mismatch")
        actual = native_review.read_session(request, envelope["session"], anchor_time=anchor_time)
        if encode(actual) != raw:
            raise ValueError("native log mismatch")
        return evaluate(decode(actual["transcript"].encode()), gold, request["dimensions"])
    if set(envelope) != {"payload", "signature"}:
        raise ValueError("unexpected envelope fields")
    payload, signature = [base64.b64decode(envelope[k], validate=True) for k in ("payload", "signature")]
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        sig = Path(work) / "signature"
        sig.write_bytes(signature)
        subprocess.run(["openssl", "dgst", "-sha256", "-verify", key, "-signature", str(sig)],
                       input=payload, check=True, capture_output=True, timeout=15)
    data = decode(payload)
    now = time.time() if anchor_time is None else float(anchor_time)
    if (data["binding"] != request["binding"] or not data["run_id"].strip()
            or data["execution"] != "PRODUCTION" or not data["transcript"].strip()
            or not now - 90 * 86400 <= data["started"] <= data["ended"] <= now + 5):
        raise ValueError("stale or mismatched host execution")
    rows = decode(data["transcript"].encode())
    return evaluate(rows, gold, request["dimensions"])


def registry():
    return Path(os.getenv("ROADMAP_CALIBRATION_REGISTRY", Path.home() / ".anything-roadmap/calibration"))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(uuid.uuid4().hex + ".tmp")
    with tmp.open("wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    for attempt in range(5):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 4:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05 * (attempt + 1))


def disclosure(policy, reason, status="NOT_CALIBRATED", raw=None, ctx=None):
    try:
        model = ctx[0]["binding"]["model"] if ctx else native_review.identity()[1]
    except Exception:
        model = ""
    return dict(policy=policy["calibration_policy"], status=status, reason=reason,
                model=model or "UNKNOWN",
                evidence_level=ctx[0]["binding"]["level"] if raw else "NONE",
                minimum_level=minimum(policy),
                limitations=VALID if status == "PASS_WITH_EVIDENCE" else LIMITED,
                calibration_set_version=ctx[0]["binding"]["benchmark"] if raw else None,
                evidence_ref=PREFIX + digest(raw) + ".json" if raw else None)


def execute(ctx, folder):
    run = folder / f"{time.time_ns()}-{uuid.uuid4().hex[:8]}"
    run.mkdir()
    body = encode(ctx[0])
    save(run / "request.json", body)
    if ctx[0]["binding"]["level"] == "E2":
        try:
            raw = encode(native_review.launch(ctx[0], run, save))
        except Exception:
            # E1 is retained only for diagnosis. No unverified input can confer a pass.
            if (run / "transcript").is_file():
                transcript = (run / "transcript").read_bytes()
                report = evaluate(decode(transcript), ctx[1], ctx[0]["dimensions"])
                report.pop("passed")
                diagnostic = dict(ctx[0], binding=dict(ctx[0]["binding"], level="E1"))
                raw = encode(dict(request=diagnostic, transcript=transcript.decode(), report=report,
                                  status="INCONCLUSIVE"))
                save(run / "diagnostic.json", raw)
                return raw, report
            raise
    else:
        runner = os.environ["ROADMAP_CALIBRATION_RUNNER"]
        cmd = [sys.executable, "-I", runner] if runner.lower().endswith(".py") else [runner]
        try:
            proc = subprocess.run(cmd, input=body, capture_output=True, cwd=run, timeout=900)
        except subprocess.TimeoutExpired as exc:
            save(run / "stdout", exc.stdout or b"")
            save(run / "stderr", exc.stderr or b"")
            raise
        raw = proc.stdout
        save(run / "stdout", raw)
        save(run / "stderr", proc.stderr)
        save(run / "exit", str(proc.returncode).encode())
        if proc.returncode:
            raise ValueError("HOST_EXIT_%d_RUN_%s" % (proc.returncode, run.name))
    report = verify(raw, ctx, folder)
    save(folder / (run.name + ".verified"), raw)
    return raw, report


def publish(policy, cycle, ctx, raw, report, reason):
    if "passed" not in report:
        ctx = context(policy, "E1")
        verify(raw, ctx, None)
        status = "INCONCLUSIVE"
        reason = "NATIVE_LOG_UNVERIFIED"
    else:
        status = "PASS_WITH_EVIDENCE" if report["passed"] else "FAIL"
    result = disclosure(policy, reason, status, raw, ctx)
    folder = registry() / digest(encode(ctx[0]["binding"]))
    save(folder / (digest(raw) + ".report.json"), encode(dict(report, calibration=result)))
    if cycle:
        target = cycle / result["evidence_ref"]
        if not target.resolve().is_relative_to(cycle.resolve()):
            raise ValueError("unsafe evidence destination")
        save(target, raw)
    return result


def resolve_bundle(policy, *, force=False, native_once=False):
    """Resolve calibration and return (disclosure_block, raw_evidence_bytes_or_none) without writing to a cycle."""
    if policy.get("calibration_policy") == "OPTIONAL" and not force and not native_once:
        return disclosure(policy, "OPTIONAL_SKIPPED"), None
    reasons, candidates = [], []
    levels = ("E3",) if minimum(policy) == "E3" else ("E2", "E3")
    if native_once:
        levels = tuple(level for level in levels if level == "E2")
    try:
        if policy_errors(policy):
            raise ValueError("invalid policy")
        for level in levels:
            try:
                ctx = context(policy, level)
                folder = registry() / digest(encode(ctx[0]["binding"]))
                if not force:
                    for path in sorted(folder.glob("*.verified"), reverse=True):
                        try:
                            raw = path.read_bytes()
                            report = verify(raw, ctx, folder)
                        except Exception as exc:
                            reasons.append("INVALID_CACHE_" + type(exc).__name__)
                            continue
                        return publish(policy, None, ctx, raw, report, "REUSED"), raw
                if level == "E2" and not force:
                    for archived in sorted(folder.glob("*/stdout"), reverse=True):
                        if (folder / (archived.parent.name + ".verified")).exists():
                            continue  # Never bless changed host logs by regenerating a frozen record.
                        try:
                            raw = encode(native_review.replay(ctx[0], archived.parent, save))
                            report = verify(raw, ctx, folder)
                        except Exception:
                            continue
                        save(folder / (archived.parent.name + ".verified"), raw)
                        return publish(policy, None, ctx, raw, report, "REUSED"), raw
                runner = os.getenv("ROADMAP_CALIBRATION_RUNNER")
                if level == "E2":
                    if not native_review.executable(ctx[0]["binding"]["host"]):
                        reasons.append("NATIVE_RUNNER_UNAVAILABLE")
                        continue
                    if not native_once and os.getenv("ROADMAP_NATIVE_AUTHORIZED") != "1":
                        reasons.append("NATIVE_BUDGET_NOT_AUTHORIZED")
                        continue
                elif not runner or not Path(runner).is_absolute() or not Path(runner).is_file():
                    reasons.append("SIGNED_RUNNER_UNAVAILABLE")
                    continue
                candidates.append((ctx, folder))
            except Exception as exc:
                reasons.append(str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__)
        if not candidates:
            return disclosure(policy, ",".join(dict.fromkeys(reasons)) or "E3_REQUIRED", "INCONCLUSIVE"), None
        ctx, folder = candidates[0]
        folder.mkdir(parents=True, exist_ok=True)
        raw, report = execute(ctx, folder)
        return publish(policy, None, ctx, raw, report, "EXECUTED"), raw
    except Exception as exc:
        detail = str(exc)[:160] if isinstance(exc, (RuntimeError, ValueError)) else "CHECK_HOST_LOG"
        return disclosure(policy, type(exc).__name__ + ": " + detail, "INCONCLUSIVE"), None


def resolve(policy, cycle=None, force=False, native_once=False):
    """Search every eligible tier before spending authorized inference budget."""
    result, raw = resolve_bundle(policy, force=force, native_once=native_once)
    if cycle and raw is not None and result.get("evidence_ref"):
        target = cycle / result["evidence_ref"]
        if not target.resolve().is_relative_to(cycle.resolve()):
            raise ValueError("unsafe evidence destination")
        save(target, raw)
    return result


def _evidence_binding(raw, level):
    envelope = decode(raw)
    if level == "E1":
        return (envelope.get("request") or {}).get("binding") or {}
    if level == "E2":
        return envelope.get("binding") or {}
    if level == "E3" and isinstance(envelope.get("payload"), str):
        payload = base64.b64decode(envelope["payload"], validate=True)
        return (decode(payload).get("binding")) or {}
    return {}


def problem(policy, cycle, block, *, anchor_time=None):
    if policy_errors(policy) or not isinstance(block, dict) or block.get("policy") != policy["calibration_policy"]:
        return "policy mismatch"
    if block.get("minimum_level") != minimum(policy):
        return "assurance mismatch"
    level = block.get("evidence_level")
    status = block.get("status")
    if not all(isinstance(block.get(k), str) and block[k].strip() for k in ("reason", "model", "limitations")):
        return "missing disclosure"
    if status not in ("PASS_WITH_EVIDENCE", "FAIL", "NOT_CALIBRATED", "INCONCLUSIVE"):
        return "unknown status"
    if status != "PASS_WITH_EVIDENCE" and policy["calibration_policy"] == "REQUIRED":
        return "required evidence missing"
    diagnostic = status == "INCONCLUSIVE" and level == "E1"
    if status in ("NOT_CALIBRATED", "INCONCLUSIVE") and not diagnostic:
        if level != "NONE":
            return "unsupported evidence level"
        if (status == "NOT_CALIBRATED" or block["reason"] == "OPTIONAL_SKIPPED") and policy["calibration_policy"] != "OPTIONAL":
            return "mandatory attempt skipped"
        if block.get("evidence_ref") or block.get("calibration_set_version") or block["limitations"] != LIMITED:
            return "unsupported claim"
        return None
    try:
        if not diagnostic and (level not in ("E2", "E3") or (minimum(policy) == "E3" and level != "E3")):
            return "insufficient evidence level"
        ref = block["evidence_ref"]
        if not isinstance(ref, str) or not ref.startswith(PREFIX) or len(ref) != len(PREFIX) + 69:
            return "invalid evidence reference"
        path = cycle / ref
        if not path.resolve().is_relative_to(cycle.resolve()) or path.parent.resolve() != (cycle / PREFIX).resolve():
            return "unsafe evidence path"
        raw = path.read_bytes()
        recorded = _evidence_binding(raw, level)
        # Active host sessions and explicit env overrides must never be bypassed by
        # self-declared recorded fields; only offline/cold verification without a
        # host session falls back to the recorded binding fields.
        detected_host, detected_model, detected_effort = native_review.identity()
        active_session = bool(
            os.getenv("ROADMAP_NATIVE_HOST")
            or os.getenv("CLAUDECODE")
            or os.getenv("CLAUDE_CODE_SESSION_ID")
            or os.getenv("CODEX_THREAD_ID")
        )
        has_model_override = bool(os.getenv("ROADMAP_REVIEW_MODEL", "").strip())
        has_effort_override = "ROADMAP_REVIEW_EFFORT" in os.environ or (
            detected_host == "claude" and "CLAUDE_CODE_EFFORT_LEVEL" in os.environ
        )
        host_arg = detected_host or (
            None if active_session else (recorded.get("host") if isinstance(recorded.get("host"), str) else None)
        )
        if active_session or has_model_override:
            model_arg = detected_model or None
        else:
            model_arg = detected_model or (recorded.get("model") if isinstance(recorded.get("model"), str) else None)
        if active_session or has_effort_override:
            effort_arg = detected_effort
        else:
            effort_arg = detected_effort or (recorded.get("effort") if isinstance(recorded.get("effort"), str) else None)
        config_arg = os.getenv("ROADMAP_REVIEW_CONFIG")
        if config_arg is None and not active_session and isinstance(recorded.get("config"), str):
            config_arg = recorded.get("config")
        ctx = context(policy, level, host=host_arg, model=model_arg, effort=effort_arg, config=config_arg)
        if block["reason"] not in (("NATIVE_LOG_UNVERIFIED",) if diagnostic else ("REUSED", "EXECUTED")):
            return "invalid run provenance"
        if block != disclosure(policy, block["reason"], status, raw, ctx):
            return "binding mismatch"
        report = verify(raw, ctx, registry() if registry().is_dir() else None, anchor_time=anchor_time)
        if not diagnostic and status != ("PASS_WITH_EVIDENCE" if report["passed"] else "FAIL"):
            return "metric mismatch"
    except Exception as exc:
        return "invalid calibration evidence: " + str(exc)[:200]
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("policy", type=Path)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--native-once", action="store_true", help="authorize at most one native inference")
    args = parser.parse_args()
    outcome = resolve(decode(args.policy.read_bytes()), force=args.force, native_once=args.native_once)
    print(json.dumps(outcome, ensure_ascii=False))
    raise SystemExit(0 if outcome["status"] == "PASS_WITH_EVIDENCE" else 2)
