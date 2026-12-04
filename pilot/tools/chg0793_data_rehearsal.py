#!/usr/bin/env python3
"""TEMPORARY (CHG-0793 rehearsal): removed with its workflow before the merge.

control: the DATA canary with the preflight environment of before CHG-0793
         (command_env, no PG* bridge); it must end in
         EXAM_REFERENCE_FAILS_VISIBLE:data-migration-visible (diagnosis B1).
repeat N: the DATA canary N times as it is now; each one must end in
         EXAM_READY_TO_PUBLISH with both mutants killed.

Prints one JSON line per run and a summary; exit 0 only if every expectation
holds. Nothing is published, encrypted or written to the repository.
"""
from __future__ import annotations
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYTHON = "/usr/local/bin/lf-python"


def summary(line: str) -> None:
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def main() -> int:
    from pilot.orchestrator import exam_canary, publish_exam as pe
    mode = sys.argv[1]
    ok = True
    if mode == "control":
        pe.visible_env = pe.command_env          # the preflight before CHG-0793
        out = exam_canary.run("DATA", ROOT, PYTHON)
        print(json.dumps(out, sort_keys=True), flush=True)
        ok = out["status"] == "EXAM_REFERENCE_FAILS_VISIBLE:data-migration-visible"
        summary(f"- control (sin puente PG*): `{out['status']}` -> {'esperado' if ok else 'NO esperado'}")
    else:
        runs = int(sys.argv[2])
        for number in range(1, runs + 1):
            out = exam_canary.run("DATA", ROOT, PYTHON)
            print(json.dumps({"run": number, **out}, sort_keys=True), flush=True)
            good = out["status"] == "EXAM_READY_TO_PUBLISH" and out.get("mutants_killed") == 2
            ok = ok and good
            summary(f"- DATA {number}/{runs}: `{out['status']}` mutantes={out.get('mutants_killed')} "
                    f"{out['seconds']} s -> {'verde' if good else 'ROJO'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
