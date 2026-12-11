"""T32: governed forgiveness of attempts spent on a defective hidden exam.

A record pilot/worker_v08/examiner_defects/<task>.json, merged through the
Train like any other change, may list exact Worker runs whose failure was
caused by the independent examiner's exam. It is honoured only if:

* the registration now binds a different exam (current_holdout_sha256 equals
  the registered holdout_sha256 and differs from superseded_holdout_sha256);
* each forgiven run is named by run id, proposal commit and task pack SHA.

Forgiven runs stay in GitHub history but do not consume a constructor
attempt. Nothing here reads, decrypts or infers an exam.

CHG-0932: when the exam of the same task is replaced again, the record
becomes a chain (LF_NATIVE_EXAMINER_DEFECT_V2): ``replacements`` lists each
replacement (superseded -> current, its forgiven runs and reason) in order,
each one starting at the exam the previous one ended on, the last one ending
on the exam the registration binds; at most MAX_REPLACEMENTS. Every run of
the chain is forgiven, so runs given back by an earlier replacement stay
given back. A broken chain, a repeated run or hash, or an end that is not the
registered exam forgives nothing. A V1 record is read exactly as before.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

SCHEMA = "LF_NATIVE_EXAMINER_DEFECT_V1"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
KEYS = frozenset({"schema_version", "task", "superseded_holdout_sha256",
                  "current_holdout_sha256", "forgiven", "reason"})
ROW_KEYS = frozenset({"run_id", "proposal_commit_sha", "task_pack_sha256"})
# CHG-0932: chain of replacements of the same task's exam.
SCHEMA_V2 = "LF_NATIVE_EXAMINER_DEFECT_V2"
KEYS_V2 = frozenset({"schema_version", "task", "replacements"})
LINK_KEYS = frozenset({"superseded_holdout_sha256", "current_holdout_sha256", "forgiven", "reason"})
MAX_REPLACEMENTS = 3
MAX_BYTES = {SCHEMA: 4096, SCHEMA_V2: 16384}


def _link_runs(link) -> dict[int, dict] | None:
    """The forgiven runs of one replacement (V1 record or V2 link), or None
    when the link is malformed."""
    if not isinstance(link.get("reason"), str) or not link["reason"].strip():
        return None
    current, old = link.get("current_holdout_sha256"), link.get("superseded_holdout_sha256")
    if (not isinstance(current, str) or not SHA64.fullmatch(current)
            or not isinstance(old, str) or not SHA64.fullmatch(old) or current == old):
        return None
    rows = link.get("forgiven")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 3:
        return None
    result: dict[int, dict] = {}
    for row in rows:
        if (not isinstance(row, dict) or set(row) != ROW_KEYS
                or type(row.get("run_id")) is not int or row["run_id"] <= 0
                or row["run_id"] in result
                or not isinstance(row.get("proposal_commit_sha"), str)
                or not SHA40.fullmatch(row["proposal_commit_sha"])
                or not isinstance(row.get("task_pack_sha256"), str)
                or not SHA64.fullmatch(row["task_pack_sha256"])):
            return None
        result[row["run_id"]] = {"proposal_commit_sha": row["proposal_commit_sha"],
                                 "task_pack_sha256": row["task_pack_sha256"]}
    return result


def replacement_links(data, task: str) -> list[dict] | None:
    """The replacements a well-formed record of ``task`` lists, oldest first
    (a V1 record is one replacement); None when it is malformed or its chain
    is broken. The registration binding is checked by the caller."""
    if not isinstance(data, dict) or data.get("task") != task:
        return None
    if data.get("schema_version") == SCHEMA and set(data) == KEYS:
        links = [{k: data[k] for k in LINK_KEYS}]
    elif data.get("schema_version") == SCHEMA_V2 and set(data) == KEYS_V2:
        links = data.get("replacements")
        if (not isinstance(links, list) or not 1 <= len(links) <= MAX_REPLACEMENTS
                or not all(isinstance(link, dict) and set(link) == LINK_KEYS for link in links)):
            return None
    else:
        return None
    seen_runs: set[int] = set()
    seen_hashes: set[str] = set()
    for index, link in enumerate(links):
        runs = _link_runs(link)
        if runs is None or seen_runs & set(runs):
            return None
        seen_runs |= set(runs)
        if index and link["superseded_holdout_sha256"] != links[index - 1]["current_holdout_sha256"]:
            return None
        if link["superseded_holdout_sha256"] in seen_hashes:
            return None
        seen_hashes.add(link["superseded_holdout_sha256"])
    if links[-1]["current_holdout_sha256"] in seen_hashes:
        return None
    return [dict(link) for link in links]


def verified_examiner_defects(root: Path, task: str, record: dict) -> dict[int, dict]:
    """Return {run_id: {proposal_commit_sha, task_pack_sha256}} or {}."""
    if not isinstance(task, str) or not TASK.fullmatch(task) or not isinstance(record, dict):
        return {}
    file = root / "pilot/worker_v08/examiner_defects" / (task + ".json")
    if file.is_symlink() or not file.is_file() or file.stat().st_size > MAX_BYTES[SCHEMA_V2]:
        return {}
    try:
        data = json.loads(file.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return {}
    if not isinstance(data, dict) or file.stat().st_size > MAX_BYTES.get(data.get("schema_version"), 0):
        return {}
    links = replacement_links(data, task)
    if links is None or record.get("holdout_sha256") != links[-1]["current_holdout_sha256"]:
        return {}
    result: dict[int, dict] = {}
    for link in links:
        result.update(_link_runs(link))
    return result
