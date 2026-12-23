#!/usr/bin/env python3
"""CHG-1110 rehearsal: Policy C's closure gate (pilot/closure_policy.py) on
the REAL closures of req-1520 and req-1426, reproduced pinned to commits.

Both requests are already closed: their closure PRs were integrated by hand
(req-1520: #1551 evidence, #1554 chain-complete, #1556 deploy package;
req-1426: #1507, #1511, #1515). Each case runs
the gate with the trusted code of this checkout on main exactly as it was just
before that PR's Train merge (the merge's first parent), reading the PR's
blobs at its real head, as Policy C would have. Negative cases: real
superseded drafts (#1538 partial evidence, #1550 and #1552 stale candidates)
and tampered copies of the real blobs.

Needs the full history and network to GitHub (read-only: the PR file lists,
the request issue state, the cited CI run and, inside first_parent_merges,
pulls/N of each Train merge). Writes nothing remote.

    python3 pilot/rehearsal/closure_auto_rehearsal.py [--case NAME]
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# CHG-1205 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script and with python3 -I,
# without the package), never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
for entry in (str(ROOT), str(ROOT / "pilot"), str(ROOT / "pilot" / "orchestrator")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

from pilot import closure_policy as cp  # noqa: E402
from pilot import pinned_repo  # noqa: E402

REPO = route_identity.ROUTE_REPO

# (name, PR, head, main before the merge (or the draft's base), expected, tamper)
CASES = (
    ("evidence-1551", 1551, "bf31ab50098bc473ea670bc2de75952874daf9c6",
     "1d2aecf1e43b16dc641465fc4686f65816c3fe46", "PASS", None),
    ("chain-complete-1554", 1554, "570c6ecb6fa24a09babfa18d9aa5aa307abfcbfb",
     "5aed415620b2cb13b333dbcaef6969e2ac00d7eb", "PASS", None),
    ("deploy-package-1556", 1556, "853222e5177ded073efd15137be6e2d96f46e5d7",
     "db2f25ad3124bf4dffa669e101a47bf1dd70f0be", "PASS", None),
    # req-1426 (closed 19/12): the first request that went through the three.
    ("evidence-1507", 1507, "181fccebb9bb176518ccdb1270102a06e177fe1f",
     "52508695d8c9a541b5084fa122ddcb6effa9196a", "PASS", None),
    ("chain-complete-1511", 1511, "6ecde833a0cdb9bb511557dc6e0db045acb9f70b",
     "af99bce546235424ce1971fd6c8853164abbc851", "PASS", None),
    ("deploy-package-1515", 1515, "ad8de39f7b80a109612a97122ee5d47da85e82eb",
     "197b4a7524b95ec38bd6d804c162217b6ad37e58", "PASS", None),
    # Negatives.
    ("evidence-1538-lot-not-integrated", 1538, "7f025926be4cc6b05b8c4b7811c33698ef79d3b8",
     "522f33fdab8eaf46237891c76b3c98465f3bdc00", "CLOSURE_LOTS_PENDING", None),
    ("evidence-1551-report-altered", 1551, "bf31ab50098bc473ea670bc2de75952874daf9c6",
     "1d2aecf1e43b16dc641465fc4686f65816c3fe46", "CLOSURE_REPORT_DRIFT", "report"),
    # Waiting codes: created right after the last lot's Train merge, before
    # the registry recorded it; then with the registry but before evidence.
    ("chain-complete-1550-before-registry", 1550, "c74106f7f4bf928815ba382bc8444cf9f194a920",
     "7a6e83ffba1d6c23a15a9d48ae28dcdb1716d3ab", "CLOSURE_LOTS_PENDING", None),
    ("chain-complete-1552-before-evidence", 1552, "289f38be8deaf1f508ab14e3ee329b1d6548e5be",
     "1d2aecf1e43b16dc641465fc4686f65816c3fe46", "CLOSURE_EVIDENCE_PENDING", None),
    ("chain-complete-1552-stale-report", 1552, "289f38be8deaf1f508ab14e3ee329b1d6548e5be",
     "5aed415620b2cb13b333dbcaef6969e2ac00d7eb", "CLOSURE_REPORT_DRIFT", None),
    ("chain-complete-1554-state-altered", 1554, "570c6ecb6fa24a09babfa18d9aa5aa307abfcbfb",
     "5aed415620b2cb13b333dbcaef6969e2ac00d7eb", "CLOSURE_STATE_DRIFT", "state"),
    ("deploy-package-1556-altered", 1556, "853222e5177ded073efd15137be6e2d96f46e5d7",
     "db2f25ad3124bf4dffa669e101a47bf1dd70f0be", "DEPLOY_PACKAGE_DRIFT", "package"),
    ("deploy-package-1556-already-on-main", 1556, "853222e5177ded073efd15137be6e2d96f46e5d7",
     "541c948cb13263072684950e464402bc28892547", "DEPLOY_PACKAGE_DUPLICATE", None),
)


def gh(path: str):
    return json.loads(subprocess.run(["gh", "api", f"repos/{REPO}/{path}"], capture_output=True,
                                     text=True, check=True, timeout=120).stdout)


def blob(sha: str, path: str) -> bytes:
    return subprocess.run(["git", "show", f"{sha}:{path}"], cwd=ROOT, capture_output=True,
                          check=True, timeout=120).stdout


def tampered(kind: str, path: str, raw: bytes) -> bytes:
    if kind == "report" and path.endswith("/H_REPORT.md"):
        return raw + b"\nLinea agregada fuera de closure_report.\n"
    if kind == "state" and path.endswith("/state.json"):
        value = json.loads(raw)
        value["completed_lot_ids"] = value["completed_lot_ids"][:-1]
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode() + b"\n"
    if kind == "package" and path.startswith("deploy/packages/"):
        from pilot.deploy import generate_package as gp, package_v2
        value = json.loads(raw)
        value["risk"]["level"] = "low" if value["risk"]["level"] != "low" else "medium"
        return gp.render(package_v2.seal(value))
    return raw


class Api:
    """Read-only GitHub for the gate; any write is a rehearsal failure."""
    def __init__(self):
        self.calls = 0

    def request(self, method, path, data=None):
        if method != "GET":
            raise AssertionError("rehearsal never writes: " + method + " " + path)
        self.calls += 1
        return gh(path.lstrip("/"))


def run_case(name, number, head, main, expected, tamper) -> dict:
    import chain_lots
    pinned_repo._git("fetch", "--quiet", "origin", f"pull/{number}/head")
    if pinned_repo._git("rev-parse", "FETCH_HEAD").strip() != head:
        raise SystemExit(f"{name}: PR head moved")
    paths = sorted(row["filename"] for row in gh(f"pulls/{number}/files?per_page=100"))
    pr = {"number": number, "head": {"ref": gh(f"pulls/{number}")["head"]["ref"], "sha": head}}
    kind = cp.identity(pr["head"]["ref"])[0]
    api = Api()
    started = time.time()
    with tempfile.TemporaryDirectory(prefix="closure-rehearsal-") as temp:
        root = pinned_repo.checkout(Path(temp) / "main", main, paths=None)
        saved = chain_lots.ROOT
        chain_lots.ROOT = root
        merges = []

        def history(slug):
            found = chain_lots.first_parent_merges(slug, root=root)
            merges.extend(found)
            return found
        try:
            cp.verify(api, pr, paths, kind, root=root, history=history,
                      read=lambda path, sha: tampered(tamper, path, blob(sha, path)))
            outcome = "PASS"
        except cp.ClosureBlocked as exc:
            outcome = str(exc)
        finally:
            chain_lots.ROOT = saved
    code = outcome.split(":", 1)[0]
    return {"case": name, "pr": number, "kind": kind, "main": main[:12], "head": head[:12],
            "outcome": outcome, "expected": expected, "ok": code == expected,
            "api_calls": api.calls + len(merges), "seconds": round(time.time() - started, 1)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case")
    args = parser.parse_args(argv)
    rows = [run_case(*case) for case in CASES if args.case in (None, case[0])]
    for row in rows:
        print(json.dumps(row, sort_keys=True, ensure_ascii=False), flush=True)
    failed = [row["case"] for row in rows if not row["ok"]]
    print("CLOSURE_AUTO_REHEARSAL_" + ("PASS" if not failed else "FAIL:" + ",".join(failed)))
    return 1 if failed or not rows else 0


if __name__ == "__main__":
    raise SystemExit(main())
