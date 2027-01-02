#!/usr/bin/env python3
"""T7 verified implementation ledger: reconstructed from Train ancestry only.

The trusted CP3.6 consumer is the only writer of implemented.json. Historical
backfill uses the same routine; never infer missing lot, rule or contract data.
No external model, manual mapping, or private oracle.
"""
from __future__ import annotations
# Resolve the trusted repository package when executed as a script.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, storage

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

from pilot.worker_v08.github_network_retry import transport_read
from pilot.orchestrator.registry_citation import supersedes

# CHG-1208 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SHA40 = re.compile(r"[a-f0-9]{40}\Z")
MERGE = route_identity.MERGE_SUBJECT
BRANCH = re.compile(r"lf/native-integration/([a-z][a-z0-9_-]{0,31})-run-([1-9][0-9]*)\Z")
ROOT = Path(__file__).resolve().parents[2]
REPO = route_identity.ROUTE_REPO


class RegistryBlocked(ValueError):
    pass


class RegistryListBlocked(RegistryBlocked):
    """CHG-0798: the closed-PR listing failed. Carries the listing's real code,
    so it is never relabelled REGISTRY_PR_UNAVAILABLE (a single-PR read)."""


def command(root: Path, *argv: str) -> str:
    result = subprocess.run(argv, cwd=root, capture_output=True, text=True,
                            timeout=120, check=False)
    if result.returncode:
        raise RegistryBlocked("REGISTRY_GIT_UNAVAILABLE")
    return result.stdout.strip()


def git_file(root: Path, commit: str, path: str) -> bytes | None:
    result = subprocess.run(["git", "show", commit + ":" + path], cwd=root,
                            capture_output=True, timeout=45, check=False)
    return result.stdout if result.returncode == 0 else None


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def json_at(root: Path, commit: str, path: str) -> dict | None:
    raw = git_file(root, commit, path)
    if raw is None:
        return None
    try:
        obj = json.loads(raw)
    except (ValueError, UnicodeError):
        return None
    return obj if isinstance(obj, dict) else None


def _plans(root: Path, commit: str) -> list[tuple[str, dict, dict]]:
    """Enumerate pinned lot files at the merge being examined."""
    paths = command(root, "git", "ls-tree", "-r", "--name-only", commit,
                    storage()["requests_root"]).splitlines()
    results = []
    for path in sorted(p for p in paths if p.endswith("/lots.json")):
        slug = path.split("/")[2]
        lots = json_at(root, commit, path)
        package = json_at(root, commit, f"pilot/runs/{slug}/analysis.json")
        if lots and package and isinstance(lots.get("lots"), list):
            results.append((slug, lots, package))
    return results


def _projected_origin(package: dict, rid, ruled: set) -> str | None:
    """CHG-0875: the origin requirement of an A9 area projection
    (REQ-<rule>-<AREA>), from the link the package keeps on the requirement
    row (derived_from_requirement_id, plus its source_requirement_id and
    execution_area), never from the id's text. None when the row is missing,
    repeated or incomplete, or when its origin has no rule evidence."""
    if not isinstance(rid, str) or not isinstance(package.get("requirements"), list):
        return None
    rows = [r for r in package["requirements"]
            if isinstance(r, dict) and r.get("requirement_id") == rid]
    if len(rows) != 1:
        return None
    row = rows[0]
    origin = row.get("derived_from_requirement_id")
    if (not isinstance(origin, str) or not origin or origin == rid or origin not in ruled
            or not isinstance(row.get("execution_area"), str) or not row["execution_area"]
            or not isinstance(row.get("source_requirement_id"), str)
            or not row["source_requirement_id"]):
        return None
    return origin


def _rules(package: dict, ids: list[str]) -> list[str] | None:
    return _rule_binding(package, ids)[0]


def _rule_binding(package: dict, ids: list[str]) -> tuple[list[str] | None, list[str]]:
    """(rule codes of the lot or None, the codes bound only through an A9
    area projection). The second list is empty for a lot of direct rules."""
    selected = [r for r in package.get("applicable_rules", [])
                if isinstance(r, dict) and r.get("requirement_id") in ids]
    codes = {r.get("rule_code") for r in selected}
    if (not isinstance(package.get("applicable_rules"), list)
            or any(not isinstance(v, str) or not v for v in codes)):
        return None, []
    # Don't silently mark an obligation with absent rule evidence as complete.
    missing = set(ids) - {r.get("requirement_id") for r in selected}
    if not missing:
        return sorted(codes), []
    # CHG-0875: an A9 area projection without its own rule row resolves to
    # its origin's rule through the package's link; the projection must name
    # that same rule (source_requirement_id). Anything else stays unbound.
    rules = [r for r in package["applicable_rules"] if isinstance(r, dict)]
    ruled = {r.get("requirement_id") for r in rules}
    direct = set(codes)
    for rid in missing:
        origin = _projected_origin(package, rid, ruled)
        if origin is None:
            return None, []
        row = next(r for r in package["requirements"]
                   if isinstance(r, dict) and r.get("requirement_id") == rid)
        own = {r.get("rule_code") for r in rules if r.get("requirement_id") == origin}
        if own != {row["source_requirement_id"]}:
            return None, []
        codes |= own
    return sorted(codes), sorted(codes - direct)


def _contract_endpoints(root: Path, commit: str, lot: dict) -> list[str] | None:
    """Only contract-declared operations; never reverse-engineer a contract."""
    proposed = [lot.get("contract_context_ref")] + [
        p for p in lot.get("write_paths", []) if isinstance(p, str)
        and p.endswith((".openapi.yaml", ".openapi.yml", ".openapi.json"))]
    refs = sorted(set(p for p in proposed if isinstance(p, str) and p))
    if not refs:
        return None
    endpoints = []
    for path in refs:
        raw = git_file(root, commit, path)
        if raw is None:
            return None
        try:
            if path.endswith(".json"):
                contract = json.loads(raw)
            else:
                import yaml
                contract = yaml.safe_load(raw)
        except (ValueError, UnicodeError, ImportError):
            return None
        if not isinstance(contract, dict) or not isinstance(contract.get("paths"), dict):
            return None
        for route, methods in sorted(contract["paths"].items()):
            if not isinstance(methods, dict):
                return None
            for method in sorted(methods):
                if method.lower() in ("get", "post", "patch", "put", "delete"):
                    endpoints.append(method.upper() + " " + route)
    return sorted(set(endpoints))


def _fingerprints(package: dict, rules: list[str], area) -> dict:
    from pilot.orchestrator import rule_fingerprint
    return rule_fingerprint.fingerprints(package, rules, area)


def _visual_fingerprints(root: Path, merge_sha: str, reg: dict | None, lot: dict) -> dict | None:
    """CHG-1007: a FRONTEND lot whose registered task ran its screen's visual
    suite (CHG-1006) records the content fingerprints of the visual
    requirements, read from the spec beside that suite at the merge. Lots that
    never ran it (every lot so far) record nothing: the reconstruction of the
    historical registry is unchanged."""
    if lot.get("area") != "FRONTEND" or lot.get("lot_kind") == "CHARACTERIZATION":
        return None
    from pilot.ux import visual_ledger
    suite = visual_ledger.gated_suite((reg or {}).get("task_spec"))
    if suite is None:
        return None
    spec = json_at(root, merge_sha, suite.rsplit("/", 1)[0] + "/visual_spec.json")
    return visual_ledger.recorded_fingerprints(spec)


NON_IMPLEMENTING_AREAS = frozenset({"INFRA", "CONTRATO"})
NO_API_AREAS = frozenset({"INFRA", "DATA"})


def _unlinked_screen(lot: dict, endpoints: list[str] | None) -> bool:
    """CHG-1327: a FRONTEND lot its plan links to no contract (a request that
    changes only the screen, CHG-1249). A screen consumes the API and never
    attests an endpoint (declared_dependencies), so there is none to derive:
    not applicable, as in INFRA and DATA. A contract that is named but cannot
    be read stays "not derivable", and so does every BACKEND lot: it serves
    the API."""
    return (endpoints is None and lot.get("area") == "FRONTEND"
            and lot.get("lot_kind") != "CHARACTERIZATION"
            and lot.get("contract_context_ref") is None
            and not any(isinstance(p, str) and p.endswith((".openapi.yaml", ".openapi.yml", ".openapi.json"))
                        for p in lot.get("write_paths") or []))


def record_merge(root: Path, merge_sha: str, pr: dict, *,
                 current_sha: str) -> dict:
    branch = pr.get("head", {}).get("ref", "")
    matched = BRANCH.fullmatch(branch)
    if (not matched or pr.get("merged") is not True
            or pr.get("merge_commit_sha") != merge_sha
            or pr.get("base", {}).get("ref") != "main"):
        raise RegistryBlocked("REGISTRY_MERGE_UNTRUSTED")
    task = matched.group(1)
    parents = command(root, "git", "rev-list", "--parents", "-n", "1", merge_sha).split()
    if len(parents) != 3:
        raise RegistryBlocked("REGISTRY_NOT_TRAIN_MERGE")
    changed = set(command(root, "git", "diff", "--name-only", parents[1], merge_sha).splitlines())
    entries = []
    # CP3.6 supports historical legacy plans and T7 request-local plans.
    # Prefer an exact plan binding; path-only matching is a legacy fallback,
    # never allowed to create false ambiguity over an authoritative binding.
    candidates = []
    reg = json_at(root, merge_sha, f"pilot/worker_v08/native_tasks/{task}.json")
    registered_paths = (reg or {}).get("task_spec", {}).get("write_path_patterns", [])
    for slug, lots, package in _plans(root, merge_sha):
        legacy = json_at(root, merge_sha, f"pilot/orchestrator/chain_plans/{slug}.json")
        local = json_at(root, merge_sha, f"pilot/runs/{slug}/chain_plan.json")
        if local is not None and legacy is not None and local != legacy:
            raise RegistryBlocked("REGISTRY_PLAN_AMBIGUOUS")
        plan = local or legacy
        for lot in lots["lots"]:
            paths = lot.get("write_paths")
            if not isinstance(paths, list) or not paths:
                continue
            binding = [row for row in (plan or {}).get("bindings", [])
                       if isinstance(row, dict) and row.get("lot_id") == lot.get("id")]
            bound = any(isinstance(row.get("task_name"), str)
                        and re.fullmatch(re.escape(row["task_name"])
                                         + r"(?:[2-9]|[1-9][0-9]+)?", task)
                        for row in binding)
            fallback = set(paths) == set(registered_paths)
            # Some legitimate verified integrations only change one file;
            # the remaining declared lot files are read and hashed from the
            # authenticated Train merge tree below.
            # An exact task/lot binding authorizes a partial EXTEND;
            # fallback provenance still requires every declared path changed.
            if bound and changed.intersection(paths):
                candidates.append((bound, slug, lot, package, paths))
            elif not bound and fallback and set(paths).issubset(changed):
                candidates.append((False, slug, lot, package, paths))
    authoritative = [row for row in candidates if row[0]]
    selected = authoritative if authoritative else candidates
    for _bound, slug, lot, package, paths in selected:
        ids = lot.get("requirement_ids", [])
        area = lot.get("area")
        # INFRA and CONTRATO lots enable or declare other lots' obligations;
        # they never implement a business rule, so they claim no rule codes.
        rule_codes = [] if area in NON_IMPLEMENTING_AREAS else _rules(package, ids)
        projected = ([] if area in NON_IMPLEMENTING_AREAS or not rule_codes
                     else _rule_binding(package, ids)[1])
        # INFRA and DATA expose no API by nature: endpoints are not applicable,
        # not "not derivable".
        endpoints = [] if area in NO_API_AREAS else _contract_endpoints(root, merge_sha, lot)
        unlinked = _unlinked_screen(lot, endpoints)
        files = []
        for path in sorted(paths):
            raw = git_file(root, merge_sha, path)
            if raw is not None:
                files.append({"path": path, "sha256": sha(raw)})
        reasons = []
        if lot.get("lot_kind") == "CHARACTERIZATION":
            # Pins existing behavior as tests; implements nothing.
            reasons.append("CHARACTERIZATION_NOT_IMPLEMENTATION")
        elif not ids or not isinstance(ids, list):
            reasons.append("REQUIREMENT_IDS_MISSING")
        if rule_codes is None:
            reasons.append("RULE_BINDING_MISSING")
        if endpoints is None and not unlinked:
            reasons.append("CONTRACT_ENDPOINTS_NOT_DERIVABLE")
        if len(files) != len(paths):
            reasons.append("INTEGRATED_FILES_MISSING")
        entry = {
            "request": slug, "lot": lot.get("id"), "area": lot.get("area"),
            **({"lot_kind": lot["lot_kind"]} if lot.get("lot_kind") else {}),
            "requirement_ids": ids, "rule_codes": rule_codes or [],
            # CHG-0875: rules this lot implements only as an area projection
            # of another area's rule (absent for lots of direct rules).
            **({"projected_rule_codes": projected} if rule_codes and projected else {}),
            # CHG-0978: the content each rule had when this lot implemented it
            # (rule_fingerprint over the request's analysis at this merge).
            **({"rule_fingerprints": _fingerprints(package, rule_codes, area)} if rule_codes else {}),
            # CHG-1007: the visual requirements this lot passed (visual gate only).
            **({"visual_fingerprints": visual} if (visual := _visual_fingerprints(
                root, merge_sha, reg, lot)) else {}),
            "endpoints": endpoints or [], "files": files,
            **({"contract_link": "NONE_IN_PLAN"} if unlinked else {}),   # CHG-1327
            "merge_sha": merge_sha,
            "status": "NO_DERIVABLE" if reasons else "ATTESTED",
            "reasons": reasons,
        }
        if _bound and not set(paths).issubset(changed):
            entry["unchanged_paths"] = sorted(set(paths) - changed)
        entries.append(entry)
    if len(entries) != 1:
        return {"request": None, "lot": None, "area": None,
                "requirement_ids": [], "rule_codes": [], "endpoints": [],
                "files": [], "merge_sha": merge_sha,
                "status": "NO_DERIVABLE",
                "reasons": ["LOT_MAPPING_NOT_UNIQUE" if entries else "LOT_MAPPING_MISSING"]}
    return entries[0]


def _cites(root: Path, newer: dict, older: dict, rule: str) -> bool:
    """CHG-0883: the later lot's own reuse assessment, read at its Train merge,
    names `older` as the registered implementation of `rule` that one of its
    obligations programs again (EXTEND; a reopening by an audit finding records
    it in reused_evidence; CHG-1044: also BUILD_NEW, and any citation kind of
    registry_citation), and `older`'s merge is an ancestor of the later one."""
    runs = storage()["requests_root"].rstrip("/")
    report = json_at(root, newer["merge_sha"],
                     f"{runs}/{newer['request']}/reuse_assessment.json")
    rows = (report or {}).get("obligations")
    if not isinstance(rows, list):
        return False
    ids = set(newer.get("requirement_ids") or [])
    # CHG-1044: every kind that cites a registered entry of the same rule
    # (registry_citation, shared with the writers), not only "registered_rule":
    # a correction of a rule whose content changed cites it as
    # "registered_rule_content_changed" (CHG-0978), and a DATA rule whose
    # content changed is programmed again as BUILD_NEW (a new migration).
    cited = any(isinstance(row, dict) and row.get("requirement_id") in ids
                and supersedes(row, rule, older["merge_sha"]) for row in rows)
    if not cited or older["merge_sha"] == newer["merge_sha"]:
        return False
    done = subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor",
                           older["merge_sha"], newer["merge_sha"]], capture_output=True)
    return done.returncode == 0


def _file_paths(entry: dict) -> set[str] | None:
    """The registered paths of an entry; None when its files are not a
    well-formed, non-empty list of {path, ...}."""
    files = entry.get("files")
    if not isinstance(files, list) or not files:
        return None
    paths = {row.get("path") for row in files if isinstance(row, dict)}
    if len(paths) != len(files) or not all(isinstance(x, str) and x for x in paths):
        return None
    return paths


def _replaceable(newer: dict, older: dict) -> bool:
    """CHG-0883: an earlier ATTESTED entry. CHG-0922: also an earlier
    NO_DERIVABLE entry (partial historical metadata, e.g.
    INTEGRATED_FILES_MISSING), only when the later lot wrote again every file
    that entry registers: the later attested version covers all of it."""
    if older.get("status") == "ATTESTED":
        return True
    if older.get("status") != "NO_DERIVABLE":
        return False
    old, new = _file_paths(older), _file_paths(newer)
    return old is not None and new is not None and old <= new


def mark_superseded(root: Path, entries: list[dict]) -> list[dict]:
    """CHG-0883: a correction lot (EXTEND or reopening by an audit finding)
    implements again a rule some earlier lot of the same area already
    implemented. The earlier ATTESTED entry gets superseded_by for that rule,
    only with evidence (_cites); without it both stay and T7 still stops as
    ambiguous. CHG-0922: an earlier NO_DERIVABLE entry too, under the same
    conditions plus _replaceable's file condition. Entries in chronological
    (first-parent) order; entries not involved are left untouched."""
    for index, newer in enumerate(entries):
        if newer.get("status") != "ATTESTED" or not newer.get("request"):
            continue
        for rule in newer.get("rule_codes") or []:
            for older in entries[:index]:
                if (_replaceable(newer, older)
                        and older.get("area") == newer.get("area")
                        and rule in (older.get("rule_codes") or [])
                        and _cites(root, newer, older, rule)):
                    marks = older.setdefault("superseded_by", [])
                    mark = {"merge_sha": newer["merge_sha"], "rule_code": rule}
                    if mark not in marks:
                        marks.append(mark)
                        marks.sort(key=lambda x: (x["rule_code"], x["merge_sha"]))
    return entries


CLOSED_PULLS = "pulls?state=closed&base=main"
# CHG-0798: the one page bound of the closed-PR listing, shared by the CP3.6
# registry sync (chain_lots), policy C (auto_integrate) and the CI reader below.
# Other GitHub collections keep their own bounds. A full last page still fails
# closed; the sweep warns while CLOSED_PULLS_WARN_MARGIN pages remain.
CLOSED_PULLS_MAX_PAGES = 20
CLOSED_PULLS_WARN_MARGIN = 3
_SAFE_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,80}(?::[A-Za-z0-9_./?&=-]{1,120}){0,4}")


def _list_failure_code(exc: Exception) -> str:
    """The listing's own machine code, never a response body or a token."""
    raw = str(exc)
    return raw if _SAFE_CODE.fullmatch(raw) else type(exc).__name__


def closed_pulls_pages(rows: list) -> int:
    """Pages the listing read: every page but the last one holds 100 rows."""
    return len(rows) // 100 + 1


def warn_closed_pulls_near_limit(pages: int) -> str | None:
    """Non-blocking early notice in the log and the step summary."""
    if pages < CLOSED_PULLS_MAX_PAGES - CLOSED_PULLS_WARN_MARGIN:
        return None
    line = f"REGISTRY_PR_LIST_NEAR_LIMIT:{pages}/{CLOSED_PULLS_MAX_PAGES}"
    print(line, file=sys.stderr, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write(f"- `{line}`: el listado de PR cerrados está a "
                             f"{CLOSED_PULLS_MAX_PAGES - pages} páginas o menos "
                             "del tope (no bloquea).\n")
        except OSError:
            pass
    return line


def batched_pr_reader(list_closed, read_one):
    """API budget (CHG-0252): one paginated listing of closed PRs replaces one
    GET /pulls/{n} per historical Train merge (~200 calls per rebuild, run in
    every PR CI). The list rows carry the same head/base/merge_commit_sha
    fields; `merged` is derived from merged_at. Any PR absent from the listing
    or not merged falls back to the exact single read, so authority never
    comes from a missing or partial page."""
    cache = None

    def reader(number):
        nonlocal cache
        if cache is None:
            try:
                rows = list_closed()
            except (ValueError, KeyError) as exc:
                raise RegistryListBlocked(
                    "REGISTRY_PR_LIST_BLOCKED:" + _list_failure_code(exc)) from exc
            if not isinstance(rows, list):
                raise RegistryListBlocked("REGISTRY_PR_LIST_BLOCKED:REGISTRY_PR_LIST_INVALID")
            warn_closed_pulls_near_limit(closed_pulls_pages(rows))
            cache = {}
            for row in rows:
                if isinstance(row, dict) and type(row.get("number")) is int:
                    cache[row["number"]] = dict(row, merged=row.get("merged_at") is not None)
        row = cache.get(number)
        if row is None or row.get("merged") is not True:
            return read_one(number)
        return row

    return reader


# CHG-1013 (P3, owner 16/12/2026): what reconstruct() reads besides the
# immutable merge trees. A change to any of them re-derives the whole registry.
# The test keeps this list equal to the static import closure of this module.
REGISTRY_CODE = (
    "pilot/config/",
    "pilot/ekb/route_ekb.py",
    "pilot/orchestrator/implemented_registry.py",
    "pilot/orchestrator/lot_recovery.py",
    "pilot/orchestrator/registry_citation.py",   # CHG-1044
    "pilot/orchestrator/rule_fingerprint.py",
    "pilot/tools/maven_watch.py",
    "pilot/ux/official_fonts.json",   # CHG-1062: read by visual_spec (FONT assets)
    "pilot/ux/official_fonts.py",
    "pilot/ux/visual_ledger.py",
    "pilot/ux/visual_spec.py",
    "pilot/worker_v08/github_network_retry.py",
    "pilot/worker_v08/playwright_gate.py",
)
REGISTRY_FILE = "pilot/registry/implemented.json"


def unchanged_since_source(root: Path, head: str) -> bool:
    """CHG-1013 (P3): True only when reconstruct(head) must equal the registry
    on head, proven from git alone, so the closed-PR listing can be skipped.

    The registry on head is reconstruct(source_main_sha) (CP3.6 writes it at
    that commit). reconstruct(head) adds only the integration merges of
    source..head on the first parent; the rest of each entry comes from the
    immutable merge trees and from REGISTRY_CODE. So: source is an ancestor of
    head, REGISTRY_CODE did not change since source, and no Train merge of
    source..head brings a [CP3.5] commit (the commit CP3.5 puts on every
    lf/native-integration branch; E2 relies on the same subject). Any doubt or
    git failure answers False: the full reconstruction runs, as before."""
    try:
        if not SHA40.fullmatch(head):
            return False
        current = json_at(root, head, REGISTRY_FILE)
        source = (current or {}).get("source_main_sha")
        if not isinstance(source, str) or not SHA40.fullmatch(source):
            return False
        if subprocess.run(["git", "merge-base", "--is-ancestor", source, head], cwd=root,
                          capture_output=True, timeout=60).returncode != 0:
            return False
        if command(root, "git", "diff", "--name-only", source, head, "--", *REGISTRY_CODE):
            return False
        merges = command(root, "git", "log", "--first-parent", "--merges",
                         "--format=%H %P%x09%s", f"{source}..{head}")
        for line in merges.splitlines():
            shas, _, subject = line.partition("\t")
            parts = shas.split()
            if not MERGE.fullmatch(subject):
                continue
            if len(parts) != 3:
                return False
            brought = command(root, "git", "log", "--format=%s", f"{parts[1]}..{parts[2]}")
            if any(row.startswith("[CP3.5]") for row in brought.splitlines()):
                return False
        return True
    except (RegistryBlocked, OSError, ValueError, subprocess.SubprocessError):
        return False


def reconstruct(root: Path, current_sha: str, pr_reader) -> dict:
    if not SHA40.fullmatch(current_sha):
        raise RegistryBlocked("REGISTRY_BASE_INVALID")
    history = command(root, "git", "log", "--first-parent", "--format=%H%x09%s", current_sha).splitlines()
    entries = []
    for line in reversed(history):
        commit, _, subject = line.partition("\t")
        match = MERGE.fullmatch(subject)
        if not match:
            continue
        # Query metadata only for verified Train merge integration branches.
        # No manually inferred PR/head authority.
        try:
            pr = pr_reader(int(match.group(1)))
        except RegistryListBlocked:
            raise
        except (ValueError, KeyError):
            raise RegistryBlocked("REGISTRY_PR_UNAVAILABLE")
        if not BRANCH.fullmatch(pr.get("head", {}).get("ref", "")):
            continue
        entries.append(record_merge(root, commit, pr, current_sha=current_sha))
    return {"schema_version": "T7_IMPLEMENTED_REGISTRY_V1",
            "source_main_sha": current_sha, "entries": mark_superseded(root, entries)}


def save(root: Path, value: dict) -> bool:
    target = root / "pilot/registry/implemented.json"
    raw = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()
    if target.is_symlink():
        raise RegistryBlocked("REGISTRY_PATH_INVALID")
    if target.exists() and target.read_bytes() == raw:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return True


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--main-sha", required=True)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    # Preserve the reader error across reconstruct's REGISTRY_PR_UNAVAILABLE
    # conversion without exposing API response bodies or credentials.
    reader_failure = None

    def reader(number):
        nonlocal reader_failure
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        try:
            if not token:
                raise RegistryBlocked("REGISTRY_GITHUB_TOKEN_MISSING")
            request = urllib.request.Request(
                f"https://api.github.com/repos/{REPO}/pulls/{number}",
                headers={"Authorization": f"Bearer {token}",
                         "Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": "2022-11-28"})
            def read():
                with urllib.request.urlopen(request, timeout=25) as response:
                    return json.loads(response.read(5_000_001))
            return transport_read(read, "REGISTRY_PR")
        except Exception as exc:
            reader_failure = (number, exc)
            raise

    def list_closed():
        nonlocal reader_failure
        try:
            return _list_closed()
        except Exception as exc:
            reader_failure = ("LIST", exc)
            raise

    def _list_closed():
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise RegistryBlocked("REGISTRY_GITHUB_TOKEN_MISSING")
        rows = []
        for page in range(1, CLOSED_PULLS_MAX_PAGES + 1):
            request = urllib.request.Request(
                f"https://api.github.com/repos/{REPO}/{CLOSED_PULLS}&per_page=100&page={page}",
                headers={"Authorization": f"Bearer {token}",
                         "Accept": "application/vnd.github+json",
                         "X-GitHub-Api-Version": "2022-11-28"})
            def read():
                with urllib.request.urlopen(request, timeout=25) as response:
                    return json.loads(response.read(50_000_001))
            chunk = transport_read(read, "REGISTRY_PR_LIST")
            if not isinstance(chunk, list):
                raise RegistryBlocked("REGISTRY_PR_LIST_INVALID")
            rows.extend(chunk)
            if len(chunk) < 100:
                return rows
        raise RegistryBlocked("REGISTRY_PR_LIST_LIMIT")

    try:
        result = reconstruct(ROOT, args.main_sha, batched_pr_reader(list_closed, reader))
        if args.write:
            save(ROOT, result)
        print(json.dumps({"entries": len(result["entries"]),
                          "derivable": sum(x["status"] == "ATTESTED"
                                           for x in result["entries"])}))
        return 0
    except (RegistryBlocked, OSError, ValueError) as exc:
        if reader_failure is not None:
            number, reason = reader_failure
            code = (str(reason) if isinstance(reason, RegistryBlocked)
                    else str(reason) if isinstance(reason, ValueError)
                    and str(reason).startswith("GITHUB_")
                    else type(reason).__name__)
            print(f"REGISTRY_BUILD_BLOCKED:{code}:PR#{number}")
        else:
            code = str(exc) if isinstance(exc, RegistryBlocked) else type(exc).__name__
            print(f"REGISTRY_BUILD_BLOCKED:{code}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
