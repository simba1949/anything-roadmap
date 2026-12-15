"""Shared runtime primitives for the anything-roadmap MVP entry scripts.

This is a library module, not an entry point.  It keeps strict JSON/UTF-8
I/O, hashing, schema loading, path rules, script-result emission and the
approved transition table in one place so the ten entry scripts cannot
drift apart.

The module never decides business semantics: it only enforces the contracts
that checkpoint B approved (P2-B-1).
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import socket
import stat
import sys
import tempfile
import time
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

SCRIPT_DIR = Path(__file__).resolve().parent
# The skill directory is the tool root: scripts/, shared/ and docs/specs/ all live
# next to SKILL.md, both in this repository (skills/anything-roadmap) and in an
# installed copy (project/.agents/skills/anything-roadmap).
SKILL_ROOT = SCRIPT_DIR.parents[1]


def _use_utf8_streams() -> None:
    """Emit UTF-8 JSON regardless of the console code page.

    Entry points print single-line JSON that regularly contains non-ASCII case
    names; on Windows a redirected stdout defaults to the ANSI code page, which
    corrupts those bytes for readers that decode UTF-8.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            continue


_use_utf8_streams()
REPO_ROOT = SKILL_ROOT  # legacy alias kept for older call sites

SCHEMA_DIR = SKILL_ROOT / "shared" / "schemas"
TEMPLATE_DIR = SKILL_ROOT / "shared" / "templates"
CONTRACT_PATH = SKILL_ROOT / "shared" / "contracts" / "workflow-transitions.json"

EXIT_OK = 0
EXIT_CHECK_FAILED = 1
EXIT_INPUT_ERROR = 2
EXIT_ENV_MISSING = 3

GATE_IDS = ("G1", "G2-R1", "G2-R2", "G2", "G3", "G4")
ROLE = (
    "anything-roadmap",
    "anything-roadmap-intake",
    "anything-roadmap-evidence-researcher",
    "anything-roadmap-evidence-verifier",
    "anything-roadmap-architect",
    "anything-roadmap-map-author",
    "anything-roadmap-map-reviewer",
    "anything-roadmap-web-builder",
    "anything-roadmap-web-validator",
)
ARTIFACT_TYPES = (
    "REQUIREMENTS",
    "POLICY",
    "RESEARCH",
    "EVIDENCE",
    "ARCHITECTURE",
    "MARKDOWN",
    "REVIEW_REQUEST",
    "REVIEW_REPORT",
    "SHARD_PLAN",
    "FINAL_TEXT_FREEZE",
    "HTML",
    "VALIDATION",
    "OTHER",
)
FINAL_STATES = ("COMPLETED", "COMPLETED_WITH_DEGRADATION", "CANCELLED")
REVIEW_PROFILE_BY_TIER = {
    "Lite": ("LITE_SINGLE_REVIEW", "STANDARD_DUAL_REVIEW", "DEEP_SHARDED_DUAL_REVIEW"),
    "Standard": ("STANDARD_DUAL_REVIEW", "DEEP_SHARDED_DUAL_REVIEW"),
    "Deep": ("DEEP_SHARDED_DUAL_REVIEW",),
}
FEATURES = ("H01", "H02", "H03", "H04", "H05", "H06", "H07", "H08", "H09", "H10", "H11")
STATIC_FEATURES = ("H01", "H02", "H03", "H04", "H05", "H08", "H09", "H11")
BROWSER_FEATURES = ("H06", "H07", "H10")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


# --------------------------------------------------------------------------
# errors
# --------------------------------------------------------------------------


class RoadmapError(Exception):
    """Base class; ``exit_code`` tells the caller how to settle the process."""

    exit_code = EXIT_INPUT_ERROR
    code = "INPUT_ERROR"


class InputError(RoadmapError):
    exit_code = EXIT_INPUT_ERROR
    code = "INPUT_ERROR"


class EnvironmentMissing(RoadmapError):
    exit_code = EXIT_ENV_MISSING
    code = "DEPENDENCY_UNAVAILABLE"


def require_dependency():
    """Import jsonschema lazily so --help still works without it."""
    try:
        import jsonschema  # noqa: F401
        from referencing import Registry, Resource  # noqa: F401
    except ImportError as exc:  # pragma: no cover - environment failure
        raise EnvironmentMissing(
            "jsonschema/referencing are required: %s" % exc
        ) from exc


# --------------------------------------------------------------------------
# time, hashing, text
# --------------------------------------------------------------------------


def now_iso() -> str:
    """Return the current local time as ISO-8601 (seconds precision).

    ``ANYTHING_ROADMAP_NOW`` may pin the clock for reproducible builds (the
    offline example sets it so regenerating it cannot drift its bytes).  An
    unparsable value is ignored on purpose: pinning must never crash a real
    production run, it only affects fixtures.
    """
    pinned = os.environ.get("ANYTHING_ROADMAP_NOW", "").strip()
    if pinned:
        try:
            moment = datetime.fromisoformat(pinned)
        except ValueError:
            moment = None
        if moment is not None:
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
            return moment.astimezone().isoformat(timespec="seconds")
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def transaction_id(*parts: str) -> str:
    """Return a 32-hex transaction id.

    Real runs get a random id.  When ``ANYTHING_ROADMAP_NOW`` pins the clock
    (reproducible fixtures), the id is derived from the supplied parts instead,
    so rebuilding the fixture yields identical control files.  Call sites pass
    enough parts to keep ids unique inside one cycle.
    """
    if not os.environ.get("ANYTHING_ROADMAP_NOW", "").strip():
        return uuid.uuid4().hex
    seed = "anything-roadmap|" + "|".join(str(part) for part in parts)
    return uuid.uuid5(uuid.NAMESPACE_URL, seed).hex


def valid_checked_at(value: object) -> bool:
    """Return True if ``value`` is a non-empty ISO-8601 timestamp string."""
    if not isinstance(value, str) or not value.strip():
        return False
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        datetime.fromisoformat(normalized)
    except ValueError:
        return False
    return True


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def normalize_text(value: str) -> str:
    """NFC + newline unify + strip + collapse whitespace (approved comparison)."""
    import unicodedata

    text = unicodedata.normalize("NFC", value)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return " ".join(text.split())


@dataclass(frozen=True)
class TextFile:
    path: Path
    data: bytes
    text: str
    bom: bool
    newline: str
    trailing_newline: bool

    @property
    def sha256(self) -> str:
        return sha256_bytes(self.data)

    @property
    def size(self) -> int:
        return len(self.data)


def read_text_file(path: Path, *, label: str | None = None) -> TextFile:
    path = Path(path)
    if not path.is_file():
        raise InputError("file not found: %s" % (label or path))
    data = path.read_bytes()
    bom = data.startswith(b"\xef\xbb\xbf")
    body = data[3:] if bom else data
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError("file is not valid UTF-8: %s (%s)" % (path, exc)) from exc
    if "\r\n" in text:
        newline = "\r\n"
    elif "\r" in text:
        newline = "\r"
    else:
        newline = "\n"
    trailing = text.endswith("\n") or text.endswith("\r")
    return TextFile(path=path, data=data, text=text, bom=bom, newline=newline, trailing_newline=trailing)


# --------------------------------------------------------------------------
# strict JSON
# --------------------------------------------------------------------------


class DuplicateKey(ValueError):
    pass


def _object_no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise DuplicateKey("duplicate key: %r" % key)
        out[key] = value
    return out


def _reject_constant(name):
    raise ValueError("non-finite JSON number is not allowed: %s" % name)


def loads_strict(text: str) -> Any:
    try:
        return json.loads(
            text,
            object_pairs_hook=_object_no_duplicates,
            parse_constant=_reject_constant,
        )
    except DuplicateKey as exc:
        raise InputError(str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise InputError("invalid JSON: %s" % exc) from exc
    except ValueError as exc:
        raise InputError(str(exc)) from exc


def read_json_strict(path: Path) -> tuple[Any, TextFile]:
    """Read a machine JSON file: UTF-8, no BOM, no duplicate keys."""
    document = read_text_file(path)
    if document.bom:
        raise InputError("machine JSON must not start with a BOM: %s" % path)
    return loads_strict(document.text), document


def dump_json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def requirements_payload_sha256(requirements: dict) -> str:
    payload = {k: v for k, v in requirements.items() if k != "confirmation"}
    return sha256_bytes(canonical_json_bytes(payload))


def binding_for(path: Path, base: Path) -> dict:
    path = Path(path)
    try:
        rel = path.resolve().relative_to(Path(base).resolve()).as_posix()
    except ValueError as exc:
        raise InputError("path escapes its base: %s" % path) from exc
    data = path.read_bytes()
    return {"path": rel, "sha256": sha256_bytes(data), "bytes": len(data)}


# --------------------------------------------------------------------------
# atomic writing
# --------------------------------------------------------------------------


def _replace_with_retry(source: Path, destination: Path, *, attempts: int = 20, delay: float = 0.05) -> None:
    """Replace a file atomically, tolerating transient Windows sharing violations."""
    last: OSError | None = None
    for attempt in range(attempts):
        try:
            os.replace(str(source), str(destination))
            return
        except PermissionError as error:
            last = error
            if attempt + 1 < attempts:
                time.sleep(delay)
    assert last is not None
    raise last


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_with_retry(Path(temp_name), path)
    finally:
        if os.path.exists(temp_name):  # pragma: no cover - cleanup best effort
            os.unlink(temp_name)


def atomic_write_text(path: Path, text: str, *, newline: str = "\n") -> None:
    if newline != "\n":
        text = text.replace("\n", newline)
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, dump_json_text(value))


# --------------------------------------------------------------------------
# paths and ids
# --------------------------------------------------------------------------


def is_safe_relpath(value: object) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if value.startswith("/") or "\\" in value or ":" in value:
        return False
    parts = value.split("/")
    return all(part not in {"", ".", ".."} for part in parts)


def safe_relpath(value: str, *, label: str = "path") -> str:
    if not is_safe_relpath(value):
        raise InputError(
            "unsafe %s %r: must be relative, use '/', and contain no '..' segment"
            % (label, value)
        )
    return value


def is_id(value: str) -> bool:
    return isinstance(value, str) and bool(_ID_RE.match(value))


def ensure_within(path: Path, base: Path, *, label: str = "path") -> Path:
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(Path(base).resolve()):
        raise InputError("%s escapes base directory: %s" % (label, path))
    return resolved


# --------------------------------------------------------------------------
# schemas
# --------------------------------------------------------------------------


class SchemaStore:
    """Local-only Draft 2020-12 registry over shared/schemas."""

    def __init__(self, schema_dir: Path | None = None):
        require_dependency()
        from jsonschema import Draft202012Validator, FormatChecker
        from referencing import Registry, Resource

        self._Draft202012Validator = Draft202012Validator
        self._FormatChecker = FormatChecker
        self.schema_dir = Path(schema_dir or SCHEMA_DIR)
        self.schemas: dict[str, dict] = {}
        for path in sorted(self.schema_dir.glob("*.schema.json")):
            name = path.name.removesuffix(".schema.json")
            self.schemas[name] = json.loads(path.read_text(encoding="utf-8"))
        self.registry = Registry().with_resources(
            (schema["$id"], Resource.from_contents(schema))
            for schema in self.schemas.values()
        )

    def errors(self, name: str, instance: Any) -> list[str]:
        validator = self._Draft202012Validator(
            self.schemas[name], registry=self.registry, format_checker=self._FormatChecker()
        )
        found = []
        for error in sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path)):
            location = "/".join(str(part) for part in error.absolute_path)
            found.append("%s%s: %s" % (name, "/" + location if location else "", error.message))
        return found

    def definition_errors(self, name: str, definition: str, instance: Any) -> list[str]:
        """Validate an instance against one $defs entry of a shared schema."""
        schema_id = self.schemas[name]["$id"]
        wrapper = {"$ref": "%s#/$defs/%s" % (schema_id, definition)}
        validator = self._Draft202012Validator(
            wrapper, registry=self.registry, format_checker=self._FormatChecker()
        )
        found = []
        for error in sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path)):
            location = "/".join(str(part) for part in error.absolute_path)
            found.append("%s/%s%s: %s" % (name, definition, "/" + location if location else "", error.message))
        return found

    def max_length(self, name: str) -> int:
        """Describe the document type for error messages."""
        return int(self.schemas[name].get("maxLength", 0))


# --------------------------------------------------------------------------
# transitions
# --------------------------------------------------------------------------


class Transitions:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or CONTRACT_PATH)
        raw, self.document = read_json_strict(self.path)
        self.raw = raw
        self.states: tuple[str, ...] = tuple(raw["states"])
        self.cycle: dict[str, list[str]] = {
            state: list(targets) for state, targets in raw["cycle_transitions"].items()
        }
        self.cross_cycle: dict[str, list[str]] = {}
        for entry in raw.get("cross_cycle_transitions") or []:
            source = entry.get("from_state")
            target = entry.get("new_request_state")
            if source and target:
                self.cross_cycle.setdefault(source, []).append(target)
        self.guards: dict[str, str] = dict(raw.get("guards", {}))
        self.dynamic_resume = set(raw.get("dynamic_resume_states", []))
        self.invalidations_map: dict[str, list[str]] = {
            key: list(value) for key, value in (raw.get("invalidations") or {}).items()
        }
        self.proposed_additions = list(raw.get("proposed_additions", []))
        for addition in self.proposed_additions:
            source, target = addition["from_state"], addition["to_state"]
            self.cycle.setdefault(source, [])
            if target not in self.cycle[source]:
                self.cycle[source].append(target)
            if "guard" in addition:
                self.guards[_edge_key(source, target)] = addition["guard"]
            if "invalidate" in addition:
                self.invalidations_map[_edge_key(source, target)] = list(addition["invalidate"])

    def allowed(self, state: str) -> list[str]:
        return list(self.cycle.get(state, []))

    def is_allowed(self, source: str, target: str) -> bool:
        return target in self.cycle.get(source, [])

    def guard(self, source: str, target: str) -> str | None:
        return self.guards.get(_edge_key(source, target))

    def invalidations(self, source: str, target: str) -> list[str]:
        return list(self.invalidations_map.get(_edge_key(source, target), []))

    def requires_feedback_record(self, source: str, target: str) -> bool:
        return self.guard(source, target) == "ARCHITECTURE_FEEDBACK_RECORDED"


def _edge_key(source: str, target: str) -> str:
    return "%s->%s" % (source, target)


# --------------------------------------------------------------------------
# release packaging: versioned release directories and their index
# --------------------------------------------------------------------------

RELEASE_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")
RELEASES_DIRECTORY = "releases"
RELEASE_INDEX_PATH = "releases/index.json"


def release_index_path(project_root: Path) -> Path:
    return Path(project_root) / RELEASES_DIRECTORY / "index.json"


def release_version_directory(project_root: Path, version: str) -> Path:
    return Path(project_root) / RELEASES_DIRECTORY / ("releases-%s" % version)


def validate_release_version(version: str) -> str:
    if not isinstance(version, str) or not RELEASE_VERSION_PATTERN.match(version.strip()):
        raise InputError("release version %r must look like MAJOR.MINOR.PATCH" % (version,))
    return version.strip()


def load_release_index(project_root: Path) -> dict | None:
    """Read ``releases/index.json``; ``None`` when the project has no index yet."""
    path = release_index_path(project_root)
    if not path.is_file():
        return None
    value, _ = read_json_strict(path)
    if not isinstance(value, dict):
        raise InputError("%s must be a JSON object" % path.name)
    return value


def _release_version_key(version: Any) -> tuple[int, int, int] | None:
    if not isinstance(version, str) or not RELEASE_VERSION_PATTERN.match(version):
        return None
    return tuple(int(part) for part in version.split("."))  # type: ignore[return-value]


def next_release_version(index: dict | None) -> str:
    """Return the next patch version after the highest recorded release version."""
    highest: tuple[int, int, int] | None = None
    for entry in (index or {}).get("cycles") or []:
        if not isinstance(entry, dict):
            continue
        key = _release_version_key(entry.get("release_version"))
        if key is not None and (highest is None or key > highest):
            highest = key
    if highest is None:
        return "0.0.1"
    return "%d.%d.%d" % (highest[0], highest[1], highest[2] + 1)


def release_cycle_entry(index: dict, version: str | None = None) -> dict:
    """Return the index entry for one release version, or for the ACTIVE cycle."""
    entries = [entry for entry in (index.get("cycles") or []) if isinstance(entry, dict)]
    if version is None:
        active = index.get("active_cycle_id")
        for entry in entries:
            if entry.get("release_cycle_id") == active:
                return entry
        raise InputError("releases/index.json has no ACTIVE release cycle")
    wanted = validate_release_version(version)
    for entry in entries:
        if entry.get("release_version") == wanted:
            return entry
    raise InputError("releases/index.json has no release version %r" % wanted)


def resolve_release_cycle(project_root: Path, version: str | None = None) -> Path:
    """Resolve a release cycle directory from the project's release index."""
    project_root = Path(project_root)
    index = load_release_index(project_root)
    if index is None:
        raise InputError("release index not found: %s" % RELEASE_INDEX_PATH)
    entry = release_cycle_entry(index, version)
    relative = entry.get("path")
    if not isinstance(relative, str) or not relative:
        raise InputError("release index entry %r has no path" % entry.get("release_cycle_id"))
    releases_root = (project_root / RELEASES_DIRECTORY).resolve()
    candidate = (project_root / RELEASES_DIRECTORY / relative).resolve()
    if not candidate.is_relative_to(releases_root):
        raise InputError("release index path escapes %s/: %s" % (RELEASES_DIRECTORY, relative))
    return candidate


def add_cycle_arguments(parser) -> None:
    """Add the shared cycle-selection flags to an entry-point parser."""
    parser.add_argument("--cycle", type=Path, help="release cycle directory")
    parser.add_argument("--project", type=Path, help="generated project root; reads releases/index.json")
    parser.add_argument("--release-version", help="release version inside --project (defaults to the ACTIVE cycle)")


def cycle_argument(args) -> Path:
    """Return the cycle directory named by ``--cycle`` or by ``--project``/``--release-version``."""
    cycle = getattr(args, "cycle", None)
    if cycle is not None:
        return Path(cycle)
    project = getattr(args, "project", None)
    if project is None:
        raise InputError("either --cycle or --project is required")
    return resolve_release_cycle(Path(project), getattr(args, "release_version", None))


# --------------------------------------------------------------------------
# script result
# --------------------------------------------------------------------------


def new_result(code: str = "OK") -> dict:
    return {
        "ok": True,
        "code": code,
        "checked_at": now_iso(),
        "input_hashes": {},
        "errors": [],
        "warnings": [],
        "data": {},
    }


def add_error(
    result: dict,
    condition: str,
    *,
    file: str | None = None,
    field: str | None = None,
    node_id: str | None = None,
    claim_id: str | None = None,
) -> None:
    result["ok"] = False
    result["errors"].append(
        {
            "file": file,
            "field": field,
            "node_id": node_id,
            "claim_id": claim_id,
            "condition": condition,
        }
    )


def add_warning(result: dict, message: str) -> None:
    result["warnings"].append(message)


def bind_input(result: dict, name: str, path: Path) -> None:
    path = Path(path)
    if path.is_file():
        result["input_hashes"][name] = sha256_file(path)


def finish(result: dict, *, output: Path | None = None, code: str | None = None) -> int:
    if code:
        result["code"] = code
    if not result["errors"]:
        result["ok"] = True
    result["errors"].sort(key=lambda item: (item["file"] or "", item["condition"]))
    text = json.dumps(result, ensure_ascii=False) + "\n"
    if output is not None:
        atomic_write_text(Path(output), json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.write(text)
    sys.stdout.flush()
    if not result["ok"]:
        return EXIT_CHECK_FAILED
    return EXIT_OK


def fail_fast(error: RoadmapError) -> int:
    result = new_result(error.code)
    add_error(result, str(error))
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return error.exit_code


MALFORMED_INPUT_EXCEPTIONS = (TypeError, ValueError, AttributeError, KeyError, IndexError)


def fail_malformed(error: BaseException, *, output: Path | None = None) -> int:
    """Turn an unexpected input-shape error into a structured script_result.

    A malformed document can still reach a semantic check whose Python
    operations no longer apply (for example ``sum()`` over a string).  The
    entry point must fail as a contract check -- exit code 1, ``ok`` false and
    a stable condition -- instead of printing a traceback.  This never returns
    success, so a caught exception can not turn into ``ok: true``.
    """
    result = new_result("INPUT_STRUCTURE_INVALID")
    add_error(
        result,
        "INPUT_STRUCTURE_INVALID: the check aborted on %s: %s" % (type(error).__name__, error),
    )
    result["data"] = {"aborted": True, "exception": type(error).__name__}
    return finish(result, output=output, code="INPUT_STRUCTURE_INVALID")


def stable_id(prefix: str, *parts: str) -> str:
    digest = hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()[:12]
    return "%s-%s" % (prefix, digest.upper())


def csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def iter_error_messages(result: dict) -> Iterable[str]:
    for item in result["errors"]:
        yield item["condition"]


# --------------------------------------------------------------------------
# P5 Deep: exact rational math, strict scores parsing, OS locks,
# ordinary binding recovery (B0-B7/BX), 8.5a identity, and Deep acceptance
# recovery (S0-S10/X).
# --------------------------------------------------------------------------

msvcrt: Any
fcntl: Any

try:  # pragma: no cover - platform specific
    import msvcrt

    _WINDOWS = True
except ImportError:  # pragma: no cover
    msvcrt = None
    _WINDOWS = False

try:  # pragma: no cover - platform specific
    import fcntl

    _POSIX = True
except ImportError:  # pragma: no cover
    fcntl = None
    _POSIX = False

DIMENSION_WEIGHTS: dict[str, int] = {
    "knowledge_accuracy": 18,
    "knowledge_completeness": 18,
    "architecture_dependencies": 14,
    "depth_explanation": 12,
    "teaching_practice": 12,
    "learner_fit": 10,
    "feasibility": 6,
    "evidence_traceability": 6,
    "ai_maintainability": 4,
}
BLOCK_DIMENSIONS: dict[str, tuple[str, ...]] = {
    "SHARD": (
        "knowledge_accuracy",
        "depth_explanation",
        "teaching_practice",
        "evidence_traceability",
    ),
    "GLOBAL": (
        "knowledge_completeness",
        "architecture_dependencies",
        "learner_fit",
        "feasibility",
        "ai_maintainability",
    ),
}
SCOPE_DENOMINATOR: dict[str, int] = {"SHARD": 48, "GLOBAL": 52}
LOCAL_WEIGHT = Fraction(48, 100)
GLOBAL_WEIGHT = Fraction(52, 100)
RELEASE_THRESHOLD = Fraction(90, 1)
WEIGHTS_VERSION = "rev7-baseline-score-weights"
APPROVED_DIMENSION_BLOCK = "APPROVED_DIMENSION_BLOCK"
EXACT_RATIONAL_COMPARISON = "EXACT_RATIONAL_PERCENT_NO_ROUNDING"
HALF_UP_DISPLAY = "HALF_UP_TENTH"
INCOMPLETE_POLICY = "INCOMPLETE_NO_REALLOCATION"
GLOBAL_CHECKS = (
    "SCOPE_BOUNDARY",
    "CROSS_SHARD_DEPENDENCY",
    "EVIDENCE_TRACEABILITY",
    "LEARNING_PATH_INTEGRITY",
    "DUPLICATION_CHECK",
)
DEEP_PROFILE = "DEEP_SHARDED_DUAL_REVIEW"
SHA256_PATTERN = 64
RISK_MIN = Decimal("0.1")
RISK_MAX = Decimal("1.0")

BINDING_JOURNAL_FILE = "05-review/acceptances/.binding.pending.json"
CURRENT_BINDING_FILE = "05-review/acceptances/current-binding.json"
ACCEPTANCE_PENDING_FILE = "05-review/acceptances/.acceptance.pending.json"
ACCEPTANCE_COMMITS_REL = "05-review/acceptances/commits"
ROOT_PENDING_FILE = "pending-update.json"
LOCK_FILE = ".write-lock"
LOCK_OWNER_FILE = ".write-lock.owner.json"
LEGACY_LOCK_DIR = ".write-lock.d"
STAGE_TMP_SUFFIX = ".tmp-stage"
FAULT_ENV = "ROADMAP_FAULT_STAGE"
STALE_LOCK_SECONDS = 900
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()

KIND_ENUM = ("ADJUDICATION_REGISTRATION", "CLOSURE_ACCEPTANCE", "STATE_TRANSITION")
TRANSACTION_TYPE = "BINDING_REFRESH"
ACCEPTANCE_TRANSACTION_TYPE = "DEEP_ACCEPTANCE_REGISTRATION"
STAGES = (
    "INTENT_WRITTEN",
    "BUSINESS_WRITTEN",
    "MANIFEST_REPLACED",
    "WORKFLOW_REPLACED",
    "GLOBAL_FILES_WRITTEN",
)
GLOBAL_STAGE = "GLOBAL_FILES_WRITTEN"
ACCEPTANCE_STAGES = (
    "PENDING_WRITTEN",
    "MANIFEST_REPLACED",
    "WORKFLOW_REFRESHED",
    "BINDING_WRITTEN",
)
TOP_KEYS = {
    "schema_version",
    "kind",
    "transaction_id",
    "transaction_type",
    "release_cycle_id",
    "stage",
    "created_at",
    "request",
    "base",
    "business",
    "target",
    "root_pending_expected",
}
BASE_KEYS = {"manifest_sha256", "manifest_bytes", "workflow_sha256", "workflow_bytes", "binding_sha256"}
BUSINESS_KEYS = {
    "path",
    "exists_before",
    "base_sha256",
    "base_bytes",
    "target_sha256",
    "target_bytes",
    "canonical_text",
}
TARGET_KEYS = {
    "manifest_sha256",
    "manifest_bytes",
    "manifest_canonical_text",
    "workflow_sha256",
    "workflow_bytes",
    "workflow_canonical_text",
    "binding_sha256",
    "binding_canonical_text",
}
REQUEST_KEYS = {"entry", "subcommand", "args_canonical", "request_sha256"}

COMMIT_ALLOWED_KEYS = {
    "schema_version",
    "transaction_type",
    "transaction_id",
    "release_cycle_id",
    "request_id",
    "ownership",
    "acceptance_sha256",
    "request_sha256",
    "report_sha256",
    "entry_digests",
    "base_workflow_sha256",
    "previous_commit_sha256",
    "committed_at",
}

_HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
# P5-R36-01: explicitly bound timezone offset hours (00..23) and minutes (00..59)
# in addition to calendar/clock parsing via datetime.fromisoformat.
TIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$"
)
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_SCORE_STR_RE = re.compile(r"^(?:(?:0|[1-9][0-9]?)(?:\.[0-9])?|100(?:\.0)?)$")


class DeepContractError(Exception):
    """A Deep contract violation carrying a stable error code and optional metrics."""

    def __init__(self, code: str, detail: str, *, decode_events: dict[str, int] | None = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.decode_events = dict(decode_events) if decode_events is not None else None

    def as_problem(self) -> dict[str, str]:
        return {"code": self.code, "detail": self.detail}


def is_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX64_RE.fullmatch(value))


def is_txid(value: Any) -> bool:
    return isinstance(value, str) and bool(_HEX32_RE.fullmatch(value))


def _is_nonneg_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _reject_exact_constant(value: str) -> Any:
    raise DeepContractError("CONTRACT_INVALID", "non-finite JSON number %r" % value)


def loads_exact(text: str) -> Any:
    """Parse JSON keeping every number exact (ints stay ints, decimals -> Decimal)."""
    if isinstance(text, str) and text.startswith("\ufeff"):
        raise DeepContractError("CONTRACT_INVALID", "machine JSON must not start with a UTF-8 BOM")
    try:
        return json.loads(
            text,
            parse_float=Decimal,
            parse_int=int,
            parse_constant=_reject_exact_constant,
            object_pairs_hook=_object_no_duplicates,
        )
    except DeepContractError:
        raise
    except (TypeError, ValueError) as exc:
        raise DeepContractError("CONTRACT_INVALID", "JSON 解析失败: %s" % exc) from exc


def load_json_exact(path: Any) -> Any:
    raw = Path(path).read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise DeepContractError("CONTRACT_INVALID", "machine JSON must not start with a UTF-8 BOM: %s" % path)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DeepContractError("CONTRACT_INVALID", "JSON UTF-8 解码失败: %s" % exc) from exc
    return loads_exact(text)


def fraction(value: Any) -> Fraction:
    """Convert a JSON score to an exact fraction without ever touching float."""
    if isinstance(value, bool):
        raise DeepContractError("CONTRACT_INVALID", "boolean is not a score")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise DeepContractError("CONTRACT_INVALID", "non-finite score")
        return Fraction(value)
    if isinstance(value, str):
        try:
            dec = Decimal(value)
        except InvalidOperation as exc:
            raise DeepContractError("CONTRACT_INVALID", "invalid decimal score %r" % value) from exc
        return fraction(dec)
    if isinstance(value, float):
        raise DeepContractError("CONTRACT_INVALID", "float scores are not allowed")
    raise DeepContractError("CONTRACT_INVALID", "unsupported score type %r" % type(value).__name__)


def ratio_payload(value: Fraction) -> dict[str, int]:
    return {"num": value.numerator, "den": value.denominator}


def ratio_fraction(payload: Any) -> Fraction:
    if not isinstance(payload, Mapping):
        raise DeepContractError("CONTRACT_INVALID", "rational must be an object")
    num, den = payload.get("num"), payload.get("den")
    if not isinstance(num, int) or isinstance(num, bool) or num < 0:
        raise DeepContractError("CONTRACT_INVALID", "rational.num must be a non-negative integer")
    if not isinstance(den, int) or isinstance(den, bool) or den < 1:
        raise DeepContractError("CONTRACT_INVALID", "rational.den must be a positive integer")
    return Fraction(num, den)


def display_value(value: Fraction) -> str:
    """Half-up display to one decimal (presentation only, never a decision input)."""
    scaled = value * 10
    sign = -1 if scaled < 0 else 1
    scaled = abs(scaled)
    whole, rest = divmod(scaled.numerator, scaled.denominator)
    if rest * 2 >= scaled.denominator:
        whole += 1
    text = "%d.%d" % divmod(whole, 10)
    return text if sign > 0 else "-" + text


def median(values: Sequence[Fraction]) -> Fraction:
    if not values:
        raise DeepContractError("CONTRACT_INVALID", "median of empty set")
    ordered = sorted(values)
    size = len(ordered)
    middle = size // 2
    if size % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def mean(values: Sequence[Fraction]) -> Fraction:
    if not values:
        raise DeepContractError("CONTRACT_INVALID", "mean of empty set")
    return sum(values, Fraction(0)) / len(values)


def passes_release_threshold(value: Fraction, threshold: Fraction = RELEASE_THRESHOLD) -> bool:
    """Exact comparison: score numerator >= threshold * denominator."""
    return value.numerator * threshold.denominator >= threshold.numerator * value.denominator


def validate_scores_file_bytes(
    raw: bytes, block_kind: str
) -> tuple[dict[str, Any], Fraction, dict[str, int]]:
    """Two-pass strict validation for Deep HUMAN ``--scores-file`` (P5-R30-03).

    * JSON decode intercepts unquoted float literals via ``parse_float`` and
      ``NaN``/``Infinity``/``-Infinity`` via ``parse_constant`` before any
      binary float object is ever constructed.
    * Pass 1 checks format of EVERY dimension string before ANY ``Decimal``
      conversion, guaranteeing ``decimal_conversions == 0`` on any invalid
      dimension regardless of position.
    * Pass 2 converts every validated string losslessly to integer tenths and
      checks exact cross-multiplication ``num * 10 * S == den * sum(W_d * t_d)``.
    """
    if block_kind not in BLOCK_DIMENSIONS:
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "unknown scope block %r" % (block_kind,))
    dims = BLOCK_DIMENSIONS[block_kind]
    events = {
        "parse_float_calls": 0,
        "parse_constant_calls": 0,
        "decimal_conversions": 0,
        "float_objects_constructed": 0,
    }

    def _reject_float(_text: str) -> Any:
        events["parse_float_calls"] += 1
        raise ValueError("unquoted float literal is forbidden in scores file")

    def _reject_const(_text: str) -> Any:
        events["parse_constant_calls"] += 1
        raise ValueError("non-standard JSON constant is forbidden in scores file")

    try:
        decoded = json.loads(
            raw.decode("utf-8"),
            parse_float=_reject_float,
            parse_constant=_reject_const,
            object_pairs_hook=_object_no_duplicates,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, DuplicateKey, ValueError) as exc:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT", "invalid scores JSON: %s" % exc, decode_events=events
        ) from exc

    if not isinstance(decoded, dict) or set(decoded) != {"dimension_scores", "scope_score"}:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "scores file must contain exactly dimension_scores and scope_score",
            decode_events=events,
        )
    scores = decoded["dimension_scores"]
    if not isinstance(scores, dict) or set(scores) != set(dims):
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "dimension_scores keys must match %s block dimensions" % block_kind,
            decode_events=events,
        )
    # Pass 1: validate EVERY dimension string format before any Decimal call.
    for dim in dims:
        value = scores[dim]
        if not isinstance(value, str):
            raise DeepContractError(
                "DEEP_ADJUDICATION_CONFLICT",
                "dimension %s must be a JSON string" % dim,
                decode_events=events,
            )
        if not _SCORE_STR_RE.fullmatch(value):
            raise DeepContractError(
                "DEEP_ADJUDICATION_CONFLICT",
                "dimension %s must be a finite 0-100 decimal string with at most 1 decimal place" % dim,
                decode_events=events,
            )
    # Pass 2: lossless integer-tenths recomputation.
    total_tenths = 0
    for dim in dims:
        events["decimal_conversions"] += 1
        dec = Decimal(scores[dim])
        if not dec.is_finite() or dec < 0 or dec > 100:
            raise DeepContractError(
                "DEEP_ADJUDICATION_CONFLICT", "dimension %s out of 0-100 range" % dim, decode_events=events
            )
        scaled = dec * 10
        if scaled != scaled.to_integral_value():
            raise DeepContractError(
                "DEEP_ADJUDICATION_CONFLICT",
                "dimension %s exceeds one decimal place" % dim,
                decode_events=events,
            )
        total_tenths += DIMENSION_WEIGHTS[dim] * int(scaled)

    declared = decoded["scope_score"]
    if not isinstance(declared, dict) or set(declared) != {"num", "den"}:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT", "scope_score must be {num, den}", decode_events=events
        )
    num, den = declared["num"], declared["den"]
    if (
        isinstance(num, bool)
        or not isinstance(num, int)
        or num < 0
        or isinstance(den, bool)
        or not isinstance(den, int)
        or den <= 0
    ):
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "scope_score must have non-negative integer num and positive integer den",
            decode_events=events,
        )
    block_sum = SCOPE_DENOMINATOR[block_kind]
    if num * 10 * block_sum != den * total_tenths:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "declared scope_score %d/%d does not match exact %s recomputation (%d/%d)"
            % (num, den, block_kind, total_tenths, 10 * block_sum),
            decode_events=events,
        )
    return decoded, Fraction(num, den), events


# --------------------------------------------------------------------------
# Path redirect/junction guards & 8.5a identity normalization
# --------------------------------------------------------------------------


def path_is_link_or_junction(path: Path) -> bool:
    """Return True when ``path`` is a symlink or Windows reparse point/junction."""
    try:
        info = os.lstat(str(path))
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    if os.name == "nt":
        attrs = getattr(info, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            return True
    return False


def ensure_no_redirect(path: Path, cycle_root: Path, *, strict: bool = True) -> Path:
    """Verify ``path`` stays inside ``cycle_root`` with no symlink/junction escape."""
    canonical_root = Path(cycle_root).resolve()
    rel_parts = Path(path).relative_to(Path(cycle_root)).parts if Path(path).is_relative_to(Path(cycle_root)) else None
    if rel_parts is not None:
        cursor = Path(cycle_root)
        for part in rel_parts:
            cursor = cursor / part
            if path_is_link_or_junction(cursor):
                raise DeepContractError(
                    "DEEP_RECOVERY_REJECTED",
                    "LOCK_OWNERSHIP_LOST: symlink or directory junction detected at %s" % cursor.name,
                )
    resolved = Path(path).resolve(strict=strict)
    if not resolved.is_relative_to(canonical_root):
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED",
            "LOCK_OWNERSHIP_LOST: resolved path escapes cycle root",
        )
    if rel_parts is not None:
        expected = canonical_root.joinpath(*rel_parts)
        if os.path.normcase(str(resolved)) != os.path.normcase(str(expected)):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "LOCK_OWNERSHIP_LOST: resolved path redirected away from canonical target",
            )
    return resolved


def nfc_no_control(value: str, label: str) -> str:
    if not isinstance(value, str):
        raise InputError("%s must be a string" % label)
    norm = unicodedata.normalize("NFC", value)
    if _CONTROL_RE.search(norm):
        raise InputError("%s contains control characters" % label)
    return norm


def norm_scope_key(value: str) -> str:
    scope = nfc_no_control(value, "scope").strip(" \t")
    if not scope or "/" in scope or "\\" in scope or ".." in scope:
        raise InputError("invalid scope key: %r" % value)
    return scope


def norm_closure_request_id(value: str) -> str:
    """NFC without trimming leading/trailing spaces (P5-R22-02 / 8.5a)."""
    rid = nfc_no_control(value, "request-id")
    if not rid or "/" in rid or "\\" in rid or ".." in rid:
        raise InputError("invalid request id: %r" % value)
    return rid


def norm_cycle_rel_path(value: str, cycle_root: Path, label: str) -> str:
    """Normalize a cycle-relative POSIX path (accepts absolute paths inside cycle)."""
    raw = nfc_no_control(value, label).replace("\\", "/")
    if not raw:
        raise InputError("%s must not be empty" % label)
    path_obj = Path(raw)
    if path_obj.is_absolute() or re.match(r"^[A-Za-z]:", raw) or raw.startswith("/"):
        resolved = path_obj.resolve()
        try:
            rel = resolved.relative_to(Path(cycle_root).resolve())
        except ValueError as exc:
            raise InputError("%s escapes cycle root: %s" % (label, value)) from exc
        rel_str = rel.as_posix()
        if not rel_str or rel_str == ".":
            raise InputError("%s must point to a file inside cycle root" % label)
        return rel_str
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise InputError("%s escapes cycle root: %s" % (label, value))
    return "/".join(parts)


def norm_gates_for_identity(values: Sequence[str]) -> list[str]:
    """Normalize ``NAME=RESULT`` gates sorted by ``NAME`` (not full string)."""
    parsed: list[tuple[str, str]] = []
    for raw in values:
        name, sep, result = str(raw).partition("=")
        if not sep or not name or not result:
            raise InputError("gate must use NAME=RESULT: %r" % (raw,))
        parsed.append((nfc_no_control(name, "gate-name"), nfc_no_control(result, "gate-result")))
    names = [item[0] for item in parsed]
    if len(set(names)) != len(names):
        raise InputError("duplicate gate name in --gate arguments")
    parsed.sort(key=lambda item: (item[0], item[1]))
    return ["%s=%s" % (name, res) for name, res in parsed]


def resolve_cycle_binding_context(
    *,
    cycle: Path | None,
    project: Path | None,
    release_version: str | None = None,
    require_index: bool = False,
) -> tuple[Path | None, Path, dict[str, Any] | None]:
    """Resolve ``(project_root, cycle_root, index_entry)`` enforcing ``<project>/releases``.

    Missing both ``--cycle`` and ``--project`` raises ``InputError`` (exit 2).
    Non-existent project, missing/malformed index, ambiguous version, or a cycle
    escaping ``<project>/releases`` raises ``DeepContractError`` with
    ``DEEP_RECOVERY_REJECTED`` / ``TRANSACTION_CONFLICT``.
    """
    if cycle is None and project is None:
        raise InputError("either --cycle or --project is required")

    def _load_idx(proj_root: Path) -> dict[str, Any]:
        idx_path = release_index_path(proj_root)
        if not idx_path.is_file():
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "TRANSACTION_CONFLICT: releases/index.json missing under %s" % proj_root,
            )
        try:
            idx, _ = read_json_strict(idx_path)
        except InputError as exc:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: invalid release index: %s" % exc
            ) from exc
        if not isinstance(idx, dict) or not isinstance(idx.get("cycles"), list):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: release index lacks cycles[]"
            )
        return idx

    def _entry_root(proj_root: Path, entry: dict[str, Any]) -> Path:
        rel = entry.get("path")
        if (
            not isinstance(rel, str)
            or not rel
            or Path(rel).is_absolute()
            or rel.startswith("/")
            or "\\" in rel
            or ".." in Path(rel).parts
        ):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "TRANSACTION_CONFLICT: index cycle path is not a safe relative path",
            )
        releases_root = (proj_root / RELEASES_DIRECTORY).resolve()
        candidate = (proj_root / RELEASES_DIRECTORY / rel).resolve()
        if not candidate.is_relative_to(releases_root):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "TRANSACTION_CONFLICT: cycle root escapes <project>/releases",
            )
        return candidate

    explicit_project: Path | None = None
    if project is not None:
        explicit_project = Path(project).resolve()
        if not explicit_project.is_dir():
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: --project directory does not exist"
            )

    if cycle is not None:
        cycle_root = Path(cycle).resolve()
        if not cycle_root.is_dir():
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: --cycle directory does not exist"
            )
        if explicit_project is not None:
            releases_root = (explicit_project / RELEASES_DIRECTORY).resolve()
            if not cycle_root.is_relative_to(releases_root):
                raise DeepContractError(
                    "DEEP_RECOVERY_REJECTED",
                    "TRANSACTION_CONFLICT: --cycle escapes <project>/releases",
                )
            idx = _load_idx(explicit_project)
            matches = []
            for entry in idx["cycles"]:
                if not isinstance(entry, dict):
                    continue
                try:
                    entry_resolved = _entry_root(explicit_project, entry)
                except DeepContractError:
                    continue
                if entry_resolved == cycle_root:
                    matches.append(entry)
            if len(matches) != 1:
                raise DeepContractError(
                    "DEEP_RECOVERY_REJECTED",
                    "TRANSACTION_CONFLICT: --cycle is not uniquely registered under --project",
                )
            return explicit_project, cycle_root, matches[0]
        # Only --cycle given
        if cycle_root.parent.name == RELEASES_DIRECTORY:
            inferred_project = cycle_root.parent.parent
            if release_index_path(inferred_project).is_file():
                idx = _load_idx(inferred_project)
                matches = []
                for entry in idx["cycles"]:
                    if not isinstance(entry, dict):
                        continue
                    try:
                        entry_resolved = _entry_root(inferred_project, entry)
                    except DeepContractError:
                        continue
                    if entry_resolved == cycle_root:
                        matches.append(entry)
                if len(matches) != 1:
                    raise DeepContractError(
                        "DEEP_RECOVERY_REJECTED",
                        "TRANSACTION_CONFLICT: cycle is not uniquely registered in releases/index.json",
                    )
                return inferred_project, cycle_root, matches[0]
        if require_index:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "TRANSACTION_CONFLICT: --cycle is not under a project with releases/index.json",
            )
        return None, cycle_root, None

    # Only --project given
    assert explicit_project is not None
    idx = _load_idx(explicit_project)
    if release_version is not None:
        wanted = validate_release_version(release_version)
        matches = [
            entry
            for entry in idx["cycles"]
            if isinstance(entry, dict) and entry.get("release_version") == wanted
        ]
        if len(matches) != 1:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "TRANSACTION_CONFLICT: release version %s must match exactly one cycle" % wanted,
            )
        entry = matches[0]
    else:
        active = idx.get("active_cycle_id")
        matches = [
            entry
            for entry in idx["cycles"]
            if isinstance(entry, dict) and entry.get("release_cycle_id") == active
        ]
        if len(matches) != 1:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED",
                "TRANSACTION_CONFLICT: releases/index.json has no unique ACTIVE cycle",
            )
        entry = matches[0]
    cycle_root = _entry_root(explicit_project, entry)
    if not cycle_root.is_dir():
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: resolved cycle directory does not exist"
        )
    return explicit_project, cycle_root, entry


def request_identity(entry: str, subcommand: str, args: Mapping[str, Any]) -> dict[str, Any]:
    text = canonical_json_bytes(dict(args)).decode("utf-8")
    return {
        "entry": entry,
        "subcommand": subcommand,
        "args_canonical": text,
        "request_sha256": sha256_bytes(text.encode("utf-8")),
    }


def build_transition_identity_args(
    *,
    to: str,
    actor: str = "anything-roadmap",
    reason: str,
    gates: Sequence[str] = (),
    resume_state: str | None = None,
    blocked_from: str | None = None,
    blocked_reason: str | None = None,
    feedback_ref: str | None = None,
    cycle_root: Path,
) -> dict[str, Any]:
    return {
        "actor": nfc_no_control(actor, "actor"),
        "blocked_from": nfc_no_control(blocked_from, "blocked-from") if blocked_from is not None else None,
        "blocked_reason": nfc_no_control(blocked_reason, "blocked-reason") if blocked_reason is not None else None,
        "feedback_ref": (
            norm_cycle_rel_path(feedback_ref, cycle_root, "feedback-ref") if feedback_ref is not None else None
        ),
        "gates": norm_gates_for_identity(gates),
        "reason": nfc_no_control(reason, "reason"),
        "resume_state": nfc_no_control(resume_state, "resume-state") if resume_state is not None else None,
        "to": nfc_no_control(to, "to"),
    }


def build_closure_identity_args(cycle_root: Path, request_id: str, *, explicit_review_type: str | None = None) -> dict[str, Any]:
    """Derive Closure Audit identity after verifying manifest entry sha256 + bytes (D-NEG-101)."""
    rid = norm_closure_request_id(request_id)
    manifest_path = Path(cycle_root) / "manifest.json"
    try:
        manifest, _ = read_json_strict(manifest_path)
    except InputError as exc:
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: unreadable manifest: %s" % exc
        ) from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("artifacts"), list):
        raise DeepContractError("DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: manifest artifacts missing")
    rel = "05-review/%s/review-request.json" % rid
    matches = [item for item in manifest["artifacts"] if isinstance(item, dict) and item.get("path") == rel]
    if len(matches) != 1:
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED",
            "TRANSACTION_CONFLICT: formal closure request entry %s is missing or duplicated in manifest" % rel,
        )
    entry = matches[0]
    req_path = Path(cycle_root) / rel
    if not req_path.is_file():
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: closure request file missing: %s" % rel
        )
    raw = req_path.read_bytes()
    if entry.get("sha256") != sha256_bytes(raw) or entry.get("bytes") != len(raw):
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED",
            "TRANSACTION_CONFLICT: closure request sha256/bytes differs from manifest registration",
        )
    try:
        req = loads_strict(raw.decode("utf-8"))
    except (UnicodeDecodeError, InputError) as exc:
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: closure request is not valid JSON: %s" % exc
        ) from exc
    if not isinstance(req, dict) or req.get("review_type") != "CLOSURE_AUDIT":
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: request review_type is not CLOSURE_AUDIT"
        )
    if explicit_review_type is not None and explicit_review_type != "CLOSURE_AUDIT":
        raise DeepContractError(
            "DEEP_RECOVERY_REJECTED", "TRANSACTION_CONFLICT: explicit review_type differs from derived CLOSURE_AUDIT"
        )
    return {"request_id": rid, "review_type": "CLOSURE_AUDIT"}


def load_registered_shard_plan(cycle_root: Path) -> tuple[dict[str, Any], str, bytes]:
    """Load active SHARD_PLAN after canonical-path + resolve() + sha256 + bytes checks (D-NEG-104/106)."""
    manifest_path = Path(cycle_root) / "manifest.json"
    try:
        manifest, _ = read_json_strict(manifest_path)
    except InputError as exc:
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "manifest unreadable: %s" % exc) from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("artifacts"), list):
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "manifest artifacts missing")
    entries = [
        item
        for item in manifest["artifacts"]
        if isinstance(item, dict) and item.get("artifact_type") == "SHARD_PLAN"
    ]
    if len(entries) != 1:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN must be registered exactly once in manifest"
        )
    entry = entries[0]
    expected_rel = "05-review/deep-shard-plan.json"
    raw_path = entry.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN manifest path missing")
    normalized = raw_path.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or normalized.startswith("//"):
        try:
            normalized = Path(normalized).resolve().relative_to(Path(cycle_root).resolve()).as_posix()
        except ValueError as exc:
            raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN path outside cycle root") from exc
    else:
        parts = [part for part in normalized.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN path escapes cycle root")
        normalized = "/".join(parts)
    if normalized != expected_rel:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "SHARD_PLAN manifest path must equal 05-review/deep-shard-plan.json (got %r)" % raw_path,
        )
    plan_path = Path(cycle_root) / "05-review" / "deep-shard-plan.json"
    # Check both component reparse points/symlinks and full resolve() boundary.
    try:
        resolved_plan = ensure_no_redirect(plan_path, cycle_root, strict=True)
    except (OSError, DeepContractError) as exc:
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT",
            "SHARD_PLAN file missing or redirected outside cycle root: %s" % exc,
        ) from exc
    if not resolved_plan.is_file():
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN file missing")
    raw = resolved_plan.read_bytes()
    digest = sha256_bytes(raw)
    if entry.get("sha256") != digest or entry.get("bytes") != len(raw):
        raise DeepContractError(
            "DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN sha256/bytes differs from manifest registration"
        )
    try:
        plan = loads_exact(raw.decode("utf-8"))
    except (UnicodeDecodeError, DeepContractError) as exc:
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN is not valid JSON: %s" % exc) from exc
    if not isinstance(plan, dict):
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN must be a JSON object")
    return plan, digest, raw


def resolve_plan_scope_block(plan: Mapping[str, Any], scope: str) -> tuple[str, str]:
    """Return ``(block_kind, shard_id_or_global)`` using ONLY active plan members (D-NEG-103)."""
    if scope == "global":
        return "GLOBAL", "global"
    shards = plan.get("shards")
    if not isinstance(shards, list):
        raise DeepContractError("DEEP_ADJUDICATION_CONFLICT", "SHARD_PLAN shards missing")
    for item in shards:
        if not isinstance(item, Mapping):
            continue
        shard_id = item.get("shard_id")
        if not isinstance(shard_id, str) or not shard_id:
            continue
        canonical_scope = shard_id if shard_id.startswith("shard-") else "shard-" + shard_id
        if scope == shard_id or scope == canonical_scope:
            return "SHARD", shard_id
    raise DeepContractError(
        "DEEP_ADJUDICATION_CONFLICT", "scope %r is not an active member of SHARD_PLAN" % scope
    )


# --------------------------------------------------------------------------
# Formal binding journal validation & recovery (B0-B7/BX, §3.3 8.5, §5.5)
# --------------------------------------------------------------------------


def _parse_created_at(value: Any) -> datetime:
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal created_at is not a canonical timestamp")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise DeepContractError(
            "DEEP_CURRENT_BINDING_FAILED", "formal created_at is not a real calendar timestamp"
        ) from exc
    if parsed.tzinfo is None:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal created_at must carry a timezone")
    return parsed


def validate_journal(journal: Any) -> dict[str, Any]:
    """Validate formal on-disk binding journal BEFORE identity check or replay (Rev36)."""
    if not isinstance(journal, Mapping):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "binding journal is not an object")
    missing = TOP_KEYS - set(journal)
    if missing:
        raise DeepContractError(
            "DEEP_CURRENT_BINDING_FAILED",
            "binding journal lacks formal top-level fields: %s" % ",".join(sorted(missing)),
        )
    if not isinstance(journal.get("schema_version"), str) or not journal["schema_version"]:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal schema_version is not a non-empty string")
    kind = journal.get("kind")
    if not isinstance(kind, str):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal kind is not a string")
    if kind not in KIND_ENUM:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal kind is not a defined enum value")
    if not is_txid(journal.get("transaction_id")):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal transaction_id must be 32 lowercase hex")
    if journal.get("transaction_type") != TRANSACTION_TYPE:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal transaction_type must be BINDING_REFRESH")
    if not isinstance(journal.get("release_cycle_id"), str) or not journal["release_cycle_id"]:
        raise DeepContractError(
            "DEEP_CURRENT_BINDING_FAILED", "formal release_cycle_id must be a non-empty string"
        )
    stage = journal.get("stage")
    if not isinstance(stage, str):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal stage is not a string")
    if stage not in STAGES:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal stage is not a defined enum value")
    _parse_created_at(journal.get("created_at"))
    expected_root = journal.get("root_pending_expected")
    if expected_root is not None and not is_txid(expected_root):
        raise DeepContractError(
            "DEEP_CURRENT_BINDING_FAILED", "formal root_pending_expected must be null or 32 lowercase hex"
        )

    base = journal.get("base")
    if not isinstance(base, Mapping) or (BASE_KEYS - set(base)):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal base section is invalid or incomplete")
    for key in ("manifest_sha256", "workflow_sha256", "binding_sha256"):
        if not is_sha256(base.get(key)):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal base.%s must be 64 hex" % key)
    for key in ("manifest_bytes", "workflow_bytes"):
        if not _is_nonneg_int(base.get(key)):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal base.%s must be non-negative int" % key)

    target = journal.get("target")
    if not isinstance(target, Mapping) or (TARGET_KEYS - set(target)):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal target section is invalid or incomplete")
    for key in ("manifest_sha256", "workflow_sha256", "binding_sha256"):
        if not is_sha256(target.get(key)):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal target.%s must be 64 hex" % key)
    for key in ("manifest_bytes", "workflow_bytes"):
        if not _is_nonneg_int(target.get(key)):
            raise DeepContractError(
                "DEEP_CURRENT_BINDING_FAILED", "formal target.%s must be non-negative int" % key
            )
    for key in ("manifest_canonical_text", "workflow_canonical_text", "binding_canonical_text"):
        if not isinstance(target.get(key), str):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal target.%s must be a string" % key)
    # Self-consistency of target canonical texts vs target digests/bytes (P5-R31-01)
    for label, text_key, sha_key, bytes_key in (
        ("manifest", "manifest_canonical_text", "manifest_sha256", "manifest_bytes"),
        ("workflow", "workflow_canonical_text", "workflow_sha256", "workflow_bytes"),
    ):
        raw = target[text_key].encode("utf-8")
        if sha256_bytes(raw) != target[sha_key] or len(raw) != target[bytes_key]:
            raise DeepContractError(
                "DEEP_CURRENT_BINDING_FAILED", "formal target %s canonical_text/digest mismatch" % label
            )
    binding_raw = target["binding_canonical_text"].encode("utf-8")
    if sha256_bytes(binding_raw) != target["binding_sha256"]:
        raise DeepContractError(
            "DEEP_CURRENT_BINDING_FAILED", "formal target binding canonical_text/digest mismatch"
        )

    request = journal.get("request")
    if not isinstance(request, Mapping) or (REQUEST_KEYS - set(request)):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal request section is invalid or incomplete")
    for key in ("entry", "subcommand", "args_canonical"):
        if not isinstance(request.get(key), str) or not request[key]:
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal request.%s must be non-empty string" % key)
    if not is_sha256(request.get("request_sha256")):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal request.request_sha256 must be 64 hex")

    business = journal.get("business")
    if not isinstance(business, list):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal business must be a list")
    seen: set[str] = set()
    for item in business:
        if not isinstance(item, Mapping) or (BUSINESS_KEYS - set(item)):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal business entry is invalid or incomplete")
        if not is_safe_relpath(item.get("path")):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal business path is not a safe relative path")
        if item["path"] in seen:
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "duplicate formal business path")
        seen.add(item["path"])
        if not isinstance(item.get("exists_before"), bool):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal business exists_before must be bool")
        if not is_sha256(item.get("target_sha256")):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal business target_sha256 must be 64 hex")
        if not _is_nonneg_int(item.get("target_bytes")):
            raise DeepContractError(
                "DEEP_CURRENT_BINDING_FAILED", "formal business target_bytes must be non-negative int"
            )
        if not isinstance(item.get("canonical_text"), str):
            raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "formal business canonical_text must be str")
        raw_b = item["canonical_text"].encode("utf-8")
        if sha256_bytes(raw_b) != item["target_sha256"] or len(raw_b) != item["target_bytes"]:
            raise DeepContractError(
                "DEEP_CURRENT_BINDING_FAILED",
                "formal business canonical_text/digest mismatch for %s" % item["path"],
            )
        if item["exists_before"]:
            if not is_sha256(item.get("base_sha256")) or not _is_nonneg_int(item.get("base_bytes")):
                raise DeepContractError(
                    "DEEP_CURRENT_BINDING_FAILED",
                    "existing business entry requires base_sha256 and base_bytes",
                )
        else:
            if item.get("base_sha256") is not None or item.get("base_bytes") is not None:
                raise DeepContractError(
                    "DEEP_CURRENT_BINDING_FAILED",
                    "new business entry must set base_sha256 and base_bytes to null",
                )
    return dict(journal)


def _read_binding_json(path: Path) -> Any:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "cannot read %s: %s" % (path.name, exc)) from exc
    if data.startswith(b"\xef\xbb\xbf"):
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "%s must not start with a UTF-8 BOM" % path.name)
    try:
        return json.loads(
            data.decode("utf-8"),
            parse_float=Decimal,
            parse_constant=_reject_exact_constant,
            object_pairs_hook=_object_no_duplicates,
        )
    except (UnicodeDecodeError, ValueError, DeepContractError) as exc:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "%s is not valid JSON: %s" % (path.name, exc)) from exc


def load_journal(cycle_path: Path) -> dict[str, Any] | None:
    path = Path(cycle_path) / BINDING_JOURNAL_FILE
    if not path.is_file():
        return None
    return validate_journal(_read_binding_json(path))


def _remove_file(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def _write_exact_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def _pid_alive(pid: Any) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - platform specific
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _try_os_lock(fd: int) -> None:
    if _WINDOWS and msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    elif _POSIX and fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _try_os_unlock(fd: int) -> None:
    if _WINDOWS and msvcrt is not None:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
    elif _POSIX and fcntl is not None:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


def read_lock_owner(cycle_path: Path) -> dict[str, Any] | None:
    owner_path = Path(cycle_path) / LOCK_OWNER_FILE
    if not owner_path.is_file():
        return None
    try:
        data = json.loads(owner_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None


class CycleLock:
    """Stable-inode 0-byte cycle OS-handle lock (Rev36 §3.3 8.2).

    * ``<cycle>/.write-lock`` is always a 0-byte file; once created it is never
      unlinked, renamed, or written to by lock losers, readers, or release.
    * Diagnostic owner metadata lives in ``<cycle>/.write-lock.owner.json`` and
      is written ONLY after acquiring the OS lock and passing takeover checks.
    * ``verify()`` / ``assert_held()`` checks ``fstat(fd)`` vs ``stat(path)``
      ``(st_dev, st_ino)``, link/junction status, and owner token before writes.
    """

    def __init__(
        self,
        cycle_path: Path,
        *,
        purpose: str = "write",
        force: bool = False,
        reason: str | None = None,
        dry_run: bool = False,
        transaction_id: str | None = None,
        stale_seconds: int = STALE_LOCK_SECONDS,
    ):
        self.cycle_path = Path(cycle_path)
        self.path = self.cycle_path / LOCK_FILE
        self.owner_path = self.cycle_path / LOCK_OWNER_FILE
        self.purpose = purpose
        self.force = force
        self.reason = (reason or "").strip()
        self.dry_run = dry_run
        self.transaction_id = transaction_id
        self.stale_seconds = stale_seconds
        self.handle: int | None = None
        self.stat: os.stat_result | None = None
        self.token = os.urandom(16).hex()
        self.lock_takeover = False
        self.forced = False

    def _acquire_fd(self) -> int:
        # Reject symlinks/junctions on the lock path before opening.
        if path_is_link_or_junction(self.path):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: .write-lock is a symlink or reparse point"
            )
        if not self.path.exists():
            try:
                fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                return fd
            except FileExistsError:
                pass
        if path_is_link_or_junction(self.path):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: .write-lock is a symlink or reparse point"
            )
        return os.open(str(self.path), os.O_RDWR)

    def __enter__(self) -> "CycleLock":
        if self.dry_run:
            return self
        legacy_dir = self.cycle_path / LEGACY_LOCK_DIR
        has_legacy_dir = legacy_dir.exists()
        if has_legacy_dir and not self.force:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LEGACY_LOCK_ARTIFACT: .write-lock.d exists"
            )

        fd = self._acquire_fd()
        locked = False
        try:
            try:
                _try_os_lock(fd)
                locked = True
            except OSError:
                owner = read_lock_owner(self.cycle_path)
                if (
                    isinstance(owner, dict)
                    and owner.get("host") == socket.gethostname()
                    and not _pid_alive(owner.get("pid"))
                ):
                    try:
                        _try_os_lock(fd)
                        locked = True
                    except OSError:
                        locked = False
                if not locked:
                    # Keep .write-lock and owner bytes untouched on contention loss.
                    raise DeepContractError(
                        "DEEP_RECOVERY_REJECTED", "LOCK_HELD: the cycle write lock is held"
                    ) from None

            # OS lock is held; check owner metadata for same-host live PID or foreign-host staleness.
            owner = read_lock_owner(self.cycle_path)
            if isinstance(owner, dict) and owner.get("active", True) is not False:
                owner_host = owner.get("host")
                owner_pid = owner.get("pid")
                if owner_host == socket.gethostname():
                    if owner_pid != os.getpid() and _pid_alive(owner_pid):
                        raise DeepContractError(
                            "DEEP_RECOVERY_REJECTED",
                            "LOCK_HELD: same-host live process %s owns the lock" % owner_pid,
                        )
                elif isinstance(owner_host, str) and owner_host:
                    started = owner.get("started_at")
                    age: float | None = None
                    if isinstance(started, str):
                        try:
                            parsed = _parse_created_at(started)
                            now_dt = _parse_created_at(now_iso())
                            age = (now_dt - parsed).total_seconds()
                        except DeepContractError:
                            age = None
                    if not self.force:
                        raise DeepContractError(
                            "DEEP_RECOVERY_REJECTED",
                            "LOCK_HELD: foreign-host lock held by %s (pass --force-lock)" % owner_host,
                        )
                    if age is None or age <= self.stale_seconds:
                        raise DeepContractError(
                            "DEEP_RECOVERY_REJECTED",
                            "LOCK_HELD: foreign-host lock is not stale yet",
                        )
                    self.lock_takeover = True
                    self.forced = True

            if has_legacy_dir and self.force:
                self.lock_takeover = True
                self.forced = True
                import shutil

                shutil.rmtree(legacy_dir, ignore_errors=True)

            st_fd = os.fstat(fd)
            st_path = os.stat(str(self.path))
            if (st_fd.st_dev, st_fd.st_ino) != (st_path.st_dev, st_path.st_ino):
                raise DeepContractError(
                    "DEEP_RECOVERY_REJECTED",
                    "LOCK_OWNERSHIP_LOST: lock inode changed during acquisition",
                )
            self.handle = fd
            self.stat = st_fd
            owner_doc = {
                "active": True,
                "pid": os.getpid(),
                "host": socket.gethostname(),
                "started_at": now_iso(),
                "token": self.token,
                "transaction_id": self.transaction_id,
                "purpose": self.purpose,
                "lock_takeover": self.lock_takeover,
                "forced": self.forced,
            }
            if self.lock_takeover and self.reason:
                owner_doc["takeover_reason"] = self.reason
            atomic_write_bytes(self.owner_path, canonical_json_bytes(owner_doc))
            return self
        except Exception:
            if locked:
                _try_os_unlock(fd)
            try:
                os.close(fd)
            except OSError:
                pass
            self.handle = None
            raise

    def verify(self) -> None:
        """Verify lock handle still matches the canonical inode and owner token."""
        if self.dry_run:
            return
        if self.handle is None or self.stat is None:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: lock handle is not held"
            )
        if path_is_link_or_junction(self.path):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: lock path replaced by link/junction"
            )
        try:
            current = os.stat(str(self.path))
            held = os.fstat(self.handle)
        except OSError as exc:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: lock file stat failed: %s" % exc
            ) from exc
        if (current.st_dev, current.st_ino) != (self.stat.st_dev, self.stat.st_ino) or (
            held.st_dev,
            held.st_ino,
        ) != (self.stat.st_dev, self.stat.st_ino):
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: lock file inode was replaced"
            )
        owner = read_lock_owner(self.cycle_path)
        if not isinstance(owner, dict) or owner.get("token") != self.token:
            raise DeepContractError(
                "DEEP_RECOVERY_REJECTED", "LOCK_OWNERSHIP_LOST: lock owner token mismatch"
            )

    assert_held = verify

    def __exit__(self, exc_type, exc, traceback) -> None:
        if self.handle is None:
            return
        try:
            owner = read_lock_owner(self.cycle_path)
            if isinstance(owner, dict) and owner.get("token") == self.token:
                released_doc = dict(owner)
                released_doc["active"] = False
                released_doc["released_at"] = now_iso()
                try:
                    atomic_write_bytes(self.owner_path, canonical_json_bytes(released_doc))
                except OSError:
                    pass
            _try_os_unlock(self.handle)
            try:
                os.close(self.handle)
            except OSError:
                pass
        finally:
            self.handle = None


def _binding_presence(cycle_path: Path, journal: Mapping[str, Any]) -> dict[str, Any]:
    detail: dict[str, Any] = {}
    for item in journal.get("business") or []:
        path = Path(cycle_path) / item["path"]
        if path.is_file():
            current = sha256_file(path)
            if current == item["target_sha256"]:
                detail[item["path"]] = "target"
            elif item["exists_before"] and current == item["base_sha256"]:
                detail[item["path"]] = "base"
            else:
                detail[item["path"]] = "conflict"
        else:
            detail[item["path"]] = "absent"
    target = journal["target"]
    base = journal["base"]
    for name, rel in (
        ("manifest", "manifest.json"),
        ("workflow", "workflow-state.json"),
        ("binding", CURRENT_BINDING_FILE),
    ):
        path = Path(cycle_path) / rel
        if path.is_file():
            current = sha256_file(path)
            if current == target[name + "_sha256"]:
                detail[name] = "target"
            elif current == base[name + "_sha256"]:
                detail[name] = "base"
            else:
                detail[name] = "conflict"
        else:
            if name == "binding" and base["binding_sha256"] == EMPTY_SHA256:
                detail[name] = "base"
            else:
                detail[name] = "absent"
    return detail


def _target_path_for_binding(cycle_path: Path, name: str) -> Path:
    if name == "manifest":
        return Path(cycle_path) / "manifest.json"
    if name == "workflow":
        return Path(cycle_path) / "workflow-state.json"
    return Path(cycle_path) / CURRENT_BINDING_FILE


def _target_text_for_binding(journal: Mapping[str, Any], name: str) -> str:
    return journal["target"][name + "_canonical_text"]


def _verify_binding_chain_on_disk(
    cycle_path: Path, journal: Mapping[str, Any]
) -> tuple[bool, str]:
    """Shared pre-cleanup full-chain disk verifier (ordinary resume, B5, and B6; P5-R31-02)."""
    cycle_path = Path(cycle_path)
    target = journal["target"]
    for item in journal.get("business") or []:
        path = cycle_path / item["path"]
        if not path.is_file():
            return False, "business file missing after write: %s" % item["path"]
        raw = path.read_bytes()
        if sha256_bytes(raw) != item["target_sha256"] or len(raw) != item["target_bytes"]:
            return False, "business file not target: %s" % item["path"]
    manifest_path = cycle_path / "manifest.json"
    workflow_path = cycle_path / "workflow-state.json"
    binding_path = cycle_path / CURRENT_BINDING_FILE
    for label, path, sha_key in (
        ("manifest", manifest_path, "manifest_sha256"),
        ("workflow", workflow_path, "workflow_sha256"),
        ("binding", binding_path, "binding_sha256"),
    ):
        if not path.is_file():
            return False, "%s missing on disk" % label
        if sha256_file(path) != target[sha_key]:
            return False, "%s bytes do not match journal target" % label
    try:
        workflow = json.loads(workflow_path.read_bytes().decode("utf-8"))
        binding = json.loads(binding_path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return False, "binding chain files unreadable: %s" % exc
    if not isinstance(workflow, dict) or not isinstance(binding, dict):
        return False, "workflow or current-binding is not an object"
    if workflow.get("manifest_sha256") != target["manifest_sha256"]:
        return False, "workflow->manifest reference mismatch"
    if binding.get("manifest_sha256") != target["manifest_sha256"]:
        return False, "binding->manifest reference mismatch"
    if binding.get("workflow_sha256") != target["workflow_sha256"]:
        return False, "binding->workflow reference mismatch"
    last_tx = binding.get("last_transaction")
    last_tid = last_tx.get("transaction_id") if isinstance(last_tx, dict) else binding.get("transaction_id")
    if last_tid != journal["transaction_id"]:
        return False, "current-binding last_transaction.transaction_id != journal transaction_id"
    root_pending = cycle_path / ROOT_PENDING_FILE
    if root_pending.is_file():
        try:
            pending_obj = json.loads(root_pending.read_bytes().decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False, "root pending-update.json is unreadable"
        if not isinstance(pending_obj, dict) or pending_obj.get("transaction_id") != journal["transaction_id"]:
            return False, "root pending transaction_id differs from binding journal"
    return True, ""


def _atomic_stage_persist(
    journal_path: Path, journal: Mapping[str, Any], *, fault: str = ""
) -> tuple[int, int]:
    """Atomically advance binding journal stage to GLOBAL_FILES_WRITTEN (P5-R35-02)."""
    next_journal = dict(journal)
    next_journal["stage"] = GLOBAL_STAGE
    data = canonical_json_bytes(next_journal)
    tmp = journal_path.with_name(journal_path.name + STAGE_TMP_SUFFIX + "-%d" % os.getpid())
    try:
        if fault == "stage_partial":
            with tmp.open("wb") as handle:
                handle.write(data[: max(1, len(data) // 2)])
                handle.flush()
                os.fsync(handle.fileno())
            raise OSError(errno.EIO, "injected stage partial write failure")
        with tmp.open("wb") as handle:
            handle.write(data)
            handle.flush()
            if fault == "stage_fsync":
                raise OSError(errno.EIO, "injected stage fsync failure")
            os.fsync(handle.fileno())
        if fault == "stage_replace":
            raise OSError(errno.ENOSPC, "injected stage replace failure")
        _replace_with_retry(tmp, journal_path)
        return 1, 1
    except OSError:
        _remove_file(tmp)
        raise


def classify_binding(cycle_path: Path) -> dict[str, Any]:
    """Classify the on-disk ordinary-transaction recovery state without writing."""
    cycle_path = Path(cycle_path)
    journal_path = cycle_path / BINDING_JOURNAL_FILE
    root_pending = cycle_path / ROOT_PENDING_FILE
    acc_pending = cycle_path / ACCEPTANCE_PENDING_FILE
    state: dict[str, Any] = {
        "state": "B0",
        "stage": None,
        "journal_present": journal_path.is_file(),
        "root_pending_present": root_pending.is_file(),
        "acceptance_pending_present": acc_pending.is_file(),
        "lock_owner": read_lock_owner(cycle_path),
    }
    if journal_path.is_file():
        journal = load_journal(cycle_path)
        assert journal is not None
        state["journal"] = journal
        state["stage"] = journal["stage"]
        presence = _binding_presence(cycle_path, journal)
        state["entry_state"] = presence
        if not root_pending.is_file():
            state["state"] = "B6" if journal["stage"] == GLOBAL_STAGE else "BX"
        else:
            bus_vals = [presence[item["path"]] for item in journal["business"]]
            all_bus_target = all(v == "target" for v in bus_vals)
            any_bus_target = any(v == "target" for v in bus_vals)
            m, w, b = presence["manifest"], presence["workflow"], presence["binding"]
            if journal["stage"] == GLOBAL_STAGE:
                state["state"] = "B5"
            elif journal["stage"] == "WORKFLOW_REPLACED":
                state["state"] = "B4b" if b == "target" else "B4a"
            elif journal["stage"] == "MANIFEST_REPLACED":
                state["state"] = "B3b" if w == "target" else "B3a"
            elif journal["stage"] == "BUSINESS_WRITTEN":
                state["state"] = "B2b" if m == "target" else "B2a"
            else:
                if all_bus_target and bool(bus_vals):
                    state["state"] = "B1c"
                elif any_bus_target:
                    state["state"] = "B1b"
                else:
                    state["state"] = "B1a"
    elif root_pending.is_file():
        state["state"] = "B1a"
        try:
            state["root_pending"] = _read_binding_json(root_pending)
        except DeepContractError:
            state["root_pending"] = None
    else:
        binding_path = cycle_path / CURRENT_BINDING_FILE
        if binding_path.is_file():
            try:
                cur = _read_binding_json(binding_path)
                state["current_binding"] = cur
                m_path = cycle_path / "manifest.json"
                w_path = cycle_path / "workflow-state.json"
                if (
                    isinstance(cur, dict)
                    and m_path.is_file()
                    and w_path.is_file()
                    and cur.get("manifest_sha256") == sha256_file(m_path)
                    and cur.get("manifest_bytes") == m_path.stat().st_size
                    and cur.get("workflow_sha256") == sha256_file(w_path)
                    and cur.get("workflow_bytes") == w_path.stat().st_size
                ):
                    state["state"] = "B7"
                else:
                    state["state"] = "BX"
            except DeepContractError:
                state["state"] = "BX"
    return state


def recover_binding(
    cycle_path: Path,
    *,
    resume: bool = False,
    abort: bool = False,
    transaction_id: str | None = None,
    fault: str = "",
    lock: CycleLock | None = None,
    extra_business_paths: Sequence[str] = (),
) -> dict[str, Any]:
    """Replay or abort an interrupted ordinary transaction (B0-B7/BX)."""
    cycle_path = Path(cycle_path)
    result: dict[str, Any] = {
        "ok": False,
        "code": "",
        "detail": "",
        "state": "B0",
        "stage": None,
        "entry_state": {},
        "writes": [],
        "skipped": [],
        "deletes": [],
        "stage_write_attempts": 0,
        "stage_replace_calls": 0,
        "precheck_passed": False,
        "semantic_error": "",
        "b7": False,
        "records_retained": True,
    }
    if (cycle_path / ACCEPTANCE_PENDING_FILE).is_file():
        result["code"] = "DEEP_RECOVERY_REQUIRED"
        result["detail"] = "a Deep acceptance pending record exists; run recover-acceptance first"
        return result

    journal_path = cycle_path / BINDING_JOURNAL_FILE
    root_pending = cycle_path / ROOT_PENDING_FILE
    if not journal_path.is_file():
        if root_pending.is_file():
            result["code"] = "PENDING_TRANSACTION_UNRESOLVED"
            result["detail"] = "a root pending record exists without a binding journal; run recover"
            result["state"] = "B1a"
            return result
        # No pending: verify current-binding consistency with manifest & workflow (B0/B7 vs BINDING_NO_INTENT)
        binding_path = cycle_path / CURRENT_BINDING_FILE
        if binding_path.is_file():
            try:
                cur = _read_binding_json(binding_path)
            except DeepContractError as exc:
                result["code"] = "DEEP_CURRENT_BINDING_FAILED"
                result["detail"] = "BINDING_NO_INTENT: %s" % exc.detail
                result["state"] = "BX"
                return result
            m_path = cycle_path / "manifest.json"
            w_path = cycle_path / "workflow-state.json"
            m_ok = m_path.is_file() and cur.get("manifest_sha256") == sha256_file(m_path) and cur.get("manifest_bytes") == m_path.stat().st_size
            w_ok = w_path.is_file() and cur.get("workflow_sha256") == sha256_file(w_path) and cur.get("workflow_bytes") == w_path.stat().st_size
            if not (isinstance(cur, dict) and m_ok and w_ok):
                result["code"] = "DEEP_CURRENT_BINDING_FAILED"
                result["detail"] = "BINDING_NO_INTENT: current-binding.json disagrees with manifest/workflow"
                result["state"] = "BX"
                return result
            last_tx = (cur.get("last_transaction") or {}).get("transaction_id") if isinstance(cur.get("last_transaction"), dict) else cur.get("transaction_id")
            if transaction_id is not None and last_tx is not None and transaction_id != last_tx:
                result["code"] = "DEEP_RECOVERY_REJECTED"
                result["detail"] = "TRANSACTION_CONFLICT: transaction_id differs from current-binding last_transaction"
                result["state"] = "BX"
                return result
            result["state"] = "B7"
        else:
            result["state"] = "B0"
        result["ok"] = True
        result["code"] = "NO_PENDING_TRANSACTION"
        result["b7"] = True
        result["records_retained"] = False
        return result

    try:
        journal = load_journal(cycle_path)
    except DeepContractError as exc:
        result["code"] = exc.code
        result["detail"] = exc.detail
        result["state"] = "BX"
        return result
    assert journal is not None
    result["stage"] = journal["stage"]
    if transaction_id is not None and journal["transaction_id"] != transaction_id:
        result["code"] = "DEEP_RECOVERY_REJECTED"
        result["detail"] = "TRANSACTION_CONFLICT: explicit transaction id differs from journal id"
        return result

    classified = classify_binding(cycle_path)
    state = classified["state"]
    presence = classified.get("entry_state") or _binding_presence(cycle_path, journal)
    result["state"] = state
    result["entry_state"] = dict(presence)

    # Check root pending id match before anything else when present
    if root_pending.is_file():
        try:
            root_obj = _read_binding_json(root_pending)
        except DeepContractError:
            root_obj = None
        if not isinstance(root_obj, dict) or root_obj.get("transaction_id") != journal["transaction_id"]:
            result["code"] = "PENDING_TRANSACTION_UNRESOLVED" if abort else "DEEP_RECOVERY_REJECTED"
            result["detail"] = (
                "PENDING_TRANSACTION_UNRESOLVED: root pending belongs to another transaction"
                if abort
                else "TRANSACTION_CONFLICT: root pending transaction_id differs from binding journal"
            )
            return result

    if abort:
        # --abort exclusive preconditions (P5-R19-02 / P5-R20-02):
        # all business paths untouched (base or recorded absent), all 3 globals at base,
        # no extra unrecorded business paths, root pending absent or same txid.
        if extra_business_paths:
            result["code"] = "DEEP_RECOVERY_REJECTED"
            result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: extra business paths exist outside journal"
            return result
        for item in journal["business"]:
            val = presence[item["path"]]
            if item["exists_before"] and val != "base":
                result["code"] = "DEEP_RECOVERY_REJECTED"
                result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: cannot abort once business path changed (%s)" % item["path"]
                return result
            if not item["exists_before"] and val != "absent":
                result["code"] = "DEEP_RECOVERY_REJECTED"
                result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: cannot abort once new business path was written (%s)" % item["path"]
                return result
        for gname in ("manifest", "workflow", "binding"):
            if presence[gname] != "base":
                result["code"] = "DEEP_RECOVERY_REJECTED"
                result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: cannot abort once %s advanced past base" % gname
                return result
        if lock is not None:
            lock.verify()
        if root_pending.is_file():
            if _remove_file(root_pending):
                result["deletes"].append("root_pending")
        if _remove_file(journal_path):
            result["deletes"].append("binding_journal")
        result["ok"] = True
        result["code"] = "TRANSACTION_ABORTED"
        result["b7"] = True
        result["records_retained"] = False
        return result

    # BX check: root pending absent requires stage == GLOBAL_FILES_WRITTEN (P5-R35-02)
    if state == "BX":
        result["code"] = "DEEP_CURRENT_BINDING_FAILED"
        result["detail"] = "B6 requires GLOBAL_FILES_WRITTEN; journal is at %s without root pending" % journal["stage"]
        return result

    # Validate every business path against {target, base (if exists_before), absent (if not exists_before)}
    for item in journal["business"]:
        path_key = item["path"]
        val = presence[path_key]
        if val == "target":
            continue
        if val == "base" and item["exists_before"]:
            continue
        if val == "absent" and not item["exists_before"]:
            continue
        result["code"] = "DEEP_RECOVERY_REJECTED"
        result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: business path %s is in invalid state %s" % (path_key, val)
        return result

    for gname in ("manifest", "workflow", "binding"):
        if presence[gname] not in ("base", "target"):
            result["code"] = "DEEP_CURRENT_BINDING_FAILED"
            result["detail"] = "%s is neither base nor target (%s)" % (gname, presence[gname])
            return result

    # B6 branch: root pending already deleted, stage == GLOBAL_FILES_WRITTEN -> verify ALL targets & chain, only delete journal
    if state == "B6":
        for item in journal["business"]:
            if presence[item["path"]] != "target":
                result["code"] = "DEEP_RECOVERY_REJECTED"
                result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: B6 business path not target: %s" % item["path"]
                return result
            result["skipped"].append("business:" + item["path"])
        for gname in ("manifest", "workflow", "binding"):
            if presence[gname] != "target":
                result["code"] = "DEEP_CURRENT_BINDING_FAILED"
                result["detail"] = "B6 %s is not at target" % gname
                return result
            result["skipped"].append(gname)
        result["precheck_passed"] = True
        chain_ok, chain_detail = _verify_binding_chain_on_disk(cycle_path, journal)
        if not chain_ok:
            result["semantic_error"] = chain_detail
            result["code"] = "DEEP_CURRENT_BINDING_FAILED"
            result["detail"] = chain_detail
            return result
        if lock is not None:
            lock.verify()
        if _remove_file(journal_path):
            result["deletes"].append("binding_journal")
        result["ok"] = True
        result["code"] = "TRANSACTION_RECOVERED"
        result["b7"] = True
        result["records_retained"] = False
        return result

    # B5 branch: stage == GLOBAL_FILES_WRITTEN and root pending present -> verify ALL targets & chain, 0 writes, delete root then journal
    if state == "B5":
        for item in journal["business"]:
            if presence[item["path"]] != "target":
                result["code"] = "DEEP_RECOVERY_REJECTED"
                result["detail"] = "BUSINESS_ARTIFACTS_INCOMPLETE: B5 business path not target: %s" % item["path"]
                return result
            result["skipped"].append("business:" + item["path"])
        for gname in ("manifest", "workflow", "binding"):
            if presence[gname] != "target":
                result["code"] = "DEEP_CURRENT_BINDING_FAILED"
                result["detail"] = "B5 %s is not at target" % gname
                return result
            result["skipped"].append(gname)
        result["precheck_passed"] = True
        chain_ok, chain_detail = _verify_binding_chain_on_disk(cycle_path, journal)
        if not chain_ok:
            result["semantic_error"] = chain_detail
            result["code"] = "DEEP_CURRENT_BINDING_FAILED"
            result["detail"] = chain_detail
            return result
        if lock is not None:
            lock.verify()
        if _remove_file(root_pending):
            result["deletes"].append("root_pending")
        if fault in ("after-root-pending-deleted", "between-deletes"):
            result["code"] = "TRANSACTION_INTERRUPTED"
            result["detail"] = "interrupted between deleting root pending and binding journal"
            result["records_retained"] = True
            return result
        if _remove_file(journal_path):
            result["deletes"].append("binding_journal")
        result["ok"] = True
        result["code"] = "TRANSACTION_RECOVERED"
        result["b7"] = True
        result["records_retained"] = False
        return result

    # B1a/B1b/B1c/B2a/B2b/B3a/B3b/B4a/B4b replay path
    for item in journal["business"]:
        name = item["path"]
        if presence[name] == "target":
            result["skipped"].append("business:" + name)
            continue
        if lock is not None:
            lock.verify()
        _write_exact_text(cycle_path / name, item["canonical_text"])
        result["writes"].append("business:" + name)

    for gname in ("manifest", "workflow", "binding"):
        if presence[gname] == "target":
            result["skipped"].append(gname)
            continue
        if lock is not None:
            lock.verify()
        text = _target_text_for_binding(journal, gname)
        if gname == "workflow" and fault == "workflow_byte":
            text = canonical_json_bytes({"broken": "workflow"}).decode("utf-8")
        _write_exact_text(_target_path_for_binding(cycle_path, gname), text)
        result["writes"].append(gname)

    result["precheck_passed"] = True
    chain_ok, chain_detail = _verify_binding_chain_on_disk(cycle_path, journal)
    if not chain_ok:
        result["semantic_error"] = chain_detail
        result["code"] = "DEEP_CURRENT_BINDING_FAILED"
        result["detail"] = chain_detail
        return result

    if lock is not None:
        lock.verify()
    try:
        writes, replaces = _atomic_stage_persist(journal_path, journal, fault=fault)
    except OSError as exc:
        result["stage_write_attempts"] = 1
        result["stage_replace_calls"] = 0
        result["code"] = "DEEP_RECOVERY_REJECTED"
        result["detail"] = "STAGE_PERSIST_FAILED: %s" % exc
        result["records_retained"] = True
        return result
    result["stage_write_attempts"] = writes
    result["stage_replace_calls"] = replaces
    if _remove_file(root_pending):
        result["deletes"].append("root_pending")
    if fault in ("after-root-pending-deleted", "between-deletes"):
        result["code"] = "TRANSACTION_INTERRUPTED"
        result["detail"] = "interrupted between deleting root pending and binding journal"
        result["records_retained"] = True
        return result
    if _remove_file(journal_path):
        result["deletes"].append("binding_journal")
    result["ok"] = True
    result["code"] = "TRANSACTION_RECOVERED"
    result["b7"] = True
    result["records_retained"] = False
    return result


def write_journal(cycle_path: Path, journal: Mapping[str, Any]) -> Path:
    """Atomically write the formal binding journal after validating it."""
    validate_journal(journal)
    path = Path(cycle_path) / BINDING_JOURNAL_FILE
    _write_exact_text(path, canonical_json_bytes(dict(journal)).decode("utf-8"))
    return path


def remove_journal(cycle_path: Path) -> bool:
    return _remove_file(Path(cycle_path) / BINDING_JOURNAL_FILE)


def persist_stage(cycle_path: Path, journal: Mapping[str, Any], stage: str) -> dict[str, Any]:
    """Atomically advance the persisted stage and return the new journal payload."""
    if stage not in STAGES:
        raise DeepContractError("DEEP_CURRENT_BINDING_FAILED", "undefined formal stage: %s" % stage)
    next_journal = dict(journal)
    next_journal["stage"] = stage
    validate_journal(next_journal)
    _write_exact_text(Path(cycle_path) / BINDING_JOURNAL_FILE, canonical_json_bytes(next_journal).decode("utf-8"))
    return next_journal


def journal_payload(
    *,
    transaction_id: str,
    cycle_name: str,
    kind: str,
    stage: str,
    created_at: str,
    base: Mapping[str, Any],
    business: list[Mapping[str, Any]],
    target: Mapping[str, Any],
    request: Mapping[str, Any],
    root_pending_expected: str | None = None,
) -> dict[str, Any]:
    """Build and validate a formal binding journal payload."""
    payload = {
        "schema_version": "1.0",
        "kind": kind,
        "transaction_id": transaction_id,
        "transaction_type": TRANSACTION_TYPE,
        "release_cycle_id": cycle_name,
        "stage": stage,
        "created_at": created_at,
        "request": dict(request),
        "base": dict(base),
        "business": [dict(item) for item in business],
        "target": dict(target),
        "root_pending_expected": transaction_id if root_pending_expected is None else root_pending_expected,
    }
    validate_journal(payload)
    return payload


def read_current_binding(cycle_path: Path) -> dict[str, Any] | None:
    path = Path(cycle_path) / CURRENT_BINDING_FILE
    if not path.is_file():
        return None
    try:
        obj, _ = read_json_strict(path)
    except InputError:
        return None
    return obj if isinstance(obj, dict) else None


def build_current_binding_document(
    *,
    cycle_path: Path,
    transaction_id: str,
    manifest_bytes: bytes,
    workflow_bytes: bytes,
    kind: str,
    completed_at: str,
    request_id: str | None = None,
    latest_commit_sha256: str | None = None,
    add_accepted_request_id: str | None = None,
) -> dict[str, Any]:
    """Construct the §3.3 8.8 ``05-review/acceptances/current-binding.json`` payload."""
    existing = read_current_binding(cycle_path) or {}
    commit_tip = (
        latest_commit_sha256
        if latest_commit_sha256 is not None
        else str(existing.get("latest_commit_sha256") or "")
    )
    accepted_ids = list(existing.get("accepted_request_ids") or [])
    if add_accepted_request_id and add_accepted_request_id not in accepted_ids:
        accepted_ids.append(add_accepted_request_id)
    return {
        "schema_version": "1.0",
        "transaction_id": transaction_id,
        "latest_commit_sha256": commit_tip,
        "manifest_sha256": sha256_bytes(manifest_bytes),
        "manifest_bytes": len(manifest_bytes),
        "workflow_sha256": sha256_bytes(workflow_bytes),
        "workflow_bytes": len(workflow_bytes),
        "last_transaction": {
            "transaction_id": transaction_id,
            "request_id": request_id,
            "kind": kind,
            "completed_at": completed_at,
        },
        "accepted_request_ids": accepted_ids,
        "updated_at": completed_at,
    }


# --------------------------------------------------------------------------
# Deep acceptance commit chain & S0-S10/X recovery (§3.3 8.3, 8.4, 8.8, §5.4)
# --------------------------------------------------------------------------


def validate_commit_payload(
    commit: Any,
    commit_path_rel: str,
    cycle_path: Path,
    *,
    expected_prev_sha: str | None = None,
) -> list[str]:
    """Validate one Deep acceptance commit against §3.3 8.8 (no cyclic fields)."""
    problems: list[str] = []
    if not isinstance(commit, Mapping):
        return ["commit %s is not a JSON object" % commit_path_rel]
    extra = set(commit) - COMMIT_ALLOWED_KEYS
    missing = COMMIT_ALLOWED_KEYS - set(commit)
    if extra:
        problems.append("commit %s carries illegal fields: %s" % (commit_path_rel, ",".join(sorted(extra))))
    if missing:
        problems.append("commit %s lacks fields: %s" % (commit_path_rel, ",".join(sorted(missing))))
    if commit.get("transaction_type") != ACCEPTANCE_TRANSACTION_TYPE:
        problems.append("commit %s transaction_type must be %s" % (commit_path_rel, ACCEPTANCE_TRANSACTION_TYPE))
    for key in ("acceptance_sha256", "request_sha256", "report_sha256", "base_workflow_sha256"):
        if not is_sha256(commit.get(key)):
            problems.append("commit %s.%s must be 64-hex sha256" % (commit_path_rel, key))
    prev = commit.get("previous_commit_sha256")
    if not isinstance(prev, str) or (prev != "" and not is_sha256(prev)):
        problems.append("commit %s.previous_commit_sha256 must be empty string or 64-hex" % commit_path_rel)
    if expected_prev_sha is not None and prev != expected_prev_sha:
        problems.append("commit %s previous_commit_sha256 chain broken" % commit_path_rel)
    digests = commit.get("entry_digests")
    if not isinstance(digests, list) or not digests:
        problems.append("commit %s.entry_digests must be a non-empty list" % commit_path_rel)
    else:
        for entry in digests:
            if not isinstance(entry, Mapping):
                problems.append("commit %s.entry_digests contains non-object" % commit_path_rel)
                continue
            rel = entry.get("path")
            if rel == commit_path_rel:
                problems.append("commit %s.entry_digests must not reference commit itself" % commit_path_rel)
                continue
            if not is_safe_relpath(str(rel or "")):
                problems.append("commit %s.entry_digests unsafe path %r" % (commit_path_rel, rel))
                continue
            target = Path(cycle_path) / str(rel)
            if not target.is_file():
                problems.append("commit %s entry missing on disk: %s" % (commit_path_rel, rel))
                continue
            raw = target.read_bytes()
            if sha256_bytes(raw) != entry.get("sha256") or len(raw) != entry.get("bytes"):
                problems.append("commit %s entry digest mismatch: %s" % (commit_path_rel, rel))
    return problems


def load_deep_commit_chain(cycle_path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """Load and independently verify all Deep acceptance commits registered in manifest."""
    cycle_path = Path(cycle_path)
    manifest_path = cycle_path / "manifest.json"
    if not manifest_path.is_file():
        return [], []
    try:
        manifest, _ = read_json_strict(manifest_path)
    except InputError:
        return [], ["manifest.json is unreadable"]
    if not isinstance(manifest, dict):
        return [], ["manifest.json is not an object"]
    commit_entries = [
        item
        for item in (manifest.get("artifacts") or [])
        if isinstance(item, dict)
        and isinstance(item.get("path"), str)
        and item["path"].startswith(ACCEPTANCE_COMMITS_REL + "/")
        and item["path"].endswith(".json")
    ]
    if not commit_entries:
        return [], []

    problems: list[str] = []
    loaded_by_sha: dict[str, dict[str, Any]] = {}
    records: list[dict[str, Any]] = []
    for entry in commit_entries:
        rel = entry["path"]
        cpath = cycle_path / rel
        if not cpath.is_file():
            problems.append("commit file missing: %s" % rel)
            continue
        raw = cpath.read_bytes()
        digest = sha256_bytes(raw)
        if entry.get("sha256") != digest or entry.get("bytes") != len(raw):
            problems.append("commit manifest digest mismatch: %s" % rel)
            continue
        try:
            obj = loads_exact(raw.decode("utf-8"))
        except (UnicodeDecodeError, DeepContractError) as exc:
            problems.append("commit %s unreadable: %s" % (rel, exc))
            continue
        problems.extend(validate_commit_payload(obj, rel, cycle_path))
        if digest in loaded_by_sha:
            problems.append("duplicate commit sha256: %s" % digest)
            continue
        rec = {"path": rel, "sha256": digest, "bytes": len(raw), "commit": obj}
        loaded_by_sha[digest] = rec
        records.append(rec)

    if problems:
        return records, problems

    # Verify linear chain: exactly one root (previous==""), no forks, no cycles.
    roots = [rec for rec in records if rec["commit"].get("previous_commit_sha256") == ""]
    if len(roots) != 1:
        problems.append("commit chain must have exactly one root (found %d)" % len(roots))
        return records, problems
    children: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        prev = rec["commit"].get("previous_commit_sha256")
        if prev != "":
            if prev not in loaded_by_sha:
                problems.append("commit %s references missing previous commit %s" % (rec["path"], prev))
                continue
            children.setdefault(prev, []).append(rec)
    ordered: list[dict[str, Any]] = []
    cursor: dict[str, Any] | None = roots[0]
    visited: set[str] = set()
    while cursor is not None:
        if cursor["sha256"] in visited:
            problems.append("commit chain contains a cycle")
            break
        visited.add(cursor["sha256"])
        ordered.append(cursor)
        nxt = children.get(cursor["sha256"], [])
        if len(nxt) > 1:
            problems.append("commit chain forks after %s" % cursor["sha256"])
            break
        cursor = nxt[0] if nxt else None
    if len(ordered) != len(records) and not problems:
        problems.append("commit chain is disconnected")
    return ordered, problems


def derive_deep_acceptance_plan(
    cycle_path: Path,
    *,
    request_id: str,
    acceptance: Mapping[str, Any],
    acceptance_bytes: bytes,
    manifest: Mapping[str, Any],
    workflow: Mapping[str, Any],
    committed_at: str | None = None,
) -> dict[str, Any]:
    """Deterministically derive commit, manifest, workflow (infra-only), and binding targets."""
    cycle_path = Path(cycle_path)
    txid = str(acceptance["transaction_id"])
    stamp = committed_at or str(acceptance.get("accepted_at") or now_iso())
    acc_rel = "05-review/%s/acceptance.json" % request_id
    req_rel = "05-review/%s/review-request.json" % request_id
    rep_rel = "05-review/%s/review-report.json" % request_id
    commit_rel = "%s/%s.json" % (ACCEPTANCE_COMMITS_REL, txid)

    req_raw = (cycle_path / req_rel).read_bytes()
    rep_raw = (cycle_path / rep_rel).read_bytes()
    base_manifest_raw = (cycle_path / "manifest.json").read_bytes()
    base_workflow_raw = (cycle_path / "workflow-state.json").read_bytes()
    binding_path = cycle_path / CURRENT_BINDING_FILE
    base_binding_sha = sha256_file(binding_path) if binding_path.is_file() else EMPTY_SHA256
    existing_binding = read_current_binding(cycle_path) or {}
    prev_commit_sha = str(existing_binding.get("latest_commit_sha256") or "")

    commit_obj = {
        "schema_version": "1.0",
        "transaction_type": ACCEPTANCE_TRANSACTION_TYPE,
        "transaction_id": txid,
        "release_cycle_id": str(workflow.get("release_cycle_id") or cycle_path.name),
        "request_id": request_id,
        "ownership": {
            "release_cycle_id": str(workflow.get("release_cycle_id") or cycle_path.name),
            "request_id": request_id,
            "transaction_id": txid,
        },
        "acceptance_sha256": sha256_bytes(acceptance_bytes),
        "request_sha256": sha256_bytes(req_raw),
        "report_sha256": sha256_bytes(rep_raw),
        "entry_digests": [
            {"path": acc_rel, "sha256": sha256_bytes(acceptance_bytes), "bytes": len(acceptance_bytes)},
            {"path": rep_rel, "sha256": sha256_bytes(rep_raw), "bytes": len(rep_raw)},
        ],
        "base_workflow_sha256": str(acceptance.get("base_workflow_sha256") or sha256_bytes(base_workflow_raw)),
        "previous_commit_sha256": prev_commit_sha,
        "committed_at": stamp,
    }
    commit_bytes = canonical_json_bytes(commit_obj)
    commit_sha = sha256_bytes(commit_bytes)

    replaced_paths = {acc_rel, rep_rel, commit_rel}
    artifacts = [
        item for item in (manifest.get("artifacts") or []) if isinstance(item, dict) and item.get("path") not in replaced_paths
    ]
    artifacts.extend(
        [
            {
                "path": acc_rel,
                "sha256": sha256_bytes(acceptance_bytes),
                "bytes": len(acceptance_bytes),
                "producer_skill": "anything-roadmap",
                "registered_at": stamp,
                "artifact_type": "OTHER",
            },
            {
                "path": rep_rel,
                "sha256": sha256_bytes(rep_raw),
                "bytes": len(rep_raw),
                "producer_skill": "anything-roadmap-map-reviewer",
                "registered_at": stamp,
                "artifact_type": "REVIEW_REPORT",
            },
            {
                "path": commit_rel,
                "sha256": commit_sha,
                "bytes": len(commit_bytes),
                "producer_skill": "anything-roadmap",
                "registered_at": stamp,
                "artifact_type": "OTHER",
            },
        ]
    )
    next_manifest = dict(manifest)
    next_manifest.update(
        {
            "transaction_id": txid,
            "manifest_version": int(manifest.get("manifest_version") or 1) + 1,
            "artifacts": artifacts,
            "updated_at": stamp,
        }
    )
    manifest_text = dump_json_text(next_manifest)
    manifest_bytes = manifest_text.encode("utf-8")
    manifest_sha = sha256_bytes(manifest_bytes)

    # Infrastructure-only workflow refresh (§3.3 8.1): business state & state_history untouched!
    next_workflow = dict(workflow)
    next_workflow.update(
        {
            "manifest_sha256": manifest_sha,
            "transaction_id": txid,
            "updated_at": stamp,
        }
    )
    workflow_text = dump_json_text(next_workflow)
    workflow_bytes = workflow_text.encode("utf-8")
    workflow_sha = sha256_bytes(workflow_bytes)

    next_binding = build_current_binding_document(
        cycle_path=cycle_path,
        transaction_id=txid,
        manifest_bytes=manifest_bytes,
        workflow_bytes=workflow_bytes,
        kind=ACCEPTANCE_TRANSACTION_TYPE,
        completed_at=stamp,
        request_id=request_id,
        latest_commit_sha256=commit_sha,
        add_accepted_request_id=request_id,
    )
    binding_text = canonical_json_bytes(next_binding).decode("utf-8")
    binding_bytes = binding_text.encode("utf-8")
    binding_sha = sha256_bytes(binding_bytes)

    return {
        "schema_version": "1.0",
        "transaction_type": ACCEPTANCE_TRANSACTION_TYPE,
        "transaction_id": txid,
        "release_cycle_id": str(workflow.get("release_cycle_id") or cycle_path.name),
        "request_id": request_id,
        "stage": "PENDING_WRITTEN",
        "committed_at": stamp,
        "commit_rel": commit_rel,
        "acceptance_sha256": sha256_bytes(acceptance_bytes),
        "request_sha256": sha256_bytes(req_raw),
        "report_sha256": sha256_bytes(rep_raw),
        "base": {
            "manifest_sha256": str(acceptance.get("base_manifest_sha256") or sha256_bytes(base_manifest_raw)),
            "manifest_bytes": len(base_manifest_raw),
            "workflow_sha256": str(acceptance.get("base_workflow_sha256") or sha256_bytes(base_workflow_raw)),
            "workflow_bytes": len(base_workflow_raw),
            "binding_sha256": str(acceptance.get("base_binding_sha256") or base_binding_sha),
        },
        "target": {
            "commit_sha256": commit_sha,
            "commit_bytes": len(commit_bytes),
            "commit_canonical_text": commit_bytes.decode("utf-8"),
            "manifest_sha256": manifest_sha,
            "manifest_bytes": len(manifest_bytes),
            "manifest_canonical_text": manifest_text,
            "workflow_sha256": workflow_sha,
            "workflow_bytes": len(workflow_bytes),
            "workflow_canonical_text": workflow_text,
            "binding_sha256": binding_sha,
            "binding_bytes": len(binding_bytes),
            "binding_canonical_text": binding_text,
        },
    }


def _find_commit_for_request(cycle_path: Path, request_id: str) -> tuple[dict[str, Any] | None, list[str]]:
    chain, problems = load_deep_commit_chain(cycle_path)
    matched = [rec for rec in chain if rec["commit"].get("request_id") == request_id]
    if not matched:
        return None, problems
    return matched[-1], problems


def _verify_s10_acceptance(cycle_path: Path, request_id: str) -> tuple[bool, str, str]:
    """Verify completed Deep acceptance (S10). Returns ``(ok, code, detail)``."""
    cycle_path = Path(cycle_path)
    acc_path = cycle_path / "05-review" / request_id / "acceptance.json"
    req_path = cycle_path / "05-review" / request_id / "review-request.json"
    rep_path = cycle_path / "05-review" / request_id / "review-report.json"
    if not (acc_path.is_file() and req_path.is_file() and rep_path.is_file()):
        return False, "DEEP_ACCEPTANCE_MISMATCH", "acceptance, request, or report file missing"
    try:
        acc = loads_exact(acc_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, DeepContractError) as exc:
        return False, "DEEP_ACCEPTANCE_MISMATCH", "acceptance.json unreadable: %s" % exc
    if not isinstance(acc, dict):
        return False, "DEEP_ACCEPTANCE_MISMATCH", "acceptance.json is not an object"
    req_raw = req_path.read_bytes()
    rep_raw = rep_path.read_bytes()
    if acc.get("request_sha256") != sha256_bytes(req_raw) or acc.get("report_sha256") != sha256_bytes(rep_raw):
        return False, "DEEP_ACCEPTANCE_MISMATCH", "acceptance request_sha256 or report_sha256 differs from disk"
    if acc.get("request_bytes") is not None and acc.get("request_bytes") != len(req_raw):
        return False, "DEEP_ACCEPTANCE_MISMATCH", "acceptance request_bytes differs from disk"
    if acc.get("report_bytes") is not None and acc.get("report_bytes") != len(rep_raw):
        return False, "DEEP_ACCEPTANCE_MISMATCH", "acceptance report_bytes differs from disk"
    commit_rec, chain_problems = _find_commit_for_request(cycle_path, request_id)
    if chain_problems:
        return False, "DEEP_ACCEPTANCE_MISMATCH", "; ".join(chain_problems)
    if commit_rec is None:
        return False, "DEEP_RECOVERY_REJECTED", "no commit record found for acceptance"
    commit_obj = commit_rec["commit"]
    if (
        commit_obj.get("acceptance_sha256") != sha256_file(acc_path)
        or commit_obj.get("request_sha256") != sha256_bytes(req_raw)
        or commit_obj.get("report_sha256") != sha256_bytes(rep_raw)
    ):
        return False, "DEEP_ACCEPTANCE_MISMATCH", "commit digest does not match acceptance/request/report"
    binding = read_current_binding(cycle_path)
    m_path = cycle_path / "manifest.json"
    w_path = cycle_path / "workflow-state.json"
    if not isinstance(binding, dict) or not m_path.is_file() or not w_path.is_file():
        return False, "DEEP_CURRENT_BINDING_FAILED", "current-binding.json or global control files missing"
    if (
        binding.get("manifest_sha256") != sha256_file(m_path)
        or binding.get("manifest_bytes") != m_path.stat().st_size
        or binding.get("workflow_sha256") != sha256_file(w_path)
        or binding.get("workflow_bytes") != w_path.stat().st_size
    ):
        return False, "DEEP_CURRENT_BINDING_FAILED", "current-binding.json disagrees with manifest/workflow"
    try:
        wf = loads_exact(w_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, DeepContractError):
        return False, "DEEP_RECOVERY_REJECTED", "workflow-state.json unreadable"
    if not isinstance(wf, dict) or wf.get("manifest_sha256") != sha256_file(m_path):
        return False, "DEEP_CURRENT_BINDING_FAILED", "workflow manifest_sha256 differs from manifest"
    return True, "OK", ""


def inspect_acceptance_state(cycle_path: Path, request_id: str | None = None) -> dict[str, Any]:
    """Read-only inspector for Deep acceptance records, commits, and pending state."""
    cycle_path = Path(cycle_path)
    pending_path = cycle_path / ACCEPTANCE_PENDING_FILE
    binding_pending = cycle_path / BINDING_JOURNAL_FILE
    root_pending = cycle_path / ROOT_PENDING_FILE
    chain, chain_problems = load_deep_commit_chain(cycle_path)
    cur_binding = read_current_binding(cycle_path)

    info: dict[str, Any] = {
        "ok": True,
        "code": "ACCEPTANCE_INSPECTED",
        "detail": "",
        "state": "S0",
        "pending_present": pending_path.is_file(),
        "binding_pending_present": binding_pending.is_file(),
        "root_pending_present": root_pending.is_file(),
        "commit_count": len(chain),
        "commit_problems": list(chain_problems),
        "current_binding": cur_binding,
        "recovery_required": False,
    }
    if pending_path.is_file():
        try:
            pending = loads_exact(pending_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, DeepContractError) as exc:
            info["ok"] = False
            info["code"] = "DEEP_RECOVERY_REJECTED"
            info["detail"] = "acceptance pending record unreadable: %s" % exc
            info["state"] = "X"
            info["recovery_required"] = True
            return info
        info["pending"] = {
            "transaction_type": pending.get("transaction_type") if isinstance(pending, dict) else None,
            "transaction_id": pending.get("transaction_id") if isinstance(pending, dict) else None,
            "request_id": pending.get("request_id") if isinstance(pending, dict) else None,
            "stage": pending.get("stage") if isinstance(pending, dict) else None,
        }
        info["recovery_required"] = True
        info["state"] = _classify_pending_acceptance_row(cycle_path, pending) if isinstance(pending, dict) else "X"
        return info

    if request_id is not None:
        acc_path = cycle_path / "05-review" / request_id / "acceptance.json"
        rep_path = cycle_path / "05-review" / request_id / "review-report.json"
        if not acc_path.is_file():
            info["ok"] = False
            info["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            info["detail"] = "acceptance.json missing for %s" % request_id
            info["state"] = "S0"
            return info
        try:
            acc, _ = read_json_strict(acc_path)
        except (OSError, UnicodeDecodeError, InputError) as exc:
            info["ok"] = False
            info["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            info["detail"] = "acceptance.json unreadable: %s" % exc
            info["state"] = "X"
            return info
        info["acceptance"] = acc
        # Legacy Lite/Standard records do not require request_sha256 or Deep commits.
        if isinstance(acc, dict) and "request_sha256" not in acc and not chain:
            rep_match = rep_path.is_file() and acc.get("report_sha256") == sha256_file(rep_path)
            info["report_sha256_match"] = rep_match
            info["legacy"] = True
            if not rep_match:
                info["ok"] = False
                info["code"] = "DEEP_ACCEPTANCE_MISMATCH"
                info["detail"] = "legacy acceptance report_sha256 mismatch"
            return info
        commit_rec = next((r for r in chain if r["commit"].get("request_id") == request_id), None)
        if commit_rec is None and not chain_problems:
            info["state"] = "S1"
            info["recovery_required"] = True
            return info
        ok_s10, code_s10, detail_s10 = _verify_s10_acceptance(cycle_path, request_id)
        if not ok_s10:
            info["ok"] = False
            info["code"] = code_s10
            info["detail"] = detail_s10
            info["state"] = "X"
            return info
        info["state"] = "S10"
        info["commit_sha256"] = commit_rec["sha256"] if commit_rec else None
        return info

    if chain_problems:
        info["ok"] = False
        info["code"] = "DEEP_ACCEPTANCE_MISMATCH"
        info["detail"] = "; ".join(chain_problems)
        info["state"] = "X"
    elif chain:
        info["state"] = "S10"
    return info


def _classify_pending_acceptance_row(cycle_path: Path, pending: Mapping[str, Any]) -> str:
    """Classify S2-S9 or X from an on-disk Deep acceptance pending record."""
    if pending.get("transaction_type") != ACCEPTANCE_TRANSACTION_TYPE:
        return "X"
    stage = pending.get("stage")
    if stage not in ACCEPTANCE_STAGES:
        return "X"
    target = pending.get("target")
    base = pending.get("base")
    commit_rel = pending.get("commit_rel")
    if not isinstance(target, Mapping) or not isinstance(base, Mapping) or not isinstance(commit_rel, str):
        return "X"
    m_path = Path(cycle_path) / "manifest.json"
    w_path = Path(cycle_path) / "workflow-state.json"
    b_path = Path(cycle_path) / CURRENT_BINDING_FILE
    c_path = Path(cycle_path) / commit_rel
    if not m_path.is_file() or not w_path.is_file():
        return "X"
    m_sha = sha256_file(m_path)
    w_sha = sha256_file(w_path)
    b_sha = sha256_file(b_path) if b_path.is_file() else EMPTY_SHA256
    c_present = c_path.is_file()
    c_target = c_present and sha256_file(c_path) == target.get("commit_sha256")
    if c_present and not c_target:
        return "X"

    m_state = "target" if m_sha == target.get("manifest_sha256") else ("base" if m_sha == base.get("manifest_sha256") else "other")
    w_state = "target" if w_sha == target.get("workflow_sha256") else ("base" if w_sha == base.get("workflow_sha256") else "other")
    b_state = "target" if b_sha == target.get("binding_sha256") else ("base" if b_sha == base.get("binding_sha256") else "other")
    if "other" in (m_state, w_state, b_state):
        return "X"

    if stage == "PENDING_WRITTEN":
        if not c_present and m_state == "base" and w_state == "base" and b_state == "base":
            return "S2"
        if c_target and m_state == "base" and w_state == "base" and b_state == "base":
            return "S3"
        if c_target and m_state == "target" and w_state == "base" and b_state == "base":
            return "S4"
        return "X"
    if stage == "MANIFEST_REPLACED":
        if c_target and m_state == "target" and w_state == "base" and b_state == "base":
            return "S5"
        if c_target and m_state == "target" and w_state == "target" and b_state == "base":
            return "S6"
        return "X"
    if stage == "WORKFLOW_REFRESHED":
        if c_target and m_state == "target" and w_state == "target" and b_state == "base":
            return "S7"
        if c_target and m_state == "target" and w_state == "target" and b_state == "target":
            return "S8"
        return "X"
    if stage == "BINDING_WRITTEN":
        if c_target and m_state == "target" and w_state == "target" and b_state == "target":
            return "S9"
        return "X"
    return "X"


def recover_acceptance_state(
    cycle_path: Path,
    *,
    request_id: str | None = None,
    transaction_id: str | None = None,
    dry_run: bool = False,
    lock: CycleLock | None = None,
    fault: str = "",
) -> dict[str, Any]:
    """Full §3.3 8.3/8.4 S0-S10/X Deep acceptance recovery state machine."""
    cycle_path = Path(cycle_path)
    out: dict[str, Any] = {
        "ok": False,
        "code": "",
        "detail": "",
        "state": "S0",
        "recovered_stage": None,
        "writes": [],
        "deletes": [],
        "dry_run": dry_run,
    }
    pending_path = cycle_path / ACCEPTANCE_PENDING_FILE
    binding_pending = cycle_path / BINDING_JOURNAL_FILE
    root_pending = cycle_path / ROOT_PENDING_FILE

    # Ordinary pending routed to recover-acceptance -> DEEP_RECOVERY_REJECTED (PENDING_TRANSACTION_UNRESOLVED)
    if not pending_path.is_file() and (binding_pending.is_file() or root_pending.is_file()):
        out["code"] = "DEEP_RECOVERY_REJECTED"
        out["detail"] = "PENDING_TRANSACTION_UNRESOLVED: ordinary pending exists; use recover-binding or recover"
        out["state"] = "X"
        return out

    if not pending_path.is_file():
        if not request_id:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "S0: no pending acceptance transaction and no --request-id supplied"
            out["state"] = "S0"
            return out
        acc_path = cycle_path / "05-review" / request_id / "acceptance.json"
        if not acc_path.is_file():
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "S0: no acceptance record found for %s" % request_id
            out["state"] = "S0"
            return out
        try:
            acc_raw = acc_path.read_bytes()
            acc = loads_exact(acc_raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, DeepContractError) as exc:
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "acceptance.json unreadable: %s" % exc
            out["state"] = "X"
            return out
        if not isinstance(acc, dict) or acc.get("request_id") != request_id:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "acceptance.json ownership mismatch"
            out["state"] = "X"
            return out
        if transaction_id is not None and acc.get("transaction_id") != transaction_id:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "TRANSACTION_CONFLICT: transaction_id differs from acceptance record"
            out["state"] = "X"
            return out
        req_path = cycle_path / "05-review" / request_id / "review-request.json"
        rep_path = cycle_path / "05-review" / request_id / "review-report.json"
        if not req_path.is_file() or not rep_path.is_file():
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "request or report missing for %s" % request_id
            out["state"] = "X"
            return out
        if (
            acc.get("request_sha256") != sha256_file(req_path)
            or acc.get("report_sha256") != sha256_file(rep_path)
        ):
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "acceptance request/report sha256 mismatch"
            out["state"] = "X"
            return out

        commit_rec, chain_problems = _find_commit_for_request(cycle_path, request_id)
        if chain_problems:
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "; ".join(chain_problems)
            out["state"] = "X"
            return out
        if commit_rec is not None:
            # S10: completed idempotency check (ZERO writes, ZERO lock!)
            ok_s10, code_s10, detail_s10 = _verify_s10_acceptance(cycle_path, request_id)
            if not ok_s10:
                out["code"] = code_s10
                out["detail"] = detail_s10
                out["state"] = "X"
                return out
            out["ok"] = True
            out["code"] = "TRANSACTION_RECOVERED"
            out["state"] = "S10"
            out["recovered_stage"] = "S10"
            out["final_manifest_sha256"] = sha256_file(cycle_path / "manifest.json")
            out["final_workflow_sha256"] = sha256_file(cycle_path / "workflow-state.json")
            out["final_binding_sha256"] = sha256_file(cycle_path / CURRENT_BINDING_FILE)
            return out

        # S1: acceptance written, pending not yet written; base anchors must match disk manifest & workflow!
        m_path = cycle_path / "manifest.json"
        w_path = cycle_path / "workflow-state.json"
        if (
            not m_path.is_file()
            or not w_path.is_file()
            or acc.get("base_manifest_sha256") != sha256_file(m_path)
            or acc.get("base_workflow_sha256") != sha256_file(w_path)
        ):
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "S1 base manifest/workflow anchor does not match current files"
            out["state"] = "X"
            return out
        out["state"] = "S1"
        if dry_run:
            out["ok"] = True
            out["code"] = "ACCEPTANCE_RECOVERY_PLANNED"
            out["recovered_stage"] = "S1"
            return out
        manifest_obj, _ = read_json_strict(m_path)
        workflow_obj, _ = read_json_strict(w_path)
        pending = derive_deep_acceptance_plan(
            cycle_path,
            request_id=request_id,
            acceptance=acc,
            acceptance_bytes=acc_raw,
            manifest=manifest_obj,
            workflow=workflow_obj,
        )
        if lock is not None:
            lock.verify()
        _write_exact_text(pending_path, canonical_json_bytes(pending).decode("utf-8"))
        out["writes"].append(ACCEPTANCE_PENDING_FILE)
        row = "S2"
    else:
        try:
            pending = loads_exact(pending_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, DeepContractError) as exc:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "acceptance pending unreadable: %s" % exc
            out["state"] = "X"
            return out
        if not isinstance(pending, dict) or pending.get("transaction_type") != ACCEPTANCE_TRANSACTION_TYPE:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "PENDING_TRANSACTION_UNRESOLVED: pending is not DEEP_ACCEPTANCE_REGISTRATION"
            out["state"] = "X"
            return out
        if request_id is not None and pending.get("request_id") != request_id:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "request_id differs from pending transaction ownership"
            out["state"] = "X"
            return out
        if transaction_id is not None and pending.get("transaction_id") != transaction_id:
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "TRANSACTION_CONFLICT: transaction_id differs from pending transaction"
            out["state"] = "X"
            return out
        rid = str(pending.get("request_id") or "")
        acc_path = cycle_path / "05-review" / rid / "acceptance.json"
        req_path = cycle_path / "05-review" / rid / "review-request.json"
        rep_path = cycle_path / "05-review" / rid / "review-report.json"
        if not (acc_path.is_file() and req_path.is_file() and rep_path.is_file()):
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "acceptance, request, or report missing"
            out["state"] = "X"
            return out
        if (
            pending.get("acceptance_sha256") != sha256_file(acc_path)
            or pending.get("request_sha256") != sha256_file(req_path)
            or pending.get("report_sha256") != sha256_file(rep_path)
        ):
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "acceptance/request/report bytes differ from pending digests"
            out["state"] = "X"
            return out
        # Validate commit target payload has no illegal fields before any write (D-NEG-80)
        target = pending.get("target") or {}
        try:
            commit_obj = loads_exact(str(target.get("commit_canonical_text") or ""))
        except DeepContractError as exc:
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "pending commit payload invalid: %s" % exc
            out["state"] = "X"
            return out
        commit_rel = str(pending.get("commit_rel") or "")
        commit_problems = validate_commit_payload(commit_obj, commit_rel, cycle_path)
        if commit_problems:
            out["code"] = "DEEP_ACCEPTANCE_MISMATCH"
            out["detail"] = "; ".join(commit_problems)
            out["state"] = "X"
            return out
        row = _classify_pending_acceptance_row(cycle_path, pending)
        out["state"] = row
        if row == "X":
            out["code"] = "DEEP_RECOVERY_REJECTED"
            out["detail"] = "disk files and pending stage form an illegal combination (X)"
            return out
        if dry_run:
            out["ok"] = True
            out["code"] = "ACCEPTANCE_RECOVERY_PLANNED"
            out["recovered_stage"] = row
            return out

    # Advance deterministically through S2 -> S10 with lock.verify() before every write.
    target = pending["target"]
    commit_rel = pending["commit_rel"]
    rid = str(pending["request_id"])

    def _advance_pending_stage(new_stage: str) -> None:
        pending["stage"] = new_stage
        if lock is not None:
            lock.verify()
        _write_exact_text(pending_path, canonical_json_bytes(pending).decode("utf-8"))

    if row == "S2":
        if lock is not None:
            lock.verify()
        _write_exact_text(cycle_path / commit_rel, target["commit_canonical_text"])
        out["writes"].append(commit_rel)
        if fault == "after-commit":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after commit"
            return out
        row = "S3"
    if row == "S3":
        if lock is not None:
            lock.verify()
        _write_exact_text(cycle_path / "manifest.json", target["manifest_canonical_text"])
        out["writes"].append("manifest.json")
        if fault == "after-manifest":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after manifest"
            return out
        row = "S4"
    if row == "S4":
        _advance_pending_stage("MANIFEST_REPLACED")
        if fault == "after-manifest-stage":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after manifest stage"
            return out
        row = "S5"
    if row == "S5":
        if lock is not None:
            lock.verify()
        _write_exact_text(cycle_path / "workflow-state.json", target["workflow_canonical_text"])
        out["writes"].append("workflow-state.json")
        if fault == "after-workflow":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after workflow"
            return out
        row = "S6"
    if row == "S6":
        _advance_pending_stage("WORKFLOW_REFRESHED")
        if fault == "after-workflow-stage":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after workflow stage"
            return out
        row = "S7"
    if row == "S7":
        if lock is not None:
            lock.verify()
        _write_exact_text(cycle_path / CURRENT_BINDING_FILE, target["binding_canonical_text"])
        out["writes"].append(CURRENT_BINDING_FILE)
        if fault == "after-binding":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after binding"
            return out
        row = "S8"
    if row == "S8":
        _advance_pending_stage("BINDING_WRITTEN")
        if fault == "after-binding-stage":
            out["code"] = "TRANSACTION_INTERRUPTED"
            out["detail"] = "fault after binding stage"
            return out
        row = "S9"

    # Step 9: full-chain verification BEFORE Step 10 deleting pending!
    ok_s10, code_s10, detail_s10 = _verify_s10_acceptance(cycle_path, rid)
    if not ok_s10:
        out["code"] = code_s10
        out["detail"] = detail_s10
        return out
    if lock is not None:
        lock.verify()
    if _remove_file(pending_path):
        out["deletes"].append(ACCEPTANCE_PENDING_FILE)
    out["ok"] = True
    out["code"] = "TRANSACTION_RECOVERED"
    out["recovered_stage"] = out["state"]
    out["final_manifest_sha256"] = sha256_file(cycle_path / "manifest.json")
    out["final_workflow_sha256"] = sha256_file(cycle_path / "workflow-state.json")
    out["final_binding_sha256"] = sha256_file(cycle_path / CURRENT_BINDING_FILE)
    out["commit_sha256"] = target["commit_sha256"]
    return out
