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

The tree is measured as CP3.4 will see it: ``snapshot`` turns what a T7 run
wrote and did not commit yet into one commit of a disposable shared clone
whose own main points to it (main once the plan PR is integrated), so the
measured repository is never touched.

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
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# CHG-1208 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ORCHESTRATOR = Path(__file__).resolve().parent
ROOT = ORCHESTRATOR.parents[1]
POLICY_PATH = ORCHESTRATOR / "context_fit_v1.json"
SCHEMA = "LF_CONTEXT_FIT_V1"
FITS, EXCEEDS, UNMEASURED = "FITS", "EXCEEDS", "UNMEASURED"
EXACT, LOWER_BOUND = "EXACT", "LOWER_BOUND"
EXCEEDED_CODES = ("CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES", "CONTEXT_BUDGET_EXCEEDED")
# CHG-1047: the lot's visual material over its own cap (business_context,
# VISUAL_MAX_BYTES) is the same stop: the lot's material does not fit.
VISUAL_EXCEEDS = "CONTEXTO_NEGOCIO_ESPECIFICACION_VISUAL_EXCEDE"
SHADOW, ENFORCED = "SHADOW", "ENFORCED"


def policy(path: Path = POLICY_PATH) -> dict:
    data = json.loads(Path(path).read_text("utf-8"))
    if data.get("schema_version") != SCHEMA or data.get("mode") not in (SHADOW, ENFORCED):
        raise ValueError("CONTEXT_FIT_POLICY_INVALID")
    if data["mode"] == ENFORCED and not isinstance(data.get("enforced_for_requests_created_after"), str):
        raise ValueError("CONTEXT_FIT_POLICY_INVALID")
    return data


def effective_mode(root: Path, run: str, cfg: dict | None = None) -> str:
    """CHG-1047: ENFORCED only for a request created after the policy's cut
    (its request_meta.json date, as the UX stage); every other request,
    and any request in flight when this was integrated, stays in SHADOW."""
    cfg = cfg or policy()
    if cfg["mode"] != ENFORCED:
        return SHADOW
    from pilot.ux.visual_lot import request_date
    created = request_date(root, run)
    return ENFORCED if created and created > cfg["enforced_for_requests_created_after"] else SHADOW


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
            integrated: set[str] | frozenset = frozenset(), project: str | None = None) -> dict:
    """The CP3.4 verdict for one lot on the committed ``tree`` (see module doc)."""
    nlr, rtc = _modules()
    from pilot.config.project_config import project_ref, storage_path
    project = project_ref() if project is None else project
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
                row["dropped"] = sorted(k for k in ("reuse_view", "foreign_sources",
                                                    "repository_references", "context_references") if k in statuses)
            except (nlr.NativeLotBlocked, rtc.ContextBlocked) as exc:
                code = str(exc)
                # register()'s own estimate refuses first on a large excess
                # ("REGISTER_CONTEXT_BLOCK:CONTEXT_BUDGET_EXCEEDED", #1431):
                # the same stop, with no Worker count to report.
                over = (code in EXCEEDED_CODES or "CONTEXT_BUDGET_EXCEEDED" in code
                        or VISUAL_EXCEEDS in code)
                if VISUAL_EXCEEDS in code:
                    row["reason"] = VISUAL_EXCEEDS
                row["verdict"] = EXCEEDS if over else UNMEASURED
                if row["verdict"] == UNMEASURED:
                    # The code and its first detail (a path or a sub-code); never content.
                    row["reason"] = ":".join(code.split(":")[:2])[:120]
    finally:
        if saved is not None:
            os.environ["LF_REQUEST_MEMORY"] = saved
    counted = [json.loads(line)["worker_context_bytes"] for line in log.getvalue().splitlines()
               if line.startswith("{") and '"worker_context_bytes"' in line]
    row["bytes"] = counted[-1] if counted else None
    return row


@contextlib.contextmanager
def snapshot(root: Path, placeholders: tuple[str, ...] = (), extra: dict[str, bytes] | None = None):
    """``root``'s HEAD plus what ``root`` changed and did not commit, as the
    main CP3.4 will register on once that change is integrated (T7's plan
    PR): a disposable shared clone where that change is one local commit and
    the clone's own ``main`` / ``origin/main`` point to it (CP3.4 measures a
    committed base that main contains, lot_preflight.base_tree). Nothing of
    ``root`` changes: not its files, its index, its refs nor its config.

    ``placeholders``: files a lot's dependencies will write that do not exist
    yet, created EMPTY in the clone (a lower bound: their path counts, their
    content will only add bytes). Never a file that already exists.

    ``extra`` (CHG-1229): files that will be on that main and ``root`` does not
    have yet, with their content. Never a file that already exists."""
    root = Path(root)
    head = _git(root, "rev-parse", "HEAD")
    # Not _git: its strip() would eat the leading blank of the first " M" entry.
    changed = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "-z",
                              "--untracked-files=all"], check=True, capture_output=True,
                             timeout=120).stdout.decode("utf-8")
    entries = [e for e in changed.split("\0") if e]
    temp = Path(tempfile.mkdtemp(prefix="lf-context-fit-"))
    work = temp / "w"
    try:
        subprocess.run(["git", "clone", "--quiet", "--shared", "--no-checkout", str(root), str(work)],
                       check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
        _git(work, "checkout", "--quiet", "--detach", head)
        skip = False
        for entry in entries:
            if skip:        # the origin path of a staged rename/copy (-z order)
                skip = False
                continue
            status, rel = entry[:2], entry[3:]
            skip = status[0] in "RC"
            source, target = root / rel, work / rel
            if "D" in status:
                if target.exists():
                    target.unlink()
                continue
            if source.is_symlink() or not source.is_file():
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        for rel, raw in sorted({**dict.fromkeys(placeholders, b""), **(extra or {})}.items()):
            target = work / rel
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
                entries.append("?? " + rel)
        if entries:
            _git(work, "add", "--all")
            _git(work, "-c", "user.name=context-fit", "-c", "user.email=context-fit@invalid",
                 "-c", "commit.gpgsign=false", "commit", "--quiet", "--no-verify",
                 "--allow-empty", "-m", "context-fit: uncommitted change of the measured tree")
        measured = _git(work, "rev-parse", "HEAD")
        for ref in ("refs/heads/main", "refs/remotes/origin/main"):
            _git(work, "update-ref", ref, measured)
        yield work
    finally:
        shutil.rmtree(temp, ignore_errors=True)


def line(prefix: str, row: dict) -> str:
    size = "?" if row.get("bytes") is None else str(row["bytes"])
    tail = f":{row['reason']}" if row.get("reason") else ""
    return (f"{prefix}:{row['task']}:{row['lot_id']}:{size}/{row['max_context_bytes']}:"
            f"{row['verdict']}:{row['exactness']}{tail}")


def pending_writes(lot: dict, lots: dict, integrated: set[str]) -> tuple[str, ...]:
    """What the lot's dependencies not yet integrated (transitively) will
    write: the placeholders of its lower-bound measure."""
    by_id = {item["id"]: item for item in lots["lots"]}
    seen, todo = set(), [d for d in lot.get("depends_on") or [] if isinstance(d, str)]
    while todo:
        dep = todo.pop()
        if dep in seen or dep in integrated or dep not in by_id:
            continue
        seen.add(dep)
        todo.extend(d for d in by_id[dep].get("depends_on") or [] if isinstance(d, str))
    return tuple(sorted({path for dep in seen for path in by_id[dep].get("write_paths") or []
                         if isinstance(path, str)}))


def published_plan(root: Path, run: str) -> dict[str, bytes]:
    """CHG-1229: T7's plan PR (t7-request.yml) copies the chain T7 generated to
    the request's folder; CP3.4 reads it there to accept the suite that a
    FRONTEND characterization lot writes (lot_preflight). T7 measures before
    that copy, so the measured tree carries it already."""
    from pilot.config.project_config import storage_path, storage
    source = storage_path("chain_plans_root", root=Path(root)) / (run + ".json")
    if source.is_symlink() or not source.is_file():
        return {}
    return {storage()["requests_root"].rstrip("/") + "/" + run + "/chain_plan.json": source.read_bytes()}


def t7_rows(root: Path, run: str, lots: dict, chain: dict,
            only: set[str] | None = None) -> dict[str, dict]:
    """{lot id: measure row} of every lot (or of ``only``) on the tree T7
    leaves, as main will be once the plan is integrated; a lot with
    dependencies, with what they will write still empty (LOWER_BOUND).
    Nothing is written to the repository."""
    policy()
    bindings = {b["lot_id"]: b for b in chain["plan"]["bindings"]} if "plan" in chain else {
        b["lot_id"]: b for b in chain["bindings"]}
    rows: dict[str, dict] = {}
    groups: dict[tuple[str, ...], list[dict]] = {}
    for lot in lots["lots"]:
        if lot["id"] in bindings and (only is None or lot["id"] in only):
            groups.setdefault(pending_writes(lot, lots, set()), []).append(lot)
    for placeholders, members in sorted(groups.items()):
        with snapshot(root, placeholders, published_plan(root, run)) as tree:
            for lot in members:
                binding = bindings[lot["id"]]
                template = json.loads((Path(tree) / binding["template_path"]).read_text("utf-8"))
                rows[lot["id"]] = measure(tree, run, lot, binding["task_name"], template)
    return {lot["id"]: rows[lot["id"]] for lot in lots["lots"] if lot["id"] in rows}


def t7_report(root: Path, run: str, lots: dict, chain: dict) -> list[str]:
    """T7 (a NEW request, after its templates exist): the lines of t7_rows."""
    out = [line("T7_CONTEXT_FIT", row) for row in t7_rows(root, run, lots, chain).values()]
    out.append("API_CALLS:T7_CONTEXT_FIT:0")
    return out


def _rewrite(root: Path, run: str, original: dict[str, bytes], splits: list[dict],
             references: list[dict] | tuple = ()):
    """The request's plan as T7 wrote it, with ``splits`` (and CHG-1049's
    ``references``) applied, and its chain regenerated; the templates of a
    discarded candidate are removed."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator import generate_chain, plan_lots
    folder = storage_path("requests_root", run, root=Path(root))
    for name, raw in original.items():
        (folder / name).write_bytes(raw)
    lots = (plan_lots.write_split(Path(root), run, splits, list(references))
            if splits or references else json.loads(original["lots.json"]))
    # The chain this T7 run generated (a NEW request: nothing else wrote it)
    # is generated again for the plan as it now is.
    previous = storage_path("chain_plans_root", root=Path(root)) / (run + ".json")
    old = json.loads(previous.read_text("utf-8"))
    for binding in old["bindings"]:
        file = Path(root) / binding["template_path"]
        if file.is_file() and not file.is_symlink():
            file.unlink()
    previous.unlink()
    plan = generate_chain.generate(root, run, lots)
    return lots, plan


def split_request(root: Path, run: str, lots: dict, rows: dict[str, dict]) -> dict:
    """CHG-1047 (ENFORCED, a NEW request in T7): every lot that does not fit
    is split again (lot_split) with the fewest parts that all fit, measured
    with the same assembler as CP3.4 (each part, exact or lower bound as
    any lot). A lot that cannot be split, or whose split never fits with
    every part, is returned in ``insufficient`` (REPARTO_INSUFICIENTE: the
    owner decides); the plan then stays as T7 wrote it. API: no call."""
    from pilot.config.project_config import storage_path
    from pilot.orchestrator import lot_split
    from pilot.ux import visual_lot, visual_spec
    folder = storage_path("requests_root", run, root=Path(root))
    original = {name: (folder / name).read_bytes() for name in ("lots.json", "state.json")}
    package = json.loads((folder / "analysis.json").read_text("utf-8"))
    by_id = {lot["id"]: lot for lot in lots["lots"]}
    over = [lot_id for lot_id, row in rows.items() if row.get("verdict") == EXCEEDS]
    visual = visual_lot.binding(Path(root), run) if over else None
    accepted, insufficient, lines = [], [], []
    for lot_id in over:
        lot = by_id[lot_id]
        if not lot_split.splittable(lot, visual):
            insufficient.append({"lot_id": lot_id, "area": lot.get("area"), "reason": "NO_DIVISIBLE",
                                 "measure": line("T7_CONTEXT_FIT", rows[lot_id])})
            lines.append(f"T7_CONTEXT_SPLIT:{lot_id}:NO_DIVISIBLE")
            continue
        ficha = Path(root) / Path(visual["path"]).parent
        spec = visual_spec.load(ficha / visual_spec.SPEC_FILE)
        suite = json.loads((Path(root) / visual["path"]).read_text("utf-8"))
        contract = json.loads((ficha / "screen_contract.json").read_text("utf-8")).get("contract") or {}
        found = None
        for k in range(2, min(len(lot_split.components(spec)), lot_split.MAX_PARTS) + 1):
            parts = lot_split.candidate(lot, k, package=package, contract=contract, spec=spec, suite=suite)
            if parts is None:
                lines.append(f"T7_CONTEXT_SPLIT:{lot_id}:K{k}:SIN_PARTICION_VALIDA")
                continue
            entry = lot_split.split_entry(lot, parts, line("T7_CONTEXT_FIT", rows[lot_id]))
            doc, plan = _rewrite(root, run, original, accepted + [entry])
            clash = lot_split.task_name_collision(
                [b["task_name"] for b in (plan.get("plan") or plan)["bindings"]])
            if clash is not None:
                # A variant or successor name (task + suffix) must stay unique.
                lines.append(f"T7_CONTEXT_SPLIT:{lot_id}:K{k}:NOMBRE_DE_TAREA_AMBIGUO:{clash}")
                continue
            measured = t7_rows(root, run, doc, plan, only={p["id"] for p in parts})
            fits = all(measured.get(p["id"], {}).get("verdict") == FITS for p in parts)
            lines += [line(f"T7_CONTEXT_SPLIT:K{k}", row) for row in measured.values()]
            if fits:
                found = entry
                break
        if found is None:
            insufficient.append({"lot_id": lot_id, "area": lot.get("area"), "reason": "NINGUN_REPARTO_CABE",
                                 "measure": line("T7_CONTEXT_FIT", rows[lot_id])})
            lines.append(f"T7_CONTEXT_SPLIT:{lot_id}:NINGUN_REPARTO_CABE")
        else:
            accepted.append(found)
            lines.append(f"T7_CONTEXT_SPLIT:{lot_id}:OK:" + ",".join(
                f"{p['id']}={'+'.join(p['components'])}" for p in found["parts"]))
    # CHG-1049: a lot no split fits reads the screen-wide material by exact
    # reference, if that fits; only what does not fit even so is left to the
    # owner (REPARTO_INSUFICIENTE).
    references = []
    if insufficient:
        base_doc, base_plan = _rewrite(root, run, original, accepted)
        still = []
        for item in insufficient:
            names = None
            for material in reference_options(by_id[item["lot_id"]]):
                marked = copy.deepcopy(base_doc)
                for row_lot in marked["lots"]:
                    if row_lot["id"] == item["lot_id"]:
                        row_lot[lot_split.REFERENCES_KEY] = material
                measured = t7_rows(root, run, marked, base_plan, only={item["lot_id"]})
                row = measured.get(item["lot_id"]) or {}
                lines.append(line("T7_CONTEXT_REFERENCES:" + "+".join(material), row))
                if row.get("verdict") == FITS:
                    names = material
                    break
            if names is None:
                still.append(item)
                lines.append(f"T7_CONTEXT_REFERENCES:{item['lot_id']}:NO_CABE")
            else:
                references.append(lot_split.reference_entry(item["lot_id"], names, item["measure"]))
                lines.append(f"T7_CONTEXT_REFERENCES:{item['lot_id']}:OK:" + "+".join(names))
        insufficient = still
    done = not insufficient
    doc, plan = (_rewrite(root, run, original, accepted, references) if done and references
                 else _rewrite(root, run, original, accepted if done else []))
    lines.append("API_CALLS:T7_CONTEXT_SPLIT:0")
    return {"splits": accepted if done else [], "references": references if done else [],
            "insufficient": insufficient, "lines": lines, "lots": doc, "plan": plan}


def reference_options(lot: dict) -> list[list[str]]:
    """CHG-1049: the material sets tried by exact reference, fewest first
    (pantalla.json, then also especificacion_visual.json; CHG-1112: for a
    lot that examines reused rules again, then the same sets plus
    reglas_reexaminadas.json). Never for a characterization lot (its context
    is the code it characterizes)."""
    from pilot.orchestrator import lot_split
    if lot.get("lot_kind") == "CHARACTERIZATION" or lot_split.REFERENCES_KEY in lot:
        return []
    screen = [lot_split.reference_candidates(n) for n in (1, 2)]
    if not lot.get(lot_split.REEXAMINED_KEY):
        return screen
    # CHG-1112: then also the text of the rules it examines again (its list
    # stays in the context), after the screen-wide material.
    again = lot_split.REFERENCE_MATERIAL[2]
    return screen + [[*names, again] for names in screen]


def _published_references(root: Path, run: str, lot: dict, binding: dict, completed: dict,
                          prefix: str, row: dict, lines: list[str]) -> dict | None:
    """CHG-1049 (CP3.6 and the CP3.4 net): the lot on ``root``'s main, read
    with the screen-wide material by exact reference; the first set that fits."""
    from pilot.orchestrator import lot_split
    integrated = set(completed)
    for material in reference_options(lot):
        with snapshot(root) as tree:
            template = json.loads((Path(tree) / binding["template_path"]).read_text("utf-8"))
            trial = measure(tree, run, dict(lot, **{lot_split.REFERENCES_KEY: material}),
                            binding["task_name"], template, integrated=integrated)
        lines.append(line(f"{prefix}:REFERENCES:" + "+".join(material), trial))
        if trial["verdict"] == FITS:
            lines.append(f"{prefix}:REFERENCES:{lot['id']}:OK:" + "+".join(material))
            return {"verdict": "REFERENCES", "row": row, "lines": lines + [f"API_CALLS:{prefix}:0"],
                    "entry": lot_split.reference_entry(lot["id"], material, line(prefix, row))}
    lines.append(f"{prefix}:REFERENCES:{lot['id']}:NO_CABE")
    return None


def cp36_line(root: Path, run: str, lot: dict, binding: dict, integrated: set[str]) -> list[str]:
    """CP3.6, just before it opens the exam request of a lot: the lot measured
    on current main (exact once its dependencies are integrated)."""
    policy()
    with snapshot(root) as tree:
        template = json.loads((Path(tree) / binding["template_path"]).read_text("utf-8"))
        row = measure(tree, run, lot, binding["task_name"], template, integrated=integrated)
    return [line("CP36_CONTEXT_FIT", row), "API_CALLS:CP36_CONTEXT_FIT:0"]


def _commit_tree(tree: Path, message: str) -> None:
    """Commit what was written in a snapshot clone and point its main there,
    as ``snapshot`` does (CP3.4 measures a committed base main contains)."""
    _git(tree, "add", "--all")
    _git(tree, "-c", "user.name=context-fit", "-c", "user.email=context-fit@invalid",
         "-c", "commit.gpgsign=false", "commit", "--quiet", "--no-verify",
         "--allow-empty", "-m", message)
    measured = _git(tree, "rev-parse", "HEAD")
    for ref in ("refs/heads/main", "refs/remotes/origin/main"):
        _git(tree, "update-ref", ref, measured)


def published_split(root: Path, run: str, lot: dict, binding: dict, completed: dict,
                    prefix: str = "CP36_CONTEXT_FIT") -> dict:
    """CHG-1048 (ENFORCED request, a PUBLISHED plan): the lot measured exactly
    on ``root``'s main with its integrated dependencies (``completed``). When
    it does not fit, the fewest parts that all fit, each one measured on a
    disposable clone where the split plan (pending_plan_refresh.split, parts
    after the first at the end of the plan) is committed; a part whose
    predecessor part is not integrated is a lower bound, as in T7.

    {"verdict": FITS | UNMEASURED | "SPLIT" | "INSUFFICIENT", "lines": [...],
     "entry": the split (SPLIT), "reason": NO_DIVISIBLE | NINGUN_REPARTO_CABE}.
    Nothing is written to ``root``. API: no call."""
    from pilot.orchestrator import lot_split
    from pilot.orchestrator.pending_plan_refresh import split as plan_split, PlanRefreshBlocked
    from pilot.ux import visual_lot, visual_spec
    policy()
    integrated = set(completed)
    with snapshot(root) as tree:
        template = json.loads((Path(tree) / binding["template_path"]).read_text("utf-8"))
        row = measure(tree, run, lot, binding["task_name"], template, integrated=integrated)
    lines = [line(prefix, row)]
    if row["verdict"] != EXCEEDS:
        return {"verdict": row["verdict"], "lines": lines + [f"API_CALLS:{prefix}:0"]}
    visual = visual_lot.binding(Path(root), run)
    if not lot_split.splittable(lot, visual):
        lines.append(f"{prefix}:SPLIT:{lot['id']}:NO_DIVISIBLE")
        found = _published_references(root, run, lot, binding, completed, prefix, row, lines)
        if found is not None:
            return found
        return {"verdict": "INSUFFICIENT", "reason": "NO_DIVISIBLE", "row": row,
                "lines": lines + [f"API_CALLS:{prefix}:0"]}
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", run, root=Path(root))
    package = json.loads((folder / "analysis.json").read_text("utf-8"))
    ficha = Path(root) / Path(visual["path"]).parent
    spec = visual_spec.load(ficha / visual_spec.SPEC_FILE)
    suite = json.loads((Path(root) / visual["path"]).read_text("utf-8"))
    contract = json.loads((ficha / "screen_contract.json").read_text("utf-8")).get("contract") or {}
    for k in range(2, min(len(lot_split.components(spec)), lot_split.MAX_PARTS) + 1):
        parts = lot_split.candidate(lot, k, package=package, contract=contract, spec=spec, suite=suite)
        if parts is None:
            lines.append(f"{prefix}:SPLIT:{lot['id']}:K{k}:SIN_PARTICION_VALIDA")
            continue
        entry = lot_split.split_entry(lot, parts, line(prefix, row), append=True)
        with snapshot(root) as tree:
            try:
                plan_split(Path(tree), run, completed, entry)
            except PlanRefreshBlocked as exc:
                lines.append(f"{prefix}:SPLIT:{lot['id']}:K{k}:{str(exc)[:80]}")
                continue
            lots = json.loads((storage_path("requests_root", run, root=Path(tree))
                               / "lots.json").read_text("utf-8"))
            plans = [storage_path("requests_root", run, root=Path(tree)) / "chain_plan.json",
                     storage_path("chain_plans_root", root=Path(tree)) / (run + ".json")]
            chain = json.loads(next(p for p in plans if p.is_file()).read_text("utf-8"))
            ids = {p["id"] for p in parts}
            # What a part's earlier parts will write, still empty (LOWER_BOUND).
            for rel in sorted({path for part in lots["lots"] if part["id"] in ids
                               for path in pending_writes(part, lots, integrated)}):
                target = Path(tree) / rel
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(b"")
            _commit_tree(Path(tree), "context-fit: split plan of the measured tree")
            bindings = {b["lot_id"]: b for b in chain["bindings"]}
            measured = {}
            for part in lots["lots"]:
                if part["id"] in ids:
                    tb = bindings[part["id"]]
                    tpl = json.loads((Path(tree) / tb["template_path"]).read_text("utf-8"))
                    measured[part["id"]] = measure(tree, run, part, tb["task_name"], tpl,
                                                   integrated=integrated)
        lines += [line(f"{prefix}:SPLIT:K{k}", r) for r in measured.values()]
        if len(measured) == len(parts) and all(r["verdict"] == FITS for r in measured.values()):
            lines.append(f"{prefix}:SPLIT:{lot['id']}:OK:" + ",".join(
                f"{p['id']}={'+'.join(p['components'])}" for p in parts))
            return {"verdict": "SPLIT", "entry": entry, "row": row,
                    "lines": lines + [f"API_CALLS:{prefix}:0"]}
    lines.append(f"{prefix}:SPLIT:{lot['id']}:NINGUN_REPARTO_CABE")
    found = _published_references(root, run, lot, binding, completed, prefix, row, lines)
    if found is not None:
        return found
    return {"verdict": "INSUFFICIENT", "reason": "NINGUN_REPARTO_CABE", "row": row,
            "lines": lines + [f"API_CALLS:{prefix}:0"]}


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
    # T7 writes the chain plan to the chain plans root; a published request
    # also keeps it in its folder.
    stored = [storage_path("chain_plans_root", root=a.root) / (a.run + ".json"),
              folder / "chain_plan.json"]
    chain = json.loads(next(p for p in stored if p.is_file()).read_text("utf-8"))
    for text in t7_report(a.root, a.run, lots, chain):
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
