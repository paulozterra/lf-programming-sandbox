"""CHG-0972 (TEST_BOUND_TO_REPO_STATE): find tests that read REAL request data
from the live repository root instead of a pinned commit (pilot/pinned_repo.py).

Static (AST) scan of every tracked ``test_*.py`` outside vendor/. A finding is:

F1  a path to request data built from the live root: ``ROOT / "pilot/runs..."``
    (also native_tasks and chain_plans), whatever is read through it.
F2  a call that resolves a real request or task (a literal that names one, as
    tracked at HEAD) against the live root: the live root passed as an
    argument (``f(ROOT, "req-1338")``, ``root=ROOT``), or a route function
    whose ``root`` defaults to ROOT and reads request storage, called without
    ``root=`` (``blocked_lot("req1338backend2")``: the CHG-0966 case).

Each finding has a key ``<file>::<F1|F2>::<detail>``. The reviewed findings
that can never break with a legitimate change of a request (immutable admitted
analysis, historical audit documents, native registrations, sample fixtures,
cases already pinned) are listed with their reason in
live_request_reads_exemptions.json; test_chg0972_live_request_reads.py fails
on any other finding and on any exemption that no longer matches.

    python3 pilot/live_request_reads.py     # print the findings as JSON
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXEMPTIONS = ROOT / "pilot/live_request_reads_exemptions.json"
LIVE_ROOTS = frozenset({"ROOT", "REPO", "REPO_ROOT"})
STORAGE_MARKERS = re.compile(r"requests_root|registrations_root|chain_plans_root|pilot/runs|state\.json"
                             r"|blocked_lot|request_blocked|request_for_task|lot_of_task")


def _roots() -> tuple[str, str, str]:
    """requests, registrations and chain plans roots, from pilot/config (T54)."""
    from pilot.pinned_repo import storage_roots
    return storage_roots()


def _tracked(root: Path, *patterns: str) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "--", *patterns],
                         capture_output=True, text=True, check=True, timeout=60).stdout
    return [p for p in out.splitlines() if not p.startswith("vendor/")]


def real_names(root: Path = ROOT) -> frozenset[str]:
    """Request folders and task names tracked at HEAD."""
    requests, registrations, _ = _roots()
    names = set()
    for path in _tracked(root, requests, registrations):
        if path.startswith(requests + "/"):
            parts = path[len(requests) + 1:].split("/")
            if len(parts) > 1:
                names.add(parts[0])
                if parts[1] == "templates" and path.endswith(".task.json"):
                    names.add(parts[-1][:-len(".task.json")])
        elif path.endswith(".json"):
            names.add(Path(path).stem)
    return frozenset(names)


def storage_api(root: Path = ROOT) -> frozenset[str]:
    """Route functions whose ``root`` defaults to ROOT and that read request storage."""
    found = set()
    for path in _tracked(root, "pilot/*.py"):
        if Path(path).name.startswith("test_"):
            continue
        source = (root / path).read_text("utf-8")
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            a = node.args
            pairs = list(zip(a.args[len(a.args) - len(a.defaults):], a.defaults))
            pairs += [(k, d) for k, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
            if any(p.arg == "root" and isinstance(d, ast.Name) and d.id == "ROOT" for p, d in pairs) \
                    and STORAGE_MARKERS.search(ast.get_source_segment(source, node) or ""):
                found.add(node.name)
    return frozenset(found)


def _live(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Name) and n.id in LIVE_ROOTS for n in ast.walk(node))


def _name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else None


def scan_source(path: str, source: str, real: frozenset[str], api: frozenset[str]) -> list[str]:
    prefixes = _roots()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    keys = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                and isinstance(node.right, ast.Constant) and isinstance(node.right.value, str)
                and node.right.value.startswith(prefixes) and _live(node.left)):
            keys.append(f"{path}::F1::{node.right.value}")
        elif isinstance(node, ast.Call):
            values = [*node.args, *(k.value for k in node.keywords)]
            literals = sorted({v.value for v in values
                               if isinstance(v, ast.Constant) and isinstance(v.value, str) and v.value in real})
            if not literals:
                continue
            live_arg = any(isinstance(v, ast.Name) and v.id in LIVE_ROOTS for v in node.args) or any(
                k.arg == "root" and isinstance(k.value, ast.Name) and k.value.id in LIVE_ROOTS
                for k in node.keywords)
            name = _name(node.func)
            implicit = name in api and not any(k.arg == "root" for k in node.keywords)
            if live_arg or implicit:
                keys.append(f"{path}::F2::{name}({', '.join(literals)})")
    return keys


def scan(root: Path = ROOT) -> Counter:
    real, api = real_names(root), storage_api(root)
    found: Counter = Counter()
    for path in _tracked(root, "*test_*.py"):
        if not Path(path).name.startswith("test_"):
            continue
        found.update(scan_source(path, (root / path).read_text("utf-8"), real, api))
    return found


def exemptions(path: Path = EXEMPTIONS) -> dict[str, dict]:
    doc = json.loads(path.read_text("utf-8"))
    return {row["key"]: row for row in doc["exemptions"]}


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))   # run as a script: import pilot.* from the repository
    json.dump(dict(sorted(scan().items())), sys.stdout, ensure_ascii=False, indent=1)
    print()
