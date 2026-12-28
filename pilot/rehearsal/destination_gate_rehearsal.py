#!/usr/bin/env python3
"""CHG-1219 rehearsal: the side's destination gate on real request issues.

    destination_gate_rehearsal.py <tree> <out.json>

<tree> is a worktree of the side to rehearse. Real closed request issues are
read with the job's read-only GITHUB_TOKEN (GH_TOKEN), GET only; destination
labels are added to the issue in memory only, never on GitHub. The side's own
pilot/orchestrator/request_destination.py decides (admission_code for T7,
chain_code for CP3.6). A side without that file has no gate: every request goes
on, as on main before E1-c.

Cases per issue: as read, an unknown label, the same label in another case
(LF-Destino-Saly), two labels. Expected on a side with the gate: the issue as
read goes on in T7 and in CP3.6; every labelled variant blocks in T7 (unknown or
multiple) and is a changed destination in CP3.6.

Facts: gate, <issue>_<case>_t7, <issue>_<case>_cp36, issue_labels_<issue>,
requests_with_destination_json, api_calls, writes_sent (always 0).
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import traceback
import urllib.request
from pathlib import Path

ISSUES = (1571, 1520)


def identity(tree: Path):
    # The route's identity from the side's own tree (CHG-1204), never a literal.
    spec = importlib.util.spec_from_file_location("side_route_identity",
                                                  tree / "pilot/config/route_identity.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def variants(prefix: str):
    return (("as_read", ()), ("unknown", (prefix + "prueba",)),
            ("upper", (prefix.upper().replace("DESTINO", "Destino") + "Saly",)),
            ("multiple", (prefix + "a", prefix + "b")))


def read_issue(repo: str, number: int, token: str) -> dict:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/issues/{number}", method="GET",
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "LF-route-rehearsal"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read(2_000_001))


def gate(tree: Path):
    path = tree / "pilot/orchestrator/request_destination.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("side_request_destination", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def requests_root(tree: Path) -> Path:
    # The requests storage root from the configuration (T54), under the side's tree.
    path = Path(__file__).resolve().parents[1] / "config/project_config.py"
    spec = importlib.util.spec_from_file_location("rehearsal_project_config", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.storage_path("requests_root", root=tree)


def rehearse(tree: Path, token: str) -> dict:
    side, ri = gate(tree), identity(tree)
    facts = {"gate": "PRESENT" if side else "ABSENT", "api_calls": 0, "writes_sent": 0}
    facts["requests_with_destination_json"] = len(list(requests_root(tree).glob("*/destination.json")))
    for number in ISSUES:
        issue = read_issue(ri.ROUTE_REPO, number, token)
        facts["api_calls"] += 1
        names = sorted(x.get("name") for x in issue.get("labels") or [] if isinstance(x, dict))
        facts[f"issue_labels_{number}"] = names
        request = f"req-{number}"
        for case, extra in variants(ri.LABEL_DESTINATION_PREFIX):
            copy = dict(issue, labels=list(issue.get("labels") or []) + [{"name": n} for n in extra])
            if side is None:
                t7 = cp36 = None
            else:
                t7 = side.admission_code(request, copy, root=tree)
                cp36 = side.chain_code(request, copy, root=tree)
            facts[f"{number}_{case}_t7"] = t7 or "GOES_ON"
            facts[f"{number}_{case}_cp36"] = cp36 or "GOES_ON"
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    token = os.environ.get("GH_TOKEN", "")
    try:
        if not token:
            raise RuntimeError("REHEARSAL_DESTINATION_GATE_NO_TOKEN")
        facts = rehearse(tree, token)
        value = {"status": "REHEARSAL_DESTINATION_GATE_DONE", "facts": facts}
    except Exception as exc:  # noqa: BLE001 - reported, the driver turns it red
        status = str(exc) if str(exc).startswith("REHEARSAL_") else "REHEARSAL_DESTINATION_GATE_ERROR"
        value = {"status": status, "error": traceback.format_exc()[-2000:], "facts": {"status": status}}
    value["facts"]["status"] = value["status"]
    out.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", "utf-8")
    print(value["status"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
