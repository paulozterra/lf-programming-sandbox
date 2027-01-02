"""T7: bounded repository implementation index and evidence-only reuse decision.

No models, filename guessing, substring matching, or implicit BUILD_NEW.
A requirement without an exact typed implementation marker stays unresolved.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, storage

import hashlib
import importlib.util
import json
from pathlib import Path
import re
from pilot.orchestrator import finding_verifications as fv
from pilot.orchestrator import inherited_defects, visual_defects

# CHG-1208 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SHA = re.compile(r"[0-9a-f]{64}\Z")
RULE_REF = re.compile(r"(?<![A-Za-z0-9_])(?:REQ|RULE)-[A-Za-z0-9_-]+")
JAVA_TYPE = re.compile(r"(?m)^\s*public\s+(?:abstract\s+|final\s+)?(?:class|interface|record|enum)\s+([A-Za-z_]\w*)")
JAVA_METHOD = re.compile(r"(?m)^\s*public\s+(?:static\s+|final\s+|synchronized\s+)*([\w<>, ?\[\].]+)\s+([A-Za-z_]\w*)\s*\(([^)]*)\)")
JAVA_MAPPING = re.compile(r'@(Get|Post|Put|Patch|Delete|Request)Mapping\s*\(\s*(?:"([^"]+)"|value\s*=\s*"([^"]+)")')
JAVA_ERRORS = re.compile(r'\b[A-Z][A-Z0-9]*-[A-Z0-9-]{2,}\b')
TS_EXPORT = re.compile(r"(?m)^\s*export\s+(?:default\s+)?(?:async\s+)?(?:function|class|const|type|interface)\s+([A-Za-z_]\w*)")
# CHG-1148: the same for a product whose HTTP layer is Jakarta REST (Quarkus).
_JAX_ARGS = r'\((?:[^()"]|"(?:\\.|[^"\\])*"|\((?:[^()"]|"(?:\\.|[^"\\])*"|\([^()]*\))*\))*\)'
JAX_RUN = re.compile(r"(?:@[A-Za-z_][\w.]*(?:\s*" + _JAX_ARGS + r")?\s*)+")
JAX_VERB = re.compile(r"@(GET|POST|PUT|PATCH|DELETE)\b")
JAX_PATH = re.compile(r'@Path\s*\(\s*(?:value\s*=\s*)?(?:"([^"]*)"\s*\))?')
JAX_TYPE = re.compile(r"(?:(?:public|protected|private|abstract|final|static|sealed)\s+)*(?:class|interface|record)\b")
JAVA_COMMENT = re.compile(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', re.S)
METHODS = {"Get": "GET", "Post": "POST", "Put": "PUT", "Patch": "PATCH", "Delete": "DELETE"}


class ReuseBlocked(ValueError):
    pass


def _code_files(root: Path):
    from pilot.config import project_config as _project
    # CHG-1145: a product may have no component of one of the areas yet.
    folders = tuple(root / source for kind, area in (("maven", "BACKEND"), ("npm", "FRONTEND"))
                    if any(item["kind"] == kind for _, item in _project.area_components(area))
                    for source in _project.area_component(area, kind)["source_roots"])
    for folder in folders:
        if not folder.is_dir() or folder.is_symlink():
            continue
        for path in sorted(folder.rglob("*")):
            if path.is_symlink():
                raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
            if path.is_file() and path.suffix in (".java", ".ts", ".tsx") \
                    and not any(part in ("node_modules", "__tests__", "test") for part in path.parts):
                yield path


def jax_endpoints(src: str, prefix: str = "") -> list[tuple[str, str]]:
    """CHG-1148: [(method, route)] a Jakarta REST class serves: the product's
    HTTP prefix, the type's @Path and the method's. A path that is not a
    literal cannot be read here and is left out."""
    if "jakarta.ws.rs" not in src:
        return []
    src = JAVA_COMMENT.sub(lambda m: m.group(0) if m.group(0).startswith('"') else " ", src)
    found, base = [], ""
    for run in JAX_RUN.finditer(src):
        path = JAX_PATH.search(run.group(0))
        own = "" if path is None else path.group(1)
        if JAX_TYPE.match(src, run.end()):
            base = own
            continue
        verb = JAX_VERB.search(run.group(0))
        if verb is None or own is None or base is None:
            continue
        parts = [part.strip("/") for part in (prefix, base, own)]
        route = "/" + "/".join(part for part in parts if part)
        found.append((verb.group(1), re.sub(r"\{\s*(\w+)\s*:[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", r"{\1}", route)))
    return found


def http_prefix(root: Path) -> str:
    """The prefix a Quarkus component puts before every route, as its versioned
    configuration declares it; "" without one (the sandbox)."""
    from pilot.config import project_config as _project
    for _, item in _project.area_components("BACKEND"):
        for name in item["config_files"]:
            file = Path(root) / name
            if file.suffix == ".properties" and file.is_file() and not file.is_symlink():
                for line in file.read_text("utf-8").splitlines():
                    key, _, value = line.partition("=")
                    if key.strip() == "quarkus.http.root-path":
                        return value.strip()
    return ""


def index(root: Path) -> dict:
    entries = []
    prefix = http_prefix(root)
    for file in _code_files(root):
        raw = file.read_bytes()
        try:
            src = raw.decode("utf-8")
        except UnicodeError as exc:
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
        rel = file.relative_to(root).as_posix()
        sha = hashlib.sha256(raw).hexdigest()
        markers = sorted(set(RULE_REF.findall(src)))
        signatures = []
        endpoints = []
        if file.suffix == ".java":
            signatures = ["type:" + name for name in JAVA_TYPE.findall(src)]
            signatures += ["method:" + name + "(" + re.sub(r"\s+", " ", params.strip()) + "):" +
                           re.sub(r"\s+", " ", result.strip())
                           for result, name, params in JAVA_METHOD.findall(src)]
            endpoints = [{"method": METHODS.get(kind, "ANY"),
                          "route": a or b} for kind, a, b in JAVA_MAPPING.findall(src)]
            endpoints += [{"method": method, "route": route}
                          for method, route in jax_endpoints(src, prefix)]
        else:
            signatures = ["export:" + name for name in TS_EXPORT.findall(src)]
            if "/app/" in rel and file.name == "page.tsx":
                route = "/" + rel.split("/app/", 1)[1].rsplit("/page.tsx", 1)[0]
                endpoints = [{"method": "PAGE", "route": route.rstrip("/") or "/"}]
        for sig in signatures:
            entries.append({"kind": "public_signature", "key": sig, "path": rel,
                            "sha256": sha, "rule_refs": markers})
        for row in endpoints:
            entries.append({"kind": "endpoint", "key": row["method"] + " " + row["route"],
                            "path": rel, "sha256": sha, "rule_refs": markers})
        for code in sorted(set(JAVA_ERRORS.findall(src))):
            entries.append({"kind": "error_code", "key": code, "path": rel,
                            "sha256": sha, "rule_refs": markers})
        for marker in markers:
            entries.append({"kind": "implemented_rule", "key": marker, "path": rel,
                            "sha256": sha, "rule_refs": markers})
    return {"schema_version": "T7_CODE_INDEX_V1",
            "entries": sorted(entries, key=lambda e:(e["kind"],e["key"],e["path"]))}


def _unique(entries, kind, key):
    matches = [e for e in entries if e["kind"] == kind and e["key"] == key]
    paths = {e["path"] for e in matches}
    if len(paths) > 1:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    return matches[0] if matches else None


def _registry_matches(ledger: dict, key: str, endpoint: str | None) -> tuple[list[dict], list[dict]]:
    exact, related = [], []
    for row in ledger.get("entries", []):
        if not isinstance(row, dict):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        rules = row.get("rule_codes", [])
        endpoints = row.get("endpoints", [])
        if not isinstance(rules, list) or not isinstance(endpoints, list):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        if key in rules:
            exact.append(row)
        elif endpoint and endpoint in endpoints:
            related.append(row)
    return exact, related


def _own_area_entries(exact: list[dict], obligation: dict, rule: str) -> list[dict]:
    """CHG-0875: a rule with obligations in several areas has one implementing
    lot per area (A9 area projections). Only the entry of this obligation's
    typed area can attest it. A legacy obligation without a typed area is
    never attested by a projected rule (registry projected_rule_codes)."""
    area = _scope_area(obligation)
    return [row for row in exact
            if (row.get("area") == area if area is not None
                else rule not in (row.get("projected_rule_codes") or []))]


def _current_entries(rows: list[dict], rule: str) -> tuple[list[dict], list[dict]]:
    """CHG-0883: (current, replaced). An entry is replaced for `rule` when the
    registry records that a later EXTEND of that same rule in the same area
    superseded it (implemented_registry.mark_superseded: the later lot's own
    reuse assessment cites this entry, and its merge descends from this one).
    A replaced entry whose successor is not among `rows` is never dropped
    silently: still ambiguous."""
    present = {row.get("merge_sha") for row in rows}
    current, replaced = [], []
    for row in rows:
        marks = row.get("superseded_by", [])
        if not isinstance(marks, list) or any(
                not isinstance(x, dict) or not isinstance(x.get("rule_code"), str)
                or not isinstance(x.get("merge_sha"), str) for x in marks):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        successors = [x["merge_sha"] for x in marks if x["rule_code"] == rule]
        if not successors:
            current.append(row)
        elif all(sha in present and sha != row.get("merge_sha") for sha in successors):
            replaced.append(row)
        else:
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    return current, replaced


def registry_entry(registry: dict, obligation: dict) -> dict | None:
    """CHG-0883: the one registry entry that implements this obligation's
    rule in its own area, chosen with the same criteria as assess (CHG-0875
    area projections, then CHG-0883 superseded entries); None when there is
    none or still several. Used by the CI candidate check."""
    rule = obligation.get("source_requirement_id")
    if not isinstance(rule, str):
        return None
    exact, _ = _registry_matches(registry, rule, None)
    try:
        own, _ = _current_entries(_own_area_entries(exact, obligation, rule), rule)
    except ReuseBlocked:
        return None
    return own[0] if len(own) == 1 else None


# Only ever used with fullmatch as a yes/no test: the capture group of the
# module pattern changes nothing (CHG-1208).
TRAIN_MERGE = route_identity.MERGE_SUBJECT
INTEGRATION_BRANCH = re.compile(r"lf/native-integration/[a-z][a-z0-9_-]{0,31}-run-[1-9][0-9]*\Z")


def _git(root: Path, *argv: str):
    import subprocess
    return subprocess.run(["git", "-C", str(root), *argv], capture_output=True, text=True)


def extended_by_verified_integrations(root: Path, rel: str, since: str) -> list[str] | None:
    """T41: a registered file may legitimately change after its entry when a
    later lot EXTENDs the same component. Accept the drift only if every
    main-line commit that touched the file since the entry's merge is a
    Train merge; in CI of a pending verified-integration PR, also the PR's
    own commits (not yet on main). Returns the extending commits, or None.

    CHG-0779: a branch that merged main (by hand or the Train's "Merge main
    into PR branch") carries main's changes to the file in a merge commit on
    its own first-parent line. When the PR does not modify the file, its
    lineage is main's: see _extended_on_main_base. Tried only after the rule
    above, which is unchanged."""
    commits = _extended_on_head(root, rel, since)
    return commits if commits is not None else _extended_on_main_base(root, rel, since)


def _extended_on_head(root: Path, rel: str, since: str) -> list[str] | None:
    if not isinstance(since, str) or not re.fullmatch(r"[0-9a-f]{40}", since):
        return None
    if _git(root, "merge-base", "--is-ancestor", since, "HEAD").returncode != 0:
        return None
    log = _git(root, "log", "--first-parent", "--format=%H%x09%s", since + "..HEAD", "--", rel)
    if log.returncode != 0:
        return None
    import os
    pending = INTEGRATION_BRANCH.fullmatch(os.environ.get("LF_PENDING_INTEGRATION_BRANCH", "")) is not None
    commits = []
    for line in log.stdout.splitlines():
        commit, _, subject = line.partition("\t")
        if TRAIN_MERGE.fullmatch(subject):
            commits.append(commit)
            continue
        on_main = _git(root, "merge-base", "--is-ancestor", commit, "origin/main").returncode == 0
        if pending and not on_main:
            commits.append(commit)  # the verified integration under review
            continue
        return None
    return commits or None


def _extended_on_main_base(root: Path, rel: str, since: str) -> list[str] | None:
    """CHG-0779: the PR does not modify the file (HEAD, the working tree and
    the merge-base of HEAD with origin/main hold the same blob), so the drift
    is judged on main's own history since..merge-base, where every commit
    that touched the file must be a Train merge. No pending-integration
    exception here. Without origin/main (shallow checkout) it stays blocked."""
    if not isinstance(since, str) or not re.fullmatch(r"[0-9a-f]{40}", since):
        return None
    base = _git(root, "merge-base", "HEAD", "origin/main")
    if base.returncode != 0:
        return None
    base = base.stdout.strip()
    at_head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD:" + rel)
    at_base = _git(root, "rev-parse", "--verify", "--quiet", base + ":" + rel)
    live = _git(root, "hash-object", "--", rel)
    if (at_head.returncode != 0 or at_base.returncode != 0 or live.returncode != 0
            or not at_head.stdout.strip()
            or len({at_head.stdout.strip(), at_base.stdout.strip(), live.stdout.strip()}) != 1):
        return None
    if _git(root, "merge-base", "--is-ancestor", since, base).returncode != 0:
        return None
    log = _git(root, "log", "--first-parent", "--format=%H%x09%s", since + ".." + base, "--", rel)
    if log.returncode != 0:
        return None
    commits = []
    for line in log.stdout.splitlines():
        commit, _, subject = line.partition("\t")
        if not TRAIN_MERGE.fullmatch(subject):
            return None
        commits.append(commit)
    return commits or None


def _verified_context(root: Path, row: dict) -> list[dict]:
    refs = row.get("files")
    if not isinstance(refs, list) or not refs:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    result = []
    for item in refs:
        if not isinstance(item, dict):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        rel, expected = item.get("path"), item.get("sha256")
        if (not isinstance(rel, str) or rel.startswith("/") or ".." in Path(rel).parts
                or not isinstance(expected, str) or not SHA.fullmatch(expected)):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        file = root / rel
        # A stale registry is not evidence of a new component or permission
        # to overwrite previously integrated source.
        if file.is_symlink() or not file.is_file():
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:REGISTRY_SHA_DRIFT:" + rel)
        live = hashlib.sha256(file.read_bytes()).hexdigest()
        if live != expected:
            if extended_by_verified_integrations(root, rel, row.get("merge_sha")) is None:
                raise ReuseBlocked("REUTILIZACION_INDETERMINADA:REGISTRY_SHA_DRIFT:" + rel)
            expected = live  # T41: current version, reached only via verified lineage
        result.append({"path": rel, "sha256": expected})
    return result


def _requested_endpoint(item: dict) -> str | None:
    value = item.get("endpoint")
    if value is None:
        return None
    if not isinstance(value, str) or not re.fullmatch(
            r"(?:GET|POST|PUT|PATCH|DELETE|PAGE) /[A-Za-z0-9_/{}/.-]*", value):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    return value


def _project_patterns() -> dict:
    """The same versioned path prefixes consumed by the T1/selector bridge."""
    from pilot.orchestrator.atomize import _rules
    mapping = _rules().get("project_patterns")
    if not isinstance(mapping, dict) or set(mapping) != {"BACKEND", "FRONTEND", "DATA"}:
        raise ReuseBlocked("REUTILIZACION_AREA_NO_DERIVABLE")
    if any(not isinstance(prefix, str) or not prefix for prefix in mapping.values()):
        raise ReuseBlocked("REUTILIZACION_AREA_NO_DERIVABLE")
    return mapping


def _test_root_areas(path: str, areas) -> list:
    """Areas whose project components declare a test root containing path."""
    from pilot.config import project_config
    found = []
    for area in areas:
        try:
            comps = project_config.area_components(area)
        except Exception:
            continue
        for _, comp in comps:
            roots = comp.get("test_roots") or []
            sources = [r.rstrip("/") + "/" for r in comp.get("source_roots") or []
                       if isinstance(r, str) and r]
            # A component's tests belong to the area whose prefix lies in the
            # component's source roots (code), not one in its resources.
            if (any(path.startswith(r.rstrip("/") + "/") for r in roots if isinstance(r, str) and r)
                    and any(str(areas[area]).startswith(src) or src.startswith(str(areas[area]))
                            for src in sources)):
                found.append(area)
                break
    return found


def _path_area(path: str, mapping: dict) -> str:
    matched = [area for area, prefix in mapping.items()
               if isinstance(path, str) and path.startswith(prefix)]
    if not matched and isinstance(path, str):
        # Tests of an area live under its components' declared test roots,
        # outside the source prefix; they still belong to that area.
        matched = _test_root_areas(path, mapping)
    if len(matched) != 1:
        raise ReuseBlocked("REUTILIZACION_AREA_NO_DERIVABLE:" + str(path))
    return matched[0]


def _scope_area(obligation: dict) -> str | None:
    from pilot.orchestrator.declared_dependencies import _req_area
    return _req_area(obligation)


def _restrict_area(row: dict, requirement: dict, patterns: dict) -> dict:
    """Cross-area evidence is a dependency, NEVER implementation ownership."""
    area = _scope_area(requirement)
    if area is None:
        # Legacy pre-A9 callers have no typed area. Do not infer one from a
        # filename, but preserve their existing directly tested semantics.
        return row
    if area not in patterns:
        raise ReuseBlocked("REUTILIZACION_AREA_NO_DERIVABLE")
    ref = ({ "path": row["path"], "sha256": row["sha256"]}
           if isinstance(row.get("path"), str) and row.get("sha256") else None)
    sources = [*row.get("reuse_context", []), *([ref] if ref else [])]
    found = {}
    for item in sources:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        found[item["path"]] = {"path": item["path"], "sha256": item.get("sha256")}
    local, foreign = [], []
    for item in (found[k] for k in sorted(found)):
        component_area = _path_area(item["path"], patterns)
        if component_area == area:
            local.append(item)
        else:
            foreign.append({**item, "role": "DEPENDENCIA",
                            "component_area": component_area})
    # Always show the source's other area, even when an area-local extension
    # exists. These are read-only dependencies, not satisfied requirements.
    if foreign:
        reason = "REUSE_AREA_DISTINTA:" + ",".join(sorted({
            item["component_area"] for item in foreign}))
        row["reason"] = reason
        row["evidence"] = {**row["evidence"], "reason": reason}
    if not local and row["decision"] in ("REUSE_AS_IS", "EXTEND"):
        row.update(decision="BUILD_NEW", path=None, sha256=None,
                   write_paths=[], reuse_context=foreign)
        return row
    if local:
        paths = {x["path"] for x in local}
        if row["decision"] == "EXTEND":
            writable = sorted(set(row.get("write_paths", [])) & paths)
            if not writable:
                # A foreign-only writable component cannot count as EXTEND.
                row.update(decision="BUILD_NEW", path=None, sha256=None,
                           write_paths=[], reuse_context=local + foreign)
                return row
            row["write_paths"] = writable
            row["reuse_context"] = [
                x for x in local if x["path"] not in writable] + foreign
        else:
            row["reuse_context"] = local + foreign
        owner = next((x for x in local if x["path"] == row.get("path")), local[0])
        row["path"], row["sha256"] = owner["path"], owner["sha256"]
    return row


# CHG-0788 (B): a CONFIRMED DEFECT of a prior audit, not closed in the
# owner-approved closures registry, reopens its rule. Read only from git
# objects at a fixed cutoff commit, so a later replay sees the same inputs.
FINDING_POLICY_VERSION = "T7_OPEN_FINDING_REUSE_V1"
FINDING_CLOSURES = "pilot/registry/finding_closures.json"
CLOSURES_VERSION = "T7_FINDING_CLOSURES_V1"
# CHG-0888: V2 adds the owner's ACCEPTED_RISK rows. Every V1 row (closure by
# correction) stays valid as is, in a V1 or a V2 registry.
CLOSURES_VERSIONS = (CLOSURES_VERSION, "T7_FINDING_CLOSURES_V2", "T7_FINDING_CLOSURES_V3",
                     "T7_FINDING_CLOSURES_V4")
# CHG-1243: V4 adds the owner's RECORDED_IN rows: what a finding still lacks is
# recorded in a finding of a later audit, so it is not handed to a lot twice. It
# never says "corrected". It closes the old finding only while `recorded_in` is a
# CONFIRMED DEFECT of a later request, of the same rule and area, at the cutoff,
# and no audit after that request still measures the old one as open; otherwise
# the old finding stays open. The later finding follows its own life.
RECORDED_IN = "RECORDED_IN"
RECORDED_IN_KEYS = {"finding", "rule_code", "resolution", "recorded_in", "justification",
                    "approved_by", "approved_on"}
AUDITED_REQUEST = re.compile(r"req-([1-9][0-9]*):")
# CHG-0917: V3 adds the owner's FICHA_BRECHA rows: a finding whose correction
# needs a behavior the ficha does not define is closed while that part of the
# ficha (fixture + ficha path) is still a gap at the request's cutoff; once the
# ficha defines it, the finding counts again (an examinable obligation).
FICHA_BRECHA = "FICHA_BRECHA"
FICHA_BRECHA_KEYS = {"finding", "rule_code", "resolution", "fixture", "ficha_path",
                     "justification", "approved_by", "approved_on"}
FICHA_FIXTURE = re.compile(r"analysis/fixtures/sbx_[a-z0-9_]{1,64}\Z")
FICHA_PATH = re.compile(r"ficha:[A-Za-z0-9_./-]{1,200}\Z")
FICHA_FINDING = "F-FICHA-"
CLOSURE_KEYS = {"finding", "rule_code", "correction_ref", "verification",
                "approved_by", "approved_on"}
ACCEPTED_RISK = "ACCEPTED_RISK"
ACCEPTED_RISK_KEYS = {"finding", "rule_code", "resolution", "justification", "reopen_if",
                      "review_by", "approved_by", "approved_on"}
ACCEPTED_RISK_TEXT_MAX = 400
# Short plain text: no line breaks, links or mail addresses (never real data).
_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f]|://|www[.]|[^\s@]+@[^\s@]+")
FINDING_ID = re.compile(r"[a-z][a-z0-9_-]{0,63}:F-[A-Z0-9][A-Z0-9_-]{0,127}\Z")
FINDING_RULE = re.compile(r"RULE:([A-Z0-9][A-Z0-9_-]{0,127})\Z")
RULE_MENTION = re.compile(r"RULE:([A-Z0-9][A-Z0-9_-]{0,127})")
FINDING_AREAS = ("BACKEND", "FRONTEND", "DATA")


def _git_text(root: Path, *argv: str) -> str | None:
    """UTF-8 stdout of a git read, or None (never the locale's encoding)."""
    import subprocess
    done = subprocess.run(["git", "-C", str(root), *argv], capture_output=True)
    if done.returncode != 0:
        return None
    try:
        return done.stdout.decode("utf-8")
    except UnicodeError:
        return ""


def _iso_date(value) -> bool:
    import datetime
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _closure_text(value) -> bool:
    return (isinstance(value, str) and value == value.strip() and 0 < len(value)
            <= ACCEPTED_RISK_TEXT_MAX and not _UNSAFE_TEXT.search(value))


def _corrected_row(row: dict) -> bool:
    verification = row.get("verification")
    return (set(row) == CLOSURE_KEYS
            and isinstance(row["correction_ref"], str)
            and re.fullmatch(r"PR #[1-9][0-9]*|CHG-[0-9]{4}", row["correction_ref"]) is not None
            and isinstance(verification, dict) and set(verification) == {"kind", "ref"}
            and verification["kind"] in ("AUDIT", "EXAM")
            and isinstance(verification["ref"], str) and bool(verification["ref"]))


def _accepted_risk_row(row: dict) -> bool:
    return (set(row) == ACCEPTED_RISK_KEYS and row["resolution"] == ACCEPTED_RISK
            and _closure_text(row["justification"]) and _closure_text(row["reopen_if"])
            and _iso_date(row["review_by"]) and _iso_date(row["approved_on"])
            and row["approved_on"] < row["review_by"])


def _ficha_brecha_row(row: dict) -> bool:
    return (set(row) == FICHA_BRECHA_KEYS and row["resolution"] == FICHA_BRECHA
            and isinstance(row["fixture"], str) and FICHA_FIXTURE.fullmatch(row["fixture"]) is not None
            and isinstance(row["ficha_path"], str) and FICHA_PATH.fullmatch(row["ficha_path"]) is not None
            and _closure_text(row["justification"]))


def _recorded_in_row(row: dict) -> bool:
    """CHG-1243: only towards a later request, so rows can never form a cycle."""
    if (set(row) != RECORDED_IN_KEYS or row["resolution"] != RECORDED_IN
            or not isinstance(row["recorded_in"], str)
            or not FINDING_ID.fullmatch(row["recorded_in"])
            or not _closure_text(row["justification"])):
        return False
    old, new = AUDITED_REQUEST.match(row["finding"]), AUDITED_REQUEST.match(row["recorded_in"])
    return bool(old and new and int(old.group(1)) < int(new.group(1)))


def _ficha_gap_open(root: Path, sha: str, fixture: str, path: str) -> bool:
    """CHG-0917: True while ``path`` (or a part above it) is a gap of the
    fixture's ficha at ``sha``. An unreadable fixture invalidates the registry."""
    from analysis.host import ficha_readiness as fr
    screen = _git_text(root, "show", sha + ":" + fixture + "/screen_contract.json")
    direct = _git_text(root, "show", sha + ":" + fixture + "/direct_rules.json")
    if not screen or not direct:
        raise ReuseBlocked("CIERRES_HALLAZGOS_INVALIDO")
    try:
        contract, rules, general = fr.from_fixture_texts(screen, direct)
        gaps = fr.gaps(contract, rules, error_rule_codes=general)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ReuseBlocked("CIERRES_HALLAZGOS_INVALIDO") from exc
    return any(path == g["path"] or path.startswith(g["path"] + "/") for g in gaps)


def _closures_at(root: Path, commit: str) -> dict:
    """{finding: row} of the owner's closures at `commit`: a V1 row closes by
    correction; a V2 ACCEPTED_RISK row (CHG-0888) closes until its review_by."""
    shown = _git_text(root, "show", commit + ":" + FINDING_CLOSURES)
    if shown is None:
        listed = _git(root, "ls-tree", "--name-only", commit, "--", FINDING_CLOSURES)
        if listed.returncode == 0 and not listed.stdout.strip():
            return {}  # registry not yet published at that commit
        raise ReuseBlocked("CIERRES_HALLAZGOS_INVALIDO")
    try:
        data = json.loads(shown)
    except ValueError as exc:
        raise ReuseBlocked("CIERRES_HALLAZGOS_INVALIDO") from exc
    rows = data.get("closures") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or set(data) != {"schema_version", "closures"}
            or data["schema_version"] not in CLOSURES_VERSIONS or not isinstance(rows, list)):
        raise ReuseBlocked("CIERRES_HALLAZGOS_INVALIDO")
    accepts_risk = data["schema_version"] != CLOSURES_VERSION
    accepts_ficha = data["schema_version"] in ("T7_FINDING_CLOSURES_V3", "T7_FINDING_CLOSURES_V4")
    accepts_recorded = data["schema_version"] == "T7_FINDING_CLOSURES_V4"
    closed = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("finding"), str)
                or not FINDING_ID.fullmatch(row["finding"])
                or not isinstance(row.get("rule_code"), str) or not row["rule_code"]
                or row.get("approved_by") != "owner" or not _iso_date(row.get("approved_on"))
                or not (_corrected_row(row) or (accepts_risk and _accepted_risk_row(row))
                        or (accepts_ficha and _ficha_brecha_row(row))
                        or (accepts_recorded and _recorded_in_row(row)))
                or row["finding"] in closed):
            raise ReuseBlocked("CIERRES_HALLAZGOS_INVALIDO")
        closed[row["finding"]] = row
    return closed


def _cutoff_date(root: Path, sha: str) -> str:
    """UTC date (YYYY-MM-DD) of the cutoff commit: an accepted risk expires by
    the request's cutoff, never by the wall clock, so a replay agrees."""
    import datetime
    stamp = (_git_text(root, "show", "-s", "--format=%ct", sha) or "").strip()
    if not stamp.isdigit():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_CORTE_NO_DISPONIBLE")
    return datetime.datetime.fromtimestamp(int(stamp), datetime.timezone.utc).date().isoformat()


def _data_finding_files(path: str) -> tuple[str, str] | None:
    """CHG-0873: (rollback, its integrated migration) when a DATA finding's
    file is a rollback U<n> of the configured rollback folder; None otherwise.
    Both folders come from the project's configuration (the DATA component's
    migrations_root and the DATA_ROLLBACK route), never from one request."""
    from pilot.orchestrator import atomize, schema_index
    try:
        migrations = atomize._migrations_root().rstrip("/")
        rollbacks = atomize._rollback_root().rstrip("/")
    except (ValueError, KeyError, TypeError):
        return None
    folder, _, name = path.rpartition("/")
    match = schema_index.ROLLBACK.fullmatch(name)
    if folder != rollbacks or match is None:
        return None
    return path, migrations + "/V" + name[1:]


def _data_finding_problem(path: str, tree: set) -> str | None:
    """CHG-0873: a DATA finding reopens its rule only on a rollback whose
    migration is integrated: the lot rewrites that U<n> and nothing else.
    An integrated migration V<n> is immutable (Flyway validates its
    checksum): a finding on it stops with its own code until the owner
    decides how to correct forward. Any other DATA file stops as before."""
    from pilot.orchestrator import atomize, schema_index
    pair = _data_finding_files(path)
    if pair is not None:
        return None if pair[1] in tree else "REUTILIZACION_HALLAZGO_DATA_SIN_LOTE"
    try:
        migrations = atomize._migrations_root().rstrip("/")
    except (ValueError, KeyError, TypeError):
        return "REUTILIZACION_HALLAZGO_DATA_SIN_LOTE"
    folder, _, name = path.rpartition("/")
    if folder == migrations and schema_index.MIGRATION.fullmatch(name):
        return "REUTILIZACION_HALLAZGO_DATA_MIGRACION_INMUTABLE"
    return "REUTILIZACION_HALLAZGO_DATA_SIN_LOTE"


def _finding_area(path, patterns: dict, tree: set) -> tuple[str | None, str | None]:
    """(area, problem) of a finding's location.file at the cutoff commit."""
    if (not isinstance(path, str) or not path or path.startswith("/")
            or "\\" in path or ".." in Path(path).parts):
        return None, "REUTILIZACION_HALLAZGO_SIN_LOTE_POSIBLE"
    if path not in tree:
        return None, "HALLAZGO_ARCHIVO_INEXISTENTE"
    try:
        area = _path_area(path, patterns)
    except ReuseBlocked:
        return None, "REUTILIZACION_HALLAZGO_SIN_LOTE_POSIBLE"
    if area == "DATA":
        return area, _data_finding_problem(path, tree)
    if area not in FINDING_AREAS:
        return area, "REUTILIZACION_HALLAZGO_SIN_LOTE_POSIBLE"
    return area, None


# CHG-0890: a known rollback debt (pilot/orchestrator/data_rollback_debt.json,
# schema V2 with rule_codes) counts as an open DATA finding on its U<n> while
# the file still has the recorded bytes. It then follows the CHG-0873 path of
# a finding on an integrated rollback. A V1 registry gives no finding (as before).
ROLLBACK_DEBT = "pilot/orchestrator/data_rollback_debt.json"
ROLLBACK_DEBT_VERSIONS = ("LF_DATA_ROLLBACK_DEBT_V1", "LF_DATA_ROLLBACK_DEBT_V2")
ROLLBACK_DEBT_KEYS = {"path", "sha256", "code", "source", "plan", "rule_codes"}
ROLLBACK_DEBT_POLICY_KEYS = ("finding", "path", "code", "source", "plan", "rule_codes")
RULE_CODE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,127}\Z")


def rollback_debt_finding(path: str, code: str) -> str:
    """Stable synthetic finding id of a debt entry (fits FINDING_ID)."""
    stem = Path(path).stem.upper()
    return "rollback-debt:F-" + re.sub(r"[^A-Z0-9_-]", "_", stem) + "-" + code


def _rollback_debts_at(root: Path, sha: str) -> list[dict]:
    """Current debt entries at `sha`: [{finding, path, code, source, plan,
    rule_codes, blob}]. Raises DEUDA_ROLLBACK_INVALIDA on a malformed V2 file."""
    import subprocess
    shown = _git_text(root, "show", sha + ":" + ROLLBACK_DEBT)
    if shown is None:
        listed = _git(root, "ls-tree", "--name-only", sha, "--", ROLLBACK_DEBT)
        if listed.returncode == 0 and not listed.stdout.strip():
            return []
        raise ReuseBlocked("DEUDA_ROLLBACK_INVALIDA")
    try:
        data = json.loads(shown)
    except ValueError as exc:
        raise ReuseBlocked("DEUDA_ROLLBACK_INVALIDA") from exc
    version = data.get("schema_version") if isinstance(data, dict) else None
    if version not in ROLLBACK_DEBT_VERSIONS or not isinstance(data.get("entries"), list):
        raise ReuseBlocked("DEUDA_ROLLBACK_INVALIDA")
    if version == ROLLBACK_DEBT_VERSIONS[0]:
        return []   # legacy registry: known debt only for the CI cycle
    blob = _git(root, "rev-parse", sha + ":" + ROLLBACK_DEBT).stdout.strip()
    out, seen = [], set()
    for entry in data["entries"]:
        rules = entry.get("rule_codes") if isinstance(entry, dict) else None
        if (not isinstance(entry, dict) or set(entry) != ROLLBACK_DEBT_KEYS
                or not isinstance(entry["path"], str) or _data_finding_files(entry["path"]) is None
                or not isinstance(entry["sha256"], str) or not SHA.fullmatch(entry["sha256"])
                or not isinstance(entry["code"], str)
                or not re.fullmatch(r"DATA_FLYWAY_[A-Z0-9_]{1,100}", entry["code"])
                or not isinstance(entry["source"], str) or not isinstance(entry["plan"], str)
                or not isinstance(rules, list) or not rules
                or any(not isinstance(r, str) or not RULE_CODE.fullmatch(r) for r in rules)
                or len(set(rules)) != len(rules) or entry["path"] in seen):
            raise ReuseBlocked("DEUDA_ROLLBACK_INVALIDA")
        seen.add(entry["path"])
        done = subprocess.run(["git", "-C", str(root), "show", sha + ":" + entry["path"]],
                              capture_output=True)
        if done.returncode != 0 or hashlib.sha256(done.stdout).hexdigest() != entry["sha256"]:
            continue   # corrected or gone: the CI cycle reports it, no finding
        out.append({"finding": rollback_debt_finding(entry["path"], entry["code"]),
                    "path": entry["path"], "code": entry["code"], "source": entry["source"],
                    "plan": entry["plan"], "rule_codes": sorted(rules), "blob": blob})
    return out


def collect_findings(root: Path, commit: str, slug: str, *, product_at: tuple[Path, str] | None = None) -> dict:
    """Every audit finding visible at `commit`, read from git objects only.

    CHG-1329: the audits are the route's, but the files of a request whose
    product lives in another repository are that product's: `product_at` is
    (its clone, its commit), and a finding's file is looked up there.

    Nothing here stops T7: problems are attached to each finding or report and
    `finding_policy` raises only for rules of the current request.
    """
    resolved = _git(root, "rev-parse", "--verify", "--quiet", str(commit) + "^{commit}")
    if resolved.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", resolved.stdout.strip()):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_CORTE_NO_DISPONIBLE")
    sha = resolved.stdout.strip()
    listed = _git_text(root, "-c", "core.quotePath=false", "ls-tree", "-r", "--name-only", sha)
    if not listed:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_CORTE_NO_DISPONIBLE")
    tree = set(listed.splitlines())
    runs = storage()["requests_root"].rstrip("/")
    report_path = re.compile(re.escape(runs) + r"/([a-z][a-z0-9_-]{0,63})/audit/report[.]json\Z")
    patterns = _project_patterns()
    closed = _closures_at(root, sha)
    cutoff_date = (_cutoff_date(root, sha) if any(
        c.get("resolution") == ACCEPTED_RISK for c in closed.values()) else None)
    verified = _verified_closures_at(root, sha, tree, slug)   # CHG-1125
    product = _destination_at(root, sha, tree, runs, slug)    # CHG-1148
    files = tree if product_at is None else _product_files(product, *product_at)   # CHG-1329
    defects, informed, invalid, closures_applied, accepted = [], [], [], [], []
    verified_applied = []
    ficha_gaps = []   # CHG-0917: FICHA_BRECHA closures, with whether the gap is still there
    confirmed, moved = {}, []   # CHG-1243: every CONFIRMED DEFECT; RECORDED_IN candidates
    reviews, reviewed_again = _ux_reviews_at(root, sha, tree, slug, runs, product)   # CHG-1247
    for path in sorted(tree):
        match = report_path.fullmatch(path) or (visual_defects.PATH.fullmatch(path) if path in reviews else None)
        if not match or match.group(1) == slug:
            continue
        request = match.group(1)
        if _destination_at(root, sha, tree, runs, request) != product:
            continue   # CHG-1148: an audit of another product's code
        blob = _git(root, "rev-parse", sha + ":" + path).stdout.strip()
        shown = _git_text(root, "show", sha + ":" + path) or ""
        rows = None
        try:
            data = json.loads(shown)
            rows = data.get("findings") if isinstance(data, dict) else None
        except ValueError:
            rows = None
        mentioned = sorted(set(RULE_MENTION.findall(shown)))
        if not isinstance(rows, list) or any(
                not isinstance(f, dict) or not isinstance(f.get("id"), str)
                or not isinstance(f.get("status"), str) or not isinstance(f.get("kind"), str)
                or not isinstance(f.get("code", ""), str)
                or not isinstance(f.get("location", {}), dict) for f in rows):
            invalid.append({"report": path, "blob": blob, "rule_codes": mentioned})
            continue
        for f in rows:
            rule = FINDING_RULE.fullmatch(f.get("code", ""))
            if f["status"] != "CONFIRMED" or rule is None:
                continue
            finding = request + ":" + f["id"]
            if not FINDING_ID.fullmatch(finding):
                invalid.append({"report": path, "blob": blob, "rule_codes": [rule.group(1)]})
                continue
            row = {"finding": finding, "rule_code": rule.group(1), "report": path, "blob": blob}
            closure = closed.get(finding)
            if f["kind"] == "DEFECT":
                area, _ = _finding_area(f.get("location", {}).get("file"), patterns, files)
                confirmed.setdefault(finding, []).append((rule.group(1), area))
            if closure is not None and closure.get("resolution") == RECORDED_IN:
                if closure["rule_code"] == rule.group(1) and f["kind"] == "DEFECT":
                    moved.append({**row, "recorded_in": closure["recorded_in"],
                                  "file": f.get("location", {}).get("file")})
                    continue   # resolved below, once every report is read
                closure = None
            if (closure is not None and closure["rule_code"] == rule.group(1)
                    and closure.get("resolution") == FICHA_BRECHA):
                still = _ficha_gap_open(root, sha, closure["fixture"], closure["ficha_path"])
                ficha_gaps.append({**row, "ficha_path": closure["ficha_path"],
                                   "status": "BRECHA_VIGENTE" if still else "DEFINIDA"})
                if still:
                    closures_applied.append(row)
                    continue
                closure = None   # the ficha defines it now: the finding counts again
            if closure is not None and closure["rule_code"] == rule.group(1):
                if closure.get("resolution") != ACCEPTED_RISK:
                    closures_applied.append(row)
                    continue
                # CHG-0888: an accepted risk closes the finding until its
                # review_by (inclusive) at the cutoff date; then it is open again.
                current = cutoff_date <= closure["review_by"]
                accepted.append({**row, **{k: closure[k] for k in (
                    "justification", "reopen_if", "review_by", "approved_on")},
                    "status": "VIGENTE" if current else "VENCIDO"})
                if current:
                    continue
            # CHG-1125: with no owner closure, the newest later audit that
            # verified this finding as corrected closes it (SIGUE_ABIERTO: open).
            verdict = verified.get(finding) if closure is None else None
            if (verdict is not None and verdict["rule_code"] == rule.group(1)
                    and verdict["verdict"] == fv.CORRECTED):
                closures_applied.append(row)
                verified_applied.append({**row, "verified_by": verdict["verified_by"]})
                continue
            if f["kind"] != "DEFECT":
                informed.append({**row, "kind": f["kind"]})
                continue
            area, problem = _finding_area(f.get("location", {}).get("file"), patterns, files)
            defects.append({**row, "file": f.get("location", {}).get("file"),
                            "area": area, "problem": problem})
    recorded = []   # CHG-1243
    for m in moved:
        area, problem = _finding_area(m["file"], patterns, files)
        row = {k: m[k] for k in ("finding", "rule_code", "report", "blob")}
        status = ("VIGENTE" if area is not None and (m["rule_code"], area)
                  in confirmed.get(m["recorded_in"], []) else "SIN_DESTINO")
        # An audit after the later finding that still measures the old one as open wins
        # over the row: otherwise correcting only the later one would hide what is left.
        verdict = verified.get(m["finding"])
        if (verdict is not None and verdict["rule_code"] == m["rule_code"]
                and verdict["verdict"] == fv.STILL_OPEN
                and fv.request_number(verdict["verified_by"])
                > fv.request_number(m["recorded_in"].split(":", 1)[0])):
            status = "SIGUE_ABIERTO"
        recorded.append({**row, "recorded_in": m["recorded_in"], "status": status})
        if status == "VIGENTE":
            closures_applied.append(row)
        else:
            defects.append({**row, "file": m["file"], "area": area, "problem": problem})
    # CHG-1148: the debt file lists migrations of this repository.
    debts = _rollback_debts_at(root, sha) if product is None else []
    for debt in debts:
        area, problem = _finding_area(debt["path"], patterns, tree)
        for rule in debt["rule_codes"]:
            defects.append({"finding": debt["finding"], "rule_code": rule,
                            "report": ROLLBACK_DEBT, "blob": debt["blob"],
                            "file": debt["path"], "area": area, "problem": problem})
    closures_applied += reviewed_again
    return {"cutoff_commit": sha, "defects": defects, "informed": informed,
            "invalid_reports": invalid, "closed": closures_applied,
            "accepted_risks": accepted, "rollback_debts": debts, "ficha_gaps": ficha_gaps,
            "verified_closures": verified_applied, "recorded_in": recorded,
            **({} if product_at is None else {"product": {"destination": product, "commit": product_at[1]}})}


def _product_files(product: str | None, clone: Path, commit: str) -> set:
    """CHG-1329: the paths of the product at `commit`."""
    from pilot.orchestrator import composite_source
    if product is None:
        raise ReuseBlocked("REGISTRO_DESTINO_INCOHERENTE")
    try:
        return set(composite_source.product_entries(Path(clone), commit))
    except composite_source.CompositeError as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_CORTE_NO_DISPONIBLE") from exc


def _product_valid(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"destination", "commit"}
            and isinstance(value["destination"], str)
            and re.fullmatch(r"[0-9a-f]{40}", str(value["commit"])) is not None)


def policy_product(policy) -> dict | None:
    """CHG-1329: the product and commit a stored policy was decided on; None
    for this repository's and for one that no finding of the product touched."""
    value = policy.get("product") if isinstance(policy, dict) else None
    if value is None:
        return None
    if not _product_valid(value):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_DRIFT")
    return value


# CHG-1330: the product and commit T7 analysed a request of another repository
# on. Whoever checks the plan repeats it there, not on today's product.
PRODUCT_BASE_KEY = "product_base"


def product_base(receipt) -> dict | None:
    """Of a receipt's content; None for a request of this repository."""
    value = receipt.get(PRODUCT_BASE_KEY) if isinstance(receipt, dict) else None
    if value is None:
        return None
    if not _product_valid(value):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:PRODUCTO_BASE")
    pin = policy_product(receipt.get("finding_policy"))
    if pin is not None and pin != value:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:PRODUCTO_BASE")
    return dict(value)


def stored_product_base(root: Path, slug: str):
    """(present, value) of an existing receipt."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        return True, product_base(json.loads(output.read_text("utf-8")))
    except (OSError, ValueError) as exc:
        if isinstance(exc, ReuseBlocked):
            raise
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc


def recollect_findings(root: Path, policy: dict, slug: str, *, fetch=None) -> dict:
    """collect_findings again, outside T7, for a stored policy. One decided on
    another repository's code is read at the commit it recorded, which must be
    on that product's main, under the product's configuration (no token)."""
    pin = policy_product(policy)
    if pin is None:
        return collect_findings(root, policy["cutoff_commit"], slug)
    import tempfile
    from pilot.orchestrator import composite_lot, composite_source
    remote = composite_lot.remote_destination(root, slug)
    if remote is None or remote[0] != pin["destination"]:
        raise ReuseBlocked("REGISTRO_DESTINO_INCOHERENTE")
    with tempfile.TemporaryDirectory(prefix="lf-policy-product-") as tmp:
        try:
            clone = (fetch or composite_lot.fetch_main)(remote[1]["repo"], Path(tmp) / "product.git")
        except composite_source.CompositeError as exc:
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_CORTE_NO_DISPONIBLE") from exc
        composite_lot.on_main(clone, pin["commit"], "refs/heads/main", "COMPOSITE_PRODUCT_NOT_ON_MAIN")
        with composite_lot.active(remote[1]["project"]):
            return collect_findings(root, policy["cutoff_commit"], slug, product_at=(clone, pin["commit"]))


def _destination_at(root: Path, sha: str, tree: set, runs: str, request: str) -> str | None:
    """CHG-1148: the product of `request` at `sha`; None: this repository."""
    path = f"{runs}/{request}/destination.json"
    if path not in tree:
        return None
    try:
        value = json.loads(_git_text(root, "show", sha + ":" + path) or "")
        name = value["destination"]
    except (ValueError, KeyError, TypeError):
        name = None
    if not isinstance(name, str) or not name:
        raise ReuseBlocked("REGISTRO_DESTINO_INCOHERENTE")
    return name


def _ux_reviews_at(root: Path, sha: str, tree: set, slug: str, runs: str, product: str | None) -> tuple[set, list[dict]]:
    """CHG-1247: (records of the UX review in force at `sha`, the DEFECTs of
    the earlier ones). The newest review of a screen measured every criterion
    again, so the findings of an earlier one count as closed: what is still
    wrong is a finding of the newest. CHG-1148: only reviews of `product`, so
    the review of one product never closes what was measured on another."""
    def load(path):
        try:
            return json.loads(_git_text(root, "show", sha + ":" + path) or "")
        except ValueError:
            return None
    paths = [p for p in sorted(tree) if (m := visual_defects.PATH.fullmatch(p))
             and p != visual_defects.record_path(slug)
             and _destination_at(root, sha, tree, runs, m.group(1)) == product]
    current, earlier = visual_defects.current(paths, load)
    closed = []
    for path in earlier:
        rows, request = load(path).get("findings"), visual_defects.PATH.fullmatch(path).group(1)
        for f in rows if isinstance(rows, list) else []:
            rule = FINDING_RULE.fullmatch(str(f.get("code"))) if isinstance(f, dict) else None
            if rule and f.get("kind") == "DEFECT" and visual_defects.is_visual(f"{request}:{f.get('id')}"):
                closed.append({"finding": f"{request}:{f['id']}", "rule_code": rule.group(1)})
    return set(current), closed


def _verified_closures_at(root: Path, sha: str, tree: set, slug: str) -> dict:
    """CHG-1125: {finding: newest verification} from the audits at `sha`.

    A file that does not pass `finding_verifications.check` against its own
    report and reuse receipt at the same commit closes nothing."""
    runs = storage()["requests_root"].rstrip("/")
    name = re.compile(re.escape(runs) + r"/([a-z][a-z0-9_-]{0,63})/audit/"
                      + re.escape(fv.FILE) + r"\Z")
    rows = []

    def load(rel):
        if rel not in tree:
            return None
        try:
            return json.loads(_git_text(root, "show", sha + ":" + rel) or "")
        except ValueError:
            return None
    for path in sorted(tree):
        match = name.fullmatch(path)
        if not match or match.group(1) == slug:
            continue
        request = match.group(1)
        good, _ = fv.check(load(path), request, load(f"{runs}/{request}/audit/report.json"),
                           load(f"{runs}/{request}/reuse_assessment.json"))
        rows += good
    return fv.latest(rows)


def finding_areas(source) -> list[dict] | None:
    """A9 input: area of every usable open DEFECT (from collect_findings or a
    stored policy). A9 itself keeps only the rules of the request."""
    if source is None:
        return None
    rows = source["defects"] if "defects" in source else source["open_defects"]
    pairs = {(d["rule_code"], d["area"]) for d in rows if d.get("problem") is None}
    return [{"rule_code": rule, "area": area} for rule, area in sorted(pairs)]


def finding_policy(collected: dict, rule_codes) -> tuple[dict, list[str]]:
    """Policy for the current request's rules; stops only for those rules.

    Returns (policy, notes); notes are informative lines for the log.
    """
    rules = set(rule_codes)
    notes = []
    for report in collected["invalid_reports"]:
        hit = sorted(rules & set(report["rule_codes"]))
        if hit:
            raise ReuseBlocked("HALLAZGOS_INFORME_INVALIDO:" + report["report"])
        notes.append("HALLAZGOS_INFORME_INVALIDO_FUERA_DEL_PEDIDO:" + report["report"])
    reports = {}
    open_defects = []
    for d in collected["defects"]:
        if d["rule_code"] not in rules:
            notes.append("HALLAZGO_FUERA_DEL_PEDIDO:" + d["finding"] + ":" + d["rule_code"]
                         + (":" + d["problem"] if d["problem"] else ""))
            continue
        if d["problem"]:
            raise ReuseBlocked(d["problem"] + ":" + d["finding"])
        reports[d["report"]] = d["blob"]
        open_defects.append({k: d[k] for k in ("finding", "rule_code", "file", "area")})
    informed = []
    for d in collected["informed"]:
        if d["rule_code"] in rules:
            reports[d["report"]] = d["blob"]
            informed.append({k: d[k] for k in ("finding", "rule_code", "kind")})
            # CHG-0917: a FICHA_BRECHA finding (F-FICHA-, GOVERNANCE_GAP) names
            # a decision the ficha lacks: owner / Analysis, never Programming.
            notes.append(("HALLAZGO_FICHA_BRECHA_NO_REABRE:" + d["finding"])
                         if d["finding"].split(":", 1)[1].startswith(FICHA_FINDING)
                         else "HALLAZGO_INFORMADO_NO_REABRE:" + d["finding"] + ":" + d["kind"])
        else:
            notes.append("HALLAZGO_FUERA_DEL_PEDIDO:" + d["finding"] + ":" + d["rule_code"])
    closed = sorted({d["finding"] for d in collected["closed"] if d["rule_code"] in rules})
    for d in collected.get("verified_closures", []):   # CHG-1125: notes only
        if d["rule_code"] in rules:
            notes.append("HALLAZGO_CERRADO_POR_AUDITORIA:" + d["finding"] + ":" + d["verified_by"])
    for d in sorted(collected.get("ficha_gaps", []), key=lambda x: x["finding"]):
        if d["rule_code"] in rules:   # notes only: the policy itself is the one of before
            notes.append(("HALLAZGO_FICHA_BRECHA_NO_REABRE:" if d["status"] == "BRECHA_VIGENTE"
                          else "HALLAZGO_FICHA_DEFINIDA_REABRE:") + d["finding"] + ":" + d["ficha_path"])
    for d in sorted(collected.get("recorded_in", []), key=lambda x: x["finding"]):
        if d["rule_code"] in rules:   # CHG-1243: notes only
            notes.append({"VIGENTE": "HALLAZGO_RECOGIDO_EN:",
                          "SIN_DESTINO": "HALLAZGO_RECOGIDO_SIN_DESTINO_REABRE:",
                          "SIGUE_ABIERTO": "HALLAZGO_RECOGIDO_SIGUE_ABIERTO_REABRE:"}[d["status"]]
                         + d["finding"] + ":" + d["recorded_in"])
    key = lambda x: (x["finding"], x["rule_code"], x.get("file", ""))
    policy = {"version": FINDING_POLICY_VERSION, "cutoff_commit": collected["cutoff_commit"],
              "reports": dict(sorted(reports.items())), "closed": closed,
              "open_defects": sorted(open_defects, key=key),
              "informed": sorted(informed, key=key)}
    # CHG-1329: where the files of these findings were looked up. Only with a
    # finding of the request: without one the product's files decide nothing.
    if collected.get("product") and (reports or closed):
        policy["product"] = dict(collected["product"])
    # CHG-0888: constancia for the auditor, only when a request rule has an
    # accepted risk; a policy without one is byte for byte the one of before.
    accepted = sorted(({k: d[k] for k in ACCEPTED_RISK_POLICY_KEYS}
                       for d in collected.get("accepted_risks", []) if d["rule_code"] in rules),
                      key=key)
    if accepted:
        policy["accepted_risks"] = accepted
    # CHG-0890: the lot's context carries the debt as its finding, only when a
    # request rule has one (a policy without debt is the one of before).
    debts = [{k: d[k] for k in ROLLBACK_DEBT_POLICY_KEYS}
             for d in collected.get("rollback_debts", []) if rules & set(d["rule_codes"])]
    if debts:
        policy["rollback_debts"] = sorted(debts, key=lambda x: x["finding"])
    return policy, notes


ACCEPTED_RISK_POLICY_KEYS = ("finding", "rule_code", "status", "review_by", "reopen_if",
                             "justification", "approved_on")


def accepted_risk_notes(collected: dict | None, rule_codes) -> list[str]:
    """Typed lines for the log about the request rules' accepted risks. Printed
    before finding_policy, so an expired one is reported even when its
    reopened finding then stops T7."""
    rules = set(rule_codes)
    return [("HALLAZGO_RIESGO_ACEPTADO_VIGENTE:" if d["status"] == "VIGENTE"
             else "HALLAZGO_RIESGO_ACEPTADO_VENCIDO:") + d["finding"] + ":" + d["review_by"]
            for d in sorted((collected or {}).get("accepted_risks", []),
                            key=lambda x: x["finding"])
            if d["rule_code"] in rules]


# CHG-1328: a correction may need more files than the one the finding points at.
# The auditor names them (correction.targets); a lot may write one only if the
# registry already attributes it to the same rule and it is of the row's own
# area. Anything else stays closed and is only reported (CHG-1241). Recorded in
# the receipt of a new request with inherited audit defects; a receipt without
# it is replayed as is.
CORRECTION_SCOPE_POLICY = {"version": "SBX_CORRECTION_SCOPE_V1"}
CORRECTION_SCOPE_KEY = "correction_scope"
CORRECTION_SCOPE_AREAS = frozenset({"BACKEND", "FRONTEND"})  # DATA: CHG-0873 only
# Row evidence whose own-area context is the registry's files of this very rule
# (never a declared dependency, another screen's service or a code marker).
_REGISTRY_RULE_EVIDENCE = frozenset({"registered_rule", "registered_rule_content_changed"})


def correction_scope_valid(value) -> bool:
    return isinstance(value, dict) and value == CORRECTION_SCOPE_POLICY


def correction_scope_input(root: Path, finding_policy: dict | None, policy: dict) -> dict:
    """What assess() needs: the policy and the proposed files, read from the
    audit reports of ``root`` (a git checkout) that the finding policy pins."""
    return {"policy": policy, "files": inherited_defects.correction_files(root, finding_policy)}


def stored_correction_scope(root: Path, slug: str):
    """(present, policy) of an existing receipt: older receipts have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get(CORRECTION_SCOPE_KEY) if isinstance(data, dict) else None
    if stored is None:
        return True, None
    if not correction_scope_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:ALCANCE_CORRECCION")
    return True, dict(stored)


def _correction_files(row: dict, area: str, local: list, findings: list, proposed: dict | None) -> set[str]:
    """CHG-1328: proposed files the registry attributes to this row's rule and area."""
    if (not proposed or area not in CORRECTION_SCOPE_AREAS
            or row["evidence"].get("kind") not in _REGISTRY_RULE_EVIDENCE):
        return set()
    named = {path for d in findings for path in proposed.get(d["finding"], [])}
    # Only what the bridge classifies as this area's code: a project test belongs
    # to the area too, but as a lot path it stops T7 (LOTE_PATH_UNCLASSIFIED).
    code = _project_patterns()[area]
    return {x["path"] for x in local if x["path"] in named and x["path"].startswith(code)}


def _apply_open_findings(row: dict, obligation: dict, policy: dict, root: Path | None,
                         proposed: dict | None = None) -> dict:
    """B: an open DEFECT in this row's own area reopens it as EXTEND of the
    finding's file. CHG-0873: DATA too, when the finding's file is an
    integrated rollback U<n> (_data_finding_problem); its migration V<n> stays
    read-only context. A DATA row with findings only in other areas is
    annotated and stays read-only."""
    area = _scope_area(obligation)
    rule = obligation.get("source_requirement_id")
    mine = [d for d in policy["open_defects"] if d["rule_code"] == rule]
    if not mine or area is None:
        return row
    local_findings = [d for d in mine if d["area"] == area]
    if not local_findings:
        if area == "DATA":
            row["reason"] = "HALLAZGO_ABIERTO_DATA_SOLO_LECTURA"
            row["evidence"] = {**row["evidence"],
                               "open_findings": sorted({d["finding"] for d in mine})}
        return row
    if root is None:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    files = sorted({d["file"] for d in local_findings})
    context = row.get("reuse_context", [])
    # Like a registered EXTEND, the row keeps no same-area reuse context: a
    # same-area file another row of the lot extends cannot be protected by an
    # EXTEND row (generate_chain). Other-area dependencies stay read-only.
    foreign = [x for x in context if isinstance(x, dict) and x.get("role") == "DEPENDENCIA"]
    local = [x for x in context if x not in foreign]
    opened = sorted(_correction_files(row, area, local, local_findings, proposed)
                    - set(files) - set(row.get("write_paths", [])))
    for rel in files + opened:
        file = root / rel
        if file.is_symlink() or not file.is_file():
            raise ReuseBlocked("HALLAZGO_ARCHIVO_INEXISTENTE:" + rel)
    writable = sorted(set(row.get("write_paths", [])) | set(files) | set(opened))
    owner = row["path"] if row.get("path") in writable else files[0]
    if area == "DATA":
        # CHG-0873: the integrated migration of each reopened rollback is
        # read-only context (Flyway validates its checksum; never rewritten).
        for rel in files:
            pair = _data_finding_files(rel)
            migration = root / pair[1] if pair else None
            if migration is None or migration.is_symlink() or not migration.is_file():
                raise ReuseBlocked("REUTILIZACION_HALLAZGO_DATA_SIN_LOTE:" + rel)
            foreign = foreign + [{"path": pair[1],
                                  "sha256": hashlib.sha256(migration.read_bytes()).hexdigest()}]
    evidence = {"kind": "open_audit_finding", "decision_before": row["decision"],
                "findings": sorted({d["finding"] for d in local_findings}),
                "reused_evidence": row["evidence"]}
    if local:
        evidence["previous_reuse_context"] = local
    if opened:
        evidence["correction_files"] = opened
    row.update(
        decision="EXTEND", path=owner,
        sha256=hashlib.sha256((root / owner).read_bytes()).hexdigest(),
        write_paths=writable, reuse_context=foreign, evidence=evidence)
    return row


def _release_finding_files(rows: list[dict], obligations: list[dict]) -> list[dict]:
    """A file a finding makes writable in an area is no longer read-only
    context for another EXTEND or BUILD_NEW row of that area: the lot writes
    it (generate_chain rejects a non-reuse row whose context is writable).
    REUSE_AS_IS rows keep it: generate_chain protects their behavior."""
    writable = {}
    for row, obligation in zip(rows, obligations, strict=True):
        if row.get("evidence", {}).get("kind") == "open_audit_finding":
            writable.setdefault(_scope_area(obligation), set()).update(row["write_paths"])
    for row, obligation in zip(rows, obligations, strict=True):
        files = writable.get(_scope_area(obligation), set())
        if (not files or row["decision"] == "REUSE_AS_IS"
                or row.get("evidence", {}).get("kind") == "open_audit_finding"):
            continue
        released = [x for x in row.get("reuse_context", [])
                    if isinstance(x, dict) and x.get("role") != "DEPENDENCIA"
                    and x.get("path") in files]
        if released:
            row["reuse_context"] = [x for x in row["reuse_context"] if x not in released]
            row["evidence"] = {**row["evidence"], "context_writable_by_finding": released}
    return rows


# CHG-0795: a DATA requirement whose functional module already has an
# integrated Flyway migration extends that schema with a NEW migration
# (EXTEND, existing migrations read-only), never a BUILD_NEW that recreates
# it. Only for receipts that carry the schema index version; a receipt
# without it (every request planned before) keeps its original decisions.
from pilot.orchestrator.schema_index import VERSION as SCHEMA_INDEX_VERSION


def _apply_schema_index(row: dict, obligation: dict, root: Path) -> dict:
    if row["decision"] != "BUILD_NEW" or _scope_area(obligation) != "DATA":
        return row
    from pilot.orchestrator import atomize, schema_index
    try:
        module = atomize._slug(obligation.get("scope_id"), atomize._rules())
        migrations_root = atomize._migrations_root()
    except (ValueError, KeyError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:ESQUEMA_MODULO") from exc
    files = schema_index.module_files(root, migrations_root, module)
    migrations = [f for f in files if schema_index.MIGRATION.fullmatch(Path(f["path"]).name)]
    if not migrations:
        return row
    found = set()
    for item in migrations:
        found.update(schema_index.objects((root / item["path"]).read_text("utf-8")))
    foreign = [x for x in row.get("reuse_context", [])
               if isinstance(x, dict) and x.get("role") == "DEPENDENCIA"]
    row.update(decision="EXTEND", path=migrations[-1]["path"], sha256=migrations[-1]["sha256"],
               write_paths=[], reuse_context=files + foreign,
               evidence={"kind": "schema_module", "key": module,
                         "migrations": [x["path"] for x in migrations],
                         "objects": sorted(found)})
    return row


RULE_CONTENT_POLICY = {"version": "SBX_RULE_CONTENT_V1"}


def _rule_content_valid(value) -> bool:
    return isinstance(value, dict) and value == RULE_CONTENT_POLICY


def _content_change(rule_content: dict, entry: dict, rule: str, root, area=None) -> dict | None:
    """CHG-0978: None when the rule's current fingerprint equals the one it
    had when ``entry`` implemented it; else the two fingerprints (registered
    None: it could not be obtained, which counts as changed)."""
    from pilot.orchestrator import rule_fingerprint
    current = rule_content["current"].get(rule_fingerprint.scope(area), {}).get(rule)
    registered = rule_fingerprint.registered(rule_content.get("git_root", root), entry, rule)
    if current is not None and registered == current:
        return None
    return {"registered": registered, "current": current}


def stored_rule_content(root: Path, slug: str):
    """(present, policy) of an existing receipt: legacy receipts have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get("rule_content") if isinstance(data, dict) else None
    if stored is None:
        return True, None
    if not _rule_content_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:CONTENIDO_REGLA")
    return True, dict(stored)


def stored_rule_equivalence(root: Path, slug: str):
    """CHG-1020: (present, policy) of an existing receipt; receipts written
    without the ENFORCED mode have none and are replayed without it."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get("rule_equivalence") if isinstance(data, dict) else None
    if stored is None:
        return True, None
    from pilot.orchestrator import content_equivalence
    if not content_equivalence.policy_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:EQUIVALENCIA_POLITICA")
    return True, dict(stored)


def _schema_index_valid(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"version", "base_commit"}
            and value["version"] == SCHEMA_INDEX_VERSION
            and isinstance(value["base_commit"], str)
            and re.fullmatch(r"[0-9a-f]{40}", value["base_commit"]) is not None)


def stored_schema_index(root: Path, slug: str):
    """(present, schema_index) of an existing receipt: legacy receipts have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get("schema_index") if isinstance(data, dict) else None
    if stored is None:
        return True, None
    if not _schema_index_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:ESQUEMA_VERSION")
    return True, dict(stored)


TECHNICAL_PROFILE_PIN_KEYS = {"schema_version", "path", "sha256", "profile", "version"}


def _technical_profile_valid(pin) -> bool:
    return (isinstance(pin, dict) and set(pin) == TECHNICAL_PROFILE_PIN_KEYS
            and pin["schema_version"] == "SBX_TECHNICAL_PROFILE_PIN_V1"
            and isinstance(pin["path"], str) and pin["path"].startswith("analysis/profile/")
            and isinstance(pin["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", pin["sha256"]) is not None
            # v1 pins an integer version; v1.1 (CHG-0968) its label "1.1".
            and isinstance(pin["profile"], str)
            and (isinstance(pin["version"], int) or (isinstance(pin["version"], str)
                                                     and re.fullmatch(r"[0-9]+(\.[0-9]+)*", pin["version"])
                                                     is not None)))


def stored_technical_profile(root: Path, slug: str):
    """(present, pin) of an existing receipt: legacy receipts have no pin (D15)."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get("technical_profile") if isinstance(data, dict) else None
    if stored is None:
        return True, None
    if not _technical_profile_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:PERFIL_TECNICO")
    return True, dict(stored)


def pending_data_registry(root: Path, registry: dict) -> list[str]:
    """CHG-0795 (informative only): integrated migrations that no registry
    entry covers yet (req-619: T7 ran before CP3.6 registered req-391's V1)."""
    from pilot.orchestrator import atomize, schema_index
    covered = {f.get("path") for e in registry.get("entries", []) if isinstance(e, dict)
               for f in e.get("files", []) if isinstance(f, dict)}
    return [rel for _, _, rel in schema_index.migration_files(root, atomize._migrations_root())
            if rel not in covered]


# CHG-1111 (owner decision 21/12/2026, PG-03 C4 "reutilización vinculante"):
# a service a ficha rule declares (method + route, found the way the ficha
# checklist and CHG-0975 find it) that main already serves for ANOTHER screen
# is never built again. Three independent sources must agree, never a name:
# the versioned OpenAPI contract that serves the operation, the controller
# mapping of the code index, and the ATTESTED registry entries (BACKEND that
# implemented it, CONTRATO that declared it) whose files hold those two. The
# BACKEND obligation of the rule is then reused as is, read-only, with that
# evidence; if the ficha declares the operation otherwise than that contract
# (CHG-0975 comparison: statuses, codes, bodies, request) T7 stops. A new
# request records the policy in its receipt; a stored receipt without it
# (every request planned before) is replayed exactly as it was (rule 8).
FOREIGN_SERVICE_POLICY = {"version": "SBX_FOREIGN_SERVICE_V1"}
FOREIGN_SERVICE_EVIDENCE = "implemented_service_other_screen"
_SCREEN_OF = re.compile(r"(?:REQ-)?(SBX-[A-Z0-9-]+?)-R-[A-Z0-9-]+\Z")


def _foreign_service_valid(value) -> bool:
    return isinstance(value, dict) and value == FOREIGN_SERVICE_POLICY


def stored_foreign_service(root: Path, slug: str):
    """(present, policy) of an existing receipt: older receipts have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get("foreign_service") if isinstance(data, dict) else None
    if stored is None:
        return True, None
    if not _foreign_service_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:SERVICIO_POLITICA")
    return True, dict(stored)


# CHG-1112 (owner decision 21/12/2026, audit of req-1520,
# F-LOTS-LAYOUT-RULES-NOT-REEXAMINED): a rule reused as is (REUSE_AS_IS) stays
# covered by its fingerprint only while nothing rewrites the files that hold
# it (its reuse_context). A lot of the rule's own area that writes one of those
# files examines the rule again (lots.json: reexamined_requirement_ids). Only a
# new request's receipt carries the policy; older receipts replay as they were.
REEXAMINE_POLICY = {"version": "SBX_REEXAMINE_REWRITTEN_V1"}
REEXAMINE_KEY = "reexamine_rewritten"
_REEXAMINE_SKIP_AREAS = frozenset({"INFRA", "CONTRATO"})


def reexamine_valid(value) -> bool:
    return isinstance(value, dict) and value == REEXAMINE_POLICY


def stored_reexamine(root: Path, slug: str):
    """(present, policy) of an existing receipt: older receipts have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    stored = data.get(REEXAMINE_KEY) if isinstance(data, dict) else None
    if stored is None:
        return True, None
    if not reexamine_valid(stored):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:REEXAMEN_POLITICA")
    return True, dict(stored)


def stored_inherited(root: Path, slug: str):
    """CHG-1238: (present, policy) of an existing receipt: older ones have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        return True, inherited_defects.of_receipt(json.loads(output.read_text("utf-8")))
    except inherited_defects.InheritedDefectsInvalid as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:DEFECTOS_HEREDADOS_POLITICA") from exc
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc


def rewritten_reuse(reuse: dict | None, lots: list, package: dict) -> dict[str, list[dict]]:
    """CHG-1112: {lot_id: [{"requirement_id", "paths"}]} of the rules reused as
    is whose files that lot rewrites. Empty when the receipt has no policy.

    A rule counts when its receipt row is REUSE_AS_IS (any evidence: same
    fingerprint, proven equivalence or another screen's service) and one of
    its reuse_context files is in the write_paths of an implementing lot (no
    lot_kind, not INFRA/CONTRATO) of the requirement's own area. A rule that
    lot already carries is not listed twice."""
    if not isinstance(reuse, dict) or not reexamine_valid(reuse.get(REEXAMINE_KEY)):
        return {}
    from pilot.orchestrator.declared_dependencies import _req_area
    areas = {row["requirement_id"]: _req_area(row) for row in package.get("requirements") or []
             if isinstance(row, dict) and isinstance(row.get("requirement_id"), str)}
    out: dict[str, list[dict]] = {}
    for lot in lots or []:
        if (not isinstance(lot, dict) or lot.get("lot_kind")
                or lot.get("area") in _REEXAMINE_SKIP_AREAS):
            continue
        writes = {p for p in lot.get("write_paths") or [] if isinstance(p, str)}
        carried = set(lot.get("requirement_ids") or [])
        rows = []
        for row in reuse.get("obligations") or []:
            if not isinstance(row, dict) or row.get("decision") != "REUSE_AS_IS":
                continue
            rid = row.get("requirement_id")
            if not isinstance(rid, str) or rid in carried or areas.get(rid) != lot.get("area"):
                continue
            paths = sorted({ref.get("path") for ref in row.get("reuse_context") or []
                            if isinstance(ref, dict) and ref.get("path") in writes})
            if paths:
                rows.append({"requirement_id": rid, "paths": paths})
        if rows:
            out[str(lot.get("id"))] = sorted(rows, key=lambda r: r["requirement_id"])
    return out


def _screen_of(code) -> str | None:
    match = _SCREEN_OF.fullmatch(code) if isinstance(code, str) else None
    return match.group(1) if match else None


def declared_services(package: dict) -> dict:
    """{rule_code: [operation, ...]} of the services each rule's config
    declares (ficha_request_readiness._services, as CHG-0975 reads them)."""
    from analysis.host import ficha_request_readiness as readiness
    from pilot.orchestrator.contract_ficha import _norm
    out = {}
    for rule in package.get("applicable_rules") or []:
        if not isinstance(rule, dict) or not isinstance(rule.get("rule_code"), str):
            continue
        ops = set()
        for _, node in readiness._services(rule.get("valor_config")):
            op = readiness._op(node) if node else None
            if op is not None:
                ops.add(_norm(op))
        if ops:
            out.setdefault(rule["rule_code"], set()).update(ops)
    return {rule: sorted(ops) for rule, ops in sorted(out.items())}


def foreign_service_input(root: Path, package: dict, policy: dict) -> dict:
    """What assess needs: the policy, the declared services, the ficha's API
    projection (CHG-0975) and the versioned contracts parsed from the tree."""
    import yaml
    from pilot.orchestrator import contract_ficha
    if not _foreign_service_valid(policy):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:SERVICIO_POLITICA")
    specs = {}
    for path in sorted((Path(root) / "contracts").glob("*.openapi.yaml")):
        rel = path.relative_to(root).as_posix()
        try:
            value = None if path.is_symlink() else yaml.safe_load(path.read_text("utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ReuseBlocked("REUTILIZACION_SERVICIO_INDETERMINADA:CONTRATO:" + rel) from exc
        if not isinstance(value, dict) or not isinstance(value.get("paths"), dict):
            raise ReuseBlocked("REUTILIZACION_SERVICIO_INDETERMINADA:CONTRATO:" + rel)
        specs[rel] = value
    return {"policy": dict(policy), "services": declared_services(package),
            "declared": contract_ficha.declared(package), "specs": specs}


def _contract_owners(spec: dict, op: str) -> set:
    method, route = op.split(" ", 1)
    node = ((spec.get("paths") or {}).get(route) or {}).get(method.lower())
    ids = node.get("x-requirement-ids") if isinstance(node, dict) else None
    return {_screen_of(x) for x in ids} if isinstance(ids, list) and ids else {None}


def _foreign_service_row(rid: str, rule: str, index_obj: dict, registry: dict,
                         root: Path, foreign: dict) -> dict | None:
    """The REUSE_AS_IS row of a BACKEND obligation whose rule declares only
    services another screen implements; None when the rule declares none of
    them (the decision is then the usual one); a typed stop otherwise."""
    from pilot.orchestrator import contract_ficha
    screen = _screen_of(rule)
    ops = foreign["services"].get(rule) or []
    if screen is None or not ops:
        return None
    entries = [e for e in registry.get("entries", []) if isinstance(e, dict)]
    found = {}
    for op in ops:
        providers = [e for e in entries if op in (e.get("endpoints") or [])
                     and e.get("area") == "BACKEND" and e.get("status") == "ATTESTED"]
        declarers = [e for e in entries if op in (e.get("endpoints") or [])
                     and e.get("area") == "CONTRATO" and e.get("status") == "ATTESTED"]
        code = [x for x in index_obj["entries"] if x["kind"] == "endpoint" and x["key"] == op]
        served = [p for p, spec in foreign["specs"].items()
                  if op in contract_ficha.contract_operations(spec)]
        owners = ({_screen_of(c) for e in providers for c in (e.get("rule_codes") or [])}
                  | {o for p in served for o in _contract_owners(foreign["specs"][p], op)})
        if not (providers or declarers or code or served) or screen in owners:
            continue  # a new service, or one of this very screen: usual decision
        found[op] = (providers, declarers, code, served, owners)
    if not found:
        return None
    if len(found) != len(ops):
        raise ReuseBlocked("REUTILIZACION_SERVICIO_PARCIAL:" + rule + ":"
                           + ",".join(sorted(found)))
    controllers, contracts, registered, screens = {}, {}, [], set()
    for op, (providers, declarers, code, served, owners) in sorted(found.items()):
        def stop(what):
            raise ReuseBlocked("REUTILIZACION_SERVICIO_INDETERMINADA:" + op + ":" + what)
        if None in owners or not owners:
            stop("PANTALLA")
        if len({x["path"] for x in code}) != 1:
            stop("CONTROLADOR")
        if len(served) != 1:
            stop("CONTRATO")
        controller, contract = code[0]["path"], served[0]
        implemented = [e for e in providers
                       if controller in {f.get("path") for f in e.get("files") or []
                                         if isinstance(f, dict)}]
        declared_by = [e for e in declarers
                       if contract in {f.get("path") for f in e.get("files") or []
                                       if isinstance(f, dict)}]
        if not implemented:
            stop("REGISTRO")
        if not declared_by:
            stop("REGISTRO_CONTRATO")
        # The latest entry of each kind, verified at its current version
        # (T41 lineage when the file changed since): stale evidence stops.
        provider = next(x for x in _verified_context(root, implemented[-1])
                        if x["path"] == controller)
        declarer = next(x for x in _verified_context(root, declared_by[-1])
                        if x["path"] == contract)
        if provider["sha256"] != code[0]["sha256"]:
            stop("CONTROLADOR")
        want = (foreign["declared"].get("operations") or {}).get(op)
        if want is None:
            stop("FICHA")
        diffs = contract_ficha.compare({contract: foreign["specs"][contract]},
                                       {"operations": {op: want}, "errors": []})
        if diffs:
            raise ReuseBlocked("REUTILIZACION_SERVICIO_INCOMPATIBLE:" + op + ":" + contract + ":"
                               + ",".join(sorted({d["code"] for d in diffs})))
        controllers[provider["path"]] = provider
        contracts[declarer["path"]] = declarer
        registered += [{"request": e.get("request"), "area": e.get("area"),
                        "merge_sha": e.get("merge_sha")}
                       for e in (implemented[-1], declared_by[-1])]
        screens |= owners
    owner = controllers[sorted(controllers)[0]]
    return {"requirement_id": rid, "decision": "REUSE_AS_IS",
            "path": owner["path"], "sha256": owner["sha256"], "write_paths": [],
            "evidence": {"kind": FOREIGN_SERVICE_EVIDENCE, "key": rule,
                         "operations": sorted(found), "provider_screens": sorted(screens),
                         "contracts": [contracts[p] for p in sorted(contracts)],
                         "registry": sorted({(r["request"], r["area"], r["merge_sha"]): r
                                             for r in registered}.values(),
                                            key=lambda r: (r["area"], r["merge_sha"]))},
            "reuse_context": [controllers[p] for p in sorted(controllers)],
            "reused_endpoints": sorted(found)}


def assess(index_obj: dict, obligations: list[dict], *,
           current_paths: list[str] | None = None,
           registry: dict | None = None, root: Path | None = None,
           declared_dependencies: list[dict] | None = None,
           finding_policy: dict | None = None,
           schema_index: dict | None = None,
           rule_content: dict | None = None,
           foreign_service: dict | None = None,
           correction_scope: dict | None = None) -> dict:
    if (index_obj.get("schema_version") != "T7_CODE_INDEX_V1"
            or not isinstance(obligations, list)):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if foreign_service is not None and (not _foreign_service_valid(foreign_service.get("policy"))
                                        or registry is None or root is None):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:SERVICIO_POLITICA")
    if correction_scope is not None and (not correction_scope_valid(correction_scope.get("policy"))
                                         or not isinstance(correction_scope.get("files"), dict)
                                         or finding_policy is None or registry is None):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:ALCANCE_CORRECCION")
    if rule_content is not None and (not _rule_content_valid(rule_content.get("policy"))
                                     or not isinstance(rule_content.get("current"), dict)
                                     or set(rule_content["current"]) != {"*", "DATA"}
                                     or registry is None):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:CONTENIDO_REGLA")
    if schema_index is not None and (not _schema_index_valid(schema_index) or root is None):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:ESQUEMA_VERSION")
    if registry is not None and (registry.get("schema_version") !=
                                 "T7_IMPLEMENTED_REGISTRY_V1" or root is None):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    from pilot.orchestrator.declared_dependencies import select, resolve
    declared = select(declared_dependencies, obligations) if declared_dependencies is not None else {}
    rows = []
    for obligation in obligations:
        rid, rule = obligation.get("requirement_id"), obligation.get("source_requirement_id")
        if not isinstance(rid, str) or not isinstance(rule, str):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        endpoint = _requested_endpoint(obligation)
        if rid in declared:
            if registry is None or root is None:
                raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
            from pilot.orchestrator.declared_dependencies import DependencyBlocked
            try:
                dep = declared[rid]
                current, protected = resolve(index_obj, registry, root, dep)
            except DependencyBlocked as exc:
                raise ReuseBlocked(str(exc)) from exc
            decision = "EXTEND" if dep["adds_rule"] else "REUSE_AS_IS"
            rows.append({"requirement_id": rid, "decision": decision,
                         "path": current["path"], "sha256": current["sha256"],
                         "write_paths": [current["path"]] if dep["adds_rule"] else [],
                         "evidence": {"kind": "declared_screen_dependency",
                                      "key": dep["key"],
                                      "source": "inventory.json#dependencies"},
                         "reuse_context": protected if dep["adds_rule"] else [current],
                         "reused_endpoints": [dep["key"]] if dep["kind"] == "endpoint" else []})
            continue
        if foreign_service is not None and _scope_area(obligation) == "BACKEND":
            # CHG-1111: after a declared dependency (the ficha's own word),
            # before the registry: a service of another screen is reused.
            row = _foreign_service_row(rid, rule, index_obj, registry, root, foreign_service)
            if row is not None:
                rows.append(row)
                continue
        if registry is not None:
            exact, related = _registry_matches(registry, rule, endpoint)
            replaced = []
            if len(exact) > 1:
                # CHG-0875: the entry of this obligation's own area; CHG-0883:
                # of the same area, the latest EXTEND of the rule supersedes
                # the entries it corrected. No match, or several: ambiguous.
                own, replaced = _current_entries(
                    _own_area_entries(exact, obligation, rule), rule)
                if len(own) != 1:
                    raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
                exact = own
            if len(exact) > 1 or len(related) > 1 or exact and related:
                raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
            if exact or related:
                source = (exact or related)[0]
                context = _verified_context(root, source)
                # CHG-0883: a correcting EXTEND writes only the files it fixed;
                # the rest of the rule's implementation stays in the entries it
                # superseded (read at their current, verified version).
                for older in replaced:
                    seen = {x["path"] for x in context}
                    context += [x for x in _verified_context(root, older)
                                if x["path"] not in seen]
                if source.get("status") not in ("ATTESTED", "NO_DERIVABLE"):
                    raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
                # Partial historical metadata can prove an *exact rule* only;
                # absent contract endpoints never attest an endpoint match.
                if source.get("status") == "NO_DERIVABLE" and not exact:
                    raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
                decision = "REUSE_AS_IS" if exact else "EXTEND"
                changed = (_content_change(rule_content, source, rule, root, _scope_area(obligation))
                           if exact and rule_content is not None else None)
                if changed is not None:
                    # CHG-0978: the rule's content changed since it was
                    # implemented: it is programmed again (EXTEND of its own
                    # files; a DATA rule becomes a new migration through the
                    # schema index) and examined, never reused as is.
                    data = _scope_area(obligation) == "DATA"
                    rows.append({"requirement_id": rid,
                                 "decision": "BUILD_NEW" if data else "EXTEND",
                                 "path": None if data else context[0]["path"],
                                 "sha256": None if data else context[0]["sha256"],
                                 "write_paths": [] if data else [x["path"] for x in context],
                                 "evidence": {"kind": "registered_rule_content_changed",
                                              "key": rule, "merge_sha": source["merge_sha"],
                                              **changed},
                                 # every file of the implementation is local evidence,
                                 # so _restrict_area keeps all of its own area writable
                                 "reuse_context": context,
                                 "reused_endpoints": sorted(source.get("endpoints", []))})
                    continue
                rows.append({"requirement_id": rid, "decision": decision,
                             "path": context[0]["path"], "sha256": context[0]["sha256"],
                             "write_paths": ([x["path"] for x in context]
                                             if decision == "EXTEND" else []),
                             "evidence": {"kind": "registered_rule" if exact
                                          else "registered_endpoint_new_rule",
                                          "key": rule if exact else endpoint,
                                          "merge_sha": source["merge_sha"]},
                             "reuse_context": ([] if decision == "EXTEND" else context),
                             "reused_endpoints": sorted(source.get("endpoints", []))})
                continue
        # The code index is a second independently checked source. Exact rule
        # markers are enough to reuse, but common names alone never are.
        matches = [_unique(index_obj["entries"], "implemented_rule", code)
                   for code in sorted({rid, rule})]
        matches = [x for x in matches if x is not None]
        if len({x["path"] for x in matches}) > 1:
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        if matches and rule_content is not None:
            # CHG-0978: a code marker proves the rule was implemented, not
            # which content: with no registered fingerprint it counts as
            # changed and the marked file is programmed again.
            matched = matches[0]
            rows.append({"requirement_id": rid, "decision": "EXTEND",
                         "path": matched["path"], "sha256": matched["sha256"],
                         "write_paths": [matched["path"]],
                         "evidence": {"kind": "exact_rule_reference_content_unknown",
                                      "key": matched["key"], "registered": None,
                                      "current": rule_content["current"]["*"].get(rule)},
                         "reuse_context": []})
            continue
        if matches:
            matched = matches[0]
            if root is not None:
                _verified_context(root, {"files": [{"path": matched["path"],
                                                    "sha256": matched["sha256"]}]})
            rows.append({"requirement_id": rid, "decision": "REUSE_AS_IS",
                         "path": matched["path"], "sha256": matched["sha256"],
                         "write_paths": [],
                         "evidence": {"kind": "exact_rule_reference",
                                      "key": matched["key"]},
                         "reuse_context": [{"path": matched["path"],
                                            "sha256": matched["sha256"]}]})
            continue
        if endpoint:
            candidates = [x for x in index_obj["entries"]
                          if x["kind"] == "endpoint" and x["key"] == endpoint]
            if candidates:
                # Without a rule-to-endpoint contract, this is a partial
                # match, not proof of an existing compatible implementation.
                raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
        if registry is None:
            # Legacy direct callers must not silently fabricate BUILD_NEW.
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:" + rid)
        rows.append({"requirement_id": rid, "decision": "BUILD_NEW",
                     "path": None, "sha256": None, "write_paths": [],
                     "evidence": {"kind": "sin coincidencias",
                                  "index_entries_checked": len(index_obj["entries"]),
                                  "registry_entries_checked": len(registry["entries"])},
                     "reuse_context": []})
    patterns = _project_patterns()
    rows = [_restrict_area(row, obligation, patterns)
            for row, obligation in zip(rows, obligations, strict=True)]
    extra = {}
    if schema_index is not None:
        # After the area restriction and before the open-finding policy
        # (CHG-0788 then sees the same row kinds it always did for DATA).
        rows = [_apply_schema_index(row, obligation, root)
                for row, obligation in zip(rows, obligations, strict=True)]
        extra = {"schema_index": {"version": schema_index["version"],
                                  "base_commit": schema_index["base_commit"]}}
    if rule_content is not None:
        extra["rule_content"] = dict(rule_content["policy"])
    if foreign_service is not None:
        extra["foreign_service"] = dict(foreign_service["policy"])
    if finding_policy is None:
        return {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": rows, **extra}
    if finding_policy.get("version") != FINDING_POLICY_VERSION:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_VERSION")
    if correction_scope is not None:
        extra[CORRECTION_SCOPE_KEY] = dict(correction_scope["policy"])
    proposed = correction_scope["files"] if correction_scope is not None else None
    rows = [_apply_open_findings(row, obligation, finding_policy, root, proposed)
            for row, obligation in zip(rows, obligations, strict=True)]
    rows = _release_finding_files(rows, obligations)
    return {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": rows,
            "finding_policy": finding_policy, **extra}



def stored_finding_policy(root: Path, slug: str):
    """(present, policy) of an existing receipt: legacy receipts have none."""
    output = storage_path("requests_root", root=root) / slug / "reuse_assessment.json"
    if output.is_symlink():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        return False, None
    try:
        data = json.loads(output.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    policy = data.get("finding_policy") if isinstance(data, dict) else None
    if policy is not None and (not isinstance(policy, dict)
                               or not isinstance(policy.get("cutoff_commit"), str)):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:POLITICA_HALLAZGOS_DRIFT")
    return True, policy


def write_assessment(root: Path, slug: str, package: dict, *,
                     declared_dependencies: list[dict] | None = None,
                     finding_policy: dict | None = None,
                     schema_index: dict | None = None,
                     technical_profile: dict | None = None,
                     rule_content: dict | None = None,
                     rule_equivalence: dict | None = None,
                     equivalence_sink: list | None = None,
                     foreign_service: dict | None = None,
                     reexamine: dict | None = None,
                     inherited: dict | None = None,
                     correction_scope: dict | None = None,
                     product: dict | None = None) -> dict:
    folder = storage_path("requests_root", root=root) / slug
    if folder.is_symlink() or not folder.is_dir():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    registry_path = root / "pilot/registry/implemented.json"
    if registry_path.is_symlink() or not registry_path.is_file():
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:REGISTRY_NOT_PUBLISHED")
    try:
        registry = json.loads(registry_path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
    content = None
    if rule_content is not None:
        # CHG-0978: the receipt records the policy; the fingerprints are a
        # pure function of this package and of the registry (or git).
        from pilot.orchestrator import rule_fingerprint
        content = {"policy": rule_content, "current": rule_fingerprint.current(package)}
    report = assess(index(root), package.get("requirements", []),
                    registry=registry, root=root,
                    declared_dependencies=declared_dependencies,
                    finding_policy=finding_policy,
                    **({"schema_index": schema_index} if schema_index is not None else {}),
                    **({"rule_content": content} if content is not None else {}),
                    # CHG-1111: only a new request (or a receipt that recorded it).
                    **({"foreign_service": foreign_service_input(root, package, foreign_service)}
                       if foreign_service is not None else {}),
                    # CHG-1328: only a new request (or a receipt that recorded it).
                    **({"correction_scope": correction_scope_input(root, finding_policy, correction_scope)}
                       if correction_scope is not None else {}))
    output = folder / "reuse_assessment.json"
    if rule_equivalence is not None:
        # CHG-1020: a new receipt proves now (database) that main meets a
        # rule's new content; a stored one replays its own verdict (git only).
        from pilot.orchestrator import content_equivalence
        if not content_equivalence.policy_valid(rule_equivalence):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:EQUIVALENCIA_POLITICA")
        stored = None
        if output.exists() and not output.is_symlink():
            try:
                stored = json.loads(output.read_text("utf-8"))
            except (OSError, ValueError) as exc:
                raise ReuseBlocked("REUTILIZACION_INDETERMINADA") from exc
        report, proof = content_equivalence.enforce(report, package, registry, root,
                                                    rule_equivalence, stored)
        if equivalence_sink is not None:
            equivalence_sink.append(proof)
    if technical_profile is not None:
        # D15 (point 1): the technical profile a new request was analysed
        # with. A receipt without it (legacy) is replayed without it.
        if not _technical_profile_valid(technical_profile):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:PERFIL_TECNICO")
        report = {**report, "technical_profile": dict(technical_profile)}
    if reexamine is not None:
        # CHG-1112: only a new request (or a receipt that recorded it).
        if not reexamine_valid(reexamine):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:REEXAMEN_POLITICA")
        report = {**report, REEXAMINE_KEY: dict(reexamine)}
    if inherited is not None:
        # CHG-1238: only a new request that inherited audit defects.
        if not inherited_defects.policy_valid(inherited):
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:DEFECTOS_HEREDADOS_POLITICA")
        report = {**report, inherited_defects.KEY: dict(inherited)}
    if product is not None:
        # CHG-1330: only a request whose product lives in another repository.
        report = {**report, PRODUCT_BASE_KEY: dict(product)}
        product_base(report)
    output = folder / "reuse_assessment.json"
    raw = (json.dumps(report, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode()
    if output.is_symlink() or (output.exists() and output.read_bytes() != raw):
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA")
    if not output.exists():
        output.write_bytes(raw)
    return report
