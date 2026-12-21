"""CHG-1009 (owner decision 16/12/2026, row 16): a FRONTEND lot that runs the
screen's visual suite also receives the derived visual spec in its context,
beside pantalla.json (especificacion_visual.json, business_context). Every
other lot (all of them today, SHADOW) keeps its context byte for byte. Request
data is read pinned to a main commit (CHG-0972); the spec comes from the
SYNTHETIC rehearsal measurements, never a real prototype."""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for entry in (str(ROOT), str(ROOT / "pilot/worker_v08")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import business_context as bc  # noqa: E402
from pilot import pinned_repo  # noqa: E402
from pilot.ux import derive_spec, visual_lot, visual_tests  # noqa: E402

MAIN = "b517648300625755d6a74a5014854651d11132f6"   # main once #1403 (CHG-1000) was integrated
RUN, TASK = "req-1364", "req1364frontend2"
FICHA = "analysis/fixtures/sbx_saly_login"
SUITE = FICHA + "/visual_tests.json"
SYNTH = ROOT / "pilot/ux/fixtures/synthetic_saly_login"
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": "a" * 64,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}
GATE = {"name": visual_lot.COMMAND,
        "argv": ["lf-python", "pilot/worker_v08/playwright_gate.py", "--suite-file", SUITE, "--mutation-check"],
        "timeout_seconds": 420, "max_output_bytes": 32000}


@pytest.fixture(scope="module")
def pinned(tmp_path_factory):
    """main's request data and fichas, plus a synthetic spec and its suite."""
    root = pinned_repo.checkout(tmp_path_factory.mktemp("main") / "repo", MAIN,
                                (*pinned_repo.REQUEST_PATHS, "analysis/fixtures"))
    document = json.loads((root / FICHA / "screen_contract.json").read_text("utf-8"))
    document["contract"]["visual"]["prototype"] = dict(BLOCK)
    load = lambda name: json.loads((SYNTH / name).read_text("utf-8"))  # noqa: E731
    spec = derive_spec.derive(measurements=load("measurements.json"), annotations=load("annotations.json"),
                              contract=document["contract"], fixture="sbx_saly_login", prototype=BLOCK,
                              date="2026-12-16")
    (root / FICHA / "visual_spec.json").write_text(json.dumps(spec, indent=1) + "\n", "utf-8")
    (root / SUITE).write_text(visual_tests.suite_text(visual_tests.generate(spec)), "utf-8")
    return root


def _lot(root):
    lots = json.loads((root / f"pilot/runs/{RUN}/lots.json").read_text("utf-8"))
    lot = next(l for l in lots["lots"] if l["area"] == "FRONTEND")
    template = json.loads((root / f"pilot/runs/{RUN}/templates/{TASK}.task.json").read_text("utf-8"))
    return lot["requirement_ids"], template["task_spec"]


def _gated(task_spec):
    spec = copy.deepcopy(task_spec)
    spec["acceptance_commands"].append(dict(GATE))
    return spec   # CHG-1061: the suite file is no longer a context path


def test_every_lot_without_the_visual_suite_is_byte_identical(pinned):
    """SHADOW (today) and every BACKEND lot: the template adds nothing."""
    reqs, task_spec = _lot(pinned)
    before = bc.material(pinned, RUN, reqs, "FRONTEND")
    assert bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=task_spec) == before
    assert "especificacion_visual.json" not in before and "pantalla.json" in before
    assert bc.material(pinned, RUN, reqs, "BACKEND", task_spec=_gated(task_spec)) == \
        bc.material(pinned, RUN, reqs, "BACKEND")


def test_gated_frontend_lot_gets_the_spec_beside_pantalla(pinned):
    reqs, task_spec = _lot(pinned)
    before = bc.material(pinned, RUN, reqs, "FRONTEND")
    after = bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=_gated(task_spec))
    assert set(after) == set(before) | {"especificacion_visual.json"}
    assert {k: after[k] for k in before} == before                     # nothing else moves
    doc = json.loads(after["especificacion_visual.json"])
    raw = (pinned / FICHA / "visual_spec.json").read_bytes()
    spec = json.loads(raw)
    # CHG-1077: a spec derived today has states and FONT criteria: the V3 form
    # (the V2 form, byte for byte, for a suite without them: test_chg1077).
    assert doc["schema_version"] == "LF_LOT_VISUAL_SPEC_V3" and doc["area"] == "FRONTEND"
    assert doc["spec_sha256"] == hashlib.sha256(raw).hexdigest() and doc["suite_path"] == SUITE
    assert doc["spec"] == {k: v for k, v in spec.items() if k != "criteria"}  # verbatim, criteria in the suite
    assert doc["criteria_in_suite"] == len(spec["criteria"]) > 0
    assert {"composition", "scale", "components", "hooks", "assets", "requirements"} <= set(doc["spec"])
    assert len(after["especificacion_visual.json"]) <= bc.VISUAL_MAX_BYTES_V3
    # CHG-1061: every case of the suite, compact, with nothing left out.
    suite_raw = (pinned / SUITE).read_bytes()
    suite = json.loads(suite_raw)
    assert doc["suite_sha256"] == hashlib.sha256(suite_raw).hexdigest()
    assert doc["suite"]["path"] == {c["path"] for c in suite["cases"]}.pop()
    assert doc["suite"]["covers"] == suite["covers"] and doc["suite"]["cases"] == len(suite["cases"])
    compact = doc["suite"]
    flat = {compact["case_id_prefix"] + key: (selector, row)
            for selector, rows in compact["by_selector"].items() for key, row in rows.items()}
    assert len(flat) == len(suite["cases"])
    for case in suite["cases"]:
        selector, row = flat[case["id"]]
        attribute = "part" if ":" in selector else "el"
        assert case["selector"] == f'[data-sbx-{attribute}="{compact["hook_prefix"]}{selector}"]'
        assert (row.get("css"), row.get("box"), row.get("font")) == (case.get("css"), case.get("box"),
                                                                    case.get("font"))
        if "setup" in case:
            state = next(st for st, steps in compact["state_steps"].items()
                         if len(steps) == len(case["setup"]))
            assert state in case["id"].upper().replace("-", "_")
    assert b"\n  " not in after["especificacion_visual.json"]             # written compact


def test_budget_of_the_saly_login_frontend_lot(pinned):
    """The stored registration on main plus this material (spec and every case
    of the suite, CHG-1061) stays under the template's max_context_bytes."""
    reqs, task_spec = _lot(pinned)
    added = bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=_gated(task_spec))["especificacion_visual.json"]
    stored = sum(len(pinned_repo.show(p, MAIN)) for p in pinned_repo.files(f".lf/worker-context/{TASK}/", MAIN))
    assert stored + len(added) < task_spec["max_context_bytes"], (stored, len(added))


def test_missing_stale_or_unsafe_spec_fails_closed(pinned, tmp_path):
    reqs, task_spec = _lot(pinned)
    gated = _gated(task_spec)
    suite = pinned / SUITE
    original = suite.read_bytes()
    try:
        suite.write_bytes(original.replace(b'"cases"', b'"cases" ', 1))
        with pytest.raises(bc.BusinessContextBlocked, match="ESPECIFICACION_VISUAL_DESALINEADA"):
            bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=gated)
        suite.unlink()
        with pytest.raises(bc.BusinessContextBlocked, match="ESPECIFICACION_VISUAL_AUSENTE"):
            bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=gated)
    finally:
        suite.write_bytes(original)
    spec_file = pinned / FICHA / "visual_spec.json"
    kept = spec_file.read_bytes()
    try:
        spec = json.loads(kept)
        spec["requirements"][0]["title"] = "ver https://example.test/x"
        spec_file.write_text(json.dumps(spec), "utf-8")
        with pytest.raises(bc.BusinessContextBlocked, match="ESPECIFICACION_VISUAL_INVALIDA"):
            bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=gated)
    finally:
        spec_file.write_bytes(kept)
    with pytest.raises(bc.BusinessContextBlocked, match="ESPECIFICACION_VISUAL_INVALIDA"):
        bc.material(pinned, RUN, reqs, "FRONTEND", task_spec=["not", "a", "spec"])


def test_registration_passes_the_template_and_keeps_scopes():
    """register() hands its task_spec to business_context; the new file is a
    generated context file like pantalla.json: context and protected, never a
    write path (CONTEXT_WRITE_SCOPE_OVERLAP), and in the receipt's hashes."""
    import register_task_context as rtc
    source = inspect.getsource(rtc.register)
    assert "business_material(root, slug, list(requirement_ids), area, task_spec=spec)" in source
    assert 'paths = [f".lf/worker-context/{task_name}/{x}" for x in names]' in source
    assert "names.extend(sorted(business))" in source and "protected.append(p)" in source
    assert '**{k: digest(v) for k, v in sorted(business.items())}' in source
