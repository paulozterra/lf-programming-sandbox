#!/usr/bin/env python3
"""CHG-1120 (E3 A3): prepare the shared Maven cache before an exam, from a
separate copy of the examined worktree.

The vendor executor gives every command an empty HOME, but Java takes
`user.home` from the account (/home/runner on the runners), so every command
of an exam reads the account's ~/.m2 (finding of CHG-1117, #1634). A Quarkus
test run with a cold cache writes its resolver lines past the 16 000-byte
visible limit; with the cache filled first it does not. The component's
profile lists the goals to run (commands.prepare_cache); the sandbox declares
none, so nothing runs for it.

The goals run on a copy of the worktree's tracked files in a temporary
directory, never on the examined worktree (no target/ is left behind, and a
target/ built against another local repository is never reused). One line of
JSON per goal: exit code, seconds and output size. A goal that fails stops the
preparation with CACHE_PREPARE_FAILED:<index>.
"""
from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path

COMMAND_CAP_SECONDS = 900   # one visible or hidden command (publish_exam)
TAIL = 1500


class CachePrepareError(RuntimeError):
    pass


def lot_prepare_commands(area: str, project: str | None = None) -> list[list[str]]:
    """The prepare_cache goals of the component that serves `area` (its maven
    component; else its npm one); [] when it declares none or there is none."""
    from pilot.config import project_config as pc
    for kind in ("maven", "npm"):
        found = [item for _, item in pc.area_components(area, project) if item["kind"] == kind]
        if len(found) == 1:
            return pc.component_commands(found[0], project)["prepare_cache"]
    return []


def prepare(worktree: Path, commands: list[list[str]], env: dict,
            timeout: int = COMMAND_CAP_SECONDS) -> list[dict]:
    if not commands:
        return []
    from pilot.orchestrator.publish_exam import clean_copy
    rows = []
    with tempfile.TemporaryDirectory(prefix="lf-cache-prepare-") as tmp:
        copy = clean_copy(Path(worktree), Path(tmp) / "copy")
        for index, argv in enumerate(commands):
            begun = time.monotonic()
            try:
                done = subprocess.run(argv, cwd=copy, env=env, stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=timeout)
                code, out = done.returncode, done.stdout + done.stderr
            except subprocess.TimeoutExpired as exc:
                code, out = "TIMEOUT", (exc.stdout or b"") + (exc.stderr or b"")
            except OSError as exc:
                code, out = "START_FAILED", type(exc).__name__.encode()
            row = {"index": index, "argv": " ".join(argv), "exit": code,
                   "seconds": round(time.monotonic() - begun, 1), "output_bytes": len(out)}
            rows.append(row)
            if code != 0:
                row["tail"] = out[-TAIL:].decode("utf-8", "replace")
                raise CachePrepareError(f"CACHE_PREPARE_FAILED:{index}", rows)
    return rows
