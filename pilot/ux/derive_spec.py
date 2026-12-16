"""CHG-1000: derive a SBX_VISUAL_SPEC_V1 draft from browser measurements.

Pure. The UX routine measures the private prototype (measure.py), writes its
annotations (the part a measure cannot give: which visual requirement each
element belongs to, layout labels, component anatomy and states, assets and
excluded elements, all with codes and short descriptions) and runs this to get
the spec. It then reviews it, runs the leak check against the prototype and
validates completeness against the ficha before opening the PR.

Annotations (SBX_UX_ANNOTATIONS_V1):
{"annotations": "SBX_UX_ANNOTATIONS_V1",
 "requirements": [{"code": "<SCREEN>-VR-CARD", "title": "...", "elements": ["<element>", ...],
                   "regions": ["CARD", ...]}],
 "layouts": {"DESKTOP": "CENTERED_CARD", ...},
 "region_elements": {"CARD": ["<element>", ...], ...},
 "region_attrs": {"BACKGROUND": {"background": "<asset code>", "description": "..."}, ...},
 "region_hooks": {"CARD": "<element that is the region>"},   (only these regions get criteria)
 "components": [... as in the spec ...], "assets": [...], "excluded_elements": [...],
 "box_properties": {"element": ["width", "height"], "region": ["width", "x"], "<code>": ["width", "x"]},
 "tolerance_px": {"default": 2, "<element>": 4}}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

from pilot.ux import visual_spec

PX = re.compile(r"(-?[0-9]+(?:\.[0-9]+)?)px\Z")
CSS_CRITERIA = {"element": ("font-size", "font-weight", "line-height", "color", "background-color",
                            "border-radius", "box-shadow"),
                "region": ("background-color", "border-radius", "box-shadow", "padding-top", "padding-left")}
NEUTRAL = {"background-color": ("rgba(0, 0, 0, 0)", "transparent"), "border-radius": ("0px",),
           "box-shadow": ("none",)}


class DeriveBlocked(ValueError):
    pass


def _px(value: str):
    m = PX.fullmatch(str(value).strip())
    return float(m.group(1)) if m else None


def _num(v):
    return int(v) if float(v).is_integer() else v


def _scale(samples) -> dict:
    types, spaces, radii, shadows, colors = {}, set(), set(), set(), {}
    for s in samples:
        if not s.get("visible"):
            continue
        st = s["styles"]
        size, lh = _px(st.get("font-size", "")), _px(st.get("line-height", ""))
        if s["target"] == "element" and size and lh:
            weight = int(st.get("font-weight", "400")) if str(st.get("font-weight", "")).isdigit() else 400
            types[(size, lh, weight)] = st.get("font-family", "")
        for prop in ("padding-top", "padding-right", "padding-bottom", "padding-left", "gap"):
            px = _px(st.get(prop, ""))
            if px:
                spaces.add(px)
        r = _px(st.get("border-radius", ""))
        if r:
            radii.add(r)
        if st.get("box-shadow") not in (None, "", "none"):
            shadows.add(st["box-shadow"])
        for prop in ("color", "background-color", "border-top-color"):
            value = st.get(prop, "")
            if value and value not in ("rgba(0, 0, 0, 0)", "transparent"):
                colors.setdefault(s["theme"], set()).add(value)
    family_ok = re.compile(r"[A-Za-z0-9 .,-]{1,160}\Z")
    return {
        "type": [{"token": f"ux_type_{_num(a)}_{_num(b)}_{c}".replace(".", "_"), "size_px": _num(a),
                  "line_height_px": _num(b), "weight": c,
                  **({"family": f} if f and family_ok.fullmatch(f) else {})}
                 for (a, b, c), f in sorted(types.items())],
        "space": [{"token": f"ux_space_{_num(v)}".replace(".", "_"), "px": _num(v)} for v in sorted(spaces)],
        "radius": [{"token": f"ux_radius_{_num(v)}".replace(".", "_"), "px": _num(v)} for v in sorted(radii)],
        "shadow": [{"token": f"ux_shadow_{i + 1}", "value": v} for i, v in enumerate(sorted(shadows))],
        "color": {theme: [{"token": f"ux_color_{theme.lower()}_{i + 1}", "value": v}
                          for i, v in enumerate(sorted(values))] for theme, values in sorted(colors.items())},
    }


class _Texts(HTMLParser):
    SKIP = {"style", "script"}
    PLAIN = {"class", "id", "style", "type", "role", "lang", "charset", "rel", "for", "name"}

    def __init__(self):
        super().__init__()
        self.found, self.skip = [], 0

    def handle_data(self, data):
        if not self.skip:
            self.found.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        self.found.extend(v for k, v in attrs if v and k not in self.PLAIN)

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1


def prototype_texts(folder: Path) -> list[str]:
    """Text nodes and attribute values of the prototype's html files, plus
    every file path: what the spec must never copy (leak check, private)."""
    out = []
    for path in sorted(Path(folder).rglob("*")):
        if not path.is_file():
            continue
        out.append(path.relative_to(folder).as_posix())
        if path.suffix.lower() in (".html", ".htm", ".svg"):
            parser = _Texts()
            parser.feed(path.read_text("utf-8", errors="replace"))
            out.extend(parser.found)
    return out


def derive(*, measurements: dict, annotations: dict, contract: dict, fixture: str, prototype: dict,
           spec_version: int = 1, date: str, browser: str = "", ux_request: str = "") -> dict:
    if measurements.get("measurements") != "SBX_UX_MEASUREMENTS_V1":
        raise DeriveBlocked("UX_MEASUREMENTS_INVALID")
    if annotations.get("annotations") != "SBX_UX_ANNOTATIONS_V1":
        raise DeriveBlocked("UX_ANNOTATIONS_INVALID")
    screen = contract["metadata"]["screen_code"]
    samples = measurements["samples"]
    owner = {}
    for req in annotations["requirements"]:
        for code in req.get("elements", []) + req.get("regions", []):
            owner.setdefault(code, req["code"])
    fallback = annotations["requirements"][0]["code"]
    tol = annotations.get("tolerance_px", {})
    box_props = annotations.get("box_properties", {"element": ["width", "height"], "region": ["width", "x"]})
    region_elements = annotations.get("region_elements", {})
    composition = []
    for vp in measurements["viewports"]:
        for theme in measurements["themes"]:
            regions = []
            for s in samples:
                if (s["viewport"], s["theme"], s["state"], s["target"]) != (vp["code"], theme, "DEFAULT", "region") \
                        or not s.get("visible"):
                    continue
                st = s["styles"]
                region = {"region": s["code"], "elements": list(region_elements.get(s["code"], [])),
                          "box": {k: _num(round(s["rect"][k])) for k in ("width", "x")}}
                region.update(annotations.get("region_attrs", {}).get(s["code"], {}))
                for key, prop in (("padding_px", "padding-left"), ("gap_px", "gap"), ("radius_px", "border-radius")):
                    px = _px(st.get(prop, ""))
                    if px:
                        region[key] = _num(px)
                regions.append(region)
            if regions:
                composition.append({"viewport": vp["code"], "theme": theme,
                                    "layout": annotations.get("layouts", {}).get(vp["code"], "SINGLE_COLUMN"),
                                    "regions": regions})
    criteria, n = [], 0

    def add(**row):
        nonlocal n
        n += 1
        criteria.append({"id": f"{screen}-VC-{n:04d}", **row})

    measured = {(s["code"], s["viewport"], s["theme"], s["state"]) for s in samples
                if s.get("visible") and s["target"] == "element"}
    for s in samples:
        if not s.get("visible"):
            continue
        code = s["code"]
        req = owner.get(code, fallback)
        element = code if s["target"] == "element" else annotations.get("region_hooks", {}).get(code)
        if element is None:
            continue   # a region without an element of the ficha has no hook to test
        if s["target"] == "region" and (element, s["viewport"], s["theme"], s["state"]) in measured:
            continue   # the element itself was measured: no duplicate criteria
        check = "GATE" if s["state"] == "DEFAULT" and s["target"] == "element" else "REVIEW"
        base = {"requirement": req, "element": element, "viewport": s["viewport"], "theme": s["theme"],
                "state": s["state"], "check": check}
        for prop in box_props.get(code, box_props.get(s["target"], [])):
            add(**base, kind="BOX", property=prop, expected=_num(round(s["rect"][prop])),
                tolerance_px=tol.get(code, tol.get("default", 2)))
        for prop in CSS_CRITERIA[s["target"]]:
            value = s["styles"].get(prop, "")
            if s["target"] == "element" and value in NEUTRAL.get(prop, ()):
                continue   # an absent background, radius or shadow is not a criterion
            if value and visual_spec.CSS_VALUE.fullmatch(value):
                add(**base, kind="CSS", property=prop, expected=value)
        if s["target"] == "element" and s["state"] == "DEFAULT":
            value = s["styles"].get("font-family", "")
            if value and visual_spec.CSS_VALUE.fullmatch(value):
                add(**{**base, "check": "REVIEW"}, kind="CSS", property="font-family", expected=value)
    spec = {
        "schema_version": visual_spec.SCHEMA, "screen": screen, "fixture": fixture,
        "route": contract["context"]["route"], "spec_version": spec_version,
        "prototype": {"ref": prototype["ref"], "content_sha256": prototype["content_sha256"]},
        "derived": {"routine": "SBX_UX_ROUTINE_V1", "date": date,
                    **({"browser": browser} if browser else {}), **({"ux_request": ux_request} if ux_request else {})},
        "viewports": measurements["viewports"], "themes": measurements["themes"],
        "hooks": {"attribute": "data-sbx-el"}, "scale": _scale(samples), "composition": composition,
        "components": annotations.get("components", []), "assets": annotations.get("assets", []),
        "requirements": [{"code": r["code"], "title": r["title"]} for r in annotations["requirements"]],
        "criteria": criteria,
    }
    if annotations.get("excluded_elements"):
        spec["excluded_elements"] = annotations["excluded_elements"]
    used = {c["requirement"] for c in criteria}
    spec["requirements"] = [r for r in spec["requirements"] if r["code"] in used]
    return spec


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--measurements", required=True)
    parser.add_argument("--annotations", required=True)
    parser.add_argument("--ficha", required=True, help="analysis/fixtures/<fixture>")
    parser.add_argument("--date", required=True)
    parser.add_argument("--spec-version", type=int, default=1)
    parser.add_argument("--browser", default="")
    parser.add_argument("--ux-request", default="")
    parser.add_argument("--prototype", help="decrypted prototype folder (private): leak check")
    parser.add_argument("--out", required=True)
    a = parser.parse_args(argv)
    ficha = Path(a.ficha)
    contract = json.loads((ficha / "screen_contract.json").read_text("utf-8"))["contract"]
    proto = visual_spec.ficha_prototype(contract.get("visual"))
    if proto is None:
        print("PANTALLA_SIN_PROTOTIPO")
        return 1
    spec = derive(measurements=json.loads(Path(a.measurements).read_text("utf-8")),
                  annotations=json.loads(Path(a.annotations).read_text("utf-8")), contract=contract,
                  fixture=ficha.name, prototype=proto, spec_version=a.spec_version, date=a.date,
                  browser=a.browser, ux_request=a.ux_request)
    Path(a.out).write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", "utf-8")
    problems = visual_spec.validate(spec) or visual_spec.completeness(spec, contract)
    if a.prototype:
        problems += visual_spec.leaks(spec, prototype_texts(Path(a.prototype)))
    for p in problems:
        print(p)
    print("VISUAL_SPEC_DRAFT_OK" if not problems else "VISUAL_SPEC_DRAFT_NOT_READY")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
