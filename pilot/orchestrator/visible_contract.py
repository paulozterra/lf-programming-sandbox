"""CHG-0889: a protected visible test that contradicts the request's new screen contract.

Visible test cases (the visible test suite of the FRONTEND component) are reused as regression in
every FRONTEND lot. When a request changes the screen contract on purpose
(e.g. a form width token), a protected case that still asserts the old value
makes every builder attempt fail. This module compares, before any lot opens,
each case of the request's screen with the value derived from the contract.

The link from a case to the contract is never guessed: it comes from the
owner-governed registry pilot/registry/visible_contract_bindings.json. A case
property is either bound (to a region token, an element's typography or an
element that fills its region) or listed as unbound with a reason. Cases on the
screen's routes that the registry does not list are reported as unbound
(NO_REGISTRADO); unbound cases never block, they are published as a warning.

Results:
- contradiction: VISIBLE_TEST_CONTRADICTS_CONTRACT:<case>:<property>:<required>:<contract>
- underivable:   VISIBLE_TEST_CONTRACT_UNDERIVABLE:<case> (+ reason); never invents a value
- unbound:       VISIBLE_TEST_SIN_VINCULO:<case>:<reason> (warning only)

`resolve` rewrites only the contradicting cases to the contract value with a
derived_from note; compatible cases are untouched and nothing is deleted.
Limits: only measurable px sizes and numeric weights bound to tokens; texts,
order, colours and behaviour are out of scope (README_VISIBLE_CONTRACT.md).
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import os
import re
from pathlib import Path

BINDINGS = "pilot/registry/visible_contract_bindings.json"
BINDINGS_VERSION = "LF_VISIBLE_CONTRACT_BINDINGS_V1"
REPORT_VERSION = "LF_VISIBLE_CONTRACT_CHECK_V1"
REPORT_DIR_ENV = "LF_VISIBLE_CONTRACT_REPORT_DIR"
CONTRACT_PATH = ("programming_context_snapshot", "decision_context",
                 "material_ledger", "source_detail", "a3_material_contract",
                 "contract_sections")
SCREEN = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+\Z")
CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
ROUTE = re.compile(r"/[A-Za-z0-9/_-]*\Z")
PROPERTY = re.compile(r"(css:[a-z][a-z-]{0,63}|box:(?:width|height))\Z")
ELEMENT = re.compile(r"[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+\Z")
REGION = re.compile(r"[A-Z][A-Z0-9_]{0,63}\Z")
FIELD = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SUITE_FILE = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}[.]json\Z")
REASON_MAX = 300
_UNSAFE = re.compile(r"[\x00-\x1f\x7f]|://|[^\s@]+@[^\s@]+")
SOURCES = {
    # A token at a path of a composition region (per viewport or not).
    "REGION_TOKEN": {"region", "path", "derive"},
    # A typography field of the element's component token (size_px, weight...).
    "ELEMENT_TYPOGRAPHY": {"element", "field"},
    # An element that the contract declares STRETCH in its region takes the
    # region's width at the path; anything else is not derivable.
    "ELEMENT_FILLS_REGION": {"element", "region", "path"},
}
DERIVES = ("PX", "MAX_PX")


class VisibleContractBlocked(ValueError):
    pass


class Underivable(Exception):
    pass


def _fail(code: str):
    raise VisibleContractBlocked(code)


# ------------------------------------------------------------------ registry

def _reason(value) -> bool:
    return (isinstance(value, str) and value == value.strip() and 0 < len(value) <= REASON_MAX
            and not _UNSAFE.search(value))


def _valid_source(source) -> bool:
    if not isinstance(source, dict) or source.get("kind") not in SOURCES:
        return False
    if set(source) != SOURCES[source["kind"]] | {"kind"}:
        return False
    if "region" in source and not (isinstance(source["region"], str)
                                   and REGION.fullmatch(source["region"])):
        return False
    if "element" in source and not (isinstance(source["element"], str)
                                    and ELEMENT.fullmatch(source["element"])):
        return False
    if "path" in source and not (isinstance(source["path"], list) and 0 < len(source["path"]) <= 4
                                 and all(isinstance(p, str) and FIELD.fullmatch(p)
                                         for p in source["path"])):
        return False
    if "field" in source and not (isinstance(source["field"], str)
                                  and FIELD.fullmatch(source["field"])):
        return False
    return "derive" not in source or source["derive"] in DERIVES


def load_bindings(root: Path) -> dict:
    """{screen: {"suite": str, "routes": [...], "entries": [...]}}; strict."""
    path = Path(root) / BINDINGS
    if not path.exists():
        return {}
    if path.is_symlink() or not path.is_file():
        _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO")
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise VisibleContractBlocked("VISIBLE_CONTRACT_BINDINGS_INVALIDO") from exc
    screens = data.get("screens") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or set(data) != {"schema_version", "screens"}
            or data["schema_version"] != BINDINGS_VERSION or not isinstance(screens, dict)):
        _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO")
    for screen, block in screens.items():
        if (not SCREEN.fullmatch(screen) or not isinstance(block, dict)
                or set(block) != {"routes", "entries"}
                or not isinstance(block["routes"], list) or not block["routes"]
                or any(not isinstance(r, str) or not ROUTE.fullmatch(r) for r in block["routes"])
                or not isinstance(block["entries"], list)):
            _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO")
        seen = set()
        for row in block["entries"]:
            if not isinstance(row, dict) or not isinstance(row.get("file"), str) \
                    or not SUITE_FILE.fullmatch(row["file"]) \
                    or not isinstance(row.get("case"), str) or not CASE_ID.fullmatch(row["case"]):
                _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO")
            prop = row.get("property")
            if prop is not None and not (isinstance(prop, str) and PROPERTY.fullmatch(prop)):
                _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO")
            if "source" in row:
                ok = (set(row) == {"file", "case", "property", "source"} and prop is not None
                      and _valid_source(row["source"]))
            else:
                ok = (set(row) - {"property"} == {"file", "case", "unbound"}
                      and _reason(row["unbound"]))
            key = (row["file"], row["case"], prop)
            if not ok or key in seen or (row["file"], row["case"], None) in seen \
                    or (prop is None and any(k[:2] == key[:2] for k in seen)):
                _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO")
            seen.add(key)
    return screens


# ------------------------------------------------------------------ contract

def contract_visual(package: dict) -> dict | None:
    node = package
    for key in CONTRACT_PATH:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    visual = node.get("visual") if isinstance(node, dict) else None
    return visual if isinstance(visual, dict) else None


def _viewport(visual: dict, width) -> str:
    if not isinstance(width, (int, float)) or isinstance(width, bool):
        raise Underivable("el caso no fija el ancho del viewport")
    hits = []
    for row in visual.get("viewports") or []:
        if not isinstance(row, dict) or not isinstance(row.get("viewport"), str):
            continue
        low, high = row.get("min_width"), row.get("max_width")
        if isinstance(low, int) and width >= low and (high is None or (
                isinstance(high, int) and width <= high)):
            hits.append(row["viewport"])
    if len(hits) != 1:
        raise Underivable(f"el ancho {width} no cae en un único viewport del contrato")
    return hits[0]


def _token(visual: dict, name: str) -> dict:
    rows = [r for key in ("layout_tokens", "spacing_and_radius")
            for r in visual.get(key) or [] if isinstance(r, dict) and r.get("token") == name]
    if len(rows) != 1:
        raise Underivable(f"{name} no es un token de medida único del contrato")
    return rows[0]


def _px(visual: dict, name: str, derive: str, viewport, depth=0) -> tuple[int, str]:
    """(px, citation) of a measure token; never computes a proportion."""
    if depth > 3:
        raise Underivable(f"{name}: cadena de tokens demasiado larga")
    row = _token(visual, name)
    if isinstance(row.get("px"), int) and not isinstance(row.get("px"), bool) \
            and set(row) == {"token", "px"}:
        return row["px"], f"{name} = {row['px']} px"
    if "by_viewport" in row:
        if viewport is None:
            raise Underivable(f"{name} depende del viewport y el caso no lo fija")
        value = (row["by_viewport"] or {}).get(viewport)
        if isinstance(value, int) and not isinstance(value, bool):
            return value, f"{name}[{viewport}] = {value} px"
        if isinstance(value, str):
            px, cite = _px(visual, value, derive, viewport, depth + 1)
            return px, f"{name}[{viewport}] = {cite}"
        raise Underivable(f"{name} no tiene valor para {viewport}")
    if "ratio" in row:
        if derive == "MAX_PX" and isinstance(row.get("max_token"), str):
            px, cite = _px(visual, row["max_token"], "PX", viewport, depth + 1)
            return px, f"{name} (tope max_token {cite})"
        raise Underivable(f"{name} es una proporción ({row.get('ratio')}); no fija un valor en px")
    raise Underivable(f"{name} no tiene un valor en px")


def _region(visual: dict, name: str) -> dict:
    regions = [r for r in ((visual.get("composition") or {}).get("regions") or [])
               if isinstance(r, dict) and r.get("region") == name]
    if len(regions) != 1:
        raise Underivable(f"la región {name} no es única en el contrato")
    return regions[0]


def _at(region: dict, path: list, viewport) -> tuple[str, str]:
    node = region
    for key in path:
        if not isinstance(node, dict) or key not in node:
            raise Underivable(f"la región {region.get('region')} no declara {'.'.join(path)}")
        node = node[key]
    where = ".".join(path)
    if isinstance(node, dict):
        if viewport is None:
            raise Underivable(f"{where} depende del viewport y el caso no lo fija")
        node = node.get(viewport)
        where += "." + str(viewport)
    if not isinstance(node, str):
        raise Underivable(f"{where} no es un token")
    return node, where


def contract_value(visual: dict, source: dict, width) -> tuple[float, str]:
    """(value, citation) the contract fixes for one bound case property."""
    viewport = None
    if width is not None:
        viewport = _viewport(visual, width)
    kind = source["kind"]
    if kind == "ELEMENT_TYPOGRAPHY":
        elements = [e for e in ((visual.get("_context") or {}).get("elements") or [])
                    if isinstance(e, dict) and e.get("code") == source["element"]]
        if len(elements) != 1 or not isinstance(elements[0].get("component_token"), str):
            raise Underivable(f"{source['element']} no tiene un token tipográfico único")
        token = elements[0]["component_token"]
        rows = [r for r in visual.get("typography") or []
                if isinstance(r, dict) and r.get("token") == token]
        value = rows[0].get(source["field"]) if len(rows) == 1 else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise Underivable(f"{token} no fija {source['field']}")
        return value, f"pantalla.json {token}.{source['field']} = {value}"
    region = _region(visual, source["region"])
    if kind == "ELEMENT_FILLS_REGION":
        declared = [e for e in region.get("elements") or []
                    if isinstance(e, dict) and e.get("code") == source["element"]]
        if len(declared) != 1 or declared[0].get("align") != "STRETCH":
            raise Underivable(f"el contrato no declara que {source['element']} ocupe el ancho "
                              f"de {source['region']} (align STRETCH)")
        if any(k in (region.get("layout") or {}) for k in ("padding_x", "padding_left",
                                                               "padding_right")):
            raise Underivable(f"{source['region']} declara padding horizontal")
        name, where = _at(region, source["path"], viewport)
        px, cite = _px(visual, name, "PX", viewport)
        return px, f"pantalla.json {source['region']}.{where} = {cite} ({source['element']} STRETCH)"
    name, where = _at(region, source["path"], viewport)
    px, cite = _px(visual, name, source["derive"], viewport)
    return px, f"pantalla.json {source['region']}.{where} = {cite}"


# ------------------------------------------------------------------ cases

def _case_value(case: dict, prop: str) -> tuple[float, str, float]:
    """(number, unit, tolerance) the case requires for prop."""
    group, name = prop.split(":", 1)
    if group == "box":
        box = case.get("box")
        value = box.get(name) if isinstance(box, dict) else None
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise Underivable(f"el caso no exige box.{name}")
        tol = box.get("tolerance_px", 0)
        if not isinstance(tol, (int, float)) or isinstance(tol, bool) or tol < 0:
            raise Underivable("tolerance_px inválido")
        return value, "px", tol
    css = case.get("css")
    value = css.get(name) if isinstance(css, dict) else None
    match = re.fullmatch(r"(-?[0-9]+(?:[.][0-9]+)?)(px)?", value.strip()) if isinstance(value, str) else None
    if match is None:
        raise Underivable(f"css {name} = {value!r} no es un valor numérico comparable")
    return float(match.group(1)), match.group(2) or "", 0


def _fmt(value, unit) -> str:
    number = int(value) if float(value).is_integer() else value
    return f"{number}{unit}"


def _suite_cases(root: Path, suite: str) -> dict:
    """{file: {case_id: case}} of the suite folder."""
    out = {}
    folder = Path(root) / suite
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        data = json.loads(path.read_text("utf-8"))
        cases = data.get("cases") if isinstance(data, dict) else None
        if not isinstance(cases, list):
            _fail("VISIBLE_CONTRACT_SUITE_INVALIDA:" + path.name)
        rows = {}
        for case in cases:
            if not isinstance(case, dict) or not isinstance(case.get("id"), str) \
                    or case["id"] in rows:
                _fail("VISIBLE_CONTRACT_SUITE_INVALIDA:" + path.name)
            rows[case["id"]] = case
        out[path.name] = rows
    return out


def _route(case: dict) -> str | None:
    path = case.get("path")
    return path.split("?", 1)[0] if isinstance(path, str) else None


def check(root: Path, screen: str, package: dict, suite: str) -> dict | None:
    """Detector result for the request's screen, or None when the registry has
    nothing for it (no change, no warning, no reads beyond the registry)."""
    screens = load_bindings(root)
    block = screens.get(screen)
    if block is None:
        return None
    visual = contract_visual(package)
    cases = _suite_cases(root, suite)
    contradictions, underivable, unbound, compatible = [], [], [], []
    registered = set()
    if visual is not None:
        sections = package
        for key in CONTRACT_PATH:
            sections = sections[key]
        visual = {**visual, "_context": sections.get("context") or {}}
    for row in block["entries"]:
        case = cases.get(row["file"], {}).get(row["case"])
        if case is None:
            _fail("VISIBLE_CONTRACT_BINDINGS_INVALIDO:" + row["file"] + ":" + row["case"])
        registered.add((row["file"], row["case"]))
        label = row["case"] + (":" + row["property"] if row.get("property") else "")
        if "unbound" in row:
            unbound.append({"file": row["file"], "case": row["case"],
                            "property": row.get("property"), "reason": row["unbound"]})
            continue
        prop = row["property"]
        try:
            if visual is None:
                raise Underivable("el paquete del pedido no trae la sección visual del contrato")
            required, unit, tol = _case_value(case, prop)
            viewport = case.get("viewport")
            width = viewport.get("width") if isinstance(viewport, dict) else None
            source = row["source"]
            needs_viewport = source["kind"] != "ELEMENT_TYPOGRAPHY"
            value, cite = contract_value(visual, source, width if needs_viewport else None)
            wanted_unit = "" if source["kind"] == "ELEMENT_TYPOGRAPHY" and \
                source["field"] in ("weight",) else "px"
            if unit != wanted_unit and prop.startswith("css:"):
                raise Underivable(f"unidad {unit or 'sin unidad'} frente a {wanted_unit or 'sin unidad'}")
        except Underivable as why:
            underivable.append({"file": row["file"], "case": row["case"], "property": prop,
                                "reason": str(why),
                                "code": "VISIBLE_TEST_CONTRACT_UNDERIVABLE:" + row["case"]})
            continue
        entry = {"file": row["file"], "case": row["case"], "property": prop,
                 "required": _fmt(required, unit), "contract": _fmt(value, unit),
                 "viewport": width, "tolerance_px": tol, "derived_from": cite}
        if abs(required - value) > tol:
            entry["code"] = ("VISIBLE_TEST_CONTRADICTS_CONTRACT:" + row["case"] + ":" + prop + ":"
                             + entry["required"] + ":" + entry["contract"])
            contradictions.append(entry)
        else:
            compatible.append(label)
    for file, rows in sorted(cases.items()):
        for case_id, case in rows.items():
            if (file, case_id) not in registered and _route(case) in block["routes"]:
                unbound.append({"file": file, "case": case_id, "property": None,
                                "reason": "NO_REGISTRADO: el caso no figura en " + BINDINGS})
    return {"schema_version": REPORT_VERSION, "screen": screen, "suite": suite,
            "contradictions": contradictions, "underivable": underivable,
            "unbound": unbound, "compatible": sorted(compatible)}


def blocking_code(report: dict | None) -> str | None:
    if not report:
        return None
    if report["contradictions"]:
        return "VISIBLE_TEST_CONTRADICTS_CONTRACT"
    if report["underivable"]:
        return "VISIBLE_TEST_CONTRACT_UNDERIVABLE"
    return None


def log_lines(report: dict | None) -> list[str]:
    if not report:
        return []
    lines = [d["code"] for d in report["contradictions"]]
    lines += [d["code"] + ":" + d["property"] + " (" + d["reason"] + ")" for d in report["underivable"]]
    lines += ["VISIBLE_TEST_SIN_VINCULO:" + d["case"] + (":" + d["property"] if d["property"] else "")
              + " (" + d["reason"] + ")" for d in report["unbound"]]
    return lines


def write_report(slug: str, report: dict | None, base_sha: str) -> None:
    """Hand the report to the workflow's notice step (outside the repo)."""
    folder = os.environ.get(REPORT_DIR_ENV)
    if not folder or not report or not (report["contradictions"] or report["underivable"]
                                        or report["unbound"]):
        return
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    (out / (slug + ".json")).write_text(json.dumps(
        {**report, "request": slug, "base_sha": base_sha}, ensure_ascii=False, indent=2,
        sort_keys=True) + "\n", "utf-8")


# ------------------------------------------------------------------ resolution

def resolve(root: Path, report: dict) -> list[str]:
    """Rewrite only the contradicting cases to the contract value. Keeps ids,
    adds derived_from, leaves compatible cases untouched, deletes nothing."""
    changed = []
    by_file = {}
    for item in report["contradictions"]:
        by_file.setdefault(item["file"], []).append(item)
    for file, items in sorted(by_file.items()):
        path = Path(root) / report["suite"] / file
        raw = path.read_text("utf-8")
        data = json.loads(raw)
        if json.dumps(data, indent=2, ensure_ascii=False) + "\n" != raw:
            _fail("VISIBLE_CONTRACT_SUITE_FORMATO:" + file)
        index = {c["id"]: c for c in data["cases"]}
        for item in items:
            case = index[item["case"]]
            group, name = item["property"].split(":", 1)
            old = item["required"]
            if group == "box":
                number = float(item["contract"][:-2]) if item["contract"].endswith("px") \
                    else float(item["contract"])
                case["box"][name] = int(number) if number.is_integer() else number
            else:
                case["css"][name] = item["contract"]
            note = f"{item['derived_from']}; antes {old} (VISIBLE_TEST_CONTRADICTS_CONTRACT)"
            prior = case.get("derived_from")
            case["derived_from"] = note if not prior else prior + " | " + note
            changed.append(file + ":" + item["case"] + ":" + item["property"])
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf-8",
                        newline="\n")
    return changed


# ------------------------------------------------------------------ CLI

def _request_inputs(root: Path, slug: str) -> tuple[str, dict, str]:
    from pilot.config.project_config import storage_path
    from analysis.host.request_catalog import resolve as resolve_screen
    folder = storage_path("requests_root", root=root) / slug
    screen, _ = resolve_screen(root, (folder / "request.md").read_bytes())
    package = json.loads((folder / "analysis.json").read_text("utf-8"))
    from pilot.orchestrator.generate_chain import _visible_suite_root
    suite = _visible_suite_root()
    if suite is None:
        _fail("VISIBLE_CONTRACT_SIN_SUITE")
    return screen, package, suite


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("check", "resolve"))
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--request-id", required=True)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    screen, package, suite = _request_inputs(root, args.request_id)
    report = check(root, screen, package, suite)
    if args.command == "resolve":
        changed = resolve(root, report) if report else []
        print(json.dumps({"changed": changed}, ensure_ascii=False))
        return 0
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 2 if blocking_code(report) else 0


if __name__ == "__main__":
    raise SystemExit(main())
