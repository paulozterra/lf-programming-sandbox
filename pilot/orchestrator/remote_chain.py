"""CHG-1147 (E3): the chain of a request whose product lives in another
repository: which of its lots the product already has, and the tree its
pending lots are planned on.

A lot counts as integrated when the product's main has, on its first-parent
history, a merge commit of exactly the branch CP3.5 builds for it
(remote_branch): the same commit, over the product commit its registration
names, inside its write paths and unchanged by the merge. CHG-1332: that
commit must be the one CP3.5 recorded in the route (remote_record); one that
only looks like it stops the chain. Merging there is
somebody's decision; nothing here merges, pushes or writes in the product,
and it is read without a token.

A request of the sandbox never gets here: `open_chain` answers None without
reading the network.
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import contextlib
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

from pilot.config import destinations, project_config
from pilot.orchestrator import composite_lot as cl, composite_source as cs, remote_branch as rb, remote_record as rr

SUFFIX = r"(?:[2-9]|[1-9][0-9]+)?"          # chain_contract.attest_merge: a retry of the same lot
PULL = re.compile(rb"Merge pull request #([1-9][0-9]{0,8}) from ")
EMPTY_REGISTRY = b'{"entries": [], "schema_version": "T7_IMPLEMENTED_REGISTRY_V1"}\n'
COMPLETE = "REMOTE_CHAIN_COMPLETE"          # every lot is in the product; the closure is not connected


class RemoteChainBlocked(ValueError):
    """The message is the code."""


def _deny(code: str) -> None:
    raise RemoteChainBlocked(code)


def _text(repo: Path, *args: str) -> str:
    return cs._git(repo, *args).decode("utf-8", "replace")


def _changes(repo: Path, old: str, new: str) -> dict[str, str]:
    raw = _text(repo, "diff-tree", "-r", "-z", "--no-renames", "--name-status", old, new).split("\0")[:-1]
    return dict(zip(raw[1::2], raw[::2], strict=True))


def _records(control: Path, task: str) -> list[tuple[str, dict]]:
    """(task, registration) of the lot's task and its numbered retries."""
    folder = project_config.storage_path("registrations_root", root=control)
    named = re.compile(re.escape(task) + SUFFIX)
    found = []
    for file in sorted(folder.glob(task + "*.json")):
        if named.fullmatch(file.stem) is None:
            continue
        value = json.loads(file.read_text("utf-8")) if not file.is_symlink() else None
        if not isinstance(value, dict) or not isinstance(value.get("task_spec"), dict):
            _deny("REMOTE_CHAIN_REGISTRATION_INVALID")
        if "composite" in value:
            found.append((file.stem, value))
    return found


def integration(control: Path, product: Path, tip: str, task: str,
                write_paths: list[str] | None = None, *,
                records: list[tuple[str, dict]] | None = None,
                verified: dict[str, object] | None = None) -> dict | None:
    """The receipt of the lot in the product at `tip`, in the shape of
    chain_contract.attest_merge; None while it is not there. `records`: the
    lot's registrations when they are not those of `control`'s files, with
    `verified`, {task: its remote_record}."""
    found = []
    for name, record in _records(control, task) if records is None else records:
        composite = cl.check_record(record["composite"])
        base = composite["product_sha"]
        allowed = set(write_paths if write_paths is not None else record["task_spec"]["write_path_patterns"])
        for row in _text(product, "rev-list", "--first-parent", "--merges", "--parents",
                         f"{base}..{tip}").splitlines():
            merge, *parents = row.split()
            if len(parents) != 2 or not rb.is_lot_commit(product, parents[1], base, name):
                continue
            _verified(control, name, composite, parents[1], verified)
            changed = _changes(product, parents[0], merge)
            if changed != _changes(product, base, parents[1]) or not set(changed) <= allowed:
                _deny("REMOTE_CHAIN_MERGE_ALTERED")
            for path in changed:            # the merge keeps the verified bytes
                if (_text(product, "rev-parse", f"{merge}:{path}")
                        != _text(product, "rev-parse", f"{parents[1]}:{path}")):
                    _deny("REMOTE_CHAIN_MERGE_ALTERED")
            number = PULL.match(cs._git(product, "show", "-s", "--format=%B", merge))
            found.append({"merge_sha": merge, "expected_files": sorted(changed), "task_name": name,
                          "integration_pr": int(number.group(1)) if number else None})
    if len(found) > 1:
        _deny("DUPLICATE_LOT_MERGE")
    return found[0] if found else None


def _verified(control: Path, name: str, composite: dict, commit: str, given: dict[str, object] | None) -> None:
    """CHG-1332: `commit` is the one the route recorded for the lot `name`."""
    request = "req-" + cs.TASK.match(name).group(1)
    try:
        value = rr.read(control, request, name) if given is None else given.get(name)
        if value is None:
            _deny("REMOTE_CHAIN_LOT_NOT_RECORDED")
        if rr.check(value, request, name, composite)["commit"] != commit:
            _deny("REMOTE_CHAIN_LOT_NOT_VERIFIED")
    except rr.RemoteRecordBlocked as exc:
        _deny(str(exc))


def integrated_in(control: Path, product: Path, tip: str):
    """exam_dependencies.pending_dependencies' question, asked to the product."""
    return lambda task: integration(control, product, tip, task) is not None


def integrated_files(route: Path, route_sha: str, product: Path, product_sha: str, request: str,
                     storage: dict) -> dict | None:
    """CHG-1331: the files each lot of the request already in the product left
    there, for reuse_evidence; None when there is none. The plan and the
    registrations are the ones committed at `route_sha`, so whoever composes
    the same two commits again reads the same."""
    folder, tasks = f"{storage['requests_root']}/{request}", storage["registrations_root"]

    def read(*paths):
        entries = cs._tree(route, route_sha, *paths)
        cs._regular(entries)
        return {path: json.loads(raw) for path, raw in cs._blobs(route, entries).items()} if entries else {}
    try:
        plan = read(f"{folder}/lots.json", f"{folder}/chain_plan.json")
        if len(plan) != 2:
            return None                      # not planned: nothing of it can be integrated
        bound = {row["lot_id"]: row["task_name"] for row in plan[f"{folder}/chain_plan.json"]["bindings"]}
        lots = {row["id"]: row["write_paths"] for row in plan[f"{folder}/lots.json"]["lots"]}
        mine = re.compile(re.escape(tasks) + "/(req" + re.escape(request[4:]) + r"[a-z]+[0-9]+)\.json")
        listed = _text(route, "ls-tree", "-z", "--name-only", route_sha, tasks + "/").split("\0")
        names = {found.group(1): path for path in listed if (found := mine.fullmatch(path))}
        stored = read(*names.values()) if names else {}
        records = {name: stored[path] for name, path in sorted(names.items()) if "composite" in stored[path]}
        notes = {name: rr.relative(storage["requests_root"], request, name) for name in records}
        noted = read(*notes.values()) if notes else {}
        verified = {name: noted.get(path) for name, path in notes.items()}
        rows = []
        for lot, paths in sorted(lots.items()):
            own = re.compile(re.escape(bound[lot]) + SUFFIX)
            receipt = integration(route, product, product_sha, bound[lot], paths,
                                  records=[(n, r) for n, r in records.items() if own.fullmatch(n)],
                                  verified=verified)
            if receipt is not None:
                blobs = cs._blobs(product, {p: e for p, e in cs._tree(product, receipt["merge_sha"]).items()
                                            if p in receipt["expected_files"]})
                rows.append({"lot": lot, "merge_sha": receipt["merge_sha"], "files": [
                    {"path": p, "sha256": hashlib.sha256(raw).hexdigest()} for p, raw in sorted(blobs.items())]})
    except (KeyError, TypeError, AttributeError, UnicodeError, json.JSONDecodeError):
        _deny("REMOTE_CHAIN_PLAN_INVALID")
    return {"schema_version": "LF_REMOTE_INTEGRATED_LOTS_V1", "request": request, "lots": rows} if rows else None


class Chain:
    """One remote request during a sweep. `product` is a bare clone."""

    def __init__(self, control: Path, request: str, name: str, item: dict, product: Path):
        self.control, self.request, self.name, self.item, self.product = control, request, name, item, product
        self.tip = _text(product, "rev-parse", "--verify", "refs/heads/main^{commit}").strip()

    def completed(self, lots: dict, bindings: dict) -> dict:
        """As chain_lots.completed_lots, with the product's history."""
        rows = {}
        for lot in lots["lots"]:
            receipt = integration(self.control, self.product, self.tip,
                                  bindings[lot["id"]]["task_name"], lot["write_paths"])
            if receipt is not None:
                rows[lot["id"]] = {"lot_id": lot["id"], **receipt}
        for lot in lots["lots"]:
            if lot["id"] in rows and any(
                    before not in rows or not self._before(rows[before], rows[lot["id"]])
                    for before in lot["depends_on"]):
                _deny("OUT_OF_ORDER_MERGE")
        return rows

    def _before(self, first: dict, second: dict) -> bool:
        try:
            cs._git(self.product, "merge-base", "--is-ancestor", first["merge_sha"], second["merge_sha"])
        except cs.CompositeError:
            return False
        return True

    def pending(self, task: str, *, heads=None) -> list[str]:
        """The product's branches of the lot (or a retry) that wait there."""
        prefix = f"lf/{self.request}/"
        found = (heads or product_heads)(self.item["repo"], prefix)
        return sorted(b for b in found if re.fullmatch(re.escape(prefix + task) + SUFFIX, b))

    def changed_since(self, base: str) -> tuple[str, set[str]]:
        """(route commit, product paths changed) since the registration whose
        composed base is `base` (t4_admission.registration_variant)."""
        folder = project_config.storage_path("registrations_root", root=self.control)
        for file in sorted(folder.glob("req" + self.request[4:] + "*.json")):
            record = json.loads(file.read_text("utf-8"))
            if "composite" in record and record.get("task_spec", {}).get("base_head_sha") == base:
                made = cl.check_record(record["composite"])
                cl.on_main(self.product, made["product_sha"], self.tip, "COMPOSITE_PRODUCT_NOT_ON_MAIN")
                return made["route_sha"], set(_changes(self.product, made["product_sha"], self.tip))
        _deny("REMOTE_CHAIN_REGISTRATION_INVALID")


def product_heads(repo: str, prefix: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="lf-remote-heads-") as tmp:
        raw = _text(Path(tmp), "ls-remote", "--heads", cs.product_url(repo), f"refs/heads/{prefix}*")
    return [row.split("\t", 1)[1].removeprefix("refs/heads/") for row in raw.splitlines()]


@contextlib.contextmanager
def open_chain(control: Path, request: str, *, fetch=None, at: dict | None = None):
    """The request's Chain; None for one of the sandbox (no network).

    CHG-1330: `at` is the product and commit a receipt recorded (``product_base``):
    the chain then stands on that commit, which must be on the product's main."""
    found = cl.remote_destination(control, request)
    if found is None:
        yield None
        return
    with tempfile.TemporaryDirectory(prefix="lf-remote-chain-") as tmp:
        product = (fetch or cl.fetch_main)(found[1]["repo"], Path(tmp) / "product.git")
        chain = Chain(Path(control), request, *found, product)
        if at is not None:
            if at["destination"] != chain.name:
                _deny("REMOTE_CHAIN_PRODUCT_MISMATCH")
            cl.on_main(product, at["commit"], chain.tip, "COMPOSITE_PRODUCT_NOT_ON_MAIN")
            chain.tip = at["commit"]
        yield chain


@contextlib.contextmanager
def plan_tree(root: Path, chain: Chain | None):
    """Where a request's lots are planned: `root` itself for the sandbox. For
    a remote one, a disposable tree with the route's own folders and the
    product's files at `chain.tip` (they never share a path: composite_source
    refuses a product with a folder of the route), under the product's
    configuration; what the planner writes in the route's folders comes back
    to `root`, and nothing else.

    CHG-1148: it is a Git checkout, because the planner reads history: one
    local commit on the route's HEAD, so the route's commits (the audits of a
    base, the request's own files) are read as always and HEAD holds the
    product. The registry of implemented lots is the destination's own one,
    empty while nothing of it was closed: what the sandbox implemented says
    nothing about the product."""
    if chain is None:
        yield root
        return
    root = Path(root)
    with product_tree(root, chain) as tree:
        before = _files(tree)
        yield tree
        after = _files(tree)
        for path in sorted(set(before) | set(after)):
            if before.get(path) == after.get(path) or "__pycache__" in path:
                continue
            if (path not in after or path.split("/", 1)[0] not in cs.RESERVED
                    or path == destinations.SANDBOX_REGISTRY):
                _deny("REMOTE_CHAIN_PLAN_WROTE_PRODUCT")
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tree / path, target)


@contextlib.contextmanager
def product_tree(root: Path, chain: Chain):
    """The tree of ``plan_tree``, under the product's configuration. Nothing
    comes back to `root` (CHG-1330: the check of a plan only reads it)."""
    root = Path(root)
    with tempfile.TemporaryDirectory(prefix="lf-remote-plan-") as tmp:
        tree = Path(tmp) / "tree"
        _text(root, "clone", "-q", "--shared", "--no-checkout", "--no-tags", str(root.resolve()), str(tree))
        for name in cs.RESERVED:
            if (root / name).is_dir():
                shutil.copytree(root / name, tree / name, symlinks=True,
                                ignore=shutil.ignore_patterns("__pycache__"))
        entries = cs.product_entries(chain.product, chain.tip)
        for path, body in cs._blobs(chain.product, entries).items():
            target = tree / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        registry = tree / destinations.SANDBOX_REGISTRY
        own = root / chain.item["registry_path"]
        registry.write_bytes(own.read_bytes() if own.is_file() and not own.is_symlink() else EMPTY_REGISTRY)
        _commit(tree, [*entries, destinations.SANDBOX_REGISTRY])
        # The analysis cites the repository whose code it read: the product,
        # not the folder this tree was cloned from.
        _text(tree, "remote", "set-url", "origin", cs.product_url(chain.item["repo"]))
        with cl.active(chain.item["project"]):
            yield tree


def _commit(tree: Path, paths: list[str]) -> None:
    """HEAD and origin/main (never pushed): the route's folders as its own HEAD
    has them, and `paths` of `tree`. CHG-1330: the analysis cites this commit,
    so it depends only on the route's commit, the product's and the registry:
    whoever repeats it gets the same SHA. What the route has not committed
    stays as a change of the working tree, as for a request of the sandbox."""
    _text(tree, "read-tree", "HEAD")
    listed = _text(tree, "ls-files", "-z").split("\0")[:-1]
    drop = [path for path in listed if path.split("/", 1)[0] not in cs.RESERVED]
    for names, args in ((drop, ("rm", "-q", "--cached")), (paths, ("add", "--force"))):
        if names:
            cs._git(tree, "--literal-pathspecs", *args, "--pathspec-from-file=-", "--pathspec-file-nul",
                    data="\0".join(names).encode("utf-8"))
    stamp = _text(tree, "show", "-s", "--format=%cI", "HEAD").strip()
    who = ("-c", "user.name=lf-route", "-c", "user.email=lf-route@invalid.local", "-c", "commit.gpgsign=false")
    tree_sha = _text(tree, "write-tree").strip()
    dates = {"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp}
    head = cs._git(tree, *who, "commit-tree", tree_sha, "-p", "HEAD", "-m", "plan tree " + stamp,
                   extra=dates).decode("utf-8").strip()
    _text(tree, "update-ref", "HEAD", head)
    _text(tree, "update-ref", "refs/remotes/origin/main", head)


def _files(tree: Path) -> dict[str, tuple[int, int]]:
    """{path: (mtime, size)} of every file (a planner's write changes it)."""
    return {file.relative_to(tree).as_posix(): (file.stat().st_mtime_ns, file.stat().st_size)
            for file in tree.rglob("*") if file.is_file() and not file.is_symlink()
            and file.relative_to(tree).parts[0] != ".git"}
