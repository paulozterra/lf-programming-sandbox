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

CHG-1230 (rehearsal A2): the side's gate with ``saly`` ON IN MEMORY ONLY. The
list in the repository is not changed and stays off. A throwaway git repository
holds a fictitious ficha (fixtures/destination_gate), a request with the destination label
and one without it; GitHub is simulated (no token, no network). The side's own
t7_filter, t7_notice and hourly sweep (t7_pending_reconcile.select) decide.
Only request_state (the simulated issue's lifecycle), the check of the job's
repository name and the seconds between retries are replaced.
Facts, all named memory_*; NOT_LISTED when the side has no ``saly``:

- memory_admin, memory_app, memory_events_down, memory_permission_down: what T7
  decides for the labelled request; <the same>_other: for the one without label;
- memory_twice_<draft|recorded>: T7 blocks it in two runs because GitHub fails
  (blocks), the sweep holds it meanwhile (while_down), GitHub answers again
  (after: SELECTED when the sweep takes it up). ``draft``: its destination is
  still to be recorded; ``recorded``: destination.json is already on main, the
  only one of the two whose T7 history the sweep counts (CHG-1227). notices: how
  many notices the issue ends with;
- memory_saly_enabled_in_file, memory_file_unchanged, memory_other_calls (real
  GitHub calls the side tried to make: always 0).
"""
from __future__ import annotations

import contextlib
import copy
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import traceback
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ISSUES = (1571, 1520)
# CHG-1230: fictitious; no request, issue or ficha of the route has these. The
# ficha's code is data, never a literal of the route's code (T2 general guard).
MEMORY_FICHA = Path(__file__).resolve().with_name("fixtures") / "destination_gate" / "SOURCE_PIN.json"
MEMORY_REQUEST, MEMORY_OTHER = 999999901, 999999902
MEMORY_ADMIN = "ensayo-admin"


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


# --------------------------------------------------------------- CHG-1230: saly on in memory

def stamp(hours: float) -> str:
    at = datetime.now(timezone.utc) - timedelta(hours=hours)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


class SimulatedGitHub:
    """The issues, events, permissions, comments and T7 runs of the two fictitious
    requests, for both of the side's transports. Writes change only this object."""

    def __init__(self, ri, label: str, *, app: bool = False, down: str = ""):
        self.ri, self.label, self.app, self.down = ri, label, app, down
        self.blocked, self.comments, self.runs, self.unexpected = set(), [], [], []
        self.now = stamp(0)

    def issue(self, number: int) -> dict:
        names = [self.label] if number == MEMORY_REQUEST else []
        names += [self.ri.LABEL_REQUEST_BLOCKED] if number in self.blocked else []
        return {"number": number, "state": "open", "labels": [{"name": n} for n in names]}

    def read(self, path: str):
        if self.down and self.down in path:
            raise RuntimeError("DESTINATION_GATE_GITHUB_FAILED")
        path = path.split("?")[0]
        if path == f"issues/{MEMORY_REQUEST}/events":
            return [{"event": "labeled", "actor": {"login": MEMORY_ADMIN}, "created_at": stamp(5),
                     "label": {"name": self.label},
                     "performed_via_github_app": {"slug": "ensayo-app"} if self.app else None}]
        if path == f"collaborators/{MEMORY_ADMIN}/permission":
            return {"permission": "admin"}
        if path == f"issues/{MEMORY_REQUEST}/comments":
            return [dict(c) for c in self.comments]
        if path in (f"issues/{MEMORY_REQUEST}", f"issues/{MEMORY_OTHER}"):
            return self.issue(int(path.split("/")[1]))
        if path == "actions/workflows/t7-request.yml/runs":
            return {"total_count": len(self.runs), "workflow_runs": list(self.runs)}
        if path == "pulls":
            return []
        self.unexpected.append(path)
        raise RuntimeError("REHEARSAL_DESTINATION_MEMORY_UNEXPECTED_READ")

    def gh(self, args, payload=None):
        """request_destination's transport (``gh api`` arguments)."""
        prefix = f"repos/{self.ri.ROUTE_REPO}/"
        if args[0] != "-X":
            value = self.read(args[-1].removeprefix(prefix))
            return [value] if "--slurp" in args else value
        method, path = args[1], args[2].removeprefix(prefix)
        if method == "POST" and path == f"issues/{MEMORY_REQUEST}/comments":
            self.comments.append({"id": len(self.comments) + 1, "body": payload["body"],
                                  "user": {"login": self.ri.ACTIONS_BOT}, "created_at": self.now})
        elif method == "PATCH" and path.startswith("issues/comments/"):
            self.comments[int(path.rsplit("/", 1)[1]) - 1]["body"] = payload["body"]
        elif method == "POST" and path == f"issues/{MEMORY_REQUEST}/labels":
            self.blocked.add(MEMORY_REQUEST)
        else:
            self.unexpected.append(f"{method} {path}")
            raise RuntimeError("REHEARSAL_DESTINATION_MEMORY_UNEXPECTED_WRITE")
        return {}


def memory_repository(root: Path, storage: Path, ri, item: dict, code: str, *, recorded: bool) -> None:
    """A throwaway repository with the fictitious ficha and the two requests."""
    ficha = root / "analysis/fixtures/demo_ensayo_destino"
    ficha.mkdir(parents=True)
    (ficha / "SOURCE_PIN.json").write_text(json.dumps({"fixture_id": code}), "utf-8")
    for number in (MEMORY_REQUEST, MEMORY_OTHER):
        folder = storage / f"req-{number}"
        folder.mkdir(parents=True)
        (folder / "request.md").write_text(f"Implementa {code}\n", "utf-8")
        (folder / "request_meta.json").write_text(json.dumps({"issue": number}), "utf-8")

    def commit(subject, hours):
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_DATE": stamp(hours), "GIT_COMMITTER_DATE": stamp(hours)}
        for args in (["add", "-A"], ["-c", "user.name=ensayo", "-c", "user.email=ensayo@example.invalid",
                                     "-c", "commit.gpgsign=false", "commit", "-q", "-m", subject]):
            subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True, timeout=60)
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=60)
    commit(ri.merge_subject(999999), 4)
    if recorded:
        (storage / f"req-{MEMORY_REQUEST}/destination.json").write_text(json.dumps({
            "schema_version": "LF_REQUEST_DESTINATION_V1", "destination": "saly",
            "product_repo": item["repo"], "product_base_sha_at_t7": "a" * 40,
            "labeled_by": MEMORY_ADMIN, "labeled_at": stamp(5)}), "utf-8")
        commit(ri.merge_subject(999998), 3)


def t7_run(rd, root: Path, storage: Path, github: SimulatedGitHub) -> dict:
    """One T7 run of the two requests, as its workflow calls the gate."""
    work = Path(tempfile.mkdtemp(prefix="t7-", dir=root.parent))
    listing, blocked, pending = (work / n for n in ("list.txt", "blocked.txt", "pending.txt"))
    lines = {n: (storage / f"req-{n}/request.md").relative_to(root).as_posix()
             for n in (MEMORY_REQUEST, MEMORY_OTHER)}
    listing.write_text("".join(f"{x}\n" for x in lines.values()), "utf-8")
    try:
        rd.t7_filter(listing, blocked, pending=pending, root=root, gh=github.gh)
    except Exception as exc:  # noqa: BLE001 - T7's step fails: neither request goes on
        return {n: "T7_STOPPED:" + type(exc).__name__ for n in lines}
    codes = {n: "GOES_ON" for n, line in lines.items() if line in listing.read_text("utf-8").split()}
    if pending.is_file():
        codes |= {int(x[4:]): rd.PENDING for x in pending.read_text("utf-8").split()}
    if blocked.is_file():
        codes |= {int(x.split()[0][4:]): x.split()[1] for x in blocked.read_text("utf-8").splitlines()}
        rd.t7_notice(blocked, gh=github.gh)
    return codes


def sweep(r1, root: Path, github: SimulatedGitHub) -> str:
    """The hourly sweep; the request without label is out of the way (admitted)."""
    def state(request, api, **_):
        api("issues/" + request[4:])
        return r1.OPEN
    try:
        with patch.object(r1, "request_state", state), \
                patch.object(r1.chain_lots, "api", github.read), \
                patch.object(r1.chain_lots, "api_list", github.read):
            chosen = r1.select(root=root)
    except Exception as exc:  # noqa: BLE001 - reported as the fact
        return "SWEEP_STOPPED:" + type(exc).__name__
    return "HELD" if chosen is None else "SELECTED" if f"/req-{MEMORY_REQUEST}/" in chosen else "OTHER"


def twice(rd, r1, root: Path, storage: Path, github: SimulatedGitHub) -> dict:
    """Blocked by two T7 runs while GitHub fails; then GitHub answers again."""
    (storage / f"req-{MEMORY_OTHER}/analysis.json").write_text("{}", "utf-8")
    blocks = []
    for number, hours in ((1, 2), (2, 1)):
        github.now = stamp(hours - 0.02)         # the notice, about a minute later
        blocks.append(t7_run(rd, root, storage, github)[MEMORY_REQUEST])
        github.runs.append({"id": number, "display_title": f"T7 req-{MEMORY_REQUEST}", "head_sha": "b" * 40,
                            "event": "workflow_dispatch", "created_at": stamp(hours),
                            "status": "completed", "conclusion": "failure"})
    while_down = sweep(r1, root, github)
    github.down = ""
    return {"blocks": blocks, "while_down": while_down, "after": sweep(r1, root, github),
            "notices": len(github.comments)}


def rehearse_memory(tree: Path) -> dict:
    side = gate(tree)
    listed = tree / "pilot/config/destinations.json"
    if side is None or not listed.is_file() or "saly" not in json.loads(listed.read_text("utf-8"))["destinations"]:
        return {"memory_saly": "NOT_LISTED"}
    # The side's package, so that its T7 and its sweep share one gate module.
    for name in [n for n in sys.modules if n.split(".")[0] in ("pilot", "analysis")]:
        del sys.modules[name]
    sys.path.insert(0, str(tree))
    from pilot.orchestrator import request_destination as rd
    from pilot.orchestrator import t7_pending_reconcile as r1
    if any(tree not in Path(m.__file__).resolve().parents for m in (rd, r1)) or r1.request_destination is not rd:
        raise RuntimeError("REHEARSAL_DESTINATION_MEMORY_WRONG_SIDE")
    before = listed.read_bytes()
    on = copy.deepcopy(rd.destinations.load(root=tree))
    facts = {"memory_saly": "ON_IN_MEMORY", "memory_saly_enabled_in_file": on["saly"]["enabled"]}
    code = json.loads(MEMORY_FICHA.read_text("utf-8"))["fixture_id"]
    on["saly"].update(enabled=True, fichas=[code])
    label, real = on["saly"]["label"], []

    def refuse(*args, **_kwargs):
        real.append(args)
        raise RuntimeError("REHEARSAL_DESTINATION_MEMORY_REAL_GITHUB")

    unexpected = []
    environ = {k: v for k, v in os.environ.items() if not k.endswith("_TOKEN")}
    with patch.dict(os.environ, environ, clear=True), \
            patch.object(rd.destinations, "load", lambda *, root=None: copy.deepcopy(on)), \
            patch.object(rd, "_gh", refuse), patch.object(r1.chain_lots, "api", refuse), \
            patch.object(r1.chain_lots, "api_list", refuse), \
            patch.object(rd, "_repository", lambda: rd.route_identity.ROUTE_REPO), \
            patch.object(rd, "WAITS", (0, 0), create=True), \
            contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for case, recorded, options in (
                ("admin", False, {}), ("app", False, {"app": True}),
                ("events_down", False, {"down": "/events"}),
                ("permission_down", False, {"down": "/permission"}),
                ("twice_draft", False, {"down": "/events"}),
                ("twice_recorded", True, {"down": "/events"})):
            with tempfile.TemporaryDirectory(prefix="destination-memory-") as folder:
                root = Path(folder).resolve() / "repo"
                root.mkdir()
                storage = r1.storage_path("requests_root", root=root)
                memory_repository(root, storage, rd.route_identity, on["saly"], code, recorded=recorded)
                github = SimulatedGitHub(rd.route_identity, label, **options)
                if case.startswith("twice"):
                    facts |= {f"memory_{case}_{k}": v
                              for k, v in twice(rd, r1, root, storage, github).items()}
                else:
                    codes = t7_run(rd, root, storage, github)
                    facts[f"memory_{case}"] = codes.get(MEMORY_REQUEST)
                    facts[f"memory_{case}_other"] = codes.get(MEMORY_OTHER)
                unexpected += github.unexpected
    if unexpected:
        raise RuntimeError("REHEARSAL_DESTINATION_MEMORY_UNEXPECTED:" + ",".join(unexpected)[:200])
    facts["memory_file_unchanged"] = listed.read_bytes() == before
    facts["memory_other_calls"] = len(real)
    return facts


def main(argv: list[str]) -> int:
    tree, out = Path(argv[1]).resolve(), Path(argv[2])
    token = os.environ.get("GH_TOKEN", "")
    try:
        if not token:
            raise RuntimeError("REHEARSAL_DESTINATION_GATE_NO_TOKEN")
        facts = rehearse(tree, token)
        facts.update(rehearse_memory(tree))      # CHG-1230: simulated GitHub only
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
