"""CHG-1082: the visual spec of a screen whose prototype is a Figma snapshot,
from the values the ficha already declares (owner decision 31/12/2026).

A Figma design taken through the browser is pixels, not styles: nothing can be
measured from it. The ficha does carry exact values: colors (light and dark),
typography, radii, and which token each element uses
(``context.elements[].component_token``). So:

- every element whose token the ficha resolves gets GATE criteria from the
  ficha: text and background color, radius, font size, line height, weight and
  family, at every screen size and theme of the stage;
- sizes, positions, composition and shadows are not in the ficha: they are
  reviewed against the Figma image after integration (``figma_snapshot.review_crop``
  and ``ux_review.capture_diff``), without stopping the request.

The spec is marked ``derived.source = "FICHA_TOKENS"``; ``visual_spec.completeness``
accepts it only for a ficha whose prototype is ``SBX_FIGMA_SNAPSHOT_V1``. An
HTML prototype is still measured in Chromium, as before (rule 8).

    python3 -m pilot.ux.ficha_spec --ficha analysis/fixtures/<ficha> --date YYYY-MM-DD --out <visual_spec.json>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pilot.ux import derive_spec, visual_spec

SOURCE = "FICHA_TOKENS"
HEX = re.compile(r"#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?\Z")
NO_BOX = {"element": [], "region": []}


class FichaSpecBlocked(ValueError):
    pass


def css_color(value) -> str | None:
    """#RRGGBB[AA] as the browser computes it: rgb(r, g, b) or rgba(r, g, b, a)."""
    m = HEX.fullmatch(str(value or ""))
    if not m:
        return None
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    if m.group(2) is None or m.group(2).lower() == "ff":
        return f"rgb({r}, {g}, {b})"
    alpha = round(int(m.group(2), 16) / 255, 3)
    return f"rgba({r}, {g}, {b}, {alpha:g})"


def _px(value) -> str | None:
    return f"{value:g}px" if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _tables(visual: dict) -> dict:
    light = {c["token"]: c.get("hex") for c in visual.get("colors") or [] if isinstance(c, dict)}
    dark = {**light, **{c["token"]: c.get("hex") for c in visual.get("colors_dark") or [] if isinstance(c, dict)}}
    return {"colors": {"LIGHT": light, "DARK": dark},
            "type": {t["token"]: t for t in visual.get("typography") or [] if isinstance(t, dict)},
            "size": {s["token"]: s.get("px") for s in visual.get("spacing_and_radius") or [] if isinstance(s, dict)},
            "components": {c["token"]: c.get("bindings") or {} for c in visual.get("components") or []
                           if isinstance(c, dict)}}


def _type_styles(entry: dict) -> dict:
    styles = {"font-size": _px(entry.get("size_px")), "line-height": _px(entry.get("line_height_px")),
              "font-weight": str(entry["weight"]) if isinstance(entry.get("weight"), int) else None,
              "font-family": entry.get("family") if isinstance(entry.get("family"), str) else None}
    return {k: v for k, v in styles.items() if v}


def _component_styles(bindings: dict, tables: dict, theme: str) -> dict:
    colors = tables["colors"][theme]
    radius = _px(tables["size"].get(bindings.get("radius")))
    styles = {"color": css_color(colors.get(bindings.get("text"))),
              "background-color": css_color(colors.get(bindings.get("background"))),
              "border-radius": radius, "border-top-left-radius": radius}
    styles.update(_type_styles(tables["type"].get(bindings.get("typography")) or {}))
    return {k: v for k, v in styles.items() if v}


def element_styles(token, tables: dict, theme: str) -> dict:
    """Computed-style values the ficha fixes for an element token ({} if none)."""
    if token in tables["components"]:
        return _component_styles(tables["components"][token], tables, theme)
    if token in tables["type"]:
        return _type_styles(tables["type"][token])
    return {}


def tokened_elements(contract: dict) -> dict:
    """{element code: token} of the VIGENTE elements whose token gives values."""
    tables = _tables(contract.get("visual") or {})
    out = {}
    for element in (contract.get("context") or {}).get("elements") or []:
        if isinstance(element, dict) and element.get("status", "VIGENTE") == "VIGENTE" \
                and element_styles(element.get("component_token"), tables, "LIGHT"):
            out[element["code"]] = element["component_token"]
    return out


def measurements(contract: dict, viewports: list[dict], themes: list[str]) -> dict:
    """SBX_UX_MEASUREMENTS_V1 built from the ficha's values (no boxes)."""
    tables, samples = _tables(contract.get("visual") or {}), []
    for code, token in tokened_elements(contract).items():
        for vp in viewports:
            for theme in themes:
                samples.append({"viewport": vp["code"], "theme": theme, "state": "DEFAULT", "target": "element",
                                "code": code, "visible": True,
                                "rect": {"x": 0, "y": 0, "width": 0, "height": 0},
                                "styles": element_styles(token, tables, theme), "alpha": None})
    return {"measurements": "SBX_UX_MEASUREMENTS_V1", "viewports": viewports, "themes": themes, "samples": samples}


def derive(contract: dict, fixture: str, date: str, viewports: list[dict], themes: list[str],
           spec_version: int = 1, ux_request: str = "") -> dict:
    proto = visual_spec.ficha_prototype(contract.get("visual"))
    if proto is None or proto.get("bundle") != visual_spec.FIGMA_BUNDLE:
        raise FichaSpecBlocked("FICHA_SPEC_ONLY_FOR_FIGMA_SNAPSHOT")
    codes = list(tokened_elements(contract))
    if not codes:
        raise FichaSpecBlocked("FICHA_SPEC_NO_TOKENED_ELEMENTS")
    screen = contract["metadata"]["screen_code"]
    annotations = {"annotations": "SBX_UX_ANNOTATIONS_V1", "box_properties": NO_BOX,
                   "requirements": [{"code": f"{screen}-VR-FICHA", "elements": codes,
                                     "title": "Colores, tipografía y radios que declara la ficha"}]}
    spec = derive_spec.derive(measurements=measurements(contract, viewports, themes), annotations=annotations,
                              contract=contract, fixture=fixture, prototype=proto, spec_version=spec_version,
                              date=date, ux_request=ux_request)
    spec["derived"]["source"] = SOURCE
    return spec


def main(argv=None) -> int:
    from pilot.ux import ux_request
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ficha", required=True, help="analysis/fixtures/<fixture>")
    parser.add_argument("--date", required=True)
    parser.add_argument("--spec-version", type=int, default=1)
    parser.add_argument("--ux-request", default="")
    parser.add_argument("--out", required=True)
    a = parser.parse_args(argv)
    ficha = Path(a.ficha)
    contract = json.loads((ficha / "screen_contract.json").read_text("utf-8"))["contract"]
    cfg = ux_request.config()
    try:
        spec = derive(contract, ficha.name, a.date, cfg["viewports"], cfg["themes"], a.spec_version, a.ux_request)
    except FichaSpecBlocked as exc:
        print(str(exc))
        return 1
    Path(a.out).write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", "utf-8")
    problems = visual_spec.validate(spec) or visual_spec.completeness(spec, contract)
    for p in problems:
        print(p)
    print("VISUAL_SPEC_DRAFT_OK" if not problems else "VISUAL_SPEC_DRAFT_NOT_READY")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
