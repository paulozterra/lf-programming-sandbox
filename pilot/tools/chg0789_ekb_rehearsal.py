#!/usr/bin/env python3
"""TEMPORARY (CHG-0789 rehearsal): removed before the merge is requested.

Regenerates, read-only against the real EKB, the lot context of the V2 lots
with the F4.6 code (by catalogue codes + route-scoped text, with the T56 text
search kept) and compares it with the ekb.md delivered in V2.

Output (log and step summary only): codes, source_context, authorities and
counts. The only text printed is each entry's title in the sample ekb.md of
req1005backend1 (owner's request, 03/12/2026); never patron, causa raiz,
prevencion, validacion nor evidencia. Exceptions print their class only.
Never writes anything: no files in the repo, no EKB writes, no GitHub calls.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pilot/ekb"))
import route_ekb as r  # noqa: E402

LOTS = ("req1005backend1", "req1005frontend2", "req1005frontend22")
SAMPLE = "req1005backend1"
OUT: list[str] = []


def say(line: str = "") -> None:
    print(line)
    OUT.append(line)


def v2_codes(task: str) -> list[str]:
    text = (ROOT / ".lf/worker-context" / task / "ekb.md").read_text("utf-8")
    return [line[3:].split(" — ", 1)[0].strip() for line in text.splitlines() if line.startswith("## ")]


def lot_inputs(task: str) -> tuple[str, list[str], list[str]]:
    receipt = json.loads((ROOT / ".lf/worker-context" / task / "receipt.json").read_text("utf-8"))
    skills = [s.get("code") for s in receipt.get("skills", []) if isinstance(s, dict)]
    return receipt["area"], skills, list(receipt["source_lot_paths"])


def where(code: str, sections: dict) -> list[str]:
    return [k for k, s in sections.items() if code in {e["codigo"] for e in s["entries"]}]


def compare(task: str) -> dict:
    area, skills, paths = lot_inputs(task)
    old = v2_codes(task)
    res = r.lookup_lot(area, skills, paths)
    s = res["sections"]
    ctx = {e["codigo"]: e["source_context"] for sec in s.values() for e in sec["entries"]}
    filtered = {e["codigo"] for k in ("codes", "route_text") for e in s[k]["entries"]}
    say(f"### {task} ({area}, skills {', '.join(skills)})")
    say(f"- Codigos pedidos por etiqueta ({len(res['codes'])}): {', '.join(res['codes']) or '-'}")
    say(f"- Terminos: {', '.join(res['terms'])}")
    for key in ("codes", "route_text", "text_unfiltered"):
        sec = s[key]
        reasons: dict[str, int] = {}
        for o in sec["omitted"]:
            reasons[o["reason"]] = reasons.get(o["reason"], 0) + 1
        say(f"- Seccion {key}: {len(sec['entries'])} devueltas; omitidas {reasons or '{}'}; "
            f"de otro contexto {sec['omitted_other_context']}; saneo redacciones={sec['redactions']} "
            f"descartadas={sec['dropped']}"
            + (f"; pedidos sin fila en el EKB {len(sec['not_found'])}" if "not_found" in sec else ""))
        for e in sec["entries"]:
            say(f"  - {e['codigo']} | {e['source_context'] or '-'} | {e['autoridad']}")
    say("- Comparacion con el ekb.md de V2 (codigo | source_context | ahora en):")
    lost_route = []
    for code in old:
        now = where(code, s)
        route = code.startswith("LF-ROUTE-")
        if route and code not in filtered:
            lost_route.append(code)
        say(f"  - {code} | {ctx.get(code) or ('(no devuelto)' if not now else '-')} | "
            f"{', '.join(now) or 'AUSENTE'}{' | RUTA' if route else ''}")
    new_filtered = sorted(filtered - set(old))
    foreign_old = [c for c in old if not c.startswith("LF-ROUTE-")]
    say(f"- Aparecen en las secciones filtradas (no estaban en V2): {', '.join(new_filtered) or '-'}")
    say(f"- De otros proyectos en V2: {len(foreign_old)}; salen de las secciones filtradas: "
        f"{len([c for c in foreign_old if c not in filtered])}; siguen en la seccion sin filtrar: "
        f"{len([c for c in foreign_old if c in {e['codigo'] for e in s['text_unfiltered']['entries']}])}")
    say(f"- Entradas de la ruta de V2 perdidas en las secciones filtradas: {', '.join(lost_route) or 'ninguna'}"
        + (" -> DEFECTO" if lost_route else ""))
    say()
    return {"task": task, "lost_route": lost_route}


def sample() -> None:
    area, skills, paths = lot_inputs(SAMPLE)
    md, manifest, status = r.lot_context(area, skills, paths)
    say(f"### ekb.md de ejemplo regenerado para {SAMPLE} (solo encabezados, codigos y titulos)")
    say(f"Estado: {status}")
    say("```")
    for line in (md or b"").decode("utf-8").splitlines():
        if line.startswith(("# ", "## ", "### ", "- Autoridad:")):
            say(line)
    say("```")
    say(f"### ekb_manifest.json de {SAMPLE}")
    say("```json")
    for line in manifest.decode("utf-8").splitlines():
        say(line)
    say("```")
    say()
    env = {k: v for k, v in os.environ.items() if k != r.load_config()["read_secret"]}
    md, manifest, status = r.lot_context(area, skills, paths, env=env)
    say(f"### Caso sin secreto ({SAMPLE}): ekb.md {'presente' if md else 'ausente'}, estado {status}")
    say("```json")
    for line in manifest.decode("utf-8").splitlines():
        say(line)
    say("```")


def main() -> int:
    say("## CHG-0789 ensayo real: EKB por codigos (solo lectura)")
    if not os.environ.get(r.load_config()["read_secret"], "").strip():
        say("Sin secreto de lectura en este job: no hay ensayo real.")
    results = []
    for task in LOTS:
        try:
            results.append(compare(task))
        except r.EkbError as exc:
            say(f"### {task}: EKB no disponible ({exc})")
        except Exception as exc:  # never print server text
            say(f"### {task}: error {type(exc).__name__}")
    try:
        sample()
    except r.EkbError as exc:
        say(f"Muestra: EKB no disponible ({exc})")
    except Exception as exc:
        say(f"Muestra: error {type(exc).__name__}")
    lost = [x for res in results for x in res["lost_route"]]
    say(f"Resultado: {len(results)} lotes comparados; entradas de la ruta perdidas: {len(lost)}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("\n".join(OUT) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
