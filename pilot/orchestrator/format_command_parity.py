#!/usr/bin/env python3
"""CHG-1120: what every user of register_task_context.format_command gives, on
the stored data, with the code of one checkout. One canonical JSON line per
run (sha256 first), so test_chg1120_examiner_profile can prove that main's
code and this branch's give the same bytes (rule 8):

  - format_command() itself, imported flat (as lf_rule_gate.py and api_lot.py
    do) and as a package (as publish_exam.py does);
  - lf_rule_gate.verified_visible_commands on every stored task pack, with
    its registered commands as a passing visible attempt (STD-BE-05 credit);
  - api_lot.admit on every stored task (its result or its refusal);
  - publish_exam.standards_commands on every stored template.

Reads only; never writes, never reads an exam.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

CODE = Path(sys.argv[1]).resolve()
DATA = Path(sys.argv[2]).resolve()
sys.path[:0] = [str(CODE / "pilot/worker_v08"), str(CODE / "pilot/orchestrator"),
                str(CODE / "vendor/programming-agent/src"), str(CODE)]

import api_lot  # noqa: E402
import lf_rule_gate  # noqa: E402
from register_task_context import format_command as flat_format  # noqa: E402

from pilot.config.project_config import storage_path  # noqa: E402
from pilot.orchestrator import publish_exam  # noqa: E402
from pilot.worker_v08.register_task_context import format_command as package_format  # noqa: E402


def _error(exc: BaseException) -> dict:
    return {"error": type(exc).__name__ + ":" + str(exc).split("\n")[0][:200]}


def main() -> int:
    runs = storage_path("requests_root", root=DATA)
    out: dict = {"format_command": {"flat": flat_format(), "package": package_format()}}
    rows = [{"rule_id": "STD-BE-05", "coverage": "NO_VERIFICADO", "reason": "SIN_VERIFICADOR_COMPLETO"}]
    for pack in sorted(runs.glob("*/proposal_requests/*.task-pack.json")):
        key = pack.relative_to(runs).as_posix()
        try:
            commands = json.loads(pack.read_text("utf-8"))["user_payload"]["task"]["acceptance_commands"]
            visible = {"attempts": [{"acceptance": [{"name": c["name"], "argv": c["argv"], "status": "PASS"}
                                                    for c in commands]}]}
            out["lf_rule_gate/" + key] = lf_rule_gate.verified_visible_commands(rows, visible, commands)
        except Exception as exc:
            out["lf_rule_gate/" + key] = _error(exc)
        task = pack.name.split(".")[0]
        try:
            out["api_lot/" + task] = api_lot.admit(DATA, task)
        except BaseException as exc:   # api_lot.block raises SystemExit-like errors
            out["api_lot/" + task] = _error(exc)
    for template in sorted(runs.glob("*/templates/*.task.json")):
        folder, task = template.parents[1], template.name.split(".")[0]
        try:
            commands = json.loads(template.read_text("utf-8"))["task_spec"]["acceptance_commands"]
            out["standards_commands/" + template.relative_to(runs).as_posix()] = \
                publish_exam.standards_commands(folder, task, commands)
        except Exception as exc:
            out["standards_commands/" + template.relative_to(runs).as_posix()] = _error(exc)
    text = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    print(json.dumps({"entries": len(out), "sha256": hashlib.sha256(text.encode()).hexdigest()}))
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
