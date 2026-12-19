"""Owner-enrolled, append-only continuation of an exhausted native lot.

CHG-1035 (owner, 18/12/2026): ``max_additional_attempts`` is the successor's
budget, from 1 to MAX_SUCCESSOR_ATTEMPTS (3, the limit of any task). Every
row enrolled before (budget 1) reads and behaves exactly as before.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

POLICY = "pilot/orchestrator/lot_recovery.json"
IMPLEMENTED = "pilot/registry/implemented.json"
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
LOT = re.compile(r"SOL-[A-Za-z0-9]+\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
FIELDS = {"request_id", "lot_id", "original_task", "successor_task",
          "original_run_ids", "forgiven_run_ids", "max_additional_attempts",
          "blocked_pr", "blocked_pr_head"}
MAX_SUCCESSOR_ATTEMPTS = 3


def require(condition):
    if not condition:
        raise ValueError("LOT_RECOVERY_AUTHORIZATION_INVALID")


def parse(raw):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            require(key not in obj)
            obj[key] = value
        return obj
    data = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(data, dict) and set(data) == {"schema_version", "recoveries"}
            and data["schema_version"] == "LF_LOT_RECOVERY_V1"
            and isinstance(data["recoveries"], list))
    rows = {}
    tasks = set()
    for row in data["recoveries"]:
        require(isinstance(row, dict) and set(row) == FIELDS)
        req, lot, old, new = (row[k] for k in
                              ("request_id", "lot_id", "original_task", "successor_task"))
        require(all(isinstance(x, str) for x in (req, lot, old, new))
                and REQUEST.fullmatch(req) and LOT.fullmatch(lot)
                and TASK.fullmatch(old) and TASK.fullmatch(new)
                and re.fullmatch(re.escape(old) + r"(?:[2-9]|[1-9][0-9]+)", new))
        spent, forgiven = row["original_run_ids"], row["forgiven_run_ids"]
        require(isinstance(spent, list) and isinstance(forgiven, list)
                and len(spent) == 3
                and all(type(x) is int and x > 0 for x in spent + forgiven)
                and spent == sorted(set(spent))
                and forgiven == sorted(set(forgiven))
                and not set(spent) & set(forgiven)
                and type(row["max_additional_attempts"]) is int
                and 1 <= row["max_additional_attempts"] <= MAX_SUCCESSOR_ATTEMPTS
                and type(row["blocked_pr"]) is int and row["blocked_pr"] > 0
                and isinstance(row["blocked_pr_head"], str)
                and SHA40.fullmatch(row["blocked_pr_head"]))
        key = (req, lot)
        require(key not in rows and old not in tasks and new not in tasks)
        tasks.update((old, new))
        rows[key] = row
    return rows


def append_only(previous, current):
    require(all(current.get(key) == row for key, row in previous.items()))


def load(root: Path):
    path = root / POLICY
    missing = not path.exists() and not path.is_symlink()
    # Preserve the no-policy case for non-Git synthetic test roots only.
    if missing and not (root / ".git").exists():
        return {}
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], timeout=20)
    require(git("rev-parse", "--is-shallow-repository").strip() == b"false")
    commits = git("log", "--first-parent", "--full-history", "--format=%H",
                  "HEAD", "--", POLICY).decode("ascii").splitlines()
    if missing:
        require(not commits)  # a previously enrolled policy must never disappear
        return {}
    require(path.is_file() and not path.is_symlink())
    rows = parse(path.read_bytes())
    require(0 < len(commits) <= 1000)
    prior = {}
    for commit in reversed(commits):
        current = parse(git("show", commit + ":" + POLICY))
        append_only(prior, current)
        prior = current
    require(rows == prior)
    return rows


def for_request(root, request, bindings):
    rows = {lot: row for (req, lot), row in load(root).items() if req == request}
    for lot, row in rows.items():
        require(lot in bindings and bindings[lot]["task_name"] == row["original_task"])
        require(all(b["task_name"] != row["successor_task"] for b in bindings.values()))
    return rows


def for_successor(root, task):
    rows = [r for r in load(root).values() if r["successor_task"] == task]
    require(len(rows) <= 1)
    return rows[0] if rows else None


def schedule_recovery(row, original, successor):
    """Use a separate scheduling projection, not a rewrite of the ledger."""
    require(original == row["original_run_ids"])
    limit = budget(row)
    require(isinstance(successor, list) and len(successor) <= limit)
    return len(successor) < limit


def budget(row) -> int:
    """CHG-1035: the successor's enrolled budget (1 to 3)."""
    limit = row.get("max_additional_attempts") if isinstance(row, dict) else None
    require(type(limit) is int and 1 <= limit <= MAX_SUCCESSOR_ATTEMPTS)
    return limit


def verify_original(row, prior, forgiven, runs):
    """The Worker independently attests the exhausted original ledger."""
    ordered = sorted(prior, key=lambda proof: proof["attempt"])
    require([p["attempt"] for p in ordered] == [1, 2, 3]
            and [p["run_id"] for p in ordered] == row["original_run_ids"]
            and sorted(forgiven) == row["forgiven_run_ids"])
    for proof in ordered:
        require(proof["task_id"] == row["original_task"]
                and isinstance(proof["task_pack_sha256"], str)
                and SHA64.fullmatch(proof["task_pack_sha256"]))
        matches = [r for r in runs if r.get("id") == proof["run_id"]]
        require(len(matches) == 1 and matches[0].get("status") == "completed"
                and matches[0].get("conclusion") == "failure")


def require_unused(prior):
    if prior:
        raise ValueError("LOT_RECOVERY_ATTEMPT_EXHAUSTED")


def require_available(row, prior):
    """CHG-1035: the Worker admits a successor attempt only while its own
    effective attempts stay under the enrolled budget. With budget 1 this is
    exactly require_unused."""
    if not isinstance(prior, list) or len(prior) >= budget(row):
        raise ValueError("LOT_RECOVERY_ATTEMPT_EXHAUSTED")


VARIANT_SUFFIX = r"(?:[2-9]|[1-9][0-9]+)"


def template_spec_sha256(spec) -> str:
    """The template version CP3.6 stamps in an exam request key
    (chain_lots.exam_key: sha256 of the canonical task_spec)."""
    import hashlib
    return hashlib.sha256((json.dumps(spec, sort_keys=True, separators=(",", ":"),
                                      ensure_ascii=True) + "\n").encode("utf-8")).hexdigest()


def variant_original(root, request, task, *, lot=None):
    """CHG-0982: the lot task a registration variant belongs to, or None.

    CP3.6 registers a lot whose template or relevant base changed after its
    registration as a variant <task><N> (t4_admission.registration_variant,
    e.g. req1364frontend22 after CHG-0979). The variant has no template of its
    own: the lot template on main (templates/<task>.task.json) is the only
    one, so the exam, its metadata and the registration keep the variant's
    name while the public template is the lot's. Resolved only when main
    authorizes it exactly as CP3.6 would: the chain plan binds the lot task
    (not ``task``) to that template; no owner lot recovery replaces the lot
    (a successor is resolved by public_task first); the lot task is
    registered; and ``task`` is either an already registered variant of the
    same template, or the next suffix CP3.6 allocates
    (t4_admission.incremental_task over the registered family) for a lot not
    yet integrated (pilot/registry/implemented.json). Anything else,
    unreadable files included, is not a variant: None, and the caller behaves
    as before.

    CHG-0984: a registered variant stays resolved after its lot is integrated
    (its integration, its exam retire and the Worker's visible suite still
    name it); only a variant still to be allocated needs a live lot."""
    binding = variant_binding(root, request, task, lot=lot)
    return binding["task_name"] if binding is not None else None


def variant_binding(root, request, task, *, lot=None):
    """CHG-0984: the chain-plan binding (lot task, lot_id, template_path) of
    the registration variant ``task``, with exactly variant_original's
    guarantee, or None. For callers that need the lot, not only its task."""
    try:
        return _variant_binding(root, request, task, lot)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError):
        return None


def _variant_binding(root, request, task, lot):
    from pilot.config.project_config import storage_path
    if not (isinstance(task, str) and TASK.fullmatch(task)
            and isinstance(request, str) and REQUEST.fullmatch(request)):
        return None
    folder = storage_path("requests_root", root=root) / request
    path = folder / "chain_plan.json"
    if folder.is_symlink() or path.is_symlink() or not path.is_file():
        return None
    plan = json.loads(path.read_text("utf-8"))
    rows = plan.get("bindings") if isinstance(plan, dict) else None
    if plan.get("request_id") != request or not isinstance(rows, list):
        return None
    if any(isinstance(b, dict) and b.get("task_name") == task for b in rows):
        return None
    found = [b for b in rows if isinstance(b, dict) and isinstance(b.get("task_name"), str)
             and TASK.fullmatch(b["task_name"])
             and re.fullmatch(re.escape(b["task_name"]) + VARIANT_SUFFIX, task)]
    if len(found) != 1:
        return None
    binding = found[0]
    original = binding["task_name"]
    expected = (folder / "templates" / f"{original}.task.json").relative_to(root).as_posix()
    if (binding.get("template_path") != expected or (lot is not None and binding.get("lot_id") != lot)
            or (request, binding.get("lot_id")) in load(root)):
        return None
    registrations = storage_path("registrations_root", root=root)
    if registrations.is_symlink() or not registrations.is_dir():
        return None
    family = {p.stem for p in registrations.glob("*.json")
              if p.is_file() and not p.is_symlink()
              and (p.stem == original or re.fullmatch(re.escape(original) + VARIANT_SUFFIX, p.stem))}
    if original not in family:
        return None
    if task in family:
        record = json.loads((registrations / (task + ".json")).read_text("utf-8"))
        return binding if (isinstance(record, dict)
                           and record.get("template_path") == expected) else None
    # An integrated lot never gets a new variant (CP3.6 stops at its receipt).
    implemented = root / IMPLEMENTED
    if implemented.is_symlink():
        return None
    if implemented.is_file():
        entries = json.loads(implemented.read_text("utf-8")).get("entries")
        if not isinstance(entries, list) or any(
                isinstance(e, dict) and e.get("request") == request
                and e.get("lot") == binding.get("lot_id") for e in entries):
            return None
    following = next(original + str(n) for n in range(2, 1000) if original + str(n) not in family)
    return binding if task == following else None


def public_task(root, request, task, *, lot=None):
    """Resolve an owner-enrolled successor, or a registration variant
    (CHG-0982), to its immutable public template."""
    row = for_successor(root, task)
    if row is None:
        return variant_original(root, request, task, lot=lot) or task
    require(row["request_id"] == request and (lot is None or row["lot_id"] == lot))
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=root) / request
    path = folder / "chain_plan.json"
    require(path.is_file() and not path.is_symlink() and not folder.is_symlink())
    plan = json.loads(path.read_text("utf-8"))
    require(plan.get("request_id") == request)
    bindings = [b for b in plan["bindings"] if b.get("lot_id") == row["lot_id"]]
    original = row["original_task"]
    expected = (folder / "templates" / f"{original}.task.json").relative_to(root).as_posix()
    require(len(bindings) == 1 and bindings[0].get("task_name") == original
            and bindings[0].get("template_path") == expected)
    return original
