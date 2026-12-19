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

import json
import re
from pathlib import Path

from pilot.ux import visual_spec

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
    return data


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
        f"- Pedido: `{slug}`",
        f"- Ficha: `{fixture}`",
        f"- Pantalla: `{screen}`",
        f"- Prototipo: `{proto['ref']}`",
        f"- Huella del prototipo: `{proto['content_sha256']}`",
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
    return {"title": cfg["issue"]["title_prefix"] + fixture, "labels": [cfg["issue"]["label"]],
            "body": "\n".join(lines)}


def verify_issue(api, slug: str, fixture: str, cfg: dict | None = None) -> int:
    """The single open, bot-authored UX request for this request and ficha
    (exam_policy.verify_issue pattern): returns its number or blocks."""
    cfg = cfg or config()
    label, title = cfg["issue"]["label"], cfg["issue"]["title_prefix"] + fixture
    issues = api.pages(f"/issues?state=open&labels={label}", None)
    if not isinstance(issues, list) or len(issues) >= 100:
        raise UxBlocked("UX_REQUEST_UNVERIFIED")
    selected = [x for x in issues if isinstance(x, dict) and x.get("state") == "open"
                and x.get("user", {}).get("login") == "github-actions[bot]"
                and x.get("title") == title
                and any(lb.get("name") == label for lb in x.get("labels", []))
                and f"- Pedido: `{slug}`" in x.get("body", "")
                and f"- Ficha: `{fixture}`" in x.get("body", "")]
    if len(selected) != 1:
        raise UxBlocked("UX_REQUEST_UNVERIFIED")
    return selected[0]["number"]
