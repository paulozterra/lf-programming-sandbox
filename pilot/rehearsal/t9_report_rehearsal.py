"""CHG-1114: T9 (request-finalize.yml) in read-only for route-rehearsal.yml (kind t9-report).

Usage: python -I t9_report_rehearsal.py <tree> <base_sha> <out_json> <req-N>...

With the code of <tree> (base or ref worktree), real GitHub reads with the
job's read-only token, ZERO writes:

- ``reports``: each request's intervention report at one revision (live main
  when the tree has it, else the base commit), without any cap, the way the
  tree's T9 builds it (CHG-1114 code: behind its run reader and per-phase
  trace; main's code: plain). Seconds, GitHub reads and digests of the JSON
  (date fields removed), of the Markdown and of the whole report;
- ``prepare`` (only a tree with CHG-1114's prepare): the tree's whole T9
  preparation from scratch, timed, with its log lines and manifest;
- ``close``: the tree's close step on that manifest with every write
  intercepted (only recorded; after an intercepted close the issue reads
  closed, as GitHub would answer), and the ``closed=`` output T9 gives T48.

The token is read-only anyway: a second barrier against writes. Never
imported by the route; only the rehearsal workflow runs it.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DATE_KEY = re.compile(r"(?:^|_)(?:at|date|time|timestamp|generated|started|finished|created|updated)$")


def strip_dates(value):
    if isinstance(value, dict):
        return {k: strip_dates(v) for k, v in value.items() if not DATE_KEY.search(str(k))}
    if isinstance(value, list):
        return [strip_dates(v) for v in value]
    return value


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Counting:
    def __init__(self, reader):
        self.reader, self.calls = reader, 0

    def __call__(self, path):
        self.calls += 1
        return self.reader(path)


def revision_of(tree: Path, base: str) -> str:
    """Live main when the tree's clone has it (the revision T9 would use)."""
    try:
        live = json.loads(subprocess.check_output(
            ["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/git/ref/heads/main"],
            text=True, timeout=60))["object"]["sha"]
        subprocess.check_call(["git", "-C", str(tree), "cat-file", "-e", live + "^{commit}"],
                              stderr=subprocess.DEVNULL, timeout=30)
        return live
    except (OSError, subprocess.SubprocessError, KeyError, TypeError, ValueError):
        return base


def build_reports(tree: Path, revision: str, slugs: list[str]) -> dict:
    from pilot.orchestrator import intervention_report as ir
    from pilot.orchestrator import request_finalize as rf
    from pilot.orchestrator.request_lifecycle import github_issue_api
    from pilot.orchestrator.pg06_baseline import actions_archive
    new = hasattr(rf, "RunReader")
    if new:
        api, archive = rf.RunReader(github_issue_api), rf.RunReader(actions_archive)
        count = lambda: api.calls + archive.calls  # noqa: E731
    else:
        api, archive = Counting(github_issue_api), Counting(actions_archive)
        count = lambda: api.calls + archive.calls  # noqa: E731
    rows = {}
    for slug in slugs:
        started, before, lines = time.monotonic(), count(), []
        kwargs = {"api": api, "archive_reader": archive}
        if new:
            kwargs["trace"] = ir.ReportTrace(slug, emit=lines.append)
        try:
            value = ir.report(slug, rev=revision, with_labels=True, **kwargs)
            rendered = ir.markdown(value)
        except (SystemExit, ValueError, KeyError, TypeError) as exc:
            rows[slug] = {"status": "REPORT_FAILED", "error": type(exc).__name__}
            continue
        rows[slug] = {"status": "REPORT_BUILT", "seconds": round(time.monotonic() - started, 1),
                      "api_calls": count() - before, "phases": lines,
                      "intervencion_manual": value.get("intervencion_manual"),
                      "missing": value.get("missing"),
                      "json_digest": digest(json.dumps(strip_dates(value), sort_keys=True, ensure_ascii=False)),
                      "markdown_digest": digest(rendered),
                      "full_digest": digest(json.dumps(value, sort_keys=True, ensure_ascii=False))}
    return {"code": "CHG-1114" if new else "main", "revision": revision, "requests": rows}


class DryAPI:
    """issue_intake.API with every write intercepted."""

    def __init__(self, real):
        self.real, self.writes, self.reads, self.closed = real, [], 0, set()

    def call(self, method, path, payload=None):
        if method != "GET":
            self.writes.append({"method": method, "path": path,
                                "fields": sorted(payload) if isinstance(payload, dict) else None})
            if method == "PATCH" and re.fullmatch(r"/issues/[1-9][0-9]*", path):
                self.closed.add(path)
            return {}
        self.reads += 1
        value = self.real.call(method, path, payload)
        if path in self.closed and isinstance(value, dict):
            value = dict(value, state="closed")
        return value


def prepare_and_close(tree: Path, revision: str) -> dict:
    from pilot.orchestrator import request_finalize as rf
    if not hasattr(rf, "START_BUDGET_SECONDS"):
        return {"prepare": {"status": "NOT_RUN_MAIN_CODE"}}
    out = Path(tempfile.mkdtemp(prefix="t9-reports-"))
    output = Path(tempfile.mkstemp(prefix="t9-output-")[1])
    os.environ["GITHUB_OUTPUT"] = str(output)
    log = io.StringIO()
    started = time.monotonic()
    try:
        with contextlib.redirect_stdout(log):
            rows = rf.prepare(out, revision=revision)
        status = "PREPARED"
    except Exception as exc:  # noqa: BLE001 - recorded, the rehearsal never fails on it
        rows, status = [], f"PREPARE_FAILED:{type(exc).__name__}"
    prepare = {"status": status, "seconds": round(time.monotonic() - started, 1),
               "lines": [x for x in log.getvalue().splitlines() if x.startswith("T9_")],
               "manifest": [{k: r.get(k) for k in ("slug", "issue", "stage", "report", "intervencion_manual")}
                            for r in rows],
               "reports": sorted(p.name for p in out.glob("*-INTERVENTION_REPORT.md")),
               "output": output.read_text("utf-8")}
    if status != "PREPARED":
        return {"prepare": prepare}
    real = rf.API(os.environ["GH_TOKEN"])
    dry = DryAPI(real)
    rf.API = lambda _token: dry
    output.write_text("", "utf-8")
    log = io.StringIO()
    started = time.monotonic()
    try:
        with contextlib.redirect_stdout(log):
            closed = rf.close(out)
        close_status = "CLOSE_DRY_DONE"
    except Exception as exc:  # noqa: BLE001
        closed, close_status = [], f"CLOSE_DRY_FAILED:{type(exc).__name__}"
    return {"prepare": prepare,
            "close": {"status": close_status, "seconds": round(time.monotonic() - started, 1),
                      "closed_now": closed, "writes_intercepted": dry.writes, "reads": dry.reads,
                      "lines": [x for x in log.getvalue().splitlines() if x.startswith("T9_")],
                      "output": output.read_text("utf-8")}}


def main(argv: list[str]) -> int:
    tree, base, out = Path(argv[0]).resolve(), argv[1], Path(argv[2]).resolve()
    slugs = argv[3:]
    sys.path.insert(0, str(tree))
    os.chdir(tree)
    os.environ.setdefault("GITHUB_RUN_ID", "0")
    revision = revision_of(tree, base)
    value = build_reports(tree, revision, slugs)
    value.update(prepare_and_close(tree, revision))
    value["status"] = "REHEARSAL_T9_DONE"
    out.write_text(json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
