"""CHG-1019: prove that what main already holds meets a rule's NEW content
(owner decision, 16/12/2026), in SHADOW.

CHG-0978 reuses a rule as is only when its content fingerprint is the one it
had when implemented; any change programs it again. Some changes are already
met by main (for example, a ficha that adds to one seed row a hash source
its peer rows already declared, when the existing migration already seeds that
row with the same hash; the motivating case is in EQUIVALENCIA_CONTENIDO.md). This module demonstrates it, generally, in three steps:

1. **Exact delta.** The content the registry entry implemented is rebuilt
   from the implementing request's ``analysis.json`` at the entry's merge
   commit (rule_fingerprint.content) and must hash to the registered
   fingerprint; otherwise nothing is proven (``DELTA_NO_REPRODUCIBLE``). The
   delta is the list of leaves that differ (added, removed, changed).
2. **One verifier for the whole delta.** A verifier of the catalog claims a
   delta only if every leaf is within its reach and proves each one against
   main's tree at the request's base commit. No verifier, or any leaf it
   cannot prove: ``NO_VERIFICADA`` and the lot is planned as today.
3. **Report.** In SHADOW, T7 prints what it would avoid
   (``T7_CONTENT_EQUIVALENCE:SHADOW:…``); the receipt, the plan, the ledger
   and every replay stay byte for byte as they are.

Catalog (v1):

* ``DATA_SEED`` (scope DATA, every leaf under ``/schema/seed``, no removal):
  main's migrations of the DATA migrations root are applied, in Flyway order,
  to a throwaway database of the disposable PostgreSQL T7 already runs (the
  selector's server, ``SELECTOR_EXP_TEST_DSN``); then
  (a) every seed row of the new content matches exactly one table row on the
      seed keys that are table columns; and
  (b) a seed key that is not a column (``password_hash_source``) that a row
      newly declares is met as its peers meet it: the rows that already
      declared the same key and value in the registered content. Every
      column whose value is the same in all those peers must have that value
      in the new row too. A key no peer declared: ``SIN_PARES``.
  The database is dropped afterwards; nothing else is written.

No GitHub call (API_CALLS:T7_CONTENT_EQUIVALENCE:0): git and the local
database only. No exam, reference or oracle is read (rule 4).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

VERSION = "SBX_RULE_EQUIVALENCE_V1"
VERIFIED = "VERIFICADA"
NOT_VERIFIED = "NO_VERIFICADA"
AVOIDABLE_EVIDENCE = frozenset({"registered_rule_content_changed", "schema_module"})
DSN_ENV = "SELECTOR_EXP_TEST_DSN"
_IDENT = re.compile(r"[a-z_][a-z0-9_]{0,62}\Z")
_SEED = re.compile(r"/schema/seed\[([0-9]+)\]/([A-Za-z_][A-Za-z0-9_]*)\Z")
_DB_TIMEOUT = 120


class EquivalenceError(ValueError):
    pass


# --- 1. exact delta ---------------------------------------------------------

def _canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def registered_content(git_root: Path, entry: dict, rule: str, area) -> tuple[dict | None, str]:
    """(content the entry implemented, reason). The content must hash to the
    fingerprint the registry holds (or derives) for the entry."""
    from pilot.orchestrator import rule_fingerprint
    expected = rule_fingerprint.registered(git_root, entry, rule)
    commit, request = entry.get("merge_sha"), entry.get("request")
    if expected is None or not isinstance(commit, str) or not isinstance(request, str):
        return None, "DELTA_SIN_HUELLA_REGISTRADA"
    package = rule_fingerprint._package_at(Path(git_root), commit, request)
    content = None if package is None else rule_fingerprint.content(package, rule, area)
    if content is None or hashlib.sha256(_canonical(content)).hexdigest() != expected:
        return None, "DELTA_NO_REPRODUCIBLE"
    return content, "OK"


def delta(old, new, path: str = "") -> list[dict]:
    """Leaves that differ. Lists of the same length are compared by position;
    otherwise the whole list is one changed leaf."""
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(set(old) | set(new)):
            here = f"{path}/{key}"
            if key not in old:
                out.append({"op": "ADD", "path": here, "new": new[key]})
            elif key not in new:
                out.append({"op": "DEL", "path": here, "old": old[key]})
            else:
                out += delta(old[key], new[key], here)
        return out
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        out = []
        for i, (a, b) in enumerate(zip(old, new)):
            out += delta(a, b, f"{path}[{i}]")
        return out
    return [] if old == new else [{"op": "CHG", "path": path, "old": old, "new": new}]


# --- 2. verifiers -------------------------------------------------------------

def _psql(dsn: str, *args: str, stdin: str | None = None) -> str:
    done = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-d", dsn, *args],
                          input=stdin, capture_output=True, text=True, timeout=_DB_TIMEOUT)
    if done.returncode != 0:
        raise EquivalenceError("EQUIVALENCIA_BASE_FALLO")
    return done.stdout


def _with_database(dsn: str, name: str) -> str:
    base, _, _query = dsn.partition("?")
    return base.rsplit("/", 1)[0] + "/" + name


def _migrations(root: Path) -> list[tuple[int, str]]:
    from pilot.orchestrator import atomize, schema_index
    rows = []
    for _, _, rel in schema_index.migration_files(root, atomize._migrations_root()):
        match = schema_index.MIGRATION.fullmatch(Path(rel).name)
        if match:
            rows.append((int(match.group(1)), rel))
    if not rows or len({v for v, _ in rows}) != len(rows):
        raise EquivalenceError("EQUIVALENCIA_SIN_MIGRACIONES")
    return sorted(rows)


def table_rows(root: Path, table: str, *, dsn: str | None = None) -> tuple[list[dict], dict]:
    """Rows of ``table`` after applying main's migrations (``root`` is a tree
    of the base commit) to a throwaway database. Returns (rows, evidence)."""
    dsn = dsn if dsn is not None else os.environ.get(DSN_ENV, "")
    if not dsn:
        raise EquivalenceError("EQUIVALENCIA_SIN_BASE")
    if not _IDENT.fullmatch(table or ""):
        raise EquivalenceError("EQUIVALENCIA_TABLA_INVALIDA")
    migrations = _migrations(root)
    digest = hashlib.sha256()
    for _, rel in migrations:
        digest.update(rel.encode() + b"\0" + (root / rel).read_bytes() + b"\0")
    name = "sbx_equiv_" + digest.hexdigest()[:16] + f"_{os.getpid()}"
    _psql(dsn, "-c", f'DROP DATABASE IF EXISTS "{name}"')
    _psql(dsn, "-c", f'CREATE DATABASE "{name}"')
    try:
        scratch = _with_database(dsn, name)
        for _, rel in migrations:
            _psql(scratch, "-1", "-f", str(root / rel))
        raw = _psql(scratch, "-A", "-t", "-c",
                    f"SELECT coalesce(json_agg(row_to_json(t)), '[]') FROM {table} t")
    finally:
        _psql(dsn, "-c", f'DROP DATABASE IF EXISTS "{name}"')
    rows = json.loads(raw.strip() or "[]")
    return rows, {"migrations": [rel for _, rel in migrations],
                  "migrations_sha256": digest.hexdigest(), "table": table, "rows": len(rows)}


def _text(value) -> str | None:
    return None if value is None else value if isinstance(value, str) else json.dumps(value)


def verify_data_seed(old: dict, new: dict, changes: list[dict], root: Path, *,
                     rows_of=table_rows) -> dict:
    """DATA_SEED: the new seed is met by main's migrated table (see module doc)."""
    schema_old, schema_new = old.get("schema") or {}, new.get("schema") or {}
    table, columns = schema_new.get("table"), schema_new.get("columns")
    seed_old, seed_new = schema_old.get("seed"), schema_new.get("seed")
    if (not isinstance(columns, dict) or not isinstance(seed_new, list) or not isinstance(seed_old, list)
            or table != schema_old.get("table") or columns != schema_old.get("columns")
            or len(seed_old) != len(seed_new)
            or not all(isinstance(r, dict) for r in seed_old + seed_new)):
        return {"result": NOT_VERIFIED, "reason": "SEMILLA_FORMA_DISTINTA"}
    rows, evidence = rows_of(root, table)
    keyed = [k for k in sorted({k for r in seed_new for k in r}) if k in columns]
    if not keyed:
        return {"result": NOT_VERIFIED, "reason": "SEMILLA_SIN_COLUMNAS", "evidence": evidence}

    def match(seed_row: dict) -> list[dict]:
        return [r for r in rows if all(_text(r.get(k)) == _text(seed_row.get(k))
                                       for k in keyed if k in seed_row)]

    proofs = []
    # (a) every seed row of the new content is in the table, on its column keys.
    matched = []
    for i, seed_row in enumerate(seed_new):
        found = match(seed_row)
        if len(found) != 1:
            return {"result": NOT_VERIFIED, "reason": f"SEMILLA_FILA_NO_CUMPLE:{i}",
                    "evidence": evidence}
        matched.append(found[0])
    # (b) each non-column key a row newly declares is met as its peers meet it.
    for change in changes:
        index, key = int(_SEED.fullmatch(change["path"]).group(1)), _SEED.fullmatch(change["path"]).group(2)
        if key in columns:
            proofs.append({"path": change["path"], "by": "columna", "column": key})
            continue
        value = seed_new[index].get(key)
        peers = [j for j, r in enumerate(seed_old) if j != index and key in r
                 and _text(r.get(key)) == _text(value)
                 and _text(seed_new[j].get(key)) == _text(value)]
        if change["op"] == "DEL" or value is None:
            return {"result": NOT_VERIFIED, "reason": f"SEMILLA_CLAVE_RETIRADA:{change['path']}",
                    "evidence": evidence}
        if not peers:
            return {"result": NOT_VERIFIED, "reason": f"SIN_PARES:{change['path']}",
                    "evidence": evidence}
        names = sorted({c for r in rows for c in r})
        shared = [c for c in names if c not in keyed
                  and len({_text(matched[j].get(c)) for j in peers}) == 1]
        differs = [c for c in shared if _text(matched[index].get(c)) != _text(matched[peers[0]].get(c))]
        if not shared or differs:
            return {"result": NOT_VERIFIED,
                    "reason": f"SEMILLA_DISTINTA_A_SUS_PARES:{change['path']}:" + ",".join(differs or ["-"]),
                    "evidence": evidence}
        proofs.append({"path": change["path"], "by": "pares", "peers": peers,
                       "same_columns": shared})
    return {"result": VERIFIED, "verifier": "DATA_SEED", "proofs": proofs, "evidence": evidence}


def _claims_data_seed(scope: str, changes: list[dict]) -> bool:
    return scope == "DATA" and bool(changes) and all(
        c["op"] in ("ADD", "CHG", "DEL") and _SEED.fullmatch(c["path"]) for c in changes)


CATALOG = (("DATA_SEED", _claims_data_seed, verify_data_seed),)


def verify(old: dict, new: dict, root: Path, *, rows_of=table_rows) -> dict:
    changes = delta(old, new)
    scope = new.get("scope", "*")
    shown = [{k: c[k] for k in ("op", "path")} for c in changes]
    for name, claims, check in CATALOG:
        if claims(scope, changes):
            try:
                result = check(old, new, changes, root, rows_of=rows_of)
            except EquivalenceError as exc:
                result = {"result": NOT_VERIFIED, "reason": str(exc)}
            return {"verifier": name, "delta": shown, **result}
    return {"verifier": None, "delta": shown, "result": NOT_VERIFIED, "reason": "SIN_VERIFICADOR"}


# --- 3. per request -----------------------------------------------------------

def evaluate(package: dict, registry: dict, root: Path, reuse: dict, *, rows_of=table_rows,
             git_root: Path | None = None) -> dict:
    """Every requirement the receipt programs again only because its rule's
    content changed: is the new content already met by main? ``root`` is the
    base tree; ``git_root`` (default ``root``) the repository whose history
    holds the registered merges (PG-06 replays from a view without git)."""
    git_root = root if git_root is None else git_root
    from pilot.orchestrator import reuse_assessment, rule_fingerprint
    decisions = {r.get("requirement_id"): r for r in reuse.get("obligations") or []
                 if isinstance(r, dict)}
    out = []
    for requirement in package.get("requirements") or []:
        rid, rule = requirement.get("requirement_id"), requirement.get("source_requirement_id")
        row = decisions.get(rid) or {}
        kind = (row.get("evidence") or {}).get("kind")
        if kind not in AVOIDABLE_EVIDENCE or not isinstance(rule, str):
            continue
        entry = reuse_assessment.registry_entry(registry, requirement)
        if entry is None:
            continue
        area = reuse_assessment._scope_area(requirement)
        current = rule_fingerprint.content(package, rule, area)
        registered = rule_fingerprint.registered(git_root, entry, rule)
        if current is None or registered == hashlib.sha256(_canonical(current)).hexdigest():
            continue
        item = {"requirement_id": rid, "rule_code": rule, "area": area,
                "decision": row.get("decision"), "registered": registered,
                "current": hashlib.sha256(_canonical(current)).hexdigest(),
                "merge_sha": entry.get("merge_sha")}
        old, reason = registered_content(git_root, entry, rule, area)
        if old is None:
            item.update(result=NOT_VERIFIED, reason=reason, verifier=None, delta=[])
        else:
            item.update(verify(old, current, root, rows_of=rows_of))
        out.append(item)
    return {"version": VERSION, "requirements": out}


def avoidable_lots(report: dict, lots: dict | None) -> list[dict]:
    """Implementing lots whose every requirement is VERIFICADA (and the
    characterization lots of those lots)."""
    verified = {r["requirement_id"] for r in report.get("requirements") or []
                if r.get("result") == VERIFIED}
    out = []
    for lot in (lots or {}).get("lots") or []:
        if not isinstance(lot, dict) or lot.get("lot_kind"):
            continue
        rids = lot.get("requirement_ids") or []
        if rids and all(rid in verified for rid in rids):
            out.append({"lot": lot.get("id"), "area": lot.get("area"), "requirement_ids": sorted(rids)})
    gone = {x["lot"] for x in out}
    for lot in (lots or {}).get("lots") or []:
        if isinstance(lot, dict) and lot.get("lot_kind") and lot.get("characterizes_lot") in gone:
            out.append({"lot": lot.get("id"), "area": lot.get("area"),
                        "characterizes": lot.get("characterizes_lot")})
    return out


def shadow_lines(report: dict, lots: dict | None) -> list[str]:
    lines = []
    for item in report.get("requirements") or []:
        tail = (item.get("verifier") or "-") if item["result"] == VERIFIED else item.get("reason", "-")
        lines.append(f"T7_CONTENT_EQUIVALENCE:SHADOW:{item['rule_code']}:{item.get('area') or '-'}:"
                     f"{item['result']}:{tail}")
    for lot in avoidable_lots(report, lots):
        lines.append(f"T7_CONTENT_EQUIVALENCE:SHADOW:LOTE_EVITABLE:{lot['lot']}:{lot['area']}")
    lines.append("API_CALLS:T7_CONTENT_EQUIVALENCE:0")
    return lines


def shadow(root: Path, slug: str, package: dict, lots: dict | None) -> list[str]:
    """T7 hook (SHADOW): never raises, never writes a file of the request."""
    try:
        from pilot.config.project_config import storage_path
        folder = storage_path("requests_root", root=root) / slug
        reuse = json.loads((folder / "reuse_assessment.json").read_text("utf-8"))
        registry = json.loads((root / "pilot/registry/implemented.json").read_text("utf-8"))
        report = evaluate(package, registry, root, reuse)
        return shadow_lines(report, lots)
    except Exception as exc:  # noqa: BLE001 - shadow: report, never stop T7
        return [f"T7_CONTENT_EQUIVALENCE:SHADOW:ERROR:{type(exc).__name__}",
                "API_CALLS:T7_CONTENT_EQUIVALENCE:0"]


# --- ENFORCED (CHG-1020) -------------------------------------------------------
#
# The mode lives in content_equivalence_v1.json. ENFORCED: a NEW request's
# receipt records the policy {version, base_commit} and every VERIFICADA row
# is reused as is with the proof as evidence, so its lot is not planned.
# SHADOW (the way back): new requests are planned as today and T7 only
# reports. Whatever the mode, a stored receipt is replayed as it was written:
# with the policy, from its stored verdict (no database: the delta and the
# migrations' sha256 are checked again with git); without it, untouched.

EQUIVALENT_EVIDENCE = "registered_rule_content_equivalent"
CONFIG = Path(__file__).resolve().with_name("content_equivalence_v1.json")
CONFIG_VERSION = "SBX_RULE_EQUIVALENCE_STAGE_V1"
MODES = ("SHADOW", "ENFORCED")
_SHA40 = re.compile(r"[0-9a-f]{40}\Z")


def mode(path: Path = CONFIG) -> tuple[str, str | None]:
    """(mode, problem). An unreadable or invalid config is SHADOW: the safe
    side is planning the lot as today."""
    try:
        data = json.loads(Path(path).read_text("utf-8"))
    except (OSError, ValueError):
        return "SHADOW", "CONFIG_ILEGIBLE"
    if not isinstance(data, dict) or data.get("schema_version") != CONFIG_VERSION \
            or data.get("mode") not in MODES:
        return "SHADOW", "CONFIG_INVALIDA"
    return data["mode"], None


def policy(base_sha: str) -> dict:
    return {"version": VERSION, "base_commit": base_sha}


def policy_valid(value) -> bool:
    return (isinstance(value, dict) and set(value) == {"version", "base_commit"}
            and value["version"] == VERSION and isinstance(value["base_commit"], str)
            and bool(_SHA40.fullmatch(value["base_commit"])))


def _git_bytes(root: Path, commit: str, rel: str) -> bytes | None:
    done = subprocess.run(["git", "-C", str(root), "show", f"{commit}:{rel}"],
                          capture_output=True, timeout=60)
    return done.stdout if done.returncode == 0 else None


def migrations_digest_at(root: Path, commit: str, migrations: list) -> str | None:
    """The table_rows digest of ``migrations`` as they are at ``commit``."""
    if not isinstance(migrations, list) or not migrations:
        return None
    digest = hashlib.sha256()
    for rel in migrations:
        data = _git_bytes(root, commit, rel) if isinstance(rel, str) else None
        if data is None:
            return None
        digest.update(rel.encode() + b"\0" + data + b"\0")
    return digest.hexdigest()


def _no_database(root: Path, table: str):
    raise EquivalenceError("EQUIVALENCIA_SIN_BASE")


def replay_proof(stored: dict, package: dict, registry: dict, root: Path, reuse: dict,
                 rule_policy: dict, *, git_root: Path | None = None) -> dict:
    """The proof of a stored receipt, without a database: each stored
    equivalent row must still have the same registered and current
    fingerprints, merge, delta and verifier claim, and its migrations must
    hash as recorded at the policy's base commit. Anything else is a drift."""
    from pilot.orchestrator.reuse_assessment import ReuseBlocked
    kept = {row.get("requirement_id"): row["evidence"] for row in stored.get("obligations") or []
            if isinstance(row, dict) and isinstance(row.get("evidence"), dict)
            and row["evidence"].get("kind") == EQUIVALENT_EVIDENCE}
    git_root = root if git_root is None else git_root
    fresh = evaluate(package, registry, root, reuse, rows_of=_no_database, git_root=git_root)
    claims = {name: claim for name, claim, _ in CATALOG}
    out = []
    for item in fresh["requirements"]:
        evidence = kept.pop(item["requirement_id"], None)
        if evidence is None:
            out.append({**item, "result": NOT_VERIFIED, "reason": "NO_EQUIVALENTE_EN_EL_RECIBO"})
            continue
        base = evidence.get("base") or {}
        changes = [{"op": c.get("op"), "path": c.get("path")} for c in evidence.get("delta") or []
                   if isinstance(c, dict)]
        same = (evidence.get("key") == item["rule_code"] and evidence.get("merge_sha") == item["merge_sha"]
                and evidence.get("registered") == item["registered"]
                and evidence.get("current") == item["current"]
                and evidence.get("delta") == item.get("delta")
                and evidence.get("verifier") in claims
                and claims[evidence["verifier"]](item.get("area") or "*", changes)
                and base.get("migrations_sha256") is not None
                and migrations_digest_at(git_root, rule_policy["base_commit"], base.get("migrations"))
                == base.get("migrations_sha256"))
        if not same:
            raise ReuseBlocked("REUTILIZACION_INDETERMINADA:EQUIVALENCIA_DRIFT")
        out.append({**{k: v for k, v in item.items() if k != "reason"}, "result": VERIFIED,
                    "verifier": evidence["verifier"], "proofs": evidence.get("proofs", []),
                    "evidence": base})
    if kept:
        raise ReuseBlocked("REUTILIZACION_INDETERMINADA:EQUIVALENCIA_DRIFT")
    return {"version": VERSION, "requirements": out}


def apply(reuse: dict, report: dict, registry: dict, root: Path, rule_policy: dict | None = None) -> dict:
    """The receipt of the ENFORCED mode: a VERIFICADA row is reused as is
    (read-only context of its registry entry) with the proof as evidence."""
    from pilot.orchestrator import reuse_assessment
    proven = {r["requirement_id"]: r for r in report.get("requirements") or []
              if r.get("result") == VERIFIED}
    rows = []
    for row in reuse.get("obligations") or []:
        item = proven.get(row.get("requirement_id"))
        if item is None:
            rows.append(row)
            continue
        entry = next(e for e in registry.get("entries") or []
                     if e.get("merge_sha") == item["merge_sha"] and item["rule_code"] in (e.get("rule_codes") or [])
                     and e.get("area") == item["area"])
        context = reuse_assessment._verified_context(root, entry)
        rows.append({"requirement_id": row["requirement_id"], "decision": "REUSE_AS_IS",
                     "path": context[0]["path"], "sha256": context[0]["sha256"], "write_paths": [],
                     "evidence": {"kind": EQUIVALENT_EVIDENCE, "key": item["rule_code"],
                                  "merge_sha": item["merge_sha"], "registered": item["registered"],
                                  "current": item["current"], "verifier": item["verifier"],
                                  "delta": item["delta"], "proofs": item.get("proofs", []),
                                  "base": item.get("evidence", {})},
                     "reuse_context": context,
                     "reused_endpoints": sorted(entry.get("endpoints", []))})
    return {**reuse, "obligations": rows,
            "rule_equivalence": dict(rule_policy) if rule_policy is not None else {"version": VERSION}}


def enforce(reuse: dict, package: dict, registry: dict, root: Path, rule_policy: dict,
            stored: dict | None, *, rows_of=table_rows,
            git_root: Path | None = None) -> tuple[dict, dict]:
    """(receipt, proof). A new receipt is proven now (database); a stored one
    from its own verdict (git only)."""
    if stored is None:
        proof = evaluate(package, registry, root, reuse, rows_of=rows_of, git_root=git_root)
    else:
        proof = replay_proof(stored, package, registry, root, reuse, rule_policy, git_root=git_root)
    return apply(reuse, proof, registry, root, rule_policy), proof


def enforced_lines(proof: dict) -> list[str]:
    lines = []
    for item in proof.get("requirements") or []:
        tail = (item.get("verifier") or "-") if item["result"] == VERIFIED else item.get("reason", "-")
        lines.append(f"T7_CONTENT_EQUIVALENCE:ENFORCED:{item['rule_code']}:{item.get('area') or '-'}:"
                     f"{item['result']}:{tail}")
        if item["result"] == VERIFIED:
            lines.append(f"T7_CONTENT_EQUIVALENCE:ENFORCED:REUSADA:{item['requirement_id']}:{item.get('area') or '-'}")
    lines.append("API_CALLS:T7_CONTENT_EQUIVALENCE:0")
    return lines
