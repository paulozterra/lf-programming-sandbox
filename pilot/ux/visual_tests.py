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


FICHA_SUITE = "visual_tests.json"


def suite_text(suite: dict) -> str:
    """The exact bytes of a suite file (the routine writes them, CI compares)."""
    return json.dumps(suite, ensure_ascii=False, indent=1) + "\n"


def ficha_suite_path(fixture: str) -> str:
    """CHG-1006: where a screen's visual suite lives: in its ficha, beside the
    spec. Not under frontend/visible-tests/, whose cases run for every
    FRONTEND lot of every request: a visual suite gates only the lots of its
    own screen, and only when the stage is ENFORCED (visual_lot.binding)."""
    return f"analysis/fixtures/{fixture}/{FICHA_SUITE}"


def check_fichas(root: Path) -> list[str]:
    """Every ficha with a visual spec has its suite, byte for byte what the
    spec generates, and the asset files it declares (CHG-1053); no suite
    without a spec."""
    problems = []
    for folder in sorted((Path(root) / "analysis/fixtures").iterdir()):
        if not folder.is_dir():
            continue
        spec_file, suite_file = folder / "visual_spec.json", folder / FICHA_SUITE
        if not spec_file.is_file():
            if suite_file.exists():
                problems.append("VISUAL_TESTS_ORPHAN:" + folder.name)
            # CHG-1062: no prototype captures without the spec that references them.
            problems += _mockup_problems(Path(root), folder, None)
            continue
        if not suite_file.is_file() or suite_file.is_symlink():
            problems.append("VISUAL_TESTS_MISSING:" + folder.name)
            continue
        try:
            spec = visual_spec.load(spec_file)
            expected = suite_text(generate(spec))
        except (VisualTestsBlocked, ValueError) as exc:
            problems.append(f"VISUAL_TESTS_SPEC_INVALID:{folder.name}:{str(exc)[:80]}")
            continue
        # CHG-1053: every declared asset file is in the tree with its sha256.
        missing = visual_spec.asset_problems(Path(root), spec)
        problems += [f"{p}:{folder.name}" for p in missing]
        if not missing:
            # CHG-1054: an extracted asset is not, by content, one the
            # repository already has (asset_match: margin cropped, scaled,
            # pixels compared with tolerance).
            from pilot.ux import asset_match
            try:
                problems += [f"{p}:{folder.name}" for p in asset_match.duplicates(Path(root), spec)]
            except asset_match.AssetMatchBlocked as exc:
                problems.append(f"{exc}:{folder.name}")
        if suite_file.read_text("utf-8") != expected:
            problems.append("VISUAL_TESTS_STALE:" + folder.name)
        # CHG-1062: an official font travels with its license, both byte for
        # byte the registry's; the prototype captures match their index.
        from pilot.ux import official_fonts
        for source in sorted({a.get("source") for a in spec.get("assets") or []
                              if a.get("origin") == "OFFICIAL"}):
            try:
                problems += [f"{p}:{folder.name}" for p in official_fonts.tree_problems(Path(root), source)]
            except (KeyError, ValueError, OSError):
                problems.append(f"VISUAL_FONT_SOURCE_UNKNOWN:{source}:{folder.name}")
        problems += _mockup_problems(Path(root), folder, spec)
    return problems + undeclared_public_files(Path(root))


def _mockup_problems(root: Path, folder: Path, spec: dict | None) -> list[str]:
    from pilot.ux import mockups
    try:
        contract = json.loads((folder / "screen_contract.json").read_text("utf-8")).get("contract") or {}
        proto = ((contract.get("visual") or {}).get("prototype") or {}).get("content_sha256")
    except (OSError, ValueError, AttributeError):
        proto = None
    return mockups.check(root, folder.name, spec, proto)


def undeclared_public_files(root: Path) -> list[str]:
    """CHG-1053: every file in the FRONTEND public folder is an asset some
    ficha declares (its contract's ``visual.brand_assets`` or its visual
    spec's ``assets``), with that sha256. A UX PR cannot slip in an image or
    font the spec does not declare (rule 3: a declared new asset makes the PR
    OWNER_REQUIRED)."""
    import hashlib
    from pilot.config import project_config
    public = Path(root) / project_config.area_component("FRONTEND", "npm")["root"].rstrip("/") / "public"
    declared: dict[str, set] = {}
    for folder in sorted((Path(root) / "analysis/fixtures").iterdir()):
        rows = []
        try:
            contract = json.loads((folder / "screen_contract.json").read_text("utf-8")).get("contract") or {}
            rows += (contract.get("visual") or {}).get("brand_assets") or []
        except (OSError, ValueError, AttributeError):
            pass
        try:
            rows += visual_spec.load(folder / "visual_spec.json").get("assets") or []
        except (OSError, ValueError, AttributeError):
            pass
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("path"), str):
                declared.setdefault(row["path"], set()).add(row.get("sha256"))
    # CHG-1062: the official fonts and their licenses (official_fonts.json),
    # byte for byte; a font file still enters only with a spec that declares it.
    from pilot.ux import official_fonts
    for rel, sha in official_fonts.public_files().items():
        declared.setdefault(rel, set()).add(sha)
    problems = []
    if public.is_dir():
        for path in sorted(p for p in public.rglob("*") if p.is_file() or p.is_symlink()):
            rel = path.relative_to(Path(root)).as_posix()
            if path.is_symlink() or rel not in declared:
                problems.append("VISUAL_ASSET_UNDECLARED:" + rel)
            elif hashlib.sha256(path.read_bytes()).hexdigest() not in declared[rel]:
                problems.append("VISUAL_ASSET_UNDECLARED_SHA256:" + rel)
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec", nargs="?")
    parser.add_argument("--out", help="file to write; prints to stdout if omitted")
    parser.add_argument("--check-fichas", action="store_true",
                        help="CHG-1006: every ficha suite equals what its spec generates")
    a = parser.parse_args(argv)
    if a.check_fichas:
        problems = check_fichas(Path(__file__).resolve().parents[2])
        for line in problems:
            print(line)
        print("VISUAL_TESTS_FICHAS_OK" if not problems else "VISUAL_TESTS_FICHAS_INVALID")
        return 0 if not problems else 1
    if not a.spec:
        parser.error("spec is required")
    try:
        suite = generate(visual_spec.load(Path(a.spec)))
    except VisualTestsBlocked as exc:
        print(str(exc))
        return 1
    text = suite_text(suite)
    if a.out:
        Path(a.out).write_text(text, "utf-8")
        print(f"VISUAL_TESTS_WRITTEN:{len(suite['cases'])}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
