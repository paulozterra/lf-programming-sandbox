#!/usr/bin/env python3
"""CP3.5: trusted GitHub Actions integration of a native-verified-patch.

Only a completed, successful native workflow run in this repository can supply
the patch. Never read/decrypt the hidden oracle, execute proposal code, merge,
approve or apply ready-to-merge. Testable with an injected API transport.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
from generated_branch_standards import synchronize
from native_write_scope import validate_write_paths, WriteScopeError
import frontend_routes
from native_derived_generation import generate as generate_derivatives, DerivedGenerationBlocked, generated_root as _derived_generated_root
import re
import subprocess
import sys
import tempfile
import zipfile

from pilot.orchestrator.request_lifecycle import (require_task_open, RequestStateError,
                                                  github_issue_api, ratelimit_line)

# CHG-1213 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

REPOSITORY = route_identity.ROUTE_REPO
WORKFLOW = ".github/workflows/worker-native.yml"
ARTIFACTS = {"native-verified-patch": ("worker.patch", 1_000_000),
             "native-visible-feedback-and-cost": ("status.json", 32_000),
             "native-attempt-proof": ("attempt-proof.json", 32_000)}
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
CHG = re.compile(r"CHG-(\d{4})")


class IntegrationBlocked(ValueError):
    pass


def block(reason: str):
    raise IntegrationBlocked("CP35_" + reason)


# CHG-1233: main advanced under this run. Both are raised before the branch,
# the commit and the PR exist: nothing was published and nothing was judged,
# so a new run on the current main starts from zero.
MAIN_MOVED_CODES = frozenset({"CP35_MAIN_NOT_CURRENT",
                              "CP35_MAIN_MOVED_BEFORE_PUBLICATION"})


def report_main_moved(code: str) -> None:
    """Tell the workflow (step output) that this stop allows a relaunch."""
    target = os.environ.get("GITHUB_OUTPUT")
    if code in MAIN_MOVED_CODES and target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write("main_moved=true\n")


def _safe_command_stderr(raw: bytes) -> str:
    """Bound diagnostics before logging; never expose GitHub credentials."""
    message = raw.decode("utf-8", errors="replace")
    # Eliminate exact active secrets first, then redact known GitHub token shapes.
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
                 "GITHUB_PAT", "GITHUB_PERSONAL_ACCESS_TOKEN"):
        secret = os.environ.get(name, "")
        if secret:
            message = message.replace(secret, "[REDACTED]")
    message = re.sub(r"(?i)(?:gh[pousr]_[a-z0-9_]+|github_pat_[a-z0-9_]+)",
                     "[REDACTED]", message)
    message = re.sub(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)\S+",
                     r"\1[REDACTED]", message)
    message = re.sub(r"(?i)(https?://)[^/\s@]+@", r"\\1[REDACTED]@", message)
    return message.replace("\r", " ").replace("\n", " ")[:1200]


def command(args: list[str], *, cwd: Path | None = None,
            input_bytes: bytes | None = None, check: bool = True) -> bytes:
    result = subprocess.run(args, cwd=cwd, input=input_bytes, capture_output=True,
                            timeout=120)
    if check and result.returncode:
        reason = "COMMAND_FAILED:" + args[0]
        if args[0] in ("gh", "git"):
            reason += ":stderr=" + _safe_command_stderr(result.stderr)
        block(reason)
    return result.stdout


def gh_api(path: str) -> bytes:
    return command(["gh", "api", "--header", "Accept: application/vnd.github+json", path])


def obj(raw: bytes) -> dict:
    try:
        value = json.loads(raw)
    except (UnicodeError, ValueError):
        block("JSON_INVALID")
    if not isinstance(value, dict):
        block("JSON_INVALID")
    return value


def extract_exact_zip_bundle(raw: bytes, expected: dict[str, int]) -> dict[str, bytes]:
    """Exact, bounded Actions artifact ZIP inventory (no extra or duplicate files).

    The native Worker deliberately uploads three visible-only receipts in one
    artifact. Inspect all of them while still denying traversal and symlinks.
    """
    if not expected or len(raw) > sum(expected.values()) + 300_000:
        block("ARTIFACT_OVERSIZE")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if (len(infos) != len(expected)
                    or {member.filename for member in infos} != set(expected)):
                block("ARTIFACT_INVENTORY_INVALID")
            result = {}
            for member in infos:
                mode = (member.external_attr >> 16) & 0o170000
                if member.is_dir() or mode not in (0, 0o100000) or member.flag_bits & 1:
                    block("ARTIFACT_NOT_REGULAR_FILE")
                if not 0 < member.file_size <= expected[member.filename]:
                    block("ARTIFACT_SIZE_INVALID")
                value = archive.read(member)
                if len(value) != member.file_size:
                    block("ARTIFACT_BYTES_INVALID")
                result[member.filename] = value
            return result
    except (zipfile.BadZipFile, OSError, RuntimeError):
        block("ARTIFACT_ARCHIVE_INVALID")


def extract_exact_zip(raw: bytes, expected: str, limit: int) -> bytes:
    """Backward-compatible strict single-file extractor."""
    return extract_exact_zip_bundle(raw, {expected: limit})[expected]

def verify_run(run: dict, jobs: dict, expected_run: int) -> None:
    if (run.get("id") != expected_run or run.get("conclusion") != "success"
            or run.get("status") != "completed"
            or run.get("run_attempt") != 1
            or run.get("event") not in ("workflow_run", "workflow_dispatch")
            or run.get("head_branch") != "main"
            or run.get("repository", {}).get("full_name") != REPOSITORY
            or run.get("path", "").split("@")[0] != WORKFLOW):
        block("NATIVE_RUN_UNTRUSTED")
    native = [job for job in jobs.get("jobs", [])
              if job.get("name") == "native" and job.get("conclusion") == "success"]
    if len(native) != 1:
        block("NATIVE_JOB_NOT_SUCCESS")


def get_verified_patch(run_id: int) -> tuple[bytes, dict, dict]:
    run = obj(gh_api(f"repos/{REPOSITORY}/actions/runs/{run_id}"))
    jobs = obj(gh_api(f"repos/{REPOSITORY}/actions/runs/{run_id}/jobs?per_page=100"))
    verify_run(run, jobs, run_id)
    inventory = obj(gh_api(f"repos/{REPOSITORY}/actions/runs/{run_id}/artifacts?per_page=100"))
    entries = inventory.get("artifacts", [])
    raw = {}
    for name, (file, limit) in ARTIFACTS.items():
        found = [a for a in entries if a.get("name") == name and not a.get("expired")]
        if len(found) != 1:
            block("NATIVE_ARTIFACT_MISSING_OR_DUPLICATED")
        archive = gh_api(f"repos/{REPOSITORY}/actions/artifacts/{found[0]['id']}/zip")
        expected = ({"status.json": 32_000, "feedback.json": 32_000,
                     "cost.json": 32_000}
                    if name == "native-visible-feedback-and-cost"
                    else {file: limit})
        raw[name] = extract_exact_zip_bundle(archive, expected)
    status = obj(raw["native-visible-feedback-and-cost"]["status.json"])
    # All three native receipts are present, parseable and unmodified.
    obj(raw["native-visible-feedback-and-cost"]["feedback.json"])
    obj(raw["native-visible-feedback-and-cost"]["cost.json"])
    proof = obj(raw["native-attempt-proof"]["attempt-proof.json"])
    if (status.get("schema_version") != "LF_NATIVE_RESULT_SUMMARY_V1"
            or status.get("status") != "PASS" or status.get("production_authority") is not False
            or status.get("receipt_authenticated") is not False
            or status.get("authority") != "REAL_SANDBOX_UNAUTHENTICATED"
            or status.get("task_id") != proof.get("task_id")
            or status.get("attempt") != proof.get("attempt")
            or proof.get("run_id") != run_id
            or status.get("task_pack_sha256") != proof.get("task_pack_sha256")):
        block("NATIVE_PASS_PROOF_MISMATCH")
    task = status["task_id"]
    if not isinstance(task, str) or not TASK.fullmatch(task):
        block("NATIVE_TASK_UNSAFE")
    return raw["native-verified-patch"]["worker.patch"], status, proof


def allowed_paths(reg: dict) -> tuple[str, set[str]]:
    spec = reg.get("task_spec")
    if not isinstance(spec, dict):
        block("TASK_REGISTRATION_INVALID")
    base = spec.get("base_head_sha")
    paths = spec.get("write_path_patterns")
    if (not isinstance(base, str) or not SHA40.fullmatch(base)
            or not isinstance(paths, list) or not paths
            or not all(isinstance(p, str) for p in paths)
            or not frontend_routes.write_scope_fits(paths)):
        # CHG-1024: six files, plus up to twelve page files (reference views).
        block("TASK_SCOPE_INVALID")
    try:
        safe = validate_write_paths(paths)
    except WriteScopeError:
        block("TASK_SCOPE_UNSAFE")
    return base, safe


def validate_patch_against_repo(root: Path, patch: bytes, base: str,
                                allowed: set[str]) -> dict[str, str]:
    if not patch or len(patch) > 1_000_000 or b"\x00" in patch:
        block("PATCH_BYTES_INVALID")
    main = command(["git", "rev-parse", "HEAD"], cwd=root).decode().strip()
    if command(["git", "status", "--porcelain"], cwd=root):
        block("WORKTREE_DIRTY")
    command(["git", "merge-base", "--is-ancestor", base, main], cwd=root)
    changed_since = command(["git", "diff", "--name-only", base, main, "--", *sorted(allowed)],
                            cwd=root).decode().splitlines()
    if changed_since:
        block("TASK_BASE_STALE")
    command(["git", "apply", "--check", "--index", "-"], cwd=root, input_bytes=patch)
    command(["git", "apply", "--index", "-"], cwd=root, input_bytes=patch)
    statuses = command(["git", "diff", "--cached", "--name-status", "-z"], cwd=root).decode()
    fields = list(filter(None, statuses.split("\x00")))
    if len(fields) < 2 or len(fields) % 2:
        block("PATCH_SCOPE_INVALID")
    changed = {}
    for i in range(0, len(fields), 2):
        state, path = fields[i:i+2]
        if path not in allowed or state not in ("A", "M"):
            block("PATCH_SCOPE_INVALID")
        data = command(["git", "show", ":" + path], cwd=root)
        changed[path] = hashlib.sha256(data).hexdigest()
    if not changed:
        block("PATCH_EMPTY")
    return changed


def chg_payload(number: int, task: str, run_id: int, patch_sha: str,
                paths: list[str], derived: dict | None = None) -> dict:
    ident = f"CHG-{number:04d}"
    derived = derived or {"generator": None, "paths": []}
    return {
        "schema_version": "LF_STANDARD_CHANGE_V1",
        "change_id": ident,
        "title": f"CP3.5: integración verificada nativa {task} (run {run_id})",
        "change_class": "EDITORIAL",
        "trigger": {"kind": "OWNER", "reference":
                    "CP3.5 autorizado por Paulo; PR draft automático de PASS nativo"},
        "reason": f"Parche originado exclusivamente en native-verified-patch de la corrida "
                  f"nativa PASS {run_id}, SHA-256 {patch_sha}; rutas y bytes aplicados "
                  f"sin reconstruir propuesta, sin exámenes ni aprobación automática.",
        "artifacts": [],
        "derived": {"generator": derived["generator"],
                    "paths": sorted(derived["paths"]),
                    "attribution": "CP3.5_TRUSTED_GENERATOR_NOT_WORKER"},
        "affected": {"rule_ids": [], "term_ids": [],
                     "paths": sorted(paths + derived["paths"] + [f"standards/changes/{ident}.json",
                                             "standards/CAMBIOS.md"])},
        "existing_code_impact": {"mode": "NEW_OR_MODIFIED_ONLY",
                                  "baseline_ref": "standards/baseline/",
                                  "expected_direction": "NON_INCREASING"},
        "security_pin_invalidation": {"invalidates": False, "affected_artifacts": []},
        "requested_by": "agent:gpt", "approved_by": route_identity.OWNER_LOGIN,
        "evidence": {"pr_url": ""},
    }



def mechanical_derivatives(root: Path, worker_paths: set[str]) -> dict:
    """Trusted CP3.5-only generated outputs, never part of native patch."""
    try:
        return generate_derivatives(root, worker_paths, command)
    except DerivedGenerationBlocked as exc:
        raise IntegrationBlocked(str(exc)) from exc

CODE_ROOT = Path(__file__).resolve().parents[2]


def route_chg_span() -> tuple[int, int]:
    """CHG-1065: the route's own CHG range, from main's trusted control code."""
    try:
        route = json.loads((CODE_ROOT / "standards/changes/ranges.json")
                           .read_text("utf-8"))["route"]
        low, high = route["from"], route["to"]
    except (OSError, ValueError, UnicodeError, KeyError, TypeError):
        block("CHG_RANGES_INVALID")
    if not (isinstance(low, int) and isinstance(high, int) and 1 <= low <= high <= 9999):
        block("CHG_RANGES_INVALID")
    return low, high


def next_chg(root: Path) -> int:
    # CHG-1065: max+1 only inside the route's range, never in a session's series.
    low, high = route_chg_span()
    used = [int(p.stem[4:]) for p in (root / "standards/changes").glob("CHG-????.json")]
    # Avoid any CHG already advertised in an open PR (concurrent work).
    pulls = json.loads(command(["gh", "pr", "list", "--repo", REPOSITORY,
                               "--state", "open", "--limit", "100",
                               "--json", "title"], cwd=root))
    for pr in pulls:
        used.extend(int(n) for n in CHG.findall(pr.get("title", "")))
    number = max([n for n in used if low <= n <= high] + [low - 1]) + 1
    if number > high:
        block("CHG_ROUTE_RANGE_EXHAUSTED")
    return number


def record_change(root: Path, number: int, task: str,
                  run_id: int, patch_sha: str, paths: list[str],
                  derived: dict | None = None) -> Path:
    dest = root / f"standards/changes/CHG-{number:04d}.json"
    if dest.exists():
        block("CHG_COLLISION")
    payload = chg_payload(number, task, run_id, patch_sha, paths, derived)
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
    return dest


def confirm_class_after_commit(root: Path, chg: Path) -> None:
    """C9 compares base with HEAD, therefore check only AFTER committing."""
    for attempt in range(2):
        process = subprocess.run(
            ["python3", "standards/tools/changes.py", "check",
             "--base", "origin/main"], cwd=root, capture_output=True)
        if process.returncode == 0:
            return
        try:
            result = json.loads(process.stdout)
        except (UnicodeError, ValueError):
            block("C9_CHECK_INVALID")
        errors = {item.get("reason_code") for item in result.get("findings", [])}
        classes = result.get("detected_class", [])
        if (errors != {"CHANGE_CLASS_MISMATCH"} or not isinstance(classes, list)
                or len(classes) > 1
                or (classes and classes[0] not in ("ADDITIVE", "EDITORIAL"))
                or attempt):
            block("C9_CHECK_FAILED")
        payload = obj(chg.read_bytes())
        payload["change_class"] = classes[0] if classes else "EDITORIAL"
        chg.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
        current_branch = command(["git", "branch", "--show-current"],
                                 cwd=root).decode().strip()
        kind = ("registration" if current_branch.startswith("lf/native-registration/")
                else "integration" if current_branch.startswith("lf/native-integration/")
                else "registry")
        synchronize(root, kind, chg_file=chg.relative_to(root).as_posix())
        command(["git", "commit", "-m", "CP3.5: align C9 detected change class and view"], cwd=root)
    block("C9_CHECK_FAILED")


def existing_integration_branch(root: Path, branch: str, expected_tree: str) -> str | None:
    """Resume only from a remote commit with an exactly identical full tree."""
    if not branch.startswith("lf/native-integration/") or not SHA40.fullmatch(expected_tree):
        block("INTEGRATION_BRANCH_INVALID")
    raw = command(["git", "ls-remote", "--heads", "origin", "refs/heads/" + branch],
                  cwd=root).decode("ascii").strip()
    if not raw:
        return None
    parts = raw.split()
    if len(parts) != 2 or not SHA40.fullmatch(parts[0]) or parts[1] != "refs/heads/" + branch:
        block("INTEGRATION_BRANCH_INVALID")
    remote_sha = parts[0]
    command(["git", "fetch", "--no-tags", "origin", remote_sha], cwd=root)
    remote_tree = command(["git", "rev-parse", remote_sha + "^{tree}"], cwd=root).decode().strip()
    if remote_tree != expected_tree:
        block("BRANCH_EXISTS_DIFFERENT")
    return remote_sha


def reconstruct_existing_branch(root: Path, branch: str, patch: bytes,
                                base: str, allowed: set[str], task: str,
                                run_id: int) -> tuple[int, dict[str, str], str] | None:
    """Rebuild on the branch's original main parent, then compare full Git trees.

    The trusted main may have advanced since a first integration attempt. Its
    newer standards ledger must not manufacture a false content mismatch.
    """
    raw = command(["git", "ls-remote", "--heads", "origin", "refs/heads/" + branch],
                  cwd=root).decode("ascii").strip()
    if not raw:
        return None
    fields = raw.split()
    if (len(fields) != 2 or not SHA40.fullmatch(fields[0])
            or fields[1] != "refs/heads/" + branch):
        block("BRANCH_EXISTS_DIFFERENT")
    remote_sha = fields[0]
    command(["git", "fetch", "--no-tags", "origin", remote_sha], cwd=root)
    lineage = command(["git", "rev-list", "--parents", "-n", "1", remote_sha],
                      cwd=root).decode().split()
    if len(lineage) != 2 or lineage[0] != remote_sha:
        block("BRANCH_EXISTS_DIFFERENT")
    parent = lineage[1]
    # The original main must remain trusted and contained in current main.
    current_main = command(["git", "rev-parse", "origin/main"], cwd=root).decode().strip()
    command(["git", "merge-base", "--is-ancestor", parent, current_main], cwd=root)
    changed_names = command(["git", "diff", "--name-only", parent, remote_sha],
                            cwd=root).decode().splitlines()
    matches = [name for name in changed_names
               if re.fullmatch(r"standards/changes/CHG-[0-9]{4}\.json", name)]
    if len(matches) != 1:
        block("BRANCH_EXISTS_DIFFERENT")
    chg_file = matches[0]
    number = int(Path(chg_file).stem[4:])
    # A trusted product-generator may add derived TypeScript; never expand
    # the native Worker write scope.
    raw_record = command(["git", "show", remote_sha + ":" + chg_file], cwd=root)
    recorded = obj(raw_record)
    derived = recorded.get("derived", {"paths": [], "generator": None})
    generated_paths = derived.get("paths", []) if isinstance(derived, dict) else []
    if (not isinstance(generated_paths, list)
            or any(not isinstance(x, str) or not x.startswith(_derived_generated_root())
                   for x in generated_paths)
            or set(changed_names) != allowed | set(generated_paths) | {chg_file, "standards/CAMBIOS.md"}):
        block("BRANCH_EXISTS_DIFFERENT")
    try:
        with tempfile.TemporaryDirectory(prefix="cp35-replay-") as temporary:
            work = Path(temporary) / "source"
            command(["git", "worktree", "add", "--detach", str(work), parent], cwd=root)
            try:
                changed = validate_patch_against_repo(work, patch, base, allowed)
                derived = mechanical_derivatives(work, set(changed))
                payload = chg_payload(number, task, run_id,
                                      hashlib.sha256(patch).hexdigest(),
                                      list(changed), derived)
                target = work / chg_file
                target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
                command(["git", "add", "--", *sorted(changed), chg_file], cwd=work)
                synchronize(work, "integration", base=parent, chg_file=chg_file)
                expected_tree = command(["git", "write-tree"], cwd=work).decode().strip()
            finally:
                command(["git", "worktree", "remove", "--force", str(work)], cwd=root)
    except (OSError, ValueError):
        block("BRANCH_EXISTS_DIFFERENT")
    remote_tree = command(["git", "rev-parse", remote_sha + "^{tree}"],
                          cwd=root).decode().strip()
    if expected_tree != remote_tree:
        block("BRANCH_EXISTS_DIFFERENT")
    _require_live_task(root, task)
    command(["git", "switch", "-c", branch, remote_sha], cwd=root)
    return number, changed, parent


def lifecycle_api(path: str):
    """M3 (CHG-0724): D22 reads through the shared resilient reader (bounded
    retry, typed cause), bound to this fixed repository and the job token."""
    if os.environ.get("GITHUB_REPOSITORY") != REPOSITORY:
        raise RequestStateError("REQUEST_STATE_UNRESOLVED", cause="GITHUB_AUTH")
    return github_issue_api(path)


def _require_live_task(root: Path, task: str) -> None:
    try:
        require_task_open(task, root=root, api=lifecycle_api)
    except RequestStateError as exc:
        code = str(exc)
        if code in ("REQUEST_CLOSED", "REQUEST_SUSPENDED"):
            block(code)
        # M3.2: fixed typed cause only (never a body, token or issue data).
        block("REQUEST_STATE_UNRESOLVED:" + exc.cause)
    finally:
        print(ratelimit_line(), file=sys.stderr)  # M3.3 diagnostic only


def remote_lot(root: Path, task: str) -> dict | None:
    """CHG-1147: the lot's product when it lives in another repository; None
    for a lot of the sandbox (nothing is read)."""
    from pilot.orchestrator import composite_lot
    try:
        return composite_lot.resolve(root, task)
    except composite_lot.CompositeLotBlocked as exc:
        block(str(exc))


def publish_remote(root: Path, lot: dict, patch: bytes, allowed: set[str], run_id: int, *,
                   fetch=None, existing=None, push=None, record=None) -> dict:
    """CHG-1147: the verified patch as the lot's branch in its product
    (remote_branch), never as a PR of the route. The commit is always built
    and checked. Writing there needs E4's permission: the workflow has none,
    so without ``push`` it stops with CP35_REMOTE_BRANCH_NO_PERMISSION and
    says on stderr which commit it would publish. CHG-1332: with ``push``,
    that commit is first recorded in the route (remote_record)."""
    from pilot.orchestrator import composite_lot, composite_source, remote_branch, remote_record
    try:
        with tempfile.TemporaryDirectory(prefix="cp35-remote-") as tmp:
            product = (fetch or composite_lot.fetch_on_main)(
                lot["product_repo"], lot["product_sha"], Path(tmp) / "product.git")
            moved = composite_source._git(product, "--literal-pathspecs", "diff", "--name-only",
                                          lot["product_sha"], "refs/heads/main", "--", *sorted(allowed))
            if moved.strip():
                block("TASK_BASE_STALE")
            built = remote_branch.build(product, lot["product_sha"], patch, request=lot["request"],
                                        task=lot["task"], allowed=allowed)
            print("CP35_REMOTE_BRANCH_BUILT:" + json.dumps(built, sort_keys=True), file=sys.stderr)
            _require_live_task(root, lot["task"])
            outcome = remote_branch.publish(product, built, destination=lot["destination"], root=root,
                                            existing=existing, push=push,
                                            record=lambda: (record or remote_record.draft)(
                                                root, lot, built, run_id))
    except (composite_lot.CompositeLotBlocked, composite_source.CompositeError,
            remote_branch.RemoteBranchBlocked, remote_record.RemoteRecordBlocked) as exc:
        block(str(exc))
    return {**built, "product_repo": lot["product_repo"], "outcome": outcome, "run_id": run_id,
            "merge_authorized": False}


def publish(root: Path, run_id: int, patch: bytes, status: dict, proof: dict) -> dict:
    task = status["task_id"]
    _require_live_task(root, task)
    reg_path = root / f"pilot/worker_v08/native_tasks/{task}.json"
    if reg_path.is_symlink() or not reg_path.is_file():
        block("NATIVE_TASK_UNREGISTERED")
    reg = obj(reg_path.read_bytes())
    base, allowed = allowed_paths(reg)
    remote = remote_lot(root, task)
    if (status.get("task_pack_sha256") != proof.get("task_pack_sha256")
            or not SHA64.fullmatch(status.get("proposal_sha256", ""))):
        block("NATIVE_PROOF_INVALID")
    main = command(["git", "rev-parse", "HEAD"], cwd=root).decode().strip()
    if main != command(["git", "rev-parse", "origin/main"], cwd=root).decode().strip():
        block("MAIN_NOT_CURRENT")
    if remote is not None:
        return publish_remote(root, remote, patch, allowed, run_id)
    branch = f"lf/native-integration/{task}-run-{run_id}"
    patch_hash = hashlib.sha256(patch).hexdigest()
    # Replay (including T46 source_run_id) never bypasses live authorization.
    _require_live_task(root, task)
    resumed = reconstruct_existing_branch(root, branch, patch, base, allowed, task, run_id)
    if resumed is None:
        changed = validate_patch_against_repo(root, patch, base, allowed)
        derived = mechanical_derivatives(root, set(changed))
        _require_live_task(root, task)
        num = next_chg(root)
        chg = record_change(root, num, task, run_id, patch_hash,
                            list(changed), derived)
        command(["git", "add", "--", str(chg.relative_to(root))], cwd=root)
        synchronize(root, "integration",
                    chg_file=chg.relative_to(root).as_posix())
        current_remote = command(["git", "ls-remote", "origin", "refs/heads/main"],
                                 cwd=root).decode().split()[0]
        if current_remote != main:
            block("MAIN_MOVED_BEFORE_PUBLICATION")
        _require_live_task(root, task)
        command(["git", "switch", "-c", branch], cwd=root)
        command(["git", "commit", "-m",
                 f"[CP3.5][CHG-{num:04d}] verified native patch {task} run {run_id}"],
                cwd=root)
        confirm_class_after_commit(root, chg)
        _require_live_task(root, task)
        command(["git", "push", "--set-upstream", "origin", branch], cwd=root)
        check_base = "origin/main"
    else:
        num, changed, check_base = resumed
        chg = root / f"standards/changes/CHG-{num:04d}.json"
        derived = obj(chg.read_bytes()).get("derived", {"paths": [], "generator": None})
    body = (f"CP3.5: PASS verificado por workflow nativo confiable.\n\n"
            f"- Task: `{task}` · run: {run_id} · base: `{base}`\n"
            f"- Native patch SHA-256: `{patch_hash}`\n"
            f"- Source files SHA-256 after exact application: "
            + json.dumps(changed, sort_keys=True) + "\n"
            + f"- Derived by CP3.5, not Worker: {json.dumps(derived, sort_keys=True)}\\n"
            f"- CHG-{num:04d}; sin etiquetado ni merge automático. "
            f"Claude revisa; Paulo aplica ready-to-merge.\n")
    _require_live_task(root, task)
    url = command(["gh", "pr", "create", "--repo", REPOSITORY, "--base", "main",
                   "--head", branch, "--draft",
                   "--title", f"[DRAFT][CP3.5][CHG-{num:04d}] Verified native {task} run {run_id}",
                   "--body", body], cwd=root).decode().strip()
    payload = obj(chg.read_bytes())
    payload["evidence"]["pr_url"] = url
    chg.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "utf-8")
    synchronize(root, "integration", base=check_base,
                chg_file=chg.relative_to(root).as_posix())
    command(["python3", "standards/tools/changes.py", "check", "--base", check_base], cwd=root)
    command(["git", "commit", "-m", f"[CP3.5][CHG-{num:04d}] record PR evidence"], cwd=root)
    _require_live_task(root, task)
    command(["git", "push", "origin", branch], cwd=root)
    final_head = command(["git", "rev-parse", "HEAD"], cwd=root).decode().strip()
    # GITHUB_TOKEN-created PR events do not reliably start CI. Dispatch exactly
    # once, by the final HEAD branch; the Train verifies exact HEAD checks.
    command(["gh", "workflow", "run", "ci.yml", "--repo", REPOSITORY,
             "--ref", branch], cwd=root)
    return {"pr_url": url, "branch": branch, "head_sha": final_head,
            "run_id": run_id, "patch_sha256": patch_hash, "files_sha256": changed,
            "derived": derived,
            "merge_authorized": False}


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--run-id", type=int, required=True)
    p.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = p.parse_args()
    if args.run_id <= 0 or os.environ.get("GITHUB_REPOSITORY") != REPOSITORY:
        block("RUN_ID_OR_REPOSITORY_INVALID")
    try:
        patch, status, proof = get_verified_patch(args.run_id)
        print(json.dumps(publish(args.root, args.run_id, patch, status, proof),
                         sort_keys=True))
    except (IntegrationBlocked, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, IntegrationBlocked):
            report_main_moved(str(exc))
        print(str(exc) if isinstance(exc, IntegrationBlocked) else "CP35_INTEGRATION_BLOCKED",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
