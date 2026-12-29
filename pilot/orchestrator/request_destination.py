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

CHG-1224 (E2-d): T7's controls for a label that names a listed destination
other than the sandbox, cheapest first; the first one that fails is the code:

1. the destination is on, else ``DESTINO_DESHABILITADO`` (``saly`` today);
2. it accepts the request's ficha (``destinations.check_ficha``), else
   ``DESTINO_FICHA_NO_HABILITADA``; a request whose screen cannot be resolved
   is refused with the same code, never let through;
3. it is the destination the request already carries;
4. a repository admin (never a bot) put the label that is on the issue now,
   else ``DESTINO_ETIQUETA_NO_AUTORIZADA``. Only this one reads GitHub (the
   issue's events and one permission), and only for a destination that is on.

A request without a destination label reaches none of them.

CHG-1225 (E2-e): a request that passes them all but has no destination.json yet
is ``DESTINO_SIN_REGISTRAR``: not admitted and not an error. T7 writes the file
in an owner-merged draft (destination_draft.py) and the sweep admits the
request when it is on main.

CHG-1226: a label put through an app (the event's ``performed_via_github_app``,
as when a Claude session labels with the owner's account) is not an admin's own.
If GitHub fails while reading who put it, only that request is refused, with
``DESTINO_AUTOR_NO_COMPROBADO``; the others of the run go on and the sweep tries
again by itself.

CHG-1227: T7 runs blocked again with the same code (the push and the Train
hand-off of one merge, or GitHub failing twice) refresh the one notice with their
time, so the sweep forgives them too. The author's reads and the notice are tried
up to three times in the same run before giving up.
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
import time
from datetime import datetime, timezone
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
DISABLED = "DESTINO_DESHABILITADO"
FICHA = "DESTINO_FICHA_NO_HABILITADA"           # destinations.check_ficha
NOT_ADMIN = "DESTINO_ETIQUETA_NO_AUTORIZADA"
UNREAD = "DESTINO_AUTOR_NO_COMPROBADO"          # CHG-1226: GitHub failed, not the label
CODES = (UNKNOWN, MULTIPLE, CHANGED, INCOHERENT, INVALID, DISABLED, FICHA, NOT_ADMIN, UNREAD)
PENDING = "DESTINO_SIN_REGISTRAR"                # CHG-1225: not a block, never in CODES
DRAFT_PREFIX = next(x for x in route_identity.BRANCH_PREFIXES if x.endswith("/chain-destination/"))
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\Z")      # never a "[bot]"
PREFIX = route_identity.LABEL_DESTINATION_PREFIX
LABEL_BLOCKED = route_identity.LABEL_REQUEST_BLOCKED
SLUG = re.compile(r"req-([1-9][0-9]{0,8})\Z")
LIST_LINE = re.compile(r"pilot/runs/(req-[1-9][0-9]{0,8})/request[.]md\Z")


def marker(request: str, code: str) -> str:
    return f"<!-- LF_DESTINATION_BLOCK:{request}:{code} -->"


MARKER = re.compile(r"<!-- LF_DESTINATION_BLOCK:(req-[1-9][0-9]{0,8}):([A-Z_]+) -->")
# CHG-1227: when T7 last blocked the request with that code, in the same notice.
AGAIN = re.compile(r"<!-- LF_DESTINATION_BLOCK_AGAIN:([0-9TZ:-]{20}) -->")
WAITS = (2, 5)                                   # seconds before the 2nd and 3rd try
GITHUB_ERRORS = (RuntimeError, ValueError, OSError, subprocess.SubprocessError)


def _tried(call):
    """``call()``, again after each of WAITS while GitHub fails (CHG-1227)."""
    for wait in WAITS:
        try:
            return call()
        except GITHUB_ERRORS:
            time.sleep(wait)
    return call()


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
        name = destinations.request_destination(request, root=root)
        if name != destinations.SANDBOX:
            _check_record(name, request, root)
        return name
    except destinations.DestinationError as exc:
        raise _Blocked(INCOHERENT if INCOHERENT in str(exc) else INVALID) from exc


class _Blocked(Exception):
    pass


def _record_path(request: str, root: Path) -> Path:
    return Path(root) / destinations.REQUESTS_ROOT / request / destinations.REQUEST_FILE


def _check_record(name: str, request: str, root: Path) -> None:
    """CHG-1225: the other fields of a destination.json that names ``name``."""
    value = json.loads(_record_path(request, root).read_text("utf-8"))
    if (value["product_repo"] != destinations.load(root=root)[name]["repo"]
            or not SHA.fullmatch(str(value["product_base_sha_at_t7"]))
            or not LOGIN.fullmatch(str(value["labeled_by"]))
            or not STAMP.fullmatch(str(value["labeled_at"]))):
        raise _Blocked(INCOHERENT)


def _listed(label: str, root: Path) -> tuple[str, dict] | None:
    """The listed destination, on or off, that ``label`` names (CHG-1224)."""
    for name, item in destinations.load(root=root).items():
        if item["label"] is not None and item["label"] == label:
            return name, item
    return None


def _check_ficha(target: str, request: str, root: Path) -> None:
    """CHG-1224: the request's screen, as T7 resolves it, is in the
    destination's list. A screen that cannot be resolved is not in it."""
    path = Path(root) / destinations.REQUESTS_ROOT / request / "request.md"
    catalog = _load("lf_request_catalog", "analysis/host/request_catalog.py")
    try:
        if path.is_symlink():
            raise _Blocked(FICHA)
        code, _ = catalog.resolve(Path(root), path.read_bytes())
        destinations.check_ficha(target, code, root=root)
    except (OSError, catalog.CatalogueBlocked) as exc:
        raise _Blocked(FICHA) from exc
    except destinations.DestinationError as exc:
        raise _Blocked(FICHA if FICHA in str(exc) else INVALID) from exc


def label_event(label: str, events) -> tuple[str, str] | None:
    """Who put ``label`` on the issue and when, from the issue's events (oldest
    first): the actor of its last event, when that event added it. None when an
    app put it (CHG-1226): the event then names the person the app acts for."""
    rows = [e for e in events or () if isinstance(e, dict) and e.get("event") in ("labeled", "unlabeled")
            and str((e.get("label") or {}).get("name") or "").lower() == label]
    if not rows or rows[-1]["event"] != "labeled" or rows[-1].get("performed_via_github_app"):
        return None
    login = (rows[-1].get("actor") or {}).get("login")
    at = str(rows[-1].get("created_at") or "")
    return (login, at) if isinstance(login, str) and LOGIN.fullmatch(login) and STAMP.fullmatch(at) else None


def issue_events(gh, repo: str, number: int) -> list:
    pages = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/events?per_page=100"])
    return [e for page in pages or [] for e in (page if isinstance(page, list) else [page])]


def _by_admin(label: str, number: int, events, permission) -> bool:
    if events is None or permission is None:
        return False                             # no way to check it: refused
    found = label_event(label, events(number))
    if found is None:
        return False
    value = permission(found[0])
    return isinstance(value, dict) and value.get("permission") == "admin"


def admission_code(request: str, issue, *, root: Path = ROOT, events=None,
                   permission=None) -> str | None:
    """T7: None when the request goes to its destination (the sandbox as
    before), else its code. ``events(number)`` lists the issue's events and
    ``permission(login)`` reads a collaborator's permission; both are called
    only for a destination that is on (CHG-1224)."""
    try:
        labels = labels_of(issue)
        if len(labels) > 1:
            return MULTIPLE
        target = "sandbox"
        if labels:
            listed = _listed(labels[0], root)
            if listed is None:
                return UNKNOWN
            target, item = listed
            if not item["enabled"]:
                return DISABLED
            _check_ficha(target, request, root)
        recorded = _recorded(request, root)
        path = _record_path(request, root)
        pending = (target != destinations.SANDBOX and recorded == destinations.SANDBOX
                   and not path.exists() and not path.is_symlink())
        if recorded != target and not pending:
            return INCOHERENT
        if labels:
            try:
                by_admin = _by_admin(labels[0], int(request[4:]), events, permission)
            except GITHUB_ERRORS:
                return UNREAD                    # CHG-1226: only this request
            if not by_admin:
                return NOT_ADMIN
        return PENDING if pending else None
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
    """Time of the route's latest destination block notified for request ("" if none):
    the notice's created_at, or its last refresh (CHG-1227).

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
            again = AGAIN.search(str(comment.get("body") or ""))
            latest = max(latest, str(comment.get("created_at") or ""),
                         again.group(1) if again and STAMP.fullmatch(again.group(1)) else "")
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


def t7_filter(listing: Path, blocked: Path, *, pending: Path | None = None, root: Path = ROOT,
              gh=_gh) -> list[str]:
    """Remove blocked requests from T7's list; write ``<request> <code>`` lines to blocked.

    A request whose destination is still to be recorded also leaves the list,
    and its name goes to ``pending`` (CHG-1225); without that file it blocks."""
    repo = _repository()
    lines = [line for line in listing.read_text("utf-8").splitlines() if line.strip()]
    kept, out, waiting, calls = [], [], [], 0

    def events(number):
        def read():
            nonlocal calls
            calls += 1
            return issue_events(gh, repo, number)
        return _tried(read)

    def permission(login):
        def read():
            nonlocal calls
            calls += 1
            return gh([f"repos/{repo}/collaborators/{login}/permission"])
        return _tried(read)

    for line in lines:
        match = LIST_LINE.fullmatch(line)
        if match is None:
            raise SystemExit("DESTINATION_GATE_LIST_INVALID")
        request = match.group(1)
        issue = gh([f"repos/{repo}/issues/{request[4:]}"])
        calls += 1
        code = admission_code(request, issue, root=root, events=events, permission=permission)
        if code is None:
            kept.append(line)
        elif code == PENDING and pending is not None:
            waiting.append(request)
        else:
            out.append(f"{request} {INCOHERENT if code == PENDING else code}")
    listing.write_text("".join(x + "\n" for x in kept), "utf-8")
    if out:
        with blocked.open("a", encoding="utf-8") as handle:
            handle.write("".join(x + "\n" for x in out))
    if waiting:
        with pending.open("a", encoding="utf-8") as handle:
            handle.write("".join(x + "\n" for x in waiting))
    notices = [f"- DESTINATION_GATE_BLOCKED:{x.replace(' ', ':')}" for x in out]
    notices += [f"- DESTINATION_GATE_PENDING:{x}" for x in waiting]
    print("\n".join(notices + [f"API_CALLS:T7_DESTINATION:{calls}"]))
    return out


def body(request: str, code: str) -> str:
    why = {
        UNKNOWN: f"la etiqueta `{PREFIX}…` no nombra un destino de la ruta. El sandbox no lleva "
                 "etiqueta.",
        DISABLED: f"el destino de la etiqueta `{PREFIX}…` existe, pero está apagado. Lo enciende el owner "
                  "por PR; la etiqueta sola no basta.",
        FICHA: "el destino no acepta la ficha de este pedido, o la ficha no se pudo identificar.",
        NOT_ADMIN: f"la etiqueta `{PREFIX}…` no la puso un administrador del repositorio desde GitHub. Una "
                   "etiqueta puesta por un bot o a través de una app no cuenta.",
        UNREAD: f"GitHub no respondió al comprobar quién puso la etiqueta `{PREFIX}…`.",
        MULTIPLE: f"el issue tiene más de una etiqueta `{PREFIX}…`.",
        INCOHERENT: "el destino guardado del pedido no coincide con sus etiquetas.",
        INVALID: "la lista de destinos de la ruta no es válida.",
    }.get(code, "el destino no se pudo verificar.")
    return (marker(request, code) + "\n**Destino del pedido** (T7, CHG-1219): `" + code + "`: " + why
            + " El pedido no se admite. " + (
                "Un administrador debe quitar la etiqueta y volver a ponerla; la ruta retoma el pedido sola "
                "en el próximo barrido." if code == NOT_ADMIN else
                "No hay que hacer nada: la ruta lo vuelve a comprobar en el próximo barrido."
                if code == UNREAD else
                "Quita la etiqueta equivocada y la ruta lo retoma sola "
                "en el próximo barrido; no hace falta otro cambio."))


def _notify(repo: str, request: str, code: str, gh, done: list) -> str:
    """One notice per request and code. Blocked again: the same comment is
    refreshed, not repeated (CHG-1227). Safe to call again after a failure: the
    comments are read first, so one that did get posted is not posted twice.
    ``done`` keeps what this run already wrote: its own retry is not a new block."""
    number = request[4:]
    issue = gh([f"repos/{repo}/issues/{number}"])
    if not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open":
        return "DESTINATION_NOTICE_ISSUE_NOT_OPEN"
    comments = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"])
    flat = [c for page in comments or [] for c in (page if isinstance(page, list) else [page])]
    sign = marker(request, code)
    mine = [c for c in flat if isinstance(c, dict) and sign in str(c.get("body") or "")
            and (c.get("user") or {}).get("login") == route_identity.ACTIONS_BOT]
    if not mine:
        done[:] = ["POSTED"]                     # before: its answer may be lost
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": body(request, code)})
    elif not done:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        gh(["-X", "PATCH", f"repos/{repo}/issues/comments/{int(mine[-1]['id'])}"],
           {"body": f"{body(request, code)}\n\n<!-- LF_DESTINATION_BLOCK_AGAIN:{now} -->\n"
                    f"_Volvió a pasar: {now} (UTC)._"})
        done[:] = ["REFRESHED"]
    gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"],
       {"labels": [route_identity.LABEL_REQUEST_BLOCKED]})
    return f"DESTINATION_NOTICE_{done[0]}:{code}"


def t7_notice(blocked: Path, *, gh=_gh) -> int:
    repo = _repository()
    if not blocked.is_file():
        print("DESTINATION_NOTICE_NONE")
        return 0
    failed = False
    for line in blocked.read_text("utf-8").splitlines():
        request, _, code = line.partition(" ")
        if SLUG.fullmatch(request) is None or code not in CODES:
            print("DESTINATION_NOTICE_LINE_INVALID")
            failed = True
            continue
        done: list = []
        try:
            print(f"{request}:{_tried(lambda: _notify(repo, request, code, gh, done))}")
        except (*GITHUB_ERRORS, KeyError, TypeError) as exc:
            print(f"{request}:DESTINATION_NOTICE_FAILED:{type(exc).__name__}")
            failed = True
    return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--t7-filter", type=Path)
    mode.add_argument("--t7-notice", type=Path)
    parser.add_argument("--blocked", type=Path)
    parser.add_argument("--pending", type=Path)
    args = parser.parse_args(argv)
    if args.t7_filter is not None:
        if args.blocked is None:
            raise SystemExit("DESTINATION_GATE_BLOCKED_FILE_MISSING")
        t7_filter(args.t7_filter, args.blocked, pending=args.pending)
        return 0
    return t7_notice(args.t7_notice)


if __name__ == "__main__":
    raise SystemExit(main())
