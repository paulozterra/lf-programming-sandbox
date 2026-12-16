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
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys

from pilot.ux import ux_request

CODE = "UX_RUTINA_SIN_RESPUESTA"
BOT = "github-actions[bot]"
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
REQUEST = re.compile(r"^- Pedido: `(req-([1-9][0-9]*))`$", re.M)


def marker(number: int) -> str:
    return f"<!-- {CODE}:{number} -->"


def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("UX_WATCHDOG_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _flat(pages) -> list[dict]:
    return [x for page in pages or [] for x in (page if isinstance(page, list) else [page])
            if isinstance(x, dict)]


def _when(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(str(text).replace("Z", "+00:00"))


def silent(issue: dict, open_heads: set[str], now: dt.datetime, cfg: dict) -> str | None:
    """The ficha of a silent UX request, or None when the routine answered or
    the silence is still within the configured hours."""
    prefix = cfg["issue"]["title_prefix"]
    title = str(issue.get("title", ""))
    fixture = title[len(prefix):] if title.startswith(prefix) else ""
    if not FIXTURE.fullmatch(fixture) or (issue.get("user") or {}).get("login") != BOT:
        return None
    labels = {x.get("name") for x in issue.get("labels") or [] if isinstance(x, dict)}
    if cfg["issue"]["working_label"] in labels or cfg["issue"]["blocked_label"] in labels:
        return None
    if f"lf/ux/{fixture}" in open_heads:
        return None
    if now - _when(issue["created_at"]) < dt.timedelta(hours=cfg["routine_silence_alert_hours"]):
        return None
    return fixture


def body(number: int, fixture: str, hours: int) -> str:
    return "\n".join([
        marker(number),
        f"**`{CODE}`**: la solicitud UX #{number} (`{fixture}`) lleva más de {hours} h abierta sin que la rutina "
        "UX la tome (sin `ux-working`, sin `ux-blocked` y sin PR `lf/ux/" + fixture + "`).",
        "",
        "Revisa que la rutina programada esté creada y activa (`pilot/ux/RUTINA_UX.md`) y que tenga la clave de "
        "prototipos en su entorno privado. Este aviso no cambia el pedido: en modo sombra sigue; en modo "
        "obligatorio sigue esperando su especificación visual.",
    ])


def _posted(repo: str, number: int, sign: str, gh) -> bool:
    comments = _flat(gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"]))
    return any(sign in str(c.get("body", "")) and (c.get("user") or {}).get("login") == BOT
               for c in comments)


def sweep(repo: str, now: dt.datetime | None = None, gh=_gh, cfg: dict | None = None) -> list[str]:
    cfg = cfg or ux_request.config()
    now = now or dt.datetime.now(dt.timezone.utc)
    label = cfg["issue"]["label"]
    issues = [x for x in _flat(gh(["--paginate", "--slurp",
                                   f"repos/{repo}/issues?state=open&labels={label}&per_page=100"]))
              if not x.get("pull_request")]
    if not issues:
        return ["UX_WATCHDOG_NONE"]
    pulls = _flat(gh(["--paginate", "--slurp", f"repos/{repo}/pulls?state=open&per_page=100"]))
    heads = {str((p.get("head") or {}).get("ref")) for p in pulls
             if ((p.get("head") or {}).get("repo") or {}).get("full_name") == repo}
    out = []
    for issue in sorted(issues, key=lambda x: int(x["number"])):
        number = int(issue["number"])
        fixture = silent(issue, heads, now, cfg)
        if fixture is None:
            out.append(f"{number}:UX_WATCHDOG_OK")
            continue
        text = body(number, fixture, cfg["routine_silence_alert_hours"])
        targets = [number] + [int(m.group(2)) for m in REQUEST.finditer(str(issue.get("body", "")))]
        for target in targets:
            if target != number:
                request = gh([f"repos/{repo}/issues/{target}"])
                if (not isinstance(request, dict) or request.get("state") != "open"
                        or request.get("pull_request")):
                    continue
            if _posted(repo, target, marker(number), gh):
                continue
            gh(["-X", "POST", f"repos/{repo}/issues/{target}/comments"], {"body": text})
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
    try:
        for line in sweep(repo):
            print(line)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print("UX_WATCHDOG_FAILED:" + type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
