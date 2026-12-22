"""CHG-1200 rehearsal driver: a SYNTHETIC visual specification for one ficha,
written into the side's throwaway tree only (never the repository).

It is not derived from a prototype (none is read or decrypted): it takes the
shape of the login's committed specification in the same tree (viewports,
themes, hooks, scale, repository assets) and places the ficha's VIGENTE
elements in regions (pilot/rehearsal/fixtures/context_split/regions.json, or
four generic regions in the ficha's order), with generated measurable criteria
(boxes and styles). Its values are invented: they only give the FRONTEND lot a
visual material of a known size, so a rehearsal can exercise the UX stage and
the context split as a request created after their cuts would.

Size: ``auto`` picks the fewest criteria per element and view whose
specification is at least as large as the login's; ``<n>`` (1-12) fixes it
(10 is the local rehearsal of CHG-1047/1049: 1 170 criteria, about 428 KB).

Usage: python -I synthetic_visual_spec.py <tree> <fixture|request=<text>> <auto|n> <out.json>
Facts: status (VISUAL_SYNTHETIC_WRITTEN | VISUAL_SPEC_PRESENT |
VISUAL_SYNTHETIC_FAILED:<code>), criteria, per, spec_bytes, suite_bytes,
login_spec_bytes, regions.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REGIONS = Path(__file__).resolve().with_name("fixtures") / "context_split" / "regions.json"
TEMPLATE = "analysis/fixtures/sbx_saly_login/visual_spec.json"
FIXTURE = re.compile(r"sbx_[a-z0-9_]{1,60}")
GENERIC = ("HEADER", "MAIN", "SIDEBAR", "OVERLAY")
CSS = (("color", "rgb(8, 22, 49)"), ("font-size", "14px"), ("font-weight", "600"),
       ("line-height", "20px"), ("background-color", "rgb(255, 255, 255)"), ("border-radius", "8px"))
MAX_PER = 12


def regions_for(fixture: str, codes: list[str]) -> dict[str, list[str]]:
    """Region -> element codes; every VIGENTE element exactly once.

    CHG-1152: a table code the ficha does not have is left out (a self-test
    pins a tree with an older ficha), and a region left empty is dropped; an
    element of the ficha without a region still fails."""
    table = json.loads(REGIONS.read_text("utf-8")).get("fixtures", {}).get(fixture)
    if table:
        prefix = codes[0].rsplit("-EL-", 1)[0] + "-EL-"
        known = set(codes)
        regions = {name: [prefix + s for s in members if prefix + s in known] for name, members in table.items()}
        regions = {name: members for name, members in regions.items() if members}
    else:
        count = min(len(GENERIC), len(codes))
        size, extra = divmod(len(codes), count)
        regions, start = {}, 0
        for i, name in enumerate(GENERIC[:count]):
            end = start + size + (1 if i < extra else 0)
            regions[name] = codes[start:end]
            start = end
    placed = [c for members in regions.values() for c in members]
    if sorted(placed) != sorted(codes):
        raise ValueError("VISUAL_SYNTHETIC_REGIONS_MISMATCH")
    return regions


def build(template: dict, contract: dict, screen: str, regions: dict, per: int, spec_schema: str) -> dict:
    proto = contract["visual"]["prototype"]
    spec = {
        "schema_version": spec_schema, "screen": screen, "fixture": None,
        "route": contract["context"]["route"], "spec_version": 1,
        "prototype": {"ref": proto["ref"], "content_sha256": proto["content_sha256"]},
        "derived": {"routine": "SBX_UX_ROUTINE_V1", "date": "2026-12-21",
                    "browser": "ensayo sintetico CHG-1200"},
        "viewports": template["viewports"], "themes": template["themes"], "hooks": template["hooks"],
        "scale": template["scale"],
        "composition": [{"viewport": c["viewport"], "theme": c["theme"], "layout": "SHELL_SYNTHETIC",
                         "regions": [{"region": name, "elements": members}
                                     for name, members in regions.items()]}
                        for c in template["composition"]],
        "components": [{"element": code, "anatomy": ["CONTAINER", "LABEL"],
                        "states": [{"state": "DEFAULT"}, {"state": "HOVER", "description": "Tono mas oscuro"},
                                   {"state": "FOCUS", "description": "Anillo de foco visible"}]}
                       for members in regions.values() for code in members],
        "assets": [a for a in template["assets"] if a.get("origin") == "REPO"],
        "requirements": [{"code": f"{screen}-VR-{name}", "title": f"Region {name.lower()} (sintetica)"}
                         for name in regions],
        "criteria": [],
    }
    n = 0
    first = next(iter(regions.values()))[0]
    for name, members in regions.items():
        for code in members:
            for vp in spec["viewports"]:
                for theme in (spec["themes"] if code == first else spec["themes"][:1]):
                    for i in range(per):
                        n += 1
                        if i % 3 == 0:
                            row = {"kind": "BOX", "property": ("width", "height", "x", "y")[i % 4],
                                   "expected": 40 + (n % 300), "tolerance_px": 4}
                        else:
                            prop, val = CSS[(n + i) % len(CSS)]
                            row = {"kind": "CSS", "property": prop, "expected": val}
                        spec["criteria"].append({"id": f"{screen}-VC-{n:04d}", "requirement": f"{screen}-VR-{name}",
                                                 "element": code, "viewport": vp["code"], "theme": theme,
                                                 "state": "DEFAULT", "check": "GATE", **row})
    return spec


def write(tree: Path, fixture: str, size: str) -> dict:
    sys.path.insert(0, str(tree))
    from pilot.ux import visual_spec, visual_tests
    if not FIXTURE.fullmatch(fixture):
        return {"status": "VISUAL_SYNTHETIC_FAILED:FIXTURE_INVALID"}
    folder = tree / "analysis/fixtures" / fixture
    spec_path = folder / visual_spec.SPEC_FILE
    suite_path = tree / visual_tests.ficha_suite_path(fixture)
    if spec_path.exists():
        return {"status": "VISUAL_SPEC_PRESENT", "spec_bytes": spec_path.stat().st_size}
    template_path = tree / TEMPLATE
    if not template_path.is_file() or not (folder / "screen_contract.json").is_file():
        return {"status": "VISUAL_SYNTHETIC_FAILED:TEMPLATE_MISSING"}
    template = json.loads(template_path.read_text("utf-8"))
    contract = json.loads((folder / "screen_contract.json").read_text("utf-8"))["contract"]
    elements = json.loads((folder / "elements.json").read_text("utf-8"))["elements"]
    codes = [e["code"] for e in elements if e.get("status", "VIGENTE") == "VIGENTE"]
    if not codes:
        return {"status": "VISUAL_SYNTHETIC_FAILED:NO_ELEMENTS"}
    screen = codes[0].rsplit("-EL-", 1)[0]
    regions = regions_for(fixture, codes)
    target = template_path.stat().st_size
    choices = range(1, MAX_PER + 1) if size == "auto" else [int(size)]
    for per in choices:
        spec = build(template, contract, screen, regions, per, visual_spec.SCHEMA)
        if hasattr(visual_spec, "enforcement_gaps"):
            # CHG-1077: in a tree that enforces every declared state, the
            # invented HOVER/FOCUS (no GATE criteria) say why they are not
            # measured. Older trees (CHG-1200 pins) keep the same bytes.
            for comp in spec["components"]:
                for state in comp["states"]:
                    if state["state"] != "DEFAULT":
                        state["review_reason"] = "CAPTURE_ONLY"
        spec["fixture"] = fixture
        text = json.dumps(spec, ensure_ascii=False, indent=2) + "\n"
        if size != "auto" or len(text.encode("utf-8")) >= target or per == MAX_PER:
            break
    errors = visual_spec.validate(spec)
    gaps = visual_spec.completeness(spec, contract)
    if errors or gaps:
        return {"status": "VISUAL_SYNTHETIC_FAILED:SPEC_INVALID", "errors": (errors + gaps)[:5]}
    spec_path.write_text(text, "utf-8")
    suite_path.parent.mkdir(parents=True, exist_ok=True)
    suite_path.write_text(visual_tests.suite_text(visual_tests.generate(spec)), "utf-8")
    return {"status": "VISUAL_SYNTHETIC_WRITTEN", "criteria": len(spec["criteria"]), "per": per,
            "spec_bytes": spec_path.stat().st_size, "suite_bytes": suite_path.stat().st_size,
            "login_spec_bytes": target, "regions": {k: len(v) for k, v in regions.items()}}


def main(argv: list[str]) -> int:
    tree, fixture, size, out = Path(argv[0]).resolve(), argv[1], argv[2], Path(argv[3])
    if size != "auto" and not (size.isdigit() and 1 <= int(size) <= MAX_PER):
        facts = {"status": "VISUAL_SYNTHETIC_FAILED:SIZE_INVALID"}
    else:
        try:
            if fixture.startswith("request="):
                # The ficha the side's own request catalog resolves for the text.
                sys.path.insert(0, str(tree))
                from analysis.host.request_catalog import resolve
                _, source = resolve(tree, (fixture[len("request="):] + "\n").encode("utf-8"))
                fixture = source.name
            facts = write(tree, fixture, size)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            facts = {"status": "VISUAL_SYNTHETIC_FAILED:" + (str(exc) if str(exc).startswith("VISUAL_")
                                                              else type(exc).__name__)}
        except Exception as exc:  # noqa: BLE001 - e.g. the catalog refuses the text
            facts = {"status": "VISUAL_SYNTHETIC_FAILED:" + type(exc).__name__}
    out.write_text(json.dumps(facts, sort_keys=True) + "\n", "utf-8")
    print(json.dumps(facts, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
