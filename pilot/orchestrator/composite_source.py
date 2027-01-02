#!/usr/bin/env python3
"""CHG-1128 (E3 A4): compose a lot's workspace for a product that lives in
another repository: the product's files at one commit plus the route's layer.

Nothing uses it yet: no workflow, no generator and no Worker imports it.

The product is read without a token at an exact commit (public repository).
The layer is a closed list, read from a commit of the route (never from the
working tree):

  TOOLS          the visible commands' own files, always all of them;
  the profile    pilot/config/projects/<project>.json;
  active project written here, because the Worker's commands run with a clean
                 environment and the route's own file names the sandbox;
  the request    request.md, reuse_assessment.json and the contract skeletons
                 of THIS request, when they exist;
  the lot        .lf/worker-context/<task>/ of THIS lot, when it exists.

Anything else of the route stays out: the encrypted exams (pilot/holdouts/),
other requests, other lots of this request, standards/, analysis/ and vendor/.
Every layer path is inside a RESERVED folder and a product that brings one of
those folders stops the composition, so the two sides never share a path.

The result is a Git checkout with one commit, without parents, whose author,
date and message are fixed: its SHA depends only on the composed files. Two
jobs with the same content get the same SHA. Where each file came from is in
the receipt (printed, never written in the workspace).

    python3 pilot/orchestrator/composite_source.py --product-repo owner/name \
        --product-sha <40 hex> --project saly --request req-1 --task req1backend1 \
        --output DIR
    exit 0 composed (one line of JSON); 2 BLOCKED:<code> (DIR does not exist)
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pilot.config import project_config

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_VERSION = "LF_COMPOSITE_SOURCE_V1"

# The route's own folders. The product's CI refuses the same four.
RESERVED = ("pilot", "standards", ".lf", "analysis")
HOLDOUTS = "pilot/holdouts"
CONTEXT_ROOT = ".lf/worker-context"

# What the visible commands of the CONTRATO, BACKEND, DATA and INFRA lots run
# (generate_chain.acceptance) and the files those tools load. The FRONTEND
# tools are not here: no product profile has an npm component yet.
TOOLS = (
    "pilot/config/project_config.py",
    "pilot/orchestrator/component_service.py",
    "pilot/orchestrator/contract_ficha.py",
    "pilot/orchestrator/contract_validate.py",
    "pilot/orchestrator/dependency_allowlist_v1.json",
    "pilot/orchestrator/infra_lot.py",
    "pilot/orchestrator/infra_validate.py",
    "pilot/orchestrator/schema_index.py",
)
REQUEST_FILES = ("request.md", "reuse_assessment.json")
# CHG-1331: which files the request's lots already in the product left there
# (remote_chain.integrated_files). Read by pilot/worker_v08/reuse_evidence.py.
INTEGRATIONS = "integrated_lots.json"
SKELETON = re.compile(r"templates/[a-z][a-z0-9-]*[.]skeleton[.]json\Z")

SHA = re.compile(r"[0-9a-f]{40}\Z")
REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}\Z")
REQUEST = re.compile(r"req-([1-9][0-9]{0,8})\Z")
TASK = re.compile(r"req([1-9][0-9]{0,8})[a-z]+[0-9]+\Z")
FILE_MODES = ("100644", "100755")

# CHG-1142: marks a repository made here; never fetched nor pushed by the route.
COMPOSITE_REF = "refs/lf/composite"
COMMIT_MESSAGE = "LF composite workspace v1\n"
COMMIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "LF Composite Workspace", "GIT_AUTHOR_EMAIL": "composite@invalid.local",
    "GIT_COMMITTER_NAME": "LF Composite Workspace", "GIT_COMMITTER_EMAIL": "composite@invalid.local",
    "GIT_AUTHOR_DATE": "1767225600 +0000", "GIT_COMMITTER_DATE": "1767225600 +0000",
}


class CompositeError(RuntimeError):
    """The workspace cannot be composed; the message is the code."""


def _deny(code: str) -> None:
    raise CompositeError(code)


def _git(root: Path, *args: str, data: bytes | None = None, extra: dict | None = None) -> bytes:
    # Built from nothing: no credential, no user or system configuration and
    # no GIT_* variable of the job reaches Git.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.devnull, "LANG": "C.UTF-8",
           "LC_ALL": "C.UTF-8", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", **(extra or {})}
    for key in ("HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "GIT_SSL_CAINFO"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    try:
        done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false",
                               "-c", "core.autocrlf=false", "-C", str(root), *args],
                              input=data, stdin=subprocess.DEVNULL if data is None else None,
                              capture_output=True, timeout=300, env=env)
    except (OSError, subprocess.TimeoutExpired):
        _deny("COMPOSITE_GIT_FAILED:" + args[0])
    if done.returncode:
        _deny("COMPOSITE_GIT_FAILED:" + args[0])
    return done.stdout


def _commit(repo: Path, sha: str, code: str) -> str:
    if not isinstance(sha, str) or SHA.match(sha) is None:
        _deny(code)
    try:
        kind = _git(repo, "cat-file", "-t", sha)
    except CompositeError:
        _deny(code)
    if kind.strip() != b"commit":
        _deny(code)
    return sha


def _safe(path: str) -> str:
    parts = path.split("/")
    if (any(p in ("", ".", "..") or p.casefold() == ".git" for p in parts) or "\\" in path
            or any(ord(c) < 32 or ord(c) == 127 for c in path)):
        _deny("COMPOSITE_PATH_UNSAFE")
    return path


def _tree(repo: Path, commit: str, *paths: str) -> dict[str, tuple[str, str]]:
    """{path: (mode, blob)} of a commit; literal paths, never patterns."""
    raw = _git(repo, "--literal-pathspecs", "ls-tree", "-r", "-z", "--full-tree", commit,
               *(["--", *paths] if paths else []))
    found = {}
    for row in raw.split(b"\0"):
        if not row:
            continue
        meta, name = row.split(b"\t", 1)
        mode, _, blob = meta.decode("ascii").split(" ")
        try:
            path = _safe(name.decode("utf-8"))
        except UnicodeDecodeError:
            _deny("COMPOSITE_PATH_UNSAFE")
        found[path] = (mode, blob)
    return found


def _regular(entries: dict[str, tuple[str, str]]) -> None:
    """The vendored Worker accepts regular files only: no symlink, no submodule."""
    for path, (mode, _) in sorted(entries.items()):
        if mode not in FILE_MODES:
            _deny("COMPOSITE_NOT_A_REGULAR_FILE:" + path)


def _blobs(repo: Path, entries: dict[str, tuple[str, str]]) -> dict[str, bytes]:
    """The bytes of every entry, in one call."""
    names = sorted(entries)
    out = _git(repo, "cat-file", "--batch",
               data="".join(entries[name][1] + "\n" for name in names).encode("ascii"))
    found, at = {}, 0
    for name in names:
        end = out.index(b"\n", at)
        header = out[at:end].split(b" ")
        if len(header) != 3 or header[1] != b"blob":
            _deny("COMPOSITE_BLOB_MISSING:" + name)
        size = int(header[2])
        found[name] = out[end + 1:end + 1 + size]
        at = end + 1 + size + 1
    return found


def product_entries(repo: Path, sha: str) -> dict[str, tuple[str, str]]:
    """The product's files at `sha`; stops when it brings a reserved folder
    (or a file, link or submodule with that name, in any letter case)."""
    entries = _tree(repo, _commit(repo, sha, "COMPOSITE_PRODUCT_COMMIT_INVALID"))
    if not entries:
        _deny("COMPOSITE_PRODUCT_EMPTY")
    for path in sorted(entries):
        if path.split("/", 1)[0].casefold() in RESERVED:
            _deny("COMPOSITE_RESERVED_PATH:" + path)
    _regular(entries)
    return entries


def layer_entries(repo: Path, sha: str, *, project: str, request: str,
                  task: str) -> tuple[dict[str, tuple[str, str]], dict[str, bytes]]:
    """(the route's committed files of the closed list, the generated ones)."""
    _commit(repo, sha, "COMPOSITE_ROUTE_COMMIT_INVALID")
    if not isinstance(project, str) or project_config.PROJECT_ID.fullmatch(project) is None:
        _deny("COMPOSITE_PROJECT_INVALID")
    asked = REQUEST.match(request) if isinstance(request, str) else None
    if asked is None:
        _deny("COMPOSITE_REQUEST_INVALID")
    lot = TASK.match(task) if isinstance(task, str) else None
    if lot is None or lot.group(1) != asked.group(1):
        _deny("COMPOSITE_TASK_NOT_OF_REQUEST")

    profile = f"{project_config.CONFIG_DIR}/{project}.json"
    entries = {}
    # CHG-1141: the project's own dependency list; infra_lot reads it there.
    for path in (*TOOLS, profile, f"pilot/orchestrator/dependency_allowlists/{project}.json"):
        found = _tree(repo, sha, path)
        if set(found) != {path}:
            _deny("COMPOSITE_LAYER_MISSING:" + path)
        entries.update(found)
    _regular(entries)
    try:
        config = project_config.validate(
            json.loads(_blobs(repo, {profile: entries[profile]})[profile].decode("utf-8")), project=project)
    except (UnicodeError, ValueError):
        _deny("COMPOSITE_PROJECT_INVALID")

    folder = config["storage"]["requests_root"] + "/" + request
    for path, entry in _tree(repo, sha, folder).items():
        name = path[len(folder) + 1:]
        if name in REQUEST_FILES or SKELETON.match(name):
            entries[path] = entry
    entries.update(_tree(repo, sha, f"{CONTEXT_ROOT}/{task}"))
    _regular(entries)

    generated = {project_config.ACTIVE_PROJECT_PATH: (json.dumps(
        {"schema_version": "LF_ACTIVE_PROJECT_V1", "project_id": project}, indent=2) + "\n").encode("utf-8")}
    for path in (*entries, *generated):     # by construction; checked anyway
        if path.split("/", 1)[0] not in RESERVED or path.startswith(HOLDOUTS):
            _deny("COMPOSITE_LAYER_OUTSIDE_LIST:" + path)
    return entries, generated


def compose(product: Path, product_sha: str, output: Path, *, project: str, request: str, task: str,
            route: Path, route_sha: str | None = None) -> dict:
    """Compose `output` (it must not exist) from two local repositories."""
    output = Path(output)
    if output.exists() or output.is_symlink():
        _deny("COMPOSITE_OUTPUT_EXISTS")
    if route_sha is None:
        route_sha = _git(route, "rev-parse", "--verify", "HEAD^{commit}").decode("ascii").strip()
    ours = product_entries(product, product_sha)
    layer, generated = layer_entries(route, route_sha, project=project, request=request, task=task)
    generated.update(_integrations(route, route_sha, product, product_sha, project=project, request=request))
    content = {**_blobs(product, ours), **_blobs(route, layer), **generated}
    modes = {path: mode for path, (mode, _) in {**ours, **layer}.items()}
    output.mkdir(parents=True)
    try:
        composite, tree = _write(output, content, modes, {**ours, **layer})
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise
    return {"schema_version": SCHEMA_VERSION, "composite_sha": composite, "tree_sha": tree,
            "project": project, "request": request, "task": task,
            "product_sha": product_sha, "product_files": len(ours),
            "route_sha": route_sha, "layer": sorted(layer), "layer_generated": sorted(generated)}


def _integrations(route: Path, route_sha: str, product: Path, product_sha: str, *, project: str,
                  request: str) -> dict[str, bytes]:
    """CHG-1331: a later lot of the request may reuse a file an earlier one
    changed. The proof is in the two histories, which the workspace does not
    have: it is read here, at exactly these two commits. {} when no lot of the
    request is in the product yet: the workspace is the one of before."""
    from pilot.orchestrator import remote_chain
    profile = f"{project_config.CONFIG_DIR}/{project}.json"
    storage = json.loads(_blobs(route, _tree(route, route_sha, profile))[profile].decode("utf-8"))["storage"]
    try:
        value = remote_chain.integrated_files(route, route_sha, product, product_sha, request, storage)
    except ValueError as exc:                # the other modules' codes
        _deny(str(exc))
    return {} if value is None else {f"{storage['requests_root']}/{request}/{INTEGRATIONS}": (
        json.dumps(value, sort_keys=True, indent=2) + "\n").encode("utf-8")}


def _write(output: Path, content: dict[str, bytes], modes: dict[str, str],
           source: dict[str, tuple[str, str]]) -> tuple[str, str]:
    names = sorted(content)
    for name in names:
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as handle:       # never over another file
                handle.write(content[name])
        except OSError:
            _deny("COMPOSITE_WRITE_FAILED:" + name)
        target.chmod(0o755 if modes.get(name) == "100755" else 0o644)
    _git(output, "init", "-q", "--object-format=sha1", "--initial-branch=composite", "--template=")
    # The bytes as they are: no filter or line-ending rule of the product.
    blobs = _git(output, "hash-object", "-w", "--no-filters", "--stdin-paths",
                 data="".join(name + "\n" for name in names).encode("utf-8")).decode("ascii").split()
    written = dict(zip(names, blobs, strict=True))
    for name, (_, blob) in source.items():
        if written[name] != blob:
            _deny("COMPOSITE_BLOB_DRIFT:" + name)
    _git(output, "update-index", "-z", "--index-info", data="".join(
        f"{modes.get(name, '100644')} {written[name]}\t{name}\0" for name in names).encode("utf-8"))
    # The vendored Worker stages its copy with `git add --all`: a file the
    # product's .gitignore covers would vanish there without a word.
    ignored = _git(output, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard").split(b"\0")[0]
    if ignored:
        _deny("COMPOSITE_IGNORED_PATH:" + ignored.decode("utf-8"))
    tree = _git(output, "write-tree").decode("ascii").strip()
    commit = _git(output, "commit-tree", tree, data=COMMIT_MESSAGE.encode("utf-8"),
                  extra=COMMIT_IDENTITY).decode("ascii").strip()
    _git(output, "update-ref", "HEAD", commit)
    _git(output, "update-ref", COMPOSITE_REF, commit)      # read by lot_preflight.base_tree
    if _git(output, "status", "--porcelain=v1", "-z", "--untracked-files=all"):
        _deny("COMPOSITE_NOT_CLEAN")
    return commit, tree


def product_url(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def fetch_product(repo: str, sha: str, dest: Path) -> Path:
    """The product's commit in a bare repository, read without a token."""
    if not isinstance(repo, str) or REPO.match(repo) is None:
        _deny("COMPOSITE_PRODUCT_REPO_INVALID")
    if not isinstance(sha, str) or SHA.match(sha) is None:
        _deny("COMPOSITE_PRODUCT_COMMIT_INVALID")
    dest.mkdir(parents=True)
    _git(dest, "init", "-q", "--bare", "--object-format=sha1", "--template=")
    _git(dest, "fetch", "-q", "--depth=1", "--no-tags", product_url(repo), sha)
    _commit(dest, sha, "COMPOSITE_PRODUCT_COMMIT_INVALID")
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="composite_source.py")
    parser.add_argument("--product-repo", required=True)
    parser.add_argument("--product-sha", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--request", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--route-sha", help="a commit of this repository (default: HEAD)")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        with tempfile.TemporaryDirectory(prefix="lf-composite-") as tmp:
            product = fetch_product(args.product_repo, args.product_sha, Path(tmp) / "product.git")
            receipt = compose(product, args.product_sha, args.output, project=args.project,
                              request=args.request, task=args.task, route=ROOT, route_sha=args.route_sha)
    except CompositeError as exc:
        print("BLOCKED:" + str(exc), file=sys.stderr)
        return 2
    print(json.dumps({**receipt, "product_repo": args.product_repo}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
