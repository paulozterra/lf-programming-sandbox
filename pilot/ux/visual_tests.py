"""CHG-1000: the measurable criteria of a visual spec, as visible browser tests.

Every GATE criterion of SBX_VISUAL_SPEC_V1 becomes an assertion of a declarative
case of pilot/worker_v08/playwright_gate.py (the same gate the FRONTEND lot
already runs over frontend/visible-tests, with --mutation-check): computed
styles exactly, box sizes and positions with their tolerance, per viewport and
color scheme. The cases are visible: the builder sees them from its first
attempt. The selector of an element is its hook, [data-sbx-el="<code>"], which
the spec declares, so the tests never depend on the prototype's markup.

REVIEW criteria (what cannot be measured deterministically, with its
review_reason) are not gate cases: they go to the post-integration UX review
(review_items). CHG-1077: a state other than DEFAULT is a gate case too: the
spec's "states" say how to reach it (the contract's answer of the API, symbolic
inputs, clicks), and the case carries those steps as its "setup"; anatomy parts,
relative positions, the veil's opacity, the font, the approved asset, circles
and the edges of each screen size are assertions of the case.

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
# CHG-1079: a screen that needs a session carries, once per suite, what must
# exist before it loads (visual_spec.suite_precondition); optional, so a suite
# without it is byte for byte what it was.
OPTIONAL_SUITE_KEYS = {"precondition"}
MAX_CASES = 300          # the gate's cap for one suite file (120; CHG-1077: 200; CHG-1079, owner 22/12: 300)
# CHG-1077: the symbolic inputs of a state's setup, as fixed fictitious values
# (never data of people): a reserved domain (.test) and an invented password.
INPUT_VALUES = {"VALID_EMAIL": "usuario.prueba@sbx.test", "VALID_PASSWORD": "Clave-Prueba-2026",
                "INVALID_EMAIL": "usuario-sin-arroba", "EMPTY": ""}
# The mock's correlation id; its trace_code (the contract's shape) comes from
# the spec's own state setup, as data, never from this code (T2 guard).
MOCK_CORRELATION = "sbx-ux-gate"
NEW_KINDS = ("FONT", "ASSET", "ALPHA", "REL", "SHAPE", "FIT")
CASE_ID = re.compile(r"[A-Za-z0-9_.-]{1,96}\Z")


class VisualTestsBlocked(ValueError):
    pass


def _slug(code: str) -> str:
    return code.lower().replace("_", "-")


def _short_element(spec: dict, element: str) -> str:
    prefix = spec["screen"] + "-EL-"
    return _slug(element[len(prefix):] if element.startswith(prefix) else element)


def _case_id(spec: dict, element: str, viewport: str, theme: str, tol=None,
             state: str = "DEFAULT", part: str | None = None, variant: str | None = None) -> str:
    base = f"ux-{_slug(spec['fixture'])}-{viewport.lower()}-{theme.lower()}"
    if state != "DEFAULT":
        base += "-" + _slug(state)
    if variant:
        base += "-" + _slug(variant)     # CHG-1079: a named variant of the state
    base += "-" + _short_element(spec, element)
    if part:
        base += "-" + _slug(part)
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


def setup_steps(spec: dict, state: str, variant: str | None = None) -> list[dict]:
    """CHG-1077: the gate steps of a state of the spec (selectors from hooks,
    inputs from INPUT_VALUES, the contract's error body from its codes).
    CHG-1079: of one named variant of the state, when given."""
    row = next(r for r in spec.get("states", []) if r["state"] == state and r.get("variant") == variant)
    steps = []
    for step in row["setup"]:
        kind, value = next(iter(step.items()))
        if kind == "mock":
            mock = {"method": value["method"], "path": value["path"], "status": value["status"]}
            if "error_code" in value or "outcome" in value:
                mock["json"] = {**({"outcome": value["outcome"]} if "outcome" in value else {}),
                                **({"error_code": value["error_code"]} if "error_code" in value else {}),
                                **({"trace_code": value["trace_code"]} if "trace_code" in value else {}),
                                "correlation_id": MOCK_CORRELATION}
            steps.append({"mock": mock})
        elif kind == "hold":
            steps.append({"hold": {"method": value["method"], "path": value["path"]}})
        elif kind == "fill":
            steps.append({"fill": {"selector": visual_spec.target_selector(spec, value["target"]),
                                   "value": INPUT_VALUES[value["input"]]}})
        elif kind == "pause":
            steps.append({"pause": value})
        else:
            steps.append({kind: visual_spec.target_selector(spec, value)})
    return steps


def _new_assertion(spec: dict, case: dict, c: dict) -> None:
    """Put a CHG-1077 criterion on its case (raises on a contradiction)."""
    kind = c["kind"]
    if kind == "FONT":
        key, value = "font", c["expected"]
    elif kind == "ASSET":
        asset = next(a for a in spec["assets"] if a["code"] == c["expected"])
        key, value = "asset", "/" + asset["path"].split("/public/", 1)[1]
    elif kind == "ALPHA":
        key, value = "alpha", {"min": c["expected"]["min"], "max": c["expected"]["max"]}
    elif kind == "SHAPE":
        key, value = "round", True
    elif kind == "FIT":
        key, value = "inside_viewport", True
    else:   # REL
        anchor = visual_spec.hook_selector(spec, c["anchor"]["element"], c["anchor"].get("part"))
        rows = case.setdefault("relative", [])
        row = next((r for r in rows if r["selector"] == anchor and r["tolerance_px"] == c["tolerance_px"]), None)
        if row is None:
            if len(rows) == 4:
                raise VisualTestsBlocked("VISUAL_TEST_TOO_MANY_ANCHORS:" + c["id"])
            row = {"selector": anchor, "tolerance_px": c["tolerance_px"]}
            rows.append(row)
        if row.get(c["property"], c["expected"]) != c["expected"]:
            raise VisualTestsBlocked("VISUAL_TEST_CONTRADICTION:" + c["id"])
        row[c["property"]] = c["expected"]
        return
    if case.get(key, value) != value:
        raise VisualTestsBlocked("VISUAL_TEST_CONTRADICTION:" + c["id"])
    case[key] = value


def generate(spec: dict) -> dict:
    """Visible suite {"covers": [REQ-...], "cases": [...]} for the GATE criteria.

    One case per (element, viewport, theme, box tolerance): its css holds the
    exact computed values, its box the sizes/positions sharing that tolerance.
    derived_from cites the spec version and the criterion ids (data only).
    CHG-1077: the default state's cases come first, exactly as before; then one
    case per (state, viewport, theme, element, part), grouped so that cases with
    the same setup follow each other (the gate measures that state once); then
    the edges of each screen size."""
    errors = visual_spec.validate(spec)
    if errors:
        raise VisualTestsBlocked("VISUAL_SPEC_INVALID:" + errors[0])
    sizes = {v["code"]: {"width": v["width"], "height": v["height"]} for v in spec["viewports"]}
    sizes.update({e["code"]: {"width": e["width"], "height": e["height"]}
                  for e in spec.get("edge_viewports", [])})
    groups: dict[tuple, dict] = {}
    for c in gate_criteria(spec):
        group = groups.setdefault((c["element"], c["viewport"], c["theme"], c["state"], c.get("part"),
                                   c.get("variant")),
                                  {"css": {}, "boxes": {}, "ids": {}, "new": []})
        if c["kind"] in NEW_KINDS:
            group["new"].append(c)
            group["ids"].setdefault(None, []).append((c["id"], c["requirement"]))
            continue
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
    edges = {e["code"] for e in spec.get("edge_viewports", [])}

    def order(item):
        (element, vp, theme, state, part, variant), _ = item
        stage = 2 if vp in edges else 0 if state == "DEFAULT" and part is None else 1
        if stage == 0:
            return (0, element, "", vp, theme, "", "")
        # CHG-1079: the variants of a state follow each other, each one grouped
        # like a state (without variants the order is exactly the one before).
        return (stage, state, variant or "", vp, theme, element, part or "")

    for (element, vp, theme, state, part, variant), g in sorted(groups.items(), key=order):
        tolerances = sorted(g["boxes"])
        # The CSS values ride on the first box tolerance (or alone); each other
        # tolerance is a case of its own, since a case has one tolerance.
        parts = [(tolerances[0] if tolerances else None, True)] + [(t, False) for t in tolerances[1:]]
        for tol, with_css in parts:
            case = {"id": _case_id(spec, element, vp, theme, None if with_css else tol, state, part, variant),
                    "path": spec["route"], "selector": visual_spec.hook_selector(spec, element, part),
                    "viewport": sizes[vp], "color_scheme": theme.lower()}
            if state != "DEFAULT":
                case["setup"] = setup_steps(spec, state, variant)
            refs = list(g["ids"].get(tol, [])) if tol is not None else []
            if with_css and g["css"]:
                case["css"] = dict(sorted(g["css"].items()))
            if with_css:
                refs += g["ids"].get(None, [])
                for c in g["new"]:
                    _new_assertion(spec, case, c)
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
    pre = visual_spec.suite_precondition(spec)
    if pre is not None:
        suite = {"covers": suite["covers"], "precondition": pre, "cases": cases}
    check_suite(suite)
    return suite


def check_suite(suite: dict) -> None:
    """Every generated case is accepted by the visible gate as it is."""
    from pilot.worker_v08.playwright_gate import BrowserBlocked, check_case, check_precondition
    if not SUITE_SCHEMA_KEYS <= set(suite) <= SUITE_SCHEMA_KEYS | OPTIONAL_SUITE_KEYS:
        raise VisualTestsBlocked("VISUAL_TEST_SUITE_INVALID")
    if "precondition" in suite:
        try:
            check_precondition(suite["precondition"])
        except BrowserBlocked as exc:
            raise VisualTestsBlocked(f"VISUAL_TEST_PRECONDITION_REJECTED:{exc}") from exc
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
        # CHG-1077: the approval state follows the owner's exceptions.
        problems += [f"{p}:{folder.name}" for p in visual_spec.approval_problems(Path(root), spec)]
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
        # CHG-1079: a screen that needs a session is measured with its
        # precondition, taken from the ficha (nothing invented).
        problems += [f"{p}:{folder.name}" for p in visual_spec.precondition_problems(Path(root), spec)]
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
