"""CHG-1006: the visual tests of a screen in its FRONTEND lots.

The UX routine's PR writes, in the ficha, ``visual_spec.json`` and
``visual_tests.json`` (the visible suite ``visual_tests.generate`` derives
from the spec's GATE criteria; CI checks they agree, ``visual_tests
--check-fichas``). A FRONTEND lot of that screen then gets:

* the suite in its context (GPT sees the cases, with the screen size and the
  theme in each case id, from the first attempt), and
* one more acceptance command, ``frontend-visual-suite``: the pinned
  ``playwright_gate.py --suite-file <ficha>/visual_tests.json
  --mutation-check``, which measures the real page (box sizes and computed
  styles per screen size and theme). The precheck and the visible feedback
  run the same commands.

Only when the stage is ENFORCED and the request was created after
``applies_to_requests_created_after``: in SHADOW (today) and for requests
created before the cutoff, ``binding`` is None and every template is byte
for byte what it was (CP3.6 regenerates pending lots with the same
answer). With ENFORCED and no cutoff, nothing is added either: the owner
sets both together.
"""
from __future__ import annotations

import json
from pathlib import Path

from pilot.ux import ux_request, visual_spec, visual_tests

COMMAND = "frontend-visual-suite"
GATE = "pilot/worker_v08/playwright_gate.py"


def _request_date(root: Path, run: str) -> str | None:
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
    cutoff = cfg.get("applies_to_requests_created_after")
    if cfg.get("mode") != "ENFORCED" or not cutoff:
        return None
    created = _request_date(root, run)
    if not created or created <= str(cutoff):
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


def command(path: str) -> list[str]:
    return ["python3", GATE, "--suite-file", path, "--mutation-check"]
