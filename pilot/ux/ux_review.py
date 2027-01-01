"""CHG-1000: post-integration UX review, the report of differences only.

When a FRONTEND lot of a screen with a visual spec is integrated, the UX
routine measures the integrated page with the same probe format (each element
mapped to its hook, [data-sbx-el="<code>"], and the states reached with the
same actions) and compares:
- every criterion of the spec (GATE and REVIEW) with the measure of the
  result: compare_criteria();
- screenshots of the result with the prototype's (taken privately in the
  routine): capture_diff() gives only a number per viewport, theme and state.
The published report (SBX_UX_REVIEW_V1) has criterion ids, codes, expected
values (already public in the spec), observed values of the public result and
difference ratios. Never a screenshot nor anything of the prototype.

What is missing goes to the H_REPORT (as the review's own section) and is the
input of the next version of the ficha. Division of work with the auditor
(pilot/audit): the auditor checks rules and behavior (RULE:<code> criteria,
security); the UX review checks only the visual requirements (REQ-<screen>-VR-*)
and their criteria. Neither repeats the other's findings.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
from pathlib import Path

from pilot.ux import visual_spec

PX = re.compile(r"(-?[0-9]+(?:\.[0-9]+)?)px\Z")
CAPTURE_TOLERANCE = 0.02     # share of pixels that may differ before a capture counts as different


def _state(row: dict) -> str:
    """CHG-1079: a named variant of a state is its own key, "<STATE>.<VARIANT>"
    (a row without variant keeps its state name, as before)."""
    return row["state"] + ("." + row["variant"] if row.get("variant") else "")


def _index(measurements: dict) -> dict:
    return {(s["code"], s["viewport"], s["theme"], _state(s)): s for s in measurements["samples"]
            if s["target"] in ("element", "part")}


def _code(element: str, part: str | None) -> str:
    return element + (":" + part if part else "")


def _new_kind(c: dict, sample: dict, seen: dict, widths: dict) -> tuple | None:
    """CHG-1077: (observed, code) when a FONT/ASSET/ALPHA/REL/SHAPE/FIT
    criterion does not hold in the measured result, else None."""
    st, rect = sample.get("styles", {}), sample["rect"]
    if c["kind"] == "FONT":
        got = st.get("font-family", "").split(",")[0].strip().strip("'\"").strip()
        return None if got.lower() == c["expected"].lower() else (got, "UX_FONT_DIFFERS")
    if c["kind"] == "ASSET":   # the measure only says whether there is an image (paths stay private)
        return None if st.get("background-image") == "IMAGE" else (st.get("background-image"), "UX_ASSET_MISSING")
    if c["kind"] == "ALPHA":
        got = sample.get("alpha")
        ok = got is not None and c["expected"]["min"] <= got <= c["expected"]["max"]
        return None if ok else (got, "UX_ALPHA_DIFFERS")
    if c["kind"] == "SHAPE":
        w, h, radius = rect["width"], rect["height"], st.get("border-top-left-radius", "0px")
        px = PX.fullmatch(radius)
        ok = abs(w - h) <= 1.5 and ((radius.endswith("%") and float(radius[:-1]) >= 50)
                                    or (px is not None and float(px.group(1)) >= min(w, h) / 2 - 1))
        return None if ok else (f"{w}x{h} r={radius}", "UX_SHAPE_DIFFERS")
    if c["kind"] == "FIT":
        width = widths.get(c["viewport"])
        ok = width is not None and rect["x"] >= -1 and rect["x"] + rect["width"] <= width + 1
        return None if ok else (f"{rect['x']}..{rect['x'] + rect['width']} de {width}", "UX_OUTSIDE_VIEWPORT")
    other = seen.get((_code(c["anchor"]["element"], c["anchor"].get("part")), c["viewport"], c["theme"], _state(c)))
    if other is None or not other.get("visible"):
        return ("NO_VISIBLE", "UX_ELEMENT_MISSING")
    a, b = rect, other["rect"]
    values = {"left": a["x"] - b["x"], "right": a["x"] + a["width"] - b["x"] - b["width"],
              "top": a["y"] - b["y"], "bottom": a["y"] + a["height"] - b["y"] - b["height"],
              "center_x": a["x"] + a["width"] / 2 - b["x"] - b["width"] / 2,
              "center_y": a["y"] + a["height"] / 2 - b["y"] - b["height"] / 2,
              "width": a["width"] - b["width"],
              "center_x_right": a["x"] + a["width"] / 2 - b["x"] - b["width"],
              "center_y_top": a["y"] + a["height"] / 2 - b["y"]}
    if c["property"] == "above":
        ok = a["y"] + a["height"] <= b["y"] + c["tolerance_px"]
        return None if ok else (round(a["y"] + a["height"] - b["y"], 1), "UX_RELATION_DIFFERS")
    got = round(values[c["property"]], 1)
    return None if abs(got - c["expected"]) <= c["tolerance_px"] else (got, "UX_RELATION_DIFFERS")


def compare_criteria(spec: dict, measurements: dict) -> list[dict]:
    """One row per criterion that does not hold in the measured result."""
    seen = _index(measurements)
    widths = {v["code"]: v["width"] for v in list(spec["viewports"]) + list(spec.get("edge_viewports", []))}
    rows = []
    for c in spec["criteria"]:
        sample = seen.get((_code(c["element"], c.get("part")), c["viewport"], c["theme"], _state(c)))
        base = {k: c[k] for k in ("id", "requirement", "element", "viewport", "theme", "state", "property")}
        base["state"] = _state(c)
        if c.get("part"):
            base["part"] = c["part"]
        if sample is None or not sample.get("visible"):
            rows.append({**base, "expected": c["expected"], "observed": "NO_VISIBLE", "code": "UX_ELEMENT_MISSING"})
            continue
        if c["kind"] not in ("BOX", "CSS"):
            miss = _new_kind(c, sample, seen, widths)
            if miss is not None:
                rows.append({**base, "expected": c["expected"], "observed": miss[0], "code": miss[1]})
            continue
        if c["kind"] == "BOX":
            got = sample["rect"][c["property"]]
            if abs(got - c["expected"]) > c["tolerance_px"]:
                rows.append({**base, "expected": f"{c['expected']} ± {c['tolerance_px']}", "observed": got,
                             "code": "UX_BOX_DIFFERS"})
        else:
            got = sample["styles"].get(c["property"], "")
            if got != c["expected"]:
                rows.append({**base, "expected": c["expected"], "observed": got, "code": "UX_STYLE_DIFFERS"})
    return rows


def capture_diff(prototype_png: bytes, result_png: bytes, channel_tolerance: int = 24) -> float:
    """Share of pixels whose color differs by more than channel_tolerance in
    any channel (1.0 if the sizes differ). Needs Pillow in the routine's
    environment; the captures never leave it."""
    from PIL import Image, ImageChops
    a = Image.open(io.BytesIO(prototype_png)).convert("RGB")
    b = Image.open(io.BytesIO(result_png)).convert("RGB")
    if a.size != b.size:
        return 1.0
    diff = ImageChops.difference(a, b).point(lambda v: 255 if v > channel_tolerance else 0)
    mask = diff.convert("L").point(lambda v: 255 if v else 0)
    hist = mask.histogram()
    return round(hist[255] / (a.size[0] * a.size[1]), 4)


def report(spec: dict, measurements: dict, captures: dict | None = None, *, request: str, task: str,
           merge_sha: str) -> dict:
    """SBX_UX_REVIEW_V1 (public). captures: {"DESKTOP:LIGHT:DEFAULT": ratio, ...}."""
    differences = compare_criteria(spec, measurements)
    failed = {d["requirement"] for d in differences}
    capture_rows = [{"layout": k, "different_pixels": v, "differs": v > CAPTURE_TOLERANCE}
                    for k, v in sorted((captures or {}).items())]
    out = {
        "schema_version": "SBX_UX_REVIEW_V1", "request": request, "task": task, "merge_sha": merge_sha,
        "screen": spec["screen"], "spec_version": spec["spec_version"],
        "spec_sha256": visual_spec.spec_sha256(spec),
        "requirements": [{"id": "REQ-" + r["code"], "status": "DIFFERS" if r["code"] in failed else "MATCHES"}
                         for r in spec["requirements"]],
        "differences": differences, "captures": capture_rows,
        "verdict": "MATCHES" if not differences and not any(r["differs"] for r in capture_rows) else "DIFFERS",
    }
    errors = visual_spec.public_safety({k: v for k, v in out.items() if k != "differences"})
    if errors:
        raise ValueError("UX_REVIEW_UNSAFE:" + errors[0])
    return out


def markdown(review: dict) -> str:
    """Section for the H_REPORT and input for the next version of the ficha."""
    lines = [f"## Revisión UX ({review['screen']}, especificación v{review['spec_version']})", "",
             f"Veredicto: **{review['verdict']}**", ""]
    for r in review["requirements"]:
        lines.append(f"- `{r['id']}`: {r['status']}")
    if review["differences"]:
        lines += ["", "| Criterio | Elemento | Pantalla | Tema | Estado | Propiedad | Esperado | Observado |",
                  "|---|---|---|---|---|---|---|---|"]
        for d in review["differences"][:200]:
            lines.append(f"| {d['id']} | {d['element']} | {d['viewport']} | {d['theme']} | {d['state']} | "
                         f"{d['property']} | {d['expected']} | {d['observed']} |")
    if review["captures"]:
        lines += ["", "| Captura | Píxeles distintos | ¿Difiere? |", "|---|---|---|"]
        lines += [f"| {c['layout']} | {c['different_pixels']:.2%} | {'sí' if c['differs'] else 'no'} |"
                  for c in review["captures"]]
        # CHG-1247: say it when the number has no criterion that explains it.
        explained = {f"{d['viewport']}:{d['theme']}:{d['state']}" for d in review["differences"]}
        alone = [c for c in review["captures"] if c["differs"] and c["layout"] not in explained]
        if alone:
            lines += ["", f"{len(alone)} capturas pasan del {CAPTURE_TOLERANCE:.0%} aunque todos sus criterios se "
                      "cumplen: esta revisión no dice en qué parte de la pantalla está la diferencia."]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--spec", required=True)
    parser.add_argument("--measurements", required=True, help="measure.py output on the integrated page")
    parser.add_argument("--captures", help="private json {layout: ratio} computed with capture_diff")
    parser.add_argument("--request", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--merge-sha", required=True)
    parser.add_argument("--out", required=True)
    a = parser.parse_args(argv)
    review = report(visual_spec.load(Path(a.spec)), json.loads(Path(a.measurements).read_text("utf-8")),
                    json.loads(Path(a.captures).read_text("utf-8")) if a.captures else None,
                    request=a.request, task=a.task, merge_sha=a.merge_sha)
    Path(a.out).write_text(json.dumps(review, ensure_ascii=False, indent=1) + "\n", "utf-8")
    Path(a.out).with_suffix(".md").write_text(markdown(review), "utf-8")
    print("UX_REVIEW_" + review["verdict"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
