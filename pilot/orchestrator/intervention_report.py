#!/usr/bin/env python3
"""T0 — Intervention report for one request (pedido).

Deterministic, evidence-only. It reads git history (and optionally GitHub
label events) and classifies every change that belongs to a request:

  AUTOMATIC          produced by the Actions bot (route machinery)
  ALLOWED_HUMAN      the request text itself (pilot/runs/<p>/request.md)
  EXAMINER_EXPECTED  independent examiner material (encrypted exams, their
                     metadata, visible checks) committed by the examiner
  INTERVENTION       anything else committed by a person or a chat agent
                     (Paulo/GPT share the same GitHub identity; Claude has its own)

It never trusts what an agent declares: only who committed which path.
Output: JSON (--out) and Markdown (--markdown) with
``INTERVENCION_MANUAL: SI|NO|UNKNOWN`` and the terminal evidence projection.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from urllib.parse import urlencode
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
BOT_EMAIL = f"41898282+{route_identity.ACTIONS_BOT}@users.noreply.github.com"
CLAUDE_EMAIL = "noreply@anthropic.com"
# CHG-1028: the git identity of the "Programador LF" routine, distinct from the
# examiner's (CLAUDE). Its GitHub account is provisionally the owner's (owner
# decision 17/12); the git author is what tells them apart here.
PROGRAMMER_CLAUDE_EMAIL = "programador-claude@lf-sandbox.invalid"
PROGRAMMER_CLAUDE_NAME = "LF Programador Claude"

# Specific findings first; the first matching rule wins.
FINDINGS = [
    ("pilot/runs/{p}/planning_fixture.json", "MANUAL_LOT_DIVISION",
     "División en lotes / áreas / rutas escrita a mano (fixture simulado)"),
    ("pilot/runs/{p}/owner_area_decision.json", "MANUAL_AREA_DECISION",
     "Decisión manual de área (owner)"),
    ("pilot/runs/{p}/templates/*", "MANUAL_TASK_TEMPLATE",
     "Plantilla de tarea escrita a mano"),
    ("pilot/orchestrator/chain_plans/{p}.json", "MANUAL_CHAIN_PLAN",
     "Plan de cadena escrito a mano"),
    ("pilot/worker_v08/native_tasks/*", "MANUAL_REGISTRATION",
     "Registro de tarea ejecutado a mano (no por la ruta)"),
    (".lf/worker-context/*", "MANUAL_REGISTRATION",
     "Contexto de tarea registrado a mano"),
    ("pilot/runs/{p}/proposal_requests/*", "MANUAL_REGISTRATION",
     "Paquete de tarea exportado a mano"),
    ("pilot/runs/{p}/analysis.json", "MANUAL_COMMIT_OF_GENERATED",
     "Salida de Análisis/planificación comiteada a mano (no por la ruta)"),
    ("pilot/runs/{p}/state.json", "MANUAL_COMMIT_OF_GENERATED",
     "Estado del pedido comiteado a mano"),
    ("pilot/runs/{p}/lots.json", "MANUAL_COMMIT_OF_GENERATED",
     "Lotes comiteados a mano"),
    ("*_SPEC.md", "MANUAL_CONTRACT", "Contrato/especificación escrita a mano"),
    ("contracts/*.openapi.yaml", "MANUAL_CONTRACT",
     "OpenAPI escrito a mano fuera de la ruta gobernada"),
    ("*/src/test/*", "MANUAL_TEST_EDIT", "Test existente modificado a mano"),
    ("*pom.xml", "MANUAL_BASE_PREP", "Dependencias/build preparados a mano"),
    ("*package.json", "MANUAL_BASE_PREP", "Dependencias/build preparados a mano"),
    ("*application.properties", "MANUAL_BASE_PREP", "Configuración preparada a mano"),
    ("*.env.example", "MANUAL_BASE_PREP", "Configuración de ejemplo preparada a mano"),
    ("db/README.md", "MANUAL_BASE_PREP", "Estructura base preparada a mano"),
    ("*/src/main/*", "MANUAL_CODE", "Código de la aplicación escrito a mano"),
    ("frontend/src/*", "MANUAL_CODE", "Código de la aplicación escrito a mano"),
    ("db/migration/*", "MANUAL_CODE", "Migración escrita a mano"),
]
EXAMINER = ["pilot/holdouts/*", "pilot/runs/{p}/claude_meta/*", "*/visible-tests/*"]
IGNORED = ["standards/CAMBIOS.md", "standards/changes/*", "pilot/runs/*/INTERVENTION_REPORT.*",
           "pilot/runs/*/H_REPORT.md", "pilot/runs/*/evidence/*"]
# Route tooling built while running a request: reported apart, not counted
# as an intervention in the request itself (it is development of the route).
TOOLING = [".github/workflows/*", "pilot/orchestrator/*.py", "pilot/worker_v08/*.py",
           "pilot/*.py", "standards/tools/*"]


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True,
                          capture_output=True, text=True).stdout


def actor(email: str, name: str) -> str:
    if email == BOT_EMAIL or name == route_identity.ACTIONS_BOT or name == route_identity.TRAIN_BOT:
        return "BOT"
    if email == CLAUDE_EMAIL:
        return "CLAUDE"
    if email == PROGRAMMER_CLAUDE_EMAIL:
        return "PROGRAMADOR_CLAUDE"
    return "PAULO_O_GPT"


def tasks_of(p: str, rev: str) -> list[str]:
    names = set()
    base = f"pilot/runs/{p}/"
    for path in git("ls-tree", "-r", "--name-only", rev, base).split():
        m = re.match(re.escape(base) + r"(?:claude_meta|templates|proposal_requests)/([a-z0-9_-]+)\.", path)
        if m:
            names.add(m.group(1))
    try:
        plan = json.loads(git("show", f"{rev}:pilot/orchestrator/chain_plans/{p}.json"))
        for lot in plan.get("lots", plan.get("tasks", [])):
            if isinstance(lot, dict) and isinstance(lot.get("task_name"), str):
                names.add(lot["task_name"])
    except subprocess.CalledProcessError:
        pass
    return sorted(n for n in names if SLUG.fullmatch(n))


def write_paths(p: str, tasks: list[str], rev: str) -> list[str]:
    out = set()
    try:
        for lot in json.loads(git("show", f"{rev}:pilot/runs/{p}/lots.json")).get("lots", []):
            out.update(x for x in lot.get("write_paths", []) if isinstance(x, str) and "*" not in x)
    except (subprocess.CalledProcessError, ValueError):
        pass
    for t in tasks:
        try:
            spec = json.loads(git("show", f"{rev}:pilot/worker_v08/native_tasks/{t}.json"))["task_spec"]
            out.update(x for x in spec.get("write_path_patterns", []) if isinstance(x, str) and "*" not in x)
        except (subprocess.CalledProcessError, ValueError, KeyError):
            pass
    return sorted(out)


def scope_paths(p: str, tasks: list[str], rev: str = "HEAD") -> list[str]:
    # Shared implementation ledger is generated by CP3.6, not by an owner.
    # Include its commits so the audit records the bot's work as AUTOMATIC,
    # rather than silently omitting the automatic registry publication.
    paths = [f"pilot/runs/{p}/", f"pilot/orchestrator/chain_plans/{p}.json",
             "pilot/registry/implemented.json"] + write_paths(p, tasks, rev)
    for t in tasks:
        paths += [f"pilot/worker_v08/native_tasks/{t}.json", f"pilot/holdouts/{t}.oracle.json.age",
                  f".lf/worker-context/{t}/", f"pilot/holdouts/{t}.reference.json.age",
                  f"pilot/native_proposals/{t}.json", f"pilot/worker_v08/route_migrations/{t}.json",
                  *(f"pilot/worker_v08/{kind}/{t}.json" for kind in
                    ("examiner_defects", "intake_defects", "route_tool_defects")),
                  *(f"pilot/worker_v08/{kind}/{t}/" for kind in
                    ("examiner_defects", "intake_defects", "route_tool_defects"))]
    return paths


def classify(path: str, who: str, p: str) -> tuple[str, str, str]:
    pat = lambda x: x.replace("{p}", p)
    if any(fnmatch.fnmatch(path, pat(x)) for x in IGNORED):
        return "IGNORED", "", ""
    if path == f"pilot/runs/{p}/request.md":
        return "ALLOWED_HUMAN", "REQUEST", "Texto del pedido"
    if path == f"pilot/runs/{p}/request_meta.json" and who == "BOT":
        return "AUTOMATIC", "REQUEST_PROVENANCE", "Procedencia del issue registrada por el bot"
    if any(fnmatch.fnmatch(path, pat(x)) for x in EXAMINER) and who in ("CLAUDE", "BOT"):
        return "EXAMINER_EXPECTED", "EXAMINER", "Material del examinador independiente"
    if who == "BOT":
        return "AUTOMATIC", "ROUTE", "Producido por la ruta"
    if re.fullmatch(r"pilot/native_proposals/[a-z][a-z0-9_-]{0,31}[.]json", path):
        return "CONSTRUCTOR_EXPECTED", "PROPOSAL", "Propuesta nativa prevista; no acredita aprobación"
    if any(fnmatch.fnmatch(path, x) for x in TOOLING):
        return "TOOLING", "ROUTE_TOOLING_CHANGE", "Cambio de herramientas de la ruta (no cuenta para el pedido)"
    for rule, code, desc in FINDINGS:
        if fnmatch.fnmatch(path, pat(rule)):
            return "INTERVENTION", code, desc
    return "INTERVENTION", "MANUAL_OTHER", "Otro cambio manual dentro del pedido"


def collect(p: str, rev: str, extra_tasks=(), *, freeze=None) -> dict:
    tasks = sorted(set(tasks_of(p, rev)) | set(extra_tasks))
    freeze = freeze or {}
    policy_paths = ("pilot/orchestrator/request_lifecycle_control.json",
                    "pilot/orchestrator/lot_recovery.json",
                    "pilot/worker_v08/native_format_activation.json")
    ledger = "pilot/registry/implemented.json"
    functional = set(write_paths(p, tasks, rev))
    functional.update(path for row in freeze.get("historical_tasks", [])
                      for path in row.get("write_paths", []) if "*" not in path)
    own_inputs = set(freeze.get("owned_inputs", []))
    own_roots = (set(scope_paths(p, tasks, rev)) - functional - {ledger}) | own_inputs
    own_roots.add(f"pilot/orchestrator/evidence_inputs/{p}/")
    roots = sorted(own_roots | functional | set(policy_paths) | {ledger})
    def owns(path):
        return any(path == root or (root.endswith("/") and path.startswith(root))
                   for root in own_roots)
    foreign_namespaces = ("pilot/runs/", "pilot/orchestrator/native_inputs/",
                          "pilot/orchestrator/evidence_inputs/", "pilot/orchestrator/chain_plans/",
                          "pilot/worker_v08/native_tasks/", "pilot/native_proposals/",
                          ".lf/worker-context/", "pilot/holdouts/",
                          "pilot/worker_v08/route_migrations/", "pilot/worker_v08/examiner_defects/",
                          "pilot/worker_v08/intake_defects/", "pilot/worker_v08/route_tool_defects/")
    # Time-bound the request: only from the commit that introduced its request.md.
    first = git("log", rev, "--diff-filter=A", "--format=%H", "--", f"pilot/runs/{p}/request.md").split()
    if not first:
        raise SystemExit("REQUEST_NOT_FOUND")
    window = f"{first[-1]}^..{rev}"
    log = git("log", window, "--no-merges", "--format=%x1e%H%x1f%an%x1f%ae%x1f%s", "--name-only",
              "--", *roots)
    commits = []
    for chunk in log.split("\x1e"):
        if not chunk.strip():
            continue
        head, _, files = chunk.partition("\n")
        sha, name, email, subject = head.split("\x1f", 3)
        commits.append((sha, name, email, subject))
    rows = []
    scoped_commits = []
    missing = []
    requester = None
    try:
        meta = json.loads(git("show", f"{rev}:pilot/runs/{p}/request_meta.json"))
        if (p == f"req-{meta['issue']}" and
                isinstance(meta["author"], str) and meta["author"]):
            requester = meta["author"]
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        pass
    for sha, name, email, subject in commits:
        who = actor(email, name)
        files = git("show", "--no-renames", "--name-only", "--format=", sha).split()
        deltas = set()
        for path in set(files) & (set(policy_paths) | {ledger}):
            try:
                parent = git("rev-parse", "--verify", sha + "^").strip()
                before, after = ((_ledger_entries(p, parent), _ledger_entries(p, sha))
                                 if path == ledger else
                                 (_scoped_policy(p, tasks, parent, path),
                                  _scoped_policy(p, tasks, sha, path)))
                if before != after:
                    deltas.add(path)
            except _READ_ERRORS:
                missing.append("SCOPED_DELTA_UNRESOLVED:" + sha + ":" + path)
        explicit = any(owns(path) for path in files) or bool(deltas)
        foreign = any(path.startswith(foreign_namespaces) and not owns(path)
                      for path in files)
        shared = set(files) & functional
        if explicit:
            scoped_commits.append(sha)
        # A matching product path is an observation, not causal ownership.
        # Preserve scoped deltas and explicit paths in mixed commits; do not
        # assign unrelated policy rows or shared changes to this exercise.
        for path in files:
            if path in policy_paths or path == ledger:
                if path not in deltas:
                    continue
            elif not owns(path):
                if path.startswith(foreign_namespaces):
                    continue
                if not explicit or foreign or (deltas and not any(owns(x) for x in files)):
                    if path in shared:
                        rows.append({"commit": sha, "actor": who,
                                     "actor_kind": "GIT_AUTHOR_METADATA", "human_verified": False,
                                     "source_ref": "commits/" + sha, "path": path,
                                     "subject": subject[:120], "verdict": "OBSERVED_SHARED",
                                     "code": "SHARED_FUNCTIONAL_CHANGE_UNATTRIBUTED",
                                     "description": "Coincidencia de write_path sin vínculo causal"})
                        missing.append("SHARED_FUNCTIONAL_ATTRIBUTION_UNRESOLVED:" + sha)
                    continue
            if foreign and not (owns(path) or path in deltas):
                missing.append("MIXED_REQUEST_COMMIT:" + sha)
                continue
            verdict, code, desc = classify(path, who, p)
            if verdict == "IGNORED":
                continue
            row = {"commit": sha, "actor": who, "actor_kind": "GIT_AUTHOR_METADATA",
                   "author_name": name, "human_verified": False, "source_ref": "commits/" + sha,
                   "subject": subject[:120], "path": path,
                   "verdict": verdict, "code": code, "description": desc}
            if path == f"pilot/runs/{p}/request.md" and who == "BOT" and requester:
                row["requester"] = requester
            rows.append(row)
    # A governed PR can have a final CHG-only commit after its scoped
    # change. Recover the first-parent merge that actually introduced each
    # scoped commit, rather than requiring that commit to be the PR head.
    pr_heads = set()
    if freeze.get("intake_merge_sha"):
        for sha in scoped_commits:
            try:
                merges = git("log", "--first-parent", "--merges", "--ancestry-path",
                             "--reverse", "--format=%H", sha + ".." + rev).splitlines()
                if not merges:
                    continue
                merged = merges[0]
                parents = git("show", "-s", "--format=%P", merged).split()
                if len(parents) != 2 or not re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN,
                    git("show", "-s", "--format=%s", merged).strip()):
                    continue
                in_head = subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor",
                                          sha, parents[1]], capture_output=True, timeout=20)
                in_base = subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor",
                                          sha, parents[0]], capture_output=True, timeout=20)
                if in_head.returncode == 0 and in_base.returncode == 1:
                    pr_heads.add(parents[1])
            except _READ_ERRORS:
                missing.append("SCOPED_PR_ANCESTRY_UNRESOLVED:" + sha)
    return {"tasks": tasks, "scope_roots": roots, "rows": rows,
            "commits": sorted(set(scoped_commits)), "scoped_pr_heads": sorted(pr_heads),
            "missing": sorted(set(missing)), "intake_merge_sha": freeze.get("intake_merge_sha")}


def _ledger_entries(p, rev):
    path = "pilot/registry/implemented.json"
    if path not in git("ls-tree", "-r", "--name-only", rev, "--", path).splitlines():
        return []
    value = json.loads(git("show", f"{rev}:{path}"))
    if not isinstance(value.get("entries"), list):
        raise ValueError("LEDGER_INVALID")
    return [row for row in value["entries"] if row.get("request") == p]


# F1.D: read-only projections into the existing T0 report. No authority,
# dispatch, new registry, or replacement for the CP3.7 evidence envelope.
_READ_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError,
                subprocess.SubprocessError)
_WORKFLOWS = ("worker-native.yml", "exam-rehearsal.yml", "sandbox-train.yml",
              "ci.yml", "t7-request.yml")


def _platform_actor(value):
    if not isinstance(value, dict) or not isinstance(value.get("login"), str) or not value["login"]:
        raise ValueError("ACTOR_UNRESOLVED")
    if value.get("type") not in ("User", "Bot"):
        raise ValueError("ACTOR_TYPE_UNRESOLVED")
    return value["login"], value["type"] == "Bot"


def _branch_task(branch, tasks):
    from pilot.native_registration_family import registration_family
    family, task = registration_family(branch)
    if family in ("registration", "auxiliary"):
        return task if task in tasks else None
    for task in tasks:
        if (branch in ("exam/" + task, "lf/exam/" + task, "lf/native-proposal/" + task)
                or re.fullmatch(r"lf/native-integration/" + re.escape(task) + r"-run-[1-9][0-9]*", branch)
                or re.fullmatch(r"lf/exam-retire/" + re.escape(task) + r"-[0-9a-f]{12}", branch)):
            return task
    return None


def _generated_t7_owner(p, pr, rev, intake, api):
    """Read only tree identities, not PR patches or hidden files.
    The real T7 branch encodes the generation base, which must be on
    trusted first-parent history after the original intake.
    """
    branch = pr["head"]["ref"]
    match = re.fullmatch(r"lf/generated-t7/([0-9a-f]{12})(?:-(req-[1-9][0-9]*))?", branch)
    if match is None:
        raise ValueError("T7_BRANCH_UNRESOLVED")
    if match[2] is not None and match[2] != p:
        return False
    history = git("rev-list", "--first-parent", rev).splitlines()
    bases = [sha for sha in history if sha.startswith(match[1])]
    if len(bases) != 1 or intake not in history:
        raise ValueError("T7_BASE_UNRESOLVED")
    base = bases[0]
    if history.index(base) > history.index(intake):
        return False
    head = pr["head"]["sha"]
    cursor, tree = head, None
    # The generated branch can contain further commits. Authenticate the
    # parent chain to the encoded base without requiring a merge into main.
    for _ in range(51):
        if cursor == base:
            break
        if not _SHA40.fullmatch(cursor):
            raise ValueError("T7_HEAD_UNRESOLVED")
        node = api("git/commits/" + cursor)
        if node["sha"] != cursor or len(node["parents"]) != 1:
            raise ValueError("T7_HISTORY_UNRESOLVED")
        if tree is None:
            tree = node["tree"]["sha"]
        cursor = node["parents"][0]["sha"]
    if cursor != base or tree is None or not _SHA40.fullmatch(tree):
        raise ValueError("T7_HISTORY_UNRESOLVED")
    before = {}
    for entry in git("ls-tree", "-r", "-z", base).split("\0"):
        if entry:
            meta, path = entry.split("\t", 1)
            mode, kind, sha = meta.split()
            before[path] = (mode, kind, sha)
    response = api(f"git/trees/{tree}?recursive=1")
    if (response.get("sha") != tree or response.get("truncated") is not False
            or not isinstance(response.get("tree"), list) or len(response["tree"]) > 10000):
        raise ValueError("T7_TREE_UNRESOLVED")
    after = {}
    for entry in response["tree"]:
        if entry["type"] == "tree":
            continue
        path = entry["path"]
        if path in after:
            raise ValueError("T7_TREE_DUPLICATE")
        after[path] = (entry["mode"], entry["type"], entry["sha"])
    delta = {path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}
    folder = f"pilot/runs/{p}/"
    generated = {"analysis.json", "lots.json", "state.json", "chain_plan.json",
                 "atomized_inputs.json", "reuse_assessment.json"}
    belongs = any(folder + name in delta for name in generated)
    if not belongs:
        if match[2] == p or not any(re.fullmatch(r"pilot/runs/req-[1-9][0-9]*/(?:"
                      + "|".join(re.escape(x) for x in sorted(generated)) + ")", name) for name in delta):
            raise ValueError("T7_REQUEST_DELTA_UNRESOLVED")
        return False
    if any(before.get(folder + name) is None or before.get(folder + name) != after.get(folder + name)
           for name in ("request.md", "request_meta.json")):
        raise ValueError("T7_INTAKE_IDENTITY_UNRESOLVED")
    return True


def _snapshot_owner(p, row, head, api):
    """Check the tree of an independently time-bound platform snapshot."""
    if not isinstance(head, str) or not _SHA40.fullmatch(head):
        return False
    if row["branch"].startswith("lf/generated-t7/"):
        return _generated_t7_owner(p, {"head": {"ref": row["branch"], "sha": head}},
                                   row["ownership_cutoff"], row["intake_merge_sha"], api)
    return head in row.get("scoped_heads", [])


def _pr_event_snapshots(api, start, end):
    """Bounded public platform snapshots, never infer a push date from Git.
    GitHub repository Events uses decimal string IDs, unlike issue Events.
    The feed is retention-limited: no matching snapshot is not proof of absence.
    """
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    def numeric_ids(path):
        batch = api(path)
        if not isinstance(batch, list):
            raise ValueError("PR_EVENT_SNAPSHOT_INVENTORY_UNRESOLVED")
        rows = []
        for item in batch:
            identifier = item.get("id")
            if isinstance(identifier, str) and re.fullmatch(r"[1-9][0-9]*", identifier):
                identifier = int(identifier)
            if type(identifier) is not int or identifier <= 0:
                raise ValueError("PR_EVENT_SNAPSHOT_ID_UNRESOLVED")
            rows.append(dict(item, id=identifier))
        return rows
    return [item for item in _paged(numeric_ids, "events")
            if item.get("type") == "PullRequestEvent"
            and start <= _stamp(item["created_at"]) <= end]


def _owned_pr_snapshots(p, row, events, api):
    from pilot.orchestrator.pg06_baseline import REPO
    from pilot.orchestrator.request_lifecycle import _stamp
    result = []
    for event in events:
        payload = event.get("payload") or {}
        if payload.get("number") != row["number"]:
            continue
        pr = payload.get("pull_request") or {}
        head, base = pr.get("head") or {}, pr.get("base") or {}
        if (pr.get("number") != row["number"] or pr.get("id") != row["pr_id"]
                or pr.get("created_at") != row["created_at"]
                or _stamp(event["created_at"]) < _stamp(row["created_at"])
                or (head.get("repo") or {}).get("full_name") != REPO
                or (base.get("repo") or {}).get("full_name") != REPO
                or head.get("ref") != row["branch"] or base.get("ref") != "main"):
            continue
        # Retain negative and unresolved snapshots for ambiguity detection;
        # filtering them first could make an ambiguous event appear unique.
        try:
            owned = _snapshot_owner(p, row, head.get("sha"), api)
        except _READ_ERRORS:
            owned = None
        actor = event.get("actor") or {}
        if type(actor.get("id")) is not int or not isinstance(actor.get("login"), str):
            continue
        result.append({"platform_event_id": event["id"], "source_ref": "events",
                       "created_at": event["created_at"], "action": payload.get("action"),
                       "actor_id": actor["id"], "actor_login": actor["login"],
                       "label": (payload.get("label") or {}).get("name"),
                       "head": head.get("sha"), "owned": owned})
    return result


def prs_in_scope(p, data, rev, api, start, end):
    """Complete bounded PR inventory, including failed and unmerged attempts."""
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.orchestrator.pg06_baseline import REPO
    found, missing, partial = [], [], {}
    commits = set(data["commits"]) | set(data.get("scoped_pr_heads", []))
    platform_events = None
    history = None
    # Preserve successfully read rows even if a later page is inaccessible.
    def observe(path):
        batch = api(path)
        if isinstance(batch, list) and len(batch) <= 100:
            for row in batch:
                if isinstance(row, dict) and type(row.get("id")) is int:
                    partial.setdefault(row["id"], row)
        return batch
    try:
        inventory = _paged(observe, "pulls?state=all&sort=created&direction=desc")
    except _READ_ERRORS:
        inventory = list(partial.values())
        missing.append("PR_INVENTORY_PARTIAL")
    for pr in inventory:
        try:
            if _stamp(pr["created_at"]) > end or (pr.get("closed_at") and _stamp(pr["closed_at"]) < start):
                continue
            head = pr["head"]
            branch = head["ref"]
            if ((head.get("repo") or {}).get("full_name") != REPO
                    or (pr["base"].get("repo") or {}).get("full_name") != REPO
                    or pr["base"].get("ref") != "main" or type(pr["number"]) is not int):
                continue
            direct = (branch == "lf/request/" + p or
                      re.fullmatch(r"lf/(?:chain-complete|chain-blocked|chain-terminal|chain-lot|chain-programmer|chain-destination|evidence)/"
                                   + re.escape(p) + r"-[0-9a-f]{12}", branch) is not None)
            generated = branch.startswith("lf/generated-t7/")
            if generated:
                match = re.fullmatch(r"lf/generated-t7/([0-9a-f]{12})(?:-(req-[1-9][0-9]*))?", branch)
                if match is None or (match[2] is not None and match[2] != p):
                    continue
                if history is None:
                    history = git("rev-list", "--first-parent", rev).splitlines()
                intake = data.get("intake_merge_sha")
                bases = [sha for sha in history if sha.startswith(match[1])]
                if len(bases) != 1 or intake not in history:
                    missing.append("T7_PR_OWNERSHIP_UNRESOLVED:" + str(pr["number"]))
                    continue
                if history.index(bases[0]) > history.index(intake):
                    continue
            bound_task = _branch_task(branch, data["tasks"])
            if not generated and not direct and bound_task is None and head["sha"] not in commits:
                continue
            row = {"number": pr["number"], "head": head["sha"], "branch": branch,
                   "task": bound_task, "created_at": pr["created_at"],
                   "source_ref": f"pulls/{pr['number']}"}
            # T7 ownership, and fallback ownership by scoped commit, can change
            # after an event. The listing head is diagnostic metadata only.
            if generated or (not direct and bound_task is None):
                row.update(temporal_ownership=True, pr_id=pr["id"],
                           request_id=p, ownership_cutoff=rev,
                           intake_merge_sha=data.get("intake_merge_sha"),
                           ownership_snapshots=[], ownership_status="UNATTESTED")
                if not generated:
                    row["scoped_heads"] = sorted(commits)
                if platform_events is None:
                    try:
                        platform_events = _pr_event_snapshots(api, start, end)
                    except _READ_ERRORS:
                        platform_events = []
                        missing.append("PR_EVENT_SNAPSHOT_INVENTORY_UNAVAILABLE")
                try:
                    row["ownership_snapshots"] = _owned_pr_snapshots(p, row, platform_events, api)
                except _READ_ERRORS:
                    missing.append("PR_EVENT_SNAPSHOT_UNRESOLVED:" + str(pr["number"]))
                if any(snapshot["owned"] is True for snapshot in row["ownership_snapshots"]):
                    row["ownership_status"] = "HISTORICAL_SNAPSHOT_VERIFIED"
                else:
                    missing.append("PR_TEMPORAL_OWNERSHIP_UNATTESTED:" + str(pr["number"]))
            found.append(row)
        except _READ_ERRORS:
            missing.append("PR_INVENTORY_ROW_UNRESOLVED")
    return found, sorted(set(missing))


def label_events(prs, *, api, start, end, request_issue=None):
    """Retain platform event IDs and times, including human Ready and unlabel.
    A normal owner approval is visible but not misrepresented as a rescue.
    """
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    out = []
    pr_by_number = {row["number"]: row for row in prs}
    targets = [(row["number"], "pr") for row in prs]
    if request_issue is not None:
        targets.append((request_issue, "issue"))
    for number, kind in targets:
        try:
            events = _paged(api, f"issues/{number}/events")
        except _READ_ERRORS:
            out.append({kind: number, "verdict": "UNKNOWN", "code": "LABEL_EVENTS_UNAVAILABLE"})
            continue
        for e in events:
            action = e.get("event")
            label = (e.get("label") or {}).get("name")
            relevant = (kind == "pr" and (action in ("ready_for_review", "convert_to_draft")
                        or (action in ("labeled", "unlabeled") and label == "ready-to-merge")))
            relevant = relevant or (kind == "issue" and
                        (action in ("closed", "reopened") or
                         (action in ("labeled", "unlabeled") and label == "lf-request-blocked")))
            if not relevant:
                continue
            try:
                timestamp = _stamp(e["created_at"])
                if not start <= timestamp <= end:
                    continue
                login, bot = _platform_actor(e["actor"])
                governance = kind == "pr" and action in ("ready_for_review", "labeled")
                code = ("MANUAL_LABEL" if action == "labeled" else
                        "MANUAL_READY" if action == "ready_for_review" else
                        "MANUAL_STATE_EVENT")
                ownership = {}
                row = pr_by_number.get(number, {}) if kind == "pr" else {}
                if row.get("temporal_ownership"):
                    def same_event(snapshot, event):
                        return (snapshot["created_at"] == event.get("created_at")
                                and snapshot["action"] == event.get("event")
                                and snapshot["actor_id"] == (event.get("actor") or {}).get("id")
                                and snapshot["actor_login"] == (event.get("actor") or {}).get("login")
                                and snapshot["label"] == (event.get("label") or {}).get("name"))
                    matched = [snapshot for snapshot in row["ownership_snapshots"] if same_event(snapshot, e)]
                    if (len(matched) == 1 and matched[0]["owned"] is True
                            and sum(same_event(matched[0], event) for event in events) == 1):
                        ownership = {"attribution": "REQUEST_LINKED", "ownership_snapshot": matched[0]}
                    else:
                        ownership = {"attribution": "UNATTRIBUTED"}
                out.append({kind: number, "event_id": e["id"], "event": action,
                            "label": label, "actor": login, "actor_kind": "PLATFORM_BOT" if bot else "PLATFORM_USER",
                            "human_verified": False, "created_at": e["created_at"],
                            "verdict": ("UNKNOWN" if ownership.get("attribution") == "UNATTRIBUTED"
                                        else "AUTOMATIC" if bot else "INTERVENTION"),
                            "category": "GOVERNANCE" if governance else "OPERATIVE",
                            "code": ("PR_EVENT_TEMPORAL_OWNERSHIP_UNATTESTED" if ownership.get("attribution") == "UNATTRIBUTED"
                                     else "" if bot else code), **ownership,
                            "source_ref": f"issues/events/{e['id']}"})
            except _READ_ERRORS:
                out.append({kind: number, "event_id": e.get("id"), "verdict": "UNKNOWN",
                            "code": "LABEL_EVENT_UNRESOLVED"})
    unique, conflicts = {}, set()
    for row in out:
        event_id = row.get("event_id")
        key = ("event", event_id) if type(event_id) is int else (
            "unknown", row.get("pr"), row.get("issue"), row.get("code"))
        if key in unique and unique[key] != row:
            conflicts.add(key)
        else:
            unique.setdefault(key, row)
    return [row if key not in conflicts else {"event_id": key[1], "verdict": "UNKNOWN",
             "code": "DUPLICATE_EVENT_ID_CONFLICT"} for key, row in unique.items()]


def _merge_time(sha, api):
    from pilot.orchestrator.request_lifecycle import _stamp
    from pilot.orchestrator.pg06_baseline import REPO
    parents = git("show", "-s", "--format=%P", sha).split()
    title = git("show", "-s", "--format=%s", sha).strip()
    match = re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN, title)
    if len(parents) != 2 or match is None:
        raise ValueError("MERGE_IDENTITY_UNRESOLVED")
    number = int(match.group(1))
    pr = api(f"pulls/{number}")
    if (pr.get("number") != number or pr.get("merged") is not True
            or pr.get("merge_commit_sha") != sha or pr["head"]["sha"] != parents[1]
            or pr["base"]["ref"] != "main"
            or pr["base"]["repo"]["full_name"] != REPO
            or pr["head"]["repo"]["full_name"] != REPO):
        raise ValueError("MERGE_PLATFORM_UNRESOLVED")
    _stamp(pr["merged_at"])
    return {"sha": sha, "pr": number, "merged_at": pr["merged_at"],
            "source_ref": f"pulls/{number}"}


def terminal_projection(p, rev, freeze, api):
    from pilot.orchestrator.request_finalize import (
        MainView, lot_registry, evidence_records, verified_report,
        terminal_outcome, read_state, request_path, decode)
    from pilot.orchestrator.request_lifecycle import _stamp
    projection = {"stage": "UNATTESTED", "observed_stage": None, "planned_count": None,
                  "integrated_count": None, "lots": [], "report_sha256": None,
                  "exhaustion": None, "missing": [], "times": {},
                  "exercise_id": freeze.get("exercise_id"), "objective": None,
                  "historical_lots": freeze.get("plan_lifetimes", []),
                  "historical_tasks": freeze.get("historical_tasks", []),
                  "recovery_history": freeze.get("recovery_history", []),
                  "forgiveness_history": freeze.get("forgiveness_history", [])}
    if not re.fullmatch(r"req-[1-9][0-9]*", p):
        projection["missing"].append("LEGACY_TERMINAL_UNATTESTED")
        return projection
    cutoff = freeze.get("exercise_end_sha", rev)
    view = MainView(ROOT, api, cutoff)
    if freeze.get("intake_merge_sha"):
        try:
            path = request_path(p) + "/request.md"
            raw = MainView(ROOT, api, freeze["intake_merge_sha"]).read(path)
            if hashlib.sha256(raw).hexdigest() != freeze.get("request_input_sha256", {}).get(path):
                raise ValueError("OBJECTIVE_HASH_MISMATCH")
            projection["objective"] = {"text": raw.decode("utf-8"), "source_ref": path,
                                       "commit": freeze["intake_merge_sha"]}
        except _READ_ERRORS:
            projection["missing"].append("OBJECTIVE_UNRESOLVED")
    try:
        ids, merged = lot_registry(view, p)
        state = read_state(view, p)
        projection["observed_stage"] = state.get("stage")
        if ids is None:
            raise ValueError("PLAN_MISSING")
        projection.update(planned_count=len(ids), integrated_count=len(merged))
        registry = decode(view.read("pilot/registry/implemented.json")) if merged else {"entries": []}
        for lot in ids:
            row = {"lot_id": lot, "merge_sha": merged.get(lot),
                   "implementation": "NOT_INTEGRATED", "cp37": "NOT_APPLICABLE_NO_MERGE",
                   "lot_status": "PENDING"}
            if lot in merged:
                row["lot_status"] = "INTEGRATED"
                row["implementation"] = next(e["status"] for e in registry["entries"]
                                             if e.get("request") == p and e.get("lot") == lot)
                try:
                    evidence = evidence_records(view, p, [lot], merged)[0]
                    row.update(cp37="CANDIDATE_ONLY" if evidence["complete"] else "BLOCKED_EVIDENCE_INCOMPLETE",
                               evidence_sha256=evidence["evidence_sha256"],
                               stages={k: v["status"] for k, v in sorted(evidence["stages"].items())},
                               evidence_ref=f"{request_path(p)}/evidence/{lot}-{merged[lot][:12]}.json")
                except _READ_ERRORS:
                    row["cp37"] = "UNATTESTED"
                    projection["missing"].append("CP37_EVIDENCE_UNRESOLVED:" + lot)
            projection["lots"].append(row)
        outcome = terminal_outcome(view, p)
        if outcome is None:
            projection["stage"] = "NONTERMINAL_OBSERVED"
        elif (freeze.get("intake_merge_sha") and freeze.get("exercise_end_sha") == cutoff
              and not any(x.startswith("F1C_TERMINAL_") for x in freeze.get("missing", []))):
            projection["report_sha256"] = verified_report(view, p, ids, merged)
            projection["stage"] = outcome["stage"]
            projection["terminal_fingerprint"] = outcome["fingerprint"]
            projection["report_ref"] = request_path(p) + "/H_REPORT.md"
            projection["exhaustion"] = state.get("terminal", {}).get("exhaustion")
            for row in projection["lots"]:
                if row["lot_status"] == "INTEGRATED":
                    continue
                proof = (projection["exhaustion"] or {}).get(row["lot_id"])
                if outcome["stage"] == "FAILED_FINAL" and proof is not None:
                    row.update(lot_status="EXHAUSTED", effective_exhaustion=proof)
                elif outcome["stage"] == "CANCELLED_FINAL":
                    row["lot_status"] = "CANCELLED"
                elif outcome["stage"] == "FAILED_FINAL":
                    row["lot_status"] = "PENDING_AT_TERMINAL_DECISION"
        else:
            projection["missing"].append("TERMINAL_AUTHORITY_UNRESOLVED")
    except _READ_ERRORS + (StopIteration,):
        projection["missing"].append("TERMINAL_OR_REGISTRY_UNRESOLVED")
    if api is None or not freeze.get("intake_merge_sha"):
        projection["missing"].append("PLATFORM_TIMES_UNAVAILABLE")
        return projection
    try:
        meta = decode(MainView(ROOT, api, freeze["intake_merge_sha"]).read(
            request_path(p) + "/request_meta.json"))
        issue = api(f"issues/{int(p[4:])}")
        from pilot.orchestrator.issue_intake import metadata
        if metadata(issue) != meta:
            raise ValueError("ISSUE_PROVENANCE_UNRESOLVED")
        intake = _merge_time(freeze["intake_merge_sha"], api)
        end = _merge_time(cutoff, api)
        created, accepted, stopped = (_stamp(meta["date"]), _stamp(intake["merged_at"]),
                                       _stamp(end["merged_at"]))
        if not created <= accepted <= stopped:
            raise ValueError("TIME_ORDER_UNRESOLVED")
        times = {"issue_created_at": meta["date"], "issue_ref": f"issues/{meta['issue']}",
                 "intake": intake, "observed_end": end,
                 "issue_to_intake_seconds": int((accepted - created).total_seconds())}
        if projection["stage"] in ("CHAIN_COMPLETE_VERIFIED", "FAILED_FINAL", "CANCELLED_FINAL"):
            times.update(issue_to_terminal_seconds=int((stopped - created).total_seconds()),
                         intake_to_terminal_seconds=int((stopped - accepted).total_seconds()),
                         terminal_decision=end,
                         administrative_close=_administrative_close(issue, stopped, api))
        times.setdefault("administrative_close", {"status": "NOT_TERMINAL_ATTESTED", "closed_at": None,
                                                   "decision_to_close_seconds": None})
        projection["times"] = times
    except _READ_ERRORS:
        projection["missing"].append("PLATFORM_TIMES_UNRESOLVED")
    return projection


def _administrative_close(issue, decision, api):
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    result = {"status": "UNATTESTED", "closed_at": None, "decision_to_close_seconds": None}
    if issue.get("state") == "open" and issue.get("closed_at") is None:
        return dict(result, status="PENDING_OR_REOPENED")
    try:
        if issue["state"] != "closed" or issue.get("pull_request"):
            raise ValueError("ISSUE_STATE_UNRESOLVED")
        closed = _stamp(issue["closed_at"])
        events = [e for e in _paged(api, f"issues/{issue['number']}/events")
                  if e.get("event") in ("closed", "reopened")]
        events.sort(key=lambda e: (_stamp(e["created_at"]), e["id"]))
        last = events[-1]
        if last["event"] != "closed" or _stamp(last["created_at"]) != closed or closed < decision:
            raise ValueError("CLOSE_EVENT_MISMATCH")
        login, bot = _platform_actor(last["actor"])
        return dict(result, status="OBSERVED", closed_at=issue["closed_at"],
                    decision_to_close_seconds=int((closed - decision).total_seconds()),
                    actor=login, actor_kind="PLATFORM_BOT" if bot else "PLATFORM_USER",
                    human_verified=False, source_ref=f"issues/events/{last['id']}")
    except _READ_ERRORS + (IndexError,):
        return dict(result, reason="CLOSE_EVENT_UNRESOLVED")


def _attempt_jobs(run, api):
    from pilot.orchestrator.request_lifecycle import _paged
    jobs = _paged(api, f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs", "jobs")
    if any(job.get("run_id") != run["id"] or job.get("run_attempt") != run["run_attempt"]
           for job in jobs):
        raise ValueError("JOB_ATTEMPT_UNRESOLVED")
    return jobs


def _step(job, name):
    matches = [row for row in job.get("steps", []) if row.get("name") == name]
    if len(matches) != 1:
        raise ValueError("STEP_IDENTITY_UNRESOLVED")
    return matches[0]


def _publication_for_run(run, task, seal, api):
    from pilot.orchestrator.request_lifecycle import _stamp
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.task_pack_publication import paths_for
    if not seal or seal.get("task_id") != task:
        raise ValueError("TASK_SEAL_MISSING")
    publication = _merge_time(seal["sealed_at"], api)
    if (_stamp(publication["merged_at"]) > _stamp(run["created_at"])
            or run["head_sha"] not in git("rev-list", "--first-parent", seal["history_end_sha"]).splitlines()
            or seal["sealed_at"] not in git("rev-list", "--first-parent", run["head_sha"]).splitlines()):
        raise ValueError("RUN_BEFORE_PACK_PUBLICATION")
    pack, meta = paths_for(seal["request_id"], task)
    reg = f"pilot/worker_v08/native_tasks/{task}.json"
    from pilot.orchestrator.task_pack_publication import verify_published_pair
    import tempfile
    # Reuse the publication contract on the immutable public bytes of the run.
    with tempfile.TemporaryDirectory(prefix="lf-f1d-pack-") as directory:
        root = Path(directory)
        for path in (pack, meta, reg):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tree_blob(ROOT, run["head_sha"], path))
        verify_published_pair(root, seal["request_id"], task, seal["task_pack_sha256"])
        if hashlib.sha256((root / reg).read_bytes()).hexdigest() != seal["registration_sha256"]:
            raise ValueError("RUN_PACK_VERSION_UNRESOLVED")
    return publication


def _native_artifacts(run, task, seal, api, archive_reader, end, *, jobs=None):
    """Only the existing public Actions artifacts; no patch, exam or private receipt.
    Incremental native API cost is not a subscription bill or exercise total.
    """
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.orchestrator.native_verified_integration import extract_exact_zip_bundle
    from pilot.orchestrator.request_finalize import decode
    from native_run_history import _recognized_run
    result = {"attempt_evidence": "UNATTESTED", "incremental_api_usd": None, "refs": []}
    if run["run_attempt"] != 1 or archive_reader is None:
        return dict(result, missing="ATTEMPT_ARCHIVE_UNAVAILABLE_OR_AMBIGUOUS")
    inventory = []
    used_ids = set()
    native_job = None
    source_name = "Independently attest source workflow and exact proposal-only commit"
    worker_name = "Execute original run_verified_worker using native proposal (single attempt)"
    format_name = "Prevalidate native proposal format before examiner material"
    upload_steps = {"native-attempt-proof": "Upload CI-generated attempt proof for future run admission",
                    "native-no-attempt": "Upload CI-generated signed NO_ATTEMPT marker for forgivable pre-attempt refusal",
                    "native-visible-feedback-and-cost": "Upload cost and visible-only feedback",
                    "native-format-preflight": "Upload public native format preflight evidence"}

    def step_window(step, reason):
        try:
            started, completed = _stamp(step["started_at"]), _stamp(step["completed_at"])
            if not _stamp(native_job["started_at"]) <= started <= completed <= _stamp(native_job["completed_at"]):
                raise ValueError(reason)
            return started, completed
        except _READ_ERRORS:
            raise ValueError(reason)

    def producer_before_upload(name, upload):
        producer_name = format_name if name == "native-format-preflight" else worker_name
        if name == "native-no-attempt":
            formats = [step for step in native_job.get("steps", []) if step.get("name") == format_name]
            if len(formats) > 1:
                raise ValueError("FORMAT_STEP_AMBIGUOUS")
            if formats and formats[0].get("conclusion") == "failure":
                # A format refusal happens before the functional Worker.
                workers = [step for step in native_job.get("steps", []) if step.get("name") == worker_name]
                if len(workers) > 1 or (workers and workers[0].get("conclusion") != "skipped"):
                    raise ValueError("FORMAT_NO_ATTEMPT_WORKER_INCOMPATIBLE")
                producer_name = format_name
        source = _step(native_job, source_name)
        producer = _step(native_job, producer_name)
        if (source.get("conclusion") != "success"
                or producer.get("conclusion") not in ("success", "failure")):
            raise ValueError("ARTIFACT_PRODUCER_NOT_EXECUTED")
        _, source_end = step_window(source, "ARTIFACT_SOURCE_TIME_UNRESOLVED")
        producer_start, producer_end = step_window(producer, "ARTIFACT_PRODUCER_TIME_UNRESOLVED")
        upload_start, _ = step_window(upload, "ARTIFACT_UPLOAD_WINDOW_UNRESOLVED")
        if not source_end <= producer_start <= producer_end <= upload_start:
            raise ValueError("ARTIFACT_PRODUCER_UPLOAD_ORDER_UNRESOLVED")

    def read(name, expected):
        matches = [a for a in inventory if a.get("name") == name]
        if not matches:
            return None
        if len(matches) != 1:
            raise ValueError("DUPLICATE_ARTIFACT")
        a = matches[0]
        if a.get("id") in used_ids:
            raise ValueError("DUPLICATE_ARTIFACT_ID")
        used_ids.add(a.get("id"))
        step = _step(native_job, upload_steps[name])
        try:
            stamp = _stamp(a["created_at"])
        except _READ_ERRORS:
            raise ValueError("ARTIFACT_PUBLICATION_TIME_UNRESOLVED")
        upload_start, upload_end = step_window(step, "ARTIFACT_UPLOAD_WINDOW_UNRESOLVED")
        if step.get("conclusion") != "success" or not upload_start <= stamp <= upload_end:
            raise ValueError("ARTIFACT_UPLOAD_WINDOW_UNRESOLVED")
        producer_before_upload(name, step)
        binding = a["workflow_run"]
        if a.get("expired") is True:
            raise ValueError("ARTIFACT_EXPIRED")
        if (a.get("expired") is not False or type(a.get("id")) is not int
                or binding["id"] != run["id"] or binding["head_sha"] != run["head_sha"]
                or binding["repository_id"] != run["repository"]["id"]
                or binding["head_repository_id"] != run["repository"]["id"]
                or binding["head_branch"] != "main"
                or not _stamp(run["run_started_at"]) <= stamp <= end):
            raise ValueError("ARTIFACT_PROVENANCE_UNRESOLVED")
        path = f"actions/artifacts/{a['id']}/zip"
        raw = archive_reader(path)
        if a.get("digest") != "sha256:" + hashlib.sha256(raw).hexdigest():
            raise ValueError("ARTIFACT_DIGEST_UNRESOLVED")
        files = extract_exact_zip_bundle(raw, expected)
        result["refs"].append({"name": name, "artifact_id": a["id"], "digest": a["digest"],
                               "source_ref": path})
        return {k: decode(v) for k, v in files.items()}

    try:
        from pilot.orchestrator.pg06_baseline import REPO
        if (type(run.get("id")) is not int or run["id"] <= 0
                or run.get("head_branch") != "main"
                or (run.get("repository") or {}).get("full_name") != REPO
                or (run.get("head_repository") or {}).get("full_name") != REPO
                or (run.get("path") or "").split("@")[0] != ".github/workflows/worker-native.yml"
                or not _recognized_run(run, task)
                or _stamp(run["created_at"]) > _stamp(run["run_started_at"])):
            raise ValueError("NATIVE_RUN_IDENTITY_UNRESOLVED")
        jobs = _attempt_jobs(run, api) if jobs is None else jobs
        native = [job for job in jobs if job.get("name") == "native"]
        if len(native) != 1 or native[0].get("run_id") != run["id"] or native[0].get("run_attempt") != 1:
            raise ValueError("NATIVE_JOB_UNRESOLVED")
        native_job = native[0]
        if (run.get("status") != "completed" or run.get("conclusion") not in ("success", "failure")
                or native_job.get("status") != "completed"
                or not _stamp(run["run_started_at"]) <= _stamp(native_job["started_at"]) <=
                       _stamp(native_job["completed_at"]) <= end
                or _step(native_job, source_name).get("conclusion") != "success"):
            raise ValueError("NATIVE_JOB_PROVENANCE_UNRESOLVED")
        inventory = _paged(api, f"actions/runs/{run['id']}/artifacts", "artifacts")
        proof = read("native-attempt-proof", {"attempt-proof.json": 4096})
        no_attempt = read("native-no-attempt", {"no-attempt.json": 4096})
        if bool(proof) == bool(no_attempt):
            raise ValueError("ATTEMPT_EVIDENCE_AMBIGUOUS_OR_MISSING")
        if no_attempt:
            marker = no_attempt["no-attempt.json"]
            if (set(marker) != {"schema_version", "task_id", "run_id", "attempt", "reason"}
                    or marker["schema_version"] != "LF_NATIVE_NO_ATTEMPT_V1"
                    or marker["task_id"] != task or marker["run_id"] != run["id"]
                    or type(marker["attempt"]) is not int or not 1 <= marker["attempt"] <= 3
                    or marker["reason"] not in ("PRE_ATTEMPT", "EXAMINER_CONTROL")
                    or not _recognized_run(run, task, attempt=marker["attempt"] if run["event"] == "workflow_dispatch" else None)):
                raise ValueError("NO_ATTEMPT_PROOF_MISMATCH")
            result.update(attempt_evidence="NO_ATTEMPT_MARKER", attempt=marker["attempt"],
                          reason=marker["reason"], missing="NO_ATTEMPT_COST_UNATTESTED")
            return result
        row = proof["attempt-proof.json"]
        if (set(row) != {"task_id", "attempt", "task_pack_sha256", "run_id"}
                or row["task_id"] != task or row["run_id"] != run["id"]
                or type(row["attempt"]) is not int or not 1 <= row["attempt"] <= 3
                or not _SHA64.fullmatch(row["task_pack_sha256"])
                or not _recognized_run(run, task, attempt=row["attempt"] if run["event"] == "workflow_dispatch" else None)
                or seal is None or row["task_pack_sha256"] != seal.get("task_pack_sha256")):
            raise ValueError("ATTEMPT_PROOF_MISMATCH")
        publication = _publication_for_run(run, task, seal, api)
        result.update(attempt_evidence="PROOF_OBSERVED_NOT_EFFECTIVE_BUDGET", attempt=row["attempt"],
                      task_pack_sha256=row["task_pack_sha256"], publication=publication)
        bundle = read("native-visible-feedback-and-cost",
                      {"status.json": 32000, "feedback.json": 32000, "cost.json": 32000})
        if bundle is None:
            return dict(result, missing="NATIVE_COST_BUNDLE_MISSING")
        status, cost, feedback = bundle["status.json"], bundle["cost.json"], bundle["feedback.json"]
        from programming_agent_runner.hashutil import canonical_json_bytes
        from pilot.worker_v08.native_feedback_delivery import parse_feedback
        canonical = canonical_json_bytes(feedback)
        parse_feedback(canonical, row["attempt"])
        proposal_commit = (run.get("display_title") or "").rsplit("-", 1)[-1]
        worker_step = _step(native_job, worker_name)
        expected_status = "PASS" if run["conclusion"] == "success" else "FAIL"
        if (not _SHA40.fullmatch(proposal_commit)
                or not _recognized_run(run, task, sha=proposal_commit, allow_legacy_manual=False)
                or set(status) != {"schema_version", "task_id", "attempt", "proposal_sha256", "task_pack_sha256",
                                   "feedback_sha256", "status", "authority", "production_authority", "receipt_authenticated"}
                or status.get("schema_version") != "LF_NATIVE_RESULT_SUMMARY_V1"
                or status["status"] != expected_status
                or native_job.get("conclusion") != run["conclusion"]
                or worker_step.get("conclusion") != run["conclusion"]
                or status["authority"] != "REAL_SANDBOX_UNAUTHENTICATED"
                or not _SHA64.fullmatch(status["proposal_sha256"])
                or status["feedback_sha256"] != hashlib.sha256(canonical).hexdigest()
                or type(status["attempt"]) is not int
                or type(feedback["attempt"]) is not int
                or any(command["status"] not in ("PASS", "FAIL") for command in feedback["commands"])
                or (expected_status == "PASS" and any(command["status"] != "PASS" for command in feedback["commands"]))
                or status.get("task_id") != task or status.get("attempt") != row["attempt"]
                or status.get("task_pack_sha256") != row["task_pack_sha256"]
                or status.get("production_authority") is not False
                or status.get("receipt_authenticated") is not False
                or cost != {"schema_version": "LF_NATIVE_INCREMENTAL_API_COST_V1",
                            "cost_scope": "incremental_api", "real_api_usage": False,
                            "api_calls": 0, "total_usd": 0,
                            "subscription_cost": "NOT_EVALUATED", "tokens": "NOT_REPORTED"}
                or cost["real_api_usage"] is not False
                or type(cost["total_usd"]) is not int or type(cost["api_calls"]) is not int):
            raise ValueError("NATIVE_COST_UNRESOLVED")
        format_steps = [x for x in native_job.get("steps", [])
                        if x.get("name") == format_name]
        if len(format_steps) > 1:
            raise ValueError("FORMAT_STEP_AMBIGUOUS")
        proposal_corroboration = "TRUSTED_WORKER_STATUS_ONLY"
        if any(a.get("name") == "native-format-preflight" for a in inventory) or (
                format_steps and format_steps[0].get("conclusion") == "success"):
            if len(format_steps) != 1 or format_steps[0].get("conclusion") != "success":
                raise ValueError("FORMAT_STEP_UNRESOLVED")
            receipt = read("native-format-preflight", {"format-result.json": 32000})
            if receipt is None:
                raise ValueError("FORMAT_RECEIPT_MISSING")
            # The workflow uploads the preflight receipt before running the Worker.
            _, format_upload_end = step_window(_step(native_job, upload_steps["native-format-preflight"]),
                                               "ARTIFACT_UPLOAD_WINDOW_UNRESOLVED")
            worker_start, _ = step_window(worker_step, "ARTIFACT_PRODUCER_TIME_UNRESOLVED")
            if format_upload_end > worker_start:
                raise ValueError("FORMAT_WORKER_ORDER_UNRESOLVED")
            fmt = receipt["format-result.json"]
            if (fmt.get("schema_version") != "LF_NATIVE_FORMAT_RESULT_V2"
                    or fmt.get("status") not in ("PASS", "SKIPPED")
                    or fmt.get("task_id") != task or fmt.get("run_id") != run["id"]
                    or type(fmt.get("next_functional_attempt")) is not int
                    or fmt.get("next_functional_attempt") != row["attempt"]
                    or fmt.get("functional_attempt_consumed") is not False
                    or fmt.get("proposal_commit_sha") != proposal_commit
                    or fmt.get("proposal_sha256") != status["proposal_sha256"]
                    or fmt.get("task_pack_sha256") != row["task_pack_sha256"]):
                raise ValueError("FORMAT_RECEIPT_MISMATCH")
            proposal_corroboration = "FORMAT_RECEIPT_MATCH"
        result.update(incremental_api_usd=0, public_result=expected_status,
                      proposal_hash_corroboration=proposal_corroboration,
                      proposal_commit_sha=proposal_commit, proposal_sha256=status["proposal_sha256"],
                      feedback_sha256=status["feedback_sha256"])
    except _READ_ERRORS as exc:
        reason = str(exc)
        result["missing"] = reason if re.fullmatch(r"[A-Z][A-Z_0-9]{0,80}", reason) else "NATIVE_PUBLIC_ARTIFACT_UNRESOLVED"
    return result


def _run_intervals(run, jobs, start, end, attributed):
    from pilot.orchestrator.request_lifecycle import _stamp
    result = {"execution_intervals": [], "wait_interval": None, "time_missing": []}
    if not attributed:
        result["time_missing"].append("RUN_NOT_CAUSALLY_ATTRIBUTED")
        return result
    try:
        when = _stamp(run["run_started_at"])
        created = _stamp(run["created_at"])
        if run["run_attempt"] == 1 and start <= created <= when <= end:
            result["wait_interval"] = [run["created_at"], run["run_started_at"]]
        else:
            result["time_missing"].append("ATTEMPT_QUEUE_START_UNATTESTED")
    except _READ_ERRORS:
        result["time_missing"].append("ATTEMPT_QUEUE_TIME_UNRESOLVED")
    if not jobs:
        result["time_missing"].append("ATTEMPT_JOBS_UNAVAILABLE")
    for job in jobs:
        try:
            a, b = _stamp(job["started_at"]), _stamp(job["completed_at"])
            if not start <= when <= a <= b <= end:
                raise ValueError("JOB_TIME_OUTSIDE_BOUNDARY")
            result["execution_intervals"].append({"job_id": job["id"],
                "start": job["started_at"], "end": job["completed_at"],
                "source_ref": f"actions/jobs/{job['id']}"})
        except _READ_ERRORS + (UnboundLocalError,):
            result["time_missing"].append("JOB_INTERVAL_UNRESOLVED:" + str(job.get("id")))
    return result


def _union_seconds(intervals):
    from pilot.orchestrator.request_lifecycle import _stamp
    pairs = sorted((_stamp(a), _stamp(b)) for a, b in intervals)
    if not pairs:
        return None
    total = 0
    first, last = pairs[0]
    for a, b in pairs[1:]:
        if a <= last:
            last = max(last, b)
        else:
            total += (last - first).total_seconds()
            first, last = a, b
    return int(total + (last - first).total_seconds())


def actions_history(p, data, prs, freeze, api, archive_reader, start, end):
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.orchestrator.pg06_baseline import REPO
    from native_run_history import _recognized_run
    rows, missing = [], []
    numbers = {row["number"] for row in prs}
    stable_prs = [row for row in prs if not row.get("temporal_ownership")]
    stable_numbers = {row["number"] for row in stable_prs}
    stable_branches = {row["branch"] for row in stable_prs}
    stable_heads = {row["head"] for row in stable_prs}
    temporal_prs = {row["number"]: row for row in prs if row.get("temporal_ownership")}
    seals = {row["task_id"]: dict(row, request_id=p, history_end_sha=freeze.get("exercise_end_sha"))
             for row in freeze.get("task_seals", [])}
    historical_tasks = {row["task_id"] for row in freeze.get("historical_tasks", [])} | set(seals)
    query = urlencode({"created": start.strftime("%Y-%m-%dT%H:%M:%SZ") + ".." +
                       end.strftime("%Y-%m-%dT%H:%M:%SZ")})
    for workflow in _WORKFLOWS:
        try:
            runs = _paged(api, f"actions/workflows/{workflow}/runs?{query}", "workflow_runs")
        except _READ_ERRORS:
            missing.append("ACTIONS_HISTORY_UNAVAILABLE:" + workflow)
            continue
        for run in runs:
            try:
                title = run.get("display_title", "")
                task = None
                associated = any(pr.get("number") in stable_numbers for pr in run.get("pull_requests", []))
                branch = (run.get("event") == "pull_request" and run.get("head_branch") in stable_branches
                          and run.get("head_sha") in stable_heads)
                temporal_candidate = any(pr.get("number") in temporal_prs
                                         for pr in run.get("pull_requests", []))
                temporal_candidate = temporal_candidate or (run.get("event") == "pull_request"
                    and any(run.get("head_branch") == row["branch"] for row in temporal_prs.values()))
                linked = associated or branch
                if workflow == "worker-native.yml":
                    matches = [t for t in data["tasks"] if _recognized_run(dict(run, run_attempt=1), t)]
                    if len(matches) != 1:
                        continue
                    task = matches[0]
                    linked = False
                elif workflow == "t7-request.yml":
                    if title not in ("T7 " + p, "T7 " + (freeze.get("intake_merge_sha") or "")):
                        continue
                    # Scheduled T7 can select a different request on this SHA.
                    # A verified push of the exact intake, or an explicit
                    # validated dispatch, is distinct from a sweep.
                    linked = (run.get("event") == "push" and
                              run.get("head_sha") == freeze.get("intake_merge_sha"))
                elif workflow == "exam-rehearsal.yml" and not linked and not temporal_candidate and run.get("event") == "workflow_dispatch":
                    missing.append("T40_EXPLICIT_TASK_DISPATCH_UNATTRIBUTABLE")
                    continue
                elif not linked and not temporal_candidate:
                    if workflow != "sandbox-train.yml" or not any(title == f"sandbox-train PR #{n}" for n in numbers):
                        continue
                    # Title-only Train dispatches are observations, not proof.
                if (run["repository"]["full_name"] != REPO
                        or run["head_repository"]["full_name"] != REPO
                        or run["path"].split("@")[0] != ".github/workflows/" + workflow
                        or type(run["id"]) is not int or type(run["run_attempt"]) is not int
                        or not 1 <= run["run_attempt"] <= 10):
                    raise ValueError("RUN_IDENTITY_UNRESOLVED")
                for n in range(1, run["run_attempt"] + 1):
                    attempt = api(f"actions/runs/{run['id']}/attempts/{n}")
                    if (attempt["id"] != run["id"] or attempt["run_attempt"] != n
                            or attempt["head_sha"] != run["head_sha"]
                            or attempt["event"] != run["event"]
                            or attempt.get("head_branch") != run.get("head_branch")
                            or attempt.get("display_title") != run.get("display_title")
                            or attempt.get("created_at") != run.get("created_at")
                            or (attempt.get("head_repository") or {}).get("full_name") != REPO
                            or attempt["path"].split("@")[0] != ".github/workflows/" + workflow
                            or attempt["repository"]["full_name"] != REPO):
                        raise ValueError("RUN_ATTEMPT_UNRESOLVED")
                    when = _stamp(attempt["run_started_at"])
                    if not start <= when <= end:
                        continue
                    login, bot = _platform_actor(attempt["triggering_actor"] if n > 1 else attempt["actor"])
                    jobs = []
                    candidate = linked
                    temporal_source = None
                    if temporal_candidate and attempt["event"] == "pull_request":
                        try:
                            # The original run and exact attempt bind the PR
                            # snapshot, not a later listing of the same PR.
                            for association in attempt.get("pull_requests", []):
                                row = temporal_prs.get(association.get("number"))
                                head, base = association.get("head") or {}, association.get("base") or {}
                                repo_id = attempt["repository"]["id"]
                                if (row is None or association not in run.get("pull_requests", [])
                                        or association.get("id") != row["pr_id"]
                                        or (head.get("repo") or {}).get("id") != repo_id
                                        or (base.get("repo") or {}).get("id") != repo_id
                                        or head.get("sha") != attempt["head_sha"]
                                        or head.get("ref") != row["branch"] or base.get("ref") != "main"
                                        or attempt.get("head_branch") != row["branch"]
                                        or not start <= _stamp(attempt["created_at"]) <= when
                                        or _stamp(row["created_at"]) > _stamp(attempt["created_at"])):
                                    continue
                                if _snapshot_owner(p, row, head["sha"], api):
                                    candidate = True
                                    temporal_source = {"pr": row["number"], "head": head["sha"],
                                                       "created_at": attempt["created_at"]}
                                    break
                        except _READ_ERRORS:
                            missing.append("RUN_PR_SNAPSHOT_UNRESOLVED:" + str(run["id"]))
                    # Do not query or assign entire global sweeps to a request.
                    if candidate or task is not None or (workflow == "t7-request.yml"
                            and attempt["event"] == "workflow_dispatch" and title == "T7 " + p):
                        try:
                            jobs = _attempt_jobs(attempt, api)
                        except _READ_ERRORS:
                            missing.append("ATTEMPT_JOBS_UNRESOLVED:" + str(run["id"]) + ":" + str(n))
                    if workflow == "t7-request.yml" and attempt["event"] == "workflow_dispatch" and title == "T7 " + p:
                        try:
                            candidate = any(_step(job, "Validate explicit Train dispatch against trusted main").get("conclusion")
                                            == "success" for job in jobs if job.get("name") == "admit")
                        except _READ_ERRORS:
                            candidate = False
                    entry = {"workflow": workflow, "run_id": run["id"], "run_attempt": n,
                             "task": task, "actor": login, "actor_kind": "PLATFORM_BOT" if bot else "PLATFORM_USER",
                             "human_verified": False, "event": attempt["event"],
                             "started_at": attempt["run_started_at"], "status": attempt["status"],
                             "conclusion": attempt.get("conclusion"),
                             "source_ref": f"actions/runs/{run['id']}/attempts/{n}"}
                    if temporal_source is not None:
                        entry["ownership_snapshot"] = temporal_source
                    if task is not None:
                        # The deterministic task title is only a candidate. An
                        # exact-attempt native job must attest its source and
                        # live task binding, or expose a compatible public proof.
                        source_attested = False
                        try:
                            native_jobs = [job for job in jobs if job.get("name") == "native"]
                            proposal_commit = (attempt.get("display_title") or "").rsplit("-", 1)[-1]
                            if len(native_jobs) == 1 and task in historical_tasks and _SHA40.fullmatch(proposal_commit):
                                source_attested = (all(_step(native_jobs[0], step).get("conclusion") == "success" for step in (
                                    "Independently attest source workflow and exact proposal-only commit",
                                    "Admit live request before native attempt accounting")) and
                                    _recognized_run(dict(attempt, run_attempt=1), task, sha=proposal_commit,
                                                    allow_legacy_manual=False))
                        except _READ_ERRORS:
                            pass
                        if run["run_attempt"] == 1 and attempt["status"] == "completed":
                            entry.update(_native_artifacts(attempt, task, seals.get(task),
                                                          api, archive_reader, end, jobs=jobs))
                            candidate = source_attested or (task in historical_tasks and entry["attempt_evidence"] in (
                                "PROOF_OBSERVED_NOT_EFFECTIVE_BUDGET", "NO_ATTEMPT_MARKER"))
                        else:
                            entry.update(attempt_evidence="UNATTESTED", incremental_api_usd=None,
                                         missing="ATTEMPT_ARCHIVE_UNAVAILABLE_OR_AMBIGUOUS")
                            candidate = source_attested
                    if not candidate:
                        missing.append("RUN_ATTRIBUTION_UNRESOLVED:" + str(run["id"]) + ":" + str(n))
                    manual = candidate and not bot and (n > 1 or attempt["event"] == "workflow_dispatch")
                    entry.update(attribution="REQUEST_LINKED" if candidate else "UNATTRIBUTED",
                                 verdict="INTERVENTION" if manual else "OBSERVED" if candidate else "OBSERVED_GLOBAL",
                                 category="OPERATIVE" if manual else "RUN",
                                 code=("MANUAL_RERUN" if n > 1 else "MANUAL_DISPATCH") if manual else "")
                    entry.update(_run_intervals(attempt, jobs, start, end, candidate))
                    rows.append(entry)
            except _READ_ERRORS:
                missing.append("RUN_OR_ATTEMPT_UNRESOLVED:" + workflow + ":" + str(run.get("id")))
    return list({(x["run_id"], x["run_attempt"]): x for x in rows}.values()), sorted(set(missing))


# The exercise is identified by the existing T9 intake merge, not a second
# registry.  Git history provides the original baseline even after main moves.
# These are control-plane source paths, not generated per-request data.
_CONTROL_ROOTS = (".github/", ".lf/", "pilot/", "analysis/", "standards/", "vendor/")
_DYNAMIC_ROOTS = (
    ".lf/worker-context/", "pilot/runs/", "pilot/holdouts/",
    "pilot/native_proposals/", "pilot/worker_v08/native_tasks/",
    "pilot/orchestrator/chain_plans/", "pilot/orchestrator/evidence_inputs/",
    "pilot/orchestrator/native_inputs/",
    "standards/changes/", "pilot/worker_v08/examiner_defects/",
    "pilot/worker_v08/intake_defects/", "pilot/worker_v08/route_tool_defects/",
    "pilot/worker_v08/route_migrations/",
)
_DYNAMIC_FILES = {
    "pilot/registry/implemented.json", "standards/CAMBIOS.md",
    "pilot/orchestrator/request_lifecycle_control.json",
    "pilot/orchestrator/lot_recovery.json",
    "pilot/worker_v08/native_format_activation.json",
}
_CONTROL_FILES = {".gitignore", ".editorconfig", "CLAUDE.md"}
_SHA40 = re.compile(r"[0-9a-f]{40}\Z")
_SHA64 = re.compile(r"[0-9a-f]{64}\Z")


def _control_path(path):
    return ((path.startswith(_CONTROL_ROOTS) or path in _CONTROL_FILES)
            and not path.startswith(_DYNAMIC_ROOTS)
            and path not in _DYNAMIC_FILES)


def _history_paths(start, end, paths):
    """First-parent deltas, including transient changes later reverted.
    Never read the contents of encrypted exams, private references or proposals.
    """
    from pilot.audit.historical_evidence import git as git_bytes
    raw = git_bytes(ROOT, "log", "--first-parent", "--diff-merges=first-parent",
                    "--format=%x1e%H", "--name-only", "-z", "--no-renames",
                    start + ".." + end, "--", *paths)
    for record in raw.split(b"\x1e"):
        if not record:
            continue
        head, sep, names = record.partition(b"\0")
        if not sep or not _SHA40.fullmatch(head.decode("ascii")):
            raise ValueError("F1C_HISTORY_UNRESOLVED")
        yield head.decode("ascii"), [x.decode("utf-8") for x in
                                     names.lstrip(b"\n").split(b"\0") if x]


def _control_digest(rev):
    from pilot.audit.historical_evidence import git as git_bytes
    rows = []
    for entry in git_bytes(ROOT, "ls-tree", "-r", "-z", rev).split(b"\0"):
        if not entry:
            continue
        meta, sep, name = entry.partition(b"\t")
        path = name.decode("utf-8")
        if not sep:
            raise ValueError("F1C_TREE_UNRESOLVED")
        if _control_path(path):
            rows.append(entry)
    if not rows:
        raise ValueError("F1C_CONTROL_TREE_UNRESOLVED")
    # Includes path, Git blob/tree identity and mode, not mutable worktree data.
    return hashlib.sha256(b"\0".join(rows)).hexdigest()


def _intake(p, rev, history, *, root=None):
    """Recover the original T9 intake and its first parent from trusted history."""
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.issue_intake import metadata
    root = ROOT if root is None else Path(root)
    def local_git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, text=True).stdout
    path = f"pilot/runs/{p}/request.md"
    meta_path = f"pilot/runs/{p}/request_meta.json"
    candidates = local_git("log", "--first-parent", "--diff-merges=first-parent",
                     "--diff-filter=A", "--format=%H", "--name-only", rev,
                     "--", path).splitlines()
    adds = [v for v in candidates if _SHA40.fullmatch(v)]
    if len(adds) != 1 or adds[0] not in history:
        raise ValueError("F1C_INTAKE_UNRESOLVED")
    intake = adds[0]
    parents = local_git("show", "-s", "--format=%P", intake).split()
    title = local_git("show", "-s", "--format=%s", intake).strip()
    if len(parents) != 2 or not re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN, title):
        raise ValueError("F1C_INTAKE_NOT_TRAIN")
    base, head = parents
    expected = {path, meta_path}
    if (set(local_git("diff", "--name-only", base, intake).splitlines()) != expected
            or any(tree_blob(root, base, name, optional=True) is not None
                   for name in expected)):
        raise ValueError("F1C_INTAKE_SCOPE_DRIFT")
    raw = {name: tree_blob(root, intake, name) for name in expected}
    if (any(tree_blob(root, head, name) != value for name, value in raw.items())
            or local_git("log", "-1", "--format=%ae", head, "--", meta_path).strip() != BOT_EMAIL):
        raise ValueError("F1C_INTAKE_PROVENANCE_UNRESOLVED")
    from pilot.orchestrator.request_finalize import decode
    meta = decode(raw[meta_path])
    if (type(meta.get("issue")) is not int or meta["issue"] != int(p[4:])
            or metadata({"number": meta["issue"], "user": {"login": meta.get("author")},
                         "created_at": meta.get("date")}) != meta):
        raise ValueError("F1C_INTAKE_METADATA_INVALID")
    return intake, base, {name: hashlib.sha256(value).hexdigest()
                          for name, value in sorted(raw.items())}


def _plan_at(p, rev):
    """Use the canonical CP3.6 plan validator, including the legacy layout."""
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    from pilot.orchestrator.chain_contract import validate_plan
    folder = f"pilot/runs/{p}/"
    raw_lots = tree_blob(ROOT, rev, folder + "lots.json", optional=True)
    sources = [tree_blob(ROOT, rev, name, optional=True) for name in
               (folder + "chain_plan.json", f"pilot/orchestrator/chain_plans/{p}.json")]
    plans = [raw for raw in sources if raw is not None]
    if raw_lots is None or not plans:
        return None, {}
    if any(raw != plans[0] for raw in plans):
        raise ValueError("F1C_PLAN_COPIES_DIVERGE")
    lots = decode(raw_lots)
    from pilot.orchestrator.intake import validate, canonical as intake_canonical
    analysis_raw = tree_blob(ROOT, rev, folder + "analysis.json", optional=True)
    if analysis_raw is None:
        raise ValueError("F1C_ANALYSIS_UNAVAILABLE")
    analysis, request_sha = validate(decode(analysis_raw), tree_blob(ROOT, rev, folder + "request.md"))
    if (lots.get("request_id") != p or lots.get("request_sha256") != request_sha
            or lots.get("analysis_sha256") != hashlib.sha256(intake_canonical(analysis)).hexdigest()):
        raise ValueError("F1C_PLAN_ANALYSIS_MISMATCH")
    bindings = validate_plan(decode(plans[0]), lots, p)
    if not bindings:
        raise ValueError("F1C_PLAN_EMPTY")
    from pilot.orchestrator.lot_recovery import parse
    policy = tree_blob(ROOT, rev, "pilot/orchestrator/lot_recovery.json", optional=True)
    tasks = {b["task_name"]: (lot, b) for lot in lots["lots"]
             for b in (bindings[lot["id"]],)}
    if policy is not None:
        for (request, lot_id), row in parse(policy).items():
            if request != p:
                continue
            old, new = row["original_task"], row["successor_task"]
            if old not in tasks or tasks[old][0]["id"] != lot_id or new in tasks:
                raise ValueError("F1C_SUCCESSOR_BINDING_INVALID")
            tasks[new] = tasks[old]
    return lots, tasks


def _public_pack_binding(raw, spec, ctx, base):
    """Validate the public native-capture payload, not only its envelope hash."""
    from pilot.orchestrator.request_finalize import decode
    from pilot.audit.historical_evidence import tree_blob
    from programming_agent_runner.worker import WORKER_SYSTEM_INSTRUCTION
    from programming_agent_runner.worker_spec import path_matches_any
    from programming_agent_runner.worker_secrets import sensitive_path_reason
    from pilot.worker_v08.native_capture_client import task_pack_bytes
    packet = decode(raw)
    payload = packet["user_payload"]
    task_fields = ("task_id", "objective", "base_head_sha", "source_snapshot_sha256",
                   "write_path_patterns", "protected_path_patterns", "acceptance_commands",
                   "allow_deletions", "max_patch_bytes", "max_changed_files")
    workspace = payload["workspace"]
    if (set(packet) != {"system_instruction", "user_payload"}
            or packet["system_instruction"] != WORKER_SYSTEM_INSTRUCTION
            or task_pack_bytes(packet["system_instruction"], payload) != raw
            or set(payload) != {"task", "attempt", "workspace", "previous_feedback"}
            or payload["task"] != {k: spec[k] for k in task_fields}
            or type(payload["attempt"]) is not int or payload["attempt"] != 1
            or payload["previous_feedback"] is not None
            or set(workspace) != {"files", "current_changed_paths", "current_patch"}
            or workspace["current_changed_paths"] != [] or workspace["current_patch"] != ""):
        raise ValueError("F1C_PACK_SPEC_MISMATCH")
    paths = git("ls-tree", "-r", "--name-only", base).splitlines()
    expected = {path for path in paths if path_matches_any(path, spec["context_path_patterns"])}
    if any(sensitive_path_reason(path) or path.startswith(("pilot/holdouts/", "pilot/native_proposals/"))
           for path in expected):
        raise ValueError("F1C_PACK_PRIVATE_SCOPE")
    seen = set()
    for row in workspace["files"]:
        path = row["path"]
        if set(row) != {"path", "sha256", "binary", "content"} or path in seen or path not in expected:
            raise ValueError("F1C_PACK_CONTEXT_SCOPE")
        seen.add(path)
        content = tree_blob(ROOT, base, path)
        if row["sha256"] != hashlib.sha256(content).hexdigest():
            raise ValueError("F1C_PACK_CONTEXT_HASH")
        try:
            decoded = content.decode("utf-8")
        except UnicodeError:
            if row["binary"] is not True or row["content"] is not None:
                raise ValueError("F1C_PACK_CONTEXT_BYTES")
        else:
            if row["binary"] is not False or row["content"] != decoded:
                raise ValueError("F1C_PACK_CONTEXT_BYTES")
    if seen != expected or not set(ctx) <= seen:
        raise ValueError("F1C_PACK_CONTEXT_INCOMPLETE")


def _task_conditions(p, rev, history_rows, intake, *, projection=None):
    """Read the first committed, complete package, not a later regenerated hash.
    New task identities are allowed; changes to already sealed inputs are not
    silently interpreted as the same evaluation.
    """
    from pilot.audit.historical_evidence import tree_blob, EvidenceError
    from pilot.orchestrator.task_pack_publication import paths_for, verify_published_pair
    import tempfile
    from pilot.orchestrator.native_submission_contract import canonical, matches_any_author
    inputs, drift, missing = [], [], []
    tasks = set(tasks_of(p, rev))
    # Resolve both historical and current plans, including retired bindings.
    planned = {}
    first_binding = {}
    from pilot.orchestrator.lot_recovery import parse, append_only
    initial_policy = tree_blob(ROOT, intake, "pilot/orchestrator/lot_recovery.json", optional=True)
    previous_policy = parse(initial_policy) if initial_policy is not None else {}
    for sha, paths in reversed(history_rows):
        if "pilot/orchestrator/lot_recovery.json" in paths:
            raw = tree_blob(ROOT, sha, "pilot/orchestrator/lot_recovery.json", optional=True)
            policy = parse(raw) if raw is not None else {}
            append_only(previous_policy, policy)
            previous_policy = policy
        if any(path in paths for path in (f"pilot/runs/{p}/chain_plan.json",
                f"pilot/orchestrator/chain_plans/{p}.json",
                f"pilot/runs/{p}/lots.json", "pilot/orchestrator/lot_recovery.json")):
            _, bindings = _plan_at(p, sha)
            for name, pair in bindings.items():
                if name in planned and planned[name][1] != pair[1]:
                    missing.append(name + ":TASK_PLAN_BINDING_CHANGED")
                planned.setdefault(name, pair)
                first_binding.setdefault(name, sha)
    lots, current = _plan_at(p, rev)
    if lots is None:
        missing.append("CHAIN_PLAN_UNAVAILABLE")
    for name, pair in current.items():
        if name in planned and planned[name][1] != pair[1]:
            missing.append(name + ":TASK_PLAN_BINDING_CHANGED")
        planned.setdefault(name, pair)
        first_binding.setdefault(name, rev)
    if projection is not None:
        projection["historical_tasks"] = [{"task_id": name, "lot_id": pair[0]["id"],
            "original_task_id": pair[1]["task_name"], "first_binding": first_binding[name],
            "template_ref": pair[1]["template_path"], "write_paths": sorted(pair[0].get("write_paths", [])),
            "binding_status": "CURRENT" if name in current else "HISTORICAL",
            "identity_role": ("SUCCESSOR" if name != pair[1]["task_name"] else
                "SUPERSEDED" if any(t != name and b["task_name"] == name for t, (_, b) in planned.items())
                else "ORIGINAL"),
            "pack_status": "NOT_ATTESTED"} for name, pair in sorted(planned.items())]
    tasks.update(planned)
    prefix = f"pilot/runs/{p}/proposal_requests/"
    # Discover retired tasks as well as the current plan. Do not read hidden
    # exams; public registration bytes already bind the independent exam.
    for _, paths in history_rows:
        for path in paths:
            match = re.fullmatch(re.escape(prefix) + r"([a-z][a-z0-9_-]{0,31})[.]task-pack[.]json", path)
            if match:
                tasks.add(match[1])
    for task in sorted(tasks):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", task):
            missing.append("TASK_ID_UNRESOLVED")
            continue
        pack, meta = paths_for(p, task)
        reg = f"pilot/worker_v08/native_tasks/{task}.json"
        context = f".lf/worker-context/{task}/"
        # The first *published package* is the seal boundary, not the
        # registration draft (which intentionally changes before export).
        versions = [sha for sha, paths in reversed(history_rows) if pack in paths]
        if task not in planned:
            missing.append(task + ":TASK_PLAN_BINDING_UNRESOLVED")
            continue
        if not versions:
            present = [tree_blob(ROOT, rev, path, optional=True) is not None
                       for path in (pack, meta, reg)]
            missing.append(task + (":TASK_PACK_INCONSISTENT" if any(present[:2])
                                   else ":TASK_PACK_PENDING_PUBLICATION" if present[2]
                                   else ":TASK_NOT_YET_REGISTERED"))
            continue
        sealed = versions[0]
        try:
            parents = git("show", "-s", "--format=%P", sealed).split()
            if (len(parents) != 2 or not re.fullmatch(route_identity.MERGE_SUBJECT_PATTERN,
                    git("show", "-s", "--format=%s", sealed).strip())
                    or git("log", "-1", "--format=%ae", parents[1], "--", pack).strip() != BOT_EMAIL):
                raise ValueError("F1C_PACK_PUBLICATION_UNRESOLVED")
            raw = {path: tree_blob(ROOT, sealed, path) for path in (pack, meta, reg)}
            if any(tree_blob(ROOT, parents[1], path) != raw[path] for path in raw):
                raise ValueError("F1C_PACK_PUBLICATION_UNRESOLVED")
            from pilot.orchestrator.request_finalize import decode
            companion, registration = decode(raw[meta]), decode(raw[reg])
            _, historical = _plan_at(p, sealed)
            if task not in historical:
                raise ValueError("F1C_TASK_PLAN_BINDING_UNRESOLVED")
            lot, binding = historical[task]
            from pilot.orchestrator.native_lot_registration import canonical as cp34_canonical
            state = decode(tree_blob(ROOT, sealed, f"pilot/runs/{p}/state.json"))
            sealed_lots, _ = _plan_at(p, sealed)
            if state.get("lots_sha256") != hashlib.sha256(cp34_canonical(sealed_lots)).hexdigest():
                raise ValueError("F1C_STATE_PLAN_MISMATCH")
            spec = registration["task_spec"]
            from pilot.orchestrator.worker_template_contract import validate_template_worker
            from pilot.orchestrator.native_lot_binding import map_profile
            from pilot.worker_v08.visible_output_limit import same_command
            validate_template_worker({"task_spec": spec}, lot["area"])
            if (companion.get("lot_id") != lot["id"]
                    or sorted(spec["write_path_patterns"]) != sorted(lot["write_paths"])
                    or companion.get("profile") != map_profile(lot["profile_code"], lot["area"])):
                raise ValueError("F1C_TASK_LOT_MISMATCH")
            template_path = binding["template_path"]
            template = decode(tree_blob(ROOT, sealed, template_path))
            if (registration.get("template_path") != template_path
                    or registration.get("template_sha256") != hashlib.sha256(
                        cp34_canonical(template["task_spec"])).hexdigest()):
                raise ValueError("F1C_TEMPLATE_ATTESTATION_UNRESOLVED")
            # Registration enriches the context and acceptance list. The original
            # acceptance commands must remain, and scope must match the plan.
            original_spec = template["task_spec"]
            if (original_spec.get("task_id") != "LF-WORKER-NATIVE-" + binding["task_name"].upper()
                    or any(original_spec.get(k) != spec[k] for k in
                           ("objective", "write_path_patterns", "allow_deletions", "max_patch_bytes",
                            "max_changed_files", "max_context_bytes", "max_attempts"))
                    # CHG-1027: the registration may raise a test-suite
                    # command's output limit; nothing else may differ.
                    or any(not any(same_command(cmd, registered)
                                   for registered in spec["acceptance_commands"])
                           for cmd in original_spec["acceptance_commands"])):
                raise ValueError("F1C_ACCEPTANCE_MISMATCH")
            base = spec["base_head_sha"]
            pack_sha = companion["task_pack_sha256"]
            if (not _SHA40.fullmatch(base) or not _SHA64.fullmatch(spec["source_snapshot_sha256"])
                    or companion.get("base_head_sha") != base or spec.get("task_id") != "LF-WORKER-NATIVE-" + task.upper()
                    or not _SHA64.fullmatch(registration["holdout_sha256"])
                    or type(spec.get("max_attempts")) is not int or spec["max_attempts"] != 1
                    or not isinstance(companion.get("lot_id"), str)):
                raise ValueError("F1C_TASK_BINDING_INVALID")
            # CHG-1028: V1 (GPT) byte for byte, or the same contract naming
            # the lot's Claude assignment (V2).
            if "submission" in companion and not matches_any_author(companion["submission"], task, spec):
                raise ValueError("F1C_SUBMISSION_CONTRACT_DRIFT")
            # Reuse T18's actual pack/companion verification against immutable
            # public bytes; no checkout, no export, no model.
            with tempfile.TemporaryDirectory(prefix="lf-f1c-pack-") as tmp:
                for path in (pack, meta, reg):
                    target = Path(tmp) / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(raw[path])
                verify_published_pair(Path(tmp), p, task, pack_sha)
                from pilot.worker_v08.native_run import load_registration
                validated, _ = load_registration(Path(tmp), task)
                if validated != spec:
                    raise ValueError("F1C_REGISTRATION_MISMATCH")
            # The sealed base need not itself be first-parent (CP3.4 commits
            # context on a preparation branch); it must be an ancestor.
            ancestor = subprocess.run(["git", "-C", str(ROOT), "merge-base",
                                       "--is-ancestor", base, sealed],
                                      capture_output=True, timeout=20)
            if ancestor.returncode == 1:
                raise ValueError("F1C_TASK_BASE_UNRESOLVED")
            ancestor.check_returncode()
            draft = decode(tree_blob(ROOT, base, reg))
            from copy import deepcopy
            expected_record = deepcopy(draft)
            expected_record["task_spec"]["base_head_sha"] = base
            expected_record["task_spec"]["source_snapshot_sha256"] = spec["source_snapshot_sha256"]
            if expected_record != registration:
                raise ValueError("F1C_CP34_SEAL_DRIFT")
            ctx_paths = git("ls-tree", "-r", "--name-only", base, "--", context).splitlines()
            if not {context + name for name in ("profile.md", "skills.md", "receipt.json")} <= set(ctx_paths):
                raise ValueError("F1C_TASK_CONTEXT_UNRESOLVED")
            ctx = {path: hashlib.sha256(tree_blob(ROOT, base, path)).hexdigest()
                   for path in ctx_paths}
            if (set(git("ls-tree", "-r", "--name-only", sealed, "--", context).splitlines()) != set(ctx)
                    or any(hashlib.sha256(tree_blob(ROOT, sealed, path)).hexdigest() != sha
                           for path, sha in ctx.items())):
                raise ValueError("F1C_TASK_CONTEXT_DRIFT")
            receipt = decode(tree_blob(ROOT, base, context + "receipt.json"))
            # CHG-1049: the material read by exact reference is in the same
            # folder (referencias/), bound by the receipt's own list.
            refs = {row.get("path"): row.get("sha256")
                    for row in receipt.get("context_references") or [] if isinstance(row, dict)}
            in_context = {k: v for k, v in ctx.items() if k not in refs}
            if (receipt.get("schema_version") != "LF_WORKER_PINNED_CONTEXT_RECEIPT_V1"
                    or receipt.get("production_authority") is not False
                    or receipt.get("task_name") != task or receipt.get("area") != lot["area"]
                    or receipt.get("source_lot_paths") != sorted(lot["write_paths"])
                    or receipt.get("context_sha256") != {
                        name[len(context):]: sha for name, sha in in_context.items()
                        if name != context + "receipt.json"}
                    or not set(in_context) <= set(receipt["context_paths"])
                    or any(not isinstance(path, str) or not path.startswith(context + "referencias/")
                           or ctx.get(path) != sha for path, sha in refs.items())):
                raise ValueError("F1C_CONTEXT_RECEIPT_MISMATCH")
            _public_pack_binding(raw[pack], spec, ctx, base)
            # Public registration hash binds the original exam without
            # exposing its oracle hash or reading any encrypted file.
            exam_meta = (binding["holdout_metadata_path"] if task == binding["task_name"]
                         else f"pilot/runs/{p}/claude_meta/{task}.json")
            examiner = decode(tree_blob(ROOT, sealed, exam_meta))
            if (examiner.get("holdout_sha256") != registration["holdout_sha256"]
                    or examiner.get("holdout_ref") != registration.get("holdout_ref")
                    or examiner.get("holdout_ref") != f"pilot/holdouts/{task}.oracle.json.age"):
                raise ValueError("F1C_EXAM_BINDING_MISMATCH")
            # Read only public examiner metadata identity, not encrypted
            # holdout contents or their plaintext digests.
            from pilot.orchestrator.stale_exam import exam_paths
            exam_scope = set(exam_paths(p, task)) | {exam_meta, template_path}
            exam_tree = git("ls-tree", "-r", "-z", sealed, "--", *sorted(exam_scope))
            exam_entries = {line.split("\t", 1)[1] for line in exam_tree.split("\0")
                            if line.startswith(("100644 blob ", "100755 blob ")) and "\t" in line}
            if not {exam_meta, f"pilot/holdouts/{task}.oracle.json.age"} <= exam_entries:
                raise ValueError("F1C_EXAM_PROVENANCE_UNRESOLVED")
            row = {"task_id": task, "original_task_id": binding["task_name"],
                   "lot_id": companion["lot_id"],
                   "worker_max_attempts": spec["max_attempts"],
                   "sealed_at": sealed, "base_head_sha": base,
                   "source_snapshot_sha256": spec["source_snapshot_sha256"],
                   "task_pack_sha256": pack_sha,
                   "registration_sha256": hashlib.sha256(raw[reg]).hexdigest(),
                   "acceptance_commands_sha256": hashlib.sha256(canonical(spec["acceptance_commands"])).hexdigest(),
                   "exam_tree_sha256": hashlib.sha256(exam_tree.encode("utf-8")).hexdigest(),
                   "context_sha256": hashlib.sha256(canonical(ctx)).hexdigest()}
            inputs.append(row)
            seen = False
            for sha, paths in reversed(history_rows):
                if sha == sealed:
                    seen = True
                    continue
                if not seen:
                    continue
                affected = sorted(path for path in paths if path in (pack, reg)
                                  or path in exam_scope or path.startswith(context)
                                  or path.startswith(f"pilot/runs/{p}/templates/{task}.")
                                  or any(path.startswith(prefix + task + ".") for prefix in
                                         ("pilot/worker_v08/route_migrations/",
                                          "pilot/worker_v08/route_tool_defects/",
                                          "pilot/worker_v08/examiner_defects/",
                                          "pilot/worker_v08/intake_defects/")))
                # T18 may recover the exact same pair and T19 enrich public
                # submission instructions. Neither changes the frozen inputs.
                if meta in paths:
                    current = tree_blob(ROOT, sha, meta, optional=True)
                    if current is None:
                        affected.append(meta)
                    else:
                        previous = {k: v for k, v in companion.items() if k != "submission"}
                        try:
                            updated = decode(current)
                            if not isinstance(updated, dict):
                                raise ValueError("F1C_META_INVALID")
                        except ValueError:
                            affected.append(meta)
                            updated = {}
                        new = {k: v for k, v in updated.items() if k != "submission"}
                        if (previous != new or ("submission" in updated
                                               and not matches_any_author(updated["submission"], task, spec))):
                            affected.append(meta)
                if affected:
                    drift.append({"commit": sha, "paths": sorted(set(affected))})
        except EvidenceError as exc:
            if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
            missing.append(task + ":TASK_SEAL_INCONSISTENT")
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeError):
            missing.append(task + ":TASK_SEAL_INCONSISTENT")
    return inputs, drift, missing


def _scoped_policy(p, tasks, rev, path):
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    raw = tree_blob(ROOT, rev, path, optional=True)
    if raw is None:
        return None
    if path.endswith("/lot_recovery.json"):
        from pilot.orchestrator.lot_recovery import parse
        return [v for (request, _), v in sorted(parse(raw).items()) if request == p]
    if path.endswith("/request_lifecycle_control.json"):
        from pilot.orchestrator.request_lifecycle import parse_control
        return parse_control(raw).get(p)
    data = decode(raw)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "tasks"}
            or data["schema_version"] != "LF_NATIVE_FORMAT_ACTIVATION_V1"
            or not isinstance(data["tasks"], dict)):
        raise ValueError("F1C_FORMAT_POLICY_UNRESOLVED")
    return {task: data["tasks"][task] for task in sorted(tasks) if task in data["tasks"]}


def _exercise_end(p, rev, rows, api=None):
    from pilot.audit.historical_evidence import tree_blob, EvidenceError
    from pilot.orchestrator.request_finalize import terminal_outcome, FinalizationError

    class HistoricalView:
        def __init__(self, revision):
            self.revision = revision

        def at(self, revision):
            return HistoricalView(revision)

        def read(self, path):
            try:
                return tree_blob(ROOT, self.revision, path, optional=True)
            except EvidenceError as exc:
                if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                    raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
                raise

    from pilot.orchestrator.request_finalize import DECIDED, read_state
    from pilot.orchestrator.request_lifecycle import _terminal_provenance, RequestStateError
    view = HistoricalView(rev)
    try:
        outcome = terminal_outcome(view, p)
    except FinalizationError:
        return rev, rows, [], "F1C_TERMINAL_EVIDENCE_UNRESOLVED"
    if outcome is None:
        return rev, rows, [], None
    if outcome["stage"] in DECIDED:
        if api is None:
            return rev, rows, [], "F1C_TERMINAL_AUTHORITY_UNRESOLVED"
        try:
            _terminal_provenance(p, read_state(view, p), view, api)
        except (RequestStateError, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
            return rev, rows, [], "F1C_TERMINAL_AUTHORITY_UNRESOLVED"
    folder = f"pilot/runs/{p}/"
    chronological = list(reversed(rows))
    for index, (sha, paths) in enumerate(chronological):
        if not any(path == "pilot/registry/implemented.json"
                   or path.startswith(folder + "evidence/")
                   or path in {folder + "state.json", folder + "lots.json",
                               folder + "H_REPORT.md"} for path in paths):
            continue
        try:
            historical = terminal_outcome(HistoricalView(sha), p)
        except FinalizationError:
            continue
        if historical == outcome:
            if historical["stage"] in DECIDED:
                try:
                    historical_view = HistoricalView(sha)
                    _terminal_provenance(p, read_state(historical_view, p), historical_view, api)
                except (RequestStateError, ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
                    continue
            # Same receipt fingerprint; later route maintenance is outside this
            # exercise. A changed terminal receipt is not accepted as the same one.
            from pilot.orchestrator.request_finalize import evidence_records
            records = evidence_records(HistoricalView(sha), p, outcome["planned"], outcome["merged"])
            return sha, list(reversed(chronological[:index+1])), records, None
        if historical is not None:
            return rev, rows, [], "F1C_TERMINAL_PROOF_DRIFT"
    return rev, rows, [], "F1C_TERMINAL_BOUNDARY_UNRESOLVED"


def exercise_conditions(p, rev, *, api=None, archive_reader=None):
    """F1.C evidence-only projection in T0; never a lifecycle/Worker gate.

    A condition change invalidates autonomous evaluation, not the legitimate
    implementation or automatic recovery of the request. F6 remains the
    certification authority; this report never grants it.
    """
    from pilot.audit.historical_evidence import EvidenceError, tree_blob
    result = {"status": "UNRESOLVED", "autonomy_certified": False,
              "request_id": p, "drift": [], "missing": [],
              "pg06_baseline_status": "BASELINE_EXECUTION_NOT_ATTESTED"}
    if not re.fullmatch(r"req-[1-9][0-9]*", p):
        return dict(result, status="LEGACY_UNACCREDITED")
    try:
        rev = git("rev-parse", "--verify", rev + "^{commit}").strip()
        remote = subprocess.run(["git", "-C", str(ROOT), "show-ref", "--verify",
                                 "--quiet", "refs/remotes/origin/main"],
                                capture_output=True, timeout=20)
        if remote.returncode == 1:
            raise ValueError("F1C_TRUSTED_MAIN_UNAVAILABLE")
        remote.check_returncode()
        main = git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}").strip()
        if git("rev-parse", "--is-shallow-repository").strip() != "false":
            raise ValueError("F1C_HISTORY_SHALLOW")
        history = git("rev-list", "--first-parent", main).splitlines()
        if rev not in history:
            raise ValueError("F1C_REVISION_NOT_MAIN_HISTORY")
        intake, base, input_hashes = _intake(p, rev, history)
        result.update(intake_merge_sha=intake, baseline_head_sha=base,
                      baseline_tree_sha=git("rev-parse", base + "^{tree}").strip(),
                      route_sha256=_control_digest(base), request_input_sha256=input_hashes,
                      exercise_id=p + "@" + intake)
        rows = list(_history_paths(intake, rev, (".github", ".lf", "pilot", "analysis",
                                                 "standards", "vendor", *_CONTROL_FILES)))
        if api is None and (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
            from pilot.orchestrator.request_lifecycle import github_issue_api
            api = github_issue_api
            if archive_reader is None:
                from pilot.orchestrator.pg06_baseline import actions_archive
                archive_reader = actions_archive
        rev, rows, evidence, terminal_missing = _exercise_end(p, rev, rows, api)
        if terminal_missing:
            result["missing"].append(terminal_missing)
        result["exercise_end_sha"] = rev
        result["plan_lifetimes"] = []
        result["recovery_history"] = []
        fixed = set(input_hashes)
        # Analysis and lots are generated only after intake: freeze the first
        # committed version, not an invented value at the start of the request.
        required = {f"pilot/runs/{p}/{name}" for name in ("analysis.json", "lots.json")}
        generated = required | {f"pilot/runs/{p}/{name}" for name in
                                ("chain_plan.json", "reuse_assessment.json", "atomized_inputs.json")}
        generated.add(f"pilot/orchestrator/chain_plans/{p}.json")
        own = set()
        # Index plan lifetimes from immutable first-parent history. A mere
        # task successor retains its original lot seal. Only the existing
        # verified retirement/replan mechanism may end a plan lifetime.
        plan_paths = (f"pilot/runs/{p}/chain_plan.json",
                      f"pilot/orchestrator/chain_plans/{p}.json")
        seal_events, retire_events = {}, {}
        active_plan, pending_retirement = None, None
        active_lifetime, pending_lifetime = None, None
        for sha, paths in reversed(rows):
            if any(path in generated for path in paths):
                try:
                    plan_doc, bindings = _plan_at(p, sha)
                except ValueError as exc:
                    if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                        raise
                    result["missing"].append("F1C_PLAN_INCONSISTENT")
                    continue
                own.update(path for _, binding in bindings.values()
                           for path in (binding["template_path"], binding["holdout_metadata_path"])
                           if path.startswith("pilot/orchestrator/native_inputs/"))
                present = [path for path in plan_paths
                           if tree_blob(ROOT,sha,path,optional=True) is not None]
                if plan_doc is None:
                    if active_plan is not None and not present and active_plan[0] in paths:
                        pending_retirement = (sha,active_plan)
                        pending_lifetime = active_lifetime
                        if pending_lifetime is not None:
                            pending_lifetime.update(status="RETIREMENT_UNRESOLVED", retirement_commit=sha)
                        active_lifetime = None
                        active_plan = None
                    continue
                if active_plan is None and present:
                    lot_ids = {lot["id"] for lot,_ in bindings.values()}
                    if pending_retirement is not None:
                        retired, (old_path, old_ids) = pending_retirement
                        verified = False
                        if api is not None and len(present)==1 and old_path==present[0]:
                            try:
                                from pilot.orchestrator.pg06_baseline import _seal
                                verified = _seal(ROOT,p,sha,api)[0]==sha
                            except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                                pass
                        if verified:
                            retire_events[retired] = old_ids
                            if pending_lifetime is not None:
                                pending_lifetime.update(status="RETIRED_VERIFIED", successor_plan_sha=sha)
                                try:
                                    pending_lifetime["retirement"] = _merge_time(retired, api)
                                except _READ_ERRORS:
                                    pending_lifetime["retirement_ref"] = "commits/" + retired
                        else:
                            result["missing"].append("F1C_PLAN_RETIREMENT_PROVENANCE_UNRESOLVED")
                        pending_retirement = None
                    seal_events[sha] = lot_ids
                    active_plan = (present[0] if len(present)==1 else None,lot_ids)
                    active_lifetime = {"plan_sha": sha, "plan_ref": active_plan[0],
                        "lot_ids": sorted(lot_ids), "task_ids": sorted(bindings), "status": "CURRENT_OBSERVED"}
                    result["plan_lifetimes"].append(active_lifetime)
        result["owned_inputs"] = sorted(own)
        own.update(git("ls-tree", "-r", "--name-only", intake, "--",
                       f"pilot/orchestrator/evidence_inputs/{p}/").splitlines())
        first = {}
        # A packet introduced after its applicable plan was sealed is not an
        # original condition. Track first valid plan boundaries by lot, even
        # when no evidence packet was present then. Never reset on a mere
        # task successor (the original lot/plan remains frozen).
        lot_seals = {}
        late_packet_paths = set()
        evidence_prefix = f"pilot/orchestrator/evidence_inputs/{p}/"
        for path in sorted(own):
            raw = tree_blob(ROOT, intake, path, optional=True)
            if raw is not None:
                first[path] = {"commit": intake, "sha256": hashlib.sha256(raw).hexdigest()}
        for sha, paths in reversed(rows):
            changed = []
            for lot_id in retire_events.get(sha,()):
                lot_seals.pop(lot_id,None)
            for lot_id in seal_events.get(sha,()):
                lot_seals.setdefault(lot_id,sha)
            for path in paths:
                if _control_path(path) or path in fixed:
                    changed.append(path)
                elif path in generated or path in own or path.startswith(
                        f"pilot/orchestrator/evidence_inputs/{p}/"):
                    if path in first:
                        changed.append(path)
                    elif path.startswith(evidence_prefix) and (
                            path in late_packet_paths or (
                                (lot_id := path[len(evidence_prefix):].removesuffix(".json")) in lot_seals
                                and lot_seals[lot_id] != sha)):
                        changed.append(path)
                        late_packet_paths.add(path)
                        # Do not record late evidence among original conditions.
                    else:
                        raw = tree_blob(ROOT, sha, path, optional=True)
                        if raw is None:
                            raise ValueError("F1C_INPUT_PROVENANCE_UNRESOLVED")
                        first[path] = {"commit": sha, "sha256": hashlib.sha256(raw).hexdigest()}
            if changed:
                result["drift"].append({"commit": sha, "paths": sorted(changed)})
        result["generated_inputs"] = first
        if not required <= set(first):
            result["missing"].append("ANALYSIS_OR_LOTS_UNAVAILABLE")
        try:
            tasks, task_drift, missing = _task_conditions(p, rev, rows, intake, projection=result)
        except ValueError as exc:
            if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
                raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
            tasks, task_drift, missing = [], [], ["F1C_PLAN_INCONSISTENT"]
        result.update(task_seals=tasks)
        seals = {t["task_id"]: t for t in tasks}
        for row in result.get("historical_tasks", []):
            if row["task_id"] in seals:
                row.update(pack_status="SEALED", publication_commit=seals[row["task_id"]]["sealed_at"])
            else:
                row["pack_status"] = next((x.split(":", 1)[1] for x in missing
                    if x.startswith(row["task_id"] + ":")), "NOT_ATTESTED")
        result["drift"].extend(task_drift)
        result["missing"].extend(missing)
        task_names = {t["task_id"] for t in tasks} | set(tasks_of(p, rev))
        scoped = sorted(path for path in _DYNAMIC_FILES if path.endswith(
            ("lot_recovery.json", "request_lifecycle_control.json", "native_format_activation.json")))
        policies = {path: _scoped_policy(p, task_names, intake, path) for path in scoped}
        result["initial_scoped_policies"] = dict(policies)
        if policies.get("pilot/orchestrator/lot_recovery.json"):
            result["recovery_history"].append({"commit": intake, "source_ref": "pilot/orchestrator/lot_recovery.json",
                                               "records": policies["pilot/orchestrator/lot_recovery.json"],
                                               "status": "SCOPED_POLICY_PROJECTION"})
        for sha, paths in reversed(rows):
            for path in set(paths) & set(scoped):
                observed = _scoped_policy(p, task_names, sha, path)
                if observed != policies[path]:
                    result["drift"].append({"commit": sha, "paths": [path]})
                    policies[path] = observed
                    if path.endswith("/lot_recovery.json"):
                        result["recovery_history"].append({"commit": sha, "source_ref": path,
                                                           "records": observed,
                                                           "status": "SCOPED_POLICY_PROJECTION"})
        if not tasks:
            result["missing"].append("NO_SEALED_TASK")
        result["observed_revision"] = rev
        result["observed_route_sha256"] = _control_digest(rev)
        if result["route_sha256"] != result["observed_route_sha256"] and not any(
                _control_path(path) for row in result["drift"] for path in row["paths"]):
            raise ValueError("F1C_CONTROL_HISTORY_INCOMPLETE")
        # PG06 build/lint observations are distinct from a Git tree identity.
        # Neither the existing C1 producer nor an unauthenticated C4 candidate
        # constitutes a verified baseline execution receipt.
        result["pg06_baseline_status"] = "BASELINE_EXECUTION_NOT_ATTESTED"
        result["pg06_candidates"] = []
        result["pg06_receipt_status"] = "AUTHENTIC_PREMUTATION_COMMAND_RECEIPTS_UNAVAILABLE"
        result["pg06_command_receipts"] = []
        from pilot.orchestrator.pg06_baseline import (
            s0_inventory, selected_receipts, historical_inputs, historical_projection,
            lot_receipts, candidate_receipt_match)
        from pilot.orchestrator.request_lifecycle import RequestStateError
        from pilot.orchestrator.pg37_evidence import digest, run_stage
        result["pg06_plan_history"]=[]
        result["pg06_s0_inventory"]={"status":"NOT_ATTESTED"}
        if api is not None and archive_reader is not None:
            try:
                inventory=s0_inventory(ROOT,base,intake,api=api,archive_reader=archive_reader)
                result["pg06_s0_inventory"]=inventory
                if selected_receipts(inventory):
                    result["pg06_receipt_status"]="AUTHENTIC_EXACT_BASE_COMMAND_RECEIPTS_READ_BACK"
            except (ValueError,RequestStateError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                result["pg06_receipt_status"]="AUTHENTIC_PREMUTATION_COMMAND_RECEIPTS_UNRESOLVED"
        # Resolve each original plan, not only the final plan, and never
        # substitute S0 observations into S1.
        for plan_sha,paths in reversed(rows):
            if not set(paths)&{f"pilot/runs/{p}/chain_plan.json",f"pilot/orchestrator/chain_plans/{p}.json"}:
                continue
            try:
                plan_doc,_=_plan_at(p,plan_sha)
                if plan_doc is None or not isinstance(plan_doc.get("pg06_source_inputs"),dict):
                    continue
                if api is None:
                    raise ValueError("F1C_BASELINE_PLAN_PLATFORM_PROVENANCE_UNAVAILABLE")
                bound=historical_inputs(ROOT,p,plan_sha,api=api,archive_reader=archive_reader)
                entry={key:bound[key] for key in ("plan_sha","s0","h","s1","s0_tree","s1_tree","seal_cutoff","handoff_acceptance","composition_status","missing_by_lot")}
                entry["s0_readback"]=bound.get("s0_readback",{"status":"NOT_ATTESTED"})
                entry["s1_readback"]=bound.get("s1_readback",{"status":"NOT_ATTESTED"})
                if "composition_reason" in bound:
                    entry["composition_reason"]=bound["composition_reason"]
                if not any(x.get("plan_sha")==entry["plan_sha"] for x in result["pg06_plan_history"]):
                    result["pg06_plan_history"].append(entry)
                for lot in bound["lots"]["lots"]:
                    _,summary=historical_projection(bound,lot)
                    if summary["command_receipts"]:
                        result["pg06_command_receipts"].append({"lot_id":lot["id"],"plan_sha":bound["plan_sha"],"snapshot":"S1","receipts":summary["command_receipts"]})
            except (ValueError,RequestStateError,KeyError,TypeError,OSError,subprocess.SubprocessError):
                result["pg06_plan_history"].append({"plan_sha":plan_sha,"status":"PLAN_PROVENANCE_UNRESOLVED"})
        for record in evidence:
            stage=record["stages"]["PG-06"]
            payload=stage.get("evidence",{})
            candidate=payload.get("baseline_candidate") if isinstance(payload,dict) else None
            if candidate is None:
                continue
            try:
                if api is None:
                    raise ValueError("F1C_PG06_PLAN_PROVENANCE_UNRESOLVED")
                bound=historical_inputs(ROOT,p,rev,lot_id=record["lot_id"],merge_sha=record["merge_sha"],
                                        api=api,archive_reader=archive_reader)
                lot=next(x for x in bound["lots"]["lots"] if x["id"]==record["lot_id"])
                original=bound["packets"][lot["id"]]
                effective,summary=historical_projection(bound,lot)
                if (effective is None or record["packet_sha256"]!=digest(original)
                        or stage.get("evidence_sha256")!=digest(payload)
                        or run_stage("PG-06",effective)!=payload
                        or record.get("pg06_plan_binding")!=summary
                        or candidate.get("target_binding",{}).get("base_head_sha")!=bound["s1"]
                        or candidate.get("receipts_authenticated") is not False
                        or candidate.get("production_authority") is not False):
                    raise ValueError("F1C_PG06_PACKET_PROVENANCE_UNRESOLVED")
                corroborated=(candidate_receipt_match(candidate,lot,bound["s1_receipts"])
                              and record.get("pg06_command_readback",{}).get("command_receipts")==summary["command_receipts"])
                result["pg06_candidates"].append({"lot_id":lot["id"],"merge_sha":record["merge_sha"],
                    "base_head_sha":bound["s1"],"candidate_sha256":candidate["candidate_sha256"],
                    "baseline_digest":candidate["baseline_digest_recorded"],"packet_commit":bound["plan_sha"],
                    "packet_sha256":record["packet_sha256"],"receipts_authenticated":False,
                    "external_command_receipts_corroborated":corroborated})
            except (ValueError,RequestStateError,KeyError,TypeError,OSError,StopIteration,subprocess.SubprocessError):
                result["missing"].append("F1C_PG06_PACKET_PROVENANCE_UNRESOLVED")
        # Receipt readback does not grant authority to the original C1-C4
        # producer chain. Missing PG01/C3 inputs and incompatible PG05 target
        # remain unresolved; never promote a partial command observation.
        result["status"] = ("INVALIDATED_CONDITION_DRIFT" if result["drift"]
                            else "CONDITIONS_UNRESOLVED" if result["missing"]
                            else "GIT_CONDITIONS_BOUND_BASELINE_UNATTESTED")
    except EvidenceError as exc:
        if str(exc) == "AUDIT_PROVENANCE:GIT_UNRESOLVED":
            raise RuntimeError("F1C_GIT_UNAVAILABLE") from exc
        result["missing"].append("F1C_PROVENANCE_UNRESOLVED")
        if result["drift"]:
            result["status"] = "INVALIDATED_CONDITION_DRIFT"
    except (ValueError, KeyError, TypeError, AttributeError, UnicodeError) as exc:
        code = str(exc)
        result["missing"].append(code if re.fullmatch(r"F1C_[A-Z_]+", code)
                                 else "F1C_PROVENANCE_UNRESOLVED")
        if result["drift"]:
            result["status"] = "INVALIDATED_CONDITION_DRIFT"
    return result


def _forgiveness_history(p, freeze, cutoff, api):
    """Project existing public defect authorizations at their historical revision.
    Verify records, never read the proposal patch or recompute spent attempts.
    """
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    from pilot.worker_v08.native_examiner_defect import verified_examiner_defects
    from pilot.worker_v08.native_intake_defect import verified_intake_defects
    from pilot.worker_v08.native_route_defect import verified_migration
    from pilot.worker_v08.native_route_tool_defect import verified_route_tool_defects, _verified_preacceptance
    import tempfile
    found, missing = {}, []
    intake = freeze.get("intake_merge_sha")
    if not intake:
        return [], ["FORGIVENESS_HISTORY_UNATTESTED"]
    tasks = {row["task_id"] for row in freeze.get("historical_tasks", [])}
    tasks.update(row["task_id"] for row in freeze.get("task_seals", []))
    root = "pilot/worker_v08/"
    kinds = ("examiner_defects", "intake_defects", "route_tool_defects", "route_migrations")
    try:
        changes = list(_history_paths(intake, cutoff, tuple(root + kind for kind in kinds) +
                                      (root + "native_tasks",)))
        origins = {}
        for sha, paths in reversed(changes):
            origins.update({path: sha for path in paths})
            for task in sorted(tasks):
                reg = root + "native_tasks/" + task + ".json"
                record_paths = [root + kind + "/" + task + ".json" for kind in kinds]
                per_run = root + "route_tool_defects/" + task + "/"
                relevant = [path for path in paths if path in record_paths or path.startswith(per_run)]
                if not relevant and reg not in paths:
                    continue
                try:
                    raw = tree_blob(ROOT, sha, reg, optional=True)
                    if raw is None:
                        if relevant:
                            missing.append("FORGIVENESS_REGISTRATION_UNRESOLVED:" + task + ":" + sha)
                        continue
                    record = decode(raw)
                    if not isinstance(record, dict):
                        raise ValueError("REGISTRATION_UNRESOLVED")
                    with tempfile.TemporaryDirectory(prefix="lf-f1d-defects-") as tmp:
                        snapshot = Path(tmp)
                        available = {}
                        for path in record_paths:
                            data = tree_blob(ROOT, sha, path, optional=True)
                            if data is None:
                                continue
                            if len(data) > 4096:
                                raise ValueError("DEFECT_RECORD_OVERSIZE")
                            available[path] = data
                            target = snapshot / path
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(data)
                        validated = []
                        for kind, verifier in (("examiner_defects", verified_examiner_defects),
                                               ("intake_defects", verified_intake_defects),
                                               ("route_tool_defects", verified_route_tool_defects)):
                            path = root + kind + "/" + task + ".json"
                            if path not in available:
                                continue
                            values = verifier(snapshot, task, record)
                            if not values:
                                missing.append("FORGIVENESS_RECORD_UNRESOLVED:" + sha + ":" + path)
                            for run_id, row in values.items():
                                validated.append((path, run_id, row))
                        migration_path = root + "route_migrations/" + task + ".json"
                        if migration_path in available:
                            row = verified_migration(snapshot, task, record)
                            if row and type(row.get("source_run_id")) is int and row["source_run_id"] > 0:
                                validated.append((migration_path, row["source_run_id"], {
                                    "proposal_commit_sha": row["proposal_commit_sha"],
                                    "task_pack_sha256": row["legacy_task_pack_sha256"]}))
                            else:
                                missing.append("FORGIVENESS_RECORD_UNRESOLVED:" + sha + ":" + migration_path)
                        for path in git("ls-tree", "-r", "--name-only", sha, "--", per_run).splitlines():
                            if not re.fullmatch(re.escape(per_run) + r"[1-9][0-9]*[.]json", path):
                                continue
                            data = tree_blob(ROOT, sha, path)
                            if len(data) > 4096:
                                raise ValueError("DEFECT_RECORD_OVERSIZE")
                            row = decode(data)
                            history = git("rev-list", "--first-parent", sha).splitlines()
                            if row.get("current_control_sha") not in history or row.get("superseded_control_sha") not in history:
                                raise ValueError("DEFECT_CONTROL_HISTORY_UNRESOLVED")
                            values = _verified_preacceptance(ROOT, task, record, row)
                            if len(values) != 1 or str(next(iter(values))) != Path(path).stem:
                                missing.append("FORGIVENESS_RECORD_UNRESOLVED:" + sha + ":" + path)
                                continue
                            for run_id, item in values.items():
                                validated.append((path, run_id, item))
                        for path, run_id, row in validated:
                            record_commit = origins.get(path, "")
                            if not _SHA40.fullmatch(record_commit):
                                missing.append("FORGIVENESS_RECORD_ORIGIN_UNRESOLVED:" + path)
                                continue
                            merge = None
                            if api is not None:
                                try:
                                    merge = _merge_time(record_commit, api)
                                except _READ_ERRORS:
                                    missing.append("FORGIVENESS_PLATFORM_UNRESOLVED:" + record_commit)
                            key = (task, run_id, path, record_commit, row["proposal_commit_sha"], row["task_pack_sha256"])
                            found.setdefault(key, dict(row, task_id=task, run_id=run_id,
                                record_commit=record_commit, verification_snapshot=sha,
                                source_ref=path, run_ref=f"actions/runs/{run_id}",
                                status="HISTORICAL_AUTHORIZATION_RECORD_VERIFIED" if merge else
                                       "RECORD_CONTRACT_VERIFIED_PLATFORM_UNATTESTED",
                                platform_merge=merge))
                except _READ_ERRORS:
                    missing.append("FORGIVENESS_HISTORY_UNRESOLVED:" + task + ":" + sha)
    except _READ_ERRORS:
        missing.append("FORGIVENESS_HISTORY_UNRESOLVED")
    return list(found.values()), sorted(set(missing))


# F1.5: observational maintenance evidence only. The existing public defect
# records identify defects; they do not attest receipt by the canonical backlog.
_TRANSFER_MARKER = "LF_BACKLOG_TRANSFER_V1"
_BACKLOG_REF = "supabase://public.lf_backlog_errores_operativos/"


def _backlog_delegations(rev):
    """Use the existing governed project config at a trusted main revision.

    Configuration is the externally established trust input, never the
    statement of the receipt author. No delegate is installed by F1.5.
    """
    from pilot.config import project_config
    from pilot.audit.historical_evidence import tree_blob
    from pilot.orchestrator.request_finalize import decode
    if rev not in git("rev-list", "--first-parent", "refs/remotes/origin/main").splitlines():
        raise ValueError("TRANSFER_CONFIG_NOT_TRUSTED_MAIN")
    active = decode(tree_blob(ROOT, rev, project_config.ACTIVE_PROJECT_PATH))
    if (not isinstance(active, dict) or set(active) != {"schema_version", "project_id"}
            or active["schema_version"] != "LF_ACTIVE_PROJECT_V1"
            or not isinstance(active["project_id"], str)
            or not project_config.PROJECT_ID.fullmatch(active["project_id"])):
        raise ValueError("TRANSFER_CONFIG_UNRESOLVED")
    project = active["project_id"]
    cfg = project_config.validate(
        decode(tree_blob(ROOT, rev, project_config.CONFIG_DIR + "/" + project + ".json")),
        root=ROOT, project=project)
    return cfg.get("backlog_transfer_delegations", [])


def _backlog_defect(record, repo):
    path = record["source_ref"]
    task, run, commit = record["task_id"], record["run_id"], record["record_commit"]
    # A route migration is not necessarily a defect. Do not infer one from it.
    if not re.fullmatch(
            r"pilot/worker_v08/(?:examiner_defects|intake_defects|route_tool_defects)/"
            + re.escape(task) + r"(?:/[1-9][0-9]*)?[.]json", path):
        return None
    if (not _SHA40.fullmatch(commit) or type(run) is not int or run <= 0
            or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", task)):
        raise ValueError("DEFECT_IDENTITY_UNRESOLVED")
    identity = {"task_id": task, "run_id": run, "record_commit": commit,
                "origin_ref": f"https://github.com/{repo}/blob/{commit}/{path}",
                "proposal_commit_sha": record["proposal_commit_sha"],
                "task_pack_sha256": record["task_pack_sha256"]}
    if (not _SHA40.fullmatch(identity["proposal_commit_sha"])
            or not re.fullmatch(r"[0-9a-f]{64}", identity["task_pack_sha256"])):
        raise ValueError("DEFECT_IDENTITY_UNRESOLVED")
    return dict(identity, defect_id=hashlib.sha256(json.dumps(
        identity, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest())


def _backlog_receipt(comment, repo, p, exercise, defects, origin_times, delegates, start):
    from pilot.orchestrator.request_finalize import decode
    from pilot.orchestrator.request_lifecycle import _stamp
    number = int(p[4:])
    cid = comment["id"]
    url = f"https://github.com/{repo}/issues/{number}#issuecomment-{cid}"
    if (type(cid) is not int or cid <= 0 or comment.get("html_url") != url
            or comment.get("issue_url") != f"https://api.github.com/repos/{repo}/issues/{number}"):
        raise ValueError("PUBLICATION_REFERENCE_MISMATCH")
    published = _stamp(comment["created_at"])
    if comment["updated_at"] != comment["created_at"] or published < start:
        raise ValueError("PUBLICATION_EDITED_OR_OUTSIDE_EXERCISE")
    raw = comment["body"]
    if len(raw) > 8192 or not raw.startswith(_TRANSFER_MARKER + "\n"):
        raise ValueError("RECEIPT_FORMAT_INVALID")
    payload = decode(raw[len(_TRANSFER_MARKER) + 1:].encode("utf-8"))
    common = {"repository", "exercise_id", "defect", "status", "authority"}
    transfer = {"record_id", "error_key", "destination_ref", "readback_at", "readback_evidence"}
    if not isinstance(payload, dict) or payload.get("status") not in ("TRANSFER_PENDING", "TRANSFERRED"):
        raise ValueError("RECEIPT_FORMAT_INVALID")
    transferred = payload["status"] == "TRANSFERRED"
    if set(payload) != common | (transfer if transferred else set()):
        raise ValueError("RECEIPT_FORMAT_INVALID")
    if payload["repository"] != repo or payload["exercise_id"] != exercise:
        raise ValueError("EXERCISE_IDENTITY_MISMATCH")
    defect = payload["defect"]
    if not isinstance(defect, dict) or not isinstance(defect.get("defect_id"), str):
        raise ValueError("DEFECT_OR_ORIGIN_MISMATCH")
    expected_defect = defects.get(defect["defect_id"])
    if expected_defect is None or json.dumps(expected_defect, sort_keys=True) != json.dumps(defect, sort_keys=True):
        raise ValueError("DEFECT_OR_ORIGIN_MISMATCH")
    origin_time = origin_times.get(defect["defect_id"])
    if origin_time is None or published < origin_time:
        raise ValueError("DEFECT_ORIGIN_TIME_UNATTESTED")
    login, _ = _platform_actor(comment["user"])
    uid = comment["user"].get("id")
    if type(uid) is not int or payload["authority"] != "GOBERNANZA_LF":
        raise ValueError("ISSUER_AUTHORITY_UNATTESTED")
    candidates = [d for d in delegates if d["github_user_id"] == uid and d["github_login"] == login
                  and _stamp(d["valid_from"]) <= published
                  and (d["valid_until"] is None or published < _stamp(d["valid_until"]))]
    if len(candidates) != 1:
        raise ValueError("ISSUER_AUTHORITY_UNATTESTED")
    delegate = candidates[0]
    out = {"status": payload["status"], "publication_ref": url, "publication_id": cid,
           "published_at": comment["created_at"], "issuer": login, "issuer_id": uid,
           "authority_ref": delegate["delegation_ref"]}
    if transferred:
        rid, key = payload["record_id"], payload["error_key"]
        if (type(rid) is not int or rid <= 0 or not isinstance(key, str)
                or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", key)
                or payload["destination_ref"] != _BACKLOG_REF + str(rid)):
            raise ValueError("CANONICAL_DESTINATION_MISMATCH")
        readback = _stamp(payload["readback_at"])
        # The issuer attests the exact row readback in this unedited publication.
        # Do not fetch arbitrary URLs or claim that T0 queried the database.
        expected_readback = {"id": rid, "error_key": key, "evidencia_ref": defect["origin_ref"]}
        if (not start <= origin_time <= readback <= published
                or readback < _stamp(delegate["valid_from"])
                or json.dumps(payload["readback_evidence"], sort_keys=True)
                != json.dumps(expected_readback, sort_keys=True)):
            raise ValueError("READBACK_EVIDENCE_MISMATCH")
        out.update(record_id=rid, error_key=key, destination_ref=payload["destination_ref"],
                   readback_at=payload["readback_at"], readback_ref=url,
                   readback_evidence=expected_readback,
                   verification="AUTHORIZED_ATTESTATION_NOT_DIRECT_DB_READ")
    return defect["defect_id"], out


def _backlog_status(receipts, invalid):
    if invalid:
        return "UNKNOWN", "INVALID_OR_UNAUTHORIZED_CONSTANCIA"
    if not receipts:
        return "IDENTIFIED", "NO_TRANSFER_ATTESTATION_OBSERVED"
    transferred = [row for row in receipts if row["status"] == "TRANSFERRED"]
    if transferred:
        identities = {(row["record_id"], row["error_key"]) for row in transferred}
        earliest = min(row["published_at"] for row in transferred)
        if len(identities) != 1 or any(row["status"] == "TRANSFER_PENDING"
                                      and row["published_at"] >= earliest for row in receipts):
            return "UNKNOWN", "CONTRADICTORY_CONSTANCIAS"
        return "TRANSFERRED", None
    return "TRANSFER_PENDING", None


def _backlog_cross_conflicts(rows, groups):
    """R1: incompatible scalar readbacks of one canonical row at one instant.

    Only receipts already validated by _backlog_receipt enter this index.
    The canonical primary key, not the claimed error_key or publication ID,
    identifies the row; different readback instants are not collisions.
    """
    observations = {}
    for key, row in rows.items():
        for group in groups:
            for receipt in row[group]:
                if receipt["status"] == "TRANSFERRED":
                    observation = (receipt["record_id"], receipt["readback_at"])
                    observations.setdefault(observation, []).append((key, receipt))
    conflicts = {}
    for (record_id, readback_at), claims in sorted(observations.items()):
        affected = sorted({key for key, _ in claims})
        values = {json.dumps(receipt["readback_evidence"], sort_keys=True)
                  for _, receipt in claims}
        if len(affected) < 2 or len(values) < 2:
            continue
        conflict = {"reason": "CROSS_DEFECT_READBACK_CONFLICT",
                    "record_id": record_id, "readback_at": readback_at,
                    "claims": [{"defect_id": key, "publication_ref": receipt["publication_ref"],
                                "readback_evidence": receipt["readback_evidence"]}
                               for key, receipt in sorted(
                                   claims, key=lambda item: (item[0], item[1]["publication_id"]))]}
        for key in affected:
            conflicts.setdefault(key, []).append(conflict)
    return conflicts


def backlog_transfers(p, rev, freeze, terminal, forgiveness, api):
    """One bounded issue-comment read; no writes, no impact on T9 or metrics."""
    from pilot.orchestrator.pg06_baseline import REPO
    from pilot.orchestrator.request_lifecycle import _paged, _stamp
    from pilot.config.project_config import validate_backlog_transfer_delegations
    out = {"destination": _BACKLOG_REF.rstrip("/"), "authority": "GOBERNANZA_LF",
           "coverage": "UNKNOWN", "missing": [], "defects": [], "unmatched": [],
           "terminal_cutoff": None, "complete_defect_inventory_attested": False}
    known, origin_times = {}, {}
    for record in forgiveness:
        try:
            item = _backlog_defect(record, REPO)
            if item is not None:
                key = item["defect_id"]
                known[key] = item
                merge = record.get("platform_merge") or {}
                if merge.get("sha") == item["record_commit"]:
                    origin_times[key] = _stamp(merge.get("merged_at"))
        except _READ_ERRORS + (RecursionError,):
            out["missing"].append("DEFECT_IDENTITY_UNRESOLVED")
    rows = {key: dict(defect=item, identification="PUBLIC_DEFECT_RECORD",
                      status="UNKNOWN", reason="TRANSFER_SOURCE_UNAVAILABLE",
                      at_terminal="UNKNOWN", exercise_evidence=[], maintenance_evidence=[],
                      unbounded_evidence=[], invalid_publications=[],
                      observed_conflicts=[], terminal_conflicts=[])
            for key, item in sorted(known.items())}
    out["defects"] = list(rows.values())
    exercise = freeze.get("exercise_id")
    if (not re.fullmatch(r"req-[1-9][0-9]*", p)
            or not isinstance(exercise, str)
            or exercise != p + "@" + str(freeze.get("intake_merge_sha"))
            or not _SHA40.fullmatch(str(freeze.get("intake_merge_sha")))):
        out["missing"].append("EXERCISE_IDENTITY_UNATTESTED")
        for row in out["defects"]:
            row["reason"] = "EXERCISE_IDENTITY_UNATTESTED"
        return out
    times = terminal.get("times") or {}
    try:
        start = _stamp(times["intake"]["merged_at"])
    except _READ_ERRORS + (RecursionError,):
        out["missing"].append("EXERCISE_TIME_UNATTESTED")
        for row in out["defects"]:
            row["reason"] = "EXERCISE_TIME_UNATTESTED"
        return out
    cutoff = None
    if terminal.get("stage") in ("FAILED_FINAL", "CANCELLED_FINAL", "CHAIN_COMPLETE_VERIFIED"):
        try:
            decision = times["terminal_decision"]
            if decision["sha"] != freeze.get("exercise_end_sha"):
                raise ValueError("TERMINAL_CUTOFF_MISMATCH")
            cutoff = _stamp(decision["merged_at"])
            if cutoff < start:
                raise ValueError("TERMINAL_CUTOFF_MISMATCH")
            out["terminal_cutoff"] = decision["merged_at"]
        except _READ_ERRORS + (RecursionError,):
            cutoff = None
            out["missing"].append("TERMINAL_CUTOFF_UNATTESTED")
    try:
        delegates = validate_backlog_transfer_delegations(_backlog_delegations(rev))
    except _READ_ERRORS + (RecursionError,):
        delegates = []
        out["missing"].append("ISSUER_CONFIGURATION_UNAVAILABLE")
    if not delegates:
        out["missing"].append("ISSUER_DELEGATION_UNATTESTED")
    if api is None or (os.environ.get("GITHUB_REPOSITORY") not in (None, "", REPO)):
        out["missing"].append("TRANSFER_SOURCE_UNAVAILABLE")
        return out
    try:
        comments = _paged(api, f"issues/{int(p[4:])}/comments")
    except _READ_ERRORS + (RecursionError,):
        out["missing"].append("TRANSFER_SOURCE_UNAVAILABLE")
        return out
    out["coverage"] = "PARTIAL"  # bounded to the issue and known public defects
    for comment in comments:
        body = comment.get("body")
        if not isinstance(body, str) or not body.startswith(_TRANSFER_MARKER):
            continue
        # Extract only a possible association for invalid evidence, never
        # treat an untrusted payload as a new defect or authoritative identity.
        key = None
        try:
            from pilot.orchestrator.request_finalize import decode
            if len(body) <= 8192 and body.startswith(_TRANSFER_MARKER + "\n"):
                candidate = decode(body[len(_TRANSFER_MARKER) + 1:].encode("utf-8"))
                if isinstance(candidate, dict) and isinstance(candidate.get("defect"), dict):
                    possible = candidate["defect"].get("defect_id")
                    if isinstance(possible, str) and possible in known:
                        key = possible
            key, receipt = _backlog_receipt(comment, REPO, p, exercise, known, origin_times, delegates, start)
            published = _stamp(receipt["published_at"])
            group = ("exercise_evidence" if cutoff and published < cutoff else
                     "maintenance_evidence" if cutoff and published > cutoff else "unbounded_evidence")
            rows[key][group].append(receipt)
        except _READ_ERRORS + (RecursionError,) as exc:
            # Only our fixed reason codes are rendered; never copy arbitrary
            # third-party content or exception text into the report.
            reason = str(exc) if type(exc) is ValueError and str(exc) in {
                "PUBLICATION_REFERENCE_MISMATCH", "PUBLICATION_EDITED_OR_OUTSIDE_EXERCISE",
                "RECEIPT_FORMAT_INVALID", "EXERCISE_IDENTITY_MISMATCH",
                "DEFECT_OR_ORIGIN_MISMATCH", "DEFECT_ORIGIN_TIME_UNATTESTED", "ISSUER_AUTHORITY_UNATTESTED",
                "CANONICAL_DESTINATION_MISMATCH", "READBACK_EVIDENCE_MISMATCH"} else "RECEIPT_UNRESOLVED"
            invalid = {"publication_id": comment["id"], "status": "UNKNOWN", "reason": reason,
                       "terminal_relation": "UNATTESTED"}
            expected_url = f"https://github.com/{REPO}/issues/{int(p[4:])}#issuecomment-{comment['id']}"
            if comment.get("html_url") == expected_url:
                invalid["publication_ref"] = expected_url
                try:
                    published = _stamp(comment.get("created_at"))
                    invalid["terminal_relation"] = ("BEFORE" if cutoff and published < cutoff else
                                                    "AFTER" if cutoff and published > cutoff else "UNATTESTED")
                except _READ_ERRORS + (RecursionError,):
                    pass
            if key is not None:
                rows[key]["invalid_publications"].append(invalid)
            else:
                out["unmatched"].append(invalid)
    observed_conflicts = _backlog_cross_conflicts(
        rows, ("exercise_evidence", "maintenance_evidence", "unbounded_evidence"))
    terminal_conflicts = _backlog_cross_conflicts(rows, ("exercise_evidence",)) if cutoff else {}
    for key, row in rows.items():
        row["observed_conflicts"] = observed_conflicts.get(key, [])
        row["terminal_conflicts"] = terminal_conflicts.get(key, [])
        evidence = row["exercise_evidence"] + row["maintenance_evidence"] + row["unbounded_evidence"]
        # Identical claims preserve every publication reference but count as
        # one identity. Conflicting target IDs/keys are never resolved by latest.
        status, reason = _backlog_status(evidence, row["invalid_publications"])
        if row["observed_conflicts"]:
            status, reason = "UNKNOWN", "CROSS_DEFECT_READBACK_CONFLICT"
        row.update(status=status, reason=reason)
        if cutoff:
            invalid_before = [item for item in row["invalid_publications"]
                              if item["terminal_relation"] != "AFTER"]
            before, _ = _backlog_status(row["exercise_evidence"], invalid_before)
            # Unauthenticated evidence cannot establish historical status;
            # never let later maintenance rewrite it.
            row["at_terminal"] = before if row["exercise_evidence"] or invalid_before else "UNKNOWN"
            if row["terminal_conflicts"]:
                row.update(at_terminal="UNKNOWN", at_terminal_reason="CROSS_DEFECT_READBACK_CONFLICT")
    return out


class ReportTrace:
    """CHG-1114: one log line per phase of a request's report, with its time
    and its GitHub reads (``T9_PHASE:<request>:<phase>:<s>s:API_CALLS:<n>``).
    Observation only: the report is the same with or without it."""

    def __init__(self, request: str, emit=None):
        self.request, self.calls = request, 0
        self.emit = emit or (lambda line: print(line, flush=True))

    def wrap(self, reader):
        if reader is None:
            return None

        def counted(path):
            self.calls += 1
            return reader(path)
        return counted

    def phase(self, name: str):
        import contextlib
        import time

        @contextlib.contextmanager
        def timed():
            started, calls = time.monotonic(), self.calls
            try:
                yield
            finally:
                self.emit(f"T9_PHASE:{self.request}:{name}:{time.monotonic() - started:.1f}s"
                          f":API_CALLS:{self.calls - calls}")
        return timed()


def _untraced(_name):
    import contextlib
    return contextlib.nullcontext()


def report(p: str, rev: str = "HEAD", with_labels: bool = True, *,
           api=None, archive_reader=None, trace: ReportTrace | None = None) -> dict:
    if not SLUG.fullmatch(p):
        raise SystemExit("REQUEST_ID_INVALID")
    rev = git("rev-parse", "--verify", rev + "^{commit}").strip()
    if with_labels and api is None and (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")) and os.environ.get("GITHUB_REPOSITORY"):
        from pilot.orchestrator.request_lifecycle import github_issue_api
        from pilot.orchestrator.pg06_baseline import actions_archive
        api = github_issue_api
        archive_reader = actions_archive
    phase = _untraced
    if trace is not None:
        api, archive_reader, phase = trace.wrap(api), trace.wrap(archive_reader), trace.phase
    with phase("exercise_conditions"):
        freeze = exercise_conditions(p, rev, api=api, archive_reader=archive_reader)
    cutoff = freeze.get("exercise_end_sha", rev)
    historical = {x["task_id"] for x in freeze.get("historical_tasks", [])}
    historical.update(x["task_id"] for x in freeze.get("task_seals", []))
    with phase("git_history"):
        data = collect(p, cutoff, historical, freeze=freeze)
    with phase("forgiveness"):
        forgiveness, forgiveness_missing = _forgiveness_history(p, freeze, cutoff, api) if historical else ([], [])
    with phase("terminal_projection"):
        terminal = terminal_projection(p, rev, freeze, api)
    terminal["forgiveness_history"] = forgiveness
    terminal["missing"].extend(forgiveness_missing)
    for event in terminal["recovery_history"]:
        event["run_refs"] = sorted({f"actions/runs/{run_id}" for row in event.get("records") or []
                                    for run_id in row["original_run_ids"] + row["forgiven_run_ids"]})
    for row in terminal["lots"]:
        if row.get("merge_sha"):
            row["merge_ref"] = "commits/" + row["merge_sha"]
        if row.get("effective_exhaustion"):
            proof = row["effective_exhaustion"]
            row["run_refs"] = [f"actions/runs/{run_id}" for run_id in proof["original_run_ids"] + proof["run_ids"]]
    labels, runs, prs = [], [], []
    missing = list(data["missing"])
    scope_limitations = ["GLOBAL_SWEEPS_AND_EXTERNAL_INTERVENTIONS_NOT_EXHAUSTIVELY_ATTRIBUTABLE"]
    missing.extend(x for x in freeze.get("missing", [])
                   if x.startswith("F1C_TERMINAL_") or "TASK_NOT_YET_REGISTERED" in x
                   or "PROVENANCE_UNRESOLVED" in x)
    times = terminal["times"]
    if with_labels and api is not None and times:
        from pilot.orchestrator.request_lifecycle import _stamp
        start = _stamp(times["issue_created_at"])
        end = _stamp(times["observed_end"]["merged_at"])
        try:
            with phase("pull_requests"):
                prs, pr_missing = prs_in_scope(p, data, cutoff, api, start, end)
            missing.extend(pr_missing)
            with phase("label_events"):
                labels = label_events(prs, api=api, start=start, end=end, request_issue=int(p[4:]))
            with phase("actions_history"):
                runs, run_missing = actions_history(p, data, prs, freeze, api, archive_reader, start, end)
            missing.extend(run_missing)
        except _READ_ERRORS:
            missing.append("PLATFORM_INTERVENTION_SCOPE_UNRESOLVED")
    else:
        missing.append("PLATFORM_INTERVENTIONS_NOT_OBSERVED")
    missing.extend(x["code"] for x in labels if x.get("verdict") == "UNKNOWN")
    # Keep verified policy records independently from observations of proofs.
    # A match annotates the evidence, never changes the effective budget.
    for task in terminal["historical_tasks"]:
        task["run_refs"] = sorted({row["source_ref"] for row in runs if row.get("task") == task["task_id"]
                                   and row.get("attribution") == "REQUEST_LINKED"})
        task["pr_refs"] = sorted({row["source_ref"] for row in prs if row.get("task") == task["task_id"]})
    for record in forgiveness:
        matching = [row for row in runs if row.get("run_id") == record["run_id"]
                    and row.get("task") == record["task_id"] and row.get("conclusion") == "failure"
                    and row.get("task_pack_sha256") == record["task_pack_sha256"]
                    and row.get("proposal_commit_sha") == record["proposal_commit_sha"]]
        record["run_corroboration"] = "PUBLIC_RECEIPT_MATCH" if len(matching) == 1 else "UNATTESTED"
    # No causal relationship to global sweeps, external chat, or tooling-only
    # commits is inferred merely from overlap in time.
    if not times:
        missing.append("INTERVENTION_TIME_WINDOW_UNATTESTED")
    interventions = [r for r in data["rows"] + labels + runs if r.get("verdict") == "INTERVENTION"]
    execution = [interval for row in runs for interval in row.get("execution_intervals", [])]
    waits = [row["wait_interval"] for row in runs if row.get("wait_interval") is not None]
    execution_metrics = {"observed_execution_union_seconds": _union_seconds(
                            [(x["start"], x["end"]) for x in execution]),
                         "observed_wait_union_seconds": _union_seconds(waits),
                         "total_execution_seconds": None, "total_wait_seconds": None,
                         "human_active_seconds": None,
                         "status": "PARTIAL" if execution or waits else "UNATTESTED",
                         "missing": sorted(set(missing + [reason for row in runs for reason in row.get("time_missing", [])] +
                            ["GLOBAL_AND_EXTERNAL_TIME_UNATTESTED", "HUMAN_ACTIVE_TIME_UNMEASURED"]))}
    summary: dict[str, list[str]] = {}
    for r in interventions:
        summary.setdefault(r["code"], [])
        key = r.get("path") or r.get("source_ref") or f"PR #{r.get('pr')}"
        if key not in summary[r["code"]]:
            summary[r["code"]].append(key)
    native = [row for row in runs if row["workflow"] == "worker-native.yml"]
    cost_missing = [{"source_ref": row["source_ref"], "reason": row.get("missing", "COST_UNATTESTED")}
                    for row in native if row.get("incremental_api_usd") is None]
    native_observed = sum(row.get("incremental_api_usd") == 0 for row in native)
    costs = {"native_incremental_api_usd": 0 if native and not cost_missing and not missing else None,
             "observed_native_incremental_api_usd": 0 if native_observed else None,
             "native_receipts_observed": native_observed,
             "missing_native_cost_refs": cost_missing,
             "subscription_usd": None, "exercise_total_usd": None,
             "status": "PARTIAL" if native else "UNATTESTED"}
    with phase("backlog_transfers"):
        transfers = backlog_transfers(p, rev, freeze, terminal, forgiveness, api)
    return {
        "schema_version": "LF_INTERVENTION_REPORT_V1",
        "request_id": p, "revision": rev, "exercise_conditions": freeze,
        "exercise_revision": cutoff, "terminal": terminal,
        "backlog_transfers": transfers,
        "tasks": data["tasks"],
        "intervencion_manual": "SI" if interventions else "UNKNOWN",
        "intervention_count": None,
        "bounded_source_count": len(interventions) if not missing else None,
        "intervention_scope_limitations": scope_limitations,
        "observed_intervention_count": len(interventions),
        "intervention_missing": sorted(set(missing)),
        "by_code": {k: sorted(v) for k, v in sorted(summary.items())},
        "label_events": labels, "actions_history": runs, "costs": costs,
        "pr_history": prs, "execution_metrics": execution_metrics,
        "finding_units": {"git": "commit/path author metadata", "events": "platform event id",
                          "runs": "run id / attempt; not a physical person or total actions"},
        "rows": data["rows"],
        "notes": ["PAULO_O_GPT: Paulo y GPT comparten identidad de GitHub; no se distinguen.",
                  "ALLOWED_HUMAN, CONSTRUCTOR_EXPECTED y EXAMINER_EXPECTED no cuentan como intervención.",
                  "Los hallazgos de aprobación prevista se separan de los actos operativos; no todo acto humano es un rescate.",
                  "Autor Git y cuenta de plataforma son metadatos distintos; no prueban una persona física.",
                  "Los hallazgos commit/ruta, evento e intento no son unidades equivalentes de acciones humanas.",
                  "Los eventos externos, sweeps globales y mantenimiento sin vínculo causal no se atribuyen por coincidencia temporal.",
                  "Los costes nativos observados son incrementales; no acreditan suscripción, consumo externo ni factura.",
                  "El historial de proofs es observacional; no sustituye el presupuesto efectivo gobernado."],
    }


def markdown(r: dict) -> str:
    count = r["intervention_count"]
    detail = (f"{count} hallazgos" if count is not None else
              f"total no acreditado; {r.get('observed_intervention_count', 0)} hallazgos observados")
    lines = [f"# Informe de intervenciones — `{r['request_id']}`", "",
             f"**INTERVENCION_MANUAL: {r['intervencion_manual']}** ({detail}) "
             f"· revisión `{r['revision'][:12]}` · tareas: {', '.join(r['tasks']) or '—'}", ""]
    freeze = r.get("exercise_conditions")
    if freeze is not None:
        lines += ["## Condiciones del ejercicio (F1.C)", "",
                  f"**{freeze['status']}** — no constituye certificación autónoma.", "",
                  f"Intake: `{freeze.get('intake_merge_sha', 'NO_ACREDITADO')}`",
                  f"Baseline Git: `{freeze.get('baseline_head_sha', 'NO_ACREDITADO')}`",
                  f"Árbol baseline: `{freeze.get('baseline_tree_sha', 'NO_ACREDITADO')}`",
                  f"Versión de ruta: `{freeze.get('route_sha256', 'NO_ACREDITADA')}`",
                  f"PG06: {freeze.get('pg06_baseline_status', 'NO_ACREDITADO')}", ""]
        for path, digest in sorted(freeze.get("request_input_sha256", {}).items()):
            lines.append(f"- Entrada `{path}`: `{digest}`")
        for path, item in sorted(freeze.get("generated_inputs", {}).items()):
            lines.append(f"- Entrada generada `{path}` @ `{item['commit']}`: `{item['sha256']}`")
        for path, policy in sorted(freeze.get("initial_scoped_policies", {}).items()):
            lines.append(f"- Política inicial `{path}`: " + json.dumps(policy, sort_keys=True, ensure_ascii=True))
        for seal in freeze.get("task_seals", []):
            lines.append("- Sello de tarea: " + json.dumps(seal, sort_keys=True, ensure_ascii=True))
        lines.append("PG06 receipts: " + freeze.get("pg06_receipt_status", "NO_ACREDITADOS"))
        s0=freeze.get("pg06_s0_inventory", {})
        lines.append("- S0 inventario CI: " + s0.get("status","NOT_ATTESTED"))
        for attempt in s0.get("attempts",[]):
            lines.append(f"  - Run {attempt['run_id']} / intento {attempt['run_attempt']}: {attempt['status']}")
        for plan in freeze.get("pg06_plan_history",[]):
            lines.append("- Plan: " + json.dumps({k:v for k,v in plan.items() if k!="s1_readback"},sort_keys=True,ensure_ascii=True))
            inv=plan.get("s1_readback",{})
            lines.append("  - S1 readback: " + inv.get("status","NOT_ATTESTED"))
            for attempt in inv.get("original",{}).get("attempts",[]):
                lines.append(f"  - Run {attempt['run_id']} / intento {attempt['run_attempt']}: {attempt['status']}")
        for receipt in freeze.get("pg06_command_receipts", []):
            lines.append("- Recibos CI por lote: " + json.dumps(receipt, sort_keys=True, ensure_ascii=True))
        for baseline in freeze.get("pg06_candidates", []):
            lines.append("- PG06-C4: " + json.dumps(baseline, sort_keys=True, ensure_ascii=True))
        for item in freeze["drift"]:
            lines.append("- Drift en `" + item["commit"] + "`: " + ", ".join("`"+p+"`" for p in item["paths"]))
        for reason in freeze["missing"]:
            lines.append("- Evidencia pendiente: " + reason)
        lines.append("")
    terminal = r.get("terminal")
    if terminal is not None:
        lines += ["## Resultado y cobertura terminal (F1.D)", "",
                  "Resultado: " + terminal["stage"],
                  "Estado observado: " + str(terminal["observed_stage"]),
                  "Lotes planificados / integrados: " + str(terminal["planned_count"]) + " / " +
                  str(terminal["integrated_count"]), ""]
        lines.append("Identidad y objetivo: " + json.dumps({"exercise_id": terminal["exercise_id"],
                     "objective": terminal["objective"]}, ensure_ascii=True, sort_keys=True))
        for lot in terminal["lots"]:
            lines.append("- Lote: " + json.dumps(lot, ensure_ascii=True, sort_keys=True))
        for key in ("historical_lots", "historical_tasks", "recovery_history", "forgiveness_history"):
            for row in terminal[key]:
                lines.append("- " + key + ": " + json.dumps(row, ensure_ascii=True, sort_keys=True))
        lines += ["H_REPORT SHA-256: " + str(terminal["report_sha256"]),
                  "Presupuesto efectivo terminal (si existe): " +
                  json.dumps(terminal["exhaustion"], ensure_ascii=True, sort_keys=True),
                  "Tiempos (segundos de calendario, no suma de tiempos de cómputo): " +
                  json.dumps(terminal["times"], ensure_ascii=True, sort_keys=True), ""]
        for reason in terminal["missing"]:
            lines.append("- Evidencia terminal pendiente: " + reason)
        lines += ["", "## Intervenciones y ejecuciones acreditables", "",
                  "Hallazgos observados: " + str(r["observed_intervention_count"]),
                  "Total de hallazgos: " + str(r["intervention_count"]), ""]
        for event in r["pr_history"] + r["label_events"] + r["actions_history"]:
            lines.append("- " + json.dumps(event, ensure_ascii=True, sort_keys=True))
        lines.append("Intervalos observados (unión, no suma; totales no acreditados): " +
                     json.dumps(r["execution_metrics"], ensure_ascii=True, sort_keys=True))
        for row in r["rows"]:
            if row["verdict"] in ("INTERVENTION", "OBSERVED_SHARED"):
                lines.append("- Git: " + json.dumps(row, ensure_ascii=True, sort_keys=True))
        for reason in r["intervention_scope_limitations"]:
            lines.append("- Límite de cobertura: " + reason)
        for reason in r["intervention_missing"]:
            lines.append("- Cobertura de intervención pendiente: " + reason)
        lines += ["", "## Costes", "",
                  json.dumps(r["costs"], ensure_ascii=True, sort_keys=True), "",
                  "null / None significa no acreditado; no equivale a cero.", ""]
    transfers = r.get("backlog_transfers")
    if transfers is not None:
        lines += ["## Defectos y transferencias al backlog independiente (F1.5)", "",
                  "Proyección observacional; TRANSFERRED acredita una constancia autorizada, "
                  "no una consulta de T0 a Supabase. No modifica el resultado ni los recuentos.", "",
                  "Cobertura: " + transfers["coverage"] + " (inventario completo no acreditado).",
                  "Destino: " + transfers["destination"],
                  "Límite terminal: " + str(transfers["terminal_cutoff"]), ""]
        for row in transfers["defects"]:
            lines.append("- Defecto: " + json.dumps(
                {k: v for k, v in row.items() if k not in
                 ("exercise_evidence", "maintenance_evidence", "unbounded_evidence", "invalid_publications",
                  "observed_conflicts", "terminal_conflicts")},
                sort_keys=True, ensure_ascii=True))
            for conflict in row.get("terminal_conflicts", []):
                lines.append("  - Contradicción histórica entre defectos: " + json.dumps(
                    conflict, sort_keys=True, ensure_ascii=True))
            for receipt in row["exercise_evidence"]:
                lines.append("  - Evidencia anterior al límite: " + json.dumps(
                    receipt, sort_keys=True, ensure_ascii=True))
            for receipt in row["unbounded_evidence"]:
                lines.append("  - Evidencia sin ubicación terminal acreditada: " + json.dumps(
                    receipt, sort_keys=True, ensure_ascii=True))
            for invalid in row["invalid_publications"]:
                if invalid["terminal_relation"] != "AFTER":
                    lines.append("  - Constancia no acreditada: " + json.dumps(
                        invalid, sort_keys=True, ensure_ascii=True))
        lines += ["", "### Mantenimiento posterior al límite terminal (separado)", ""]
        for row in transfers["defects"]:
            for receipt in row["maintenance_evidence"]:
                lines.append("- " + row["defect"]["defect_id"] + ": " + json.dumps(
                    receipt, sort_keys=True, ensure_ascii=True))
            for invalid in row["invalid_publications"]:
                if invalid["terminal_relation"] == "AFTER":
                    lines.append("- Constancia posterior no acreditada: " + json.dumps(
                        invalid, sort_keys=True, ensure_ascii=True))
        lines += ["", "### Contradicciones de evidencia observada (no reescriben el corte)", ""]
        for row in transfers["defects"]:
            for conflict in row.get("observed_conflicts", []):
                lines.append("- " + row["defect"]["defect_id"] + ": " + json.dumps(
                    conflict, sort_keys=True, ensure_ascii=True))
        lines += ["", "### Cobertura y constancias no vinculadas", ""]
        for receipt in transfers["unmatched"]:
            lines.append("- Constancia no vinculada: " + json.dumps(
                receipt, sort_keys=True, ensure_ascii=True))
        for reason in transfers["missing"]:
            lines.append("- Cobertura pendiente: " + reason)
        lines.append("")
    if r["by_code"]:
        lines += ["| Código | Rutas / PR |", "|---|---|"]
        for code, paths in r["by_code"].items():
            lines.append(f"| `{code}` | {'<br>'.join('`'+x+'`' for x in paths)} |")
        lines.append("")
    auto = sum(1 for x in r["rows"] if x["verdict"] == "AUTOMATIC")
    tool = sorted({x["path"] for x in r["rows"] if x["verdict"] == "TOOLING"})
    exam = sum(1 for x in r["rows"] if x["verdict"] == "EXAMINER_EXPECTED")
    lines += [f"Automático: {auto} · Examinador (previsto): {exam} · Pedido (previsto): "
              f"{sum(1 for x in r['rows'] if x['verdict'] == 'ALLOWED_HUMAN')}", ""]
    if tool:
        lines += ["Cambios de herramientas de la ruta hechos durante el pedido (no cuentan): "
                  + ", ".join("`" + x + "`" for x in tool), ""]
    lines += ["> " + n for n in r["notes"]]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    choice = ap.add_mutually_exclusive_group(required=True)
    choice.add_argument("--request")
    choice.add_argument("--prepare-terminal-reports", type=Path)
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--no-labels", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--markdown")
    a = ap.parse_args()
    if a.prepare_terminal_reports is not None:
        # Read-only entrypoint: the existing F1.B preparation function,
        # never the administrative close action. The caller job has read-only
        # permissions and publishes the same reports artifact as before.
        from pilot.orchestrator.request_finalize import prepare
        prepare(a.prepare_terminal_reports)
        return 0
    r = report(a.request, a.rev, not a.no_labels)
    raw = json.dumps(r, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if a.out:
        Path(a.out).write_text(raw, encoding="utf-8")
    if a.markdown:
        Path(a.markdown).write_text(markdown(r), encoding="utf-8")
    print(json.dumps({"request_id": r["request_id"], "intervencion_manual": r["intervencion_manual"],
                      "by_code": {k: len(v) for k, v in r["by_code"].items()}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
