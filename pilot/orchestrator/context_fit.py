#!/usr/bin/env python3
"""CHG-1046: does a lot's context fit its budget? One answer for T7, CP3.6 and CP3.4.

Fact (20/12/2026): a lot whose context does not fit its ``max_context_bytes``
(200 000, ``generate_chain``) was only found out at registration (CP3.4,
``native_lot_registration.lot_context_registration``), after the examiner
had written its exam: ``CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES``. The largest
lot measured so far used 199 820 bytes.

``measure`` answers with the registration's own assembler, nothing else: it
calls ``lot_context_registration`` exactly as CP3.4 does (persist=False, no
holdout, no commit), with no EKB and no request memory. Both are optional:
CP3.4 drops them first, so with them or without them the verdict is the same.
The lot's view of the T7 report (CHG-1021) and the other area's sources
(CHG-1061, ``context_yield``) are dropped by that same function, in the same
order. So ``FITS`` here means CP3.4 will not stop for the context on this
same tree, and ``EXCEEDS`` means it will, even dropping every optional part.

The tree is measured as it is committed (the Worker counts tracked files):
``snapshot`` adds what a T7 run wrote and did not commit yet to a disposable
worktree, so the measured repository is never touched.

Exactness: a lot whose dependencies are already on the measured tree is
measured exactly (``EXACT``). For a lot that depends on lots still to be
written (always so in T7 for a dependent lot), the files those lots will
write do not exist yet: the measure is a lower bound (``LOWER_BOUND``), and
CP3.6 measures it again, exactly, just before requesting its exam.

Mode (``context_fit_v1.json``): ``SHADOW`` only reports
(``T7_CONTEXT_FIT:...`` and ``CP36_CONTEXT_FIT:...`` lines); nothing a lot,
a template, an exam or a registration holds changes. API budget
(LF-ROUTE-GITHUB-ACTIONS-API-QUOTA): no GitHub call; ``API_CALLS:<fase>:0``.
Never reads exams, oracles or secrets.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import contextlib
import copy
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ORCHESTRATOR = Path(__file__).resolve().parent
ROOT = ORCHESTRATOR.parents[1]
POLICY_PATH = ORCHESTRATOR / "context_fit_v1.json"
SCHEMA = "LF_CONTEXT_FIT_V1"
FITS, EXCEEDS, UNMEASURED = "FITS", "EXCEEDS", "UNMEASURED"
EXACT, LOWER_BOUND = "EXACT", "LOWER_BOUND"
EXCEEDED_CODES = ("CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES", "CONTEXT_BUDGET_EXCEEDED")


def policy(path: Path = POLICY_PATH) -> dict:
    data = json.loads(Path(path).read_text("utf-8"))
    if data.get("schema_version") != SCHEMA or data.get("mode") not in ("SHADOW",):
        raise ValueError("CONTEXT_FIT_POLICY_INVALID")
    return data


def _git(root: Path, *args: str, data: bytes | None = None) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          input=data, timeout=120).stdout.decode("utf-8").strip()


def _modules():
    for sub in ("pilot/orchestrator", "pilot/worker_v08", "pilot/ekb",
                "vendor/programming-agent/src"):
        path = str(ROOT / sub)
        if path not in sys.path:
            sys.path.insert(0, path)
    import native_lot_registration as nlr
    import register_task_context as rtc
    return nlr, rtc


def exactness(lot: dict, integrated: set[str]) -> str:
    """EXACT when every dependency of the lot is already in the measured tree."""
    deps = [d for d in lot.get("depends_on") or [] if isinstance(d, str)]
    return EXACT if all(d in integrated for d in deps) else LOWER_BOUND


def measure(tree: Path, run: str, lot: dict, task: str, template: dict, *,
            integrated: set[str] | frozenset = frozenset(), project: str = "lf_java") -> dict:
    """The CP3.4 verdict for one lot on the committed ``tree`` (see module doc)."""
    nlr, rtc = _modules()
    from pilot.config.project_config import storage_path
    spec = copy.deepcopy(template)
    spec["task_spec"]["base_head_sha"] = _git(tree, "rev-parse", "HEAD")
    folder = storage_path("requests_root", run, root=Path(tree))
    paths = sorted(spec["task_spec"].get("write_path_patterns") or [])
    row = {"task": task, "lot_id": lot.get("id"), "area": lot.get("area"),
           "max_context_bytes": spec["task_spec"].get("max_context_bytes"),
           "exactness": exactness(lot, set(integrated))}
    log = io.StringIO()
    saved = os.environ.pop("LF_REQUEST_MEMORY", None)   # optional: dropped before any stop
    try:
        with contextlib.redirect_stderr(log):
            try:
                _, _, statuses = nlr.lot_context_registration(
                    Path(tree), folder, lot, paths, task, spec, project,
                    ekb_lookup=lambda *args: None)
                row["verdict"] = FITS
                row["dropped"] = sorted(k for k in ("reuse_view", "foreign_sources")
                                        if k in statuses)
            except (nlr.NativeLotBlocked, rtc.ContextBlocked) as exc:
                code = str(exc)
                # register()'s own estimate refuses first on a large excess
                # ("REGISTER_CONTEXT_BLOCK:CONTEXT_BUDGET_EXCEEDED", #1431):
                # the same stop, with no Worker count to report.
                over = code in EXCEEDED_CODES or "CONTEXT_BUDGET_EXCEEDED" in code
                row["verdict"] = EXCEEDS if over else UNMEASURED
                if row["verdict"] == UNMEASURED:
                    row["reason"] = code.split(":", 1)[0][:80]
    finally:
        if saved is not None:
            os.environ["LF_REQUEST_MEMORY"] = saved
    counted = [json.loads(line)["worker_context_bytes"] for line in log.getvalue().splitlines()
               if line.startswith("{") and '"worker_context_bytes"' in line]
    row["bytes"] = counted[-1] if counted else None
    return row


@contextlib.contextmanager
def snapshot(root: Path):
    """A disposable worktree of ``root`` at HEAD, with what ``root`` changed
    and did not commit, staged as intent-to-add (what the Worker would count
    once committed). ``root`` and its index are never touched."""
    root = Path(root)
    head = _git(root, "rev-parse", "HEAD")
    # Not _git: its strip() would eat the leading blank of the first " M" entry.
    changed = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-z",
                              "--untracked-files=all"], check=True, capture_output=True,
                             timeout=120).stdout.decode("utf-8")
    entries = [e for e in changed.split("\0") if e]
    temp = Path(tempfile.mkdtemp(prefix="lf-context-fit-"))
    work = temp / "w"
    _git(root, "worktree", "add", "--detach", "--quiet", str(work), head)
    try:
        added = []
        for entry in entries:
            status, rel = entry[:2], entry[3:]
            source, target = root / rel, work / rel
            if "D" in status:
                if target.exists():
                    target.unlink()
                continue
            if source.is_symlink() or not source.is_file():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if status == "??":
                added.append(rel)
        if added:
            _git(work, "add", "--intent-to-add", "--", *sorted(added))
        yield work
    finally:
        subprocess.run(["git", "-C", str(root), "worktree", "remove", "--force", str(work)],
                       capture_output=True, timeout=120)
        shutil.rmtree(temp, ignore_errors=True)


def line(prefix: str, row: dict) -> str:
    size = "?" if row.get("bytes") is None else str(row["bytes"])
    tail = f":{row['reason']}" if row.get("reason") else ""
    return (f"{prefix}:{row['task']}:{row['lot_id']}:{size}/{row['max_context_bytes']}:"
            f"{row['verdict']}:{row['exactness']}{tail}")


def t7_report(root: Path, run: str, lots: dict, chain: dict) -> list[str]:
    """T7 (a NEW request, after its templates exist): every lot measured on
    the tree T7 leaves. Nothing is written to the repository."""
    policy()
    bindings = {b["lot_id"]: b for b in chain["plan"]["bindings"]} if "plan" in chain else {
        b["lot_id"]: b for b in chain["bindings"]}
    out = []
    with snapshot(root) as tree:
        for lot in lots["lots"]:
            binding = bindings.get(lot["id"])
            if binding is None:
                continue
            template = json.loads((Path(tree) / binding["template_path"]).read_text("utf-8"))
            out.append(line("T7_CONTEXT_FIT", measure(tree, run, lot, binding["task_name"],
                                                      template)))
    out.append("API_CALLS:T7_CONTEXT_FIT:0")
    return out


def cp36_line(root: Path, run: str, lot: dict, binding: dict, integrated: set[str]) -> list[str]:
    """CP3.6, just before it opens the exam request of a lot: the lot measured
    on current main (exact once its dependencies are integrated)."""
    policy()
    with snapshot(root) as tree:
        template = json.loads((Path(tree) / binding["template_path"]).read_text("utf-8"))
        row = measure(tree, run, lot, binding["task_name"], template, integrated=integrated)
    return [line("CP36_CONTEXT_FIT", row), "API_CALLS:CP36_CONTEXT_FIT:0"]


def main(argv=None) -> int:
    """Rehearsal: ``context_fit.py <run>`` measures every lot of a stored
    request on this checkout (read only)."""
    import argparse
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("run")
    p.add_argument("--root", type=Path, default=ROOT)
    a = p.parse_args(argv)
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", a.run, root=a.root)
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    chain = json.loads((folder / "chain_plan.json").read_text("utf-8"))
    for text in t7_report(a.root, a.run, lots, chain):
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
