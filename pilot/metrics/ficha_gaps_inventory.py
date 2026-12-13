#!/usr/bin/env python3
"""Inventory of the gaps of every sandbox ficha (part E of "ficha lista para
programar"): the control of CHG-0915 run dry over analysis/fixtures/sbx_*.

    ficha_gaps_inventory.py --write   regenerate evidence/ficha_gaps/
    ficha_gaps_inventory.py --check   fail if the committed inventory is stale

It is a report for the owner to decide what each ficha should define; it
corrects nothing and blocks nothing. Deterministic: the same fichas and the
same vocabulary give the same bytes.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.host import ficha_readiness as fr  # noqa: E402

SCHEMA = "LF_FICHA_GAPS_INVENTORY_V1"
FIXTURES = "analysis/fixtures"
OUT = "evidence/ficha_gaps"
WHAT = {   # owner-facing wording of each missing word of the vocabulary
    "interaccion": "qué es (botón o enlace) y qué hace",
    "accion": "qué es la acción sugerida (botón o enlace) y qué hace",
    "referencia": "qué identificador se muestra como referencia",
    "error_desconocido": "qué error se muestra ante un código desconocido",
    "agrupacion": "cómo se agrupan los errores (un bloque o varios)",
    "anuncio": "cómo se anuncia el error",
    "foco": "si el error mueve el foco",
    "persistencia": "cuánto dura el bloque de error",
    "posicion": "dónde va el bloque de error",
    "inventario_elementos": "la lista de elementos que el usuario ve o toca",
    "rol_no_clasificado": "qué tipo de elemento es (su rol aún no está en el vocabulario)",
    "peticion_sin_obligatorios": "qué campos son obligatorios en el cuerpo o query, o si la petición no tiene ninguno de los dos",
    "peticion_invalida_sin_respuesta": "qué respuesta devuelve el servidor ante una petición inválida",
    "peticion_ambigua": "cómo se reconcilia el manejo de peticiones inválidas con los campos obligatorios",
}


def _label(contract: dict, element: str) -> str:
    context = contract.get("context") if isinstance(contract.get("context"), dict) else {}
    for item in context.get("elements") or []:
        if isinstance(item, dict) and item.get("code") == element:
            return " ".join(x for x in (item.get("role"), item.get("label_visible")) if isinstance(x, str))
    for item in contract.get("errors") or []:
        if isinstance(item, dict) and item.get("error_code") == element:
            return " ".join(x for x in (item.get("title"), "·", item.get("action_label")) if isinstance(x, str)
                            and x).strip(" ·")
    return ""


def inventory(root: Path = ROOT) -> dict:
    vocab = fr.vocabulary()
    fichas = []
    for folder in sorted((root / FIXTURES).glob("sbx_*")):
        if not folder.is_dir():
            continue
        contract, rules, general = fr.from_fixture(folder)
        rows = []
        for gap in fr.gaps(contract, rules, vocab, error_rule_codes=general,
                           service_rules=fr.rr.fixture_rules_from_folder(folder)):
            base = gap["missing"].split(".")[0]
            what = (f"qué se ve y qué se anuncia en el estado {gap['missing']}"
                    if gap["path"].startswith("ficha:visible_states/") else WHAT.get(base, ""))
            rows.append({"element": gap["element"], "label": _label(contract, gap["element"]),
                         "missing": gap["missing"], "what": what, "path": gap["path"],
                         "rule_refs": gap["rule_refs"]})
        fichas.append({"fixture": folder.relative_to(root).as_posix(), "screen": fr._screen(contract),
                       "gaps": len(rows), "rows": rows})
    return {"schema_version": SCHEMA, "vocabulary": vocab.get("schema_version"),
            "total_gaps": sum(f["gaps"] for f in fichas), "fichas": fichas}


def markdown(data: dict) -> str:
    out = ["# Inventario de brechas de las fichas (CHG-0920)", "",
           "Generado con `python3 pilot/metrics/ficha_gaps_inventory.py --write` (control \"ficha lista para "
           f"programar\", CHG-0915, vocabulario `{data['vocabulary']}`), en seco y sin corregir nada. "
           "Es para que el owner decida qué debe definir cada ficha; una brecha no bloquea ningún pedido. "
           "Lo que la ficha no define viaja como \"no definido\" al constructor y al examinador.", "",
           f"Total: **{data['total_gaps']}** brechas.", "",
           "| Ficha | Pantalla | Brechas |", "|---|---|---|"]
    out += [f"| `{f['fixture']}` | {f['screen']} | {f['gaps']} |" for f in data["fichas"]]
    for f in data["fichas"]:
        out += ["", f"## `{f['fixture']}` ({f['screen']})", "",
                "| Elemento | Qué es | Falta | Ruta | Reglas relacionadas |", "|---|---|---|---|---|"]
        for r in f["rows"]:
            what = r["what"] or r["missing"]
            if r["what"] and "." in r["missing"]:
                what += f" ({r['missing']})"
            rules = ", ".join(r["rule_refs"]) or "—"
            out.append(f"| `{r['element']}` | {r['label'] or '—'} | {what} | `{r['path']}` | {rules} |")
    return "\n".join(out) + "\n"


def render(root: Path = ROOT) -> dict[str, str]:
    data = inventory(root)
    return {f"{OUT}/inventory.json": json.dumps(data, ensure_ascii=False, indent=2) + "\n",
            f"{OUT}/INVENTARIO.md": markdown(data)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    files = render()
    if args.write:
        for rel, text in files.items():
            (ROOT / rel).parent.mkdir(parents=True, exist_ok=True)
            (ROOT / rel).write_text(text, "utf-8")
        print("FICHA_GAPS_INVENTORY_WRITTEN")
        return 0
    stale = [rel for rel, text in files.items()
             if not (ROOT / rel).is_file() or (ROOT / rel).read_text("utf-8") != text]
    if stale:
        print("FICHA_GAPS_INVENTORY_STALE:" + ",".join(stale))
        return 1
    print("FICHA_GAPS_INVENTORY_CURRENT")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
