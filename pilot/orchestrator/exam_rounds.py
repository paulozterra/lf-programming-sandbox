#!/usr/bin/env python3
"""CHG-1232: what one blocked run of publish_exam costs the examiner, and what
the block notice may say.

Before, every rejection spent one of the 3 vueltas of the task, also the ones
that never ran the exam: a text control (lint, citation, derivation) or an
environment that did not start. #1689 spent its three without a single run;
#1698 ran its exam for the first time in the last one.

Now a rejection has a kind, and each kind its own limit:

  EXECUTION    the reference or the exam ran and the content failed: a vuelta,
               3 per task, as before;
  PREFLIGHT    a control before anything runs: 6 per task;
  ENVIRONMENT  the machine, the application start or the database: 3 per task;
  WAIT         not the examiner's (a dependency not on main, the request is
               closed): costs nothing, the task stays pending, as before.

No limit relaxes a control: the exam is published only when all of them pass.
Reaching any limit blocks the task, and the notice says which one and why.

``public_code`` is the only form of a code that may leave the session: its
head, and from the rest only closed words of the route. Case names, mutant
names, exit codes and lists of rules without a case never pass.

    python3 pilot/orchestrator/exam_rounds.py --task <task> \\
        --result 'EXAM_ROUND:<kind>:<public code>' \\
        --execution <n> --preflight <n> --environment <n>

``--result`` is the line publish_exam prints on stderr; the three numbers are
what was already spent (``spent`` of examiner_claim). Prints JSON: ``next``,
the new counts and the comment to post (``comment``; null for WAIT). No network.

``next``: RETRY (now), LATER, WAIT or BLOCK. LATER: the environment failed
twice; a third try right away would block the task for a short outage, so the
session ends without releasing its claim, the claim expires by itself
(EXPIRY_MINUTES) and the route offers the task again with the count it had.

Without ``--result`` it answers for a session that has just claimed the task:
RETRY with the signal of the vuelta that starts, or BLOCK when a limit was
already reached (the T40 of the third published exam failed).
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import re

from pilot.orchestrator import examiner_claim as ec
from pilot.orchestrator.exam_convention_v2 import ENV_CAUSES

EXECUTION, PREFLIGHT, ENVIRONMENT, WAIT = "EXECUTION", "PREFLIGHT", "ENVIRONMENT", "WAIT"
LIMITS = {EXECUTION: ec.MAX_ROUNDS, PREFLIGHT: ec.MAX_PREFLIGHT, ENVIRONMENT: ec.MAX_ENVIRONMENT}
NAMES = {EXECUTION: "ejecuciones del examen", PREFLIGHT: "controles previos",
         ENVIRONMENT: "fallos de entorno"}
# Whatever the phase, these are not the examiner's / are the machine's.
WAIT_CODES = ("REQUEST_", "EXAM_REQUEST_UNVERIFIED", "EXAM_DEPENDENCY_",
              "EXAM_REFERENCE_GATE:SPEC_UNRESOLVED", "EXAM_ALREADY_PUBLISHED_USE_NEW_VERSION_PR",
              "EXAM_CHANGED_USE_NEW_VERSION_PR", "EXAM_NOT_PUBLISHED")
ENVIRONMENT_CODES = ("EXAM_ENV_NOT_READY", "EXAM_CACHE_PREPARE_FAILED", "EXAM_DB_RESET_FAILED",
                     "EXAM_DB_STATE_FAILED", "EXAM_WORKSPACE_GIT_FAILED",
                     "EXAM_COMPOSITE_",   # CHG-1146: the workspace of a remote lot
                     "EXAM_CLEANUP_UNVERIFIABLE", "EXAM_CONTRACT_VALIDATOR_UNAVAILABLE",
                     "EXAM_REFERENCE_DOES_NOT_PASS:ENV")
HEAD = re.compile(r"[A-Z][A-Z0-9_]{2,63}\Z")
# Codes whose whole detail is public already (visible commands, lots, tools).
PUBLIC_DETAIL = ("EXAM_REFERENCE_FAILS_VISIBLE", "EXAM_ENV_NOT_READY",
                 "EXAM_DEPENDENCY_NOT_INTEGRATED", "EXAM_DEPENDENCY_UNVERIFIED",
                 "REQUEST_STATE_UNRESOLVED")
DETAIL = re.compile(r"[A-Za-z0-9_.:,-]{1,200}\Z")
# Closed words of the route's own controls. A case or mutant name never is one.
WORDS = frozenset(ENV_CAUSES) | frozenset({
    "ENV", "EXIT_NONZERO", "TIMEOUT", "OUTPUT_LIMIT_EXCEEDED", "COMMAND_SUCCEEDED", "UNKNOWN",
    "SIN_DERIVACION", "CITA_INVALIDA", "RUTA_INEXISTENTE", "CITA_NO_EXACTA", "BRECHA_ANOTADA",
    "REGLA_CON_BRECHA", "SIN_EXPECTS_SIN_DESTINO", "SOLO_REGLA", "OPERACION_INEXISTENTE",
    "STATUS_INEXISTENTE", "CUERPO_FUERA_DE_ESQUEMA", "OPERACION_SIN_CONTRATO",
    "OPERACION_EN_VARIOS_CONTRATOS", "VALOR_DISTINTO", "REFERENCE_T7", "REFERENCE_T8",
    "REFERENCE_PATCH_SIZE", "REFERENCE_PATH_ORDER", "PARCHE_EXCEDE_TOPE",
    "ORDEN_RUTAS_INCOMPATIBLE", "SPEC_UNRESOLVED", "EXAM_CASE_UNDERIVABLE",
    "EXAM_CASE_CONTRADICTS_FICHA", "EXAM_CASE_CONTRADICTS_CONTRACT"})
STANDARD = re.compile(r"STD-[A-Z]{2,4}-[0-9]{2}\Z")
RESULT = re.compile(r"EXAM_ROUND:(EXECUTION|PREFLIGHT|ENVIRONMENT|WAIT):(\S{1,300})\Z")
UNKNOWN_CODE = "EXAM_CODE_UNREADABLE"
T40_CODE = "EXAM_REHEARSAL_FAILED"        # the T40 of the published exam failed
LIMIT_CODE = "EXAM_LIMIT_REACHED"
LATER = "LATER"
LATER_TEXT = (f"El entorno falló dos veces: esta sesión termina y deja la tarea. A los "
              f"{ec.EXPIRY_MINUTES} minutos sin señal, la ruta la ofrece otra vez, con lo gastado.")
APP_START = ("APP_NO_ARRANCA", "NAVEGADOR_NO_DISPONIBLE")   # playwright_gate's fixed words
# CHG-1246: playwright_gate's cap of visible cases (<cases>:<cap>); no exam content.
SUITE_FULL = re.compile(r"BROWSER_SUITE_TOO_MANY_CASES:[0-9]{1,6}:[0-9]{1,6}")


def _is(code: str, prefix: str) -> bool:
    return code == prefix or code.startswith(prefix if prefix.endswith("_") else prefix + ":")


def kind(code: str, phase: str) -> str:
    """The kind of a rejection: its own code decides when it can only be the
    route's or the machine's; otherwise, how far publish_exam had gone."""
    if any(_is(code, p) for p in WAIT_CODES):
        return WAIT
    if any(_is(code, p) for p in ENVIRONMENT_CODES):
        return ENVIRONMENT
    if code.startswith("EXAM_REFERENCE_FAILS_VISIBLE:") and code.rsplit(":", 1)[-1] in APP_START:
        return ENVIRONMENT
    return phase if phase in (EXECUTION, PREFLIGHT, ENVIRONMENT) else EXECUTION


def public_code(code: str) -> str:
    """The code without anything that could say what the exam checks."""
    head, _, rest = str(code).strip().partition(":")
    if HEAD.match(head) is None:
        return UNKNOWN_CODE
    if not rest:
        return head
    if head in PUBLIC_DETAIL:
        return head + ":" + rest if DETAIL.match(rest) else head
    kept = [w for w in re.split(r"[:=,\s]+", rest) if w in WORDS or STANDARD.match(w)]
    return ":".join([head, *dict.fromkeys(kept)])


def result_line(code: str, phase: str) -> str:
    return f"EXAM_ROUND:{kind(code, phase)}:{public_code(code)}"


def explain(code: str) -> str | None:
    """The public cause in words, when the code carries one."""
    words = code.split(":")
    for word in words[1:]:
        if word in ENV_CAUSES:
            return ENV_CAUSES[word]
    if words[-1] == "APP_NO_ARRANCA":
        return "la aplicación no arrancó en un comando visible"
    full = SUITE_FULL.search(code)
    if full:
        cases, cap = full.group().split(":")[1:]
        return (f"la suite visible tendría {cases} casos y el tope de la ruta es {cap}: no depende de la "
                "solución, reintentar no lo resuelve")
    if words[0] == T40_CODE:
        return "el ensayo T40 del último examen publicado falló y no quedan ejecuciones"
    if words[0] == "EXAM_ENV_NOT_READY":
        return "al entorno le falta: " + ", ".join(words[1:])
    return None


def _counts(execution: int, preflight: int, environment: int) -> dict:
    spent = {EXECUTION: execution, PREFLIGHT: preflight, ENVIRONMENT: environment}
    if any(type(n) is not int or n < 0 for n in spent.values()):
        raise ValueError("EXAM_ROUND_COUNT_INVALID")
    return spent


def decide(task: str, result: str, execution: int, preflight: int, environment: int) -> dict:
    match = RESULT.fullmatch(result.strip())
    if match is None:
        raise ValueError("EXAM_ROUND_RESULT_INVALID")
    spent = _counts(execution, preflight, environment)
    what, code = match.group(1), public_code(match.group(2))   # never trust a hand-written line
    if what != WAIT and any(spent[k] >= LIMITS[k] for k in LIMITS):
        return start(task, execution, preflight, environment)   # nothing was left to spend
    if what != WAIT:
        spent[what] += 1
    out = {"task": task, "kind": what, "code": code, "execution": spent[EXECUTION],
           "preflight": spent[PREFLIGHT], "environment": spent[ENVIRONMENT]}
    if what == WAIT:
        return {**out, "next": WAIT, "comment": None}
    if spent[what] < LIMITS[what]:
        alive = ec.alive_body(task, spent[EXECUTION] + 1, spent[PREFLIGHT], spent[ENVIRONMENT])
        if what == ENVIRONMENT and spent[what] > 1:
            return {**out, "next": LATER, "comment": alive + "\n" + LATER_TEXT}
        return {**out, "next": "RETRY", "comment": alive}
    return {**out, "next": "BLOCK", "comment": _notice(code, what, spent)}


def _notice(code: str, what: str, spent: dict) -> str:
    cause = explain(code)
    lines = [f"{ec.TERMINAL[0]}: `{code}`."]
    if cause:
        lines.append(f"- Causa: {cause}.")
    lines.append(f"- Tope alcanzado: {NAMES[what]} ({LIMITS[what]}).")
    lines.append("- Gastado: " + ", ".join(
        f"{NAMES[k]} {spent[k]} de {LIMITS[k]}" for k in (EXECUTION, PREFLIGHT, ENVIRONMENT)) + ".")
    if spent[EXECUTION] == 0 and what != EXECUTION:
        lines.append("- Ninguna vuelta de ejecución se gastó.")
    return "\n".join(lines)


def start(task: str, execution: int, preflight: int, environment: int) -> dict:
    """What a session that has just claimed the task does first."""
    spent = _counts(execution, preflight, environment)
    out = {"task": task, "kind": None, "code": None, "execution": execution,
           "preflight": preflight, "environment": environment}
    full = next((k for k in LIMITS if spent[k] >= LIMITS[k]), None)
    if full is None:
        return {**out, "next": "RETRY", "comment": ec.alive_body(
            task, execution + 1, preflight, environment)}
    code = T40_CODE if full == EXECUTION else LIMIT_CODE
    return {**out, "kind": full, "code": code, "next": "BLOCK", "comment": _notice(code, full, spent)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    p.add_argument("--task", required=True)
    p.add_argument("--result", help="publish_exam's EXAM_ROUND line; without it, the start of a session")
    for name in ("execution", "preflight", "environment"):
        p.add_argument("--" + name, type=int, required=True, help="already spent")
    a = p.parse_args(argv)
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", a.task):
        p.error("--task")
    try:
        counts = (a.execution, a.preflight, a.environment)
        out = start(a.task, *counts) if a.result is None else decide(a.task, a.result, *counts)
    except ValueError as exc:
        print(str(exc))
        return 2
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
