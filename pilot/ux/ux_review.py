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


def _index(measurements: dict) -> dict:
    return {(s["code"], s["viewport"], s["theme"], s["state"]): s for s in measurements["samples"]
            if s["target"] == "element"}


def compare_criteria(spec: dict, measurements: dict) -> list[dict]:
    """One row per criterion that does not hold in the measured result."""
    seen = _index(measurements)
    rows = []
    for c in spec["criteria"]:
        sample = seen.get((c["element"], c["viewport"], c["theme"], c["state"]))
        base = {k: c[k] for k in ("id", "requirement", "element", "viewport", "theme", "state", "property")}
        if sample is None or not sample.get("visible"):
            rows.append({**base, "expected": c["expected"], "observed": "NO_VISIBLE", "code": "UX_ELEMENT_MISSING"})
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
