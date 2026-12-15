#!/usr/bin/env python3
"""CHG-0954: rehearse D15 (point 1, the technical profile) with real cases.

    technical_profile.py <tree> <out.json>

<tree> is a worktree of the side to rehearse; its own code decides. Everything
happens in a disposable shared clone of the tree (never in the tree; removed
afterwards), whose origin/main is the fixture's main on both sides (hermetic,
CHG-0953: the analysis reads origin/main).
No exam, oracle, secret or network: GitHub is not called (the resume probe
serves the issue from memory).

historical  req-1201 as it was admitted (before D15): its analysis.json names
            the commit it was generated on; the side's code (analysis/ and
            pilot/, never fichas or request folders) over a worktree of that
            commit regenerates it without the gate (PG-06 / auto-integration)
            byte for byte. Through the side's T7 today no file of it changes
            and its receipt pins nothing; no stored receipt pins a profile.
new         req-1201's text as a NEW request through the side's T7: its reuse
            receipt pins the profile (path and sha256 of the file bytes) and
            its analysis.json is still the gate-less replay's (what the
            auto-integration content check regenerates).
absent      the profile removed IN THE CLONE ONLY (committed there): the same
            text as a NEW request stops with
            REQUIRES_DECISION:PERFIL_TECNICO_AUSENTE, no receipt, no lot, no
            attempt; R1 waits, and resumes once the profile is back.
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

SPEC = json.loads((Path(__file__).with_name("fixtures") / "technical_profile" / "cases.json")
                  .read_text("utf-8"))   # real request ids live in the fixture
_FD = importlib.util.spec_from_file_location("_lf_ficha_decision", Path(__file__).with_name("ficha_decision.py"))
fd = importlib.util.module_from_spec(_FD)
_FD.loader.exec_module(fd)   # same clone, commit, T7 and probe helpers as CHG-0952
git, commit, clone, t7, packet = fd.git, fd.commit, fd.clone, fd.t7, fd.packet
PROFILE = SPEC["profile"]   # v1; each side checks its own (side_profile)

def side_profile(repo: Path, default: str) -> str:
    """The profile the side's analysis checks and pins (its own
    technical_profile.PATH; CHG-0968 moved new requests to v1.1)."""
    source = repo / "analysis/host/technical_profile.py"
    found = (re.findall(r'^PATH = "(analysis/profile/[A-Za-z0-9_.-]+\.json)"$',
                        source.read_text("utf-8"), re.M) if source.is_file() else [])
    return found[-1] if found else default

REPLAY = r"""
import json, sys, tempfile
from pathlib import Path
root, slug, request, out = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
sys.path.insert(0, str(root))
from analysis.host.request_catalog import resolve
from analysis.host.run_a1_a9_fixture import run_f4
from pilot.config.project_config import storage
raw = request.read_bytes()
_, fixture = resolve(root, raw)
with tempfile.TemporaryDirectory() as temp:
    staging = Path(temp) / storage()["requests_root"] / slug
    staging.mkdir(parents=True)
    (staging / "request.md").write_bytes(raw)
    run_f4(Path(temp), slug=slug, fixtures=fixture)
    out.write_bytes((staging / "analysis.json").read_bytes())
print(json.dumps("OK"))
"""


def regenerate(tree: Path, slug: str, request: Path, out: Path) -> bytes | str:
    """A9 regenerated without the decision gate (PG-06 reproduce_sources, the
    auto-integration content check) by the code and commit of ``tree``."""
    done = subprocess.run([sys.executable, "-c", REPLAY, str(tree), slug, str(request), str(out)],
                          cwd=tree, env=fd.clean_env(), capture_output=True, text=True,
                          timeout=fd.T7_TIMEOUT, stdin=subprocess.DEVNULL)
    if done.returncode != 0 or not out.is_file():
        return "ERROR:" + done.stderr[-200:]
    data = out.read_bytes()
    out.unlink()
    return data


def overlay(repo: Path, target: Path) -> int:
    """The side's code (analysis/ and pilot/, never fichas or request folders)
    over ``target``, uncommitted: target's HEAD and data stay as they were."""
    files = [f for f in git(repo, "ls-files", "--", "analysis", "pilot").splitlines()
             if not f.startswith(("analysis/fixtures/", "pilot/runs/"))]
    for rel in files:
        source, dest = repo / rel, target / rel
        if source.is_symlink() or not source.is_file():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    return len(files)


def gaps_projection(repo: Path, slug: str, analysis: bytes):
    gaps = fd.requests_root(repo) / slug / "ficha_gaps.json"
    if not gaps.is_file():
        return "ABSENT"
    from analysis.host import ficha_readiness as fr   # the side's own (requests_root put it first)
    return gaps.read_bytes() == fr.serialize(fr.document(slug, json.loads(analysis)))


def receipt_pin(folder: Path):
    receipt = folder / "reuse_assessment.json"
    if not receipt.is_file():
        return "NO_RECEIPT"
    return json.loads(receipt.read_text("utf-8")).get("technical_profile")


def profile_check(repo: Path) -> str:
    tool = repo / "analysis/host/technical_profile.py"
    if not tool.is_file():
        return "ABSENT"
    done = subprocess.run([sys.executable, "-m", "pilot.workflow_entrypoint", "analysis/host/technical_profile.py",
                           "--check"], cwd=repo, env=fd.clean_env(), capture_output=True, text=True,
                          timeout=300, stdin=subprocess.DEVNULL)
    return (done.stdout.strip().splitlines() or ["ERROR"])[-1]


def changed(repo: Path, folder: Path) -> list[str]:
    status = git(repo, "status", "--porcelain", "--untracked-files=all", "--", str(folder))
    return sorted(line[3:] for line in status.splitlines())


def run(tree: Path) -> dict:
    tree = tree.resolve()
    before = git(tree, "status", "--porcelain")
    facts: dict = {}
    with tempfile.TemporaryDirectory(prefix="lf-technical-profile-") as tmp:
        work = Path(tmp)
        repo = clone(tree, work)
        # Hermetic: both sides' analysis compares with the same main.
        git(repo, "update-ref", "refs/remotes/origin/main", SPEC["main"])
        packets, gaps = work / "packets", work / "gaps"
        root = fd.requests_root(repo)
        profile_path = side_profile(repo, PROFILE)
        profile = repo / profile_path
        facts["profile_check"] = profile_check(repo)
        facts["profile_sha256"] = (hashlib.sha256(profile.read_bytes()).hexdigest()
                                   if profile.is_file() else "ABSENT")
        # historical: req-1201 as it was admitted. Its analysis.json names the
        # commit it was generated on; the side's code over a worktree of that
        # commit (and origin/main there, the main it was generated against)
        # regenerates it without the gate, as PG-06 and the auto-integration do.
        hist = SPEC["historical"]
        folder = root / hist["request"]
        stored = (folder / "analysis.json").read_bytes()
        sources = sorted(set(re.findall(rb"github://([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)@([0-9a-f]{40})/",
                                        stored)))
        admitted_at = sources[0][1].decode() if len(sources) == 1 else None
        facts["historical_admission_commit"] = admitted_at or "AMBIGUOUS"
        if admitted_at:
            at = work / "admitted"
            git(repo, "worktree", "add", "-q", "--detach", str(at), admitted_at)
            overlay(repo, at)
            # The analysis names the repository from origin's URL: the one the
            # stored analysis names, on a URL that cannot be fetched (offline).
            url = git(repo, "remote", "get-url", "origin")
            git(repo, "remote", "set-url", "origin",
                "file:///nonexistent/" + sources[0][0].decode() + ".git")
            git(repo, "update-ref", "refs/remotes/origin/main", admitted_at)
            regenerated = regenerate(at, hist["request"], folder / "request.md", work / "regen.json")
            git(repo, "update-ref", "refs/remotes/origin/main", SPEC["main"])
            git(repo, "remote", "set-url", "origin", url)
            facts["historical_a9_byte_identical"] = (regenerated == stored if isinstance(regenerated, bytes)
                                                     else regenerated)
            facts["historical_head_unchanged"] = git(at, "rev-parse", "HEAD") == admitted_at
            git(repo, "worktree", "remove", "--force", str(at))
        # ...and through the side's T7 today: no byte of it changes, no pin.
        run_h = t7(repo, hist["request"], packets, gaps)
        facts.update({
            "historical_rc": run_h["rc"], "historical_blocked": run_h["blocked"],
            "historical_decision_stop": run_h["decision_stop"],
            "historical_files_changed": changed(repo, folder),
            "historical_receipt_pin": receipt_pin(folder),
            "historical_receipts_with_pin": sorted(
                p.parent.name for p in root.glob("req-*/reuse_assessment.json")
                if isinstance(receipt_pin(p.parent), dict)),
        })
        # new: req-1201's text as a new request, with the side's profile
        new = SPEC["new"]
        folder = fd.request(repo, new)
        run_n = t7(repo, new["slug"], packets, gaps)
        pin = receipt_pin(folder)
        analysis = folder / "analysis.json"
        regenerated = (regenerate(repo, new["slug"], folder / "request.md", work / "regen.json")
                       if analysis.is_file() else "NO_ANALYSIS")
        facts.update({
            "new_rc": run_n["rc"], "new_blocked": run_n["blocked"],
            "new_decision_stop": run_n["decision_stop"],
            "new_receipt_pin": pin,
            "new_pin_is_the_profile_file": (isinstance(pin, dict) and pin.get("path") == profile_path
                                            and pin.get("sha256") == facts["profile_sha256"]),
            "new_a9_replay_identical": (regenerated == analysis.read_bytes()
                                        if isinstance(regenerated, bytes) else regenerated),
            "new_gaps_replay_identical": (gaps_projection(repo, new["slug"], regenerated)
                                          if isinstance(regenerated, bytes) else regenerated),
        })
        # absent: the profile removed in the clone only, the same text as a new request
        absent = SPEC["absent"]
        removed = profile.is_file()
        if removed:
            saved = work / "profile.json"
            shutil.copyfile(profile, saved)
            profile.unlink()
            commit(repo, "ensayo CHG-0954: sin perfil técnico (solo en el clon)")
        folder = fd.request(repo, absent)
        run_a = t7(repo, absent["slug"], packets, gaps)
        doc = packet(packets, absent["slug"])
        facts.update({
            "absent_rc": run_a["rc"], "absent_blocked": run_a["blocked"],
            "absent_decision_stop": run_a["decision_stop"],
            "absent_files": sorted(p.name for p in folder.iterdir()),
            "absent_packet_status": doc.get("status") if doc else None,
            "absent_blocking_code": doc.get("blocking_code") if doc else None,
            "absent_decisions": [d["code"] for d in doc.get("decisions", [])] if doc else None,
            "absent_lots_planned": doc.get("lots_planned") if doc else None,
            "absent_attempts_spent": doc.get("attempts_spent") if doc else None,
        })
        if doc is not None and doc.get("status") == "REQUIRES_DECISION":
            kept = work / "absent_packet.json"
            shutil.copyfile(packets / f"{absent['slug']}.json", kept)
            facts["resume_without_profile"] = fd.resume_probe(repo, absent["slug"], kept)
            if removed:
                profile.write_bytes(saved.read_bytes())
                commit(repo, "ensayo CHG-0954: PR que publica el perfil técnico (solo en el clon)")
            facts["resume_after_profile"] = fd.resume_probe(repo, absent["slug"], kept)
        else:
            facts.update(resume_without_profile="ABSENT", resume_after_profile="ABSENT")
        shutil.rmtree(repo, ignore_errors=True)
    facts["tree_clean"] = git(tree, "status", "--porcelain") == before
    facts["status"] = "REHEARSAL_TECHNICAL_PROFILE_DONE"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[0]), Path(argv[1])
    try:
        facts = run(tree)
    except Exception as exc:  # recorded, never hidden: the side reports why
        facts = {"status": "REHEARSAL_TECHNICAL_PROFILE_ERROR",
                 "error": type(exc).__name__ + ":" + str(exc)[:300]}
    out.write_text(json.dumps({"status": facts["status"], "facts": facts}, ensure_ascii=False,
                              sort_keys=True, indent=1) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
