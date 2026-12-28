"""CHG-1219 (E1-c): the destination gate of a request, in T7 and in CP3.6.

E1 has one destination, the sandbox (pilot/config/destinations.json). A request
with no destination label (route_identity.LABEL_DESTINATION_PREFIX) goes on exactly as before. A label that names no
enabled destination (in E1: every label), two labels, or a label that differs
from the destination the request already carries stops the request:

- T7 (admission): ``t7_filter`` takes the blocked request out of the run's list,
  so the other requests of the same run are admitted as before; ``t7_notice``
  comments the code once on the issue and adds the blocked label; the job
  then fails (the workflow's last step), so the route watchdog sees it too. The
  hourly sweep (``t7_pending_reconcile.select``) applies the same gate to the
  issue it already reads and never dispatches T7 for a blocked request.
- CP3.6 (chain): ``chain_code`` holds the request for this sweep, with no effect
  and no state change. Removing the wrong label lets the next sweep go on.

Label names are compared in lower case: GitHub label names are case-insensitive,
so a name like ``LF-Destino-Saly`` is a destination label, written in any case.
route_identity.destination_labels itself is unchanged (CHG-1217).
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

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Loaded by path (this file also runs as a script), never from sys.path.
route_identity = _load("lf_route_identity", "pilot/config/route_identity.py")
destinations = _load("lf_destinations", "pilot/config/destinations.py")

UNKNOWN = "DESTINO_DESCONOCIDO"
MULTIPLE = "DESTINO_MULTIPLE"
CHANGED = "DESTINO_CAMBIADO"
INCOHERENT = "REGISTRO_DESTINO_INCOHERENTE"
INVALID = "DESTINATIONS_INVALID"
CODES = (UNKNOWN, MULTIPLE, CHANGED, INCOHERENT, INVALID)
PREFIX = route_identity.LABEL_DESTINATION_PREFIX
LABEL_BLOCKED = route_identity.LABEL_REQUEST_BLOCKED
SLUG = re.compile(r"req-([1-9][0-9]{0,8})\Z")
LIST_LINE = re.compile(r"pilot/runs/(req-[1-9][0-9]{0,8})/request[.]md\Z")


def marker(request: str, code: str) -> str:
    return f"<!-- LF_DESTINATION_BLOCK:{request}:{code} -->"


MARKER = re.compile(r"<!-- LF_DESTINATION_BLOCK:(req-[1-9][0-9]{0,8}):([A-Z_]+) -->")


def labels_of(issue) -> list[str]:
    """The issue's destination labels, names in lower case first (CHG-1219)."""
    names = []
    for label in (issue or {}).get("labels") or ():
        name = label.get("name") if isinstance(label, dict) else label
        if isinstance(name, str):
            names.append(name.lower())
    return route_identity.destination_labels(names)


def _recorded(request: str, root: Path) -> str:
    if not (isinstance(request, str) and SLUG.fullmatch(request)):
        # Allow-listed synthetic requests (request_lifecycle) have no issue and
        # no destination: the sandbox, as before.
        return destinations.SANDBOX
    try:
        return destinations.request_destination(request, root=root)
    except destinations.DestinationError as exc:
        raise _Blocked(INCOHERENT if INCOHERENT in str(exc) else INVALID) from exc


class _Blocked(Exception):
    pass


def admission_code(request: str, issue, *, root: Path = ROOT) -> str | None:
    """T7: None when the request goes to the sandbox as before, else its code."""
    try:
        labels = labels_of(issue)
        if len(labels) > 1:
            return MULTIPLE
        target = "sandbox"
        if labels:
            target = destinations.label_destination(labels[0], root=root)
            if target is None:
                return UNKNOWN
        if _recorded(request, root) != target:
            return INCOHERENT
        return None
    except _Blocked as exc:
        return str(exc)
    except destinations.DestinationError:
        return INVALID


def chain_code(request: str, issue, *, root: Path = ROOT) -> str | None:
    """CP3.6: None when the issue's labels still match the request's destination."""
    try:
        recorded = _recorded(request, root)
        # The sandbox never takes a label (destinations.validate): no file read.
        label = (None if recorded == destinations.SANDBOX
                 else destinations.load(root=root)[recorded]["label"])
        expected = [] if label is None else [label]
        return None if labels_of(issue) == expected else CHANGED
    except _Blocked as exc:
        return str(exc)
    except (destinations.DestinationError, KeyError):
        return INVALID


# --------------------------------------------------------------------------- CP3.6 notice
# CHG-1220: a CP3.6 hold is explained once on the request issue. Its own marker,
# so T7's release (released_after, MARKER) never counts it.
HOLD_MARKER = re.compile(r"<!-- LF_DESTINATION_HOLD:(req-[1-9][0-9]{0,8}):([A-Z_]+) -->")


def hold_marker(request: str, code: str) -> str:
    return f"<!-- LF_DESTINATION_HOLD:{request}:{code} -->"


def hold_body(request: str, code: str) -> str:
    why, how = {
        CHANGED: (f"las etiquetas `{PREFIX}…` del issue no coinciden con el destino del pedido "
                  "(en E1, el sandbox, que no lleva etiqueta).",
                  f"Quita la etiqueta `{PREFIX}…` y el pedido sigue solo en el próximo barrido. "
                  "En E1 un pedido no puede cambiar de destino; para otro destino hace falta un pedido nuevo."),
        INCOHERENT: ("el destino guardado del pedido (`destination.json`) no coincide con lo que la ruta admite.",
                     "Lo revisa el owner: la ruta no lo corrige sola."),
        INVALID: ("la lista de destinos de la ruta (`pilot/config/destinations.json`) no es válida.",
                  "Se corrige por PR en la lista; el pedido sigue solo en el barrido siguiente."),
    }.get(code, ("el destino no se pudo verificar.", "Lo revisa el owner."))
    return (hold_marker(request, code) + "\n**Destino del pedido** (CP3.6, CHG-1220): `" + code + "`: "
            + why + " La cadena queda retenida, sin efectos: no se crean ramas, reclamos ni intentos "
              "y su estado no cambia. " + how + f" La etiqueta `{LABEL_BLOCKED}` solo marca el aviso; "
              "quitarla no hace falta para seguir.")


def cp36_notice(request: str, issue, code: str, *, comments, comment, add_label) -> str:
    """Explain a CP3.6 hold once on the request issue.

    The issue is the one request_state already read. With LABEL_BLOCKED
    on it the request is already flagged: nothing is read or written, so the
    following sweeps cost no call. Without it: one comments read, the notice if
    its marker is not there yet, and the label (which then stops the reads)."""
    if code not in (CHANGED, INCOHERENT, INVALID) or not isinstance(issue, dict):
        return "DESTINATION_NOTICE_SKIPPED"
    names = {str((x or {}).get("name", "")).lower() for x in issue.get("labels") or [] if isinstance(x, dict)}
    if LABEL_BLOCKED in names:
        print("API_CALLS:CP36_DESTINATION_NOTICE:0")
        return "DESTINATION_NOTICE_ALREADY_FLAGGED"
    number = int(request[4:])
    rows = comments(number)
    sign = hold_marker(request, code)
    posted = any(isinstance(c, dict) and sign in str(c.get("body") or "")
                 and (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT for c in rows or ())
    if not posted:
        comment(number, hold_body(request, code))
    add_label(number, LABEL_BLOCKED)
    print(f"API_CALLS:CP36_DESTINATION_NOTICE:{2 if posted else 3}")
    return "DESTINATION_NOTICE_LABELLED" if posted else "DESTINATION_NOTICE_POSTED"


def released_after(comments, request: str) -> str:
    """created_at of the route's latest destination-block notice for request ("" if none).

    T7 runs created before it are not counted by the hourly sweep once the
    gate passes again: the owner removed the wrong label (CHG-1219)."""
    latest = ""
    for comment in comments or ():
        if not isinstance(comment, dict):
            continue
        if (comment.get("user") or {}).get("login") != route_identity.ACTIONS_BOT:
            continue
        found = MARKER.search(str(comment.get("body") or ""))
        if found and found.group(1) == request:
            latest = max(latest, str(comment.get("created_at") or ""))
    return latest


# --------------------------------------------------------------------------- T7 CLI

def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("DESTINATION_GATE_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _repository() -> str:
    # The route compares with its fixed value; the environment alone never decides.
    if os.environ.get("GITHUB_REPOSITORY") != route_identity.ROUTE_REPO:
        raise SystemExit("DESTINATION_GATE_REPO_INVALID")
    return route_identity.ROUTE_REPO


def t7_filter(listing: Path, blocked: Path, *, root: Path = ROOT, gh=_gh) -> list[str]:
    """Remove blocked requests from T7's list; write ``<request> <code>`` lines to blocked."""
    repo = _repository()
    lines = [line for line in listing.read_text("utf-8").splitlines() if line.strip()]
    kept, out, calls = [], [], 0
    for line in lines:
        match = LIST_LINE.fullmatch(line)
        if match is None:
            raise SystemExit("DESTINATION_GATE_LIST_INVALID")
        request = match.group(1)
        issue = gh([f"repos/{repo}/issues/{request[4:]}"])
        calls += 1
        code = admission_code(request, issue, root=root)
        if code is None:
            kept.append(line)
        else:
            out.append(f"{request} {code}")
    listing.write_text("".join(x + "\n" for x in kept), "utf-8")
    if out:
        with blocked.open("a", encoding="utf-8") as handle:
            handle.write("".join(x + "\n" for x in out))
    notices = [f"- DESTINATION_GATE_BLOCKED:{x.replace(' ', ':')}" for x in out]
    print("\n".join(notices + [f"API_CALLS:T7_DESTINATION:{calls}"]))
    return out


def body(request: str, code: str) -> str:
    why = {
        UNKNOWN: f"la etiqueta `{PREFIX}…` no nombra un destino habilitado. En E1 el único destino "
                 "es el sandbox, que no lleva etiqueta.",
        MULTIPLE: f"el issue tiene más de una etiqueta `{PREFIX}…`.",
        INCOHERENT: "el destino guardado del pedido no coincide con sus etiquetas.",
        INVALID: "la lista de destinos de la ruta no es válida.",
    }.get(code, "el destino no se pudo verificar.")
    return (marker(request, code) + "\n**Destino del pedido** (T7, CHG-1219): `" + code + "`: " + why
            + " El pedido no se admite. Quita la etiqueta equivocada y la ruta lo retoma sola "
              "en el próximo barrido; no hace falta otro cambio.")


def t7_notice(blocked: Path, *, gh=_gh) -> int:
    repo = _repository()
    if not blocked.is_file():
        print("DESTINATION_NOTICE_NONE")
        return 0
    failed = False
    for line in blocked.read_text("utf-8").splitlines():
        request, _, code = line.partition(" ")
        match = SLUG.fullmatch(request)
        if match is None or code not in CODES:
            print("DESTINATION_NOTICE_LINE_INVALID")
            failed = True
            continue
        number = match.group(1)
        try:
            issue = gh([f"repos/{repo}/issues/{number}"])
            if (not isinstance(issue, dict) or issue.get("pull_request")
                    or issue.get("state") != "open"):
                print(f"{request}:DESTINATION_NOTICE_ISSUE_NOT_OPEN")
                continue
            comments = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"])
            flat = [c for page in comments or [] for c in (page if isinstance(page, list) else [page])]
            sign = marker(request, code)
            if not any(sign in str(c.get("body") or "") and (c.get("user") or {}).get("login")
                       == route_identity.ACTIONS_BOT for c in flat if isinstance(c, dict)):
                gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": body(request, code)})
            gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"],
               {"labels": [route_identity.LABEL_REQUEST_BLOCKED]})
            print(f"{request}:DESTINATION_NOTICE_POSTED:{code}")
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            print(f"{request}:DESTINATION_NOTICE_FAILED:{type(exc).__name__}")
            failed = True
    return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--t7-filter", type=Path)
    mode.add_argument("--t7-notice", type=Path)
    parser.add_argument("--blocked", type=Path)
    args = parser.parse_args(argv)
    if args.t7_filter is not None:
        if args.blocked is None:
            raise SystemExit("DESTINATION_GATE_BLOCKED_FILE_MISSING")
        t7_filter(args.t7_filter, args.blocked)
        return 0
    return t7_notice(args.t7_notice)


if __name__ == "__main__":
    raise SystemExit(main())
