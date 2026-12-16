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
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from pilot.ux import ux_request, visual_closure

BOT = "github-actions[bot]"
SLUG = re.compile(r"req-[1-9][0-9]*\Z")
REVIEW_LABEL = "ux-review"
CLOSED_STAGES = frozenset({"CHAIN_COMPLETE_CANDIDATE", "CHAIN_COMPLETE_VERIFIED", "CLOSED_FINALIZED"})


def pending(root: Path) -> list[dict]:
    """The closure visual ledgers of closed requests, oldest request first."""
    from pilot.config.project_config import storage_path
    out = []
    base = storage_path("requests_root", root=Path(root))
    for state_file in sorted(base.glob("req-*/state.json"), key=lambda p: int(p.parent.name[4:])):
        if state_file.is_symlink() or not SLUG.fullmatch(state_file.parent.name):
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


def body(ledger: dict) -> str:
    rows = "\n".join(f"- `{r['requirement_code']}`: {r['criteria']} criterios, {r['state']}"
                     for r in ledger["requirements"]) or "- (sin especificación visual al cierre)"
    return (f"- Pedido: {ledger['request']}\n- Ficha: {ledger['fixture']}\n"
            f"- Pantalla: {ledger['screen']}\n- Especificación visual: `{ledger['spec_sha256']}`\n"
            f"- Prototipo (huella): `{ledger['prototype_content_sha256']}`\n"
            f"- Estado al cierre: `{ledger['state']}`\n\n"
            "Revisión UX después de integrar el FRONTEND (CHG-1007). La rutina UX mide la página integrada y la "
            "compara en privado con el prototipo; publica aquí **solo el informe de diferencias** "
            "(`ux_review.markdown`). Lo que falte entra a la siguiente versión de la ficha. La auditoría mira "
            "reglas y comportamiento; esta revisión, solo los requisitos visuales:\n\n" + rows + "\n")


def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("UX_REVIEW_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _flat(pages) -> list[dict]:
    return [x for page in pages or [] for x in (page if isinstance(page, list) else [page])
            if isinstance(x, dict)]


def open_reviews(root: Path, repo: str, gh=_gh, dry_run: bool = False) -> list[str]:
    ledgers = pending(root)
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
    try:
        for line in open_reviews(args.root.resolve(), repo, dry_run=args.dry_run):
            print(line)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print("UX_REVIEW_FAILED:" + type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
