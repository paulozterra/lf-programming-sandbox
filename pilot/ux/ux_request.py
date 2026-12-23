"""CHG-1000: when a request needs the UX stage, and the UX request it opens.

The global rule (T7 decides it, once wired; today nothing calls this module):
- it applies to a request with FRONTEND area on a screen whose ficha declares a
  private prototype (screen_contract.json -> visual.prototype), when
  * the request implements the screen (IMPLEMENT), or
  * it modifies something visual of it (MODIFY with touches_visual), or
  * the prototype's fingerprint changed since the last approved visual spec;
- it does not apply to requests without FRONTEND area, to behavior-only
  changes, nor to screens without prototype.
When it applies and the ficha already has a complete, current visual spec, the
stage is satisfied and nothing waits. Otherwise the UX routine is asked (issue
"UX_REQUEST: <fixture>", label ux-request) and, only in ENFORCED mode, T7
pauses the request with its packet until the spec enters main.

Requests created before the stage is activated keep today's flow
(applies_to_requests_created_after in ux_stage_v1.json), so their receipts
replay the same (PG-06).
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from pilot.ux import visual_spec

# CHG-1207 (E0): the route's identity comes from pilot/config/route_identity.py,
# loaded by its path (this file also runs as a script, outside the package),
# never from sys.path.
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parents[1] / "config" / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

CONFIG = Path(__file__).resolve().with_name("ux_stage_v1.json")
KINDS = {"IMPLEMENT": "IMPLEMENT", "IMPLEMENTA": "IMPLEMENT", "MODIFY": "MODIFY", "MODIFICA": "MODIFY"}
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
SLUG = re.compile(r"req-[1-9][0-9]*\Z")


class UxBlocked(ValueError):
    pass


def config(path: Path = CONFIG) -> dict:
    data = json.loads(Path(path).read_text("utf-8"))
    if data.get("schema_version") != "SBX_UX_STAGE_V1" or data.get("mode") not in ("SHADOW", "ENFORCED"):
        raise UxBlocked("UX_STAGE_CONFIG_INVALID")
    # CHG-1061: ENFORCED always names the request date it starts at.
    if data["mode"] == "ENFORCED" and not (isinstance(data.get(ENFORCED_AFTER), str)
                                           and ISO_UTC.fullmatch(data[ENFORCED_AFTER])):
        raise UxBlocked("UX_STAGE_CONFIG_INVALID")
    # CHG-1072: the two issue formats are well formed (one place for opener and validator).
    for kind, fields in FORMAT_FIELDS.items():
        block = data.get(kind)
        if not (isinstance(block, dict) and all(isinstance(block.get(f), str) and block[f] for f in fields)):
            raise UxBlocked("UX_STAGE_CONFIG_INVALID")
    return data


# CHG-1072: the format of both UX issues (label, title, body lines) lives only in
# ux_stage_v1.json: "issue" is the ux-request T7 opens, "review_issue" the
# ux-review T48 opens. Openers render it and validators parse it from there.
REQUEST_KIND, REVIEW_KIND = "issue", "review_issue"
FORMAT_FIELDS = {REQUEST_KIND: ("label", "title_prefix", "request_line", "fixture_line", "prototype_line"),
                 REVIEW_KIND: ("label", "title", "request_line", "fixture_line")}
SLOT = re.compile(r"\{(request|fixture|sha)\}")
SLOT_PATTERN = {"request": r"req-[1-9][0-9]*", "fixture": r"[a-z][a-z0-9_]{0,63}", "sha": r"[0-9a-f]{64}"}


def render(cfg: dict, kind: str, field: str, **values) -> str:
    """One line (or the title) of a UX issue, exactly as its opener writes it."""
    return SLOT.sub(lambda m: values[m.group(1)], cfg[kind][field])


def title(cfg: dict, kind: str, *, fixture: str, request: str = "") -> str:
    if kind == REQUEST_KIND:
        return cfg[kind]["title_prefix"] + fixture
    return render(cfg, kind, "title", fixture=fixture, request=request)


def pattern(cfg: dict, kind: str, field: str, *, whole: bool) -> re.Pattern:
    """The format as a regex with named groups; whole=True for a title,
    False for one line of the body (multi-line anchors)."""
    template = cfg[kind]["title_prefix"] + "{fixture}" if (kind, field) == (REQUEST_KIND, "title") \
        else cfg[kind][field]
    out, last = [], 0
    for m in SLOT.finditer(template):
        out += [re.escape(template[last:m.start()]), f"(?P<{m.group(1)}>{SLOT_PATTERN[m.group(1)]})"]
        last = m.end()
    out.append(re.escape(template[last:]))
    body = "".join(out)
    return re.compile(body + r"\Z") if whole else re.compile("^" + body + "$", re.M)


# CHG-1061 (owner decision 17/12/2026): the stage is mandatory only for the
# requests created after this instant; an earlier request (in flight, or
# re-derived in a rehearsal) keeps the SHADOW stage exactly as before, so its
# receipts and its T7 lines replay the same (rule 8, PG-06).
ENFORCED_AFTER = "enforced_for_requests_created_after"
ISO_UTC = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")


def effective_mode(cfg: dict, request_created_at: str | None) -> str:
    """The stage's mode for one request: ENFORCED only after the cut."""
    if cfg.get("mode") != "ENFORCED":
        return "SHADOW"
    cut = cfg.get(ENFORCED_AFTER)
    created = request_created_at if isinstance(request_created_at, str) else ""
    if not (isinstance(cut, str) and ISO_UTC.fullmatch(cut) and ISO_UTC.fullmatch(created)):
        return "SHADOW"
    return "ENFORCED" if created > cut else "SHADOW"


# Owner, 16/12/2026: a changed prototype on a request whose plan has no
# FRONTEND lot does not stop it; the request carries this notice instead.
NOTICE_PROTOTYPE_NOT_BUILT = "PROTOTIPO_CAMBIO_SIN_LOTE_FRONTEND"
NOTICE_TEXT = "el prototipo cambió y este pedido no lo implementa"


def decide(*, request_kind: str, areas, contract: dict, spec: dict | None,
           touches_visual: bool | None = None, request_created_at: str | None = None,
           cfg: dict | None = None) -> dict:
    """Decision for one screen of one request. Never raises for a missing spec:
    that is exactly what the stage asks for.

    `areas` are the areas of the request's plan (its lots): the stage enters
    only when the plan has a FRONTEND lot (owner, 16/12/2026).

    Returns {"outcome", "reason", "gaps", "mode", "pauses", "notice"} where
    outcome is LEGACY | NOT_APPLICABLE | SATISFIED | REQUIRED, pauses is true
    only for REQUIRED in ENFORCED mode, and notice is NOTICE_PROTOTYPE_NOT_BUILT
    when the screen's prototype changed but the plan has no FRONTEND lot: the
    request does not stop, it carries that notice."""
    cfg = cfg or config()
    mode = effective_mode(cfg, request_created_at)
    kind = KINDS.get(str(request_kind).upper())
    if kind is None:
        raise UxBlocked("UX_REQUEST_KIND_INVALID")

    def out(outcome, reason, gaps=(), notice=None):
        return {"outcome": outcome, "reason": reason, "gaps": list(gaps), "mode": mode,
                "pauses": outcome == "REQUIRED" and mode == "ENFORCED", "notice": notice}

    cutoff = cfg.get("applies_to_requests_created_after")
    if cutoff and (not request_created_at or str(request_created_at) <= str(cutoff)):
        return out("LEGACY", "PEDIDO_ANTERIOR_A_LA_ETAPA")
    visual = contract.get("visual") if isinstance(contract, dict) else None
    proto = visual_spec.ficha_prototype(visual)
    stale = proto is not None and spec is not None and isinstance(spec.get("prototype"), dict) \
        and spec["prototype"].get("content_sha256") != proto.get("content_sha256")
    if "FRONTEND" not in {str(a).upper() for a in (areas or [])}:
        # The plan builds no screen: never stop it; say so if the prototype moved.
        return out("NOT_APPLICABLE", "SIN_AREA_FRONTEND",
                   notice=NOTICE_PROTOTYPE_NOT_BUILT if stale else None)
    if proto is None:
        return out("NOT_APPLICABLE", "PANTALLA_SIN_PROTOTIPO")
    gaps = visual_spec.completeness(spec, contract)
    if stale:
        return out("REQUIRED", "PROTOTIPO_CAMBIO", gaps)
    if kind == "MODIFY" and not touches_visual:
        return out("NOT_APPLICABLE", "SOLO_COMPORTAMIENTO")
    reason = "IMPLEMENTA_CON_PROTOTIPO" if kind == "IMPLEMENT" else "MODIFICA_VISUAL"
    if not gaps:
        return out("SATISFIED", reason)
    return out("REQUIRED", reason, gaps)


def marker(slug: str, fixture: str, content_sha256: str) -> str:
    return f"<!-- LF_UX_REQUEST:{slug}:{fixture}:{content_sha256} -->"


def issue(slug: str, fixture: str, contract: dict, decision: dict, cfg: dict | None = None) -> dict:
    """Title, body and labels of the UX request (public: codes and hashes only)."""
    cfg = cfg or config()
    if not SLUG.fullmatch(slug or "") or not FIXTURE.fullmatch(fixture or ""):
        raise UxBlocked("UX_REQUEST_IDENTITY_INVALID")
    if decision.get("outcome") != "REQUIRED":
        raise UxBlocked("UX_REQUEST_NOT_REQUIRED")
    proto = visual_spec.ficha_prototype(contract.get("visual"))
    screen = (contract.get("metadata") or {}).get("screen_code", "")
    lines = [
        render(cfg, REQUEST_KIND, "request_line", request=slug),
        render(cfg, REQUEST_KIND, "fixture_line", fixture=fixture),
        f"- Pantalla: `{screen}`",
        f"- Prototipo: `{proto['ref']}`",
        render(cfg, REQUEST_KIND, "prototype_line", sha=proto["content_sha256"]),
        f"- Motivo: `{decision['reason']}`",
        f"- Modo de la etapa: `{decision['mode']}`",
        "- Huecos de la ficha:" if decision["gaps"] else "- Huecos de la ficha: ninguno",
        *[f"  - `{g}`" for g in decision["gaps"][:40]],
        "",
        "La rutina UX (pilot/ux/RUTINA_UX.md) deriva la especificación visual del prototipo privado y abre un PR en "
        f"borrador con `analysis/fixtures/{fixture}/visual_spec.json`. El prototipo, sus textos y sus activos nunca "
        "entran al repositorio.",
        marker(slug, fixture, proto["content_sha256"]),
    ]
    return {"title": title(cfg, REQUEST_KIND, fixture=fixture), "labels": [cfg[REQUEST_KIND]["label"]],
            "body": "\n".join(lines)}


def _verify(api, kind: str, slug: str, fixture: str, cfg: dict, code: str) -> int:
    label = cfg[kind]["label"]
    wanted = title(cfg, kind, fixture=fixture, request=slug)
    lines = (render(cfg, kind, "request_line", request=slug), render(cfg, kind, "fixture_line", fixture=fixture))
    issues = api.pages(f"/issues?state=open&labels={label}", None)
    if not isinstance(issues, list) or len(issues) >= 100:
        raise UxBlocked(code)
    selected = [x for x in issues if isinstance(x, dict) and x.get("state") == "open"
                and x.get("user", {}).get("login") == route_identity.ACTIONS_BOT
                and x.get("title") == wanted
                and any(lb.get("name") == label for lb in x.get("labels", []))
                and all(line in x.get("body", "") for line in lines)]
    if len(selected) != 1:
        raise UxBlocked(code)
    return selected[0]["number"]


def verify_issue(api, slug: str, fixture: str, cfg: dict | None = None) -> int:
    """The single open, bot-authored UX request for this request and ficha
    (exam_policy.verify_issue pattern): returns its number or blocks.
    CHG-1072: same checks as before, with the format read from the config."""
    return _verify(api, REQUEST_KIND, slug, fixture, cfg or config(), "UX_REQUEST_UNVERIFIED")


def verify_review_issue(api, slug: str, fixture: str, cfg: dict | None = None) -> int:
    """CHG-1072: the single open, bot-authored UX review (ux-review, opened by
    T48) of this closed request and ficha, in the format T48 writes."""
    return _verify(api, REVIEW_KIND, slug, fixture, cfg or config(), "UX_REVIEW_UNVERIFIED")
