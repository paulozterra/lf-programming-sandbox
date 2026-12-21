"""CHG-1006: the visual tests of a screen in its FRONTEND lots.

The UX routine's PR writes, in the ficha, ``visual_spec.json`` and
``visual_tests.json`` (the visible suite ``visual_tests.generate`` derives
from the spec's GATE criteria; CI checks they agree, ``visual_tests
--check-fichas``). A FRONTEND lot of that screen then gets:

* every case of the suite, compact, in its ``especificacion_visual.json``
  (CHG-1061; CHG-1006 listed the suite file itself in the context: the same
  cases, about twice the bytes), so GPT sees them, with the screen size and
  the theme, from the first attempt; the file stays in the workspace, and
* one more acceptance command, ``frontend-visual-suite``: the pinned
  ``playwright_gate.py --suite-file <ficha>/visual_tests.json
  --mutation-check``, which measures the real page (box sizes and computed
  styles per screen size and theme). The precheck and the visible feedback
  run the same commands.

Only when the stage is ENFORCED for the request (CHG-1061:
``ux_request.effective_mode``, a request created after
``enforced_for_requests_created_after``): in SHADOW and for requests created
before the cut, ``binding`` is None and every template is byte for byte what
it was (CP3.6 regenerates pending lots with the same answer).
"""
from __future__ import annotations

import json
from pathlib import Path

from pilot.ux import ux_request, visual_spec, visual_tests

COMMAND = "frontend-visual-suite"
GATE = "pilot/worker_v08/playwright_gate.py"


def request_date(root: Path, run: str) -> str | None:
    from pilot.config.project_config import storage_path
    meta = storage_path("requests_root", root=Path(root)) / run / "request_meta.json"
    try:
        value = json.loads(meta.read_text("utf-8")).get("date") if meta.is_file() else None
    except (OSError, ValueError):
        return None
    return value if isinstance(value, str) else None


def binding(root: Path, run: str, cfg: dict | None = None) -> dict | None:
    """{"fixture", "path", "cases"} for the FRONTEND lots of ``run``, or None."""
    cfg = cfg or ux_request.config()
    # CHG-1061: only a request whose stage is ENFORCED (created after the cut),
    # never one the stage calls LEGACY (applies_to_requests_created_after).
    created = request_date(root, run)
    legacy = cfg.get("applies_to_requests_created_after")
    if legacy and (not created or created <= str(legacy)):
        return None
    if ux_request.effective_mode(cfg, created) != "ENFORCED":
        return None
    from pilot.config.project_config import storage_path
    from analysis.host.request_catalog import resolve
    request = storage_path("requests_root", root=Path(root)) / run / "request.md"
    _, source = resolve(Path(root), request.read_bytes())
    contract = json.loads((source / "screen_contract.json").read_text("utf-8")).get("contract") or {}
    if visual_spec.ficha_prototype(contract.get("visual")) is None:
        return None
    rel = visual_tests.ficha_suite_path(source.name)
    suite_file, spec_file = Path(root) / rel, source / "visual_spec.json"
    if not suite_file.is_file() or suite_file.is_symlink() or not spec_file.is_file():
        return None
    suite = visual_tests.generate(visual_spec.load(spec_file))
    if suite_file.read_text("utf-8") != visual_tests.suite_text(suite):
        raise visual_tests.VisualTestsBlocked("VISUAL_TESTS_STALE:" + source.name)
    return {"fixture": source.name, "path": rel, "cases": len(suite["cases"])}


def command(path: str, elements: list[str] | None = None,
            part_elements: list[str] | None = None) -> list[str]:
    """CHG-1047: a part of a lot split by component runs its components'
    cases (``--elements``; the last part runs the whole suite) and names its
    own (``--part-elements``). Without them, exactly the command of before."""
    argv = ["python3", GATE, "--suite-file", path, "--mutation-check"]
    if elements is not None:
        argv += ["--elements", ",".join(elements)]
    if part_elements is not None:
        argv += ["--part-elements", ",".join(part_elements)]
    return argv
