#!/usr/bin/env python3
"""CHG-1260 (P4): the route's EKB as evidence for the Harness rule EKB_PREVENTION_CLOSURE.

The Harness rule (Núcleo, ``EKB_PREVENTION_CLOSURE`` revision 1, effect
BLOQUEAR, still UNBOUND) asks two boolean facts:

- ``ekb_preflight_relevant_valid``: the EKB was consulted, with the lot's
  relevant codes, before the lot executes;
- ``ekb_error_learning_receipt_valid``: a block that closes with a new or
  recurrent error carries the learning receipt of the governed writer.

The route already does both (T56, F4.6): ``route_ekb.lot_context`` writes
``ekb.md`` and ``ekb_manifest.json`` for every lot, and ``route_ekb.record``
sends notified failures to the governed writer, which answers NEW_ERROR or
RECURRENCE with its ``event_id``. This module only turns what exists into the
facts and evidence the Harness expects. It adds nothing to the route:

- Shadow only. It never reads a secret, never calls psql, never writes to the
  EKB nor to any database. ``effect_authority`` is always false and the facts
  are observations, not a gate (rule 8: what works is not removed).
- Evidence by destination from the start (bridge spec §2.9): each document
  names the destination (``pilot/config/destinations.json``) and, when known,
  the code SHA in that repo. Evidence carries only codes, ids, counts and
  sha256 hashes, never EKB text nor code, so it may return to the public
  sandbox from a private product repo.
- Fail-closed and cumulative: every check runs and every failure is listed
  (``domain``, ``code``, ``action``); a fact is true only with zero failures.
- It promotes nothing: the authority of each entry stays as
  ``route_ekb_authority.json`` says (the owner decides promotions).

Three pieces (plan P4):
1. ``preflight`` — the lot's manifest as evidence of the first fact.
2. ``learning`` — the writer's receipts kept as evidence of the second fact
   (``route_ekb.py record --receipts-out`` writes them; the workflow step that
   keeps the file waits for bridge stage E4).
3. ``silent_failures`` — lots that closed INTEGRADO after failed attempts the
   watchdog never notified. They make the second fact due. Owner decision
   (28/12/2026): they are learned under the catalogued code
   ``LOTE_CERRADO_CON_INTENTOS_FALLIDOS``. ``silent_candidates`` turns them
   into rows for ``route_ekb.py record`` (one per lot); this module never
   calls the writer itself, and the workflow step that sends them waits for
   bridge stage E4.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import route_ekb as r  # noqa: E402

SCHEMA = "LF_ROUTE_EKB_HARNESS_EVIDENCE_V1"
RECEIPT_SCHEMA = "LF_ROUTE_EKB_LEARNING_RECEIPT_V1"
RULE = {"rule_code": "EKB_PREVENTION_CLOSURE", "source_revision": 1,
        "source_version_hash": "0a6216bfcfe79231556aa67316c054d7482c1e52fb0bbabe1e4124c68823de06",
        "binding_state": "UNBOUND"}
FACT_PREFLIGHT = "ekb_preflight_relevant_valid"
FACT_LEARNING = "ekb_error_learning_receipt_valid"
MODE = "SHADOW"
# A lookup that ran: ADDED (entries in ekb.md) or EMPTY (ran, nothing matched).
CONSULTED = ("ADDED", "EMPTY")
QUERY_IDS = ["C", "R", "T"]
LEARNED = ("NEW_ERROR", "RECURRENCE")
SHA40 = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
REQUEST = re.compile(r"req-[1-9][0-9]{0,8}")
LOT = re.compile(r"[\w.-]{1,80}")
EXECUTION_ID = r.EXECUTION_ID
MAX_ITEMS = 50
SILENT_CODE = "LOTE_CERRADO_CON_INTENTOS_FALLIDOS"


class EvidenceError(ValueError):
    pass


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def canonical(doc: dict) -> bytes:
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _destinations_module(root: Path):
    spec = importlib.util.spec_from_file_location("lf_destinations_p4",
                                                  root / "pilot/config/destinations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def destination_block(destination: str, *, code_sha: str | None = None,
                      root: Path = ROOT) -> dict:
    """The evidence's destination: id and repo from destinations.json, never guessed."""
    try:
        known = _destinations_module(root).load(root=root)
    except Exception:  # DestinationError or an unreadable file: fail closed
        raise EvidenceError("HARNESS_EKB_DESTINATIONS_INVALID") from None
    # CHG-1223: a listed destination that is off (saly) stays unknown, as in label_destination.
    if destination not in known or not known[destination]["enabled"]:
        raise EvidenceError("HARNESS_EKB_DESTINATION_UNKNOWN")
    if code_sha is not None and not (isinstance(code_sha, str) and SHA40.fullmatch(code_sha)):
        raise EvidenceError("HARNESS_EKB_CODE_SHA_INVALID")
    item = known[destination]
    return {"destination": destination, "repo": item["repo"], "project": item["project"],
            "mode": item["mode"], "code_sha": code_sha, "content": "CODES_AND_HASHES_ONLY"}


def _fail(failures: list, domain: str, code: str, action: str) -> None:
    failures.append({"domain": domain, "code": code, "action": action})


def _report(failures: list, domains: list[str]) -> dict:
    return {"verdict": "FAIL" if failures else "PASS", "failures": failures,
            "failure_count": len(failures), "domains_run": domains, "domains_not_run": []}


def _envelope(kind: str, *, request: str, lot: str | None, destination: dict,
              facts: dict, evidence: dict, report: dict) -> dict:
    doc = {"schema_version": SCHEMA, "kind": kind, "mode": MODE, "rule": RULE,
           "request": request, "lot": lot, "destination": destination,
           "facts": facts, "evidence_payload": evidence, "validation_report": report,
           "effect_authority": False, "writes": 0}
    doc["evidence_sha256"] = sha256(canonical({k: v for k, v in doc.items()}))
    return doc


def _check_identity(request: str, lot: str | None) -> None:
    if not (isinstance(request, str) and REQUEST.fullmatch(request)):
        raise EvidenceError("HARNESS_EKB_REQUEST_INVALID")
    if lot is not None and not (isinstance(lot, str) and LOT.fullmatch(lot)):
        raise EvidenceError("HARNESS_EKB_LOT_INVALID")


# ---------------------------------------------------------------------------
# 1. Preflight: the lot's manifest → ekb_preflight_relevant_valid
# ---------------------------------------------------------------------------
def preflight(manifest_raw: bytes, ekb_md: bytes | None, *, request: str, lot: str,
              destination: dict, area: str | None = None, skill_codes: list[str] | None = None,
              catalog_path: Path = r.CATALOG, cfg: dict | None = None) -> dict:
    """Evidence that the lot consulted the EKB with its relevant codes.

    ``area``/``skill_codes`` (from the lot's registration) bind the manifest to
    the lot; without them the manifest's own profile is re-derived and checked.
    ``catalog_path`` lets a later evaluation use the catalogue of that time.
    """
    _check_identity(request, lot)
    cfg = cfg or r.load_config()
    failures: list = []
    domains = ["MANIFEST", "CONSULTED", "EKB_MD", "CATALOG", "LOT_PROFILE", "RELEVANCE",
               "ACCOUNTED", "QUERIES"]
    try:
        doc = json.loads(manifest_raw)
    except (ValueError, TypeError, UnicodeError):
        doc = None
    if not isinstance(doc, dict) or doc.get("schema_version") != r.MANIFEST_SCHEMA:
        _fail(failures, "MANIFEST", "HARNESS_EKB_MANIFEST_INVALID",
              "Regenerar ekb_manifest.json con route_ekb.lot_context en el registro del lote")
        evidence = {"manifest_sha256": sha256(manifest_raw if isinstance(manifest_raw, bytes) else b"")}
        report = _report(failures, domains)
        report["domains_not_run"] = domains[1:]
        return _envelope("PREFLIGHT", request=request, lot=lot, destination=destination,
                         facts={FACT_PREFLIGHT: False}, evidence=evidence, report=report)
    status = doc.get("status")
    if status not in CONSULTED:
        _fail(failures, "CONSULTED", "HARNESS_EKB_NOT_CONSULTED:" + str(doc.get("omission_reason")),
              "Recuperar la consulta del EKB del lote (secreto de lectura o forma) y registrar de nuevo")
    md_hash = sha256(ekb_md) if ekb_md is not None else None
    if md_hash != doc.get("ekb_md_sha256"):
        _fail(failures, "EKB_MD", "HARNESS_EKB_MD_HASH_MISMATCH",
              "Usar el ekb.md exacto que acompaña al manifiesto del lote")
    if status == "ADDED" and ekb_md is None:
        _fail(failures, "EKB_MD", "HARNESS_EKB_MD_MISSING", "Adjuntar el ekb.md del lote")
    catalog_version = None
    try:
        catalog_version = r.catalog_version(catalog_path)
        catalog = r.load_catalog(catalog_path)
    except r.EkbError:
        catalog = None
        _fail(failures, "CATALOG", "HARNESS_EKB_CATALOG_INVALID",
              "Leer el catálogo de errores de la ruta en la versión del registro")
    if catalog is not None and (doc.get("catalog") or {}).get("version") != catalog_version:
        _fail(failures, "CATALOG", "HARNESS_EKB_CATALOG_VERSION_STALE",
              "Evaluar con el catálogo de la versión del manifiesto (catalog_path)")
    profile = doc.get("lot")
    expected = None
    if area is not None or skill_codes is not None:
        expected = r.lot_profile(area or "", list(skill_codes or []))
    elif isinstance(profile, dict) and isinstance(profile.get("area"), str) \
            and isinstance(profile.get("skills"), list):
        expected = r.lot_profile(profile["area"], profile["skills"])
    if expected is None or profile != expected:
        _fail(failures, "LOT_PROFILE", "HARNESS_EKB_LOT_PROFILE_MISMATCH",
              "El manifiesto debe describir el área y las skills del lote registrado")
    requested = doc.get("codes_requested")
    if not (isinstance(requested, list) and all(isinstance(c, str) for c in requested)):
        requested = None
        _fail(failures, "RELEVANCE", "HARNESS_EKB_CODES_INVALID", "Regenerar el manifiesto")
    elif catalog is not None and expected is not None \
            and requested != r.select_codes(catalog, expected):
        _fail(failures, "RELEVANCE", "HARNESS_EKB_CODES_NOT_RELEVANT",
              "Los códigos pedidos deben ser los del catálogo que aplican al lote")
    codes_section = (doc.get("sections") or {}).get("codes") if status in CONSULTED else None
    returned, not_found = [], []
    if status in CONSULTED and requested is not None:
        if not isinstance(codes_section, dict):
            _fail(failures, "ACCOUNTED", "HARNESS_EKB_CODES_SECTION_MISSING", "Regenerar el manifiesto")
        else:
            returned = sorted({x.get("codigo") for x in codes_section.get("returned") or []
                               if isinstance(x, dict) and isinstance(x.get("codigo"), str)})
            omitted = {x.get("codigo") for x in codes_section.get("omitted") or [] if isinstance(x, dict)}
            not_found = sorted(c for c in codes_section.get("not_found") or [] if isinstance(c, str))
            listed_out = codes_section.get("omitted_not_listed") or 0
            missing = set(requested) - set(returned) - omitted - set(not_found)
            if missing and not listed_out:
                _fail(failures, "ACCOUNTED", "HARNESS_EKB_CODES_UNACCOUNTED:" + str(len(missing)),
                      "Cada código pedido debe figurar como devuelto, omitido con razón o no encontrado")
    queries = doc.get("queries") or []
    if status in CONSULTED:
        ids = [q.get("id") for q in queries if isinstance(q, dict)]
        if ids != QUERY_IDS:
            _fail(failures, "QUERIES", "HARNESS_EKB_QUERIES_INCOMPLETE",
                  "La consulta del lote debe correr las tres búsquedas C, R y T")
        elif requested is not None and queries[0].get("p_codes") != requested:
            _fail(failures, "QUERIES", "HARNESS_EKB_QUERY_CODES_MISMATCH", "Regenerar el manifiesto")
        if doc.get("lookup_function") != cfg["lookup_function"]:
            _fail(failures, "QUERIES", "HARNESS_EKB_LOOKUP_FUNCTION_MISMATCH",
                  "La consulta debe usar la función nombrada en route_ekb.json")
    authorities = sorted({x.get("autoridad") for s in (doc.get("sections") or {}).values()
                          if isinstance(s, dict) for x in s.get("returned") or []
                          if isinstance(x, dict)} - {None})
    evidence = {"manifest_sha256": sha256(manifest_raw), "ekb_md_sha256": md_hash,
                "manifest_status": status, "catalog_version": catalog_version,
                "codes_requested": (requested or [])[:MAX_ITEMS],
                "codes_returned": returned[:MAX_ITEMS], "codes_not_found": not_found[:MAX_ITEMS],
                "authorities_seen": authorities,
                "queries": [q.get("id") for q in queries if isinstance(q, dict)]}
    return _envelope("PREFLIGHT", request=request, lot=lot, destination=destination,
                     facts={FACT_PREFLIGHT: not failures}, evidence=evidence,
                     report=_report(failures, domains))


# ---------------------------------------------------------------------------
# 2. Learning receipt: what route_ekb.record got back, kept as a file
# ---------------------------------------------------------------------------
def receipt_document(candidates: list, results: list, *, execution_id: str) -> dict:
    """The writer's answers paired with their candidates (route_ekb.record order)."""
    if not (isinstance(execution_id, str) and EXECUTION_ID.fullmatch(execution_id)):
        raise EvidenceError("HARNESS_EKB_EXECUTION_ID")
    items = []
    for cand, res in zip(candidates[:20], results):
        cand = cand if isinstance(cand, dict) else {}
        res = res if isinstance(res, dict) else {}
        items.append({"candidate": {k: cand.get(k) for k in ("code", "run_id", "request")},
                      "status": res.get("status"), "codigo": res.get("codigo"),
                      "event_id": res.get("event_id"), "frequency_after": res.get("frequency_after"),
                      **({"reason": res["reason"]} if isinstance(res.get("reason"), str) else {})})
    doc = {"schema_version": RECEIPT_SCHEMA, "execution_id": execution_id,
           "writer_function": r.load_config()["writer_function"], "items": items,
           "unpaired_candidates": max(0, min(len(candidates), 20) - len(results))}
    doc["receipt_sha256"] = sha256(canonical(doc))
    return doc


def _receipt_ok(item: dict) -> bool:
    return (item.get("status") in LEARNED and isinstance(item.get("codigo"), str)
            and r.CODE.fullmatch(item["codigo"]) is not None
            and item["codigo"] == r.route_code(str((item.get("candidate") or {}).get("code")))
            and item.get("event_id") not in (None, "")
            and type(item.get("frequency_after")) is int and item["frequency_after"] >= 1)


def learning(receipts: list[dict], *, request: str, destination: dict,
             silent: dict | None = None, lot: str | None = None) -> dict:
    """ekb_error_learning_receipt_valid for the request's closure.

    Due when a candidate exists (a notified failure) or a lot closed after
    failed attempts (``silent``). Not due → the fact is null (NOT_APPLICABLE).
    """
    _check_identity(request, lot)
    failures: list = []
    domains = ["RECEIPT_SHAPE", "RECEIPT_ITEMS", "SILENT_FAILURES"]
    learned, items_seen = [], 0
    for doc in receipts:
        if not (isinstance(doc, dict) and doc.get("schema_version") == RECEIPT_SCHEMA
                and doc.get("receipt_sha256") == sha256(canonical(
                    {k: v for k, v in doc.items() if k != "receipt_sha256"}))):
            _fail(failures, "RECEIPT_SHAPE", "HARNESS_EKB_RECEIPT_INVALID",
                  "Usar el archivo exacto de route_ekb.py record --receipts-out")
            continue
        if doc.get("unpaired_candidates"):
            _fail(failures, "RECEIPT_ITEMS", "HARNESS_EKB_RECEIPT_UNPAIRED",
                  "Cada candidato debe tener respuesta del writer")
        for item in doc.get("items") or []:
            cand = item.get("candidate") or {}
            if cand.get("request") not in (None, request):
                continue
            items_seen += 1
            if _receipt_ok(item):
                learned.append({"codigo": item["codigo"], "status": item["status"],
                                "event_id": item["event_id"], "run_id": cand.get("run_id"),
                                "receipt_sha256": doc["receipt_sha256"]})
            else:
                _fail(failures, "RECEIPT_ITEMS",
                      "HARNESS_EKB_NOT_LEARNED:" + str(item.get("status")) + ":" + str(cand.get("code")),
                      "Catalogar el código en route_error_catalog.json o recuperar el writer, y registrar")
    silent_lots = (silent or {}).get("lots") or []
    silent_code = r.route_code(SILENT_CODE)
    learned_runs = {x["run_id"] for x in learned if x["codigo"] == silent_code}
    for row in silent_lots:
        runs = {a.get("run_id") for a in row.get("failed_attempts") or []} - {None}
        if not runs & learned_runs:
            _fail(failures, "SILENT_FAILURES",
                  "HARNESS_EKB_SILENT_FAILURE_UNLEARNED:" + row["task"],
                  "Registrar el lote con " + SILENT_CODE + " (silent --candidates-out y "
                  "route_ekb.py record; el paso del workflow espera a E4)")
    due = bool(items_seen or silent_lots or any(f["domain"] == "RECEIPT_SHAPE" for f in failures))
    evidence = {"due": due, "learned": learned[:MAX_ITEMS], "items_seen": items_seen,
                "silent_failure_lots": [row["task"] for row in silent_lots][:MAX_ITEMS],
                "silent_evidence_sha256": (silent or {}).get("evidence_sha256")}
    report = _report(failures, domains)
    return _envelope("LEARNING", request=request, lot=lot, destination=destination,
                     facts={FACT_LEARNING: (not failures) if due else None},
                     evidence=evidence, report=report)


# ---------------------------------------------------------------------------
# 3. Lots that closed INTEGRADO after failed attempts nobody notified
# ---------------------------------------------------------------------------
def silent_failures(memory: dict, *, request: str, destination: dict,
                    notified_run_ids: set[int] | frozenset[int] = frozenset()) -> dict:
    """From ``request_memory.build`` (public markers of the request only).

    A lot with a verdict INTEGRADO whose family has attempts that did not
    PASS, and whose run was not notified by the watchdog, closed with a
    silent failure. Listed only (shadow): codes, ids and rule hashes.
    """
    _check_identity(request, None)
    if not (isinstance(memory, dict) and memory.get("request") == request
            and isinstance(memory.get("attempts"), list)
            and isinstance(memory.get("lot_verdicts"), list)):
        raise EvidenceError("HARNESS_EKB_MEMORY_INVALID")
    family_of = _family_of()
    lots = []
    verdicts = [v for v in memory["lot_verdicts"] if isinstance(v, dict) and isinstance(v.get("task"), str)]
    # Each attempt belongs to one lot: the longest lot task of its family (request_memory.family_of).
    originals = {v["task"]: v["task"] for v in verdicts}
    closed = sorted({v["task"] for v in verdicts if v.get("outcome") == "INTEGRADO"})
    for task in closed:
        failed = [a for a in memory["attempts"]
                  if isinstance(a, dict) and isinstance(a.get("task"), str)
                  and family_of(originals, a["task"]) == task and a.get("result") != "PASS"
                  and a.get("run_id") not in notified_run_ids]
        if not failed:
            continue
        lots.append({"task": task, "failed_attempts": [
            {"task": a["task"], "attempt": a.get("attempt"), "run_id": a.get("run_id"),
             "result": a.get("result"), "defect_type": a.get("defect_type"),
             "rule_scope": a.get("rule_scope"), "rule_sha256": a.get("rule_sha256"),
             "proposal_sha": a.get("proposal_sha")}
            for a in sorted(failed, key=lambda a: (a["task"], a.get("attempt") or 0))][:MAX_ITEMS],
            "registration": "PENDING_E4"})
    doc = {"schema_version": SCHEMA, "kind": "SILENT_FAILURES", "mode": MODE,
           "request": request, "destination": destination, "lots": lots,
           "memory_sha256": sha256(canonical(memory)),
           "effect_authority": False, "writes": 0}
    doc["evidence_sha256"] = sha256(canonical(doc))
    return doc


def silent_candidates(silent: dict) -> list[dict]:
    """Rows for ``route_ekb.record``: one per silent lot, its first failed run."""
    if not (isinstance(silent, dict) and silent.get("kind") == "SILENT_FAILURES"
            and silent.get("evidence_sha256") == sha256(canonical(
                {k: v for k, v in silent.items() if k != "evidence_sha256"}))):
        raise EvidenceError("HARNESS_EKB_SILENT_INVALID")
    rows = []
    for lot in silent["lots"]:
        runs = [a["run_id"] for a in lot["failed_attempts"]
                if type(a.get("run_id")) is int and a["run_id"] > 0]
        if runs:
            rows.append({"code": SILENT_CODE, "run_id": runs[0], "request": silent["request"]})
    return rows[:20]


def _family_of():
    spec = importlib.util.spec_from_file_location("lf_request_memory_p4",
                                                  ROOT / "pilot/orchestrator/request_memory.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.family_of


# ---------------------------------------------------------------------------
# CLI (offline; files in, one JSON file out, outside the checkout)
# ---------------------------------------------------------------------------
def _read_json_lines(path: Path) -> list:
    if not path.is_file() or path.is_symlink():
        raise EvidenceError("HARNESS_EKB_INPUT_MISSING")
    rows = []
    for line in path.read_text("utf-8").splitlines()[:200]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            rows.append({})
    return rows


def _write(out: Path, doc: dict) -> None:
    if r._inside_repo(out):
        raise EvidenceError("HARNESS_EKB_OUT_INSIDE_REPO")
    out.write_bytes(canonical(doc))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("preflight", "learning", "silent"):
        p = sub.add_parser(name)
        p.add_argument("--request", required=True)
        p.add_argument("--destination", default="sandbox")
        p.add_argument("--code-sha")
        p.add_argument("--out", required=True, help="JSON file outside the repo checkout")
    pf = sub.choices["preflight"]
    pf.add_argument("--lot", required=True)
    pf.add_argument("--manifest", required=True)
    pf.add_argument("--ekb-md")
    pf.add_argument("--area")
    pf.add_argument("--skill", action="append")
    pf.add_argument("--catalog", default=str(r.CATALOG))
    ln = sub.choices["learning"]
    ln.add_argument("--receipts", action="append", default=[])
    ln.add_argument("--silent")
    sl = sub.choices["silent"]
    sl.add_argument("--memory", required=True, help="request_memory.build JSON")
    sl.add_argument("--notified", help="watchdog candidates JSONL (their run_id are excluded)")
    sl.add_argument("--candidates-out", help="JSONL for route_ekb.py record, outside the checkout")
    a = ap.parse_args(argv)
    try:
        dest = destination_block(a.destination, code_sha=a.code_sha)
        if a.cmd == "preflight":
            md = Path(a.ekb_md).read_bytes() if a.ekb_md else None
            doc = preflight(Path(a.manifest).read_bytes(), md, request=a.request, lot=a.lot,
                            destination=dest, area=a.area, skill_codes=a.skill,
                            catalog_path=Path(a.catalog))
            summary = {FACT_PREFLIGHT: doc["facts"][FACT_PREFLIGHT]}
        elif a.cmd == "learning":
            receipts = [json.loads(Path(p).read_text("utf-8")) for p in a.receipts]
            silent = json.loads(Path(a.silent).read_text("utf-8")) if a.silent else None
            doc = learning(receipts, request=a.request, destination=dest, silent=silent)
            summary = {FACT_LEARNING: doc["facts"][FACT_LEARNING]}
        else:
            memory = json.loads(Path(a.memory).read_text("utf-8"))
            notified = set()
            if a.notified:
                notified = {row.get("run_id") for row in _read_json_lines(Path(a.notified))
                            if isinstance(row, dict) and type(row.get("run_id")) is int}
            doc = silent_failures(memory, request=a.request, destination=dest,
                                  notified_run_ids=notified)
            summary = {"silent_failure_lots": len(doc["lots"])}
            if a.candidates_out:
                out = Path(a.candidates_out)
                if r._inside_repo(out):
                    raise EvidenceError("HARNESS_EKB_OUT_INSIDE_REPO")
                rows = silent_candidates(doc)
                out.write_text("".join(json.dumps(x) + "\n" for x in rows), "utf-8")
                summary["candidates"] = len(rows)
        _write(Path(a.out), doc)
        print(json.dumps({"status": "HARNESS_EKB_EVIDENCE", "kind": a.cmd, **summary,
                          "evidence_sha256": doc["evidence_sha256"]}))
    except (EvidenceError, r.EkbError, OSError, ValueError) as exc:
        code = str(exc) if isinstance(exc, (EvidenceError, r.EkbError)) else "HARNESS_EKB_INPUT_INVALID"
        print(json.dumps({"status": "BLOCKED", "reason": code}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
