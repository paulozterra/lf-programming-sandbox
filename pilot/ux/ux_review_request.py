"""CHG-1007: open the post-integration UX review of each closed request.

Runs in T48 (audit-request.yml) after the audit request, on the same push of
the closed requests' state.json and H_REPORT. For every request whose
state.json keeps a closure visual ledger (visual_closure, screens with a
prototype only) it opens once the issue ``UX_REVIEW: <fixture> (<request>)``
with the label ``ux-review``. The UX routine (RUTINA_UX.md section 3)
measures the integrated page, compares it with the prototype privately and
publishes there only the report of differences. Nothing is opened for any
other request (today: none). Division with the auditor: the audit request
covers rules and behaviour (RULE:<code>); this one only REQ-<screen>-VR-*.

CHG-1012 (API budget, owner 16/12/2026): a push only looks at the requests
whose state.json that push changed, and a dispatch with ``REQUEST`` only at
that request; with none of them, no API call. A dispatched sweep (no
``REQUEST``) and any push whose range cannot be read look at every closed
request, as before: that is still the retry path. ``API_CALLS:UX_REVIEW:<n>``.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.ux import ux_request, visual_closure
from pilot.github_tokens import gh_read_env

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

BOT = route_identity.ACTIONS_BOT
SLUG = re.compile(r"req-[1-9][0-9]*\Z")
# CHG-1072: label and body lines come from the single format in ux_stage_v1.json
# ("review_issue"), the same one ux_request.verify_review_issue validates.
REVIEW_LABEL = ux_request.config()[ux_request.REVIEW_KIND]["label"]
CLOSED_STAGES = frozenset({"CHAIN_COMPLETE_CANDIDATE", "CHAIN_COMPLETE_VERIFIED", "CLOSED_FINALIZED"})


def scope(root: Path, env=None) -> set[str] | None:
    """CHG-1012: the requests this run must look at; None means all of them."""
    env = os.environ if env is None else env
    forced = str(env.get("REQUEST") or "")
    if env.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return {forced} if SLUG.fullmatch(forced) else None
    if env.get("GITHUB_EVENT_NAME") != "push":
        return None
    try:
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text("utf-8"))
        before, after = event["before"], event["after"]
        if not all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{40}", x) and set(x) != {"0"}
                   for x in (before, after)):
            return None
        done = subprocess.run(["git", "-C", str(root), "diff", "--name-only", before, after,
                               "--", "pilot/runs/"], capture_output=True, text=True, timeout=60)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return {m.group(1) for m in re.finditer(r"^pilot/runs/(req-[1-9][0-9]*)/state\.json$",
                                            done.stdout, re.M)}


def pending(root: Path, only: set[str] | None = None) -> list[dict]:
    """The closure visual ledgers of closed requests, oldest request first."""
    from pilot.config.project_config import storage_path
    out = []
    base = storage_path("requests_root", root=Path(root))
    for state_file in sorted(base.glob("req-*/state.json"), key=lambda p: int(p.parent.name[4:])):
        if state_file.is_symlink() or not SLUG.fullmatch(state_file.parent.name):
            continue
        if only is not None and state_file.parent.name not in only:
            continue
        try:
            state = json.loads(state_file.read_text("utf-8"))
            ledger = visual_closure.from_state(state)
        except (OSError, ValueError):
            print(f"::warning::{state_file.parent.name}: UX_REVIEW_LEDGER_INVALID")
            continue
        if ledger is not None and state.get("stage") in CLOSED_STAGES \
                and ledger["request"] == state_file.parent.name:
            out.append(ledger)
    return out


def body(ledger: dict, cfg: dict | None = None) -> str:
    cfg = cfg or ux_request.config()
    kind = ux_request.REVIEW_KIND
    rows = "\n".join(f"- `{r['requirement_code']}`: {r['criteria']} criterios, {r['state']}"
                     for r in ledger["requirements"]) or "- (sin especificación visual al cierre)"
    return (ux_request.render(cfg, kind, "request_line", request=ledger["request"]) + "\n"
            + ux_request.render(cfg, kind, "fixture_line", fixture=ledger["fixture"]) + "\n"
            + f"- Pantalla: {ledger['screen']}\n- Especificación visual: `{ledger['spec_sha256']}`\n"
            f"- Prototipo (huella): `{ledger['prototype_content_sha256']}`\n"
            f"- Estado al cierre: `{ledger['state']}`\n\n"
            "Revisión UX después de integrar el FRONTEND (CHG-1007). La rutina UX mide la página integrada y la "
            "compara en privado con el prototipo; publica aquí **solo el informe de diferencias** "
            "(`ux_review.markdown`). Lo que falte entra a la siguiente versión de la ficha. La auditoría mira "
            "reglas y comportamiento; esta revisión, solo los requisitos visuales:\n\n" + rows + "\n")


def _gh(args: list[str], payload: dict | None = None):
    argv = ["gh", "api", *args] + (["--input", "-"] if payload is not None else [])
    # CHG-1015: a read uses LF_GH_READ_TOKEN when the workflow exposes it; writes keep GH_TOKEN.
    done = subprocess.run(argv, input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60, env=gh_read_env(argv))
    if done.returncode != 0:
        raise RuntimeError("UX_REVIEW_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _flat(pages) -> list[dict]:
    return [x for page in pages or [] for x in (page if isinstance(page, list) else [page])
            if isinstance(x, dict)]


def open_reviews(root: Path, repo: str, gh=_gh, dry_run: bool = False,
                 only: set[str] | None = None) -> list[str]:
    ledgers = pending(root, only)
    if not ledgers:
        return ["UX_REVIEW_NONE"]
    # Open and closed: a review the routine already finished is never reopened.
    known = {x.get("title") for x in _flat(gh(["--paginate", "--slurp",
             f"repos/{repo}/issues?state=all&labels={REVIEW_LABEL}&per_page=100"]))
             if not x.get("pull_request") and (x.get("user") or {}).get("login") == BOT}
    out = []
    for ledger in ledgers:
        title = ledger["review"]["issue_title"]
        if title in known:
            out.append(f"{ledger['request']}:UX_REVIEW_ALREADY_OPENED")
            continue
        if dry_run:
            out.append(f"{ledger['request']}:UX_REVIEW_WOULD_OPEN")
            continue
        spec = {"title": title, "body": body(ledger), "labels": [REVIEW_LABEL]}
        # The owner prepares the ux-* labels (decision of 16/12): nothing here creates one.
        gh(["-X", "POST", f"repos/{repo}/issues"], spec)
        out.append(f"{ledger['request']}:UX_REVIEW_OPENED")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("UX_REVIEW_REPO_INVALID", file=sys.stderr)
        return 1
    ux_request.config()
    calls = [0]

    def counted(args, payload=None):
        calls[0] += 1
        return _gh(args, payload)

    root = args.root.resolve()
    try:
        for line in open_reviews(root, repo, gh=counted, dry_run=args.dry_run, only=scope(root)):
            print(line)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print("UX_REVIEW_FAILED:" + type(exc).__name__)
        print(f"API_CALLS:UX_REVIEW:{calls[0]}")
        return 1
    print(f"API_CALLS:UX_REVIEW:{calls[0]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
