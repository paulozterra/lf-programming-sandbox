"""CHG-1003: the UX routine's silence alert (owner decision 16/12/2026).

The route watchdog (``request_stage_watchdog``) only checks that the next
workflow ran after each Train merge. A request paused by the UX stage ends its
T7 run green (a PG-10 stop is exit 0), so it is never ``PEDIDO_ESTANCADO``:
that part needs no change. What it cannot see is a UX routine that never
answers. This sweep, run by the scheduled route watchdog, looks at every open
``UX_REQUEST`` issue:

* the routine answered if the issue has its working or blocked label, or an
  open PR from ``lf/ux/<ficha>`` exists;
* otherwise, once the issue is older than ``routine_silence_alert_hours``, it
  comments ``UX_RUTINA_SIN_RESPUESTA`` once on the UX request and once on each
  open request issue it names.

It never closes, labels or changes anything else, and never stops a request.

CHG-1011/1012 (API budget, owner 16/12/2026): the open-PR listing is read only
when some issue is a silence candidate; the UX issue's own alert is posted
last and carries the requests it covered (``seal``), so a later run reads one
comment page instead of every request again; ``API_CALLS:UX_WATCHDOG:<n>``.

CHG-1072 (prompt of 19/12/2026): it also covers the open ``UX_REVIEW`` issues
(label ``ux-review``, opened by T48): one silent for the same hours, without
``ux-working`` or ``ux-blocked``, gets the alert once on itself (its request
is already closed, so no request issue is commented). A ``UX_REQUEST`` whose
visual spec is already in main, complete and for the same prototype
fingerprint (``ux_issue.satisfied``) is not silent: it prints
``UX_REQUEST_SATISFIED`` and the routine closes it. Both formats come from
ux_stage_v1.json. One more read per run: the ux-review listing.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import datetime as dt
import importlib.util
import json
import os
import re
import subprocess
import sys

from pilot.ux import ux_issue, ux_request
from pilot.github_tokens import gh_read_env
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

CODE = "UX_RUTINA_SIN_RESPUESTA"
BOT = route_identity.ACTIONS_BOT
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
ROOT = ux_issue.ROOT
KINDS = (ux_request.REQUEST_KIND, ux_request.REVIEW_KIND)


def marker(number: int) -> str:
    return f"<!-- {CODE}:{number} -->"


SEAL = re.compile(r"<!-- " + CODE + r"_COVERED:([1-9][0-9]*):((?:[1-9][0-9]*)(?:,[1-9][0-9]*)*)? -->")


def seal(number: int, requests: list[int]) -> str:
    """The requests the UX issue's alert covered (checked, alerted or closed)."""
    return f"<!-- {CODE}_COVERED:{number}:{','.join(str(r) for r in sorted(set(requests)))} -->"


def sealed(comments: list[dict], number: int) -> set[int] | None:
    """Requests already covered by the bot's sealed alert on the UX issue."""
    for c in comments:
        if (c.get("user") or {}).get("login") != BOT:
            continue
        for m in SEAL.finditer(str(c.get("body", ""))):
            if int(m.group(1)) == number:
                return {int(x) for x in (m.group(2) or "").split(",") if x}
    return None


def _gh(args: list[str], payload: dict | None = None):
    argv = ["gh", "api", *args] + (["--input", "-"] if payload is not None else [])
    # CHG-1015: a read uses LF_GH_READ_TOKEN when the workflow exposes it; writes keep GH_TOKEN.
    done = subprocess.run(argv, input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60, env=gh_read_env(argv))
    if done.returncode != 0:
        raise RuntimeError("UX_WATCHDOG_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _flat(pages) -> list[dict]:
    return [x for page in pages or [] for x in (page if isinstance(page, list) else [page])
            if isinstance(x, dict)]


def _when(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def kind_of(issue: dict, cfg: dict) -> str | None:
    labels = {x.get("name") for x in issue.get("labels") or [] if isinstance(x, dict)}
    kinds = [k for k in KINDS if cfg[k]["label"] in labels]
    return kinds[0] if len(kinds) == 1 else None


def silent(issue: dict, open_heads: set[str], now: dt.datetime, cfg: dict) -> str | None:
    """The ficha of a silent UX request or review, or None when the routine
    answered or the silence is still within the configured hours."""
    kind = kind_of(issue, cfg)
    if kind is None:
        return None
    head = ux_request.pattern(cfg, kind, "title", whole=True).fullmatch(str(issue.get("title", "")))
    fixture = head.group("fixture") if head else ""
    if not FIXTURE.fullmatch(fixture) or (issue.get("user") or {}).get("login") != BOT:
        return None
    labels = {x.get("name") for x in issue.get("labels") or [] if isinstance(x, dict)}
    if cfg["issue"]["working_label"] in labels or cfg["issue"]["blocked_label"] in labels:
        return None
    if kind == ux_request.REQUEST_KIND and f"lf/ux/{fixture}" in open_heads:
        return None
    if now - _when(issue["created_at"]) < dt.timedelta(hours=cfg["routine_silence_alert_hours"]):
        return None
    return fixture


def body(number: int, fixture: str, hours: int, kind: str = ux_request.REQUEST_KIND) -> str:
    if kind == ux_request.REVIEW_KIND:
        return "\n".join([
            marker(number),
            f"**`{CODE}`**: la revisión UX #{number} (`{fixture}`) lleva más de {hours} h abierta sin que la rutina "
            "UX la tome (sin `ux-working` y sin `ux-blocked`).",
            "",
            "Revisa que la rutina programada esté creada y activa (`pilot/ux/RUTINA_UX.md`) y que valide este issue "
            "con `pilot.ux.ux_issue` (CHG-1072). El pedido ya cerró: este aviso no lo cambia.",
        ])
    return "\n".join([
        marker(number),
        f"**`{CODE}`**: la solicitud UX #{number} (`{fixture}`) lleva más de {hours} h abierta sin que la rutina "
        "UX la tome (sin `ux-working`, sin `ux-blocked` y sin PR `lf/ux/" + fixture + "`).",
        "",
        "Revisa que la rutina programada esté creada y activa (`pilot/ux/RUTINA_UX.md`) y que tenga la clave de "
        "prototipos en su entorno privado. Este aviso no cambia el pedido: en modo sombra sigue; en modo "
        "obligatorio sigue esperando su especificación visual.",
    ])


def _comments(repo: str, number: int, gh) -> list[dict]:
    return _flat(gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"]))


def _has(comments: list[dict], sign: str) -> bool:
    return any(sign in str(c.get("body", "")) and (c.get("user") or {}).get("login") == BOT
               for c in comments)


def _posted(repo: str, number: int, sign: str, gh) -> bool:
    return _has(_comments(repo, number, gh), sign)


def sweep(repo: str, now: dt.datetime | None = None, gh=_gh, cfg: dict | None = None,
          root=ROOT) -> list[str]:
    cfg = cfg or ux_request.config()
    now = now or dt.datetime.now(dt.timezone.utc)
    issues, seen = [], set()
    for kind in KINDS:   # CHG-1072: requests and reviews, each with its own format
        label = cfg[kind]["label"]
        for x in _flat(gh(["--paginate", "--slurp", f"repos/{repo}/issues?state=open&labels={label}&per_page=100"])):
            if not x.get("pull_request") and kind_of(x, cfg) == kind and x.get("number") not in seen:
                seen.add(x.get("number"))
                issues.append(x)
    if not issues:
        return ["UX_WATCHDOG_NONE"]
    # CHG-1012: the open PRs only matter for an issue that is otherwise silent.
    heads: set[str] = set()
    if any(silent(issue, set(), now, cfg) is not None for issue in issues):
        pulls = _flat(gh(["--paginate", "--slurp", f"repos/{repo}/pulls?state=open&per_page=100"]))
        heads = {str((p.get("head") or {}).get("ref")) for p in pulls
                 if ((p.get("head") or {}).get("repo") or {}).get("full_name") == repo}
    out = []
    for issue in sorted(issues, key=lambda x: int(x["number"])):
        number = int(issue["number"])
        fixture = silent(issue, heads, now, cfg)
        kind = kind_of(issue, cfg)
        if fixture is not None and kind == ux_request.REQUEST_KIND \
                and ux_issue.satisfied(root, issue, fixture, cfg) is not None:
            # CHG-1072: its spec is already in main; the routine closes it.
            out.append(f"{number}:{ux_issue.SATISFIED}")
            continue
        if fixture is None:
            out.append(f"{number}:UX_WATCHDOG_OK")
            continue
        text = body(number, fixture, cfg["routine_silence_alert_hours"], kind)
        lines = ux_request.pattern(cfg, kind, "request_line", whole=False).finditer(str(issue.get("body", "")))
        # A review's request is already closed: only the review gets the alert.
        requests = [] if kind == ux_request.REVIEW_KIND else \
            [int(m.group("request")[4:]) for m in lines if int(m.group("request")[4:]) != number]
        own = _comments(repo, number, gh)
        covered = sealed(own, number)
        if covered is not None and set(requests) <= covered:
            # CHG-1012: every request it names was already covered.
            out.append(f"{number}:{CODE}")
            continue
        for target in requests:
            request = gh([f"repos/{repo}/issues/{target}"])
            if (not isinstance(request, dict) or request.get("state") != "open"
                    or request.get("pull_request")):
                continue
            if _posted(repo, target, marker(number), gh):
                continue
            gh(["-X", "POST", f"repos/{repo}/issues/{target}/comments"], {"body": text})
        # The UX issue's own alert goes last, sealed with what it covered: a
        # failure above leaves it unsealed and the next run checks again.
        if not _has(own, marker(number)):
            gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"],
               {"body": text + "\n" + seal(number, requests)})
        out.append(f"{number}:{CODE}")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true", required=True)
    parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("UX_WATCHDOG_REPO_INVALID", file=sys.stderr)
        return 1
    calls = [0]

    def counted(args, payload=None):
        calls[0] += 1
        return _gh(args, payload)

    try:
        for line in sweep(repo, gh=counted):
            print(line)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print("UX_WATCHDOG_FAILED:" + type(exc).__name__)
        print(f"API_CALLS:UX_WATCHDOG:{calls[0]}")
        return 1
    print(f"API_CALLS:UX_WATCHDOG:{calls[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
