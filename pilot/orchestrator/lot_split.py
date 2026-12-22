#!/usr/bin/env python3
"""CHG-1047: a lot whose context does not fit is split again (PG-04 C6, PG-07 C3).

Owner decisions (20/12 and 21/12/2026): a lot that does not fit its context
budget (200 000 bytes, not changed per model) is split again in PG-04, by
area (no vertical lot), never by blind file counts or bytes, and context
material is never truncated. A FRONTEND lot with a visual spec is split by
component: a component is a region of the spec's composition with its
elements (CHG-1009); each part carries its rules, the visual criteria of its
own components and the files of the lot.

What this module decides, and nothing else:

* ``components``: the screen's regions in canonical order (the first
  composition's order, then any later one), each element in the first region
  that lists it.
* ``rule_regions``: the regions a rule of the lot belongs to, from the ficha
  itself: the screen contract's elements that name the rule (or reference it
  by ``rule_refs``). A rule no element names is screen-level and goes to the
  first part.
* ``candidate``: ``k`` contiguous groups of components (balanced by their
  material bytes, ties to the earliest cut), each rule in the LAST part of the
  components it touches (the parts are integrated in order, so its components
  exist by then). A part without a rule of its own is not a valid part.
* ``apply`` / ``unsplit``: the plan document with the parts in place of the
  original lot, and back. ``apply`` is a pure function of the unsplit plan and
  the record stored in ``lots.json`` (``context_split``), so a replay of
  ``plan_lots`` reproduces the same bytes; ``unsplit`` gives PG-06 the plan
  its solutions were computed on.

CHG-1112: a lot's ``reexamined_requirement_ids`` stay on EVERY part: the
parts share the lot's files, so each part rewrites the files those reused
rules depend on and examines them again; ``candidate`` weighs their text in
every part.

Parts: ``<lot>P<i>`` (``SOL-003P1``...), the original lot's fields with their
own ``requirement_ids``, ``visual_elements`` (own) and ``visual_gate_elements``
(own plus the earlier parts': they already passed on main and run again as
regression; the last part runs the whole suite), ``split_of`` /
``split_part`` / ``split_parts``. Part i>1 depends on part i-1 (they share the
lot's files, e.g. ``page.tsx``); a lot that depended on the original depends
on every part. Coverage stays complete: the parts' rules are exactly the
original's. Only FRONTEND lots of a screen with a visual spec are split here;
any other lot that does not fit is a decision of the owner
(``REPARTO_INSUFICIENTE``).

No GitHub call (``API_CALLS:T7_CONTEXT_SPLIT:0``). Never reads exams,
oracles, the prototype or secrets: only the ficha, the plan and the spec.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import copy
import hashlib
import itertools
import json
import re
from pathlib import Path

SCHEMA = "LF_LOT_CONTEXT_SPLIT_V1"
BASIS_COMPONENT = "COMPONENT"
PART_ID = re.compile(r"(SOL-[A-Za-z0-9]+)P([1-9][0-9]?)\Z")
MAX_PARTS = 9


class SplitBlocked(ValueError):
    pass


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def part_id(lot_id: str, index: int) -> str:
    return f"{lot_id}P{index}"


def splittable(lot: dict, visual: dict | None) -> bool:
    """Only a FRONTEND build lot of a screen whose visual suite it runs."""
    return (isinstance(lot, dict) and lot.get("area") == "FRONTEND"
            and lot.get("lot_kind") != "CHARACTERIZATION" and visual is not None
            and "split_of" not in lot)


# --- the screen's components -------------------------------------------------

def components(spec: dict) -> list[tuple[str, list[str]]]:
    """[(region, [elements])] in canonical order; each element once."""
    order: list[str] = []
    members: dict[str, list[str]] = {}
    seen: set[str] = set()
    for entry in spec.get("composition") or []:
        for region in entry.get("regions") or []:
            name = region.get("region")
            if not isinstance(name, str):
                continue
            if name not in members:
                order.append(name)
                members[name] = []
            for element in region.get("elements") or []:
                if isinstance(element, str) and element not in seen:
                    seen.add(element)
                    members[name].append(element)
    return [(name, members[name]) for name in order if members[name]]


def rule_elements(contract: dict, rules: list[dict], screen: str) -> dict[str, set[str]]:
    """{rule code: elements of the ficha that name it}. An element names a
    rule by its code anywhere in its entry, or by one of its ``rule_refs``
    equal to the rule's ``source_ref``."""
    code = re.compile(re.escape(screen) + r"-R-[A-Z0-9-]+")
    by_ref: dict[str, set[str]] = {}
    for rule in rules:
        if isinstance(rule, dict) and isinstance(rule.get("source_ref"), str) \
                and isinstance(rule.get("rule_code"), str):
            by_ref.setdefault(rule["source_ref"], set()).add(rule["rule_code"])
    out: dict[str, set[str]] = {}
    for element in ((contract.get("context") or {}).get("elements") or []):
        if not isinstance(element, dict) or not isinstance(element.get("code"), str):
            continue
        if element.get("status", "VIGENTE") != "VIGENTE":
            continue
        named = set(code.findall(json.dumps(element, ensure_ascii=False)))
        for ref in element.get("rule_refs") or []:
            named |= by_ref.get(ref, set())
        for rule in named:
            out.setdefault(rule, set()).add(element["code"])
    return out


def requirement_regions(lot: dict, package: dict, contract: dict, spec: dict) -> dict[str, set[str]]:
    """{requirement id of the lot: regions it touches} (empty = screen-level)."""
    region_of = {e: name for name, members in components(spec) for e in members}
    linked = rule_elements(contract, package.get("applicable_rules") or [], spec["screen"])
    by_id = {r["requirement_id"]: r for r in package.get("requirements") or []
             if isinstance(r, dict) and isinstance(r.get("requirement_id"), str)}
    out = {}
    for rid in lot["requirement_ids"]:
        rule = (by_id.get(rid) or {}).get("source_requirement_id")
        out[rid] = {region_of[e] for e in linked.get(rule, ()) if e in region_of}
    return out


def requirement_bytes(package: dict, rid: str) -> int:
    """What a requirement adds to reglas_negocio.json (same rows as
    business_context.material): its row and the rules linked to it."""
    by_id = {r["requirement_id"]: r for r in package.get("requirements") or []
             if isinstance(r, dict) and isinstance(r.get("requirement_id"), str)}
    req = by_id.get(rid) or {}
    source = req.get("source_requirement_id")
    linked = [r for r in package.get("applicable_rules") or [] if isinstance(r, dict)
              and (r.get("requirement_id") == rid or (source and r.get("rule_code") == source))]
    return len(_canonical({"req": req, "rules": linked}))


def component_bytes(spec: dict, suite: dict, members: list[str]) -> int:
    """The material a component brings to its part: its composition entries,
    its components' anatomy and its suite cases."""
    from pilot.ux import visual_spec
    entries = [r for c in spec.get("composition") or [] for r in c.get("regions") or []
               if set(r.get("elements") or []) & set(members)]
    comps = [c for c in spec.get("components") or [] if c.get("element") in members]
    # CHG-1077: a case on one part of an element's anatomy is that element's.
    cases = [c for c in suite.get("cases") or []
             if visual_spec.selector_element(spec, c.get("selector")) in set(members)]
    return len(_canonical([entries, comps, cases]))


# --- candidates --------------------------------------------------------------

def candidate(lot: dict, k: int, *, package: dict, contract: dict, spec: dict,
              suite: dict) -> list[dict] | None:
    """The best valid split of ``lot`` into ``k`` contiguous component groups,
    or None when there is none (a part without a rule of its own)."""
    comps = components(spec)
    n = len(comps)
    if not 2 <= k <= min(n, MAX_PARTS):
        return None
    regions = requirement_regions(lot, package, contract, spec)
    weight = [component_bytes(spec, suite, members) for _, members in comps]
    req_weight = {rid: requirement_bytes(package, rid) for rid in lot["requirement_ids"]}
    # CHG-1112: every part rewrites the lot's files, so every part examines
    # the reused rules again; their text weighs in every part.
    again = sum(requirement_bytes(package, rid) for rid in lot.get(REEXAMINED_KEY) or [])
    best = None
    for cuts in itertools.combinations(range(1, n), k - 1):
        bounds = (0, *cuts, n)
        groups = [list(range(bounds[i], bounds[i + 1])) for i in range(k)]
        part_of = {comps[c][0]: g for g, members in enumerate(groups) for c in members}
        owned: list[list[str]] = [[] for _ in range(k)]
        for rid in lot["requirement_ids"]:
            touched = regions[rid]
            owned[max((part_of[r] for r in touched), default=0)].append(rid)
        if any(not rows for rows in owned):
            continue
        cost = max(sum(weight[c] for c in groups[g]) + sum(req_weight[r] for r in owned[g])
                   + again
                   for g in range(k))
        key = (cost, cuts)
        if best is None or key < best[0]:
            best = (key, groups, owned)
    if best is None:
        return None
    _, groups, owned = best
    parts = []
    for g in range(k):
        parts.append({"id": part_id(lot["id"], g + 1),
                      "components": [comps[c][0] for c in groups[g]],
                      "elements": [e for c in groups[g] for e in comps[c][1]],
                      "requirement_ids": owned[g]})
    return parts


PLACEMENT_APPEND = "APPEND"


def split_entry(lot: dict, parts: list[dict], reason: str, *, append: bool = False) -> dict:
    """``append`` (CHG-1048, a split of a PUBLISHED plan, CP3.6 or CP3.4):
    part 1 keeps the lot's place, and so its task; the other parts go to the
    end of the plan, so every task already planned keeps its name (a task name
    is its lot's position, generate_chain). T7 splits in place (no task exists yet)."""
    return {"lot_id": lot["id"], "basis": BASIS_COMPONENT, "reason": reason,
            **({"placement": PLACEMENT_APPEND} if append else {}),
            "parts": [{k: p[k] for k in ("id", "components", "elements", "requirement_ids")}
                      for p in parts]}


# --- apply / unsplit ---------------------------------------------------------

# --- CHG-1049: exact references on demand ----------------------------------
# When no split fits (or the lot cannot be split), the screen-wide material
# the lot reads (its pantalla.json, then its especificacion_visual.json) can
# leave the model's context for an exact reference: the registration keeps
# the file, byte for byte, in the lot's generated context folder on main
# (.lf/worker-context/<task>/referencias/<name>) and puts in the context only
# its path and sha256 (referencias_indice.json, CHG-1202). The plan records which lot does
# so, here, so plan_lots replays it (PG-06) like a split.
REFERENCE_MATERIAL = ("pantalla.json", "especificacion_visual.json",
                      # CHG-1112 (owner, 21/12/2026): the text of the reused rules
                      # the lot's (or part's) exam examines again, last; its list
                      # (code and title) always stays in the context.
                      "reglas_reexaminadas.json")
REFERENCES_KEY = "context_references"
REEXAMINED_KEY = "reexamined_requirement_ids"


def reference_entry(lot_id: str, material: list[str], reason: str) -> dict:
    return {"lot_id": lot_id, "material": list(material), "reason": reason}


def reference_candidates(count: int) -> list[str]:
    """The first ``count`` names of REFERENCE_MATERIAL, in order."""
    return list(REFERENCE_MATERIAL[:count])


def _valid_reference(entry) -> bool:
    material = entry.get("material") if isinstance(entry, dict) else None
    return (isinstance(entry.get("lot_id"), str) and isinstance(entry.get("reason"), str)
            and isinstance(material, list) and bool(material)
            and material == [m for m in REFERENCE_MATERIAL if m in material]
            and set(entry) == {"lot_id", "material", "reason"})


def apply(document: dict, splits: list[dict], references: list[dict] | tuple = ()) -> dict:
    """The plan with every split of ``splits`` applied (see module doc). The
    record keeps the lots it replaced, so ``unsplit`` is exact. CHG-1049:
    ``references`` then marks their lots (a part or a whole lot) with the
    material each one reads by exact reference."""
    if not splits and not references:
        return document
    if not splits:
        doc = copy.deepcopy(document)
        doc["context_split"] = {"schema_version": SCHEMA, "splits": [], "replaced": [],
                                "topological_order_before": list(document["topological_order"])}
        return _mark_references(doc, references)
    doc = copy.deepcopy(document)
    lots = doc["lots"]
    by_id = {lot["id"]: lot for lot in lots}
    replaced: dict[str, dict] = {}
    for entry in splits:
        original = by_id.get(entry["lot_id"])
        parts = entry["parts"]
        if (original is None or len(parts) < 2
                or [p["id"] for p in parts] != [part_id(entry["lot_id"], i) for i in range(1, len(parts) + 1)]
                or sorted(r for p in parts for r in p["requirement_ids"]) != sorted(original["requirement_ids"])
                or any(not p["requirement_ids"] or not p["elements"] for p in parts)
                or len({e for p in parts for e in p["elements"]}) != sum(len(p["elements"]) for p in parts)):
            raise SplitBlocked("LOTES_REPARTO_INVALIDO:" + str(entry.get("lot_id")))
        replaced[original["id"]] = copy.deepcopy(original)
    part_ids = {e["lot_id"]: [p["id"] for p in e["parts"]] for e in splits}
    out, tail = [], []
    for lot in lots:
        if lot["id"] in part_ids:
            entry = next(e for e in splits if e["lot_id"] == lot["id"])
            if "placement" in entry and entry["placement"] != PLACEMENT_APPEND:
                raise SplitBlocked("LOTES_REPARTO_INVALIDO:" + str(entry.get("lot_id")))
            k = len(entry["parts"])
            gate: list[str] = []
            for i, part in enumerate(entry["parts"], 1):
                gate = gate + part["elements"]
                row = copy.deepcopy(lot)
                order = [r for r in lot["requirement_ids"] if r in set(part["requirement_ids"])]
                row.update({"id": part["id"], "requirement_ids": order,
                            "depends_on": list(lot.get("depends_on") or [])
                            + ([entry["parts"][i - 2]["id"]] if i > 1 else []),
                            "split_of": lot["id"], "split_part": i, "split_parts": k,
                            "visual_components": list(part["components"]),
                            "visual_elements": list(part["elements"]),
                            **({"visual_gate_elements": list(gate)} if i < k else {})})
                # CHG-1112: the part keeps the lot's reexamined_requirement_ids:
                # it rewrites the same files, so it examines those rules again.
                (tail if i > 1 and entry.get("placement") == PLACEMENT_APPEND else out).append(row)
            continue
        deps = lot.get("depends_on") or []
        if any(d in part_ids for d in deps):
            replaced.setdefault(lot["id"], copy.deepcopy(lot))
            lot = dict(lot, depends_on=[x for d in deps for x in part_ids.get(d, [d])])
        out.append(lot)
    doc["lots"] = out + tail
    doc["topological_order"] = [x for lot_id in document["topological_order"]
                                for x in part_ids.get(lot_id, [lot_id])]
    doc["context_split"] = {"schema_version": SCHEMA, "splits": splits,
                            "replaced": [replaced[k] for k in sorted(replaced)],
                            "topological_order_before": list(document["topological_order"])}
    return _mark_references(doc, references) if references else doc


def _mark_references(doc: dict, references) -> dict:
    by_id = {lot["id"]: lot for lot in doc["lots"]}
    seen: set[str] = set()
    for entry in references:
        if not _valid_reference(entry) or entry["lot_id"] in seen:
            raise SplitBlocked("LOTES_REFERENCIA_INVALIDA:" + str(entry.get("lot_id") if isinstance(entry, dict) else None))
        lot = by_id.get(entry["lot_id"])
        if lot is None or REFERENCES_KEY in lot or lot.get("lot_kind") == "CHARACTERIZATION":
            raise SplitBlocked("LOTES_REFERENCIA_INVALIDA:" + entry["lot_id"])
        seen.add(entry["lot_id"])
        lot[REFERENCES_KEY] = list(entry["material"])
    doc["context_split"]["references"] = [dict(e) for e in references]
    return doc


def add_split(document: dict, entry: dict) -> dict:
    """CHG-1048: one more split on a plan that may already carry splits: the
    whole record applied again to the unsplit plan, so ``reapply`` (PG-06)
    reproduces it exactly. A part is never split again (``splittable``)."""
    record = document.get("context_split") or {}
    done = list(record.get("splits") or [])
    if any(e["lot_id"] == entry["lot_id"] for e in done):
        raise SplitBlocked("LOTES_REPARTO_INVALIDO:" + str(entry.get("lot_id")))
    return apply(unsplit(document), done + [entry], list(record.get("references") or []))


def add_reference(document: dict, entry: dict) -> dict:
    """CHG-1049: one more lot read by exact reference, on a plan that may
    already carry splits and references (the whole record applied again)."""
    record = document.get("context_split") or {}
    refs = list(record.get("references") or [])
    if any(e.get("lot_id") == entry.get("lot_id") for e in refs):
        raise SplitBlocked("LOTES_REFERENCIA_INVALIDA:" + str(entry.get("lot_id")))
    return apply(unsplit(document), list(record.get("splits") or []), refs + [entry])


def unsplit(document: dict) -> dict:
    """The plan before ``apply`` (exact): what PG-04/PG-05 produced."""
    record = document.get("context_split") if isinstance(document, dict) else None
    if not record:
        return document
    if record.get("schema_version") != SCHEMA:
        raise SplitBlocked("LOTES_REPARTO_INVALIDO:SCHEMA")
    replaced = {lot["id"]: lot for lot in record["replaced"]}
    split_of = {p["id"]: e["lot_id"] for e in record["splits"] for p in e["parts"]}
    out, placed = [], set()
    for lot in document["lots"]:
        origin = split_of.get(lot["id"])
        if origin is not None:
            if origin not in placed:
                placed.add(origin)
                out.append(copy.deepcopy(replaced[origin]))
            continue
        restored = copy.deepcopy(replaced.get(lot["id"], lot))
        if record.get("references"):
            restored.pop(REFERENCES_KEY, None)    # CHG-1049: added by apply only
        out.append(restored)
    doc = {k: v for k, v in document.items() if k != "context_split"}
    doc["lots"] = out
    doc["topological_order"] = list(record["topological_order_before"])
    return doc


def reapply(document: dict, stored: dict | None) -> dict:
    """``plan_lots`` replay: the unsplit plan it just computed, with the split
    a stored ``lots.json`` already carries (none: unchanged, byte for byte)."""
    record = (stored or {}).get("context_split") if isinstance(stored, dict) else None
    if not record:
        return document
    if record.get("schema_version") != SCHEMA:
        raise SplitBlocked("LOTES_REPARTO_INVALIDO:SCHEMA")
    doc = apply(document, record["splits"], list(record.get("references") or []))
    if _canonical(doc["context_split"]) != _canonical(record):
        raise SplitBlocked("LOTES_REPARTO_DERIVA")
    return doc


def lot_digest(lot: dict) -> str:
    return hashlib.sha256(_canonical(lot)).hexdigest()


# --- consumers that find a lot by its write paths -----------------------------

TASK_ID_PREFIX = "LF-WORKER-NATIVE-"
FAMILY_SUFFIX = re.compile(r"(?:[2-9]|[1-9][0-9]+)\Z")


def task_of_spec(task_spec: dict) -> str | None:
    """The task name a template's ``task_id`` carries (LF-WORKER-NATIVE-<TASK>)."""
    task_id = task_spec.get("task_id") if isinstance(task_spec, dict) else None
    if not isinstance(task_id, str) or not task_id.startswith(TASK_ID_PREFIX):
        return None
    return task_id[len(TASK_ID_PREFIX):].lower() or None


def narrow(root, request: str, task: str | None, rows: list[dict]) -> list[dict]:
    """The parts of a split lot share its write paths, so a consumer that
    finds "the lot whose write paths are the task's" gets one row per part.
    With more than one row, keep the one the task is bound to in the request's
    chain plan (successors and variants resolve to their lot task first, as
    everywhere else). One row or none: unchanged, so a request without a
    split resolves exactly as before. Any doubt returns ``rows`` unchanged and
    the caller keeps its own "not exactly one" code. Reads files only."""
    if len(rows) < 2 or not isinstance(task, str):
        return rows
    try:
        from pilot.config.project_config import storage_path
        from pilot.orchestrator.lot_recovery import public_task
        root = Path(root)
        bound = public_task(root, request, task)
        folder = storage_path("requests_root", root=root) / request
        candidates = [folder / "chain_plan.json",
                      storage_path("chain_plans_root", root=root) / (request + ".json")]
        path = next(p for p in candidates if p.is_file() and not p.is_symlink())
        plan = json.loads(path.read_text("utf-8"))
        ids = [b.get("lot_id") for b in plan.get("bindings") or []
               if isinstance(b, dict) and b.get("task_name") == bound]
    except Exception:  # noqa: BLE001 - the caller keeps its own code
        return rows
    if len(ids) != 1:
        return rows
    return [row for row in rows if row.get("id") == ids[0]]


def task_name_collision(names: list[str]) -> str | None:
    """A task name that another one extends with a family suffix (the
    variant/successor rule, ``frontend1`` and ``frontend12``): splitting
    must not create one, or a variant could resolve to the wrong lot."""
    for a in names:
        for b in names:
            if a != b and b.startswith(a) and FAMILY_SUFFIX.fullmatch(b[len(a):]):
                return b
    return None


# --- the part's visual material ----------------------------------------------

def part_material(spec: dict, cases: list[dict], elements: list[str]) -> tuple[dict, list[dict]]:
    """(spec without criteria, cases) of one part: its own components'
    composition regions and anatomy, and its own elements' suite cases; the
    rest of the spec (scale, hooks, assets, viewports, themes, visual
    requirements) is screen-level and goes whole. The other regions are named
    (``other_regions``) so the part knows the layout it fits in."""
    from pilot.ux import visual_spec
    own = set(elements)
    out = {k: v for k, v in spec.items() if k != "criteria"}
    composition = []
    for entry in spec.get("composition") or []:
        regions = [r for r in entry.get("regions") or [] if set(r.get("elements") or []) & own]
        others = [r.get("region") for r in entry.get("regions") or [] if r not in regions]
        composition.append({**{k: v for k, v in entry.items() if k != "regions"},
                            "regions": [{**r, "elements": [e for e in r.get("elements") or [] if e in own]}
                                        for r in regions],
                            "other_regions": others})
    out["composition"] = composition
    out["components"] = [c for c in spec.get("components") or [] if c.get("element") in own]
    return out, [c for c in cases if visual_spec.selector_element(spec, c.get("selector")) in own]
