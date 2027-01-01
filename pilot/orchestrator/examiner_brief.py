#!/usr/bin/env python3
"""T58: brief for the automatic independent examiner.

Gathers mechanically, from public route artifacts only, everything the
examiner needs to write one hidden exam, so the model does not explore the
repository: the lot template (objective, base, write and context paths,
visible acceptance commands), the text of every fiche rule the lot carries,
the public contract skeleton, the current content of existing write paths
(MODIFY) and the exact publish command. Writes ``brief.json`` and ``brief.md``
into a scratch directory OUTSIDE the repository.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path
from pilot.orchestrator.lot_recovery import public_task
from analysis.host.fixture_normalize import normalize

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = _project_Path(__file__).resolve().parents[2]
TASK = re.compile(r"[a-z][a-z0-9_-]{0,31}")
SLUG = re.compile(r"req-[1-9][0-9]*")
MAX_FILE_BYTES = 60_000


class BriefBlocked(ValueError):
    pass


def _json(path: Path):
    if path.is_symlink() or not path.is_file():
        raise BriefBlocked("EXAMINER_BRIEF_MISSING:" + path.name)
    return json.loads(path.read_text("utf-8"))


def lot_for(lots: dict, write_paths: list[str], *, root=None, request: str | None = None,
            task: str | None = None) -> dict:
    rows = [lot for lot in lots.get("lots", []) if isinstance(lot, dict)
            and sorted(lot.get("write_paths") or []) == sorted(write_paths)]
    if root is not None and request is not None:
        # CHG-1047: the parts of a split lot share its write paths.
        from pilot.orchestrator.lot_split import narrow
        rows = narrow(root, request, task, rows)
    if len(rows) != 1:
        raise BriefBlocked("EXAMINER_BRIEF_LOT_UNRESOLVED")
    return rows[0]


def _object(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError("SOURCE_FILE_MISSING")
    obj = json.loads(path.read_text("utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("SOURCE_OBJECT_INVALID")
    return obj


def _result(status: str, rule: dict | None = None) -> dict:
    return {"status": status, "rule": rule}


def _source_for_request(root: Path, request: str) -> tuple[str, Path | None, dict]:
    """Use the persisted A9 target and fixture provenance, never a global rule match."""
    if not SLUG.fullmatch(request):
        return "INVALID", None, {}
    try:
        analysis = _object(storage_path("requests_root", root=root) / request / "analysis.json")
        target = analysis["request_context"]["target_ref"]
        snapshot = analysis["programming_context_snapshot"]
        provenance = snapshot["source_snapshot_inputs"]["rule_fixture_provenance"]
        if not isinstance(target, str) or not target or snapshot["target"] != target:
            return "INVALID", None, {}
        ref = provenance["effective_rules.json"]
        match = re.fullmatch(r"fixture://([a-zA-Z0-9_-]+)/effective_rules\.json@([a-f0-9]{64})", ref)
        if not match:
            return "INVALID", None, {}
        folder = root / "analysis" / "fixtures" / match.group(1)
        if folder.is_symlink():
            return "INVALID", None, {}
        pin = _object(folder / "SOURCE_PIN.json")
        if pin.get("fixture_id") != target:
            return "INVALID", None, {}
        for other in sorted(folder.parent.glob("*/SOURCE_PIN.json")):
            if other.parent == folder:
                continue
            try:
                if _object(other).get("fixture_id") == target:
                    return "AMBIGUOUS", None, {}
            except (OSError, ValueError):
                continue
        # Revalidate the exact historical A9 readback, not merely today's pin.
        if pin.get("schema_version") == "SOURCE_SCREEN_PIN_V1":
            intent = analysis["request_context"]["intent"]
            # The original normalizer owns canonicalization and provenance.
            normalized_target, _, evidence = normalize(folder, intent)
            if normalized_target != target or evidence.get("effective_rules.json") != ref:
                return "INVALID", None, {}
        elif pin.get("schema_version") == "SBX_FIXTURE_PIN_V1":
            pins = _rule_rows(pin.get("files"), "file", "effective_rules.json")
            if len(pins) != 1:
                return ("AMBIGUOUS" if pins else "INVALID"), None, {}
            if pins[0].get("sha256") != match.group(2):
                return "INVALID", None, {}
            _pinned_file(folder, "effective_rules.json", match.group(2))
        else:
            return "INVALID", None, {}
        return "VALID", folder, {"analysis": analysis, "pin": pin}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return "INVALID", None, {}


def _pinned_file(folder: Path, filename: str, digest: str) -> dict:
    path = folder / filename
    if path.is_symlink() or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("SOURCE_PIN_INVALID")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("SOURCE_PIN_MISMATCH")
    return _object(path)


def _rule_rows(data, key: str, value: str) -> list:
    if not isinstance(data, list):
        raise ValueError("SOURCE_ROWS_INVALID")
    return [r for r in data if isinstance(r, dict) and r.get(key) == value]


def resolve_fiche_rule(root: Path, request: str, code: str) -> dict:
    """Four-state resolution shared by brief and publication.

    Only the pinned source format determines the branch. An invalid or
    ambiguous association can never be rescued by a legacy file or text hit.
    """
    if code.startswith("STD-"):
        try:
            rows = _rule_rows(_object(root / "standards/catalog.json").get("rules"), "id", code)
            return _result("VALID", {**rows[0], "code": code}) if len(rows) == 1 else _result(
                "AMBIGUOUS" if rows else "MISSING")
        except (OSError, ValueError):
            return _result("INVALID")
    state, folder, binding = _source_for_request(root, request)
    if state != "VALID":
        return _result(state)
    pin, analysis = binding["pin"], binding["analysis"]
    req_id = "REQ-" + code
    try:
        planned = _rule_rows(analysis.get("requirements"), "requirement_id", req_id)
        if len(planned) != 1:
            return _result("AMBIGUOUS" if planned else "MISSING")
        # Area projection in A9 clones requirements without cloning the
        # source rule. Follow only the explicit, corroborated base identity.
        source_req_id = req_id
        source_plan = planned[0]
        if "derived_from_requirement_id" in source_plan:
            source_req_id = source_plan["derived_from_requirement_id"]
            area = source_plan.get("execution_area")
            if (not isinstance(source_req_id, str) or not source_req_id.startswith("REQ-")
                    or not isinstance(area, str) or not area
                    or req_id != source_req_id + "-" + area):
                return _result("INVALID")
            originals = _rule_rows(analysis.get("requirements"), "requirement_id", source_req_id)
            if len(originals) != 1:
                return _result("AMBIGUOUS" if originals else "INVALID")
            original = originals[0]
            if ("derived_from_requirement_id" in original
                    or original.get("source_requirement_id") != source_plan.get("source_requirement_id")
                    or original.get("evidence_refs") != source_plan.get("evidence_refs")):
                return _result("INVALID")
            source_plan = original
        source_trace_code = source_req_id[len("REQ-"):]
        if pin.get("schema_version") == "SOURCE_SCREEN_PIN_V1":
            if pin.get("source_file") != "source.json":
                return _result("INVALID")
            data = _pinned_file(folder, "source.json", pin.get("sha256"))
            if (data.get("schema_version") != "SECOND_SCREEN_SOURCE_V1"
                    or data.get("target_ref") != pin["fixture_id"]):
                return _result("INVALID")
            rows = _rule_rows(data.get("requirements"), "requirement_id", source_req_id)
            if len(rows) != 1:
                return _result("AMBIGUOUS" if rows else "MISSING")
            req = rows[0]
            source_code = req.get("source_requirement_id")
            if not isinstance(source_code, str) or not source_code:
                return _result("INVALID")
            screen = data.get("screen_contract")
            effective = data.get("effective_rules")
            if not isinstance(screen, dict) or not isinstance(effective, dict):
                return _result("INVALID")
            matches = _rule_rows(screen.get("rules"), "code", source_code)
            if len(matches) != 1:
                return _result("AMBIGUOUS" if matches else "INVALID")
            rule, link = matches[0], effective.get(source_code)
            ref, refs = rule.get("source_ref"), req.get("evidence_refs")
            if (not isinstance(ref, str) or not ref or not isinstance(refs, list)
                    or ref not in refs or not isinstance(link, dict)
                    or link.get("code") != source_code or link.get("source_ref") != ref):
                return _result("INVALID")
            # A9's simulation projects fixture rule references to lf_ops IDs.
            match = re.fullmatch(r"fixture://" + re.escape(folder.name) + r"/rules/([0-9]+)", ref)
            if ref.startswith("fixture://") and not match:
                return _result("INVALID")
            projected = "supabase://lf_ops.reglas/" + match.group(1) if match else ref
            planned_refs = planned[0].get("evidence_refs")
            if (not isinstance(planned_refs, list) or not ({ref, projected} & set(
                    r for r in planned_refs if isinstance(r, str)))
                    or source_plan.get("source_requirement_id") not in (source_code, source_trace_code)):
                return _result("INVALID")
            return _result("VALID", {**link, **rule, "fixture": folder.name,
                                     "code": code, "source_rule_code": source_code})
        if pin.get("schema_version") != "SBX_FIXTURE_PIN_V1":
            return _result("INVALID")
        pins = _rule_rows(pin.get("files"), "file", "effective_rules.json")
        if len(pins) != 1:
            return _result("AMBIGUOUS" if pins else "INVALID")
        data = _pinned_file(folder, "effective_rules.json", pins[0].get("sha256"))
        rows = _rule_rows(data.get("rules"), "code", source_trace_code)
        if len(rows) != 1:
            return _result("AMBIGUOUS" if rows else "MISSING")
        rule = rows[0]
        refs = planned[0].get("evidence_refs")
        if (not isinstance(rule.get("source_ref"), str) or not isinstance(refs, list)
                or rule["source_ref"] not in refs or source_plan.get("source_requirement_id") != source_trace_code):
            return _result("INVALID")
        return _result("VALID", {**rule, "fixture": folder.name, "code": code,
                                 "source_rule_code": source_trace_code})
    except (OSError, ValueError, KeyError, TypeError):
        return _result("INVALID")


def fiche_rules(root: Path, request: str, requirement_ids: list[str]) -> tuple[dict, dict]:
    states = {r[len("REQ-"):]: resolve_fiche_rule(root, request, r[len("REQ-"):])
              for r in requirement_ids if isinstance(r, str) and r.startswith("REQ-")}
    found = {code: result["rule"] for code, result in states.items() if result["status"] == "VALID"}
    return found, {code: result["status"] for code, result in states.items()}

def require_lot_rules(root: Path, request: str, requirement_ids: list[str]) -> tuple[dict, dict]:
    """All requirements carried by the lot are obligations, not optional hints.

    A lookup outside the lot can legitimately be MISSING; a bound requirement
    cannot. Area-derived obligations resolve through their explicit A9 parent.
    """
    if (not isinstance(requirement_ids, list)
            or not all(isinstance(r, str) and r.startswith("REQ-") and len(r) > 4
                       for r in requirement_ids)
            or len(set(requirement_ids)) != len(requirement_ids)):
        raise BriefBlocked("EXAM_LOT_REQUIREMENTS_INVALID")
    rules, states = fiche_rules(root, request, requirement_ids)
    failures = [code + "=" + state for code, state in sorted(states.items()) if state != "VALID"]
    if failures:
        raise BriefBlocked("EXAM_LOT_RULE_UNRESOLVED:" + ",".join(failures))
    return rules, states


def _read_small(root: Path, rel: str) -> str | None:
    path = root / rel
    if path.is_symlink() or not path.is_file():
        return None
    data = path.read_bytes()[:MAX_FILE_BYTES]
    return data.decode("utf-8", "replace")


def undefined_for(folder: Path, area) -> dict:
    """CHG-0915: the request's ficha gaps for the lot's area (stored by T7, or
    computed from the pinned A9 package for requests admitted before)."""
    try:
        from analysis.host import ficha_readiness
        doc = ficha_readiness.request_gaps(folder)
    except (OSError, ValueError, KeyError, TypeError):
        return {"status": "FICHA_REVISION_NO_DISPONIBLE", "gaps": []}
    if doc is None:
        return {"status": "FICHA_REVISION_NO_DISPONIBLE", "gaps": []}
    rows = [{k: g.get(k) for k in ("code", "path", "rule_refs")}
            for g in ficha_readiness.for_area(doc, str(area))]
    return {"status": "OK", "screen": doc.get("screen"), "gaps": rows}


def deferred_for(folder: Path) -> list[dict]:
    """Owner decision 14/12/2026: what the request's ficha defers (from its
    pinned A9 package). Empty when nothing is deferred."""
    analysis = folder / "analysis.json"
    if analysis.is_symlink() or not analysis.is_file():
        return []
    try:
        package = json.loads(analysis.read_text("utf-8"))
    except (OSError, ValueError):
        raise BriefBlocked("EXAMINER_BRIEF_ANALYSIS_INVALID") from None
    if not isinstance(package, dict) or not package.get("deferred_items"):
        return []
    from analysis.host import deferred_items
    return deferred_items.summary(package["deferred_items"])


def _lot_rules(lot):
    """The lot's exam rules (exam_rule_coverage.lot_rules, CHG-1112)."""
    import sys as _sys
    here = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import exam_rule_coverage as erc
    return erc.lot_rules(lot)


def rule_coverage_brief(requirement_ids: list[str]) -> dict:
    """Rule ledger cut 2: what publish_exam.py asks of the exam per rule."""
    import sys as _sys
    here = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if here not in _sys.path:
        _sys.path.insert(0, here)
    import exam_rule_coverage as erc
    return {"requirement_ids": sorted(requirement_ids), "reasons": dict(erc.REASONS),
            "declaration": {"argument": "--not-examinable <scratch>/not_examinable.json",
                            "schema_version": erc.DECLARATION_VERSION}}


# CHG-1075 (owner decision 20/12/2026): a FRONTEND lot whose template runs the
# screen's visual suite (frontend-visual-suite) gets, like GPT, the visual spec
# of its context (business_context.visual_material, the same bytes as
# .lf/worker-context/<tarea>/especificacion_visual.json). Every other brief
# stays byte for byte as before (no key, no section).
VISUAL_FILE = "especificacion_visual.json"
VISUAL_INSTRUCTION = (
    "Este lote corre `frontend-visual-suite`: la referencia **implementa la especificación visual** "
    "(`" + VISUAL_FILE + "`, junto a este brief; es el mismo archivo que recibe el programador) dentro de "
    "las rutas de escritura, con un gancho `data-sbx-el` en cada elemento, **aunque las reglas del lote ya "
    "se cumplan en main**: la referencia debe pasar todos los comandos visibles, y la suite visual es uno "
    "de ellos. Una referencia vacía (`EXAM_REFERENCE_EMPTY`) o main tal cual "
    "(`EXAM_REFERENCE_FAILS_VISIBLE:frontend-visual-suite`) no sirven. `--show-visible-failure` muestra, "
    "solo en tu sesión, los casos que fallan con su valor esperado y observado. Los casos visibles con "
    "`pending_lot` de esta tarea son obligatorios para ti. El examen oculto **no** examina lo visual (lo mide "
    "la suite visible y lo revisa la revisión UX): sus casos siguen saliendo de las reglas del lote. "
    "Ver EXAMINADOR_AUTOMATICO.md §3.")


def visual_for(root: Path, spec: dict, request: str, area: str | None, *,
               capped: bool = True) -> dict | None:
    """The lot's especificacion_visual.json (CHG-1009), or None for a lot
    without the visual gate. A spec that is missing, invalid, stale against
    its suite or too large blocks the brief, as it blocks GPT's context."""
    from pilot.worker_v08.business_context import BusinessContextBlocked, visual_material
    try:
        return visual_material(Path(root), spec, request, str(area), capped=capped)
    except BusinessContextBlocked as exc:
        raise BriefBlocked("EXAMINER_BRIEF_VISUAL_SPEC:" + str(exc)) from None


def inherited_for(root: Path, folder: Path, lot: dict) -> dict | None:
    """CHG-1239: the audit defects the lot inherited, with the auditor's text
    (the same the builder gets, CHG-1238). None without them: same brief."""
    from pilot.orchestrator import inherited_defects as ind
    file = folder / "reuse_assessment.json"
    if not file.is_file() or file.is_symlink():
        return None
    try:
        reuse = json.loads(file.read_text("utf-8"))
        policy = ind.of_receipt(reuse)
        rows = ind.examinable(ind.lot_details(   # CHG-1247: the exam's, not the UX review's
            Path(root), reuse, area=lot.get("area"), requirement_ids=lot.get("requirement_ids"),
            write_paths=lot.get("write_paths"))) if policy else []
    except (OSError, ValueError) as exc:
        raise BriefBlocked("EXAMINER_BRIEF_INHERITED_DEFECTS:" + str(exc)[:120]) from None
    if not rows:
        return None
    _lot_rules(lot)   # pilot/worker_v08 on sys.path
    import exam_defect_coverage as edc
    return {"mode": policy["mode"], "defects": rows, "reasons": dict(edc.REASONS),
            "declaration": {"argument": "--defects-not-examinable <scratch>/defects_not_examinable.json",
                            "schema_version": edc.DECLARATION_VERSION}}


def lot_code(root: Path, request: str, workspace: Path | None) -> Path:
    """CHG-1146: where the lot's code is read: this repository, or for a lot
    whose product is another one, the workspace ``composite_lot.py exam`` left."""
    from pilot.orchestrator import composite_lot
    try:
        remote = composite_lot.remote_destination(root, request)
    except composite_lot.CompositeLotBlocked as exc:
        raise BriefBlocked("EXAMINER_BRIEF_" + str(exc)) from None
    if remote is None:
        return root
    if workspace is None or not (Path(workspace) / ".git" / composite_lot.EXAM_RECORD).is_file():
        raise BriefBlocked("EXAMINER_BRIEF_WORKSPACE_REQUIRED")
    return Path(workspace)


def build_brief(root: Path, request: str, task: str, write_paths: list[str],
                requirement_ids: list[str], issue: int | None = None,
                workspace: Path | None = None) -> dict:
    if not TASK.fullmatch(task) or not SLUG.fullmatch(request):
        raise BriefBlocked("EXAMINER_BRIEF_IDENTITY_INVALID")
    code = lot_code(root, request, workspace)
    folder = storage_path("requests_root", root=root) / request
    try:
        bound_task = public_task(root, request, task)
    except (OSError, ValueError, KeyError, TypeError):
        raise BriefBlocked("EXAMINER_BRIEF_IDENTITY_INVALID") from None
    template = _json(folder / "templates" / f"{bound_task}.task.json")
    spec = template.get("task_spec")
    if not isinstance(spec, dict):
        raise BriefBlocked("EXAMINER_BRIEF_TEMPLATE_INVALID")
    if sorted(spec.get("write_path_patterns") or []) != sorted(write_paths):
        raise BriefBlocked("EXAMINER_BRIEF_SCOPE_MISMATCH")
    lot = lot_for(_json(folder / "lots.json"), write_paths, root=root, request=request, task=task)
    public_task(root, request, task, lot=lot.get("id"))
    bound = _lot_rules(lot)
    if (not isinstance(bound, list) or not all(isinstance(r, str) for r in bound)
            or not all(isinstance(r, str) for r in requirement_ids)
            or sorted(bound) != sorted(requirement_ids)):
        raise BriefBlocked("EXAMINER_BRIEF_REQUIREMENTS_MISMATCH")
    rules, rule_resolution = require_lot_rules(root, request, requirement_ids)
    missing = []  # Unresolved lot obligations block before a brief is emitted.
    context = {}
    for rel in spec.get("context_path_patterns") or []:
        if isinstance(rel, str) and "*" not in rel:
            text = _read_small(code, rel)
            if text is not None:
                context[rel] = text
    existing = {rel: _read_small(code, rel) for rel in write_paths
                if _read_small(code, rel) is not None}
    deferred = deferred_for(folder)
    inherited = inherited_for(root, folder, lot)
    # CHG-1049: a lot that reads its visual spec by exact reference: the same
    # spec, without the context's cap (the examiner reads it as GPT does).
    by_reference = "especificacion_visual.json" in (lot.get("context_references") or [])
    visual = visual_for(root, spec, request, lot.get("area"), capped=not by_reference)
    return {
        "schema_version": "LF_EXAMINER_BRIEF_V1",
        "issue": issue, "request": request, "task": task,
        "area": lot.get("area"), "lot": lot.get("id"),
        "lot_kind": lot.get("lot_kind"),
        # A characterization lot pins existing behavior: the examiner needs
        # the current files it describes, not new code to implement.
        "characterized_file_content": ({rel: _read_small(code, rel)
                                        for rel in lot.get("characterized_files") or []
                                        if _read_small(code, rel) is not None}
                                       if lot.get("lot_kind") == "CHARACTERIZATION" else {}),
        "depends_on": lot.get("depends_on") or [],
        # The template carries a placeholder until registration: the exam is
        # written against current main, which is the lot's base when T4 opens
        # the request (all dependencies already integrated).
        "base_head_sha": (spec.get("base_head_sha")
                          if re.fullmatch(r"[0-9a-f]{40}", str(spec.get("base_head_sha")))
                          else "main actual"),
        "objective": spec.get("objective"),
        "write_paths": write_paths,
        "protected_path_patterns": spec.get("protected_path_patterns") or [],
        "visible_acceptance_commands": spec.get("acceptance_commands") or [],
        "requirement_ids": requirement_ids,
        "rules": rules,
        # CHG-0915: what the ficha does not define is not examinable.
        "undefined": undefined_for(folder, lot.get("area")),
        # Owner decision 14/12/2026: out of scope (deferred), never examined.
        **({"deferred": deferred} if deferred else {}),
        "rules_without_text": missing,
        # Rule ledger cut 2 (owner decision 16/12/2026): every lot rule needs a
        # case of the exam or a not-examinable declaration with a reason.
        "rule_coverage": rule_coverage_brief(requirement_ids),
        "rule_resolution": rule_resolution,
        # CHG-1239: each inherited audit defect needs its own case or a reason.
        **({"inherited_defects": inherited} if inherited else {}),
        "context_files": context,
        **({"visual_spec": {"file": VISUAL_FILE, "spec_path": visual["spec_path"],
                            "spec_sha256": visual["spec_sha256"], "suite_path": visual["suite_path"],
                            "suite_sha256": visual["suite_sha256"], "suite_cases": visual["suite"]["cases"],
                            "criteria_in_suite": visual["criteria_in_suite"],
                            **({"by_reference": True} if by_reference else {})}} if visual else {}),
        "existing_write_path_content": existing,
        "publish": {
            "command": ["python3", "pilot/orchestrator/publish_exam.py",
                        "--task", task, "--request", request,
                        "--script", "<scratch>/exam.py", "--trace", "<scratch>/trace.json",
                        "--family", "<area-lowercase>", "--version", "v1",
                        "--worktree", "<scratch>/main", "--reference", "<scratch>/ref",
                        "--mutants", "<scratch>/mut", "--derived-from", "<ficha y reglas>"],
            "trace_kinds": ["rule:<CODE canónico mostrado en rules del lote>", "contract:<ruta>",
                            f"request:{request} <decisión>", "env:<build/arranque>"],
            "branch": f"exam/{task}",
            "paths": [f"pilot/holdouts/{task}.oracle.json.age",
                      f"pilot/holdouts/{task}.reference.json.age",
                      f"pilot/runs/{request}/claude_meta/{task}.json"],
        },
    }


def render_md(brief: dict) -> str:
    lines = [f"# Brief del examinador: {brief['task']} ({brief['area']}, {brief['request']})", "",
             f"- Lote: `{brief['lot']}` · base `{brief['base_head_sha']}` · issue #{brief['issue']}",
             f"- Depende de: {', '.join(brief['depends_on']) or '—'}",
             "- Rutas de escritura: " + ", ".join(f"`{p}`" for p in brief["write_paths"]),
             "", "## Objetivo del lote", "", str(brief.get("objective") or "—"), "",
             "## Reglas de la ficha (lo único que el examen puede exigir)", ""]
    for code, rule in sorted(brief["rules"].items()):
        lines.append(f"### {code} — {rule.get('title', '')}")
        lines.append("```json")
        lines.append(json.dumps({k: v for k, v in rule.items() if k not in ("source_ref",)},
                                ensure_ascii=False, indent=1))
        lines.append("```")
    undefined = brief.get("undefined") or {}
    # CHG-0916 (part B): the rule the derivation validator relies on.
    lines += ["", "## Derivación de cada caso", "",
              "Un caso sin cita exacta de la ficha no se escribe. Cada código de `trace.json` declara "
              "`derived_from` (`ficha:<ruta>`, `rule:`, `contract:`, `request:` o `env:`) y, si da por "
              "sentado un valor de la ficha, `expects`. El validador confía en esa declaración: no lee "
              "qué afirma el examen. Ver EXAMINADOR_AUTOMATICO.md §3."]
    # CHG-0931: the exam keeps the contract of the request (convention v3).
    lines += ["", "## El examen cumple el contrato del pedido", "",
              "Toda respuesta de la API que el examen simula se declara en `LF_API_RESPONSES` "
              "(literal, por operación y código HTTP) y se sirve solo con `lf_api_route` (ni en código ni "
              "escrita como texto en otro archivo); debe cumplir "
              "el contrato OpenAPI del lote. Un valor, campo o formato concreto se cita con "
              "`ficha:<ruta>` o `contract:<archivo>#<puntero>`: la regla sola no basta. "
              "Ver EXAMINADOR_AUTOMATICO.md §3."]
    coverage = brief.get("rule_coverage")
    if coverage:
        lines += ["", "## Cada regla del lote: un caso o la declaración de no examinable", "",
                  "`publish_exam.py` no publica si una regla del lote no tiene ningún caso (su `trace` "
                  "`rule:<CODE>` o una cita `rule:<CODE>` de `derived_from`) ni está declarada no "
                  "examinable: `EXAM_RULE_WITHOUT_CASE:<REQ,...>`. Declarar solo lo que de verdad no se puede "
                  "observar en el examen, con uno de estos motivos (catálogo cerrado), en `"
                  + coverage["declaration"]["argument"].split()[1] + "` y agregando `"
                  + coverage["declaration"]["argument"] + "` al comando. Ver EXAMINADOR_AUTOMATICO.md §3.", ""]
        lines += [f"- `{code}`: {text}" for code, text in sorted(coverage["reasons"].items())]
        lines += ["", "Reglas del lote: " + (", ".join(f"`{r}`" for r in coverage["requirement_ids"]) or "—")]
    inherited = brief.get("inherited_defects")
    if inherited:
        lines += ["", "## Defectos heredados de una auditoría: un caso por defecto", "",
                  "Una auditoría anterior midió estos defectos en los archivos de este lote y siguen abiertos. Cada "
                  "uno necesita un caso propio que falle si el defecto sigue: repite lo que muestra el defecto "
                  "(`shows_the_defect`) y exige lo esperado. Ese caso agrega `defect:<id>` a su `derived_from`, "
                  "además de su cita normal de la ficha o del contrato: el defecto no crea requisitos nuevos. "
                  "Comprueba que el caso falle con el código de hoy: usa como mutante el archivo tal como está en "
                  "main. Si de verdad no se puede probar, decláralo en `"
                  + inherited["declaration"]["argument"].split()[1] + "` con uno de los motivos. "
                  + ("Sin caso ni motivo, `publish_exam.py` no publica (`EXAM_DEFECT_WITHOUT_CASE`)."
                     if inherited["mode"] == "ENFORCED" else
                     "Sin caso ni motivo, el examen se publica con la nota `EXAM_NOTE:DEFECTO_SIN_CASO`.")
                  + " Ver EXAMINADOR_AUTOMATICO.md §3.", ""]
        for row in inherited["defects"]:
            test = row.get("auditor_test") or {}
            lines += [f"### `defect:{row['finding']}` ({row['rule_code']})", "",
                      f"- Qué pasa: {row.get('defect') or '—'}", f"- Se espera: {row.get('expected') or '—'}",
                      f"- Lo muestra: {test.get('shows_the_defect') or '—'}",
                      f"- Control: {test.get('control') or '—'}", ""]
        lines += [f"- `{code}`: {text}" for code, text in sorted(inherited["reasons"].items())]
    lines += ["", "## No definido en la ficha: no lo examines", ""]
    if undefined.get("status") != "OK":
        lines.append("`FICHA_REVISION_NO_DISPONIBLE`: no se pudo calcular qué no define la ficha. "
                     "Examina solo lo que la ficha dice de forma explícita.")
    elif not undefined.get("gaps"):
        lines.append("La ficha define todo lo que el vocabulario pide para esta área.")
    else:
        lines.append("Estas rutas de la ficha no están definidas: el constructor decide y no se "
                     "examinan. Ningún caso puede exigirlas ni derivarse de ellas.")
        lines += [f"- `{g['path']}` ({g['code']})" for g in undefined["gaps"]]
    if brief.get("deferred"):
        from analysis.host import deferred_items
        lines += ["", "## Fuera de alcance (diferido): no se examina", ""]
        lines += deferred_items.markdown(
            brief["deferred"], "La ficha deja esto para después: no se construye en este pedido. Ningún "
            "caso puede exigirlo, citarlo ni derivarse de ello; `publish_exam.py` bloquea el caso "
            "(`EXAM_CASE_UNDERIVABLE:<caso>:DIFERIDO`).")
    if brief.get("visual_spec"):
        vs = brief["visual_spec"]
        lines += ["", "## Lote visual: la referencia implementa la especificación visual", "",
                  VISUAL_INSTRUCTION, "",
                  f"- Especificación: `{vs['spec_path']}` (sha256 `{vs['spec_sha256'][:12]}…`), "
                  f"en `{vs['file']}` sin los criterios",
                  f"- Suite visual: `{vs['suite_path']}`, {vs['suite_cases']} casos "
                  f"(sha256 `{vs['suite_sha256'][:12]}…`)"]
    lines += ["", "## Pruebas visibles del lote", "```json",
              json.dumps(brief["visible_acceptance_commands"], ensure_ascii=False, indent=1),
              "```", "", "## Archivos de contexto"]
    for rel in brief["context_files"]:
        lines.append(f"- `{rel}` (en brief.json)")
    if brief["existing_write_path_content"]:
        lines += ["", "## Contenido actual de las rutas de escritura (MODIFY)"]
        for rel in brief["existing_write_path_content"]:
            lines.append(f"- `{rel}` (en brief.json)")
    lines += ["", "## Publicación", "```", " ".join(brief["publish"]["command"]), "```",
              "Rama `" + brief["publish"]["branch"] + "`; archivos: "
              + ", ".join(f"`{p}`" for p in brief["publish"]["paths"]), ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--write-paths", required=True, help="JSON list")
    parser.add_argument("--requirement-ids", required=True, help="JSON list")
    parser.add_argument("--issue", type=int, default=None)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--workspace", type=Path, default=None,
                        help="only for a lot whose product is another repository: what "
                             "composite_lot.py exam left (the --worktree of publish_exam)")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        out = args.out.resolve()
        if out == args.root.resolve() or args.root.resolve() in out.parents:
            raise BriefBlocked("EXAMINER_BRIEF_OUT_INSIDE_REPO")
        brief = build_brief(args.root, args.request, args.task,
                            json.loads(args.write_paths), json.loads(args.requirement_ids),
                            args.issue, args.workspace)
        out.mkdir(parents=True, exist_ok=True)
        if brief.get("visual_spec"):
            # CHG-1075: the same bytes as the lot's context file for GPT.
            from pilot.worker_v08.business_context import visual_bytes
            template = _json(storage_path("requests_root", root=args.root) / args.request / "templates"
                             / f"{public_task(args.root, args.request, args.task)}.task.json")
            doc = visual_for(args.root, template["task_spec"], args.request, brief["area"],
                             capped=not brief["visual_spec"].get("by_reference"))
            (out / VISUAL_FILE).write_bytes(visual_bytes(doc))
        (out / "brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=1), "utf-8")
        (out / "brief.md").write_text(render_md(brief), "utf-8")
    except (BriefBlocked, ValueError) as exc:
        print(json.dumps({"status": "EXAMINER_BRIEF_BLOCKED", "detail": str(exc)[:200]}))
        return 2
    print(json.dumps({"status": "EXAMINER_BRIEF_READY", "out": str(out),
                      "rules": len(brief["rules"]),
                      "rules_without_text": brief["rules_without_text"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
