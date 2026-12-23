#!/usr/bin/env python3
"""F4.3 (CHG-0791): request memory, derived mechanically from public markers.

Problem: between attempts of one request the builder (GPT) does not see what
happened in the previous attempt. This module derives, from the route's own
public markers on the request Issue only, what each attempt did, and renders
``memoria_pedido.md`` for a variant or successor of the same task.

Inputs (never anything else):
* comments of the request Issue ``req-N`` written by the Actions bot (``route_identity.ACTIONS_BOT``),
  read with the shared M3 reader (``request_lifecycle.github_issue_api``), and
  validated exactly as their consumers do (B3/M2: canonical re-render):
  ``LF_S2_VERDICT``/``LF_S2_DATA`` (``native_s2_signal.parse_verdict``),
  ``LF_S2_LOT_VERDICT`` (``parse_lot``) and ``LF_NATIVE_VISIBLE_FEEDBACK``
  (``parse_visible`` below, on ``native_feedback_delivery.parse_feedback``);
* committed request artifacts: ``chain_plan.json`` (which tasks belong to the
  request), the native registration (base) and ``reglas_negocio.json``.

Privacy (owner, 02/12, decision 4; S2 privacy test): it never opens
``pilot/holdouts/`` nor ``claude_meta/``; it copies only command NAMES of
failed visible commands, never their output, exit codes, the signal map,
cases or timings. Only data of the same request; memoria_pedido.md carries
only the same task's family.

Validity: each entry is bound to the hash of its rule text in
``reglas_negocio.json`` and to its base. If the rule changed, or the base diff
touches the lot's paths, the entry is HISTORICA (with its reason) and is never
presented as an obligation. The task's card and the current rule always rule.

CHG-1034: a verdict that names other failed obligations of the same run
(``other_obligations``) adds them to its entry, each bound to the hash of its
own rule; only those whose rule is unchanged are presented, and only in a
VIGENTE entry. An entry without them keeps its bytes.
"""
from __future__ import annotations
# Direct-script entrypoint: resolve the trusted repository root from this file.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path, product_top_dirs

import argparse
from fnmatch import fnmatch
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

ROOT = Path(__file__).resolve().parents[2]
WORKER = ROOT / "pilot" / "worker_v08"
SCHEMA = "LF_REQUEST_MEMORY_V1"
BOT = route_identity.ACTIONS_BOT
REQUEST = re.compile(r"req-([1-9][0-9]{0,6})\Z")
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SUFFIX = r"(?:[2-9]|[1-9][0-9]+)"
VISIBLE_FIRST = re.compile(
    r"<!-- LF_NATIVE_VISIBLE_FEEDBACK:([a-z][a-z0-9_-]{0,31}):([0-9a-f]{40}):([1-3]) -->\Z")
RESULT_LINE = re.compile(r"\*\*Resultado:\*\* (PASS|FAIL|BLOCKED_OR_FAILED)\Z")
COMMAND_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}\Z")
MAX_MARKDOWN = 16_000
MAX_LISTED_PATHS = 20
VIGENTE, HISTORICA = "VIGENTE", "HISTORICA"
REGLA_CAMBIADA, BASE_TOCA_EL_LOTE, BASE_NO_COMPARABLE = (
    "REGLA_CAMBIADA", "BASE_TOCA_EL_LOTE", "BASE_NO_COMPARABLE")


def canonical(value) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
            + "\n").encode("utf-8")


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _worker_modules():
    if str(WORKER) not in sys.path:
        sys.path.insert(0, str(WORKER))
    import native_s2_signal
    import native_feedback_delivery
    return native_s2_signal, native_feedback_delivery


# ---------------------------------------------------------------------------
# Markers (bot author + canonical re-render, as their own consumers do)
# ---------------------------------------------------------------------------
def _trusted(comment) -> bool:
    return (isinstance(comment, dict) and (comment.get("user") or {}).get("login") == BOT
            and type(comment.get("id")) is int)


def render_visible(task: str, sha: str, attempt: int, result: str, feedback: dict) -> str:
    """Byte-for-byte the body native_feedback_delivery.publish posts (no replay key)."""
    return ("<!-- LF_NATIVE_VISIBLE_FEEDBACK:" + task + ":" + sha + ":" + str(attempt) + " -->"
            + "\nFeedback visible del Worker nativo (sin examen oculto).\n\n"
            + "**Tarea:** `" + task + "`\n"
            + "**Intento:** " + str(attempt) + "/3\n"
            + "**SHA de propuesta:** `" + sha + "`\n"
            + "**Resultado:** " + result + "\n"
            + "**Feedback visible (public/feedback.json):**\n"
            + "```json\n" + json.dumps(feedback, ensure_ascii=False, sort_keys=True, indent=2)
            + "\n```")


def parse_visible(comment) -> dict | None:
    """A canonical visible-feedback comment, reduced to what memory may keep."""
    if not _trusted(comment):
        return None
    body = str(comment.get("body") or "")
    lines = body.split("\n")
    first = VISIBLE_FIRST.fullmatch(lines[0]) if lines else None
    if not first or len(lines) < 9:
        return None
    task, sha, attempt = first.group(1), first.group(2), int(first.group(3))
    result = RESULT_LINE.fullmatch(lines[6])
    start = body.find("\n```json\n")
    if not result or start < 0 or not body.endswith("\n```"):
        return None
    raw = body[start + len("\n```json\n"):-len("\n```")]
    _, delivery = _worker_modules()
    try:
        feedback = delivery.parse_feedback(raw.encode("utf-8"), attempt)
    except Exception:
        return None
    if body != render_visible(task, sha, attempt, result.group(1), feedback):
        return None
    failed = sorted({c["name"] if isinstance(c.get("name"), str) and COMMAND_NAME.fullmatch(c["name"])
                     else "<nombre-no-valido>"
                     for c in feedback["commands"] if c.get("status") == "FAIL"})
    return {"task": task, "proposal_sha": sha, "attempt": attempt,
            "result": result.group(1), "visible_failed": failed}


# ---------------------------------------------------------------------------
# Request scope
# ---------------------------------------------------------------------------
def request_originals(root: Path, request: str) -> dict[str, str]:
    """{lot_id: original task} from the request's committed chain plan."""
    plan = storage_path("requests_root", root=root) / request / "chain_plan.json"
    if plan.is_symlink() or not plan.is_file():
        return {}
    try:
        rows = json.loads(plan.read_text("utf-8")).get("bindings", [])
    except (ValueError, OSError, AttributeError):
        return {}
    return {r["lot_id"]: r["task_name"] for r in rows
            if isinstance(r, dict) and isinstance(r.get("lot_id"), str)
            and isinstance(r.get("task_name"), str) and TASK.fullmatch(r["task_name"])}


def in_family(original: str, task: str) -> bool:
    return task == original or re.fullmatch(re.escape(original) + SUFFIX, task) is not None


def family_of(originals: dict[str, str], task: str) -> str | None:
    hits = {o for o in originals.values() if in_family(o, task)}
    # The longest original wins (req1005frontend2 vs a hypothetical req1005frontend);
    # an exact match always wins.
    if task in hits:
        return task
    return max(hits, key=len) if hits else None


# ---------------------------------------------------------------------------
# Binding of an entry: rule text hash and base
# ---------------------------------------------------------------------------
def rule_hashes(raw: bytes | None) -> dict[str, str]:
    """{"*": all requirements, "REQ-...": one requirement} over the rule TEXT."""
    if raw is None:
        return {}
    try:
        document = json.loads(raw)
        requirements = document["requirements"]
        texts = [{k: r.get(k) for k in ("requirement_id", "outcome", "acceptance_checks", "rules")}
                 for r in requirements if isinstance(r, dict)]
    except (ValueError, KeyError, TypeError):
        return {}
    texts.sort(key=lambda r: str(r.get("requirement_id")))
    hashes = {"*": digest(canonical(texts))}
    for text in texts:
        if isinstance(text.get("requirement_id"), str):
            hashes[text["requirement_id"]] = digest(canonical(text))
    return hashes


def rule_scope(obligation) -> str:
    if isinstance(obligation, str) and obligation.startswith("REQ-"):
        return obligation
    return "*"


def committed_rules(root: Path, task: str) -> bytes | None:
    file = root / ".lf" / "worker-context" / task / "reglas_negocio.json"
    if file.is_symlink() or not file.is_file():
        return None
    return file.read_bytes()


def committed_base(root: Path, task: str) -> str | None:
    file = storage_path("registrations_root", task + ".json", root=root)
    if file.is_symlink() or not file.is_file():
        return None
    try:
        base = json.loads(file.read_text("utf-8"))["task_spec"]["base_head_sha"]
    except (ValueError, KeyError, TypeError, OSError):
        return None
    return base if isinstance(base, str) and SHA40.fullmatch(base) else None


# ---------------------------------------------------------------------------
# request_memory.json
# ---------------------------------------------------------------------------
def build(root: Path, request: str, comments: list) -> dict:
    """Pure over (committed files, comments): the request memory document."""
    match = REQUEST.fullmatch(request)
    if not match:
        raise ValueError("REQUEST_MEMORY_REQUEST_INVALID")
    s2, _ = _worker_modules()
    originals = request_originals(root, request)
    trusted = [c for c in comments if _trusted(c)]
    verdicts: dict[int, tuple[dict, int]] = {}
    conflicts: set[int] = set()
    feedback: dict[tuple, tuple[dict, int]] = {}
    feedback_conflicts: set[tuple] = set()
    lots = {}
    for comment in sorted(trusted, key=lambda c: c["id"]):
        value = s2.parse_verdict(comment)
        if value is not None:
            if family_of(originals, value["task"]) is None:
                continue  # never another request's task
            seen = verdicts.setdefault(value["run_id"], (value, comment["id"]))
            if seen[0] != value:
                conflicts.add(value["run_id"])
            continue
        visible = parse_visible(comment)
        if visible is not None:
            if family_of(originals, visible["task"]) is None:
                continue
            key = (visible["task"], visible["proposal_sha"], visible["attempt"])
            seen = feedback.setdefault(key, (visible, comment["id"]))
            if seen[0] != visible:
                feedback_conflicts.add(key)
            continue
        lot = s2.parse_lot(comment)
        if lot is not None and family_of(originals, lot["task"]) is not None:
            lots[(lot["task"], lot["outcome"], lot["evidence"])] = (
                {"task": lot["task"], "outcome": lot["outcome"], "evidence": lot["evidence"],
                 "completeness": lot["completeness"]}, comment["id"])
    attempts = []
    used_feedback = set()
    for run_id, (value, comment_id) in verdicts.items():
        if run_id in conflicts:
            continue
        key = (value["task"], value["proposal_sha"], value["attempt"])
        visible, visible_id = (feedback.get(key) if key not in feedback_conflicts else None) or (None, None)
        if visible is not None:
            used_feedback.add(key)
        attempts.append(_entry(root, value["task"], value["attempt"], value["proposal_sha"],
                               run_id, value, visible, [comment_id] + ([visible_id] if visible_id else [])))
    for key, (visible, visible_id) in feedback.items():
        if key in used_feedback or key in feedback_conflicts:
            continue
        attempts.append(_entry(root, key[0], key[2], key[1], None, None, visible, [visible_id]))
    attempts.sort(key=lambda e: (e["task"], e["attempt"], e["run_id"] or 0, e["proposal_sha"]))
    lot_rows = sorted(lots.values(), key=lambda x: (x[0]["task"], x[0]["outcome"], x[0]["evidence"]))
    ids = sorted({i for e in attempts for i in e["source_comment_ids"]} | {i for _, i in lot_rows})
    return {"schema_version": SCHEMA, "request": request, "issue": int(match.group(1)),
            "attempts": attempts, "lot_verdicts": [row for row, _ in lot_rows],
            "conflicting_run_ids": sorted(conflicts),
            "source_comment_ids": ids,
            "source_run_ids": sorted(e["run_id"] for e in attempts if e["run_id"] is not None)}


def _entry(root: Path, task: str, attempt: int, sha: str, run_id, verdict, visible,
           comment_ids: list[int]) -> dict:
    obligation = verdict.get("obligation") if verdict else None
    scope = rule_scope(obligation)
    hashes = rule_hashes(committed_rules(root, task))
    rule = hashes.get(scope)
    others = (verdict.get("other_obligations") or []) if verdict else []
    if visible is not None:
        result = visible["result"]
    elif verdict is None:
        result = "DESCONOCIDO"
    else:
        result = {"NINGUNO": "PASS", "DEFECTO_PROPUESTA": "FAIL"}.get(
            verdict["defect_type"], verdict["defect_type"])
    return {"task": task, "attempt": attempt, "proposal_sha": sha, "run_id": run_id,
            "defect_type": verdict["defect_type"] if verdict else None,
            "charged": verdict["charged"] if verdict else None,
            "route_phase": verdict["route_phase"] if verdict else None,
            "obligation": obligation,
            "visible_failed": visible["visible_failed"] if visible else [],
            "result": result,
            "base_head_sha": committed_base(root, task),
            "rule_scope": scope, "rule_sha256": rule,
            "source_comment_ids": sorted(comment_ids),
            **({"other_obligations": [{"obligation": o, "rule_scope": rule_scope(o),
                                       "rule_sha256": hashes.get(rule_scope(o))}
                                      for o in others]} if others else {})}


# ---------------------------------------------------------------------------
# memoria_pedido.md
# ---------------------------------------------------------------------------
def git_changed_since(root: Path, target_base: str):
    """changed(entry_base) -> set of paths, or None when not comparable."""
    cache: dict[str, set[str] | None] = {}

    def changed(base: str | None):
        if not isinstance(base, str) or not SHA40.fullmatch(base) or not SHA40.fullmatch(target_base):
            return None
        if base not in cache:
            try:
                subprocess.run(["git", "-C", str(root), "merge-base", "--is-ancestor", base, target_base],
                               check=True, capture_output=True, timeout=30)
                out = subprocess.run(["git", "-C", str(root), "diff", "--name-only", base, target_base],
                                     check=True, capture_output=True, text=True, timeout=60).stdout
                cache[base] = {line for line in out.splitlines() if line}
            except (subprocess.CalledProcessError, OSError, subprocess.TimeoutExpired):
                cache[base] = None
        return cache[base]
    return changed


def meaningful_patterns(spec: dict) -> list[str]:
    """Same lot paths registration_variant compares (t4_admission)."""
    patterns = set(p for p in spec.get("write_path_patterns", []) if isinstance(p, str))
    patterns.update(p for p in spec.get("context_path_patterns", []) if isinstance(p, str))
    patterns.update(p for p in spec.get("protected_path_patterns", [])
                    if isinstance(p, str) and p.startswith(product_top_dirs()))
    return sorted(patterns)


def validity(entry: dict, target_rules: dict[str, str], patterns: list[str], changed) -> tuple[str, str | None, list[str]]:
    if entry["rule_sha256"] != target_rules.get(entry["rule_scope"]):
        return HISTORICA, REGLA_CAMBIADA, []
    paths = changed(entry["base_head_sha"])
    if paths is None:
        return HISTORICA, BASE_NO_COMPARABLE, []
    touched = sorted(p for p in paths if any(fnmatch(p, pattern) for pattern in patterns))
    if touched:
        return HISTORICA, BASE_TOCA_EL_LOTE, touched
    return VIGENTE, None, []


def render(document: dict, *, target_task: str, original: str, target_rules_raw: bytes | None,
           target_spec: dict, changed) -> bytes | None:
    """memoria_pedido.md for a variant/successor; None when nothing to say."""
    entries = [e for e in document["attempts"] if in_family(original, e["task"])
               and e["task"] != target_task]
    if not entries:
        return None
    target_rules = rule_hashes(target_rules_raw)
    # The target's own generated context (written by this very registration)
    # is route output, not a change to the lot.
    own = f".lf/worker-context/{target_task}/"
    patterns = [p for p in meaningful_patterns(target_spec) if not p.startswith(own)]
    ids = sorted({i for e in entries for i in e["source_comment_ids"]})
    runs = sorted(e["run_id"] for e in entries if e["run_id"] is not None)
    lines = ["<!-- Memoria de pedido inyectada por la ruta (pilot/orchestrator/request_memory.py). "
             "No editar aqui. -->",
             f"# Memoria del pedido {document['request']} para la tarea {target_task}", "",
             "La ficha y la regla vigente siempre mandan. Esta memoria solo resume intentos "
             f"anteriores de esta misma tarea ({original} y sus variantes o sucesoras) en este "
             "mismo pedido. Una entrada HISTORICA ya no aplica y nunca es una obligación.", "",
             f"- Esquema: {SCHEMA}",
             f"- Issue: #{document['issue']}",
             "- Comentarios de origen: " + ", ".join(str(i) for i in ids),
             "- Runs de origen: " + (", ".join(str(r) for r in runs) if runs else "ninguno"),
             "- request_memory.json sha256: " + digest(canonical(document))]
    for entry in entries:
        state, reason, touched = validity(entry, target_rules, patterns, changed)
        run = f"run {entry['run_id']}" if entry["run_id"] is not None else "sin run S2"
        lines += ["", f"## {entry['task']}, intento {entry['attempt']} ({run})"]
        if state == VIGENTE:
            lines.append("- Estado: VIGENTE")
        else:
            shown = touched[:MAX_LISTED_PATHS]
            extra = (": " + ", ".join(f"`{p}`" for p in shown)
                     + (f" (+{len(touched) - len(shown)} más)" if len(touched) > len(shown) else "")
                     if touched else "")
            lines.append(f"- Estado: HISTORICA ({reason}{extra})")
        lines.append(f"- SHA de propuesta: `{entry['proposal_sha']}`")
        if entry["defect_type"] is not None:
            charged = {True: "sí", False: "no"}.get(entry["charged"], "no determinado")
            lines.append(f"- Dictamen S1: `{entry['defect_type']}`; cobrado: {charged}; "
                         f"fase: `{entry['route_phase']}`")
        else:
            lines.append("- Dictamen S1: no publicado")
        failed = entry["visible_failed"]
        lines.append("- Comandos visibles que fallaron: "
                     + (", ".join(f"`{n}`" for n in failed) if failed else "ninguno"))
        if entry["obligation"] is None:
            lines.append("- Obligación: ninguna publicada por S2")
        elif state == VIGENTE:
            lines.append(f"- Obligación publicada por S2: `{entry['obligation']}`")
            current = [o["obligation"] for o in entry.get("other_obligations", [])
                       if o["rule_sha256"] == target_rules.get(o["rule_scope"])]
            if current:
                lines.append("- Otras obligaciones publicadas por S2 en el mismo intento: "
                             + ", ".join(f"`{o}`" for o in current))
        else:
            lines.append("- Obligación: no se presenta (entrada HISTORICA)")
        lines.append(f"- Resultado: {entry['result']}")
    raw = ("\n".join(lines) + "\n").encode("utf-8")
    return raw if len(raw) <= MAX_MARKDOWN else None


# ---------------------------------------------------------------------------
# Trusted CP3.6 entry (never blocks)
# ---------------------------------------------------------------------------
def read_comments(issue: int) -> list:
    """M3 shared resilient reader, bounded and complete (fails closed)."""
    from pilot.orchestrator.request_lifecycle import _paged, github_issue_api
    return _paged(github_issue_api, f"issues/{issue}/comments")


def for_registration(root: Path, request: str, lot_id: str, task_name: str,
                     target_spec: dict, target_rules_raw: bytes | None, *,
                     reader=read_comments, out_dir: Path | None = None):
    """(memoria_pedido.md bytes or None, status). Only for a variant/successor."""
    if os.environ.get("LF_REQUEST_MEMORY") != "1":
        return None, "REQUEST_MEMORY_DISABLED"
    match = REQUEST.fullmatch(request)
    if not match:
        return None, "REQUEST_MEMORY_NO_ISSUE"
    original = request_originals(root, request).get(lot_id)
    if original is None or task_name == original or not in_family(original, task_name):
        return None, "REQUEST_MEMORY_NOT_VARIANT"
    try:
        document = build(root, request, reader(int(match.group(1))))
    except Exception as exc:  # reader or marker failure never blocks registration
        return None, "REQUEST_MEMORY_READ_FAILED:" + type(exc).__name__
    raw_json = canonical(document)
    target = out_dir or (Path(os.environ["RUNNER_TEMP"]) / "request_memory" / request
                         if os.environ.get("RUNNER_TEMP") else None)
    if target is not None:
        # Never inside the checkout: CP3.4 seal requires a clean worktree.
        try:
            target.mkdir(parents=True, exist_ok=True)
            (target / "request_memory.json").write_bytes(raw_json)
        except OSError:
            pass
    markdown = render(document, target_task=task_name, original=original,
                      target_rules_raw=target_rules_raw, target_spec=target_spec,
                      changed=git_changed_since(root, target_spec.get("base_head_sha") or ""))
    if markdown is None:
        return None, ("REQUEST_MEMORY_EMPTY" if not any(
            in_family(original, e["task"]) and e["task"] != task_name for e in document["attempts"])
            else "REQUEST_MEMORY_TOO_LARGE")
    return markdown, "REQUEST_MEMORY_ADDED:" + digest(raw_json)


def main(argv=None) -> int:
    """Read-only rehearsal CLI: prints request_memory.json and, with --for-task,
    the memoria_pedido.md that task would receive. Writes only --out if given."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--request", required=True)
    ap.add_argument("--for-task")
    ap.add_argument("--lot-id")
    ap.add_argument("--target-base", help="base of the hypothetical task (default: HEAD)")
    ap.add_argument("--rules-from", help="task whose committed reglas_negocio.json the target uses")
    ap.add_argument("--out", type=Path)
    args = ap.parse_args(argv)
    match = REQUEST.fullmatch(args.request)
    if not match:
        print("REQUEST_MEMORY_REQUEST_INVALID", file=sys.stderr)
        return 1
    document = build(args.root, args.request, read_comments(int(match.group(1))))
    raw_json = canonical(document)
    if args.out:
        args.out.write_bytes(raw_json)
    print(json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True))
    if args.for_task:
        originals = request_originals(args.root, args.request)
        original = originals.get(args.lot_id) if args.lot_id else family_of(originals, args.for_task)
        if original is None:
            print("REQUEST_MEMORY_NOT_VARIANT", file=sys.stderr)
            return 1
        source = args.rules_from or original
        registration = json.loads(storage_path("registrations_root", source + ".json",
                                               root=args.root).read_text("utf-8"))["task_spec"]
        base = args.target_base or subprocess.run(
            ["git", "-C", str(args.root), "rev-parse", "HEAD"], check=True,
            capture_output=True, text=True).stdout.strip()
        spec = dict(registration, base_head_sha=base)
        markdown = render(document, target_task=args.for_task, original=original,
                          target_rules_raw=committed_rules(args.root, source),
                          target_spec=spec, changed=git_changed_since(args.root, base))
        print("----- memoria_pedido.md -----")
        print(markdown.decode("utf-8") if markdown else "(sin memoria: REQUEST_MEMORY_EMPTY)", end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
