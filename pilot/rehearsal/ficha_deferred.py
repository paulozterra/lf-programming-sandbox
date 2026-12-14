#!/usr/bin/env python3
"""Owner decision 14/12/2026: rehearse deferred ficha items with real cases.

    ficha_deferred.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Everything
happens in a disposable shared clone of the tree (never in the tree; removed
afterwards), whose origin/main is the fixture's main on both sides (hermetic,
CHG-0953). The ficha variants exist only in that clone (re-pinned and
committed there); no ficha of the repository changes. No exam, oracle, secret,
network or GitHub call.

historical  req-1201 as it was admitted: the side's code over a worktree of
            its admission commit regenerates its analysis.json without the
            gate (PG-06 / auto-integration) byte for byte.
clear       req-1201's text (``sbx_colab_list``, no deferral) as a NEW request:
            not stopped, READY_CANDIDATE, no deferred item.
incoherent  req-1323's ficha deferring the second factor (MFA) but keeping its
            response: BLOQUEA (the response exists only because of MFA).
deferred    the same ficha deferring MFA, its state and its response: the MFA
            gap no longer stops the request, the lockout still does (its value
            is pending); the PG-10 packet lists MFA as DIFERIDO.
resolved    the same deferral with the lockout and the test account resolved
            (synthetic, in the clone): READY_CANDIDATE, no lot carries MFA, the
            lot plan, the examiner brief and the builder material list MFA as
            deferred, and the derivation control blocks an exam case citing it.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = json.loads((HERE / "fixtures" / "ficha_deferred" / "cases.json").read_text("utf-8"))


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fd = _load("_lf_ficha_decision", "ficha_decision.py")        # clone, commit, T7 helpers (CHG-0952)
tp = _load("_lf_technical_profile", "technical_profile.py")  # historical regeneration (CHG-0954)
git, commit, clone, t7, packet = fd.git, fd.commit, fd.clone, fd.t7, fd.packet
ADMITTED = ("analysis.json", "state.json", "lots.json")

PROBE = r"""
import json, sys
from pathlib import Path
root, slug, case = Path(sys.argv[1]), sys.argv[2], json.loads(sys.argv[3])
sys.path[:0] = [str(root), str(root / "pilot/worker_v08")]
from pilot.config.project_config import storage_path
folder = storage_path("requests_root", root=root) / slug
facts = {}
lots = json.loads((folder / "lots.json").read_text("utf-8")) if (folder / "lots.json").is_file() else None
facts["lots_deferred"] = ([d["code"] for d in lots.get("deferred", [])] if lots else "NO_LOTS")
try:
    from pilot.orchestrator import examiner_brief as eb
    deferred = eb.deferred_for(folder) if hasattr(eb, "deferred_for") else "ABSENT"
    facts["brief_deferred"] = [d["code"] for d in deferred] if isinstance(deferred, list) else deferred
    if isinstance(deferred, list) and lots and lots.get("lots"):
        lot = lots["lots"][0]
        stub = {"task": "ensayo", "area": lot.get("area"), "request": slug, "lot": lot.get("id"),
                "base_head_sha": "main actual", "issue": None, "depends_on": [], "write_paths": [],
                "objective": "", "rules": {}, "undefined": {"status": "OK", "gaps": []},
                "visible_acceptance_commands": [], "context_files": {}, "existing_write_path_content": {},
                "publish": {"command": [], "branch": "", "paths": []}, "deferred": deferred}
        facts["brief_md_out_of_scope"] = "Fuera de alcance (diferido): no se examina" in eb.render_md(stub)
except Exception as exc:
    facts["brief_deferred"] = "ERROR:" + type(exc).__name__
try:
    import exam_derivation as ed
    area = lots["lots"][0].get("area") if lots and lots.get("lots") else None
    context = ed.request_context(root, slug, area)
    failures = ed.validate({"MFA": case}, {"MFA": case["trace"].partition(":")[0]},
                           lot_rules=set(), request=slug, public_path=lambda v: False, **context)
    facts["derivation_mfa_case"] = failures
except Exception as exc:
    facts["derivation_mfa_case"] = "ERROR:" + type(exc).__name__
try:
    import business_context as bc
    if hasattr(bc, "deferred_material"):
        package = json.loads((folder / "analysis.json").read_text("utf-8"))
        made = bc.deferred_material(package, slug, "BACKEND")
        facts["builder_deferred"] = ([r["code"] for r in made["no_implementar_en_este_pedido"]]
                                     if made else None)
    else:
        facts["builder_deferred"] = "ABSENT"
except Exception as exc:
    facts["builder_deferred"] = "ERROR:" + type(exc).__name__
print(json.dumps(facts))
"""


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def repin(folder: Path) -> None:
    pin_file = folder / "SOURCE_PIN.json"
    pin = json.loads(pin_file.read_text("utf-8"))
    for row in pin["files"]:
        row["sha256"] = hashlib.sha256((folder / row["file"]).read_bytes()).hexdigest()
    write_json(pin_file, pin)


def defer(repo: Path, leaves_kept=()) -> None:
    """The deferral of SPEC in the clone's ficha (some leaves kept back)."""
    folder = repo / SPEC["fixture"]
    entry = json.loads(json.dumps(SPEC["deferral"]))
    for kind in leaves_kept:
        entry["leaves_out"].pop(kind, None)
    asof = json.loads((folder / "decision_asof.json").read_text("utf-8"))
    asof["deferred"] = [entry]
    write_json(folder / "decision_asof.json", asof)
    repin(folder)
    commit(repo, "ensayo huecos diferidos: la ficha difiere el segundo factor (solo en el clon)")


def resolve(repo: Path) -> None:
    """The lockout values and the test account's password mechanism,
    synthetic, in the clone only (what still stops the request)."""
    spec, folder = SPEC["resolve"], repo / SPEC["fixture"]
    policies = json.loads((folder / "policies.json").read_text("utf-8"))
    hits = [p for p in policies["policy_objects"] if p.get("policy_code") == spec["policy_code"]]
    if len(hits) != 1:
        raise ValueError("REHEARSAL_DEFERRED_POLICY_NOT_FOUND")
    hits[0]["parameters"].update(spec["parameters"])
    write_json(folder / "policies.json", policies)
    for name, key, field in (("effective_rules.json", "rules", "config"),
                             ("direct_rules.json", "valor_config", "valor_config")):
        doc = json.loads((folder / name).read_text("utf-8"))
        rows = [r for r in doc[key] if r.get("code") == spec["accounts_rule"]]
        if len(rows) != 1:
            raise ValueError("REHEARSAL_DEFERRED_ACCOUNTS_NOT_FOUND")
        for seed in rows[0][field]["schema"]["seed"]:
            seed.setdefault(spec["seed_key"], spec["seed_value"])
        write_json(folder / name, doc)
    repin(folder)
    commit(repo, "ensayo huecos diferidos: PR que resuelve el bloqueo y la cuenta de prueba (solo en el clon)")


def analysis(folder: Path) -> dict | None:
    file = folder / "analysis.json"
    return json.loads(file.read_text("utf-8")) if file.is_file() else None


def has_mfa(value) -> bool:
    text = json.dumps(value, ensure_ascii=False)
    return any(re.search(r"(?<![A-Za-z0-9_-])" + re.escape(t) + r"(?![A-Za-z0-9_-])", text)
               for t in SPEC["mfa_tokens"])


def new_request(repo: Path, key: str, source: str, packets: Path, gaps: Path) -> dict:
    case = {"source_request": source, "slug": SPEC["slugs"][key]}
    folder = fd.request(repo, case)
    run = t7(repo, case["slug"], packets, gaps)
    doc = packet(packets, case["slug"])
    package = analysis(folder)
    decisions = [d["code"] for d in doc.get("decisions", [])] if doc and doc.get("decisions") else []
    gaps_report = gaps / f"{case['slug']}.json"
    notice = json.loads(gaps_report.read_text("utf-8")) if gaps_report.is_file() else {}
    return {
        "folder": folder,
        f"{key}_rc": run["rc"], f"{key}_blocked": run["blocked"],
        f"{key}_decision_stop": run["decision_stop"],
        f"{key}_admitted": any((folder / n).exists() for n in ADMITTED),
        f"{key}_packet_status": doc.get("status") if doc else None,
        f"{key}_decisions": decisions,
        f"{key}_mfa_decisions": [c for c in decisions if has_mfa(c)],
        f"{key}_lots_planned": doc.get("lots_planned") if doc and "lots_planned" in doc else None,
        f"{key}_packet_deferred": ([d["code"] for d in doc.get("deferred", [])]
                                   if doc and doc.get("status") == "REQUIRES_DECISION" else None),
        f"{key}_readiness": package.get("package_readiness_candidate") if package else None,
        f"{key}_deferred_items": ([d["code"] for d in package.get("deferred_items", [])]
                                  if package else None),
        f"{key}_requirements_with_mfa": (sorted(r["requirement_id"] for r in package.get("requirements", [])
                                                if has_mfa(r)) if package else None),
        f"{key}_notice_deferred": [d.get("code") for d in notice.get("deferred", [])],
    }


def probe(repo: Path, slug: str) -> dict:
    done = subprocess.run([sys.executable, "-c", PROBE, str(repo), slug, json.dumps(SPEC["exam_case"])],
                          cwd=repo, env=fd.clean_env(), capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"probe_error": done.stderr[-200:]}


def historical(repo: Path, work: Path) -> dict:
    """req-1201 regenerated without the gate at its admission commit, with the
    side's code (CHG-0954's procedure)."""
    hist = SPEC["historical"]
    folder = fd.requests_root(repo) / hist["request"]
    stored = (folder / "analysis.json").read_bytes()
    sources = sorted(set(re.findall(rb"github://([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@([0-9a-f]{40})/", stored)))
    admitted_at = sources[0][1].decode() if len(sources) == 1 else None
    if not admitted_at:
        return {"historical_a9_byte_identical": "AMBIGUOUS"}
    at = work / "admitted"
    git(repo, "worktree", "add", "-q", "--detach", str(at), admitted_at)
    tp.overlay(repo, at)
    url = git(repo, "remote", "get-url", "origin")
    git(repo, "remote", "set-url", "origin", "file:///nonexistent/" + sources[0][0].decode() + ".git")
    git(repo, "update-ref", "refs/remotes/origin/main", admitted_at)
    try:
        regenerated = tp.regenerate(at, hist["request"], folder / "request.md", work / "regen.json")
    finally:
        git(repo, "update-ref", "refs/remotes/origin/main", SPEC["main"])
        git(repo, "remote", "set-url", "origin", url)
    facts = {"historical_admission_commit": admitted_at,
             "historical_a9_byte_identical": (regenerated == stored if isinstance(regenerated, bytes)
                                              else regenerated)}
    git(repo, "worktree", "remove", "--force", str(at))
    return facts


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    facts: dict = {}
    with tempfile.TemporaryDirectory(prefix="lf-ficha-deferred-") as tmp:
        work = Path(tmp)
        repo = clone(tree, work)
        git(repo, "update-ref", "refs/remotes/origin/main", SPEC["main"])   # hermetic (CHG-0953)
        packets, gaps = work / "packets", work / "gaps"
        facts["module_present"] = (repo / "analysis/host/deferred_items.py").is_file()
        facts.update(historical(repo, work))
        # clear: a ficha without deferral, unchanged
        result = new_request(repo, "clear", SPEC["clear"]["source_request"], packets, gaps)
        result.pop("folder")
        facts.update(result)
        # incoherent: MFA deferred but its response kept
        defer(repo, SPEC["incoherent_leaves_kept"])
        result = new_request(repo, "incoherent", SPEC["source_request"], packets, gaps)
        result.pop("folder")
        facts.update(result)
        facts["incoherent_blocks_on_dependency"] = SPEC["incoherent_decision"] in facts["incoherent_decisions"]
        # deferred: MFA, its state and its response deferred; the lockout still pending
        defer(repo)
        result = new_request(repo, "deferred", SPEC["source_request"], packets, gaps)
        result.pop("folder")
        facts.update(result)
        facts["deferred_lockout_still_stops"] = SPEC["lockout_decision"] in facts["deferred_decisions"]
        # resolved: the lockout and the test account resolved in the clone
        resolve(repo)
        result = new_request(repo, "resolved", SPEC["source_request"], packets, gaps)
        folder = result.pop("folder")
        facts.update(result)
        lots = folder / "lots.json"
        plan = json.loads(lots.read_text("utf-8")) if lots.is_file() else None
        facts["resolved_lot_count"] = len(plan.get("lots", [])) if plan else 0
        facts["resolved_lots_with_mfa"] = ([lot.get("id") for lot in plan.get("lots", []) if has_mfa(lot)]
                                           if plan else None)
        facts.update({"resolved_" + k: v for k, v in probe(repo, SPEC["slugs"]["resolved"]).items()})
        shutil.rmtree(repo, ignore_errors=True)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_FICHA_DEFERRED_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_FICHA_DEFERRED_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
