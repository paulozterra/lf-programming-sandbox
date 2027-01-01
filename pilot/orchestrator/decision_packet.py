"""PG-10: the human decision packet of a request stopped in the analysis.

Owner decision 13/12/2026 (point 4). When T7 stops a NEW request because its
ficha has pending values or BLOQUEA checklist gaps (REQUIRES_DECISION), no lot
is planned and no attempt is spent. T7 writes one report per request to a
folder outside the repository (``LF_DECISION_PACKET_DIR``); this step:

* publishes, once, a ``PROGRAMMING_HUMAN_DECISION_PACKET_V1`` comment on the
  request's issue: one block per decision (question, options when the source
  suggests them, risk of not deciding, ``ficha:`` reference and resume
  condition), plus the machine-readable packet;
* adds the label ``lf-request-decision``.

A report with status ``CLEAR`` (a new request analysed without decisions)
removes that label if the issue still has it: the decision was resolved and
the request goes on.

Resume (``t7_pending_reconcile.decision_resume``): when a PR that corrects the
ficha reaches main (its ``SOURCE_PIN.json`` changes, or CHG-1053 its visual
spec, ``pin_sha256``), the scheduled T7 (R1,
T33.2) analyses the request again with the new ficha. The packet's marker
carries the ficha pin it was computed with. Point 1 (D15): a request stopped
because there is no current technical profile resumes when the profile is
corrected on main; its marker then carries a pin of the ficha AND the
profile's state (``resume_pin``), the ficha pin alone while the profile is
current. CHG-0967 (point 5): a request stopped because the ficha or the
profile requires a file no lot may write resumes when the ficha, the profile
or the write-scope vocabulary changes on main (its marker carries a pin of
the three). CHG-0977: a request stopped because no FRONTEND lot may publish a
route the ficha requires resumes when the ficha or the lot planner (the page
derivation) changes on main. Nothing here decides for the owner.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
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

SCHEMA = "PROGRAMMING_HUMAN_DECISION_PACKET_V1"
REPORT_DIR_ENV = "LF_DECISION_PACKET_DIR"
LABEL = "lf-request-decision"
LABEL_COLOR = "D93F0B"
LABEL_DESCRIPTION = "La ficha tiene huecos: el pedido espera una decisión antes de programación (PG-10)"
BOT = route_identity.ACTIONS_BOT
SLUG = re.compile(r"req-([1-9][0-9]*)\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
PIN = re.compile(r"[0-9a-f]{64}\Z")
MARKER = re.compile(r"<!-- " + SCHEMA + r":(req-[1-9][0-9]*):([0-9a-f]{64}) -->")
LIMIT = 60_000
RISK = {
    "FICHA_PENDING_VALUE": ("Sin este valor el constructor tendría que inventarlo y el examen no tendría "
                            "contra qué medirlo: el lote perdería intentos por un hueco de la ficha."),
    "FICHA_CHECKLIST_BLOQUEA": ("Sin definirlo en la ficha, esa parte técnica se improvisa y el examen no "
                                "tiene contra qué medirla: el lote perdería intentos por un hueco de la ficha."),
    "FICHA_DIFERIDO_INCOHERENTE": ("Lo diferido y lo que queda en la ficha no cuadran: el constructor "
                                   "programaría a medias algo que depende de lo diferido y el examen "
                                   "exigiría lo que no se construye (decisión del owner del 14/12/2026)."),
    "PERFIL_TECNICO_AUSENTE": ("Sin perfil técnico vigente, la parte técnica de toda ficha se improvisaría "
                               "pedido a pedido (D15): ni el constructor ni el examen tendrían contra qué medirla."),
    "OBLIGACION_FUERA_DE_ALCANCE": ("El lote no puede escribir el archivo que se le exige: el constructor "
                                    "fallaría el control de alcance o la obligación en cada intento, y el "
                                    "lote perdería intentos por una contradicción de la ficha o del perfil "
                                    "(decisión del owner del 14/12/2026, punto 5)."),
}
PROFILE_CLASS = "PERFIL_TECNICO_AUSENTE"
SCOPE_CLASS = "OBLIGACION_FUERA_DE_ALCANCE"
ROUTE_CLASS = "RUTA_FUERA_DE_ALCANCE"
RISK[ROUTE_CLASS] = ("El lote FRONTEND no puede escribir la página de una ruta que la ficha le exige "
                     "publicar: el constructor no podría cumplir la ficha y el lote perdería intentos "
                     "por un defecto del armado del lote (decisión del owner del 15/12/2026).")
SCREEN_RULE_CLASS = "REGLA_DE_PANTALLA_FUERA_DEL_FRONTEND"
RISK[SCREEN_RULE_CLASS] = ("Una regla de comportamiento de la pantalla quedaría en un lote que no puede "
                           "escribir la pantalla (o fuera de todo lote FRONTEND): el FRONTEND no estaría "
                           "obligado a cumplirla y su examen no la cubriría (auditoría de req-1364, "
                           "decisión del owner del 15/12/2026).")
CONTRACT_CLASS = "CONTRATO_DIFIERE_DE_LA_FICHA"
RISK[CONTRACT_CLASS] = ("El contrato de la API que el plan reutiliza dice otra cosa que la ficha (operaciones, "
                        "respuestas, códigos de error, cuerpos o petición): el constructor tendría dos fuentes "
                        "que se contradicen y el examen mediría una de ellas; el lote perdería intentos por una "
                        "diferencia que nadie decidió (pedido del owner del 15/12/2026, CHG-0975).")
LOT_CONTRACT_CLASS = "LOTE_SIN_CONTRATO_DE_API"
RISK[LOT_CONTRACT_CLASS] = ("El lote usa la API y no tiene un contrato con el que comprobarla: el examen que simule sus "
                            "respuestas se bloquearía (`EXAM_CONTRACT_UNRESOLVED`, examen #1747) y el constructor "
                            "programaría sin saber qué responde la API (pedido del owner del 31/12/2026, CHG-1321).")
LEDGER_CLASS = "REGLA_SIN_COBERTURA_EN_EL_PLAN"
RISK[LEDGER_CLASS] = ("Una regla de la ficha quedaría sin lote que la implemente, sin reutilización con la "
                      "misma huella y sin diferimiento del owner: nadie estaría obligado a cumplirla ni el "
                      "examen a cubrirla, y el pedido podría cerrarse con la regla sin cumplir (libro de "
                      "reglas, decisión del owner del 16/12/2026, CHG-0944).")
VISUAL_CLASS = "ESPERANDO_ESPECIFICACION_VISUAL"
RISK[VISUAL_CLASS] = ("La pantalla tiene prototipo y no tiene especificación visual completa y vigente: el "
                      "lote FRONTEND seguiría solo colores y medidas sueltas, sin la composición, y el "
                      "resultado quedaría lejos del prototipo (prueba en vivo de req-1364; decisión del owner "
                      "del 16/12/2026, CHG-1002).")
SPLIT_CLASS = "REPARTO_INSUFICIENTE"
RISK[SPLIT_CLASS] = ("El contexto del lote no cabe en el presupuesto del constructor y no hay un reparto por "
                     "componente que deje cada parte dentro: el registro se detendría (CP3.4) después de "
                     "escrito el examen, o el constructor trabajaría sin parte de su material (decisión del "
                     "owner del 20/12/2026, PG-04 C6 y PG-07 C3; CHG-1047).")
# CHG-1047: what decides a split; a change here (or of the ficha) resumes it.
SPLIT_FILES = ("pilot/orchestrator/lot_split.py", "pilot/orchestrator/context_fit.py",
               "pilot/orchestrator/context_fit_v1.json")
# CHG-0977: what plans a FRONTEND lot's pages; a change here resumes a route stop.
# CHG-0971: and the A9 area partition, which decides which lot carries a rule.
PLANNER_FILES = ("pilot/orchestrator/frontend_routes.py", "pilot/orchestrator/atomize.py",
                 "pilot/orchestrator/atomize_rules_v1.json", "analysis/a9/front_bindings.py",
                 "analysis/a9/area_rules_v1.json", "analysis/a9/area_projection.py")


def pin_sha256(fixture: Path) -> str:
    """Identity of the ficha the analysis used: its SOURCE_PIN.json bytes.

    CHG-1053: with a visual spec (the UX routine's PR, which never touches
    SOURCE_PIN.json: FixtureHost lists exactly the ficha's sources), the
    identity also covers the spec's bytes, so the spec reaching main resumes
    a request waiting for it (ESPERANDO_ESPECIFICACION_VISUAL). A ficha
    without a spec keeps exactly its previous pin (rule 8, PG-06)."""
    pin = hashlib.sha256((fixture / "SOURCE_PIN.json").read_bytes()).hexdigest()
    spec = fixture / "visual_spec.json"
    if not spec.is_file():
        return pin
    visual = hashlib.sha256(spec.read_bytes()).hexdigest()
    return hashlib.sha256(f"{pin}:VISUAL_SPEC:{visual}".encode()).hexdigest()


def planner_sha256() -> str:
    """CHG-0977: identity of the lot planner that derives the FRONTEND pages."""
    root = Path(__file__).resolve().parents[2]
    parts = []
    for rel in PLANNER_FILES:
        try:
            parts.append(hashlib.sha256((root / rel).read_bytes()).hexdigest())
        except OSError:
            parts.append("-")
    return hashlib.sha256(":".join(parts).encode()).hexdigest()


def resume_pin(fixture: Path, scope: bool = False, route: bool = False,
               contract: bool = False, ledger: bool = False, split: bool = False) -> str:
    """CHG-0977: ``route`` adds the lot planner to the pin (``scope`` or not).
    CHG-0975: ``contract`` adds the versioned contracts and their comparator,
    so correcting the ficha, a contract or the comparator resumes the request.
    CHG-0944: ``ledger`` adds the lot planner and the rule ledger itself, so
    correcting the ficha, the plan or the ledger resumes the request."""
    if split:
        # CHG-1047: the ficha (with its visual spec) and the splitter.
        root = Path(__file__).resolve().parents[2]
        base = resume_pin(fixture, scope, route, contract, ledger)
        parts = []
        for rel in SPLIT_FILES:
            try:
                parts.append(hashlib.sha256((root / rel).read_bytes()).hexdigest())
            except OSError:
                parts.append("-")
        return hashlib.sha256(f"{base}:{SPLIT_CLASS}:{':'.join(parts)}".encode()).hexdigest()
    if ledger:
        root = Path(__file__).resolve().parents[2]
        base = resume_pin(fixture, scope, True, contract)
        parts = []
        for rel in ("pilot/orchestrator/rule_ledger.py", "pilot/orchestrator/plan_lots.py"):
            try:
                parts.append(hashlib.sha256((root / rel).read_bytes()).hexdigest())
            except OSError:
                parts.append("-")
        return hashlib.sha256(f"{base}:{LEDGER_CLASS}:{':'.join(parts)}".encode()).hexdigest()
    if contract:
        root = Path(__file__).resolve().parents[2]
        from pilot.orchestrator import contract_ficha
        base = resume_pin(fixture, scope, route)
        return hashlib.sha256(f"{base}:{CONTRACT_CLASS}:{contract_ficha.contracts_sha256(root)}"
                              .encode()).hexdigest()
    if route:
        base = _resume_pin(fixture, scope)
        return hashlib.sha256(f"{base}:{ROUTE_CLASS}:{planner_sha256()}".encode()).hexdigest()
    return _resume_pin(fixture, scope)


def _resume_pin(fixture: Path, scope: bool = False) -> str:
    """What a resume waits on: the ficha pin while the technical profile is
    current; with no current profile, a pin of the ficha and the profile's
    state, so correcting either one resumes the request (D15). The profile is
    the installed one, the same the analysis checks (trusted checkout).
    ``scope`` (CHG-0967): a pin of the ficha, the profile file and the
    write-scope vocabulary, so correcting any of them resumes the request."""
    ficha = pin_sha256(fixture)
    from analysis.host import technical_profile
    if scope:
        from pilot.orchestrator import write_scope
        path = Path(technical_profile.ROOT) / technical_profile.PATH
        try:
            raw = hashlib.sha256(path.read_bytes()).hexdigest() if not path.is_symlink() else "-"
        except OSError:
            raw = "-"
        try:
            vocab = write_scope.vocabulary_sha256()
        except OSError:
            vocab = "-"
        return hashlib.sha256(f"{ficha}:{SCOPE_CLASS}:{technical_profile.PATH}:{raw}:{vocab}"
                              .encode()).hexdigest()
    pin, reason = technical_profile.check()
    if pin is not None:
        return ficha
    path = Path(technical_profile.ROOT) / technical_profile.PATH
    try:
        raw = hashlib.sha256(path.read_bytes()).hexdigest() if not path.is_symlink() else "-"
    except OSError:
        raw = "-"
    return hashlib.sha256(f"{ficha}:{technical_profile.CODE}:{reason}:{raw}".encode()).hexdigest()


def marker(slug: str, pin: str) -> str:
    return f"<!-- {SCHEMA}:{slug}:{pin} -->"


def _resume(fixture_rel: str, path: str, classification=None) -> str:
    if classification == SPLIT_CLASS:
        return ("El owner decide: un PR que recorte el alcance en la ficha (`" + fixture_rel + "`) o en su "
                "especificación visual, o que cambie el reparto (`pilot/orchestrator/lot_split.py`, "
                "`context_fit.py` o `context_fit_v1.json`), entra a main. La T7 programada vuelve a analizar "
                "el pedido; no hay lotes abiertos, así que no se gasta ningún intento.")
    if classification == VISUAL_CLASS:
        # CHG-1002/CHG-1053: the UX routine's PR adds the spec (never a
        # SOURCE_PIN.json entry); the ficha pin covers it (pin_sha256), so the
        # request resumes when it reaches main.
        return ("La rutina UX mide el prototipo y abre el PR con `" + path + "` y sus pruebas visibles en `"
                + fixture_rel + "`. Cuando entra a main, la T7 programada vuelve a "
                "analizar el pedido; no hay lotes abiertos, así que no se gasta ningún intento.")
    if classification == LEDGER_CLASS:
        return ("Un PR que corrija la regla en la ficha (`" + path + "` en `" + fixture_rel + "`), el armado "
                "del plan (`plan_lots.py`, `atomize.py`, el reparto por áreas) o el libro de reglas "
                "(`pilot/orchestrator/rule_ledger.py`), o que registre el diferimiento del owner, entra a "
                "main. La T7 programada vuelve a analizar el pedido; no hay lotes abiertos, así que no se "
                "gasta ningún intento.")
    if classification == CONTRACT_CLASS:
        return ("Un PR que corrija la ficha (`" + fixture_rel + "`) o el contrato (`" + path + "`), o el "
                "comparador `pilot/orchestrator/contract_ficha.py`, entra a main. La T7 programada vuelve a "
                "analizar el pedido; no hay lotes abiertos, así que no se gasta ningún intento.")
    if classification == LOT_CONTRACT_CLASS:
        return ("Un PR que agregue o corrija el contrato (`contracts/*.openapi.yaml`) o que corrija la operación en "
                "la ficha (`" + fixture_rel + "`) entra a main. La T7 programada vuelve a analizar el pedido; no "
                "hay lotes abiertos, así que no se gasta ningún intento.")
    if classification == SCREEN_RULE_CLASS:
        return ("Un PR que declare el área de la regla en la ficha (`obligation_areas` de `" + path
                + "` en `" + fixture_rel + "`) o que corrija el reparto por áreas (`analysis/a9/front_bindings.py`, "
                "`area_rules_v1.json`, `area_projection.py` o el armado de lotes) entra a main. La T7 "
                "programada vuelve a analizar el pedido; no hay lotes abiertos, así que no se gasta ningún "
                "intento.")
    if classification == ROUTE_CLASS:
        return ("Un PR que corrija la ruta (`" + path + "` en `" + fixture_rel + "`) o el armado del lote "
                "FRONTEND (`pilot/orchestrator/frontend_routes.py`, `atomize.py` o "
                "`atomize_rules_v1.json`) entra a main. La T7 programada vuelve a analizar el pedido; "
                "no hay lotes abiertos, así que no se gasta ningún intento.")
    if classification == SCOPE_CLASS:
        return ("Un PR que corrija la obligación (" + (f"el perfil técnico `{path.removeprefix('perfil:').split('#')[0]}`"
                if path.startswith("perfil:") else f"`{path}` en `{fixture_rel}`")
                + ") o el vocabulario de alcance `pilot/orchestrator/write_scope_v1.json` entra a main. "
                "La T7 programada vuelve a analizar el pedido; no hay lotes abiertos, así que no se gasta "
                "ningún intento.")
    if classification == PROFILE_CLASS:
        return (f"Un PR que publique o corrija el perfil técnico `{path.removeprefix('perfil:')}` "
                "(aprobado por el owner) entra a main. La T7 programada vuelve a analizar el pedido; "
                "no hay lotes, así que no se gasta ningún intento.")
    return (f"Un PR que defina `{path}` en `{fixture_rel}` entra a main (cambia su `SOURCE_PIN.json`). "
            "La T7 programada vuelve a analizar el pedido con la ficha nueva; no hay lotes, así que no se "
            "gasta ningún intento.")


def packet(slug: str, base_sha: str, package: dict, decisions: list[dict], fixture: Path,
           root: Path) -> dict:
    """The packet of one stopped request (pure function of the analysis)."""
    try:
        rel = fixture.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        rel = fixture.name
    blocks = []
    for d in sorted(decisions, key=lambda x: x["code"]):
        path = (d.get("origin") or {}).get("ficha_path") or "ficha:"
        blocks.append({
            "code": d["code"], "classification": d.get("classification"),
            "question": d.get("question"),
            "options": list(d.get("options") or []),
            "risk": RISK.get(d.get("classification"), RISK["FICHA_CHECKLIST_BLOQUEA"]),
            "reference": path,
            "source_refs": list((d.get("origin") or {}).get("source_refs") or []),
            "resume_condition": _resume(rel, path, d.get("classification")),
        })
    stop = package.get("research_stop") or {}
    return {
        "schema_version": SCHEMA, "request": slug, "base_sha": base_sha,
        "status": "REQUIRES_DECISION",
        "screen": (package.get("request_context") or {}).get("target_ref"),
        "blocking_code": stop.get("blocking_code"),
        "package_readiness_candidate": package.get("package_readiness_candidate"),
        "ficha": {"fixture": rel, "source_pin_sha256": pin_sha256(fixture),
                  "source_snapshot_sha256": package.get("source_snapshot_sha256")},
        "resume_pin": resume_pin(fixture, scope=any(
            d.get("classification") == SCOPE_CLASS for d in decisions), route=any(
            d.get("classification") in (ROUTE_CLASS, SCREEN_RULE_CLASS) for d in decisions),
            contract=any(d.get("classification") in (CONTRACT_CLASS, LOT_CONTRACT_CLASS) for d in decisions),
            ledger=any(d.get("classification") == LEDGER_CLASS for d in decisions),
            split=any(d.get("classification") == SPLIT_CLASS for d in decisions)),
        "decisions": blocks,
        "lots_planned": 0, "attempts_spent": 0,
        # Owner decision 14/12/2026: deferred items do not stop the request.
        **({"deferred": _deferred_summary(package["deferred_items"])}
           if package.get("deferred_items") else {}),
    }


def _deferred_summary(items) -> list[dict]:
    from analysis.host import deferred_items
    return deferred_items.summary(items)


def clear(slug: str, base_sha: str) -> dict:
    return {"schema_version": SCHEMA, "request": slug, "base_sha": base_sha, "status": "CLEAR"}


def write_report(doc: dict) -> None:
    out = os.environ.get(REPORT_DIR_ENV)
    if not out:
        return
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / (doc["request"] + ".json")).write_text(
        json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8")


def identity(doc: dict) -> str:
    """The pin the packet's marker carries (packets before D15: the ficha's)."""
    return doc.get("resume_pin") or doc["ficha"]["source_pin_sha256"]


def body(doc: dict) -> str:
    lines = [marker(doc["request"], identity(doc)),
             f"**Paquete de decisión humana** (`{SCHEMA}`, PG-10)", "",
             f"El análisis de este pedido se detuvo con `REQUIRES_DECISION` (`{doc.get('blocking_code')}`): "
             f"la ficha `{doc['ficha']['fixture']}` tiene {len(doc['decisions'])} huecos que no pueden llegar "
             "a programación. No se planificó ningún lote ni se gastó ningún intento.", ""]
    if any(d.get("classification") == PROFILE_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Además, no hay perfil técnico vigente (D15): sin él, ninguna ficha nueva llega "
                      "a programación.", ""]
    if any(d.get("classification") == SCOPE_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Hay obligaciones de la ficha o del perfil técnico que exigen un archivo que ningún "
                      "lote del plan puede escribir (CHG-0967): el plan de lotes se calculó para comprobarlo "
                      "y se descartó; no se abrió ningún lote ni se generó examen.", ""]
    if any(d.get("classification") == SPLIT_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Hay lotes cuyo contexto no cabe en el presupuesto y que no se pueden repartir por "
                      "componente de modo que cada parte quepa (CHG-1047): el plan de lotes se calculó y se midió "
                      "para comprobarlo y se descartó; no se abrió ningún lote ni se generó examen.", ""]
    if any(d.get("classification") == ROUTE_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Hay rutas que la ficha exige publicar y cuya página ningún lote FRONTEND del plan "
                      "puede escribir (CHG-0977): el plan de lotes se calculó para comprobarlo y se descartó; "
                      "no se abrió ningún lote ni se generó examen.", ""]
    if any(d.get("classification") == SCREEN_RULE_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Hay reglas de comportamiento de la pantalla que el plan deja fuera de los lotes "
                      "FRONTEND o en lotes sin archivos de pantalla (CHG-0971): el plan de lotes se calculó "
                      "para comprobarlo y se descartó; no se abrió ningún lote ni se generó examen.", ""]
    if any(d.get("classification") == CONTRACT_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "El contrato de la API que el plan reutiliza difiere de lo que declara la ficha "
                      "(CHG-0975): no se abrió ningún lote ni se generó examen.", ""]
    if any(d.get("classification") == LOT_CONTRACT_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Hay lotes que usan la API y a los que el plan no puede darles su contrato (CHG-1321): "
                      "el plan de lotes se calculó para comprobarlo y se descartó; no se abrió ningún lote ni "
                      "se generó examen.", ""]
    if any(d.get("classification") == LEDGER_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "Hay reglas de la ficha que el plan no cubre con un lote, con reutilización de la "
                      "misma huella ni con un diferimiento del owner (libro de reglas, CHG-0944): no se abrió "
                      "ningún lote ni se generó examen.", ""]
    if any(d.get("classification") == VISUAL_CLASS for d in doc["decisions"]):
        lines[-1:] = ["", "La pantalla tiene prototipo y su especificación visual no está lista (etapa UX, "
                      "CHG-1002): el plan de lotes se calculó y se descartó; no se abrió ningún lote ni se "
                      "generó examen. La rutina UX ya tiene su solicitud `UX_REQUEST`.", ""]
    for i, d in enumerate(doc["decisions"], 1):
        lines += [f"### {i}. `{d['code']}`", "",
                  f"- **Pregunta:** {d['question']}",
                  "- **Opciones:** " + (", ".join(f"`{o}`" for o in d["options"]) if d["options"]
                                        else "la regla no sugiere opciones."),
                  f"- **Riesgo de no decidir:** {d['risk']}",
                  f"- **Referencia:** `{d['reference']}`"
                  + (" (" + ", ".join(f"`{r}`" for r in d["source_refs"]) + ")" if d["source_refs"] else ""),
                  f"- **Reanudación:** {d['resume_condition']}", ""]
    if doc.get("deferred"):
        from analysis.host import deferred_items
        lines += deferred_items.markdown(
            doc["deferred"], "**DIFERIDO** (no bloquea): la ficha deja esto para después; no entra en "
            "este pedido ni en estas decisiones.")
    lines += ["La etiqueta `lf-request-decision` se quita sola cuando el pedido vuelve a analizarse sin "
              "decisiones pendientes.", "", "<details><summary>Paquete (JSON)</summary>", "", "```json",
              json.dumps(doc, ensure_ascii=False, indent=1, sort_keys=True), "```", "</details>"]
    text = "\n".join(lines)
    return text if len(text) <= LIMIT else text[:LIMIT] + "\n…(recortado)"


def _gh(args: list[str], payload: dict | None = None):
    done = subprocess.run(["gh", "api", *args] + (["--input", "-"] if payload is not None else []),
                          input=json.dumps(payload) if payload is not None else None,
                          capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise RuntimeError("DECISION_PACKET_GITHUB_FAILED")
    return json.loads(done.stdout or "null")


def _add_label(repo: str, number: int, gh) -> None:
    try:
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"], {"labels": [LABEL]})
    except RuntimeError:
        try:  # first use in the repository: create the label, then retry once
            gh(["-X", "POST", f"repos/{repo}/labels"],
               {"name": LABEL, "color": LABEL_COLOR, "description": LABEL_DESCRIPTION})
        except RuntimeError:
            pass
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/labels"], {"labels": [LABEL]})


def _comments(repo: str, number: int, gh) -> list[dict]:
    pages = gh(["--paginate", "--slurp", f"repos/{repo}/issues/{number}/comments?per_page=100"])
    return [c for page in pages or [] for c in (page if isinstance(page, list) else [page])
            if isinstance(c, dict)]


def latest_packet_pin(comments: list[dict], slug: str) -> str | None:
    """The ficha pin of the latest packet the bot published for ``slug``."""
    found = None
    for c in comments:
        if (c.get("user") or {}).get("login") != BOT:
            continue
        for m in MARKER.finditer(str(c.get("body") or "")):
            if m.group(1) == slug:
                found = m.group(2)
    return found


def notify(root: Path, report_file: Path, repo: str, gh=_gh) -> str:
    doc = json.loads(report_file.read_text("utf-8"))
    slug = doc.get("request")
    match = SLUG.fullmatch(slug) if isinstance(slug, str) else None
    if (doc.get("schema_version") != SCHEMA or match is None
            or not SHA.fullmatch(str(doc.get("base_sha"))) or report_file.name != slug + ".json"):
        return "DECISION_PACKET_REPORT_INVALID"
    number = int(match.group(1))
    from pilot.config.project_config import storage_path
    meta = json.loads((storage_path("requests_root", root=root) / slug
                       / "request_meta.json").read_text("utf-8"))
    if meta.get("issue") != number:
        return "DECISION_PACKET_ISSUE_INVALID"
    issue = gh([f"repos/{repo}/issues/{number}"])
    labels = {x.get("name") for x in (issue or {}).get("labels", []) if isinstance(x, dict)}
    if (not isinstance(issue, dict) or issue.get("pull_request") or issue.get("state") != "open"
            or "lf-request" not in labels):
        return "DECISION_PACKET_ISSUE_NOT_OPEN"
    if doc.get("status") == "CLEAR":
        if LABEL not in labels:
            return "DECISION_PACKET_CLEAR"
        gh(["-X", "DELETE", f"repos/{repo}/issues/{number}/labels/{LABEL}"])
        return "DECISION_PACKET_LABEL_REMOVED"
    if doc.get("status") != "REQUIRES_DECISION" or not doc.get("decisions") \
            or not PIN.fullmatch(str((doc.get("ficha") or {}).get("source_pin_sha256"))) \
            or ("resume_pin" in doc and not PIN.fullmatch(str(doc["resume_pin"]))):
        return "DECISION_PACKET_REPORT_INVALID"
    sign = marker(slug, identity(doc))
    if any(sign in str(c.get("body", "")) and (c.get("user") or {}).get("login") == BOT
           for c in _comments(repo, number, gh)):
        outcome = "DECISION_PACKET_ALREADY_POSTED"
    else:
        gh(["-X", "POST", f"repos/{repo}/issues/{number}/comments"], {"body": body(doc)})
        outcome = "DECISION_PACKET_POSTED"
    if LABEL not in labels:
        _add_label(repo, number, gh)
    return outcome


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--reports", type=Path, required=True)
    args = parser.parse_args(argv)
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        print("DECISION_PACKET_REPO_INVALID", file=sys.stderr)
        return 1
    if not args.reports.is_dir():
        print("DECISION_PACKET_NONE")
        return 0
    failed = False
    for report_file in sorted(args.reports.glob("req-*.json")):
        try:
            outcome = notify(args.root.resolve(), report_file, repo)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError,
                subprocess.SubprocessError) as exc:
            outcome, failed = "DECISION_PACKET_FAILED:" + type(exc).__name__, True
        if outcome == "DECISION_PACKET_REPORT_INVALID":
            failed = True   # never silent: the job fails and the route watchdog wakes
        print(report_file.stem + ":" + outcome)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
