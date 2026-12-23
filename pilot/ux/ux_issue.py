"""CHG-1072: the UX routine validates each queued issue by its own type, and
never ends in silence.

The routine (RUTINA_UX.md section 0) takes two kinds of issue, and both formats
live only in ux_stage_v1.json:

* ``ux-request`` (T7 opens it, ``UX_REQUEST: <ficha>``): validated exactly as
  Policy C does, with ``ux_request.verify_issue``;
* ``ux-review`` (T48 opens it, ``UX_REVIEW: <ficha> (<pedido>)``, body lines
  without backticks): validated with ``ux_request.verify_review_issue``, plus
  main's closure visual ledger of that request (state.json), which is what
  made T48 open it.

``check`` gives one line per issue:

* ``UX_ISSUE_OK:<tipo>:<pedido>:<ficha>``: the routine works it;
* ``UX_REQUEST_SATISFIED:<ficha>:<spec sha>``: a ux-request whose visual spec is
  already in main, complete and for the same prototype fingerprint: there is
  nothing left to derive and the issue closes (closure rule of CHG-1072);
* ``UX_ISSUE_UNVERIFIED:<motivo>``: the routine comments that code and puts
  ``ux-blocked`` (the owner looks at it) instead of ending without a word.

With ``--mark`` the module itself makes that single effect (one comment, marked
so it is never repeated, and the label or the closure). A GitHub failure
(``UX_ISSUE_GITHUB_FAILED``) changes nothing: the next run retries and the
watchdog (UX_RUTINA_SIN_RESPUESTA) covers a routine that keeps failing.
``API_CALLS:UX_ISSUE:<n>``: the issue, the open issues with its label (one
page) and, only with --mark and a problem, its comments and the one write.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.ux import ux_request, visual_closure, visual_spec
from pilot.github_tokens import gh_read_env

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
BOT = route_identity.ACTIONS_BOT
OK, SATISFIED, UNVERIFIED = "UX_ISSUE_OK", "UX_REQUEST_SATISFIED", "UX_ISSUE_UNVERIFIED"
KIND_NAMES = {k: ux_request.config()[k]["label"] for k in (ux_request.REQUEST_KIND, ux_request.REVIEW_KIND)}
# Requests T48 reviews: the same closed stages ux_review_request opens them for.
CLOSED_STAGES = frozenset({"CHAIN_COMPLETE_CANDIDATE", "CHAIN_COMPLETE_VERIFIED", "CLOSED_FINALIZED"})
REASONS = ("STATE", "AUTHOR", "LABEL", "TITLE", "BODY", "MISMATCH", "LEDGER", "DUPLICATE")


class Unverified(ValueError):
    def __init__(self, reason: str):
        assert reason in REASONS
        super().__init__(f"{UNVERIFIED}:{reason}")
        self.reason = reason


class _Rows:
    """ux_request.verify_* read one listing; here it is the one already read."""

    def __init__(self, rows):
        self.rows = rows

    def pages(self, _path, _field):
        return self.rows


def kind_of(issue: dict, cfg: dict) -> str:
    labels = {x.get("name") for x in issue.get("labels") or [] if isinstance(x, dict)}
    kinds = [k for k in KIND_NAMES if cfg[k]["label"] in labels]
    if len(kinds) != 1:
        raise Unverified("LABEL")
    return kinds[0]


def identity(issue: dict, kind: str, cfg: dict) -> tuple[str, str]:
    """(request, fixture) named by the issue, read with its own format."""
    head = ux_request.pattern(cfg, kind, "title", whole=True).fullmatch(str(issue.get("title", "")))
    if head is None:
        raise Unverified("TITLE")
    text = str(issue.get("body") or "")
    requests = [m.group("request") for m in ux_request.pattern(cfg, kind, "request_line", whole=False)
                .finditer(text)]
    fixtures = [m.group("fixture") for m in ux_request.pattern(cfg, kind, "fixture_line", whole=False)
                .finditer(text)]
    if len(set(requests)) != 1 or len(set(fixtures)) != 1:
        raise Unverified("BODY")
    request, fixture = requests[0], fixtures[0]
    if head.group("fixture") != fixture or head.groupdict().get("request", request) != request:
        raise Unverified("MISMATCH")
    return request, fixture


def _ledger_ok(root: Path, request: str, fixture: str, title: str) -> bool:
    try:
        from pilot.config.project_config import storage_path
        base = storage_path("requests_root", root=Path(root))
        state = json.loads((base / request / "state.json").read_text("utf-8"))
        ledger = visual_closure.from_state(state)
    except (OSError, ValueError):
        return False
    return (ledger is not None and state.get("stage") in CLOSED_STAGES and ledger["request"] == request
            and ledger["fixture"] == fixture and ledger["review"]["issue_title"] == title)


def satisfied(root: Path, issue: dict, fixture: str, cfg: dict) -> str | None:
    """The spec sha when main's ficha already answers this ux-request: a valid,
    complete visual spec for the same prototype fingerprint the issue names."""
    found = [m.group("sha") for m in ux_request.pattern(cfg, ux_request.REQUEST_KIND, "prototype_line",
                                                        whole=False).finditer(str(issue.get("body") or ""))]
    folder = Path(root) / "analysis/fixtures" / fixture
    try:
        contract = json.loads((folder / "screen_contract.json").read_text("utf-8"))["contract"]
        spec = visual_spec.load(folder / visual_spec.SPEC_FILE)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    proto = visual_spec.ficha_prototype(contract.get("visual"))
    if (len(set(found)) != 1 or proto is None or visual_spec.validate(spec)
            or visual_spec.completeness(spec, contract)):
        return None
    if not (found[0] == proto.get("content_sha256") == (spec.get("prototype") or {}).get("content_sha256")):
        return None
    return visual_spec.spec_sha256(spec)


def check(issue: dict, open_rows: list, cfg: dict | None = None, root: Path = ROOT) -> str:
    """One line for the queued issue (see the module docstring); raises Unverified."""
    cfg = cfg or ux_request.config()
    if issue.get("state") != "open" or issue.get("pull_request"):
        raise Unverified("STATE")
    if (issue.get("user") or {}).get("login") != BOT:
        raise Unverified("AUTHOR")
    kind = kind_of(issue, cfg)
    request, fixture = identity(issue, kind, cfg)
    title = ux_request.title(cfg, kind, fixture=fixture, request=request)
    if kind == ux_request.REVIEW_KIND and not _ledger_ok(root, request, fixture, title):
        raise Unverified("LEDGER")
    verify = ux_request.verify_issue if kind == ux_request.REQUEST_KIND else ux_request.verify_review_issue
    try:
        number = verify(_Rows(open_rows), request, fixture, cfg)
    except ux_request.UxBlocked:
        # Everything else was checked above: another open issue says the same.
        raise Unverified("DUPLICATE") from None
    if number != issue.get("number"):
        raise Unverified("DUPLICATE")
    if kind == ux_request.REQUEST_KIND:
        sha = satisfied(root, issue, fixture, cfg)
        if sha is not None:
            return f"{SATISFIED}:{fixture}:{sha}"
    return f"{OK}:{KIND_NAMES[kind]}:{request}:{fixture}"


def marker(number: int, code: str) -> str:
    return f"<!-- {code.split(':', 1)[0]}:{number} -->"


def comment(number: int, line: str) -> str:
    if line.startswith(SATISFIED):
        text = (f"**`{SATISFIED}`**: la especificación visual de `{line.split(':')[1]}` ya está en main, completa "
                "y para la misma huella del prototipo que pide esta solicitud. No queda nada que derivar: la "
                "solicitud se cierra (CHG-1072). Si el prototipo cambia, T7 abre una solicitud nueva.")
    else:
        text = (f"**`{line}`**: la rutina UX no reconoce este issue con el formato de su tipo "
                "(`pilot/ux/ux_stage_v1.json`, CHG-1072), así que no lo trabaja. Queda con `ux-blocked` para que "
                "lo revise el owner.")
    return marker(number, line) + "\n" + text


def _gh(args: list[str], payload: dict | None = None):
    argv = ["gh", "api", *args] + (["--input", "-"] if payload is not None else [])
    done = subprocess.run(argv, input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60, env=gh_read_env(argv))
    if done.returncode != 0:
        raise RuntimeError("UX_ISSUE_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _flat(pages) -> list[dict]:
    return [x for page in pages or [] for x in (page if isinstance(page, list) else [page])
            if isinstance(x, dict)]


def run(repo: str, number: int, *, mark: bool, gh=_gh, root: Path = ROOT, cfg: dict | None = None) -> str:
    cfg = cfg or ux_request.config()
    issue = gh([f"repos/{repo}/issues/{number}"])
    if not isinstance(issue, dict) or issue.get("number") != number:
        raise RuntimeError("UX_ISSUE_GITHUB_FAILED")
    try:
        kind = kind_of(issue, cfg)
        rows = gh([f"repos/{repo}/issues?state=open&labels={cfg[kind]['label']}&per_page=100"])
        if not isinstance(rows, list):
            raise RuntimeError("UX_ISSUE_GITHUB_FAILED")
        line = check(issue, [x for x in rows if isinstance(x, dict)], cfg, root)
    except Unverified as exc:
        line = str(exc)
    if not mark or line.startswith(OK):
        return line
    own = _flat(gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"]))
    if not any(marker(number, line) in str(c.get("body", "")) for c in own):
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": comment(number, line)})
    if line.startswith(SATISFIED):
        gh(["-X", "PATCH", f"repos/{repo}/issues/{number}"], {"state": "closed", "state_reason": "completed"})
    else:
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"],
           {"labels": [cfg[ux_request.REQUEST_KIND]["blocked_label"]]})
    return line


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--number", type=int, required=True)
    parser.add_argument("--mark", action="store_true",
                        help="comment once and close (satisfied) or put ux-blocked (unverified)")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY") or route_identity.ROUTE_REPO
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or args.number < 1:
        print("UX_ISSUE_ARGS_INVALID", file=sys.stderr)
        return 2
    calls = [0]

    def counted(a, payload=None):
        calls[0] += 1
        return _gh(a, payload)

    try:
        line = run(repo, args.number, mark=args.mark, gh=counted, root=args.root.resolve())
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        print("UX_ISSUE_GITHUB_FAILED")
        print(f"API_CALLS:UX_ISSUE:{calls[0]}")
        return 2
    print(line)
    print(f"API_CALLS:UX_ISSUE:{calls[0]}")
    return 0 if line.startswith(OK) else 3 if line.startswith(SATISFIED) else 1


if __name__ == "__main__":
    raise SystemExit(main())
