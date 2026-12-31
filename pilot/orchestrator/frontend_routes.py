"""CHG-0977: the pages a FRONTEND lot publishes come from the ficha's routes.

Owner decision 15/12/2026. The frontend is exported statically
(``frontend/next.config.ts``, ``output: "export"``): the page file
``frontend/src/app/<segment>/page.tsx`` publishes ``/<segment>``. A page is
named after the route the ficha declares, never after the screen code.

What the ficha declares (one function, read by T1 to plan the lot and by the
CHG-0967 write-scope control to check the plan):

* ``SCREEN``: the screen's own route, ``context.route`` of the A3 screen
  contract that A9 retains, or ``page_route`` of a rule of the lot. It
  replaces the page the area template names after the screen code
  (``frontend/src/app/{module}/page.tsx``).
* ``ENTRY``: a route a rule of the lot declares in ``route`` (CHG-0261,
  e.g. the recovery entry).
* ``PROVISIONAL``: the destination a rule of the lot declares in
  ``default_route`` when the same rule says what to show while that
  destination is missing (``missing_destination``, P3.4: a "Vista de
  referencia"). Only while the page does not exist in the checkout: the
  screen that owns that route replaces it later.
  CHG-1024: a rule of the lot may also declare a LIST of such destinations,
  ``missing_destination_routes`` (each destination of a menu or of quick
  accesses that does not exist yet shows the "Vista de referencia"): one
  PROVISIONAL page per listed route that does not exist in the checkout. The
  key is dedicated to pages, so a value that is not a list of page routes
  stops the planning (``FRONTEND_MISSING_DESTINATIONS_INVALID``) instead of
  being ignored.

CHG-1024: a page route has one to ``MAX_SEGMENTS`` segments, each with the
shape a single segment had (``/a``, ``/a/b`` -> ``frontend/src/app/a/b/
page.tsx``). A route under ``/api`` is an API, not a page of this export, and
is ignored where ``route`` may name either (CHG-0261). A PROVISIONAL
destination that is the screen's own route is the screen's page, not a
reference view. Two different screen routes for one lot stop the planning:
the page cannot be chosen without a decision.
Pure functions of (analysis package, requirement ids, checkout); no network.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SEGMENT = r"[a-z][a-z0-9-]{0,62}"
MAX_SEGMENTS = 4
# CHG-1024: one to MAX_SEGMENTS segments; the first one never `api`.
ROUTE = re.compile(rf"/(?!api(?:/|$)){SEGMENT}(?:/{SEGMENT}){{0,{MAX_SEGMENTS - 1}}}")
LIST_KEY = "missing_destination_routes"
# CHG-1024: the reference views ride with the screen's own atom (T1 does not
# count them against max_paths); this bounds them, and the Worker's patch.
MAX_PROVISIONAL_PAGES = 12
# T1's bound on the files of one lot (CHG-0090), unchanged for every file that
# is not a reference view.
MAX_LOT_FILES = 6
# The page template is T1's own (atomize_rules_v1.json, FRONTEND_RULE_PAGE).
RULES = Path(__file__).resolve().parent / "atomize_rules_v1.json"
KINDS = ("SCREEN", "ENTRY", "PROVISIONAL")


class RouteBlocked(ValueError):
    pass


def page_template() -> str:
    template = json.loads(RULES.read_text("utf-8"))["routes"].get("FRONTEND_RULE_PAGE")
    if not isinstance(template, str) or "{route}" not in template:
        raise RouteBlocked("FRONTEND_PAGE_TEMPLATE_INVALID")
    return template


def page_path(route: str, template: str | None = None) -> str:
    """The page file of the static export that publishes ``route``."""
    if not isinstance(route, str) or not ROUTE.fullmatch(route):
        raise RouteBlocked("FRONTEND_ROUTE_INVALID:" + str(route))
    return (template or page_template()).format(route=route[1:])


def screen_context_route(package: dict):
    """``context.route`` of the A3 screen contract A9 retains, if declared."""
    try:
        context = (package["programming_context_snapshot"]["decision_context"]
                   ["material_ledger"]["source_detail"]["a3_material_contract"]
                   ["contract_sections"]["context"])
    except (KeyError, TypeError):
        return None
    if not isinstance(context, dict) or "route" not in context:
        return None
    route = context["route"]
    if not isinstance(route, str) or not ROUTE.fullmatch(route):
        raise RouteBlocked("FRONTEND_SCREEN_ROUTE_INVALID:" + str(route))
    return route


def declared(package: dict, requirement_ids, *, root: Path | None = None,
             template: str | None = None) -> list[dict]:
    """The routes the ficha requires a FRONTEND lot with these requirements to
    publish: ``{"route", "kind", "path", "reference"}``, sorted by path.

    ``root`` is the checkout the lot is planned on: a ``PROVISIONAL`` page that
    already exists there is not required (the destination exists)."""
    ids = set(requirement_ids or ())
    template = template or page_template()
    found: dict[tuple, dict] = {}

    def add(route, kind, reference):
        path = page_path(route, template)
        found.setdefault((path, kind), {"route": route, "kind": kind, "path": path,
                                        "reference": reference})

    context = screen_context_route(package)
    if context is not None:
        add(context, "SCREEN", "ficha:contract/context/route")
    for rule in package.get("applicable_rules") or []:
        if not isinstance(rule, dict) or rule.get("requirement_id") not in ids:
            continue
        config = rule.get("valor_config")
        if not isinstance(config, dict):
            continue
        code = rule.get("rule_code")
        route = config.get("route")
        if isinstance(route, str) and ROUTE.fullmatch(route):
            add(route, "ENTRY", f"ficha:rules/{code}/config/route")
        route = config.get("page_route")
        if isinstance(route, str) and ROUTE.fullmatch(route):
            add(route, "SCREEN", f"ficha:rules/{code}/config/page_route")
        route = config.get("default_route")
        if (isinstance(route, str) and ROUTE.fullmatch(route)
                and "missing_destination" in config):
            path = page_path(route, template)
            if root is None or not (Path(root) / path).exists():
                add(route, "PROVISIONAL", f"ficha:rules/{code}/config/default_route")
        if LIST_KEY in config:
            for index, route in enumerate(missing_destinations(config[LIST_KEY], code)):
                path = page_path(route, template)
                if root is None or not (Path(root) / path).exists():
                    add(route, "PROVISIONAL", f"ficha:rules/{code}/config/{LIST_KEY}/{index}")
    screens = {row["route"] for row in found.values() if row["kind"] == "SCREEN"}
    if len(screens) > 1:
        raise RouteBlocked("FRONTEND_SCREEN_ROUTE_AMBIGUOUS:" + ",".join(sorted(screens)))
    # A destination that is the screen's own route is the screen's page.
    pages = {row["path"] for row in found.values() if row["kind"] == "SCREEN"}
    rows = [row for row in found.values()
            if not (row["kind"] == "PROVISIONAL" and row["path"] in pages)]
    provisional = sum(1 for row in rows if row["kind"] == "PROVISIONAL")
    if provisional > MAX_PROVISIONAL_PAGES:
        raise RouteBlocked(f"FRONTEND_PROVISIONAL_PAGES_EXCEED:{provisional}>{MAX_PROVISIONAL_PAGES}")
    return sorted(rows, key=lambda r: (r["path"], r["kind"]))


def missing_destinations(value, code) -> list[str]:
    """CHG-1024: the routes of ``missing_destination_routes``: a non-empty list
    of distinct page routes, or the planning stops."""
    if (not isinstance(value, list) or not value
            or any(not isinstance(r, str) or not ROUTE.fullmatch(r) for r in value)
            or len(set(value)) != len(value)):
        raise RouteBlocked(f"FRONTEND_MISSING_DESTINATIONS_INVALID:{code}")
    return value


def page_file(path: str, template: str | None = None) -> bool:
    """CHG-1024: ``path`` is the page file of a page route of the export."""
    head, _, tail = (template or page_template()).partition("{route}")
    route = ROUTE.pattern[1:]   # the route without its leading slash
    return isinstance(path, str) and re.fullmatch(
        re.escape(head) + route + re.escape(tail), path) is not None


def write_scope_fits(paths, provisional=None, *, template: str | None = None) -> bool:
    """CHG-1024: the bound on the write scope of one lot: at most
    ``MAX_LOT_FILES`` files besides its reference views, and at most
    ``MAX_PROVISIONAL_PAGES`` reference views.

    With ``provisional`` (the planner knows the ficha) the reference views are
    exactly those. Without it (registration and integration read only the
    task's paths) a path beyond ``MAX_LOT_FILES`` may only be a page file of
    the export: the planner already checked which pages are reference views."""
    paths = list(paths)
    if len(paths) <= MAX_LOT_FILES:
        return True
    # CHG-1141: a project may allow more files per lot (absent: MAX_LOT_FILES).
    from pilot.config import project_config
    limit = project_config.lot_file_limit()
    if len(paths) <= limit:
        return True
    if provisional is not None:
        riders = set(paths) & set(provisional)
    else:
        riders = {p for p in paths if page_file(p, template)}
    return (len(paths) - len(riders) <= limit
            and len(paths) <= limit + MAX_PROVISIONAL_PAGES)


def provisional_pages(package: dict, requirement_ids, *, root: Path | None = None,
                      template: str | None = None) -> set[str]:
    """CHG-1024: the PROVISIONAL pages (reference views) among the lot's pages;
    T1 groups them with the screen's atom instead of counting them against
    ``max_paths``."""
    rows = declared(package, requirement_ids, root=root, template=template)
    return {r["path"] for r in rows if r["kind"] == "PROVISIONAL"}


def lot_pages(package: dict, requirement_ids, module_page: str, paths, *,
              root: Path | None = None, template: str | None = None) -> list[str]:
    """The write paths of a FRONTEND atom: ``paths`` (from the area template)
    with the page named after the screen code replaced by the screen's own
    route, plus the entry and provisional pages the ficha declares."""
    rows = declared(package, requirement_ids, root=root, template=template)
    out = set(paths)
    screen = [r["path"] for r in rows if r["kind"] == "SCREEN"]
    if screen and module_page in out:
        out.discard(module_page)
        out.add(screen[0])
    out.update(r["path"] for r in rows if r["kind"] != "SCREEN")
    return sorted(out)
