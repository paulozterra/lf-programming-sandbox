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
import sys
from pathlib import Path

from pilot.ux import derive_spec, visual_spec

SOURCE = "FICHA_TOKENS"
NO_BOX = {"element": [], "region": []}


class FichaSpecBlocked(ValueError):
    pass


css_color = visual_spec.css_color
element_styles = visual_spec.element_styles
tokened_elements = visual_spec.tokened_elements
_tables = visual_spec.ficha_token_tables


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
