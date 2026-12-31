"""Part B of "ficha lista para programar": an exam only demands what the ficha
defines (blocking).

Each case of an exam (each ``fail("CODE")``) declares in its trace where it
comes from::

    "CODE": {"trace": "rule:<rule code>",
             "derived_from": ["ficha:errors/<error code>/message", "rule:<rule code>"],
             "expects": {"ficha:errors/<error code>/action/behavior": "RESUBMIT_ONCE"}}

The plain string form (``"CODE": "rule:..."``) is the legacy trace: only an
exam already published can keep it (``--add-reference``).

CHG-0931: a case may also cite a part of the request's contract,
``contract:<file>#<JSON pointer>`` (exact: a value, a list of values or a
schema), and ``expects`` may name such a part (a value must be equal; a value
for a schema must validate against it): otherwise
EXAM_CASE_CONTRADICTS_CONTRACT. In a FRONTEND lot a case that cites only
rules (or the request) is not derivable (SOLO_REGLA): a rule alone never
defines the field, value or format a browser case demands. ``contract:<file>``
without a pointer stays valid, as before.

One validator, two independent callers: publish_exam (keys are the case
codes, before any reference build) and the T40 rehearsal on the decrypted
reference (keys are exit codes, so nothing of the exam is printed). The
derivation itself travels only inside the encrypted reference package
(LF_EXAM_REFERENCE_V3), keyed by exit code like the S2 signal.

Assumed limit (written down on purpose): the validator does not read the
exam's code to learn what a case really asserts. It trusts the derivation
the examiner declares. That is why the examiner brief says it plainly: a case
without an exact citation of the ficha is not written. The mutants, the
reference control and the owner's review stay as they are.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCHEMA = "LF_EXAM_DERIVATION_V1"
KINDS = ("ficha", "rule", "contract", "request", "env", "defect")   # defect: CHG-1239
CASE_KEYS = {"trace", "derived_from", "expects"}
MAX_ITEMS = 16
MAX_ITEM = 300
SAFE_ITEM = re.compile(r"[^\x00-\x1f\x7f]{1,%d}" % MAX_ITEM)
NO_DESTINATION = "NO_FUNCTIONAL_DESTINATION"

UNDERIVABLE = "EXAM_CASE_UNDERIVABLE"
CONTRADICTS = "EXAM_CASE_CONTRADICTS_FICHA"
CONTRADICTS_CONTRACT = "EXAM_CASE_CONTRADICTS_CONTRACT"   # CHG-0931
# Motives (closed list, printed after the case or exit code):
SIN_DERIVACION = "SIN_DERIVACION"          # no derived_from
CITA_INVALIDA = "CITA_INVALIDA"            # malformed or unknown kind
RUTA_INEXISTENTE = "RUTA_INEXISTENTE"      # cites something the ficha / lot does not have
CITA_NO_EXACTA = "CITA_NO_EXACTA"          # a ficha path that names a whole section
BRECHA_ANOTADA = "BRECHA_ANOTADA"          # cites a part annotated as a gap
REGLA_CON_BRECHA = "REGLA_CON_BRECHA"      # only rules, and one of them rests on a gap
SIN_EXPECTS = "SIN_EXPECTS_SIN_DESTINO"    # cites a NO_FUNCTIONAL_DESTINATION without expects
SOLO_REGLA = "SOLO_REGLA"                  # CHG-0931: FRONTEND case citing only rules/request
DIFERIDO = "DIFERIDO"                      # cites what the ficha defers (owner decision 14/12/2026)


class DerivationError(ValueError):
    pass


def split_trace(trace: dict) -> tuple[dict, dict]:
    """(flat trace {code: "kind:value"}, cases {code: {derived_from, expects}}).
    A string value is a legacy case (no derivation)."""
    if not isinstance(trace, dict):
        raise DerivationError("EXAM_TRACE_UNREADABLE")
    flat, cases = {}, {}
    for code, value in trace.items():
        if isinstance(value, str):
            flat[code] = value
            continue
        if (not isinstance(value, dict) or not set(value) <= CASE_KEYS
                or not isinstance(value.get("trace"), str)):
            raise DerivationError("EXAM_TRACE_KIND_INVALID:" + str(code))
        flat[code] = value["trace"]
        cases[code] = {"derived_from": value.get("derived_from"),
                       "expects": value.get("expects", {})}
    return flat, cases


def _kind(item: str) -> tuple[str, str]:
    kind, _, value = item.partition(":")
    return kind, value.strip()


def _under(path: str, gap: str) -> bool:
    return path == gap or path.startswith(gap + "/")


def _no_destination_paths(contract: dict, path: str, resolve) -> list[str]:
    """The ``.../behavior`` paths at or above ``path`` whose value is
    NO_FUNCTIONAL_DESTINATION (an element's interaction or an error action)."""
    parts = path[len("ficha:"):].split("/")
    found = []
    for size in range(1, len(parts) + 1):
        prefix = "ficha:" + "/".join(parts[:size])
        try:
            node = resolve(contract, prefix)
        except Exception:
            continue
        if isinstance(node, dict) and node.get("behavior") == NO_DESTINATION:
            found.append(prefix + "/behavior")
        elif prefix.endswith("/behavior") and node == NO_DESTINATION:
            found.append(prefix)
    return sorted(set(found))


def solo_regla(case, trace_kind: str) -> bool:
    """CHG-0931: the case cites only rules or the request (never env)."""
    items = case.get("derived_from") if isinstance(case, dict) else None
    if trace_kind == "env" or not isinstance(items, list) or not items:
        return False
    # CHG-1239: naming an inherited defect defines nothing by itself.
    return all(isinstance(i, str) and _kind(i)[0] in ("rule", "request", "defect") for i in items)


def _deferred_hit(text: str, deferred) -> bool:
    for token in deferred:
        if re.search(r"(?<![A-Za-z0-9_-])" + re.escape(token) + r"(?![A-Za-z0-9_-])", text):
            return True
    return False


def _no_contract_part(ref: str) -> str:
    return RUTA_INEXISTENTE


def check_case(case: dict, *, trace_kind: str, contract: dict | None, resolve, rule_codes: set,
               lot_rules: set, request: str, public_path, gaps: list[dict],
               check_solo_regla: bool = False, contract_citation=None,
               contract_expect=None, deferred=(), defects=()) -> tuple[str, str] | None:
    """None when the case is derivable, else (prefix, motive): prefix is
    UNDERIVABLE, CONTRADICTS or CONTRADICTS_CONTRACT (CHG-0931, motive: the
    contract part). ``contract_citation(ref)`` and ``contract_expect(ref,
    value)`` read the contract (exam_api_contract.contract_resolvers);
    without them a contract part does not resolve. ``defects`` (CHG-1239): the
    inherited audit defects of the lot, the only ones a case may name."""
    contract_citation = contract_citation or _no_contract_part
    contract_expect = contract_expect or (lambda ref, value: RUTA_INEXISTENTE)
    items = case.get("derived_from") if isinstance(case, dict) else None
    if items is None or items == []:
        return UNDERIVABLE, SIN_DERIVACION
    expects = case.get("expects", {})
    if (not isinstance(items, list) or len(items) > MAX_ITEMS
            or not all(isinstance(i, str) and SAFE_ITEM.fullmatch(i) for i in items)
            or not isinstance(expects, dict) or len(expects) > MAX_ITEMS
            or not all(isinstance(k, str) and SAFE_ITEM.fullmatch(k)
                       and (k.startswith("ficha:") or k.startswith("contract:") and "#" in k)
                       for k in expects)):
        return UNDERIVABLE, CITA_INVALIDA
    # Owner decision 14/12/2026: what the ficha defers is not built in this
    # request, so no case may cite or expect it (``deferred``: its codes and
    # response outcomes, from the request's A9 package).
    if deferred and any(_deferred_hit(text, deferred) for text in list(items) + list(expects)):
        return UNDERIVABLE, DIFERIDO
    gap_paths = [g["path"] for g in gaps if isinstance(g.get("path"), str)]
    gap_rules = {r for g in gaps for r in (g.get("rule_refs") or []) if isinstance(r, str)}
    kinds, cited_rules, cited_paths = set(), set(), []
    for item in items:
        kind, value = _kind(item)
        if kind not in KINDS or not value:
            return UNDERIVABLE, CITA_INVALIDA
        if kind == "defect":   # CHG-1239: names it, never derives the case
            if value not in defects:
                return UNDERIVABLE, RUTA_INEXISTENTE
            continue
        kinds.add(kind)
        if kind == "ficha":
            if any(_under(item, gap) for gap in gap_paths):
                return UNDERIVABLE, BRECHA_ANOTADA
            if contract is None:
                return UNDERIVABLE, RUTA_INEXISTENTE
            try:
                node = resolve(contract, item)
            except Exception:
                return UNDERIVABLE, RUTA_INEXISTENTE
            exact = (isinstance(node, (str, int, float, bool)) or
                     isinstance(node, list) and all(isinstance(x, (str, int, float, bool)) for x in node))
            if not exact:
                return UNDERIVABLE, CITA_NO_EXACTA
            cited_paths.append(item)
        elif kind == "rule":
            if not (value.startswith("STD-") or value in rule_codes or "REQ-" + value in lot_rules):
                return UNDERIVABLE, RUTA_INEXISTENTE
            cited_rules.add(value)
        elif kind == "contract":
            file, part, _pointer = value.partition("#")
            if not public_path(file.strip()):
                return UNDERIVABLE, RUTA_INEXISTENTE
            if part:   # CHG-0931: an exact part of the contract
                state = contract_citation(item)
                if state != "OK":
                    return UNDERIVABLE, state if state in (RUTA_INEXISTENTE, CITA_NO_EXACTA) else CITA_INVALIDA
        elif kind == "request":
            if value.split()[0] != request:
                return UNDERIVABLE, RUTA_INEXISTENTE
        elif kind == "env" and trace_kind != "env":
            return UNDERIVABLE, CITA_INVALIDA
    if not kinds:
        return UNDERIVABLE, SIN_DERIVACION
    if kinds == {"rule"} and cited_rules & gap_rules:
        return UNDERIVABLE, REGLA_CON_BRECHA
    if check_solo_regla and solo_regla(case, trace_kind):
        return UNDERIVABLE, SOLO_REGLA
    for path, wanted in sorted(expects.items()):
        if path.startswith("contract:"):   # CHG-0931
            state = contract_expect(path, wanted)
            if state == "VALOR_DISTINTO":
                return CONTRADICTS_CONTRACT, path
            if state != "OK":
                return UNDERIVABLE, RUTA_INEXISTENTE
            continue
        if any(_under(path, gap) for gap in gap_paths):
            return UNDERIVABLE, BRECHA_ANOTADA
        try:
            actual = resolve(contract, path) if contract is not None else None
        except Exception:
            actual = None
        if contract is None or actual is None:
            return UNDERIVABLE, RUTA_INEXISTENTE
        if actual != wanted:
            return CONTRADICTS, path
    if contract is not None:
        for path in cited_paths:
            for behavior in _no_destination_paths(contract, path, resolve):
                if behavior not in expects:
                    return UNDERIVABLE, SIN_EXPECTS
    return None


def validate(cases: dict, kinds: dict, **context) -> list[str]:
    """Every failure, sorted: "<prefix>:<key>:<motive>" (CONTRADICTS names the
    ficha path, public by definition; CONTRADICTS_CONTRACT the contract part).
    ``kinds`` maps each key to its trace kind (rule, contract, request or
    env). CHG-0931: ``check_solo_regla`` (a new exam of a FRONTEND lot) turns on
    SOLO_REGLA; ``contract_citation``/``contract_expect`` read contract parts."""
    failures = []
    for key in sorted(kinds, key=str):
        result = check_case(cases.get(key), trace_kind=kinds[key], **context)
        if result is not None:
            failures.append(f"{result[0]}:{key}:{result[1]}")
    return failures


def by_exit(cases: dict, flat: dict, exit_map: dict) -> dict:
    """The derivation keyed by exit code, for the encrypted reference package."""
    return {str(exit_map[code]): {"kind": _kind(flat[code])[0],
                                  "derived_from": list(cases[code]["derived_from"]),
                                  "expects": dict(cases[code].get("expects") or {})}
            for code in sorted(cases)}


def valid_package_derivation(value, signal: dict) -> bool:
    """Shape of LF_EXAM_REFERENCE_V3 ``derivation``: one entry per exit code
    of the signal, with a trace kind, a list of citations and expects."""
    if not isinstance(value, dict) or not isinstance(signal, dict) or set(value) != set(signal):
        return False
    for row in value.values():
        if (not isinstance(row, dict) or set(row) != {"kind", "derived_from", "expects"}
                or row["kind"] not in ("rule", "contract", "request", "env")
                or not isinstance(row["derived_from"], list) or not isinstance(row["expects"], dict)):
            return False
    return True


# ------------------------------------------------------------------ request context

def _readiness(root: Path):
    root = str(Path(root).resolve())
    if root not in sys.path:
        sys.path.insert(0, root)
    from analysis.host import ficha_readiness
    return ficha_readiness


def request_context(root: Path, request: str, area: str | None, code_root: Path | None = None) -> dict:
    """The pinned ficha of the request (analysis.json), its rule codes and its
    gaps for the lot's area (stored by T7, or computed for requests admitted
    before part A). A request without analysis has no ficha: ``ficha:``
    citations then do not resolve."""
    fr = _readiness(code_root or root)   # the checker's own code, the request's own data
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=Path(root)) / request
    analysis = folder / "analysis.json"
    contract, rules, deferred = None, set(), []
    if analysis.is_file() and not analysis.is_symlink():
        package = json.loads(analysis.read_text("utf-8"))
        contract = fr.contract_sections(package)
        rules = {r.get("rule_code") for r in package.get("applicable_rules") or []
                 if isinstance(r, dict) and isinstance(r.get("rule_code"), str)}
        if package.get("deferred_items"):   # owner decision 14/12/2026
            from analysis.host import deferred_items
            deferred = deferred_items.tokens(package["deferred_items"])
    doc = fr.request_gaps(folder)
    gaps = [] if doc is None else [g for g in doc.get("gaps") or []
                                   if isinstance(g, dict) and (area is None or area in (g.get("areas") or []))]
    context = {"contract": contract, "resolve": fr.resolve, "rule_codes": rules, "gaps": gaps}
    if deferred:
        context["deferred"] = deferred
    return context


def lot_for_task(root: Path, request: str, task_spec: dict) -> dict:
    """The request's lot whose write paths are the task's (as publish_exam's
    lot_row). Raises DerivationError when it is not exactly one."""
    from pilot.config.project_config import storage_path
    folder = storage_path("requests_root", root=Path(root)) / request
    try:
        lots = json.loads((folder / "lots.json").read_text("utf-8"))["lots"]
    except (OSError, ValueError, KeyError, TypeError):
        raise DerivationError("EXAM_DERIVATION_CONTEXT_UNRESOLVED") from None
    scope = sorted(task_spec.get("write_path_patterns") or [])
    rows = [lot for lot in lots if isinstance(lot, dict) and sorted(lot.get("write_paths") or []) == scope]
    if len(rows) > 1:
        # CHG-1047: the parts of a split lot share its write paths.
        from pilot.orchestrator.lot_split import narrow, task_of_spec
        rows = narrow(root, request, task_of_spec(task_spec), rows)
    if len(rows) != 1:
        raise DerivationError("EXAM_DERIVATION_CONTEXT_UNRESOLVED")
    return rows[0]
