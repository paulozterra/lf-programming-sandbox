#!/usr/bin/env python3
"""CHG-0893: rehearse the Worker context budget of a request's lots.

    context_budget.py <tree> <out.json> <token>...

<tree> is a worktree of the side to rehearse (its own code and files). Each
token is one of:

  req-N (any request folder)  every lot of the request, registered the way
      that tree's code registers it (persist=False, no holdout, no commit),
      with a stand-in EKB of fixed size, then measured by the vendored
      Worker's own build_model_context on a disposable commit of that tree;
  registered  every registered native task of the tree, measured by the
      vendored Worker on its own registration commit, plus the tree's
      emulation of that count when the tree has one.

Never reads exams, oracles or secrets, and never writes to the repository:
every commit is made in a disposable worktree that is removed afterwards.
The stand-in EKB has the size of the real one of req1226data1 (#1235):
STANDIN_ENTRIES entries; it is rendered by the tree's own route_ekb.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)
from types import SimpleNamespace

STANDIN_ENTRIES = {"codes": 10, "route_text": 6, "text_unfiltered": 8}
STANDIN_TEXT = 241
GENERATED = ".lf/worker-context/"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL).stdout.strip()


def load_tree(tree: Path) -> dict:
    for sub in ("", "pilot/orchestrator", "pilot/worker_v08", "pilot/ekb",
                "vendor/programming-agent/src"):
        path = str(tree / sub) if sub else str(tree)
        if path not in sys.path:
            sys.path.insert(0, path)
    from pilot.config.project_config import storage_path   # the tree's own storage layout
    import native_lot_registration as nlr
    import register_task_context as rtc
    import route_ekb
    from t4_admission import examinable_requirements
    from programming_agent_runner import worker_workspace
    return {"nlr": nlr, "rtc": rtc, "ekb": route_ekb, "requirements": examinable_requirements,
            "workspace": worker_workspace, "storage_path": storage_path}


def standin_result(area: str) -> dict:
    """A lookup result with fixed, clean, synthetic entries (no EKB text)."""
    sections = {}
    for key, count in STANDIN_ENTRIES.items():
        entries = []
        for n in range(1, count + 1):
            code = f"LF-ROUTE-ENSAYO-{key.upper().replace('_', '-')}-{n:02d}"
            filler = ("Texto de ensayo sin datos reales " * 8)[:STANDIN_TEXT]
            entries.append({"codigo": code, "titulo": f"Entrada de ensayo {n}",
                            "autoridad": "RECOMENDACION", "source_context": "LF_ROUTE_SANDBOX",
                            "severidad": "High", "frecuencia": count - n + 1, "categoria": "ENSAYO",
                            "patron": filler, "causa_raiz": filler, "prevencion": filler,
                            "validacion": filler})
        sections[key] = {"entries": entries, "redactions": 0, "dropped": 0,
                         "omitted": [], "omitted_other_context": 0}
    sections["codes"]["not_found"] = []
    return {"schema_version": "LF_ROUTE_EKB_LOT_LOOKUP_V1", "sections": sections,
            "queries": [{"id": "C", "section": "codes"}, {"id": "R", "section": "route_text"},
                        {"id": "T", "section": "text_unfiltered"}]}


def standin_found(mods: dict, area: str, skills: list) -> dict:
    ekb = mods["ekb"]
    profile = ekb.lot_profile(area, skills)
    return {"profile": profile, "codes": [], "terms": ["ensayo"], "cfg": ekb.load_config(),
            "result": standin_result(area), "skipped": None}


def standin_files(mods: dict, found: dict) -> tuple[bytes, bytes]:
    """The full stand-in EKB, rendered by the tree's own route_ekb functions."""
    ekb = mods["ekb"]
    raw = ekb.to_lot_markdown(found["result"]).encode("utf-8")
    manifest = ekb._manifest(found["profile"], found["codes"], found["terms"], cfg=found["cfg"],
                             result=found["result"], status="ADDED", reason=None, md=raw)
    return raw, manifest


def vendor_count(mods: dict, tree: Path, spec: dict, artifacts: dict[str, bytes],
                 commit: str | None = None) -> dict:
    """The vendored Worker's own build_model_context on a disposable commit."""
    workspace = mods["workspace"]
    with tempfile.TemporaryDirectory(prefix="ctx-budget-") as tmp:
        work = Path(tmp) / "w"
        git(tree, "worktree", "add", "--detach", str(work), commit or "HEAD")
        try:
            for rel, raw in artifacts.items():
                target = work / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(raw)
            if artifacts:
                git(work, "add", "--", *sorted(artifacts))
                git(work, "-c", "user.name=rehearsal", "-c", "user.email=rehearsal@invalid.local",
                    "commit", "--quiet", "--no-gpg-sign", "--no-verify", "-m", "rehearsal context")
            patterns = tuple(spec["context_path_patterns"])
            unbounded = workspace.build_model_context(
                work, SimpleNamespace(context_path_patterns=patterns, max_context_bytes=2_000_000))
            payload = sum(len(f["path"].encode("utf-8")) + len(f["content"].encode("utf-8"))
                          for f in unbounded["files"] if not f["binary"])
            payload += sum(len(f["path"].encode("utf-8")) + (work / f["path"]).stat().st_size
                           for f in unbounded["files"] if f["binary"])
            try:
                workspace.build_model_context(work, SimpleNamespace(
                    context_path_patterns=patterns, max_context_bytes=spec["max_context_bytes"]))
                verdict = "OK"
            except workspace.WorkspaceError as exc:
                verdict = str(exc).split(":", 1)[0]
            files = sorted(([len(f["path"].encode("utf-8")) + len(
                (f["content"] or "").encode("utf-8")), f["path"]] for f in unbounded["files"]),
                reverse=True)
            emulated = None
            if hasattr(mods["nlr"], "worker_context_bytes"):
                emulated = mods["nlr"].worker_context_bytes(work, spec, {})
            return {"payload": payload, "verdict": verdict, "files": files, "emulated": emulated}
        finally:
            git(tree, "worktree", "remove", "--force", str(work))


def digest_generated(artifacts: dict[str, bytes]) -> str:
    rows = sorted((p, hashlib.sha256(raw).hexdigest()) for p, raw in artifacts.items())
    return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()


def register_side(mods: dict, tree: Path, folder: Path, lot: dict, task: str,
                  template: dict) -> tuple[dict | None, dict, dict]:
    """The tree's own registration (CHG-0893 flow, or the earlier one)."""
    nlr, rtc = mods["nlr"], mods["rtc"]
    paths = sorted(template["task_spec"]["write_path_patterns"])
    info: dict = {}
    if hasattr(nlr, "lot_context_registration"):
        info["flow"] = "CHG0893_FIT"
        lookup = lambda area, artifacts, name, lot_paths: standin_found(  # noqa: E731
            mods, area, nlr._lot_skills(artifacts, name))
        try:
            output, artifacts, statuses = nlr.lot_context_registration(
                tree, folder, lot, paths, task, template, route_identity.PROJECT_REF, ekb_lookup=lookup)
            info.update(statuses)
            info["registration"] = "OK"
            return output, artifacts, info
        except (nlr.NativeLotBlocked, rtc.ContextBlocked) as exc:
            info["registration"] = str(exc)
            return None, {}, info
    # Before CHG-0893: register, add the full EKB, register again; the only
    # check is register()'s own estimate.
    info["flow"] = "LEGACY"
    budget = template["task_spec"].get("max_context_bytes", 240000)
    requirements = mods["requirements"](lot)
    try:
        output, artifacts = rtc.register(
            template, project=route_identity.PROJECT_REF, area=lot["area"], lot_paths=paths, task_name=task,
            budget=budget, root=tree, persist=False, requirement_ids=requirements)
        skills = [s.get("code") for s in json.loads(
            artifacts[f"{GENERATED}{task}/receipt.json"]).get("skills", [])]
        raw, manifest = standin_files(mods, standin_found(mods, lot["area"], skills))
        info["route_ekb"] = "EKB_CONTEXT_ADDED:" + str(sum(STANDIN_ENTRIES.values()))
        output, artifacts = rtc.register(
            template, project=route_identity.PROJECT_REF, area=lot["area"], lot_paths=paths, task_name=task,
            budget=budget, root=tree, persist=False, requirement_ids=requirements,
            ekb_markdown=raw, ekb_manifest=manifest)
        info["registration"] = "OK"
        return output, artifacts, info
    except rtc.ContextBlocked as exc:
        info["registration"] = str(exc)
        return None, {}, info


def request_rows(mods: dict, tree: Path, request: str) -> list[dict]:
    folder = mods["storage_path"]("requests_root", request, root=tree)
    lots = json.loads((folder / "lots.json").read_text("utf-8"))
    plan = json.loads((folder / "chain_plan.json").read_text("utf-8"))
    # The registration's base must be on main (lot_preflight.base_tree): the
    # main commit this tree starts from. A branch changing only route code
    # keeps every context file of that commit.
    head = git(tree, "merge-base", "HEAD", "refs/remotes/origin/main")
    rows = []
    for binding in plan["bindings"]:
        task = binding["task_name"]
        lot = next(x for x in lots["lots"] if x["id"] == binding["lot_id"])
        template = copy.deepcopy(json.loads((tree / binding["template_path"]).read_text("utf-8")))
        template["task_spec"]["base_head_sha"] = head
        row = {"request": request, "task": task, "lot_id": lot["id"], "area": lot["area"],
               "max_context_bytes": template["task_spec"]["max_context_bytes"]}
        output, artifacts, info = register_side(mods, tree, folder, lot, task, template)
        row.update(info)
        if output is not None:
            spec = output["task_spec"]
            measured = vendor_count(mods, tree, spec, artifacts)
            ekb_paths = {f"{GENERATED}{task}/ekb.md", f"{GENERATED}{task}/ekb_manifest.json"}
            row.update(vendor_payload=measured["payload"], vendor_verdict=measured["verdict"],
                       emulated=measured["emulated"], files=measured["files"],
                       ekb_bytes=sum(len(v) for k, v in artifacts.items() if k in ekb_paths),
                       generated_without_ekb_sha256=digest_generated(
                           {k: v for k, v in artifacts.items()
                            if k not in ekb_paths and not k.endswith("/receipt.json")}),
                       context_path_patterns=sorted(spec["context_path_patterns"]))
        rows.append(row)
    return rows


def registered_rows(mods: dict, tree: Path) -> list[dict]:
    rows = []
    for path in sorted(mods["storage_path"]("registrations_root", root=tree).glob("*.json")):
        record = json.loads(path.read_text("utf-8"))
        spec = record.get("task_spec", record)
        base = spec.get("base_head_sha")
        row = {"task": path.stem, "max_context_bytes": spec.get("max_context_bytes")}
        if not isinstance(base, str) or len(base) != 40:
            row["registration"] = "NO_BASE"
            rows.append(row)
            continue
        try:
            measured = vendor_count(mods, tree, spec, {}, commit=base)
        except subprocess.CalledProcessError:
            row["registration"] = "BASE_NOT_IN_REPO"
            rows.append(row)
            continue
        row.update(registration="OK", vendor_payload=measured["payload"],
                   vendor_verdict=measured["verdict"], emulated=measured["emulated"])
        rows.append(row)
    return rows


def main(argv: list[str]) -> int:
    tree, out, tokens = Path(argv[0]).resolve(), Path(argv[1]), argv[2:]
    mods = load_tree(tree)
    rows = []
    for token in tokens:
        rows += registered_rows(mods, tree) if token == "registered" else request_rows(mods, tree, token)
    live = [r for r in rows if "request" in r]
    old = [r for r in rows if "request" not in r]
    over = sorted(r["task"] for r in live
                  if r.get("registration") != "OK" or r.get("vendor_verdict") != "OK")
    facts = {"status": "REHEARSAL_CONTEXT_DONE", "lots_count": len(live),
             "lots_over_budget": over, "all_fit": not over and bool(live),
             "max_payload": max([r.get("vendor_payload") or 0 for r in live] or [0]),
             "trimmed": sorted(r["task"] for r in live
                               if str(r.get("route_ekb", "")).startswith("EKB_CONTEXT_TRIMMED")),
             "registered_count": len([r for r in old if r.get("registration") == "OK"]),
             "registered_over_budget": len([r for r in old if r.get("registration") == "OK"
                                            and r.get("vendor_verdict") != "OK"]),
             "emulation_mismatch": len([r for r in rows if r.get("emulated") is not None
                                        and r.get("vendor_payload") is not None
                                        and r["emulated"] != r["vendor_payload"]])}
    out.write_text(json.dumps({"status": facts["status"], "rows": rows, "facts": facts},
                              ensure_ascii=False, sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
