#!/usr/bin/env python3
"""CHG-1110 (owner decision 21/12/2026): Policy C integrates a request's
closure on its own, without waiting for the owner's label.

Three bot draft families close a request, in this order:

    lf/evidence/<req>-<sha12>        CP3.7 H_REPORT and per-lot evidence
    lf/chain-complete/<req>-<sha12>  CP3.6 CHAIN_COMPLETE_CANDIDATE state.json
                                     (and the H_REPORT re-rendered with it)
    lf/deploy-package/<req>-<sha12>  CHG-1103 deployment package of the
                                     request T9 closed

``verify`` is the gate Policy C (auto_integrate.evaluate_one) runs before it
labels one of them. Everything is recomputed with TRUSTED main code on the
trusted main checkout; the PR is only read as blobs at its exact head, never
checked out or executed:

* every lot of the request was integrated by the Train: the implemented
  registry on main records all of them (read first, without API calls) and
  the first-parent history (chain_lots.first_parent_merges + completed_lots,
  the proof CP3.6 uses) proves exactly those merges;
* evidence: each record passes the CP3.7 envelope check for its lot and
  merge, with the changed paths of that merge, and the H_REPORT is byte for
  byte the one shared report T9 verifies (request_finalize.verified_report,
  pg37_evidence.closure_report, CHG-1043);
* chain-complete: the evidence is already on main (evidence first); the
  state.json is byte for byte CP3.6's regeneration on main
  (complete_candidate_state with its rule and visual ledgers), no rule of the
  ledger is pending, and with it T9's terminal_outcome is
  CHAIN_COMPLETE_VERIFIED;
* deploy-package: the request is closed (issue closed by T9) and complete on
  main; the package's commit is an ancestor of main where the request was
  already complete, its cited CI run is the green main CI of that commit,
  and generate_package.build at that commit (same CI run and generated_at)
  renders the same bytes (package_sha256 included); package_v2 validates it;
* the PR touches only its own paths (the request files, its CHG and
  CAMBIOS.md; the package file alone for deploy), and the request is open
  and current (D22, checked by Policy C's lifecycle guard).

A failed condition blocks with a CLOSURE_* / DEPLOY_* code. Except the
waiting codes (WAIT: the next event resolves them by itself), Policy C says it
once on the request's issue (``notify``). The owner can still label by hand.
Informative evidence states (BLOCKED_EVIDENCE_INCOMPLETE and the like in a
record or the report) never block: only the envelope and the bytes do.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[0] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[1]

# (kind, prefix, pattern): appended to auto_integrate.BRANCH_RULES.
FAMILIES = (
    ("evidence", "lf/evidence/", r"lf/evidence/req-[1-9][0-9]{0,6}-[0-9a-f]{12}"),
    ("chain-complete", "lf/chain-complete/", r"lf/chain-complete/req-[1-9][0-9]{0,6}-[0-9a-f]{12}"),
    ("deploy-package", "lf/deploy-package/", r"lf/deploy-package/req-[1-9][0-9]{0,6}-[0-9a-f]{12}"),
)
KINDS = frozenset(kind for kind, _, _ in FAMILIES)
BRANCH = re.compile(r"lf/(evidence|chain-complete|deploy-package)/(req-[1-9][0-9]{0,6})-([0-9a-f]{12})")
SHA = re.compile(r"[0-9a-f]{40}\Z")
CHG_PATH = re.compile(r"standards/changes/(CHG-[0-9]{4,})[.]json")
CAMBIOS = "standards/CAMBIOS.md"
CI_RUN = re.compile(r"https://github[.]com/([^/]+/[^/]+)/actions/runs/([1-9][0-9]{0,18})")
COMPLETE = "CHAIN_COMPLETE_VERIFIED"
# Resolved by the next event on their own (a Train merge, T9, the registry
# draft); never commented on the request.
WAIT = frozenset({"CLOSURE_LOTS_PENDING", "CLOSURE_EVIDENCE_PENDING",
                  "CLOSURE_REQUEST_NOT_CLOSED"})
MARKER = "<!-- LF_CLOSURE_AUTO:{pr}:{head}:{code} -->"
EXPLAIN = {
    "CLOSURE_PATH_NOT_ALLOWED": "toca rutas fuera de las suyas (archivos del pedido, su CHG y CAMBIOS.md; "
                                "solo el paquete en un PR de despliegue)",
    "CLOSURE_CHG_INVALID": "su CHG no es nueva o no declara exactamente las rutas del PR",
    "CLOSURE_PLAN_UNRESOLVED": "no se pudo leer el plan del pedido en main",
    "CLOSURE_LOTS_NOT_INTEGRATED": "el registro da todos los lotes por integrados, pero la historia "
                                   "first-parent de main no prueba un merge del Train para cada uno",
    "CLOSURE_REGISTRY_DRIFT": "el registro de implementados de main no coincide con los merges del Train",
    "CLOSURE_EVIDENCE_PATH_INVALID": "una evidencia no corresponde a un lote integrado o ya está en main",
    "CLOSURE_EVIDENCE_INVALID": "una evidencia no pasa el control de CP3.7 (sobre, merge o rutas cambiadas)",
    "CLOSURE_EVIDENCE_INCOMPLETE": "con este PR, main no tendría la evidencia de todos los lotes",
    "CLOSURE_REPORT_DRIFT": "el H_REPORT no es el que genera closure_report con los datos de main",
    "CLOSURE_STATE_DRIFT": "el state.json no es el que regenera CP3.6 sobre main",
    "CLOSURE_STAGE_INVALID": "el pedido no está en una etapa que pueda cerrarse",
    "CLOSURE_LEDGER_PENDING": "el libro de reglas tiene reglas pendientes al cierre",
    "CLOSURE_LEDGER_UNRESOLVED": "no se pudo regenerar el libro de reglas o el visual de cierre",
    "CLOSURE_NOT_VERIFIED": "con este PR, T9 no verifica el pedido como CHAIN_COMPLETE_VERIFIED",
    "DEPLOY_PACKAGE_DUPLICATE": "el pedido ya tiene paquete de despliegue en main",
    "DEPLOY_COMMIT_INVALID": "el commit del paquete no es un commit de main donde el pedido ya estaba completo",
    "DEPLOY_CI_RUN_INVALID": "la corrida de CI citada no es el CI verde de main en ese commit",
    "DEPLOY_PACKAGE_INVALID": "el paquete no es válido (package_v2)",
    "DEPLOY_PACKAGE_DRIFT": "el paquete no es el que genera generate_package.py en ese commit "
                            "(package_sha256 incluido)",
}


class ClosureBlocked(ValueError):
    """A closure PR Policy C does not integrate; str() is CODE[:detail]."""

    @property
    def code(self) -> str:
        return str(self).split(":", 1)[0]


def block(code: str, detail: str = ""):
    raise ClosureBlocked(code + (":" + detail[:160] if detail else ""))


def identity(branch: str) -> tuple[str, str, str]:
    """(kind, req-N, sha12) of a closure branch."""
    match = BRANCH.fullmatch(branch) if isinstance(branch, str) else None
    if match is None:
        block("CLOSURE_PATH_NOT_ALLOWED", "branch")
    return match.group(1), match.group(2), match.group(3)


def requests_root(root: Path = ROOT) -> str:
    from pilot.config.project_config import storage
    return storage(root=root)["requests_root"].rstrip("/")


def split_paths(branch: str, paths: list[str], *, root: Path = ROOT) -> tuple[dict, str | None]:
    """Pure path gate: ({request file: role}, CHG path or None)."""
    kind, slug, sha12 = identity(branch)
    if not isinstance(paths, list) or not paths or len(set(paths)) != len(paths):
        block("CLOSURE_PATH_NOT_ALLOWED")
    if kind == "deploy-package":
        from pilot.deploy.generate_package import PACKAGES_DIR
        if paths != [f"{PACKAGES_DIR}/{slug}-{sha12}.json"]:
            block("CLOSURE_PATH_NOT_ALLOWED")
        return {paths[0]: "package"}, None
    folder = requests_root(root) + "/" + slug + "/"
    evidence = re.compile(re.escape(folder) + r"evidence/([A-Za-z0-9_-]+)-([0-9a-f]{12})[.]json")
    roles, changes = {}, []
    for path in paths:
        if kind == "evidence" and evidence.fullmatch(path):
            roles[path] = "evidence"
        elif path == folder + "H_REPORT.md":
            roles[path] = "report"
        elif kind == "chain-complete" and path == folder + "state.json":
            roles[path] = "state"
        elif CHG_PATH.fullmatch(path):
            changes.append(path)
        elif path != CAMBIOS:
            block("CLOSURE_PATH_NOT_ALLOWED", path)
    needed = {"evidence": ("evidence", "report"), "chain-complete": ("state",)}[kind]
    if len(changes) != 1 or any(role not in roles.values() for role in needed):
        block("CLOSURE_PATH_NOT_ALLOWED")
    return roles, changes[0]


class Overlay:
    """Trusted main checkout with the PR's request blobs on top (read-only)."""

    def __init__(self, root: Path, files: dict[str, bytes]):
        from pilot.orchestrator.request_finalize import LocalView
        self.main, self.files = LocalView(root), dict(files)

    def read(self, path):
        return self.files[path] if path in self.files else self.main.read(path)


def _chain_lots(root: Path):
    """CP3.6's module, imported like request_lifecycle does (trusted main code).
    Its plans() reads its own ROOT: the trusted checkout Policy C runs from."""
    for entry in (str(ROOT), str(ROOT / "pilot" / "orchestrator")):
        if entry not in sys.path:
            sys.path.insert(0, entry)
    import chain_lots
    if Path(chain_lots.ROOT).resolve() != Path(root).resolve():
        block("CLOSURE_PLAN_UNRESOLVED", "root")
    return chain_lots


def first_parent_history(cl, root: Path, calls: list | None = None):
    """chain_lots.first_parent_merges, counting its GitHub reads (one
    pulls/N per Train merge of a native integration since the plan)."""
    def history(slug):
        original = cl.api

        def counted(path):
            if calls is not None:
                calls[0] += 1
            return original(path)
        cl.api = counted
        try:
            return cl.first_parent_merges(slug, root=root)
        finally:
            cl.api = original
    return history


def chain_proof(slug: str, *, root: Path = ROOT, history=None, calls: list | None = None) -> dict:
    """The request's plan and the Train merges of all its lots, by the
    first-parent history (CP3.6's own proof), matched by the registry."""
    from pilot.orchestrator import request_finalize as rf
    cl = _chain_lots(root)
    try:
        rows = [row for row in cl.plans() if row[0] == slug]
    except (cl.ChainBlocked, OSError, ValueError, KeyError, TypeError) as exc:
        block("CLOSURE_PLAN_UNRESOLVED", str(exc))
    if len(rows) != 1:
        block("CLOSURE_PLAN_UNRESOLVED", "no plan")
    _, lots, state, bindings = rows[0]
    ids = [lot["id"] for lot in lots["lots"]]
    # The registry first (local, no API call): while a lot is not recorded,
    # it is not integrated yet or its registry draft is pending. Both resolve
    # by themselves (a partial evidence draft is ordinary progress).
    try:
        planned, merged = rf.lot_registry(rf.LocalView(root), slug)
    except rf.FinalizationError:
        block("CLOSURE_REGISTRY_DRIFT")
    if planned is None or sorted(planned) != sorted(ids):
        block("CLOSURE_REGISTRY_DRIFT", "lots")
    if set(merged) != set(ids):
        block("CLOSURE_LOTS_PENDING", ",".join(lot for lot in ids if lot not in merged))
    try:
        merges = (history or first_parent_history(cl, root, calls))(slug)
        completed = cl.completed_lots(lots, bindings, merges)
    except (cl.ChainBlocked, OSError, ValueError, KeyError, TypeError) as exc:
        block("CLOSURE_LOTS_NOT_INTEGRATED", str(exc))
    missing = [lot for lot in ids if lot not in completed]
    if missing:
        block("CLOSURE_LOTS_NOT_INTEGRATED", ",".join(missing))
    expected = {lot: completed[lot]["merge_sha"] for lot in ids}
    if merged != expected:
        block("CLOSURE_REGISTRY_DRIFT")
    changed = {}
    for sha, _pr, paths in merges:
        changed[sha] = set(paths)
    return {"lots": lots, "state": state, "bindings": bindings, "completed": completed,
            "ids": ids, "merged": expected, "changed": changed}


def verify_evidence(slug: str, files: dict, roles: dict, proof: dict, *, root: Path = ROOT):
    from pilot.orchestrator import request_finalize as rf
    from pilot.orchestrator.pg37_evidence import canonical, validate_record
    main = rf.LocalView(root)
    lots = {lot["id"]: lot for lot in proof["lots"]["lots"]}
    name = re.compile(r".*/evidence/([A-Za-z0-9_-]+)-([0-9a-f]{12})[.]json")
    for path, role in roles.items():
        if role != "evidence":
            continue
        lot, sha12 = name.fullmatch(path).groups()
        sha = proof["merged"].get(lot)
        if sha is None or sha[:12] != sha12 or main.read(path) is not None:
            block("CLOSURE_EVIDENCE_PATH_INVALID", path)
        try:
            row = validate_record(json.loads(files[path]), slug, lot, sha)
        except (ValueError, TypeError):
            block("CLOSURE_EVIDENCE_INVALID", lot)
        scope = sorted(proof["changed"].get(sha, set()) & set(lots[lot]["write_paths"]))
        if row.get("changed_paths") != scope or files[path] != canonical(row) + b"\n":
            block("CLOSURE_EVIDENCE_INVALID", lot)
    overlay = Overlay(root, files)
    folder = requests_root(root) + "/" + slug
    absent = [lot for lot, sha in proof["merged"].items()
              if overlay.read(f"{folder}/evidence/{lot}-{sha[:12]}.json") is None]
    if absent:
        block("CLOSURE_EVIDENCE_INCOMPLETE", ",".join(absent))
    try:
        rf.verified_report(overlay, slug, proof["ids"], proof["merged"])
    except (rf.FinalizationError, ValueError, KeyError, TypeError):
        block("CLOSURE_REPORT_DRIFT")


def verify_chain_complete(slug: str, files: dict, roles: dict, proof: dict, *, root: Path = ROOT):
    from pilot.orchestrator import request_finalize as rf
    from pilot.orchestrator import rule_ledger
    cl = _chain_lots(root)
    main = rf.LocalView(root)
    folder = requests_root(root) + "/" + slug
    # Evidence first: the candidate integrates only over an evidence on main.
    if main.read(folder + "/H_REPORT.md") is None or any(
            main.read(f"{folder}/evidence/{lot}-{sha[:12]}.json") is None
            for lot, sha in proof["merged"].items()):
        block("CLOSURE_EVIDENCE_PENDING")
    state = proof["state"]
    if state.get("stage") not in ("LOTS_PLANNED", "BLOCKED"):
        block("CLOSURE_STAGE_INVALID", str(state.get("stage")))
    try:
        ledger = cl.closure_rule_ledger(slug, proof["completed"], root=root)
        visual = cl.closure_visual_ledger(slug, proof["lots"], proof["completed"], root=root)
    except (cl.ChainBlocked, OSError, ValueError, KeyError, TypeError) as exc:
        block("CLOSURE_LEDGER_UNRESOLVED", str(exc))
    if ledger is not None and ledger["closure_pending"]:
        block("CLOSURE_LEDGER_PENDING", ",".join(ledger["closure_pending"]))
    snap = rule_ledger.snapshot(ledger) if ledger is not None else None
    try:
        expected = cl.canonical(cl.complete_candidate_state(
            state, proof["completed"], proof["lots"], snap, visual))
    except (cl.ChainBlocked, ValueError, KeyError, TypeError):
        block("CLOSURE_STATE_DRIFT")
    if files[folder + "/state.json"] != expected:
        block("CLOSURE_STATE_DRIFT")
    # CP3.6 re-renders the report only when the state carries a ledger.
    if ("report" in roles.values()) != (snap is not None or visual is not None):
        block("CLOSURE_REPORT_DRIFT")
    try:
        outcome = rf.terminal_outcome(Overlay(root, files), slug)
    except (rf.FinalizationError, ValueError, KeyError, TypeError):
        block("CLOSURE_NOT_VERIFIED")
    if outcome is None or outcome["stage"] != COMPLETE or outcome["merged"] != proof["merged"]:
        block("CLOSURE_NOT_VERIFIED")


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise OSError("git " + args[0])
    return done.stdout


def verify_deploy(slug: str, sha12: str, raw: bytes, *, root: Path = ROOT,
                  issue_state=None, ci_run=None):
    """issue_state(number) -> 'open'|'closed'; ci_run(run_id) -> the run."""
    from pilot.deploy import generate_package as gp
    from pilot.deploy import package_v2
    from pilot.orchestrator import request_finalize as rf
    listing = _git(root, "ls-tree", "--name-only", "HEAD", gp.PACKAGES_DIR + "/").split()
    if any(Path(p).name.startswith(slug + "-") for p in listing):
        block("DEPLOY_PACKAGE_DUPLICATE")
    if issue_state(int(slug[4:])) != "closed":
        block("CLOSURE_REQUEST_NOT_CLOSED")
    try:
        outcome = rf.terminal_outcome(rf.LocalView(root), slug)
    except (rf.FinalizationError, ValueError, KeyError, TypeError):
        outcome = None
    if outcome is None or outcome["stage"] != COMPLETE:
        block("CLOSURE_NOT_VERIFIED")
    try:
        package = json.loads(raw)
        commit = package["identity"]["commit_sha"]
        quality = package["quality"]
        generated_at = package["identity"]["generated_at"]
    except (ValueError, KeyError, TypeError):
        block("DEPLOY_PACKAGE_INVALID")
    if (not isinstance(commit, str) or not SHA.fullmatch(commit) or commit[:12] != sha12
            or package["identity"].get("request") != slug
            or subprocess.run(["git", "merge-base", "--is-ancestor", commit, "HEAD"], cwd=root,
                              capture_output=True, timeout=120).returncode != 0):
        block("DEPLOY_COMMIT_INVALID")
    match = CI_RUN.fullmatch(str(quality.get("ci_run") or ""))
    if match is None or match.group(1) != gp.REPO or quality.get("ci_status") != "success":
        block("DEPLOY_CI_RUN_INVALID")
    run = ci_run(int(match.group(2)))
    if (not isinstance(run, dict) or run.get("id") != int(match.group(2))
            or run.get("status") != "completed" or run.get("conclusion") != "success"
            or str(run.get("path") or "").split("@")[0] != ".github/workflows/ci.yml"
            or run.get("event") != "push" or run.get("head_branch") != "main"
            or run.get("head_sha") != commit):
        block("DEPLOY_CI_RUN_INVALID")
    # Regenerate at the package's own commit, as deploy-package.yml did.
    with tempfile.TemporaryDirectory(prefix="lf-closure-deploy-") as temp:
        work = Path(temp) / "wt"
        _git(root, "worktree", "add", "--detach", "--quiet", str(work), commit)
        try:
            deploy = gp.deploy_section(work)
            complete = dict(gp.complete_requests(work)).get(slug)
            if deploy is None or complete is None:
                block("DEPLOY_COMMIT_INVALID", "request not complete at commit")
            try:
                expected = gp.build(work, slug, complete, deploy, commit,
                                    ci_run=quality["ci_run"], generated_at=generated_at)
            except (gp.GenerateError, OSError, ValueError, KeyError, TypeError):
                block("DEPLOY_PACKAGE_DRIFT")
            report = package_v2.validate(expected, deploy)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(work)], cwd=root,
                           capture_output=True, timeout=120)
    if not report["valid"]:
        block("DEPLOY_PACKAGE_INVALID", ",".join(report["errors"]))
    if (gp.render(expected) != raw
            or package["identity"].get("package_sha256") != package_v2.package_sha256(package)):
        block("DEPLOY_PACKAGE_DRIFT")


def verify_chg(path: str, raw: bytes, paths: list[str], *, root: Path = ROOT):
    """The bot's CHG (chain_lots.chg): new, named as its file, and declaring
    exactly the PR's paths."""
    ident = CHG_PATH.fullmatch(path).group(1)
    try:
        change = json.loads(raw)
    except ValueError:
        block("CLOSURE_CHG_INVALID")
    if (not isinstance(change, dict) or change.get("change_id") != ident
            or (root / path).exists()
            or (change.get("affected") or {}).get("paths") != sorted(paths)):
        block("CLOSURE_CHG_INVALID")


def verify(api, pr: dict, paths: list[str], kind: str, *, root: Path = ROOT,
           history=None, read=None, calls: list | None = None) -> dict:
    """Policy C's closure gate. ``api`` is auto_integrate.GitHub; ``read``
    (path, sha) -> bytes reads the PR's blobs (default: api contents)."""
    branch, head = pr["head"]["ref"], pr["head"]["sha"]
    found, slug, sha12 = identity(branch)
    if found != kind:
        block("CLOSURE_PATH_NOT_ALLOWED", "kind")
    roles, chg = split_paths(branch, paths, root=root)
    if read is None:
        from pilot.auto_integrate import _content
        read = lambda path, sha: _content(api, path, sha)  # noqa: E731
    if kind == "deploy-package":
        verify_deploy(slug, sha12, read(paths[0], head), root=root,
                      issue_state=lambda n: api.request("GET", f"/issues/{n}").get("state"),
                      ci_run=lambda run_id: api.request("GET", f"/actions/runs/{run_id}"))
        return {"kind": kind, "request": slug}
    # The lots first: a partial draft waits without reading any blob.
    proof = chain_proof(slug, root=root, history=history, calls=calls)
    verify_chg(chg, read(chg, head), paths, root=root)
    files = {path: read(path, head) for path in roles}
    if kind == "evidence":
        verify_evidence(slug, files, roles, proof, root=root)
    else:
        verify_chain_complete(slug, files, roles, proof, root=root)
    return {"kind": kind, "request": slug, "lots": len(proof["ids"])}


def notify(api, pr: dict, kind: str, reason: str) -> str:
    """Say once on the request's issue why Policy C did not integrate this
    closure PR (per PR head and code). Waiting codes are not commented."""
    code = reason.split(":", 1)[0]
    if code in WAIT or code not in EXPLAIN:
        return "NOT_NOTIFIED"
    _, slug, _ = identity(pr["head"]["ref"])
    number, head = int(slug[4:]), pr["head"]["sha"]
    marker = MARKER.format(pr=pr["number"], head=head[:12], code=code)
    rows = api.pages(f"/issues/{number}/comments", None)
    if any(isinstance(row, dict) and marker in str(row.get("body") or "")
           and (row.get("user") or {}).get("login") == route_identity.ACTIONS_BOT for row in rows):
        return "ALREADY_NOTIFIED"
    detail = reason.split(":", 1)[1] if ":" in reason else ""
    body = "\n".join([
        marker,
        f"Política C no integró el cierre #{pr['number']} ({kind}) en `{head[:12]}`: `{code}`"
        + (f" (`{detail}`)" if detail else "") + ".",
        f"Motivo: {EXPLAIN[code]}.",
        "Nada se integró. Si el borrador se regenera, Política C lo vuelve a evaluar; "
        "el owner puede etiquetarlo a mano (`ready-to-merge`) si lo revisa conforme (CHG-1110).",
    ])
    api.request("POST", f"/issues/{number}/comments", {"body": body})
    return "NOTIFIED"
