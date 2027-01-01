"""CHG-1000: SBX_VISUAL_SPEC_V1, the visual specification of a screen.

The UX routine derives it from the screen's private prototype (pilot/prototypes,
age) and opens a PR that adds it to the ficha as
analysis/fixtures/<fixture>/visual_spec.json. Only derived data reaches the
public repository: measures, composition, short descriptions and codes. Never
the prototype, its texts or its assets (CLAUDE.md rule 3).

This module is pure (stdlib, no I/O besides the CLI): validation, public
safety, completeness against the ficha, content fingerprints and the FRONTEND
requirements that the criteria become. Nothing in the route calls it yet: T7,
A9 and the rule ledger connect to it in later changes (CHG-1000, piece map).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA = "SBX_VISUAL_SPEC_V1"
REQUIREMENT_CONTENT = "SBX_VISUAL_REQ_CONTENT_V1"
SPEC_FILE = "visual_spec.json"

VIEWPORT_CODES = ("DESKTOP", "TABLET", "MOBILE")
THEMES = ("LIGHT", "DARK")
STATES = ("DEFAULT", "HOVER", "FOCUS", "ACTIVE", "DISABLED", "PROCESSING",
          "INVALID", "FIELD_ERROR", "GENERAL_ERROR", "LOCKED", "OPEN", "SELECTED", "EMPTY",
          "NETWORK_ERROR", "UNEXPECTED_ERROR")
ASSET_KINDS = ("IMAGE", "FONT")
APPROVALS = ("APPROVED", "PENDING_OWNER")
# CHG-1053: where an asset file comes from: already in the repository, or
# extracted from the encrypted prototype by the UX routine in its PR.
# CHG-1062: or a font of its official distribution (official_fonts.json).
ASSET_ORIGINS = ("REPO", "PROTOTYPE", "OFFICIAL")
ASSET_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".avif", ".woff2")
ASSET_MAX_BYTES = 2_000_000
CRITERION_KINDS = ("BOX", "CSS", "FONT", "ASSET", "ALPHA", "REL", "SHAPE", "FIT")
BOX_PROPERTIES = ("width", "height", "x", "y")
CHECKS = ("GATE", "REVIEW")
# CHG-1077 (owner 21/12/2026): what the spec defines is enforced. A state the
# visible gate reaches with the spec's own "states" setup (a deterministic
# answer of the contract's API, fills and clicks) is GATE like DEFAULT; the
# anatomy of a component is measured part by part ("part", hook
# data-sbx-part="<element>:<part>"), against other parts ("REL"), with the
# veil's opacity ("ALPHA"), the requested font ("FONT"), the approved asset the
# element shows ("ASSET"), circles ("SHAPE") and, at the edges of each screen
# size the ficha defines ("edge_viewports"), that nothing leaves the window
# ("FIT"). REVIEW is only for what cannot be measured deterministically, and
# says why ("review_reason").
REL_PROPERTIES = ("left", "right", "top", "bottom", "center_x", "center_y", "width",
                  "center_x_right", "center_y_top", "above")
REVIEW_REASONS = ("CAPTURE_ONLY", "NEEDS_REAL_BACKEND", "TIMING_OR_ANIMATION", "PLATFORM_RENDERING")
STATE_INPUTS = ("VALID_EMAIL", "VALID_PASSWORD", "INVALID_EMAIL", "EMPTY")
STATE_STEPS = ("mock", "hold", "fill", "click", "wait", "hover", "focus", "pause")
# CHG-1079 (point 11): a state may have named variants (the profile menu open,
# the context dialog open, a drawer, a list expanded...), each with its own
# setup: a "states" row and a criterion carry "variant": <LABEL>. A label is
# not a state name, so the old meaning of a component's "variants" (other
# states, e.g. the dialog open by each kind of error) stays as it was.
VARIANT = re.compile(r"[A-Z][A-Z0-9_]{0,31}\Z")
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
EDGE_CODE = re.compile(r"EDGE_[0-9]{3,4}\Z")
FONT_NAME = re.compile(r"[A-Za-z0-9 _-]{1,64}\Z")
PART_ATTRIBUTE = "data-sbx-part"
SCALE_KEYS = ("type", "space", "radius", "shadow", "color")

CODE = re.compile(r"SBX-[A-Z0-9]+(?:-[A-Z0-9]+)*\Z")
TOKEN = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
HEX_ID = re.compile(r"[0-9a-f]{40}\Z|[0-9a-f]{64}\Z")   # a commit or a sha256: not a blob
CSS_PROPERTY = re.compile(r"[a-z-]{1,48}\Z")
ROUTE = re.compile(r"/[A-Za-z0-9/_-]{0,120}\Z")
DATE = re.compile(r"20[0-9]{2}-[01][0-9]-[0-3][0-9]\Z")
LABEL = re.compile(r"[A-Z][A-Z0-9_]{0,47}\Z")
CHG = re.compile(r"CHG-[0-9]{4,}\Z")
PROTOTYPE_REF = re.compile(r"pilot/prototypes/[a-z][a-z0-9_]{0,63}\.prototype\.tar\.age\Z")
# A computed CSS value as the browser returns it: numbers, units, rgb()/rgba(),
# keywords and commas. No quotes, no url(), no free text.
CSS_VALUE = re.compile(r"[A-Za-z0-9 .,%()#-]{1,160}\Z")
FREE_TEXT_KEYS = ("title", "description", "reason")
FREE_TEXT_MAX = 200
# Where the routine writes prose of its own (the rest are codes, tokens and
# computed CSS values, which the validator already constrains).
PROSE_KEYS = FREE_TEXT_KEYS + ("usage", "fallback")
# Keys that would carry prototype content; forbidden anywhere in the spec.
FORBIDDEN_KEYS = {"text", "label", "copy", "html", "src", "href", "url", "content", "image",
                  "data", "alt", "placeholder", "innerText", "screenshot", "svg", "font_file"}
LEAK = (re.compile(r"[a-z][a-z0-9+.-]*://", re.I), re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
        re.compile(r"data:", re.I), re.compile(r"[A-Za-z0-9+/=]{40,}"), re.compile(r"<[a-z!/]", re.I))
MIN_LEAK_LENGTH = 12

# CHG-1082: a spec built from the ficha's values for a Figma snapshot (ficha_spec.py).
FIGMA_BUNDLE = "SBX_FIGMA_SNAPSHOT_V1"
FICHA_TOKENS = "FICHA_TOKENS"
TOP_KEYS = {"schema_version", "screen", "fixture", "route", "spec_version", "prototype", "derived",
            "viewports", "themes", "hooks", "scale", "composition", "components", "assets",
            "excluded_elements", "requirements", "criteria", "mockups", "states", "edge_viewports",
            "precondition"}
# CHG-1062: "mockups" references the ficha's prototype captures
# (analysis/fixtures/<fixture>/mockups/index.json) by the index's sha256.
OPTIONAL_TOP = {"excluded_elements", "mockups", "states", "edge_viewports", "precondition"}


class SpecInvalid(ValueError):
    pass


# --- helpers -------------------------------------------------------------------

def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sha256_of(obj) -> str:
    return hashlib.sha256(canonical(obj)).hexdigest()


def _num(value, low, high) -> bool:
    return type(value) in (int, float) and low <= value <= high


def _int(value, low, high) -> bool:
    return type(value) is int and low <= value <= high


def _keys(obj, required: set, optional: set = frozenset()) -> bool:
    return isinstance(obj, dict) and required <= set(obj) <= required | set(optional)


def hook_selector(spec: dict, element: str, part: str | None = None) -> str:
    """The selector the real page must expose for an element of the spec
    (CHG-1077: or for one part of its anatomy, data-sbx-part="<element>:<part>")."""
    if part is not None:
        return f'[{spec["hooks"]["part_attribute"]}="{element}:{part}"]'
    return f'[{spec["hooks"]["attribute"]}="{element}"]'


def selector_element(spec: dict, selector) -> str | None:
    """The element a suite case's selector measures: its own hook or one part
    of its anatomy ("<element>:<part>"); None for any other selector. The lot
    split (CHG-1047) groups cases by it, so a part travels with its element."""
    if not isinstance(selector, str):
        return None
    hooks = spec.get("hooks") or {}
    for attribute in (hooks.get("attribute"), hooks.get("part_attribute")):
        prefix = f'[{attribute}="'
        if attribute and selector.startswith(prefix) and selector.endswith('"]'):
            element, sep, part = selector[len(prefix):-2].partition(":")
            if attribute == hooks.get("part_attribute") and not (sep and LABEL.fullmatch(part)):
                return None
            if attribute == hooks.get("attribute") and sep:
                return None
            return element if CODE.fullmatch(element) else None
    return None


def target_selector(spec: dict, target: str) -> str:
    """A state step's target: "<element>" or "<element>:<part>"."""
    element, _, part = target.partition(":")
    return hook_selector(spec, element, part or None)


# --- validation ----------------------------------------------------------------

def validate(spec) -> list[str]:
    """Structural errors of a spec, sorted; empty if valid."""
    err: list[str] = []
    add = err.append
    if not isinstance(spec, dict):
        return ["SPEC_NOT_OBJECT"]
    missing = (TOP_KEYS - OPTIONAL_TOP) - set(spec)
    extra = set(spec) - TOP_KEYS
    if missing:
        add("SPEC_KEYS_MISSING:" + ",".join(sorted(missing)))
    if extra:
        add("SPEC_KEYS_UNKNOWN:" + ",".join(sorted(extra)))
    if missing:
        return sorted(set(err))
    if spec["schema_version"] != SCHEMA:
        add("SPEC_SCHEMA_VERSION")
    if not isinstance(spec["screen"], str) or not CODE.fullmatch(spec["screen"]):
        add("SPEC_SCREEN")
    if not isinstance(spec["fixture"], str) or not FIXTURE.fullmatch(spec["fixture"]):
        add("SPEC_FIXTURE")
    if not isinstance(spec["route"], str) or not ROUTE.fullmatch(spec["route"]):
        add("SPEC_ROUTE")
    if not _int(spec["spec_version"], 1, 10000):
        add("SPEC_VERSION")
    proto = spec["prototype"]
    if (not _keys(proto, {"ref", "content_sha256"}) or not isinstance(proto.get("ref"), str)
            or not PROTOTYPE_REF.fullmatch(proto["ref"])
            or not isinstance(proto.get("content_sha256"), str) or not SHA256.fullmatch(proto["content_sha256"])):
        add("SPEC_PROTOTYPE")
    derived = spec["derived"]
    if (not _keys(derived, {"routine", "date"}, {"browser", "ux_request", "revision", "source"})
            or derived.get("source", FICHA_TOKENS) != FICHA_TOKENS
            or ("revision" in derived and not CHG.fullmatch(str(derived["revision"])))
            or derived.get("routine") != "SBX_UX_ROUTINE_V1"
            or not isinstance(derived.get("date"), str) or not DATE.fullmatch(derived["date"])
            or not all(isinstance(derived.get(k), str) and 0 < len(derived[k]) <= 80
                       for k in ("browser", "ux_request") if k in derived)):
        add("SPEC_DERIVED")
    viewports = spec["viewports"]
    codes = []
    if not isinstance(viewports, list) or not viewports:
        add("SPEC_VIEWPORTS")
    else:
        for vp in viewports:
            if (not _keys(vp, {"code", "width", "height"}) or vp["code"] not in VIEWPORT_CODES
                    or not _int(vp["width"], 200, 4000) or not _int(vp["height"], 200, 4000)):
                add("SPEC_VIEWPORTS")
                continue
            codes.append(vp["code"])
        if len(codes) != len(set(codes)):
            add("SPEC_VIEWPORTS_DUPLICATE")
    themes = spec["themes"]
    if (not isinstance(themes, list) or not themes or len(set(themes)) != len(themes)
            or any(t not in THEMES for t in themes)):
        add("SPEC_THEMES")
        themes = []
    hooks = spec["hooks"]
    if (not _keys(hooks, {"attribute"}, {"part_attribute"}) or hooks.get("attribute") != "data-sbx-el"
            or hooks.get("part_attribute", PART_ATTRIBUTE) != PART_ATTRIBUTE):
        add("SPEC_HOOKS")
    edges = _validate_edges(spec.get("edge_viewports", []), codes, add)
    if "precondition" in spec:
        _validate_precondition(spec["precondition"], add)
    states = _validate_states(spec.get("states", []), add)
    _validate_scale(spec["scale"], themes, add)
    _validate_composition(spec["composition"], codes, themes, add)
    _validate_components(spec["components"], add)
    _validate_assets(spec["assets"], add)
    if "mockups" in spec:
        ref = spec["mockups"]
        if (not _keys(ref, {"index", "sha256"}) or not SHA256.fullmatch(str(ref.get("sha256")))
                or ref.get("index") != f"analysis/fixtures/{spec['fixture']}/mockups/index.json"):
            add("SPEC_MOCKUPS")
    _validate_region_assets(spec["composition"], spec["assets"], add)
    for row in spec.get("excluded_elements", []) if isinstance(spec.get("excluded_elements", []), list) else [None]:
        if not _keys(row, {"element", "reason"}) or not CODE.fullmatch(str(row.get("element"))) \
                or not isinstance(row.get("reason"), str) or not row["reason"].strip():
            add("SPEC_EXCLUDED_ELEMENTS")
    req_codes = _validate_requirements(spec["requirements"], spec.get("screen"), add)
    anatomy = {c["element"]: set(c["anatomy"]) for c in spec["components"]
               if isinstance(c, dict) and isinstance(c.get("anatomy"), list) and "element" in c} \
        if isinstance(spec["components"], list) else {}
    assets = {a.get("code"): a for a in spec["assets"] if isinstance(a, dict)} \
        if isinstance(spec["assets"], list) else {}
    _validate_criteria(spec["criteria"], spec.get("screen"), codes, themes, req_codes, add,
                       edges=edges, states=states, anatomy=anatomy, assets=assets,
                       parts="part_attribute" in (hooks if isinstance(hooks, dict) else {}))
    err.extend(public_safety(spec))
    return sorted(set(err))


def _validate_scale(scale, themes, add) -> None:
    if not _keys(scale, set(SCALE_KEYS)):
        add("SPEC_SCALE")
        return
    for row in scale["type"] if isinstance(scale["type"], list) else [None]:
        if (not _keys(row, {"token", "size_px", "line_height_px", "weight"}, {"family"})
                or not TOKEN.fullmatch(str(row.get("token"))) or not _num(row.get("size_px"), 6, 200)
                or not _num(row.get("line_height_px"), 6, 300) or not _int(row.get("weight"), 100, 900)
                or ("family" in row and not (isinstance(row["family"], str)
                                             and CSS_VALUE.fullmatch(row["family"])))):
            add("SPEC_SCALE_TYPE")
    for key in ("space", "radius"):
        for row in scale[key] if isinstance(scale[key], list) else [None]:
            if not _keys(row, {"token", "px"}) or not TOKEN.fullmatch(str(row.get("token"))) \
                    or not _num(row.get("px"), 0, 2000):
                add("SPEC_SCALE_" + key.upper())
    for row in scale["shadow"] if isinstance(scale["shadow"], list) else [None]:
        if not _keys(row, {"token", "value"}) or not TOKEN.fullmatch(str(row.get("token"))) \
                or not isinstance(row.get("value"), str) or not CSS_VALUE.fullmatch(row["value"]):
            add("SPEC_SCALE_SHADOW")
    color = scale["color"]
    if not isinstance(color, dict) or set(color) - set(THEMES):
        add("SPEC_SCALE_COLOR")
        return
    for theme, rows in color.items():
        for row in rows if isinstance(rows, list) else [None]:
            if not _keys(row, {"token", "value"}, {"role"}) or not TOKEN.fullmatch(str(row.get("token"))) \
                    or not isinstance(row.get("value"), str) or not CSS_VALUE.fullmatch(row["value"]) \
                    or ("role" in row and not LABEL.fullmatch(str(row["role"]))):
                add("SPEC_SCALE_COLOR")
    for kind in ("type", "space", "radius", "shadow"):
        tokens = [r.get("token") for r in scale[kind] if isinstance(r, dict)] if isinstance(scale[kind], list) else []
        if len(tokens) != len(set(tokens)):
            add("SPEC_SCALE_TOKEN_DUPLICATE")


def _validate_composition(comp, codes, themes, add) -> None:
    if not isinstance(comp, list):
        add("SPEC_COMPOSITION")
        return
    seen = set()
    for layout in comp:
        if (not _keys(layout, {"viewport", "theme", "layout", "regions"}, {"description"})
                or layout["viewport"] not in codes or layout["theme"] not in themes
                or not LABEL.fullmatch(str(layout["layout"])) or not isinstance(layout["regions"], list)
                or not layout["regions"]):
            add("SPEC_COMPOSITION")
            continue
        key = (layout["viewport"], layout["theme"])
        if key in seen:
            add("SPEC_COMPOSITION_DUPLICATE")
        seen.add(key)
        names = []
        for region in layout["regions"]:
            if not _region_ok(region):
                add("SPEC_COMPOSITION_REGION")
                continue
            names.append(region["region"])
        if len(names) != len(set(names)):
            add("SPEC_COMPOSITION_REGION_DUPLICATE")


def _region_ok(region) -> bool:
    if not _keys(region, {"region", "elements"},
                 {"order", "placement", "box", "padding_px", "gap_px", "radius_px", "background",
                  "shadow", "overlay", "description", "align", "assets"}):
        return False
    if not LABEL.fullmatch(str(region["region"])):
        return False
    if not isinstance(region["elements"], list) or not all(isinstance(e, str) and CODE.fullmatch(e)
                                                           for e in region["elements"]):
        return False
    if "order" in region and not _int(region["order"], 1, 100):
        return False
    for key in ("placement", "align"):
        if key in region and not LABEL.fullmatch(str(region[key])):
            return False
    if "box" in region:
        box = region["box"]
        if not isinstance(box, dict) or not box or set(box) - {"width", "height", "x", "y", "max_width",
                                                              "min_height"} \
                or not all(_num(v, 0, 10000) for v in box.values()):
            return False
    for key in ("padding_px", "gap_px", "radius_px"):
        if key in region and not _num(region[key], 0, 2000):
            return False
    for key in ("background", "shadow", "overlay"):
        if key in region and not (isinstance(region[key], str) and (TOKEN.fullmatch(region[key])
                                                                    or CODE.fullmatch(region[key]))):
            return False
    return True


ASSET_USES = ("IMAGE", "MASK", "BACKGROUND")


def _validate_region_assets(comp, assets, add) -> None:
    """CHG-1054: how a region uses an asset, with the margin, size and
    position the prototype's file had (``placement``: its canvas and the box
    of its non-transparent content, in canvas pixels; ``asset_match``). A
    reused repository asset that the prototype drew inside a larger
    transparent canvas keeps that geometry here instead of a new file."""
    if not isinstance(comp, list):
        return
    known = {a.get("code") for a in assets if isinstance(a, dict)} if isinstance(assets, list) else set()
    for layout in comp:
        for region in (layout.get("regions") or []) if isinstance(layout, dict) else []:
            rows = region.get("assets") if isinstance(region, dict) else None
            if rows is None:
                continue
            if not isinstance(rows, list) or not rows:
                add("SPEC_COMPOSITION_ASSETS")
                continue
            for row in rows:
                if (not _keys(row, {"asset", "use"}, {"element", "canvas", "content_box"})
                        or row["use"] not in ASSET_USES or not CODE.fullmatch(str(row["asset"]))
                        or ("element" in row and not CODE.fullmatch(str(row["element"])))
                        or (("canvas" in row) != ("content_box" in row))):
                    add("SPEC_COMPOSITION_ASSETS")
                    continue
                if row["asset"] not in known:
                    add("SPEC_COMPOSITION_ASSET_UNKNOWN:" + str(row["asset"]))
                if "canvas" in row:
                    canvas, box = row["canvas"], row["content_box"]
                    if (not _keys(canvas, {"width", "height"}) or not _keys(box, {"x", "y", "width", "height"})
                            or not all(_int(v, 0, 20000) for v in list(canvas.values()) + list(box.values()))
                            or box["width"] < 1 or box["height"] < 1
                            or box["x"] + box["width"] > canvas["width"]
                            or box["y"] + box["height"] > canvas["height"]):
                        add("SPEC_COMPOSITION_ASSETS")


def _validate_components(components, add) -> None:
    if not isinstance(components, list):
        add("SPEC_COMPONENTS")
        return
    seen = set()
    for comp in components:
        if (not _keys(comp, {"element", "anatomy", "states"}, {"description"})
                or not CODE.fullmatch(str(comp["element"])) or not isinstance(comp["anatomy"], list)
                or not comp["anatomy"] or not all(isinstance(a, str) and LABEL.fullmatch(a) for a in comp["anatomy"])
                or not isinstance(comp["states"], list) or not comp["states"]):
            add("SPEC_COMPONENTS")
            continue
        if comp["element"] in seen:
            add("SPEC_COMPONENTS_DUPLICATE")
        seen.add(comp["element"])
        names = []
        for state in comp["states"]:
            if (not _keys(state, {"state"}, {"description", "styles", "review_reason", "variants"})
                    or state["state"] not in STATES
                    or ("review_reason" in state and state["review_reason"] not in REVIEW_REASONS)
                    or ("variants" in state and not (isinstance(state["variants"], list) and state["variants"]
                                                     and len(set(state["variants"])) == len(state["variants"])
                                                     and all(isinstance(v, str) and v != "DEFAULT"
                                                             and (v in STATES or bool(VARIANT.fullmatch(v)))
                                                             for v in state["variants"])))
                    or ("styles" in state and not (isinstance(state["styles"], dict) and all(
                        CSS_PROPERTY.fullmatch(str(k)) and isinstance(v, str) and CSS_VALUE.fullmatch(v)
                        for k, v in state["styles"].items())))):
                add("SPEC_COMPONENT_STATE")
                continue
            names.append(state["state"])
        if len(names) != len(set(names)):
            add("SPEC_COMPONENT_STATE_DUPLICATE")


def _validate_assets(assets, add) -> None:
    """CHG-1053 (owner decision 17/12/2026): every asset has its file. The
    routine reuses the one already in the repository (``origin`` REPO, with the
    CHG that approved it) or extracts it from the encrypted prototype and adds
    it to its PR (``origin`` PROTOTYPE, ``PENDING_OWNER``: the owner approves
    it by labelling the PR). An asset without a file is refused."""
    if not isinstance(assets, list):
        add("SPEC_ASSETS")
        return
    seen = set()
    for asset in assets:
        if (not _keys(asset, {"code", "kind", "approval", "usage", "sha256", "path", "origin"},
                      {"approval_ref", "fallback", "source"})
                or not CODE.fullmatch(str(asset["code"])) or asset["kind"] not in ASSET_KINDS
                or asset["approval"] not in APPROVALS or not isinstance(asset["usage"], str)
                or not asset["usage"].strip()):
            if isinstance(asset, dict) and CODE.fullmatch(str(asset.get("code"))) \
                    and ("path" not in asset or "sha256" not in asset):
                add("SPEC_ASSET_WITHOUT_FILE:" + asset["code"])
            else:
                add("SPEC_ASSETS")
            continue
        if asset["code"] in seen:
            add("SPEC_ASSETS_DUPLICATE")
        seen.add(asset["code"])
        if not SHA256.fullmatch(str(asset["sha256"])) or not _asset_file_path(str(asset["path"])):
            add("SPEC_ASSET_WITHOUT_FILE:" + asset["code"])
        if asset["origin"] not in ASSET_ORIGINS:
            add("SPEC_ASSET_ORIGIN:" + asset["code"])
        # CHG-1062 (owner 17/12/2026): a font comes only from its official
        # distribution, never from the prototype; "source" names it.
        if (asset["kind"] == "FONT") != (asset["origin"] == "OFFICIAL") \
                or ("source" in asset) != (asset["origin"] == "OFFICIAL"):
            add("SPEC_ASSET_FONT_NOT_OFFICIAL:" + asset["code"])
        elif asset["origin"] == "OFFICIAL":
            from pilot.ux import official_fonts
            for problem in official_fonts.asset_problems(asset):
                add(problem)
        if asset["approval"] == "APPROVED":
            if not CHG.fullmatch(str(asset.get("approval_ref"))):
                add("SPEC_ASSET_APPROVED_WITHOUT_REF:" + asset["code"])
        elif asset["origin"] != "PROTOTYPE" or "approval_ref" in asset:
            # Only a file the routine extracts in this PR waits for the owner.
            add("SPEC_ASSET_PENDING_NOT_EXTRACTED:" + asset["code"])
        if "fallback" in asset and not (isinstance(asset["fallback"], str) and asset["fallback"].strip()):
            add("SPEC_ASSETS")


def _asset_file_path(path: str) -> bool:
    """A public asset file of an allowed type (no SVG: it can carry text or code)."""
    return _public_asset_path(path) and path.lower().endswith(ASSET_EXTENSIONS)


def asset_problems(root: Path, spec: dict) -> list[str]:
    """CHG-1053: every asset file the spec declares is in the tree, a regular
    file within the size cap, with the declared sha256 (CI, check_fichas)."""
    problems = []
    for asset in spec.get("assets") or []:
        rel = str(asset.get("path"))
        path = Path(root) / rel
        if not _asset_file_path(rel) or path.is_symlink() or not path.is_file():
            problems.append("VISUAL_ASSET_FILE_MISSING:" + str(asset.get("code")))
            continue
        raw = path.read_bytes()
        if len(raw) > ASSET_MAX_BYTES:
            problems.append("VISUAL_ASSET_FILE_TOO_LARGE:" + str(asset.get("code")))
        elif hashlib.sha256(raw).hexdigest() != asset.get("sha256"):
            problems.append("VISUAL_ASSET_FILE_SHA256:" + str(asset.get("code")))
    return problems


EXCEPTION_HEAD = re.compile(r"Excepción conocida \(decisión del owner, [0-9/]+, (?:[A-Z0-9]+, )?(CHG-[0-9]{4})")
ASSET_CODE_IN_TEXT = re.compile(r"SBX-[A-Z0-9-]*ASSET-[A-Z0-9-]*[A-Z0-9]")


def owner_exceptions(root: Path) -> dict[str, set[str]]:
    """CHG-1077: the owner's rule 3 exceptions in CLAUDE.md: the CHG that
    each one cites first (its decision) and the asset codes it names."""
    try:
        text = (Path(root) / "CLAUDE.md").read_text("utf-8")
    except OSError:
        return {}
    found: dict[str, set[str]] = {}
    pieces = text.split("Excepción conocida")
    for piece in pieces[1:]:
        head = EXCEPTION_HEAD.match("Excepción conocida" + piece)
        if head:
            found.setdefault(head.group(1), set()).update(ASSET_CODE_IN_TEXT.findall(piece))
    return found


def approval_problems(root: Path, spec: dict) -> list[str]:
    """CHG-1077 (owner decision 21/12/2026, point 2): an asset is APPROVED
    exactly when an owner exception of CLAUDE.md allows it, and its
    approval_ref is that exception's CHG. An exception that names the asset's
    code makes it APPROVED with that CHG (a PENDING_OWNER left behind is
    stale); an APPROVED asset cites an exception that exists. Who changes the
    state: the owner's exception PR (its CI fails until the spec says
    APPROVED) or the UX routine, which reads these exceptions (RUTINA_UX 2.4).
    The file itself (same sha256) is asset_problems'."""
    if not (Path(root) / "CLAUDE.md").is_file():
        return []   # a synthetic root (tests) has no rules to check against
    exceptions = owner_exceptions(root)
    named = {code: chg for chg, codes in exceptions.items() for code in codes}
    problems = []
    for asset in spec.get("assets") or []:
        code, ref = str(asset.get("code")), asset.get("approval_ref")
        if code in named and (asset.get("approval") != "APPROVED" or ref != named[code]):
            problems.append(f"VISUAL_ASSET_APPROVAL_STALE:{code}:{named[code]}")
        elif asset.get("approval") == "APPROVED" and ref not in exceptions:
            problems.append(f"VISUAL_ASSET_APPROVAL_UNKNOWN:{code}:{ref}")
    return problems


def _public_asset_path(path: str) -> bool:
    """An approved asset lives in the public folder of the FRONTEND component
    of the project (pilot/config), e.g. <root>/public/brand/..."""
    from pilot.config import project_config
    root = project_config.area_component("FRONTEND", "npm")["root"].rstrip("/")
    return bool(re.fullmatch(re.escape(root) + r"/public/[A-Za-z0-9/_.-]{1,160}", path)) and ".." not in path


def _validate_requirements(rows, screen, add) -> set:
    codes = set()
    if not isinstance(rows, list) or not rows:
        add("SPEC_REQUIREMENTS")
        return codes
    for row in rows:
        if not _keys(row, {"code", "title"}) or not CODE.fullmatch(str(row["code"])) \
                or not isinstance(row["title"], str) or not row["title"].strip() \
                or not str(row["code"]).startswith(f"{screen}-VR-"):
            add("SPEC_REQUIREMENTS")
            continue
        if row["code"] in codes:
            add("SPEC_REQUIREMENTS_DUPLICATE")
        codes.add(row["code"])
    return codes


def _validate_edges(rows, codes, add) -> dict:
    """CHG-1077: the borders of each screen size of the ficha (e.g. 767/768 and
    1023/1024), where only FIT criteria are measured."""
    out = {}
    if not isinstance(rows, list):
        add("SPEC_EDGE_VIEWPORTS")
        return out
    for row in rows:
        if (not _keys(row, {"code", "width", "height", "layout"}, {"description"})
                or not EDGE_CODE.fullmatch(str(row["code"])) or row["layout"] not in codes
                or not _int(row["width"], 200, 4000) or not _int(row["height"], 200, 4000)
                or row["code"] in out or row["code"] != f"EDGE_{row['width']}"):
            add("SPEC_EDGE_VIEWPORTS")
            continue
        out[row["code"]] = row
    return out


def _step_target_ok(value) -> bool:
    element, sep, part = str(value).partition(":")
    return bool(CODE.fullmatch(element)) and (not sep or bool(LABEL.fullmatch(part)))


def _validate_states(rows, add) -> set:
    """CHG-1077: how the visible gate reaches each state of the integrated page,
    data only: the contract's answers (mock/hold), symbolic inputs (no data of
    people), clicks and waits on hooks."""
    out = set()
    if not isinstance(rows, list):
        add("SPEC_STATES")
        return out
    for row in rows:
        variant = row.get("variant") if isinstance(row, dict) else None
        # a state without variants is keyed by its name, as before
        key = (row.get("state") if variant is None else (row.get("state"), variant)) \
            if isinstance(row, dict) else None
        if (not _keys(row, {"state", "setup"}, {"description", "variant"}) or row["state"] not in STATES
                or row["state"] == "DEFAULT" or key in out
                or ("variant" in row and (not isinstance(variant, str) or not VARIANT.fullmatch(variant)
                                          or variant in STATES))
                or not isinstance(row["setup"], list) or not 0 < len(row["setup"]) <= 12):
            add("SPEC_STATES")
            continue
        ok = True
        for step in row["setup"]:
            if not isinstance(step, dict) or len(step) != 1 or next(iter(step)) not in STATE_STEPS:
                ok = False
                break
            kind, value = next(iter(step.items()))
            if kind in ("mock", "hold"):
                need = {"method", "path", "status"} if kind == "mock" else {"method", "path"}
                extra = {"outcome", "error_code", "trace_code"} if kind == "mock" else set()
                ok = (_keys(value, need, extra) and value["method"] in HTTP_METHODS
                      and bool(ROUTE.fullmatch(str(value["path"])))
                      and (kind == "hold" or _int(value["status"], 100, 599))
                      and ("outcome" not in value or bool(LABEL.fullmatch(str(value["outcome"]))))
                      and ("error_code" not in value or bool(CODE.fullmatch(str(value["error_code"]))))
                      and ("trace_code" not in value or bool(CODE.fullmatch(str(value["trace_code"])))))
            elif kind == "fill":
                ok = (_keys(value, {"target", "input"}) and _step_target_ok(value["target"])
                      and value["input"] in STATE_INPUTS)
            elif kind == "pause":
                ok = _int(value, 1, 2000)
            else:
                ok = _step_target_ok(value)
            if not ok:
                break
        if not ok:
            add("SPEC_STATE_SETUP:" + str(row["state"]) + (":" + variant if variant else ""))
            continue
        out.add(key)
    return out


# --- CHG-1079: what must exist before the screen loads -------------------------
# A screen that needs a session to show itself (the ficha says where it goes
# without one: a rule config with "on_missing_token") is measured with a
# precondition: fictitious storage entries and the local API answers the
# screen asks for, written once for the whole suite. Data only, derived from
# the ficha (precondition_problems checks it against the ficha's own text):
# the storage key, the operations and the shape of each answer come from its
# rules; the values from its test data (or from a ficha its rules name);
# the stored token is a fictitious marker (ux_stage_v1.json prefix).
STORAGE_AREAS = ("SESSION", "LOCAL")
STORAGE_KEY = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")
# The fictitious marker of a stored value: its prefix is data of the stage
# (ux_stage_v1.json), so no fixture code is written in route code (T2 guard).
TEST_TOKEN = re.compile(re.escape(json.loads((Path(__file__).with_name("ux_stage_v1.json"))
                                             .read_text("utf-8"))["precondition_test_value_prefix"])
                        + r"[A-Z0-9-]{1,48}\Z")
ISO_INSTANT = re.compile(r"20[0-9]{2}-[01][0-9]-[0-3][0-9](?:T[0-2][0-9]:[0-5][0-9]:[0-5][0-9]Z)?\Z")
PRECONDITION_MAX_BYTES = 16384
SESSION_MARKER = "on_missing_token"


def _validate_precondition(pre, add) -> None:
    if not _keys(pre, {"rules"}, {"storage", "responses", "guard"}) or not (pre.get("storage") or pre.get("responses")):
        add("SPEC_PRECONDITION")
        return
    if "guard" in pre and (not _keys(pre["guard"], {"redirects_to"})
                           or not ROUTE.fullmatch(str(pre["guard"].get("redirects_to")))):
        add("SPEC_PRECONDITION_GUARD")
    rules, storage, responses = pre["rules"], pre.get("storage", []), pre.get("responses", [])
    if (not isinstance(rules, list) or not rules or not all(isinstance(r, str) and CODE.fullmatch(r) for r in rules)
            or not isinstance(storage, list) or not isinstance(responses, list)
            or len(storage) > 8 or len(responses) > 12):
        add("SPEC_PRECONDITION")
        return
    seen = set()
    for item in storage:
        if (not _keys(item, {"area", "key", "value"}) or item["area"] not in STORAGE_AREAS
                or not STORAGE_KEY.fullmatch(str(item["key"])) or not TEST_TOKEN.fullmatch(str(item["value"]))
                or (item["area"], item["key"]) in seen):
            add("SPEC_PRECONDITION_STORAGE")
            continue
        seen.add((item["area"], item["key"]))
    for item in responses:
        if (not _keys(item, {"method", "path", "status"}, {"json"}) or item["method"] not in HTTP_METHODS
                or not ROUTE.fullmatch(str(item["path"])) or not _int(item["status"], 100, 599)
                or ("json" in item and not isinstance(item["json"], dict))
                or (item["method"], item["path"]) in seen):
            add("SPEC_PRECONDITION_RESPONSE")
            continue
        seen.add((item["method"], item["path"]))
    if len(json.dumps(pre, ensure_ascii=False)) > PRECONDITION_MAX_BYTES:
        add("SPEC_PRECONDITION_TOO_LARGE")


def suite_precondition(spec: dict) -> dict | None:
    """The precondition as the visible gate reads it (once per suite file)."""
    pre = spec.get("precondition")
    if not pre:
        return None
    out = {}
    if pre.get("storage"):
        out["storage"] = [dict(i) for i in pre["storage"]]
    if pre.get("responses"):
        out["responses"] = [dict(i) for i in pre["responses"]]
    if pre.get("guard"):
        out["guard"] = dict(pre["guard"])
    return out


def _ficha_texts(folder: Path) -> list:
    out = []
    for name in ("screen_contract.json", "effective_rules.json", "direct_rules.json"):
        file = folder / name
        if file.is_file() and not file.is_symlink():
            out.append(json.loads(file.read_text("utf-8")))
    return out


def _walk(obj):
    """(keys, string values) of a JSON document."""
    keys, values = set(), set()
    stack = [obj]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            keys |= set(item)
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, str):
            values.add(item)
    return keys, values


def _session_targets(config, out: set) -> None:
    stack = [config]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if isinstance(item.get(SESSION_MARKER), str):
                out.add(item[SESSION_MARKER])
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def requires_session(folder: Path) -> dict[str, set]:
    """CHG-1079: {rule code: where the screen goes without a session} for the
    rules of a ficha whose config says so (on_missing_token): the screen needs
    a session to show itself."""
    found: dict[str, set] = {}
    for doc in _ficha_texts(Path(folder)):
        for rule in doc.get("rules") or [] if isinstance(doc, dict) else []:
            if not isinstance(rule, dict):
                continue
            targets: set = set()
            _session_targets(rule.get("config"), targets)
            if targets:
                found.setdefault(str(rule.get("code")), set()).update(targets)
    return found


def precondition_problems(root: Path, spec: dict) -> list[str]:
    """CHG-1079: a spec of a screen that needs a session declares its
    precondition, and everything in it comes from the ficha: the rules it cites
    are the ficha's; the storage key, each operation (METHOD /path) and each key
    of an answer appear in the ficha (or in a ficha its rules name, e.g. the
    login that issues the session); each string value is a value the ficha
    declares (its test data), one option of an enumeration it declares, or a
    date; never anything else (nothing invented, nothing real)."""
    folder = Path(root) / "analysis/fixtures" / spec["fixture"]
    needed = requires_session(folder)
    pre = spec.get("precondition")
    if not pre:
        return ["VISUAL_SPEC_PRECONDITION_MISSING:" + sorted(needed)[0]] if needed else []
    docs = _ficha_texts(folder)
    own = " ".join(json.dumps(d, ensure_ascii=False) for d in docs)
    for other in sorted((Path(root) / "analysis/fixtures").iterdir()):
        if other.name == spec["fixture"] or not other.is_dir():
            continue
        try:
            code = json.loads((other / "screen_contract.json").read_text("utf-8"))["contract"]["metadata"]["screen_code"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(code, str) and CODE.fullmatch(code) and f'"{code}' in own:
            docs += _ficha_texts(other)
    keys, values = set(), set()
    for doc in docs:
        k, v = _walk(doc)
        keys |= k
        values |= v
    options = {part.strip() for v in values for part in v.split("|")}
    text = "\n".join(values)
    problems = []
    rule_codes = {r.get("code") for d in docs if isinstance(d, dict) for r in d.get("rules") or []
                  if isinstance(r, dict)}
    for code in pre["rules"]:
        if code not in rule_codes:
            problems.append("VISUAL_SPEC_PRECONDITION_RULE_UNKNOWN:" + code)
    for code in sorted(needed):
        if code not in pre["rules"]:
            problems.append("VISUAL_SPEC_PRECONDITION_RULE_MISSING:" + code)
    # The rule stays mandatory: the suite checks once that without a session
    # the screen goes where the ficha says.
    targets = {t for code in needed for t in needed[code]}
    guard = (pre.get("guard") or {}).get("redirects_to")
    if targets and guard not in targets:
        problems.append("VISUAL_SPEC_PRECONDITION_GUARD_MISSING:" + ",".join(sorted(targets)))
    elif guard and not targets:
        problems.append("VISUAL_SPEC_PRECONDITION_GUARD_UNDECLARED")
    for item in pre.get("storage", []):
        if item["key"] not in text:
            problems.append("VISUAL_SPEC_PRECONDITION_STORAGE_UNDECLARED:" + item["key"])
    for item in pre.get("responses", []):
        operation = f"{item['method']} {item['path']}"
        if operation not in text and not any(
                isinstance(d, dict) and _declares_operation(d, item["method"], item["path"]) for d in docs):
            problems.append("VISUAL_SPEC_PRECONDITION_OPERATION_UNDECLARED:" + operation)
        k, v = _walk(item.get("json", {}))
        for key in sorted(k - keys):
            problems.append(f"VISUAL_SPEC_PRECONDITION_FIELD_UNDECLARED:{operation}:{key}")
        for value in sorted(v):
            if value not in values and value not in options and not ISO_INSTANT.fullmatch(value):
                problems.append(f"VISUAL_SPEC_PRECONDITION_VALUE_UNDECLARED:{operation}")
                break
    return sorted(set(problems))


def _declares_operation(doc, method: str, path: str) -> bool:
    stack = [doc]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if item.get("method") == method and item.get("route") == path:
                return True
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def _validate_kind(row, cid, add, assets) -> None:
    kind, prop, expected = row["kind"], row["property"], row["expected"]
    if kind == "BOX":
        if prop not in BOX_PROPERTIES or not _num(expected, -10000, 10000) \
                or not _num(row.get("tolerance_px"), 0, 50):
            add("SPEC_CRITERION_BOX:" + cid)
    elif kind == "CSS":
        if not CSS_PROPERTY.fullmatch(str(prop)) or not isinstance(expected, str) \
                or not CSS_VALUE.fullmatch(expected) or "tolerance_px" in row:
            # CSS is compared exactly, as the visible gate does.
            add("SPEC_CRITERION_CSS:" + cid)
    elif kind == "FONT":
        if prop != "font-family" or not isinstance(expected, str) or not FONT_NAME.fullmatch(expected) \
                or "tolerance_px" in row:
            add("SPEC_CRITERION_FONT:" + cid)
    elif kind == "ASSET":
        asset = assets.get(expected) if isinstance(expected, str) else None
        if prop != "background-image" or asset is None or asset.get("kind") != "IMAGE" \
                or "tolerance_px" in row:
            add("SPEC_CRITERION_ASSET:" + cid)
    elif kind == "ALPHA":
        if prop != "background" or not _keys(expected, {"min", "max"}) \
                or not _num(expected.get("min"), 0, 1) or not _num(expected.get("max"), 0, 1) \
                or expected["min"] > expected["max"] or "tolerance_px" in row:
            add("SPEC_CRITERION_ALPHA:" + cid)
    elif kind == "REL":
        anchor = row.get("anchor")
        if (prop not in REL_PROPERTIES or not _keys(anchor, {"element"}, {"part"})
                or not CODE.fullmatch(str(anchor.get("element")))
                or ("part" in anchor and not LABEL.fullmatch(str(anchor["part"])))
                or not _num(row.get("tolerance_px"), 0, 50)
                or (prop == "above" and expected is not True)
                or (prop != "above" and not _num(expected, -10000, 10000))):
            add("SPEC_CRITERION_REL:" + cid)
    elif kind == "SHAPE":
        if prop != "round" or expected is not True or "tolerance_px" in row:
            add("SPEC_CRITERION_SHAPE:" + cid)
    elif kind == "FIT":
        if prop != "inside_viewport" or expected is not True or "tolerance_px" in row:
            add("SPEC_CRITERION_FIT:" + cid)
    if kind != "REL" and "anchor" in row:
        add("SPEC_CRITERION_ANCHOR:" + cid)


def _validate_criteria(rows, screen, codes, themes, req_codes, add, *, edges=None, states=None,
                       anatomy=None, assets=None, parts=False) -> None:
    edges, states, anatomy, assets = edges or {}, states or set(), anatomy or {}, assets or {}
    if not isinstance(rows, list) or not rows:
        add("SPEC_CRITERIA")
        return
    ids, used = set(), set()
    for row in rows:
        if not _keys(row, {"id", "requirement", "element", "viewport", "theme", "state", "kind",
                           "property", "expected", "check"},
                     {"tolerance_px", "description", "part", "anchor", "review_reason", "variant"}):
            add("SPEC_CRITERION")
            continue
        cid = str(row["id"])
        if not CODE.fullmatch(cid) or not cid.startswith(f"{screen}-VC-"):
            add("SPEC_CRITERION_ID")
        if cid in ids:
            add("SPEC_CRITERION_DUPLICATE:" + cid)
        ids.add(cid)
        if row["requirement"] not in req_codes:
            add("SPEC_CRITERION_REQUIREMENT:" + cid)
        used.add(row["requirement"])
        if not CODE.fullmatch(str(row["element"])) or row["viewport"] not in (*codes, *edges) \
                or row["theme"] not in themes or row["state"] not in STATES \
                or row["kind"] not in CRITERION_KINDS or row["check"] not in CHECKS:
            add("SPEC_CRITERION:" + cid)
            continue
        _validate_kind(row, cid, add, assets)
        if row["viewport"] in edges and (row["kind"] != "FIT" or row["state"] != "DEFAULT"):
            add("SPEC_CRITERION_EDGE:" + cid)
        for part in [row.get("part"), (row.get("anchor") or {}).get("part")]:
            if part is None:
                continue
            owner = row["element"] if part == row.get("part") else (row.get("anchor") or {}).get("element")
            if not parts or not LABEL.fullmatch(str(part)) or part not in anatomy.get(owner, set()):
                add("SPEC_CRITERION_PART:" + cid)
        variant = row.get("variant")
        if variant is not None and (not isinstance(variant, str) or not VARIANT.fullmatch(variant)
                                    or variant in STATES or row["state"] == "DEFAULT"):
            add("SPEC_CRITERION_VARIANT:" + cid)
        reach = row["state"] if variant is None else (row["state"], variant)
        if row["check"] == "GATE" and row["state"] != "DEFAULT" and reach not in states:
            # CHG-1077: a state is enforceable when the spec says how to reach it
            # (CHG-1079: a variant, through its own row).
            add("SPEC_CRITERION_GATE_STATE:" + cid)
        if "review_reason" in row and (row["check"] != "REVIEW" or row["review_reason"] not in REVIEW_REASONS):
            add("SPEC_CRITERION_REVIEW_REASON:" + cid)
    if req_codes - used:
        add("SPEC_REQUIREMENT_WITHOUT_CRITERIA:" + ",".join(sorted(req_codes - used)))


# --- public safety (rule 3) ----------------------------------------------------

def _strings(obj, path=""):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from (("KEY", f"{path}/{key}", key),)
            yield from _strings(value, f"{path}/{key}")
    elif isinstance(obj, list):
        for i, value in enumerate(obj):
            yield from _strings(value, f"{path}/{i}")
    elif isinstance(obj, str):
        yield ("VALUE", path, obj)


def public_safety(spec) -> list[str]:
    """What would make the spec unfit for the public repository: keys that carry
    prototype content, free text that is too long, URLs, e-mails, data URIs,
    markup or long encoded blobs."""
    err = []
    for kind, path, value in _strings(spec):
        if kind == "KEY":
            # CHG-1079: inside a precondition answer the keys are the field
            # names of the ficha's API contract (checked against the ficha by
            # precondition_problems), not prototype content; values still are.
            if value in FORBIDDEN_KEYS and not path.startswith("/precondition/responses/"):
                err.append("SPEC_UNSAFE_KEY:" + path)
            continue
        leaf = path.rsplit("/", 1)[-1]
        if leaf in PROSE_KEYS and len(value) > FREE_TEXT_MAX:
            err.append("SPEC_UNSAFE_TEXT_LENGTH:" + path)
        if any(p.search(value) for p in LEAK) and not HEX_ID.fullmatch(value):
            err.append("SPEC_UNSAFE_VALUE:" + path)
    return sorted(set(err))


def prototype_strings(texts) -> set[str]:
    """Normalized strings of a prototype (text nodes, attribute values, file
    names) long enough to be recognizable."""
    out = set()
    for text in texts:
        norm = " ".join(str(text).split()).lower()
        if len(norm) >= MIN_LEAK_LENGTH:
            out.add(norm)
    return out


def leaks(spec: dict, prototype_texts) -> list[str]:
    """Free-text values of the spec that copy a prototype string (or contain
    one). Run by the UX routine against the decrypted prototype, privately;
    only the codes of the paths are printed, never the matched text."""
    found = []
    strings = prototype_strings(prototype_texts)
    for kind, path, value in _strings(spec):
        if kind != "VALUE" or path.rsplit("/", 1)[-1] not in PROSE_KEYS:
            continue
        norm = " ".join(value.split()).lower()
        if len(norm) < MIN_LEAK_LENGTH:
            continue
        if any(s in norm or (len(norm) >= MIN_LEAK_LENGTH and norm in s) for s in strings):
            found.append("SPEC_PROTOTYPE_TEXT_COPIED:" + path)
    return sorted(set(found))


# --- completeness against the ficha --------------------------------------------

def ficha_prototype(contract_visual: dict | None) -> dict | None:
    """The prototype block of the ficha (screen_contract.json -> visual.prototype):
    {ref, content_sha256, ciphertext_sha256} or None."""
    proto = (contract_visual or {}).get("prototype")
    return proto if isinstance(proto, dict) else None


def completeness(spec: dict | None, contract: dict) -> list[str]:
    """Gaps that keep a screen with prototype from being planned (readiness).
    contract is screen_contract.json["contract"]. A screen without prototype has
    no gaps here (the stage does not apply)."""
    visual = contract.get("visual") if isinstance(contract, dict) else None
    proto = ficha_prototype(visual)
    if proto is None:
        return []
    if spec is None:
        return ["VISUAL_SPEC_MISSING"]
    errors = validate(spec)
    if errors:
        return ["VISUAL_SPEC_INVALID:" + e for e in errors]
    from_ficha = spec["derived"].get("source") == FICHA_TOKENS
    if from_ficha and proto.get("bundle") != FIGMA_BUNDLE:
        return ["VISUAL_SPEC_SOURCE_NOT_ALLOWED"]
    gaps = []
    if spec["prototype"]["content_sha256"] != proto.get("content_sha256") \
            or spec["prototype"]["ref"] != proto.get("ref"):
        gaps.append("VISUAL_SPEC_STALE:PROTOTYPE_FINGERPRINT")
    screen = ((contract.get("metadata") or {}).get("screen_code")
              if isinstance(contract.get("metadata"), dict) else None)
    if screen and spec["screen"] != screen:
        gaps.append("VISUAL_SPEC_SCREEN_MISMATCH")
    route = ((contract.get("context") or {}).get("route") if isinstance(contract.get("context"), dict) else None)
    if route and spec["route"] != route:
        gaps.append("VISUAL_SPEC_ROUTE_MISMATCH")
    vps = [v["code"] for v in spec["viewports"]]
    for vp in VIEWPORT_CODES:
        if vp not in vps:
            gaps.append("VISUAL_SPEC_VIEWPORT_MISSING:" + vp)
    for theme in THEMES:
        if theme not in spec["themes"]:
            gaps.append("VISUAL_SPEC_THEME_MISSING:" + theme)
    layouts = {(c["viewport"], c["theme"]) for c in spec["composition"]}
    measured = {(c["viewport"], c["theme"]) for c in spec["criteria"]}
    for vp in vps:
        for theme in spec["themes"]:
            if (vp, theme) not in layouts and not from_ficha:
                gaps.append(f"VISUAL_SPEC_COMPOSITION_MISSING:{vp}:{theme}")
            if (vp, theme) not in measured:
                gaps.append(f"VISUAL_SPEC_CRITERIA_MISSING:{vp}:{theme}")
    scale = spec["scale"]
    for key in ("type", "radius") if from_ficha else ("type", "space", "radius", "shadow"):
        if not scale[key]:
            gaps.append("VISUAL_SPEC_SCALE_MISSING:" + key)
    for theme in spec["themes"]:
        if not scale["color"].get(theme):
            gaps.append("VISUAL_SPEC_SCALE_MISSING:color." + theme)
    elements = [e.get("code") for e in ((contract.get("context") or {}).get("elements") or [])
                if isinstance(e, dict) and e.get("status", "VIGENTE") == "VIGENTE"]
    placed = {e for c in spec["composition"] for r in c["regions"] for e in r["elements"]}
    excluded = {r["element"] for r in spec.get("excluded_elements", [])}
    if from_ficha:
        gaps += _ficha_token_gaps(spec, contract)
    for code in elements if not from_ficha else []:
        if code not in placed and code not in excluded:
            gaps.append("VISUAL_SPEC_ELEMENT_UNCOVERED:" + code)
    known = set(elements)
    for code in sorted((placed | {c["element"] for c in spec["criteria"]}
                        | {c["element"] for c in spec["components"]}) - known):
        if known:
            gaps.append("VISUAL_SPEC_ELEMENT_UNKNOWN:" + code)
    for comp in spec["components"]:
        if "DEFAULT" not in {s["state"] for s in comp["states"]}:
            gaps.append("VISUAL_SPEC_COMPONENT_DEFAULT_MISSING:" + comp["element"])
    gaps += enforcement_gaps(spec)
    return sorted(set(gaps))


# CHG-1082: the values a ficha fixes for an element token (ficha_spec.py).
TOKEN_HEX = re.compile(r"#([0-9A-Fa-f]{6})([0-9A-Fa-f]{2})?\Z")


def css_color(value) -> str | None:
    """#RRGGBB[AA] as the browser computes it: rgb(r, g, b) or rgba(r, g, b, a)."""
    m = TOKEN_HEX.fullmatch(str(value or ""))
    if not m:
        return None
    r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
    if m.group(2) is None or m.group(2).lower() == "ff":
        return f"rgb({r}, {g}, {b})"
    alpha = round(int(m.group(2), 16) / 255, 3)
    return f"rgba({r}, {g}, {b}, {alpha:g})"


def _px(value) -> str | None:
    return f"{value:g}px" if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def ficha_token_tables(visual: dict) -> dict:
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
    tables = ficha_token_tables(contract.get("visual") or {})
    out = {}
    for element in (contract.get("context") or {}).get("elements") or []:
        if isinstance(element, dict) and element.get("status", "VIGENTE") == "VIGENTE" \
                and element_styles(element.get("component_token"), tables, "LIGHT"):
            out[element["code"]] = element["component_token"]
    return out


def _ficha_token_gaps(spec: dict, contract: dict) -> list[str]:
    """CHG-1082: a spec from the ficha's values checks every element whose token
    the ficha resolves; sizes, positions and composition are reviewed against
    the Figma image, so they are not gaps."""
    checked = {c["element"] for c in spec["criteria"]}
    return ["VISUAL_SPEC_TOKEN_UNCHECKED:" + code for code in tokened_elements(contract)
            if code not in checked]


def enforcement_gaps(spec: dict) -> list[str]:
    """CHG-1077 (owner 21/12/2026): every state a component defines has GATE
    criteria (the spec's "states" say how the gate reaches it), unless it says
    why it cannot be measured deterministically; and every REVIEW criterion
    says why it is not GATE. A spec with these gaps is not ready: the UX stage
    asks the routine to derive it again."""
    gaps = []
    gated = {(c["element"], c["state"]) for c in spec["criteria"] if c["check"] == "GATE"}
    gated_variants = {(c["element"], c["state"], c["variant"]) for c in spec["criteria"]
                      if c["check"] == "GATE" and "variant" in c}
    for comp in spec["components"]:
        for state in comp["states"]:
            if state["state"] == "DEFAULT" or "review_reason" in state:
                continue
            # A state with variants (the dialog open by each kind of error) is
            # enforced through each of them. CHG-1079: a variant label (not a
            # state name) is enforced through that variant of this state.
            for name in state.get("variants") or [state["state"]]:
                if name in STATES:
                    if (comp["element"], name) not in gated:
                        gaps.append(f"VISUAL_SPEC_STATE_WITHOUT_GATE:{comp['element']}:{name}")
                elif (comp["element"], state["state"], name) not in gated_variants:
                    gaps.append(f"VISUAL_SPEC_STATE_WITHOUT_GATE:{comp['element']}:{state['state']}.{name}")
    unexplained = [c["id"] for c in spec["criteria"] if c["check"] == "REVIEW" and "review_reason" not in c]
    if unexplained:
        gaps.append(f"VISUAL_SPEC_REVIEW_WITHOUT_REASON:{len(unexplained)}")
    return gaps


# --- requirements and fingerprints ---------------------------------------------

def spec_sha256(spec: dict) -> str:
    return sha256_of(spec)


def requirement_content(spec: dict, code: str) -> dict:
    """What a visual requirement is made of, for its content fingerprint
    (CHG-0978 style): its title and its criteria without their ids, sorted."""
    title = next(r["title"] for r in spec["requirements"] if r["code"] == code)
    criteria = sorted((({k: v for k, v in c.items() if k not in ("id", "description")})
                       for c in spec["criteria"] if c["requirement"] == code), key=canonical)
    return {"version": REQUIREMENT_CONTENT, "requirement": code, "title": title,
            "route": spec["route"], "viewports": spec["viewports"], "criteria": criteria}


def requirements(spec: dict) -> list[dict]:
    """FRONTEND requirements that the spec's criteria become (one per visual
    requirement code), with their content fingerprint. A9/atomize consume them
    in a later change; the rule ledger (CHG-0944) covers them by id."""
    out = []
    for row in spec["requirements"]:
        content = requirement_content(spec, row["code"])
        out.append({"id": "REQ-" + row["code"], "requirement_code": row["code"], "area": "FRONTEND",
                    "title": row["title"], "source": "VISUAL_SPEC",
                    "criteria": sorted(c["id"] for c in spec["criteria"] if c["requirement"] == row["code"]),
                    "content_sha256": sha256_of(content)})
    return out


def changed_requirements(old: dict | None, new: dict) -> dict:
    """Which visual requirements kept their content (reuse) and which changed
    or are new (reprogram), by fingerprint."""
    before = {r["requirement_code"]: r["content_sha256"] for r in (requirements(old) if old else [])}
    result = {"unchanged": [], "changed": [], "new": [], "removed": []}
    after = {}
    for row in requirements(new):
        after[row["requirement_code"]] = row["content_sha256"]
        prior = before.get(row["requirement_code"])
        key = "new" if prior is None else ("unchanged" if prior == row["content_sha256"] else "changed")
        result[key].append(row["requirement_code"])
    result["removed"] = sorted(set(before) - set(after))
    return result


# --- CLI ------------------------------------------------------------------------

def load(path: Path) -> dict:
    return json.loads(Path(path).read_text("utf-8"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="validate a spec (and its completeness against a ficha)")
    v.add_argument("spec")
    v.add_argument("--ficha", help="fixture directory, e.g. analysis/fixtures/sbx_saly_login")
    r = sub.add_parser("requirements", help="print the FRONTEND requirements of a spec")
    r.add_argument("spec")
    a = parser.parse_args(argv)
    spec = load(Path(a.spec))
    if a.cmd == "requirements":
        print(json.dumps(requirements(spec), ensure_ascii=False, indent=1))
        return 0
    problems = validate(spec)
    if not problems and a.ficha:
        contract = load(Path(a.ficha) / "screen_contract.json")["contract"]
        problems = completeness(spec, contract)
    for p in problems:
        print(p)
    print("VISUAL_SPEC_OK" if not problems else "VISUAL_SPEC_NOT_READY")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
