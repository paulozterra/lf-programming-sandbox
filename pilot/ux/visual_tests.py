"""CHG-1000: the measurable criteria of a visual spec, as visible browser tests.

Every GATE criterion of SBX_VISUAL_SPEC_V1 becomes an assertion of a declarative
case of pilot/worker_v08/playwright_gate.py (the same gate the FRONTEND lot
already runs over frontend/visible-tests, with --mutation-check): computed
styles exactly, box sizes and positions with their tolerance, per viewport and
color scheme. The cases are visible: the builder sees them from its first
attempt. The selector of an element is its hook, [data-sbx-el="<code>"], which
the spec declares, so the tests never depend on the prototype's markup.

REVIEW criteria (states that need an interaction, such as an open dialog) are
not gate cases: they go to the post-integration UX review (review_items).

Pure: generate() returns the suite; the CLI writes it where it is told. Wiring
the suite into the FRONTEND lot (generate_chain, plan_lots) is a later change.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pilot.ux import visual_spec

SUITE_SCHEMA_KEYS = {"cases", "covers"}
MAX_CASES = 120          # the whole visible suite is capped at 200 by the gate
CASE_ID = re.compile(r"[A-Za-z0-9_.-]{1,96}\Z")


class VisualTestsBlocked(ValueError):
    pass


def _slug(code: str) -> str:
    return code.lower().replace("_", "-")


def _short_element(spec: dict, element: str) -> str:
    prefix = spec["screen"] + "-EL-"
    return _slug(element[len(prefix):] if element.startswith(prefix) else element)


def _case_id(spec: dict, element: str, viewport: str, theme: str, tol=None) -> str:
    base = f"ux-{_slug(spec['fixture'])}-{viewport.lower()}-{theme.lower()}-{_short_element(spec, element)}"
    if tol is not None:
        base += f"-t{tol}".replace(".", "_")
    base = base[:96]
    if not CASE_ID.fullmatch(base):
        raise VisualTestsBlocked("VISUAL_TEST_CASE_ID_INVALID")
    return base


def gate_criteria(spec: dict) -> list[dict]:
    return [c for c in spec["criteria"] if c["check"] == "GATE"]


def review_items(spec: dict) -> list[dict]:
    """Criteria the post-integration UX review checks (not the gate)."""
    return [c for c in spec["criteria"] if c["check"] == "REVIEW"]


def generate(spec: dict) -> dict:
    """Visible suite {"covers": [REQ-...], "cases": [...]} for the GATE criteria.

    One case per (element, viewport, theme, box tolerance): its css holds the
    exact computed values, its box the sizes/positions sharing that tolerance.
    derived_from cites the spec version and the criterion ids (data only)."""
    errors = visual_spec.validate(spec)
    if errors:
        raise VisualTestsBlocked("VISUAL_SPEC_INVALID:" + errors[0])
    sizes = {v["code"]: {"width": v["width"], "height": v["height"]} for v in spec["viewports"]}
    groups: dict[tuple, dict] = {}
    for c in gate_criteria(spec):
        group = groups.setdefault((c["element"], c["viewport"], c["theme"]),
                                  {"css": {}, "boxes": {}, "ids": {}})
        if c["kind"] == "CSS":
            slot, prop = group["css"], c["property"]
            ids = group["ids"].setdefault(None, [])
        else:
            slot, prop = group["boxes"].setdefault(c["tolerance_px"], {}), c["property"]
            ids = group["ids"].setdefault(c["tolerance_px"], [])
        if slot.get(prop, c["expected"]) != c["expected"]:
            raise VisualTestsBlocked("VISUAL_TEST_CONTRADICTION:" + c["id"])
        slot[prop] = c["expected"]
        ids.append((c["id"], c["requirement"]))
    cases, covers = [], set()
    for (element, vp, theme), g in sorted(groups.items()):
        tolerances = sorted(g["boxes"])
        # The CSS values ride on the first box tolerance (or alone); each other
        # tolerance is a case of its own, since a case has one tolerance.
        parts = [(tolerances[0] if tolerances else None, True)] + [(t, False) for t in tolerances[1:]]
        for tol, with_css in parts:
            case = {"id": _case_id(spec, element, vp, theme, None if with_css else tol),
                    "path": spec["route"], "selector": visual_spec.hook_selector(spec, element),
                    "viewport": sizes[vp], "color_scheme": theme.lower()}
            refs = list(g["ids"].get(tol, [])) if tol is not None else []
            if with_css and g["css"]:
                case["css"] = dict(sorted(g["css"].items()))
                refs += g["ids"].get(None, [])
            if tol is not None:
                case["box"] = {**dict(sorted(g["boxes"][tol].items())), "tolerance_px": tol}
            covers |= {"REQ-" + r for _, r in refs}
            ids = sorted(i for i, _ in refs)
            note = f"visual_spec {spec['screen']} v{spec['spec_version']}: " + ",".join(
                i[len(spec["screen"]) + 1:] for i in ids)
            case["derived_from"] = note if len(note) <= 512 else note[:509] + "..."
            cases.append(case)
    if not cases:
        raise VisualTestsBlocked("VISUAL_TEST_NO_GATE_CRITERIA")
    if len(cases) > MAX_CASES:
        raise VisualTestsBlocked(f"VISUAL_TEST_TOO_MANY_CASES:{len(cases)}")
    if len({c["id"] for c in cases}) != len(cases):
        raise VisualTestsBlocked("VISUAL_TEST_CASE_ID_DUPLICATE")
    suite = {"covers": sorted(covers), "cases": cases}
    check_suite(suite)
    return suite


def check_suite(suite: dict) -> None:
    """Every generated case is accepted by the visible gate as it is."""
    from pilot.worker_v08.playwright_gate import BrowserBlocked, check_case
    if set(suite) != SUITE_SCHEMA_KEYS:
        raise VisualTestsBlocked("VISUAL_TEST_SUITE_INVALID")
    for case in suite["cases"]:
        try:
            check_case(case)
        except BrowserBlocked as exc:
            raise VisualTestsBlocked(f"VISUAL_TEST_CASE_REJECTED:{case['id']}:{exc}") from exc


def suite_path(spec: dict) -> str:
    """Where the suite goes: the FRONTEND visible tests root of the project
    (protected for lots), as generate_chain._visible_suite_root finds it."""
    from pilot.config import project_config
    roots = [r.rstrip("/") for r in project_config.area_component("FRONTEND", "npm")["test_roots"]
             if r.rstrip("/").endswith("visible-tests")]
    if len(roots) != 1:
        raise VisualTestsBlocked("VISUAL_TEST_SUITE_ROOT_UNRESOLVED")
    return f"{roots[0]}/ux-{_slug(spec['fixture'])}.json"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec")
    parser.add_argument("--out", help="file to write; prints to stdout if omitted")
    a = parser.parse_args(argv)
    try:
        suite = generate(visual_spec.load(Path(a.spec)))
    except VisualTestsBlocked as exc:
        print(str(exc))
        return 1
    text = json.dumps(suite, ensure_ascii=False, indent=1) + "\n"
    if a.out:
        Path(a.out).write_text(text, "utf-8")
        print(f"VISUAL_TESTS_WRITTEN:{len(suite['cases'])}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
