"""CHG-1078: a reference view the current technical profile changed is rewritten.

Owner decision 21/12/2026 (prompt-constructor-ux-dialogo-gate-activo-aprobado
v4, point 3): when the technical profile a request pins changes how a
provisional page must be (P3.4, the "Vista de referencia": since v1.3 its link
depends on the session and never points at the page itself), the FRONTEND lot
of that screen may write the page: it is in its write paths, so it is not
protected, and the lot runs a visible check of what P3.4 now requires.

Until now a reference view that already existed in the checkout was never
required again (``frontend_routes.declared``: "the destination exists"), so a
lot could never correct it: req-1520 left ``/saly-recuperar`` linking to Inicio
without a session, because the page was protected in ``req1520frontend3``.

What is a reference view: a page route a ficha rule declares together with
P3.4 (its configuration names ``P3.4``): ``default_route`` with
``missing_destination``, each route of ``missing_destination_routes`` and
``route`` (an entry whose destination is the reference view). The screen's own
route is the screen, never a reference view.

A route that is the screen route of a ficha of the repository is that
screen's, never a reference view another screen's lot rewrites.

What the page must show is screen-level, in the ficha's screen contract
(``contract.context.provisional_views``: ``placeholder_title``,
``link_without_session`` and ``link_with_session`` with label and route,
``self_link``: "DENY"), never in the rules: a rule's content is its reuse
fingerprint (CHG-0978), and declaring the links there would make every rule
that names a reference view EXTEND (and its whole registered lot writable).

When it is stale: its file exists and still shows that ``placeholder_title``
(the screen that owns the route has not replaced it), the
implemented registry names the one
request whose lot wrote its current bytes (same sha256), that request pinned a
technical profile, and P3.4 in that profile differs from P3.4 in the profile
the new request pins. A page nobody wrote through the route (unknown writer),
or written under the same P3.4, stays as today: not required, protected if a
rule reuses it.

The visible check of a stale page comes from the ficha, never from GPT: without
a session the page shows the link ``link_without_session`` (label and route)
and no link to itself. A stale reference view in a ficha whose screen contract
does not declare ``provisional_views`` stops the planning
(``FRONTEND_PROVISIONAL_LINKS_UNDECLARED``): the ficha must say it.

Only requests created after the cut (``provisional_refresh_v1.json``) are
affected, so every receipt of an earlier request replays the same (rule 8,
PG-06). Pure functions of (analysis package, checkout, request pin); no network.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "provisional_refresh_v1.json"
SCHEMA = "SBX_PROVISIONAL_REFRESH_V1"
CUT = "applies_to_requests_created_after"
POINT = "P3.4"
MENTION = re.compile(r"(?<![0-9A-Za-z.])P3\.4(?![0-9A-Za-z])")
ISO_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
REGISTRY = "pilot/registry/implemented.json"
SAFE_LABEL = re.compile(r"[^'\"\\<>]{1,80}")


class RefreshBlocked(ValueError):
    pass


def config(path: Path = CONFIG) -> dict:
    data = json.loads(path.read_text("utf-8"))
    if data.get("schema_version") != SCHEMA or not (
            isinstance(data.get(CUT), str) and ISO_UTC.fullmatch(data[CUT])):
        raise RefreshBlocked("PROVISIONAL_REFRESH_CONFIG_INVALID")
    return data


def applies(request_created_at: str | None, cfg: dict | None = None) -> bool:
    """Only requests created after the cut (rule 8)."""
    cut = (cfg or config())[CUT]
    return (isinstance(request_created_at, str) and ISO_UTC.fullmatch(request_created_at) is not None
            and request_created_at > cut)


def _mentions(node) -> bool:
    if isinstance(node, str):
        return MENTION.search(node) is not None
    if isinstance(node, dict):
        return any(_mentions(v) for v in node.values())
    if isinstance(node, list):
        return any(_mentions(v) for v in node)
    return False


def _link(value, code):
    if value is None:
        return None
    from pilot.orchestrator import frontend_routes
    if (not isinstance(value, dict) or set(value) != {"label", "route"}
            or not isinstance(value["label"], str) or not SAFE_LABEL.fullmatch(value["label"])
            or not isinstance(value["route"], str) or not frontend_routes.ROUTE.fullmatch(value["route"])):
        raise RefreshBlocked(f"FRONTEND_PROVISIONAL_LINKS_INVALID:{code}")
    return dict(value)


VIEW_KEYS = {"profile_ref", "placeholder_title", "link_without_session", "link_with_session", "self_link"}


def views_contract(package: dict) -> dict | None:
    """``context.provisional_views`` of the A3 screen contract A9 retains
    (None when the ficha does not declare it); malformed stops the planning."""
    try:
        context = (package["programming_context_snapshot"]["decision_context"]
                   ["material_ledger"]["source_detail"]["a3_material_contract"]
                   ["contract_sections"]["context"])
    except (KeyError, TypeError):
        return None
    views = context.get("provisional_views") if isinstance(context, dict) else None
    if views is None:
        return None
    if (not isinstance(views, dict) or set(views) != VIEW_KEYS or views["profile_ref"] != POINT
            or views["self_link"] != "DENY" or not isinstance(views["placeholder_title"], str)
            or not SAFE_LABEL.fullmatch(views["placeholder_title"])):
        raise RefreshBlocked("FRONTEND_PROVISIONAL_LINKS_INVALID:provisional_views")
    return {"placeholder_title": views["placeholder_title"],
            "link_without_session": _link(views["link_without_session"], "provisional_views"),
            "link_with_session": _link(views["link_with_session"], "provisional_views")}


def reference_pages(package: dict, *, template: str | None = None) -> list[dict]:
    """Every reference view (P3.4) any rule of the ficha declares:
    ``{"route", "path", "rule_code", "requirement_id"}``."""
    from pilot.orchestrator import frontend_routes
    template = template or frontend_routes.page_template()
    screen = frontend_routes.screen_context_route(package)
    found: dict[str, dict] = {}
    for rule in package.get("applicable_rules") or []:
        if not isinstance(rule, dict):
            continue
        cfg = rule.get("valor_config")
        if not isinstance(cfg, dict) or not _mentions(cfg):
            continue
        code = rule.get("rule_code")
        routes = []
        if isinstance(cfg.get("default_route"), str) and "missing_destination" in cfg:
            routes.append(cfg["default_route"])
        if frontend_routes.LIST_KEY in cfg:
            routes += frontend_routes.missing_destinations(cfg[frontend_routes.LIST_KEY], code)
        if isinstance(cfg.get("route"), str):
            routes.append(cfg["route"])
        for route in routes:
            if not frontend_routes.ROUTE.fullmatch(route) or route == screen:
                continue
            path = frontend_routes.page_path(route, template)
            found.setdefault(path, {"route": route, "path": path, "rule_code": code,
                                    "requirement_id": rule.get("requirement_id")})
    return [found[p] for p in sorted(found)]


def point_text(root: Path, profile_path) -> str | None:
    """P3.4 as a profile file states it (None: unreadable or absent)."""
    if not isinstance(profile_path, str) or not profile_path.startswith("analysis/profile/"):
        return None
    target = Path(root) / profile_path
    if target.is_symlink() or not target.is_file():
        return None
    try:
        points = json.loads(target.read_text("utf-8")).get("points") or []
    except (OSError, ValueError):
        return None
    text = [p.get("text") for p in points if isinstance(p, dict) and p.get("id") == POINT]
    return text[0] if len(text) == 1 and isinstance(text[0], str) else None


def writer_profile(root: Path, path: str, registry: dict | None) -> str | None:
    """The profile pinned by the one request whose lot wrote ``path`` as it is now."""
    target = Path(root) / path
    if registry is None or target.is_symlink() or not target.is_file():
        return None
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    requests = {entry.get("request") for entry in registry.get("entries") or []
                if isinstance(entry, dict) and entry.get("status") == "ATTESTED"
                and any(isinstance(f, dict) and f.get("path") == path and f.get("sha256") == digest
                        for f in entry.get("files") or [])}
    if len(requests) != 1 or not isinstance(next(iter(requests)), str):
        return None
    from pilot.config.project_config import storage_path
    try:
        receipt = storage_path("requests_root", next(iter(requests)), "reuse_assessment.json", root=Path(root))
    except Exception:  # noqa: BLE001 - a request name the storage rejects: unknown writer
        return None
    if receipt.is_symlink() or not receipt.is_file():
        return None
    try:
        pin = json.loads(receipt.read_text("utf-8")).get("technical_profile")
    except (OSError, ValueError):
        return None
    return pin.get("path") if isinstance(pin, dict) and isinstance(pin.get("path"), str) else None


def load_registry(root: Path) -> dict | None:
    target = Path(root) / REGISTRY
    if target.is_symlink() or not target.is_file():
        return None
    try:
        return json.loads(target.read_text("utf-8"))
    except (OSError, ValueError):
        return None


def owned_routes(root: Path) -> set[str]:
    """The screen routes the fichas of the repository declare
    (``screen_contract.json``, ``contract.context.route``): a reference view
    on one of them is replaced by that screen's own request, never rewritten
    by another screen's lot (frontend_routes, CHG-0977)."""
    out = set()
    for path in sorted((Path(root) / "analysis/fixtures").glob("*/screen_contract.json")):
        if path.is_symlink():
            continue
        try:
            route = (json.loads(path.read_text("utf-8")).get("contract") or {}).get("context", {}).get("route")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(route, str):
            out.add(route)
    return out


def stale_pages(root: Path, package: dict, pin: dict | None, *, registry: dict | None = None,
                template: str | None = None) -> list[dict]:
    """The reference views the request must rewrite (see the module text)."""
    if not isinstance(pin, dict):
        return []
    current = point_text(root, pin.get("path"))
    if current is None:
        return []
    registry = load_registry(root) if registry is None else registry
    owned = owned_routes(root)
    views = views_contract(package)
    out = []
    for row in reference_pages(package, template=template):
        if row["route"] in owned:
            continue
        writer = writer_profile(root, row["path"], registry)
        if writer is None:
            continue
        before = point_text(root, writer)
        if before is None or before == current:
            continue
        if views is None:
            raise RefreshBlocked(f"FRONTEND_PROVISIONAL_LINKS_UNDECLARED:{row['rule_code']}")
        # Still a reference view: the screen that owns the route has not
        # replaced it (frontend_routes, CHG-0977).
        if views["placeholder_title"] not in (Path(root) / row["path"]).read_text("utf-8", errors="replace"):
            continue
        out.append({**row, **views, "writer_profile": writer, "profile": pin.get("path")})
    return out


def for_request(root: Path, run: str, package: dict, pin: dict | None, *,
                template: str | None = None) -> list[dict]:
    """``stale_pages`` for one request, empty before the cut."""
    from pilot.ux import visual_lot
    if not applies(visual_lot.request_date(Path(root), run)):
        return []
    return stale_pages(root, package, pin, template=template)


def selector(row: dict) -> str:
    """Without a session: the declared link, and no link to the page itself."""
    link = row["link_without_session"]
    return f"body:not(:has(a[href='{row['route']}'])) a[href='{link['route']}']"


def acceptance(rows: list[dict]) -> list[dict]:
    """One visible check per stale page (the Worker's own browser gate)."""
    return [{"name": "frontend-provisional-" + row["route"].strip("/").replace("/", "-"),
             "argv": ["lf-python", "pilot/worker_v08/playwright_gate.py", "--path", row["route"],
                      "--selector", selector(row), "--text", row["link_without_session"]["label"]],
             "timeout_seconds": 600, "max_output_bytes": 32000}
            for row in rows]


def note(rows: list[dict]) -> str:
    """What the lot's objective says about them: one sentence per declared
    link (the objective is bounded by the Worker at 20 000 bytes)."""
    if not rows:
        return ""
    groups: dict[tuple, list[str]] = {}
    for row in rows:
        link = row["link_without_session"]
        groups.setdefault((link["label"], link["route"]), []).append(row["route"])
    return "; vistas de referencia a rehacer con el perfil vigente (" + POINT + "): " + "; ".join(
        f"{', '.join(routes)}: sin sesión «{label}» a {route}, con sesión «{rows[0]['link_with_session']['label']}» "
        f"a {rows[0]['link_with_session']['route']}, nunca a sí mismas" for (label, route), routes in groups.items())
