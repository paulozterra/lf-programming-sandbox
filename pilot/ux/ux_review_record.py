"""CHG-1247: the UX review leaves its differences where T7 can inherit them.

Until now the UX routine published its report as a comment and closed the
issue: nothing took what was missing to the next request (req-1571 and
req-1673 closed with the same 24 differences). This module writes the record

    pilot/ux/reviews/<request>.json      (SBX_UX_REVIEW_RECORD_V1)

outside pilot/runs, whose requests are already closed. It has the ids of the
criteria that differ with their observed value; everything else (expected
value, element, screen size, theme) is taken from the ficha's spec, never from
the report. From them it derives ``findings`` in the shape of an audit finding
(pilot/orchestrator/visual_defects.py says how T7 uses them):

* a DEFECT per visual requirement and state, of the ficha's DESIGN rule and on
  the page of the screen's route;
* one OBSERVATION, which reopens nothing, when captures differ in a state where
  every criterion holds: the number alone does not say what to correct.

    build --request req-N --review review.json      the routine (ux_review --out)
    build --request req-N --markdown comment.md     a review already published
    check                                           every record (CI); a change of
                                                    wording here rebuilds the records

A review without differences is recorded too: that is what closes the earlier
ones. No GitHub call; the caller opens the PR.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from pilot.orchestrator import visual_defects
from pilot.ux import visual_closure, visual_spec

VERSION = "SBX_UX_REVIEW_RECORD_V1"
ROOT = Path(__file__).resolve().parents[2]
KEYS = {"schema_version", "request", "fixture", "screen", "spec_version", "spec_sha256", "merge_sha",
        "rule_code", "file", "verdict", "differences", "captures", "findings"}
REQUEST = re.compile(r"req-[1-9][0-9]*\Z")
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
RULE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,127}\Z")
LAYOUT = re.compile(r"[A-Z0-9_]+:[A-Z]+:[A-Z][A-Z0-9_]*(?:\.[A-Z][A-Z0-9_]*)?\Z")
# A computed value of the public page; anything else is not copied.
OBSERVED = re.compile(r"[\w .,()%#:;'\"/+=-]{0,120}\Z")
TEXT_LINES = 20          # differing values one defect spells out; every id stays in "criteria"
MARKDOWN_ROWS = 200      # ux_review.markdown lists at most these differences
ROW = re.compile(r"^\| (?P<id>[A-Z0-9-]+-VC-[0-9]+) \| (?P<element>[^|]*) \| (?P<viewport>[^|]*) \| (?P<theme>[^|]*)"
                 r" \| (?P<state>[^|]*) \| (?P<property>[^|]*) \| (?P<expected>[^|]*) \| (?P<observed>[^|]*) \|$", re.M)
CAPTURE = re.compile(r"^\| (?P<layout>[A-Z0-9_]+:[A-Z]+:[A-Z0-9_.]+) \| (?P<ratio>[0-9.]+)% \| (?P<differs>sí|no) \|$",
                     re.M)


class RecordInvalid(ValueError):
    pass


def _json(path: Path):
    try:
        return json.loads(path.read_text("utf-8")) if path.is_file() and not path.is_symlink() else None
    except (OSError, ValueError):
        return None


def _state(c: dict) -> str:
    return c["state"] + ("." + c["variant"] if c.get("variant") else "")


def _expected(c: dict) -> str:
    return f"{c['expected']} ± {c['tolerance_px']}" if c["kind"] == "BOX" else str(c["expected"])


def design_rule(fixture: Path) -> str:
    """The ficha's rule every visual value answers to (category DESIGN)."""
    rows = (_json(fixture / "direct_rules.json") or {}).get("linked_rules") or []
    codes = [r.get("code") for r in rows if isinstance(r, dict) and r.get("categoria") == "DESIGN"
             and r.get("status") == "VIGENTE"]
    if len(codes) != 1 or not RULE.fullmatch(str(codes[0])):
        raise RecordInvalid("UX_REVIEW_DESIGN_RULE_UNRESOLVED:" + fixture.name)
    return codes[0]


def closure_ledger(root: Path, request: str) -> dict:
    """The closure visual ledger that made T48 open the review of ``request``."""
    from pilot.config.project_config import storage_path
    try:
        ledger = visual_closure.from_state(_json(storage_path("requests_root", request, root=Path(root))
                                                 / "state.json"))
    except ValueError:
        ledger = None
    if ledger is None or ledger["request"] != request:
        raise RecordInvalid("UX_REVIEW_LEDGER_ABSENT:" + request)
    return ledger


def _lines(rows: list[tuple[dict, str]]) -> list[str]:
    """One line per element, property and pair of values, with where it happens."""
    where: dict[tuple, dict] = {}
    for c, observed in rows:
        name = c["element"] + (":" + c["part"] if c.get("part") else "")
        spot = where.setdefault((name, c["property"], _expected(c), observed), {})
        spot.setdefault(c["theme"], []).append(c["viewport"])
    return [f"{name} {prop}: esperado {expected}, medido {observed} ("
            + "; ".join(f"{theme} en {', '.join(sizes)}" for theme, sizes in spot.items()) + ")"
            for (name, prop, expected, observed), spot in where.items()]


def findings(record: dict, spec: dict) -> list[dict]:
    """The findings of a record, derived only from it and from the spec."""
    by_id = {c["id"]: c for c in spec["criteria"]}
    groups: dict[tuple[str, str], list] = {}
    for row in record["differences"]:
        c = by_id[row["id"]]
        groups.setdefault((c["requirement"], _state(c)), []).append((c, row["observed"]))
    source = f"analysis/fixtures/{record['fixture']}/{visual_spec.SPEC_FILE}"
    base = {"status": "CONFIRMED", "code": "RULE:" + record["rule_code"],
            "location": {"file": record["file"], "function": None, "start_line": None, "end_line": None,
                         "commit": record["merge_sha"]}}
    out = []
    for (requirement, state), rows in sorted(groups.items()):
        name, lines = requirement.split("-VR-", 1)[1], _lines(rows)
        more = len(lines) - TEXT_LINES
        out.append({
            "id": f"{visual_defects.PREFIX}{name}-{state.replace('.', '-')}", "kind": "DEFECT", **base,
            "requirement": requirement, "state": state, "criteria": [c["id"] for c, _ in rows],
            "defect": f"La revisión UX midió {len(rows)} criterios distintos de la especificación visual en "
                      f"{requirement}, estado {state}. " + ". ".join(lines[:TEXT_LINES]) + "."
                      + (f" Y {more} valores más: compara todo ese requisito con la especificación." if more > 0 else ""),
            "expected": {"behavior": f"En {requirement}, estado {state}, cada valor es el de la especificación visual "
                                     "vigente de la ficha; si cambió después de esta revisión, manda la vigente.",
                         "contract_refs": [source]},
            "correction": {"targets": [record["file"]], "proposed_only": True},
            "positive_test": {"description": f"Medir en la página, en el estado {state}, los criterios "
                                             f"{rows[0][0]['id']} a {rows[-1][0]['id']} de la lista: difieren."},
            "negative_test": {"description": "Los criterios que la revisión no lista se cumplen: no los cambies."}})
    alone = unexplained(record["captures"], {f"{c['viewport']}:{c['theme']}:{state}"
                                             for (_, state), rows in groups.items() for c, _ in rows})
    if alone:
        ratios = [r["different_pixels"] for r in alone]
        out.append({
            "id": visual_defects.PREFIX + "CAPTURES", "kind": "OBSERVATION", **base,
            "defect": f"{len(alone)} capturas difieren del prototipo entre {min(ratios):.2%} y {max(ratios):.2%} "
                      "aunque todos sus criterios se cumplen. La revisión no dice en qué parte de la pantalla."})
    return out


def unexplained(captures: list[dict], explained: set[str]) -> list[dict]:
    return [r for r in captures if r["differs"] and r["layout"] not in explained]


def from_markdown(text: str) -> dict:
    """The differences and captures of a published ``ux_review.markdown``."""
    verdict = re.search(r"^Veredicto: \*\*(MATCHES|DIFFERS)\*\*$", text, re.M)
    if verdict is None:
        raise RecordInvalid("UX_REVIEW_MARKDOWN_INVALID")
    rows = [m.groupdict() for m in ROW.finditer(text)]
    if len(rows) >= MARKDOWN_ROWS:
        raise RecordInvalid("UX_REVIEW_MARKDOWN_TRUNCATED")
    return {"verdict": verdict.group(1), "differences": rows,
            "captures": [{"layout": m["layout"], "different_pixels": round(float(m["ratio"]) / 100, 4),
                          "differs": m["differs"] == "sí"} for m in CAPTURE.finditer(text)]}


def _same(c: dict, row: dict) -> bool:
    """The reported row is the criterion the spec has under that id."""
    return (all(row.get(k) == c[k] for k in ("element", "viewport", "theme", "property"))
            and row.get("state") == _state(c) and str(row.get("expected")) == _expected(c))


def build_record(root: Path, request: str, review: dict, merge_sha: str | None = None) -> dict:
    """The record of a review of ``request`` (ux_review.report or from_markdown)."""
    root = Path(root)
    if not REQUEST.fullmatch(request or "") or review.get("request", request) != request:
        raise RecordInvalid("UX_REVIEW_REQUEST_MISMATCH")
    ledger = closure_ledger(root, request)
    fixture = root / "analysis/fixtures" / ledger["fixture"]
    spec = visual_spec.load(fixture / visual_spec.SPEC_FILE)
    sha = visual_spec.spec_sha256(spec)
    if sha != ledger["spec_sha256"] or review.get("spec_sha256", sha) != sha:
        raise RecordInvalid("UX_REVIEW_SPEC_CHANGED")
    by_id = {c["id"]: c for c in spec["criteria"]}
    differences, seen = [], set()
    for row in review["differences"]:
        c = by_id.get(row["id"])
        if c is None or row["id"] in seen or not _same(c, row):
            raise RecordInvalid("UX_REVIEW_CRITERION_MISMATCH:" + str(row["id"])[:80])
        seen.add(row["id"])
        observed = str(row["observed"])
        differences.append({"id": row["id"], "observed": observed if OBSERVED.fullmatch(observed)
                            else "un valor que no se copia"})
    from pilot.orchestrator.frontend_routes import page_path
    record = {"schema_version": VERSION, "request": request, "fixture": ledger["fixture"], "screen": spec["screen"],
              "spec_version": spec["spec_version"], "spec_sha256": sha,
              "merge_sha": merge_sha or review.get("merge_sha"), "rule_code": design_rule(fixture),
              "file": page_path(spec["route"]), "verdict": review["verdict"], "differences": differences,
              "captures": [{k: r[k] for k in ("layout", "different_pixels", "differs")} for r in review["captures"]]}
    record["findings"] = findings(record, spec)
    problem = invalid(record)
    if problem:
        raise RecordInvalid("UX_REVIEW_RECORD_INVALID:" + problem)
    if not (root / record["file"]).is_file():
        raise RecordInvalid("UX_REVIEW_PAGE_ABSENT:" + record["file"])
    return record


def invalid(record) -> str | None:
    """What is wrong with the form of a record, or None."""
    if not isinstance(record, dict) or set(record) != KEYS or record["schema_version"] != VERSION:
        return "KEYS"
    if (not REQUEST.fullmatch(str(record["request"])) or not visual_defects.FIXTURE.fullmatch(str(record["fixture"]))
            or not RULE.fullmatch(str(record["rule_code"])) or not visual_closure.SHA.fullmatch(str(record["spec_sha256"]))
            or record["merge_sha"] is not None and not SHA40.fullmatch(str(record["merge_sha"]))):
        return "IDENTITY"
    if (not isinstance(record["differences"], list) or not isinstance(record["findings"], list) or any(
            not isinstance(r, dict) or set(r) != {"id", "observed"} or not isinstance(r["id"], str)
            or not isinstance(r["observed"], str) or not OBSERVED.fullmatch(r["observed"])
            for r in record["differences"])):
        return "DIFFERENCES"
    if not isinstance(record["captures"], list) or any(
            not isinstance(r, dict) or set(r) != {"layout", "different_pixels", "differs"}
            or not LAYOUT.fullmatch(str(r["layout"])) or type(r["differs"]) is not bool
            or not isinstance(r["different_pixels"], (int, float)) or not 0 <= r["different_pixels"] <= 1
            for r in record["captures"]):
        return "CAPTURES"
    differs = bool(record["differences"]) or any(r["differs"] for r in record["captures"])
    if record["verdict"] != ("DIFFERS" if differs else "MATCHES"):
        return "VERDICT"
    if any(not visual_defects.is_visual(f"{record['request']}:{f.get('id')}") if isinstance(f, dict) else True
           for f in record["findings"]):
        return "FINDING_ID"
    return "UNSAFE" if visual_spec.public_safety(record) else None


def problems(root: Path) -> list[str]:
    """Every record of the tree: its form, its request and, while the ficha
    keeps the spec that was reviewed, that its findings are the derived ones."""
    root, out = Path(root), []
    for path in sorted((root / visual_defects.FOLDER).glob("*")):
        rel = path.relative_to(root).as_posix()
        if path.name == "README.md":
            continue
        record = _json(path)
        why = "NAME" if not visual_defects.PATH.fullmatch(rel) else invalid(record)
        if why is None and record["request"] != path.stem:
            why = "REQUEST"
        if why is None:
            try:
                ledger = closure_ledger(root, record["request"])
                if (ledger["fixture"], ledger["spec_sha256"]) != (record["fixture"], record["spec_sha256"]):
                    why = "LEDGER"
                spec = visual_spec.load(root / "analysis/fixtures" / record["fixture"] / visual_spec.SPEC_FILE)
                if why is None and visual_spec.spec_sha256(spec) == record["spec_sha256"] \
                        and record["findings"] != findings(record, spec):
                    why = "FINDINGS"
            except RecordInvalid:
                why = "LEDGER"
            except (OSError, ValueError, KeyError):
                why = "SPEC"
        if why:
            out.append(f"UX_REVIEW_RECORD_INVALID:{rel}:{why}")
    return out


def text(record: dict) -> str:
    return json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("build", "check"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--request")
    parser.add_argument("--merge-sha")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--review", type=Path, help="ux_review --out")
    source.add_argument("--markdown", type=Path, help="the published report")
    a = parser.parse_args(argv)
    root = a.root.resolve()
    if a.action == "check":
        found = problems(root)
        print("\n".join(found) or "UX_REVIEW_RECORDS_OK")
        return 1 if found else 0
    if not a.request or not (a.review or a.markdown):
        parser.error("build needs --request and --review or --markdown")
    try:
        review = (json.loads(a.review.read_text("utf-8")) if a.review
                  else from_markdown(a.markdown.read_text("utf-8")))
        record = build_record(root, a.request, review, a.merge_sha)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc) if isinstance(exc, RecordInvalid) else "UX_REVIEW_RECORD_FAILED:" + type(exc).__name__)
        return 1
    target = root / visual_defects.record_path(a.request)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text(record), encoding="utf-8")
    kinds = [f["kind"] for f in record["findings"]]
    print(f"UX_REVIEW_RECORDED:{visual_defects.record_path(a.request)}:defects={kinds.count('DEFECT')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
