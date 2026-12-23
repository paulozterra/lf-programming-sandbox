#!/usr/bin/env python3
"""CHG-1103: the deployment package of a completed request (pedido).

One package per complete request, never per Train merge: a lone lot is not a
deployable feature. When a request is complete (T9's CHAIN_COMPLETE_VERIFIED,
read with request_finalize.terminal_outcome on the main checkout) and the main
CI is green on the current main SHA, this step writes
``deploy/packages/<req>-<sha12>.json`` (DEPLOY_HANDOFF_PACKAGE_V2, validated by
package_v2) and publishes it as a draft PR on ``lf/deploy-package/<req>-<sha12>``
with only that file, then comments the package name and its PACKAGE_GAP on the
request's issue.

Isolated: its own workflow (deploy-package.yml), never a step of the chain; a
failure here stops nothing else. Idempotent: a request yields one package. A
project without a ``deploy`` section, a request already packaged (file on main,
its branch, or the issue marker) or one of the baseline requests listed in
``generator.json`` does nothing.

Usage::

    python3 pilot/deploy/generate_package.py --dry-run --request req-1226 [--sha SHA] [--out FILE]
    python3 pilot/deploy/generate_package.py --publish        # workflow only
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import package_v2  # noqa: E402

REPO = os.environ.get("GITHUB_REPOSITORY", route_identity.ROUTE_REPO)
API = "https://api.github.com"
PACKAGES_DIR = "deploy/packages"
BRANCH_PREFIX = "lf/deploy-package/"
CONFIG = HERE / "generator.json"
MERGE = route_identity.MERGE_SUBJECT
CHG = re.compile(r"\bCHG-[0-9]{4,}\b")
SLUG = re.compile(r"req-[1-9][0-9]*\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
MIGRATION = re.compile(r"V([0-9]+(?:[._][0-9]+)*)__[A-Za-z0-9_]+\.sql\Z")
BOT = route_identity.ACTIONS_BOT
COMPLETE = "CHAIN_COMPLETE_VERIFIED"


class GenerateError(RuntimeError):
    """The package cannot be generated; nothing is published."""


def marker(slug: str) -> str:
    return f"<!-- LF_DEPLOY_PACKAGE:{slug} -->"


# -- git --------------------------------------------------------------------

def git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise GenerateError("GIT_FAILED:" + " ".join(args[:2]))
    return done.stdout


def file_at(root: Path, sha: str, path: str) -> bytes | None:
    done = subprocess.run(["git", "show", f"{sha}:{path}"], cwd=root, capture_output=True, timeout=120)
    return done.stdout if done.returncode == 0 else None


def is_ancestor(root: Path, older: str, newer: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], cwd=root,
                          capture_output=True, timeout=120).returncode == 0


def commit_date(root: Path, sha: str) -> str:
    stamp = git(root, "show", "-s", "--format=%cI", sha).strip()
    return datetime.fromisoformat(stamp).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def changed(root: Path, base: str, head: str, path: str, *, added_only: bool = False) -> list[str]:
    args = ["diff", "--name-only", "--no-renames"]
    if added_only:
        args.append("--diff-filter=A")
    out = git(root, *args, base, head, "--", path)
    return sorted(line for line in out.splitlines() if line)


# -- request facts ----------------------------------------------------------

def load_config() -> dict:
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    if data.get("schema_version") != "LF_DEPLOY_PACKAGE_GENERATOR_V1":
        raise GenerateError("GENERATOR_CONFIG_INVALID")
    return data


def requests_root(root: Path) -> str:
    """The project's requests folder (storage.requests_root), never a literal."""
    from pilot.config import project_config

    return project_config.storage(root=root)["requests_root"].rstrip("/")


def complete_requests(root: Path) -> list[tuple[str, dict]]:
    """(slug, outcome) of every CHAIN_COMPLETE_VERIFIED request, read like T9."""
    from pilot.orchestrator import request_finalize as rf

    view = rf.LocalView(root)
    found = []
    for folder in sorted((root / requests_root(root)).glob("req-*")):
        if not SLUG.fullmatch(folder.name):
            continue
        try:
            outcome = rf.terminal_outcome(view, folder.name)
        except (ValueError, OSError, TypeError, KeyError):
            continue  # one malformed request never blocks the others
        if outcome is not None and outcome["stage"] == COMPLETE:
            found.append((folder.name, outcome))
    return found


def lot_identity(root: Path, merged: dict[str, str]) -> list[dict]:
    """Lots in merge order with the PR and CHG read from the Train merge commit."""
    rows = []
    for lot, sha in merged.items():
        subject, _, body = git(root, "show", "-s", "--format=%s%n%b", sha).partition("\n")
        match = MERGE.fullmatch(subject.strip())
        chg = CHG.search(body)
        rows.append({"lot": lot, "merge_sha": sha,
                     "pr": int(match.group(1)) if match else None,
                     "chg": chg.group(0) if chg else None})
    order = {sha: i for i, sha in enumerate(git(root, "rev-list", "--reverse", "--topo-order",
                                                  *merged.values()).split())}
    rows.sort(key=lambda r: order.get(r["merge_sha"], -1))
    return rows


def request_base(root: Path, slug: str, head: str) -> str:
    """First parent of the main commit that brought the request (request.md)."""
    out = git(root, "log", "--first-parent", "--diff-filter=A", "--format=%H", head, "--",
              f"{requests_root(root)}/{slug}/request.md").split()
    if not out:
        raise GenerateError("REQUEST_BASE_NOT_FOUND")
    return git(root, "rev-parse", out[-1] + "^1").strip()


def previous_package(root: Path, project: str, head: str, slug: str) -> tuple[str, str] | None:
    """(name, commit_sha) of the newest earlier package of this project on head."""
    best = None
    listing = git(root, "ls-tree", "--name-only", head, PACKAGES_DIR + "/")
    for path in sorted(listing.split()):
        if not path.endswith(".json"):
            continue
        raw = file_at(root, head, path)
        try:
            data = json.loads(raw) if raw else None
            sha = data["identity"]["commit_sha"]
        except (ValueError, KeyError, TypeError):
            continue
        if (data.get("project") != project or data["identity"].get("request") == slug
                or not isinstance(sha, str) or not SHA40.fullmatch(sha)
                or not is_ancestor(root, sha, head)):
            continue
        if best is None or is_ancestor(root, best[1], sha):
            best = (Path(path).stem, sha)
    return best


def migration_key(name: str):
    match = MIGRATION.fullmatch(name)
    return tuple(int(p) for p in re.split(r"[._]", match.group(1))) if match else (sys.maxsize,)


# -- the package ------------------------------------------------------------

def profile_sha256(deploy: dict) -> str:
    return hashlib.sha256(json.dumps(deploy, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def build(root: Path, slug: str, outcome: dict, deploy: dict, head: str, *,
          ci_run: str | None, generated_at: str | None = None) -> dict:
    """The package of ``slug`` at main ``head``, from git and the profile only."""
    project = deploy["project_name"]
    lots = lot_identity(root, outcome["merged"])
    last = lots[-1] if lots else {"pr": None, "chg": None}
    previous = previous_package(root, project, head, slug)
    if previous is not None:
        compared = {"kind": "previous_package", "commit_sha": previous[1], "package": previous[0]}
    else:
        compared = {"kind": "request_base", "commit_sha": request_base(root, slug, head), "package": None}
    base = compared["commit_sha"]

    units, runtime, changed_units = [], {}, []
    for unit in deploy["units"]:
        dockerfile = unit["build"]["dockerfile"]
        if dockerfile is not None and file_at(root, head, dockerfile) is None:
            dockerfile = None  # declared but not on main yet: a gap, never invented
        is_changed = bool(changed(root, base, head, unit["path"]))
        if is_changed:
            changed_units.append(unit["name"])
        units.append({"name": unit["name"], "changed": is_changed, "platform": unit["platform"],
                      "build": {"context": unit["build"]["context"], "dockerfile": dockerfile}})
        runtime[unit["name"]] = {"port": unit["port"], "health_path": unit["health_path"],
                                 "env": copy.deepcopy(unit["env"])}

    database: dict = {"migrations": []}
    breaking: list[str] = []
    migrations = deploy.get("migrations")
    if migrations is not None:
        path = migrations["path"]
        database["path"] = path
        added = [p for p in changed(root, base, head, path, added_only=True) if MIGRATION.fullmatch(Path(p).name)]
        for order, file in enumerate(sorted(added, key=lambda p: migration_key(Path(p).name)), start=1):
            content = file_at(root, head, file) or b""
            database["migrations"].append({"file": Path(file).name, "order": order,
                                           "checksum": hashlib.sha256(content).hexdigest()})
        rewritten = sorted(set(changed(root, base, head, path)) - set(added))
        breaking += [f"Migración ya aplicada modificada: {Path(p).name}" for p in rewritten
                     if MIGRATION.fullmatch(Path(p).name)]

    level = "high" if breaking else "medium" if database["migrations"] else "low"
    target = ", ".join(changed_units) if changed_units else "ninguna unidad cambiada"
    rollback = f"Redesplegar la imagen anterior ({target})."
    if database["migrations"]:
        names = ", ".join(m["file"] for m in database["migrations"])
        rollback += (f" Las migraciones nuevas ({names}) no se revierten al redesplegar: "
                     "revisar su reversa antes de volver atrás.")
    else:
        rollback += " Este pedido no trae migraciones."

    package = {
        "schema_version": package_v2.SCHEMA_VERSION,
        "project": project,
        "environments": list(deploy["environments"]),
        "identity": {
            "repo": REPO,
            "commit_sha": head,
            "pr": last["pr"],
            "chg": last["chg"],
            "merged_at": commit_date(root, head),
            "package_sha256": None,
            "request": slug,
            "lots": [{"lot": r["lot"], "pr": r["pr"], "chg": r["chg"]} for r in lots],
            "generated_at": generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "profile_sha256": profile_sha256(deploy),
            "compared_to": compared,
        },
        "units": units,
        "runtime": runtime,
        "database": database,
        "app_resources": {"changed": False},
        "quality": {"ci_status": "success", "ci_run": ci_run,
                    "integration_tests": "passed" if ci_run else None},
        "external_config": [],
        "risk": {"level": level, "breaking_changes": breaking, "rollback": rollback,
                 "maintenance_window": False},
    }
    return package_v2.seal(package)


def package_name(slug: str, head: str) -> str:
    return f"{slug}-{head[:12]}"


def render(package: dict) -> bytes:
    return (json.dumps(package, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


# -- GitHub (publish only) --------------------------------------------------

class GitHub:
    """Minimal REST client; counts every call for the API_CALLS line."""

    def __init__(self, token: str):
        self.token = token
        self.calls = 0

    def call(self, method: str, path: str, payload: dict | None = None):
        self.calls += 1
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(API + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "lf-deploy-package"})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            raise GenerateError(f"GITHUB_HTTP_{exc.code}:{method}") from exc
        return json.loads(body) if body else None


def main_ci(api: GitHub, head: str) -> tuple[str, str | None]:
    """('success', url) when the newest main CI on head passed; else ('wait', None)."""
    runs = api.call("GET", f"/repos/{REPO}/actions/workflows/ci.yml/runs"
                    f"?branch=main&event=push&head_sha={head}&per_page=5")
    rows = (runs or {}).get("workflow_runs") or []
    if not rows:
        return "wait", None
    newest = max(rows, key=lambda r: (r.get("run_attempt") or 0, r.get("created_at") or ""))
    if newest.get("status") == "completed" and newest.get("conclusion") == "success":
        return "success", f"https://github.com/{REPO}/actions/runs/{newest['id']}"
    return "wait", None


def already_packaged(root: Path, slug: str, head: str, api: GitHub | None) -> str | None:
    """Why ``slug`` must not get another package, or None."""
    listing = git(root, "ls-tree", "--name-only", head, PACKAGES_DIR + "/")
    if any(Path(p).name.startswith(slug + "-") for p in listing.split()):
        return "PACKAGE_ON_MAIN"
    remote = subprocess.run(["git", "ls-remote", "--heads", "origin", f"{BRANCH_PREFIX}{slug}-*"],
                            cwd=root, capture_output=True, text=True, timeout=120)
    if remote.returncode == 0 and remote.stdout.strip():
        return "PACKAGE_BRANCH_EXISTS"
    if api is not None:
        number = int(slug[4:])
        for page in range(1, 11):
            rows = api.call("GET", f"/repos/{REPO}/issues/{number}/comments?per_page=100&page={page}") or []
            if any(marker(slug) in (c.get("body") or "") and (c.get("user") or {}).get("login") == BOT
                   for c in rows):
                return "PACKAGE_COMMENTED"
            if len(rows) < 100:
                break
    return None


def gap_lines(report: dict) -> list[str]:
    lines = []
    for gap in report["gaps"]:
        where = ", ".join(f"{k}={v}" for k, v in gap.items() if k not in ("code", "field"))
        lines.append(f"- `{gap['code']}`" + (f" ({where})" if where else ""))
    return lines or ["- ninguno"]


def publish(root: Path, api: GitHub, slug: str, package: dict, report: dict) -> dict:
    head = package["identity"]["commit_sha"]
    name = package_name(slug, head)
    branch = BRANCH_PREFIX + name
    path = f"{PACKAGES_DIR}/{name}.json"
    with tempfile.TemporaryDirectory(prefix="lf-deploy-package-") as tmp:
        work = Path(tmp) / "wt"
        git(root, "worktree", "add", "--detach", str(work), head)
        try:
            target = work / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(render(package))
            git(work, "checkout", "-b", branch)
            git(work, "add", "--", path)
            staged = git(work, "diff", "--cached", "--name-only").split()
            if staged != [path]:
                raise GenerateError("PACKAGE_CHANGED_PATHS_INVALID")
            git(work, "commit", "-m", f"[DEPLOY] paquete de despliegue {name}")
            current = git(work, "ls-remote", "origin", "refs/heads/main").split()[0]
            if current != head:
                raise GenerateError("MAIN_MOVED_BEFORE_DRAFT")
            git(work, "push", "--set-upstream", "origin", branch)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(work)], cwd=root,
                           capture_output=True, timeout=120)
    gaps = gap_lines(report)
    body = "\n".join([
        f"Paquete de despliegue `{name}` (DEPLOY_HANDOFF_PACKAGE_V2) del pedido {slug} completo, "
        f"sobre main `{head}` con su CI en verde ({package['quality']['ci_run']}).",
        "",
        f"Solo `{path}`. Lo consume la plantilla de Despliegue: `APP_REPO` = este repo, paquete = `{name}`. "
        "El sandbox es solo local (environments: " + ", ".join(package.get("environments", [])) + ").",
        "",
        "Huecos (PACKAGE_GAP):", *gaps, "",
        "Generado por CHG-1103 (deploy-package.yml). Política C lo integra si regenera el mismo paquete "
        "en ese commit (CHG-1110); si no, dice el código en el pedido. El owner puede etiquetar a mano; "
        "el Train fusiona.",
    ])
    pr = api.call("POST", f"/repos/{REPO}/pulls", {
        "title": f"[DRAFT][DEPLOY] paquete de despliegue {name}", "head": branch, "base": "main",
        "body": body, "draft": True})
    # Bot pushes start no workflow: run the CI of the branch explicitly.
    api.call("POST", f"/repos/{REPO}/actions/workflows/ci.yml/dispatches", {"ref": branch})
    comment = "\n".join([
        marker(slug),
        f"Paquete de despliegue: `{name}` ({pr.get('html_url')}).",
        f"Archivo `{path}` sobre main `{head[:12]}`; package_sha256 `{package['identity']['package_sha256']}`.",
        "", "Huecos (PACKAGE_GAP):", *gaps,
    ])
    api.call("POST", f"/repos/{REPO}/issues/{int(slug[4:])}/comments", {"body": comment})
    return {"name": name, "branch": branch, "pr": pr.get("html_url")}


# -- entry points -------------------------------------------------------------

def deploy_section(root: Path) -> dict | None:
    from pilot.config import project_config

    return project_config.load(project_config.active_project(root=root), root=root).get("deploy")


def dry_run(root: Path, slug: str, head: str, out: Path | None, ci_run: str | None) -> int:
    deploy = deploy_section(root)
    if deploy is None:
        print("DEPLOY_PACKAGE_SKIPPED:PROFILE_WITHOUT_DEPLOY")
        return 0
    outcome = dict(complete_requests(root)).get(slug)
    if outcome is None:
        print(f"DEPLOY_PACKAGE_SKIPPED:REQUEST_NOT_COMPLETE:{slug}")
        return 1
    package = build(root, slug, outcome, deploy, head, ci_run=ci_run)
    report = package_v2.validate(package, deploy)
    text = render(package)
    if out is not None:
        out.write_bytes(text)
    else:
        sys.stdout.write(text.decode("utf-8"))
    print("\n".join(package_v2.format_report(package_name(slug, head), report)), file=sys.stderr)
    print("API_CALLS:DEPLOY_PACKAGE:0", file=sys.stderr)
    return 0 if report["valid"] else 1


def run_publish(root: Path, only: str | None) -> int:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise GenerateError("GH_TOKEN_MISSING")
    deploy = deploy_section(root)
    if deploy is None:
        print("DEPLOY_PACKAGE_SKIPPED:PROFILE_WITHOUT_DEPLOY")
        print("API_CALLS:DEPLOY_PACKAGE:0", file=sys.stderr)
        return 0
    baseline = set(load_config()["baseline_requests"])
    head = git(root, "rev-parse", "HEAD").strip()
    api = GitHub(token)
    status = 0
    ci = None
    try:
        for slug, outcome in complete_requests(root):
            if (only and slug != only) or slug in baseline:
                continue
            reason = already_packaged(root, slug, head, api)
            if reason:
                print(f"DEPLOY_PACKAGE_SKIPPED:{reason}:{slug}")
                continue
            if ci is None:
                ci = main_ci(api, head)
            if ci[0] != "success":
                print(f"DEPLOY_PACKAGE_WAIT_MAIN_CI:{slug}:{head[:12]}")
                continue
            package = build(root, slug, outcome, deploy, head, ci_run=ci[1])
            report = package_v2.validate(package, deploy)
            if not report["valid"]:
                print(f"DEPLOY_PACKAGE_INVALID:{slug}:" + ",".join(report["errors"]))
                status = 1
                continue
            done = publish(root, api, slug, package, report)
            print(f"DEPLOY_PACKAGE_DRAFT:{slug}:{done['name']}:{done['pr']}")
    finally:
        print(f"API_CALLS:DEPLOY_PACKAGE:{api.calls}", file=sys.stderr)
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="build one package, write nothing remote")
    mode.add_argument("--publish", action="store_true", help="workflow: package every new complete request")
    parser.add_argument("--request", help="req-N (required with --dry-run; filter with --publish)")
    parser.add_argument("--sha", help="main commit to package (dry run; default HEAD)")
    parser.add_argument("--ci-run", help="CI run URL to cite (dry run)")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if args.request is not None and not SLUG.fullmatch(args.request):
        parser.error("--request must be req-N")
    root = args.root.resolve()
    try:
        if args.dry_run:
            if args.request is None:
                parser.error("--dry-run needs --request")
            head = git(root, "rev-parse", args.sha or "HEAD").strip()
            return dry_run(root, args.request, head, args.out, args.ci_run)
        return run_publish(root, args.request)
    except GenerateError as exc:
        print(f"DEPLOY_PACKAGE_ERROR:{exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
