"""Offline policy regressions; optional live maintenance uses the configured host only."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "skills/anything-roadmap/shared"
sys.path.insert(0, str(SHARED / "runtime"))
import calibration as cal  # noqa: E402
import roadmap_checks as checks  # noqa: E402
from roadmap_runtime import SchemaStore  # noqa: E402


def policy(tier="standard"):
    return cal.decode((SHARED / ("templates/quality-policy.%s.json" % tier)).read_bytes())


class Regression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = SchemaStore()

    def setUp(self):
        temp = ROOT / "temp"
        temp.mkdir(exist_ok=True)
        work = tempfile.TemporaryDirectory(dir=temp)
        self.addCleanup(work.cleanup)
        self.path = Path(work.name)
        self.cycle = checks.Cycle(self.path)
        env = patch.dict(os.environ, {k: v for k, v in os.environ.items()
                                     if not k.startswith("ROADMAP_") and k not in ("CODEX_THREAD_ID", "CLAUDECODE", "CLAUDE_CODE_SESSION_ID")}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        os.environ["ROADMAP_CALIBRATION_REGISTRY"] = str(self.path / "registry")

    def bind(self, p, result):
        return checks._calibration_binding_problem(self.cycle, {"calibration": result}, p)

    def trust(self):
        self.private = self.path / "test.private"
        pub = self.path / "test.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-out", self.private],
                       check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", self.private, "-pubout", "-out", pub],
                       check=True, capture_output=True)
        os.environ.update(ROADMAP_REVIEW_MODEL="test-only", ROADMAP_CALIBRATION_PUBLIC_KEY=str(pub))

    def test_schema_and_benchmark(self):
        for name, schema in self.store.schemas.items():
            self.store._Draft202012Validator.check_schema(schema)
        for tier in ("lite", "standard", "deep"):
            p = policy(tier)
            self.assertFalse(self.store.errors("quality-policy", p))
            self.assertFalse(checks.calibration_deviation_errors({}, p))
            samples, gold = cal.benchmark(p)
            self.assertGreaterEqual(len(samples), 60)
            self.assertEqual({r["dimension"] for r in gold.values() if r["severity"]}, set(p["score_weights"]))
            self.assertTrue(self.store.errors("quality-policy", dict(p, core_claim_verification_rate=.99)))
            schema = self.store.schemas["review-request"]["properties"]["calibration"]
            validator = self.store._Draft202012Validator(schema, registry=self.store.registry)
            validator.validate(cal.resolve(p))

    def test_threshold_arithmetic_only(self):
        self.assertEqual(cal.LIMITS, checks.CALIBRATION_THRESHOLDS)
        self.assertTrue(cal.score_counts(30, 30, 24, 21, 6, 0)["passed"])
        for counts in [(23, 21, 6, 0), (24, 20, 6, 0), (24, 21, 7, 0), (24, 21, 6, 1)]:
            self.assertFalse(cal.score_counts(30, 30, *counts)["passed"])
        with self.assertRaises(ValueError):
            cal.score_counts(29, 30, 24, 21, 6, 0)

    def test_profiles_and_assurance(self):
        p = policy()
        self.assertTrue(self.store.errors("quality-policy", dict(p, calibration_policy="OPTIONAL")))
        self.assertTrue(self.store.errors("quality-policy", dict(p, review_profile="LITE_SINGLE_REVIEW")))
        self.assertFalse(self.store.errors("quality-policy", dict(policy("lite"), review_profile=p["review_profile"])))
        for tier in ("lite", "standard", "deep"):
            p = dict(policy(tier), assurance_tier="HIGH_ASSURANCE")
            self.assertTrue(self.store.errors("quality-policy", p))
            p["calibration_policy"] = "REQUIRED"
            self.assertFalse(self.store.errors("quality-policy", p))
            self.assertTrue(self.bind(p, cal.resolve(p)))

    def test_cold_start_without_downgrade(self):
        for tier in ("lite", "standard", "deep"):
            p = policy(tier)
            before = cal.encode(p)
            result = cal.resolve(p, self.path)
            self.assertEqual(result["status"], "NOT_CALIBRATED" if tier == "lite" else "INCONCLUSIVE")
            self.assertIsNone(self.bind(p, result))
            self.assertEqual(before, cal.encode(p))
            self.assertTrue(self.bind(p, dict(result, status="PASS_WITH_EVIDENCE")))
            self.assertTrue(self.bind(p, dict(result, limitations="")))

    def test_unavailable_and_failed_process(self):
        self.trust()
        p = policy()
        self.assertIn("RUNNER_UNAVAILABLE", cal.resolve(p)["reason"])
        os.environ["ROADMAP_CALIBRATION_RUNNER"] = str(ROOT / "scripts/calibration_host.py")
        result = cal.resolve(p)
        self.assertEqual(result["status"], "INCONCLUSIVE")
        self.assertIn("HOST_EXIT_", result["reason"])
        self.assertIn("ROADMAP_ISOLATED_WORKER", next(cal.registry().rglob("stderr")).read_text())
        self.assertTrue(list(cal.registry().rglob("stdout")))
        self.assertTrue(list(cal.registry().rglob("stderr")))
        self.assertIsNone(self.bind(p, result))

    def test_invalidation_and_forgery(self):
        self.trust()
        p = policy()
        ctx = cal.context(p)
        def key():
            return cal.context(p)[0]["binding"]
        original = key()
        os.environ["ROADMAP_REVIEW_MODEL"] = "changed"
        self.assertNotEqual(original, key())
        os.environ["ROADMAP_REVIEW_MODEL"] = "test-only"
        p["release_threshold"] += 1
        self.assertNotEqual(original, key())
        p = policy()
        self.assertEqual(original, key())
        folder = cal.registry() / cal.digest(cal.encode(original))
        # Sign only a non-production negative control. No reviewer verdicts are generated.
        data = cal.encode(dict(binding=original, execution="TEST", run_id="negative"))
        sig = subprocess.run(["openssl", "dgst", "-sha256", "-sign", self.private],
                             input=data, capture_output=True, check=True).stdout
        def envelope(body):
            return cal.encode(dict(payload=base64.b64encode(body).decode(),
                                   signature=base64.b64encode(sig).decode()))
        cal.save(folder / "negative.verified", envelope(data))
        with self.assertRaises(ValueError):
            cal.verify(envelope(data), ctx, folder)
        with self.assertRaises(subprocess.CalledProcessError):
            cal.verify(envelope(data + b" "), ctx, folder)
        self.assertIn("INVALID_CACHE", cal.resolve(p)["reason"])
        self.assertTrue(self.bind(p, dict(cal.resolve(p), evidence_ref="../other")))
        with self.assertRaises(ValueError):
            cal.evaluate({}, ctx[1], p["score_weights"])

    def test_standard_gate_collects_independent_errors(self):
        from roadmap_runtime import new_result
        # Deliberately incomplete reports exercise the real G3 error accumulator.
        # This must never be accepted as a real review.
        for high in (False, True):
            p = policy()
            if high:
                p.update(assurance_tier="HIGH_ASSURANCE", calibration_policy="REQUIRED")
            self.cycle.json["policy"] = p
            self.cycle.reviews = ["negative"]
            folder = self.cycle.review_dir("negative")
            doc = dict(request_id="negative", review_type="BLIND_REVIEW", calibration=cal.resolve(p))
            for name in ("review-request.json", "review-report.json"):
                cal.save(folder / name, cal.encode(doc))
            result = new_result()
            checks._standard_g3(result, self.cycle, store=self.store, request_id=None, policy=p)
            self.assertFalse(result["ok"])
            errors = [e["condition"] for e in result["errors"]]
            self.assertEqual(any("G3_CALIBRATION_INVALID" in e for e in errors), high)
            self.assertTrue(any("at least two" in e for e in errors))

    def test_native_match_and_minimum(self):
        os.environ.update(ROADMAP_NATIVE_HOST="codex", ROADMAP_REVIEW_MODEL="test-model",
                          ROADMAP_REVIEW_EFFORT="low")
        p = policy()
        binding = cal.context(p)[0]["binding"]
        self.assertEqual(binding["level"], "E2")
        self.assertEqual(binding, cal.context(policy("deep"))[0]["binding"])
        self.assertEqual(binding, cal.context(dict(p, html_text_coverage_threshold=.99))[0]["binding"])
        os.environ["ROADMAP_REVIEW_EFFORT"] = "high"
        self.assertNotEqual(binding, cal.context(p)[0]["binding"])
        high = dict(p, assurance_tier="HIGH_ASSURANCE", calibration_policy="REQUIRED")
        self.assertEqual(cal.minimum(high), "E3")
        self.assertIn("TRUST_KEY", cal.resolve(high)["reason"])
        self.assertTrue(self.bind(high, dict(cal.resolve(high), status="PASS_WITH_EVIDENCE",
                                             evidence_level="E2")))
        self.assertTrue(self.bind(p, dict(cal.resolve(p), status="PASS_WITH_EVIDENCE",
                                          evidence_level="E1")))
        os.environ["ROADMAP_NATIVE_HOST"] = "claude"
        self.assertEqual(cal.context(p)[0]["binding"]["host"], "claude")
        self.assertEqual(cal.minimum(policy("lite")), "E1")

    def test_native_forgery_and_unauthorized_execution(self):
        os.environ.update(ROADMAP_NATIVE_HOST="codex", ROADMAP_REVIEW_MODEL="test-model")
        ctx = cal.context(policy())
        bad = cal.encode(dict(binding=ctx[0]["binding"], session="../fake"))
        with self.assertRaises(ValueError):
            cal.verify(bad, ctx, self.path)
        with patch.object(cal.native_review, "launch", side_effect=AssertionError("unexpected dispatch")) as fn:
            self.assertEqual(cal.resolve(policy())["status"], "INCONCLUSIVE")
            fn.assert_not_called()

    def test_skill_boundaries(self):
        paths = list((ROOT / "skills").glob("*/SKILL.md"))
        self.assertEqual(len(paths), 9)
        calibration_roles = {
            "anything-roadmap",
            "anything-roadmap-intake",
            "anything-roadmap-map-reviewer",
        }
        for path in paths:
            text = path.read_text(encoding="utf8")
            if path.parent.name in calibration_roles:
                self.assertIn("禁止向学习者索取", text)
            else:
                self.assertNotIn("## 校准职责", text)
        self.assertIn("BEST_EFFORT", (ROOT / "examples/README.md").read_text(encoding="utf8"))


def verify_live_cache():
    """Use pre-existing evidence only. No host invocation or fixture verdicts."""
    os.environ.pop("ROADMAP_NATIVE_AUTHORIZED", None)
    os.environ.pop("ROADMAP_CALIBRATION_RUNNER", None)
    (ROOT / "temp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "temp") as work:
        refs = set()
        for tier in ("standard", "deep"):
            p = policy(tier)
            cycle = Path(work) / tier
            block = cal.resolve(p, cycle)
            if block["reason"] != "REUSED" or block["status"] != "PASS_WITH_EVIDENCE":
                raise RuntimeError("real passing evidence unavailable: " + str(block))
            if cal.problem(p, cycle, block):
                raise RuntimeError("gate refused real evidence")
            refs.add(block["evidence_ref"])
            path = cycle / block["evidence_ref"]
            raw = path.read_bytes()
            path.write_bytes(raw + b" ")
            if not cal.problem(p, cycle, block):
                raise RuntimeError("modified bytes accepted")
            path.write_bytes(raw)
            if not cal.problem(dict(p, release_threshold=p["release_threshold"] + 1), cycle, block):
                raise RuntimeError("changed scoring accepted")
            with patch.dict(os.environ, {"ROADMAP_REVIEW_MODEL": "wrong-model"}):
                if not cal.problem(p, cycle, block):
                    raise RuntimeError("changed model accepted")
            high = dict(p, assurance_tier="HIGH_ASSURANCE", calibration_policy="REQUIRED")
            if block["evidence_level"] == "E2" and not cal.problem(
                    high, cycle, dict(block, policy="REQUIRED", minimum_level="E3")):
                raise RuntimeError("native result promoted to E3")
        if len(refs) != 1:
            raise RuntimeError("cross-project evidence mismatch")
        print(json.dumps(dict(ok=True, evidence=refs.pop(), level=block["evidence_level"],
                              checks=["reuse", "recompute", "tamper", "model", "policy", "assurance"])))


def maintain():
    results = {}
    for tier in ("lite", "standard", "deep"):
        p = policy(tier)
        for high in (False, True):
            if high:
                p = dict(p, assurance_tier="HIGH_ASSURANCE", calibration_policy="REQUIRED")
            name = tier + "-" + p["assurance_tier"]
            first = cal.resolve(p)
            results[name] = dict(attempt=first, reuse="NOT_EXECUTED")
            if first["status"] == "PASS_WITH_EVIDENCE":
                with tempfile.TemporaryDirectory(dir=ROOT / "temp") as folder:
                    second = cal.resolve(p, Path(folder))
                    if (second["reason"] != "REUSED" or first["evidence_ref"] != second["evidence_ref"]
                            or cal.problem(p, Path(folder), second)):
                        raise RuntimeError("live reuse failed: " + name)
                    results[name]["reuse"] = "PASS"
    print(json.dumps(results, ensure_ascii=False, indent=2))
    return 0 if all(r["reuse"] == "PASS" or r["attempt"]["reason"] == "OPTIONAL_SKIPPED"
                    for r in results.values()) else 2


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-native"]:
        verify_live_cache()
        raise SystemExit(0)
    if sys.argv[1:] == ["--maintain"]:
        (ROOT / "temp").mkdir(exist_ok=True)
        raise SystemExit(maintain())
    unittest.main(verbosity=2)
