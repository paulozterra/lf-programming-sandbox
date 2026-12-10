#!/usr/bin/env python3
"""CHG-0915: rehearse "ficha lista para programar" with a synthetic ficha.

    ficha_readiness.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Everything
happens in a disposable shared clone of the tree (never in the tree; removed
afterwards). No exam, oracle, secret or network.

A (warning, CHG-0915)
  ficha    the login ficha with the full readiness extension declared and
           backed, except one button: the primary one (Acceder) has no
           behavior (fixtures/ficha_readiness/declared.json). Pinned again (SOURCE_PIN) and committed in the clone.
  T7       a synthetic request req-990014 (the text of req-1226) goes through
           the side's T7: it must not block; the side writes (or not)
           ficha_gaps.json and the notice report; the notice body lists the
           exact gap; the FRONTEND task-pack gets no_definido.json with it and
           the examiner brief lists it under "no lo examines".
  failure  the vocabulary is made unreadable and req-990015 goes through T7:
           it must still not block, and the report/notice say
           FICHA_REVISION_NO_DISPONIBLE.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SPEC = json.loads((Path(__file__).with_name("fixtures") / "ficha_readiness" / "declared.json")
                  .read_text("utf-8"))   # synthetic codes live in the fixture, not here (T2)
LOGIN = SPEC["fixture"]
SOURCE_REQUEST = SPEC["source_request"]   # its request text, read through the side's storage layout
VOCAB = "analysis/host/ficha_readiness_vocab_v1.json"
REQUEST, FAILING = "req-990014", "req-990015"
GAP = SPEC["expected_gap"]
T7_TIMEOUT = 540


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL).stdout.strip()


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=rehearsal", "-c", "user.email=rehearsal@invalid",
        "commit", "-q", "--no-verify", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def clean_env(extra: dict | None = None) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GH_", "GITHUB_", "LF_GH", "ACTIONS_", "PILOT_"))}
    env.update(extra or {})
    return env


def declared_login(contract: dict) -> dict:
    """The full readiness extension, every value backed; the primary button
    without behavior (fixtures/ficha_readiness/declared.json)."""
    ctx = contract["context"]
    rules = {"rule_refs": list(SPEC["interaction_rule_refs"])}
    decision = {"decision_ref": SPEC["decision_ref"]}
    for element in ctx["elements"]:
        interaction = SPEC["interaction_by_role"].get(element.get("role"))
        if interaction is not None:
            element["interaction"] = {**interaction, **rules}
    for error in contract["errors"]:
        error["action"] = {**SPEC["actions_by_error"][error["error_code"]], **decision}
    ctx["error_presentation"] = {**SPEC["error_presentation"], **decision}
    ctx["visible_states"] = [{"kind": k, "applies": False, **decision} for k in
                             ("EMPTY", "FIELD_ERROR", "GENERAL_ERROR", "LOCKED", "PROCESSING", "SUCCESS")]
    return contract


def pin(folder: Path) -> None:
    pin_file = folder / "SOURCE_PIN.json"
    data = json.loads(pin_file.read_text("utf-8"))
    for row in data["files"]:
        row["sha256"] = hashlib.sha256((folder / row["file"]).read_bytes()).hexdigest()
    pin_file.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")


def build(tree: Path, work: Path) -> Path:
    repo = work / "repo"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(tree), str(repo)],
                   check=True, capture_output=True, timeout=600, stdin=subprocess.DEVNULL)
    git(repo, "checkout", "-q", "--detach", git(tree, "rev-parse", "HEAD"))
    folder = repo / LOGIN
    screen = json.loads((folder / "screen_contract.json").read_text("utf-8"))
    screen["contract"] = declared_login(screen["contract"])
    (folder / "screen_contract.json").write_text(json.dumps(screen, ensure_ascii=False, indent=2) + "\n",
                                                  "utf-8")
    pin(folder)
    commit(repo, "ensayo CHG-0915: ficha sintética del login (Acceder sin comportamiento)")
    return repo


def request(repo: Path, slug: str) -> Path:
    sys.path.insert(0, str(repo))
    from pilot.config.project_config import storage_path   # the side's own storage layout
    folder = storage_path("requests_root", slug, root=repo)
    folder.mkdir(parents=True)
    (folder / "request.md").write_bytes(
        (storage_path("requests_root", SOURCE_REQUEST, root=repo) / "request.md").read_bytes())
    (folder / "request_meta.json").write_text(json.dumps(
        {"author": "rehearsal", "date": "2026-12-10T00:00:00Z", "issue": int(slug[4:])}, indent=2) + "\n",
        "utf-8")
    return folder


def t7(repo: Path, slug: str, reports: Path) -> dict:
    sha = git(repo, "rev-parse", "HEAD")
    done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/orchestrator/t7_entry.py",
                           "--root", ".", "--request-id", slug, "--base-head-sha", sha],
                          cwd=repo, env=clean_env({"LF_FICHA_GAPS_REPORT_DIR": str(reports)}),
                          capture_output=True, text=True, timeout=T7_TIMEOUT, stdin=subprocess.DEVNULL)
    blocked = [line.split("T7_BLOCKED:", 1)[1] for line in done.stderr.splitlines() if "T7_BLOCKED:" in line]
    return {"rc": done.returncode, "blocked": blocked[-1] if blocked else "",
            "ficha_lines": sorted({line.split("T7_FICHA:", 1)[1] for line in done.stderr.splitlines()
                                   if "T7_FICHA:" in line})}


PROBE = r"""
import json, sys
from pathlib import Path
root, slug, report = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
sys.path[:0] = [str(root), str(root / "pilot/worker_v08")]
from pilot.config.project_config import storage_path
folder = storage_path("requests_root", slug, root=root)
out = {}
try:
    from pilot.orchestrator import ficha_gaps_notice as notice
    out["notice"] = notice.body(json.loads(report.read_text("utf-8"))) if report.is_file() else "NO_REPORT"
except ImportError:
    out["notice"] = "ABSENT"
try:
    from pilot.orchestrator import examiner_brief
    out["brief"] = examiner_brief.undefined_for(folder, "FRONTEND") if hasattr(examiner_brief, "undefined_for") else "ABSENT"
except Exception as exc:
    out["brief"] = "ERROR:" + type(exc).__name__
try:
    import business_context
    if hasattr(business_context, "undefined_material"):
        # the same call material() makes for the lot's task-pack
        made = business_context.undefined_material(folder, slug, "FRONTEND")
        out["pack"] = made if isinstance(made, dict) else "NONE"
    else:
        out["pack"] = "ABSENT"
except Exception as exc:
    out["pack"] = "ERROR:" + type(exc).__name__
print(json.dumps(out, ensure_ascii=False))
"""


def probe(repo: Path, slug: str, report: Path) -> dict:
    done = subprocess.run([sys.executable, "-c", PROBE, str(repo), slug, str(report)], cwd=repo,
                          env=clean_env(), capture_output=True, text=True, timeout=300,
                          stdin=subprocess.DEVNULL)
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": done.stderr[-300:]}


def inventory(tree: Path) -> dict:
    """E (CHG-0920): the side's gap inventory of every ficha, read-only
    (--check regenerates in memory and compares with the committed one)."""
    script = tree / "pilot/metrics/ficha_gaps_inventory.py"
    if not script.is_file():
        return {"inventory": "ABSENT", "inventory_total": "ABSENT", "inventory_by_ficha": "ABSENT",
                "inventory_login_gaps": "ABSENT"}
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GH_", "GITHUB_", "ACTIONS_", "PILOT_"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    done = subprocess.run([sys.executable, "-I", str(script), "--check"], cwd=tree, env=env,
                          capture_output=True, text=True, timeout=300, stdin=subprocess.DEVNULL)
    try:
        data = json.loads((tree / "evidence/ficha_gaps/inventory.json").read_text("utf-8"))
        total = data["total_gaps"]
        by = [f"{Path(f['fixture']).name}={f['gaps']}" for f in data["fichas"]]
        login = [f"{r['element']}:{r['missing']}" for f in data["fichas"] if f["fixture"] == LOGIN
                 for r in f["rows"]]
    except (OSError, ValueError, KeyError, TypeError):
        total, by, login = "UNREADABLE", "UNREADABLE", "UNREADABLE"
    return {"inventory": (done.stdout.strip().splitlines() or ["NO_OUTPUT"])[-1],
            "inventory_total": total, "inventory_by_ficha": by, "inventory_login_gaps": login}


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    facts: dict = {}
    with tempfile.TemporaryDirectory(prefix="lf-ficha-readiness-") as tmp:
        work = Path(tmp)
        repo = build(tree, work)
        reports = work / "reports"
        folder = request(repo, REQUEST)
        run_a = t7(repo, REQUEST, reports)
        # T7 may stop later for reasons of its own (the same on both sides):
        # the readiness check runs before and must never be the reason.
        facts["t7_blocked"] = run_a["blocked"] or None
        facts["t7_blocked_by_ficha"] = "FICHA" in (run_a["blocked"] or "")
        facts["t7_rc"] = run_a["rc"]
        gaps_file = folder / "ficha_gaps.json"
        facts["gaps_file"] = gaps_file.is_file()
        gaps = [g["code"] for g in json.loads(gaps_file.read_text("utf-8"))["gaps"]] if gaps_file.is_file() else []
        facts["gaps"] = gaps
        report = reports / (REQUEST + ".json")
        facts["report_status"] = (json.loads(report.read_text("utf-8")).get("status")
                                  if report.is_file() else None)
        seen = probe(repo, REQUEST, report)
        facts["notice_lists_gap"] = (f"`{GAP}`" in seen.get("notice", "")) if seen.get("notice") not in (
            "ABSENT", "NO_REPORT") else seen.get("notice")
        pack = seen.get("pack")
        facts["pack_undefined"] = ([row["code"] for row in pack["undefined"]]
                                   if isinstance(pack, dict) else pack)
        brief = seen.get("brief")
        facts["brief_undefined"] = ([row["code"] for row in brief["gaps"]]
                                    if isinstance(brief, dict) else brief)
        # A check that cannot run: T7 still goes on and says so.
        vocab = repo / VOCAB
        if vocab.is_file():
            vocab.write_text("{ no es json", "utf-8")
            commit(repo, "ensayo CHG-0915: vocabulario ilegible")
        request(repo, FAILING)
        run_b = t7(repo, FAILING, reports)
        facts["failure_t7_blocked"] = run_b["blocked"] or None
        facts["failure_t7_blocked_by_ficha"] = "FICHA" in (run_b["blocked"] or "")
        failing = reports / (FAILING + ".json")
        facts["failure_report_status"] = (json.loads(failing.read_text("utf-8")).get("status")
                                          if failing.is_file() else None)
        seen = probe(repo, FAILING, failing)
        notice = seen.get("notice", "")
        facts["failure_notice_says_unavailable"] = ("`FICHA_REVISION_NO_DISPONIBLE`" in notice
                                                    if notice not in ("ABSENT", "NO_REPORT") else notice)
        shutil.rmtree(repo, ignore_errors=True)
    facts.update(inventory(tree))
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_FICHA_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_FICHA_ERROR", "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
