#!/usr/bin/env python3
"""CHG-1142 (E3 B3): the Worker's workspace of a lot whose product lives in
another repository.

A lot of the sandbox is not touched: its registration has no ``composite`` key
and every command here answers ``remote=false`` without reading the network.

A remote lot's registration says which commits its workspace is made of:

    "composite": {"destination", "product_repo", "product_sha", "route_sha"}

and its ``base_head_sha`` is the SHA of the composed commit (composite_source:
same content, same SHA). ``prepare`` trusts none of it: the request's own
destination must be that one and be enabled, the repository must be the
destination's, ``product_sha`` must be on the product's main, ``route_sha`` on
this checkout's history, and the composition must give the registered SHA.

    python3 pilot/orchestrator/composite_lot.py prepare --control DIR --task T \
        --output DIR --github-output FILE [--github-env FILE]
    python3 pilot/orchestrator/composite_lot.py cache --control DIR --task T --source DIR
    exit 0; 2 BLOCKED:<code>
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import contextlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from pilot.config import destinations, project_config
from pilot.orchestrator import composite_source as cs

KEYS = frozenset({"destination", "product_repo", "product_sha", "route_sha"})
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
REMOTE_TASK = re.compile(r"req([1-9][0-9]{0,8})[a-z]+[0-9]+\Z")


class CompositeLotBlocked(ValueError):
    """The message is the code."""


def _deny(code: str) -> None:
    raise CompositeLotBlocked(code)


def check_record(value: object) -> dict:
    """The shape of a registration's ``composite`` key."""
    if (type(value) is not dict or set(value) != KEYS or not all(isinstance(v, str) for v in value.values())
            or destinations.DESTINATION_ID.fullmatch(value["destination"]) is None
            or value["destination"] == destinations.SANDBOX
            or destinations.REPO.fullmatch(value["product_repo"]) is None
            or any(cs.SHA.match(value[key]) is None for key in ("product_sha", "route_sha"))):
        _deny("COMPOSITE_RECORD_INVALID")
    return value


def _registration(control: Path, task: str) -> dict:
    if not isinstance(task, str) or TASK.fullmatch(task) is None:
        _deny("COMPOSITE_TASK_INVALID")
    path = project_config.storage_path("registrations_root", task + ".json", root=control)
    if path.is_symlink() or not path.is_file():
        _deny("COMPOSITE_TASK_UNREGISTERED")
    try:
        value = json.loads(path.read_text("utf-8"))
    except (UnicodeError, ValueError):
        value = None
    if not isinstance(value, dict) or not isinstance(value.get("task_spec"), dict):
        _deny("COMPOSITE_TASK_UNREGISTERED")
    return value


def resolve(control: Path, task: str) -> dict | None:
    """The remote lot's record with its project and request; None for a lot
    of the sandbox. The request decides, never the registration alone."""
    registration = _registration(control, task)
    found = REMOTE_TASK.match(task)
    request = "req-" + found.group(1) if found else None
    try:
        name = (destinations.request_destination(request, root=control) if request
                else destinations.SANDBOX)
        if name == destinations.SANDBOX:
            if "composite" in registration:
                _deny("COMPOSITE_DESTINATION_MISMATCH")
            return None
        item = destinations.load(root=control)[name]
    except destinations.DestinationError as exc:
        _deny(str(exc))
    if "composite" not in registration:
        _deny("COMPOSITE_RECORD_MISSING")
    record = check_record(registration["composite"])
    if (record["destination"] != name or item["mode"] != "remote" or not item["enabled"]
            or record["product_repo"] != item["repo"]):
        _deny("COMPOSITE_DESTINATION_MISMATCH")
    return {**record, "project": item["project"], "request": request, "task": task,
            "base": registration["task_spec"].get("base_head_sha")}


def fetch_main(repo: str, dest: Path) -> Path:
    """The product's main with history, in a bare repository (no token)."""
    if cs.REPO.match(repo) is None:
        _deny("COMPOSITE_RECORD_INVALID")
    dest.mkdir(parents=True)
    cs._git(dest, "init", "-q", "--bare", "--object-format=sha1", "--template=")
    cs._git(dest, "fetch", "-q", "--no-tags", cs.product_url(repo), "+refs/heads/main:refs/heads/main")
    return dest


def fetch_on_main(repo: str, sha: str, dest: Path) -> Path:
    """fetch_main, and `sha` must be on it."""
    if cs.SHA.match(sha) is None:
        _deny("COMPOSITE_RECORD_INVALID")
    fetch_main(repo, dest)
    on_main(dest, sha, "refs/heads/main", "COMPOSITE_PRODUCT_NOT_ON_MAIN")
    return dest


def remote_destination(control: Path, request: str) -> tuple[str, dict] | None:
    """CHG-1145: (name, item) of a request whose product lives in another
    repository, enabled; None for one of the sandbox (no network)."""
    if not isinstance(request, str) or cs.REQUEST.match(request) is None:
        return None
    try:
        name = destinations.request_destination(request, root=control)
        if name == destinations.SANDBOX:
            return None
        item = destinations.load(root=control)[name]
    except destinations.DestinationError as exc:
        _deny(str(exc))
    if item["mode"] != "remote" or not item["enabled"]:
        _deny("COMPOSITE_DESTINATION_MISMATCH")
    return name, item


def begin(control: Path, request: str, task: str, workdir: Path, *, fetch=None) -> dict | None:
    """CHG-1145: what CP3.4 reads to register a remote lot: the product's main
    as it is now, composed with the route's HEAD (the lot has no context yet).
    None for a lot of the sandbox."""
    found = remote_destination(control, request)
    if found is None:
        return None
    name, item = found
    product = (fetch or fetch_main)(item["repo"], workdir / "begin.git")
    product_sha = cs._git(product, "rev-parse", "--verify", "refs/heads/main^{commit}").decode("ascii").strip()
    source = workdir / "begin"
    receipt = cs.compose(product, product_sha, source, project=item["project"], request=request,
                         task=task, route=control)
    return {"project": item["project"], "product": product, "source": source,
            "base": receipt["composite_sha"],
            "record": check_record({"destination": name, "product_repo": item["repo"],
                                    "product_sha": product_sha, "route_sha": receipt["route_sha"]})}


@contextlib.contextmanager
def active(project: str | None):
    """The product's configuration while its lot is prepared; None: nothing
    changes. project_config accepts it only for an enabled destination."""
    if project is None:
        yield
        return
    name = project_config.ACTIVE_PROJECT_ENV
    before = os.environ.get(name)
    os.environ[name] = project
    try:
        yield
    finally:
        if before is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = before


def on_main(repo: Path, sha: str, tip: str, code: str) -> None:
    try:
        cs._git(repo, "merge-base", "--is-ancestor", sha, tip)
    except cs.CompositeError:
        _deny(code)


def seal(control: Path, task: str, *, destination: str, product: Path, product_sha: str,
         route_sha: str, output: Path) -> tuple[dict, str]:
    """(``composite`` record, base_head_sha) of a remote lot whose context is
    already committed at `route_sha`; leaves the composed workspace in
    `output` (its source_snapshot_sha256 is taken there)."""
    item = destinations.load(root=control).get(destination)
    if item is None or item["mode"] != "remote":
        _deny("COMPOSITE_DESTINATION_MISMATCH")
    receipt = cs.compose(product, product_sha, output, project=item["project"],
                         request="req-" + REMOTE_TASK.match(task).group(1), task=task,
                         route=control, route_sha=route_sha)
    return check_record({"destination": destination, "product_repo": item["repo"],
                         "product_sha": product_sha, "route_sha": route_sha}), receipt["composite_sha"]


def prepare(control: Path, task: str, output: Path, *, fetch=None) -> dict | None:
    """Compose the registered workspace of a remote lot in `output`."""
    lot = resolve(control, task)
    if lot is None:
        return None
    on_main(control, lot["route_sha"], "HEAD", "COMPOSITE_ROUTE_NOT_ON_MAIN")
    with tempfile.TemporaryDirectory(prefix="lf-composite-lot-") as tmp:
        product = (fetch or fetch_on_main)(lot["product_repo"], lot["product_sha"], Path(tmp) / "product.git")
        receipt = cs.compose(product, lot["product_sha"], output, project=lot["project"],
                             request=lot["request"], task=task, route=control, route_sha=lot["route_sha"])
    if receipt["composite_sha"] != lot["base"]:
        import shutil
        shutil.rmtree(output, ignore_errors=True)
        _deny("COMPOSITE_BASE_DRIFT")
    return {**lot, "composite_sha": receipt["composite_sha"]}


def cache(control: Path, task: str, source: Path) -> list[dict]:
    """CHG-1120's preparation, for the Worker: the profile's goals fill the
    account's Maven cache from a copy, before any charged attempt."""
    lot = resolve(control, task)
    if lot is None:
        return []
    from pilot.orchestrator import maven_cache_prepare as mc
    from pilot.orchestrator.publish_exam import visible_env
    area = re.sub(r"[0-9]+", "", task.removeprefix("req")).upper()
    goals = mc.lot_prepare_commands(area if area in project_config.AREAS else "BACKEND", lot["project"])
    with tempfile.TemporaryDirectory(prefix="lf-composite-cache-") as runtime:
        # As the examiner does (publish_exam.prepare_lot_cache): the visible
        # commands' environment, plus the same disposable database for Flyway.
        # The Worker and the precheck reset that database before the lot runs.
        env = visible_env(Path(runtime))
        if env.get("DB_URL"):
            env.update(FLYWAY_URL=env["DB_URL"], FLYWAY_USER=env.get("DB_USERNAME", ""),
                       FLYWAY_PASSWORD=env.get("DB_PASSWORD", ""))
        try:
            return mc.prepare(source, goals, env)
        except mc.CachePrepareError as exc:
            for row in exc.args[1]:         # why a goal failed; the lot has no secret here
                print(json.dumps(row, sort_keys=True), file=sys.stderr)
            _deny(str(exc.args[0]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="composite_lot.py")
    parser.add_argument("phase", choices=("prepare", "cache"))
    parser.add_argument("--control", type=Path, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--github-env", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.phase == "cache":
            if args.source is None:
                _deny("COMPOSITE_ARGUMENTS_INVALID")
            for row in cache(args.control, args.task, args.source):
                print(json.dumps(row, sort_keys=True))
            return 0
        if args.output is None or args.github_output is None:
            _deny("COMPOSITE_ARGUMENTS_INVALID")
        lot = prepare(args.control, args.task, args.output)
    except (CompositeLotBlocked, cs.CompositeError) as exc:
        print("BLOCKED:" + str(exc), file=sys.stderr)
        return 2
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write("remote=%s\n" % ("true" if lot else "false"))
    if lot:
        if args.github_env is not None:
            # Accepted only because the destination is enabled (project_config).
            with args.github_env.open("a", encoding="utf-8") as handle:
                handle.write(f"{project_config.ACTIVE_PROJECT_ENV}={lot['project']}\n")
        print(json.dumps(lot, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
