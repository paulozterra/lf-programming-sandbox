"""CHG-1000 (owner decision 16/12/2026): the UX reviewer as a stage of the route.

Offline tests of the pieces built before the ledger cuts 2 and 3 enter main:
the visual spec format (SBX_VISUAL_SPEC_V1), the encrypted prototype store, the
visible-test generator and its gate keys, the applicability rule and the
policy of the UX routine's PR. The ficha is read pinned to a main commit
(CHG-0972); the measurements are the stored ones of the SYNTHETIC rehearsal
page (pilot/ux/fixtures/synthetic_saly_login), never a real prototype.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.ux import derive_spec, prototype_store, ux_policy, ux_request, visual_spec, visual_tests
from pilot.worker_v08 import playwright_gate as gate

ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).resolve().parent / "fixtures/synthetic_saly_login"
MAIN_EDBDA5E = "edbda5e41222b31ad7725f6098d3856c55d0dd40"  # main once #1399 was integrated
FICHA = "analysis/fixtures/sbx_saly_login/screen_contract.json"
SHA = "a" * 64
BLOCK = {"ref": "pilot/prototypes/sbx_saly_login.prototype.tar.age", "content_sha256": SHA,
         "ciphertext_sha256": "b" * 64, "bundle": "SBX_PROTOTYPE_BUNDLE_V1"}


def _main_sha() -> str:
    return MAIN_EDBDA5E


@pytest.fixture(scope="module")
def ficha() -> dict:
    return pinned_repo.read_json(FICHA, _main_sha())["contract"]


@pytest.fixture()
def contract(ficha) -> dict:
    c = copy.deepcopy(ficha)
    c["visual"]["prototype"] = dict(BLOCK)
    return c


def _load(name):
    return json.loads((FIX / name).read_text("utf-8"))


@pytest.fixture()
def spec(contract) -> dict:
    return derive_spec.derive(measurements=_load("measurements.json"), annotations=_load("annotations.json"),
                              contract=contract, fixture="sbx_saly_login", prototype=BLOCK, date="2026-12-16")


# --- SBX_VISUAL_SPEC_V1 ----------------------------------------------------------

def test_derived_spec_is_valid_complete_and_public_safe(spec, contract):
    assert visual_spec.validate(spec) == []
    assert visual_spec.completeness(spec, contract) == []
    assert visual_spec.public_safety(spec) == []
    assert {(c["viewport"], c["theme"]) for c in spec["composition"]} == {
        (v, t) for v in ("DESKTOP", "TABLET", "MOBILE") for t in ("LIGHT", "DARK")}


def test_spec_carries_what_the_live_test_found_missing(spec):
    """Card ~420 useful px (500 with its padding) and radius 24, headline 44,
    heading 32, button 52 with text 16 and radius 14, horizontal logo, dialog
    centered, background photo with veil (pending asset with fallback)."""
    def crit(element, prop, vp="DESKTOP", theme="LIGHT", state="DEFAULT"):
        rows = [c["expected"] for c in spec["criteria"] if c["element"] == "SBX-SALY-LOGIN-EL-" + element
                and c["property"] == prop and c["viewport"] == vp and c["theme"] == theme and c["state"] == state]
        assert len(rows) == 1, (element, prop)
        return rows[0]
    assert crit("LAYOUT", "width") == 500 and crit("LAYOUT", "border-radius") == "24px"
    assert crit("EMAIL", "width") == 420
    assert crit("BRAND-COPY", "font-size") == "44px" and crit("HEADING", "font-size") == "32px"
    assert (crit("SUBMIT", "height"), crit("SUBMIT", "font-size"), crit("SUBMIT", "border-radius")) == \
        (52, "16px", "14px")
    assert crit("LOGO", "width") == 107 and crit("LOGO", "height") == 40   # wide logo, not the 2-line one
    assert crit("ERROR-DIALOG", "x", state="GENERAL_ERROR") == (1440 - 400) // 2
    regions = {r["region"]: r for r in spec["composition"][0]["regions"]}
    assert regions["BACKGROUND"]["background"] == "SBX-SALY-ASSET-LOGIN-BG" and "VEIL" in regions
    pending = [a for a in spec["assets"] if a["approval"] == "PENDING_OWNER"]
    assert [a["code"] for a in pending] == ["SBX-SALY-ASSET-LOGIN-BG"] and pending[0]["fallback"]


@pytest.mark.parametrize("mutate, code", [
    (lambda s: s["components"][0].__setitem__("text", "Ingresar"), "SPEC_UNSAFE_KEY"),
    (lambda s: s["requirements"][0].__setitem__("title", "ver https://example.test/x"), "SPEC_UNSAFE_VALUE"),
    (lambda s: s["requirements"][0].__setitem__("title", "x" * 201), "SPEC_UNSAFE_TEXT_LENGTH"),
    (lambda s: s["assets"][0].pop("approval_ref"), "SPEC_ASSET_APPROVED_WITHOUT_REF"),
    # CHG-1053 (owner, 17/12/2026): no asset without its file; only an extracted one waits for the owner.
    (lambda s: s["assets"][1].pop("path"), "SPEC_ASSET_WITHOUT_FILE"),
    (lambda s: s["assets"][1].__setitem__("path", "frontend/public/brand/saly/sbx-saly-login-bg.svg"),
     "SPEC_ASSET_WITHOUT_FILE"),
    (lambda s: s["assets"][1].__setitem__("origin", "REPO"), "SPEC_ASSET_PENDING_NOT_EXTRACTED"),
    (lambda s: s["assets"][0].__setitem__("origin", "CDN"), "SPEC_ASSET_ORIGIN"),
    (lambda s: s["criteria"][0].__setitem__("state", "HOVER"), "SPEC_CRITERION_GATE_STATE"),
    (lambda s: s["criteria"][[c["kind"] for c in s["criteria"]].index("CSS")].__setitem__("tolerance_px", 1),
     "SPEC_CRITERION_CSS"),
    (lambda s: s["prototype"].__setitem__("ref", "pilot/holdouts/x.oracle.json.age"), "SPEC_PROTOTYPE"),
    (lambda s: s.__setitem__("screenshot", "x"), "SPEC_KEYS_UNKNOWN"),
])
def test_invalid_or_unsafe_specs_are_rejected(spec, mutate, code):
    mutate(spec)
    assert any(e.startswith(code) for e in visual_spec.validate(spec)), visual_spec.validate(spec)


def test_completeness_gaps(spec, contract, ficha):
    assert visual_spec.completeness(None, ficha) == []          # no prototype: the stage does not apply
    assert visual_spec.completeness(None, contract) == ["VISUAL_SPEC_MISSING"]
    stale = copy.deepcopy(contract)
    stale["visual"]["prototype"]["content_sha256"] = "c" * 64
    assert "VISUAL_SPEC_STALE:PROTOTYPE_FINGERPRINT" in visual_spec.completeness(spec, stale)
    partial = copy.deepcopy(spec)
    partial["composition"] = [c for c in partial["composition"] if c["theme"] == "LIGHT"]
    for region in partial["composition"][0]["regions"]:
        region["elements"] = [e for e in region["elements"] if e != "SBX-SALY-LOGIN-EL-SUPPORT"]
    gaps = visual_spec.completeness(partial, contract)
    assert "VISUAL_SPEC_COMPOSITION_MISSING:DESKTOP:DARK" in gaps
    assert "VISUAL_SPEC_ELEMENT_UNCOVERED:SBX-SALY-LOGIN-EL-SUPPORT" not in gaps  # still placed in other layouts
    nobg = copy.deepcopy(spec)
    nobg["assets"][1].pop("fallback")           # CHG-1053: the file is in the PR, a fallback is optional
    assert not [g for g in visual_spec.completeness(nobg, contract) if "ASSET" in g]


def test_leak_check_flags_prototype_prose_but_not_measures(spec):
    texts = derive_spec.prototype_texts(FIX / "prototype")
    assert visual_spec.leaks(spec, texts) == []
    leaky = copy.deepcopy(spec)
    leaky["components"][3]["states"][1]["description"] = \
        "No pudimos validar tus datos (texto secreto del prototipo)."
    assert visual_spec.leaks(leaky, texts) == ["SPEC_PROTOTYPE_TEXT_COPIED:/components/3/states/1/description"]
    assert not any("font-size" in t for t in texts)              # css of <style> is not prose


def test_requirements_and_content_fingerprints(spec):
    reqs = visual_spec.requirements(spec)
    assert [r["id"] for r in reqs] == ["REQ-SBX-SALY-LOGIN-VR-" + x
                                       for x in ("CARD", "TYPE", "CONTROLS", "BRAND", "DIALOG")]
    assert all(r["area"] == "FRONTEND" and len(r["content_sha256"]) == 64 for r in reqs)
    assert visual_spec.requirements(copy.deepcopy(spec)) == reqs                 # deterministic
    renumbered = copy.deepcopy(spec)
    for c in renumbered["criteria"]:
        c["id"] = c["id"].replace("-VC-0", "-VC-9")
    assert visual_spec.changed_requirements(spec, renumbered)["changed"] == []   # ids are not content
    bigger = copy.deepcopy(spec)
    for c in bigger["criteria"]:
        if c["element"].endswith("-EL-SUBMIT") and c["property"] == "height":
            c["expected"] = 56
    assert visual_spec.changed_requirements(spec, bigger) == {
        "unchanged": ["SBX-SALY-LOGIN-VR-CARD", "SBX-SALY-LOGIN-VR-TYPE", "SBX-SALY-LOGIN-VR-BRAND",
                      "SBX-SALY-LOGIN-VR-DIALOG"],
        "changed": ["SBX-SALY-LOGIN-VR-CONTROLS"], "new": [], "removed": []}
    assert visual_spec.changed_requirements(None, spec)["new"] == [r["requirement_code"] for r in reqs]


# --- visible tests ----------------------------------------------------------------

def test_generated_suite_is_accepted_by_the_visible_gate(spec):
    suite = visual_tests.generate(spec)
    # CHG-1077: 48 default cases, plus the open dialog (6 viewport x theme)
    # reached with the spec's setup: it is GATE now, nothing is left to REVIEW.
    assert len(suite["cases"]) == 54 and len({c["id"] for c in suite["cases"]}) == 54
    for case in suite["cases"]:
        assert gate.check_case(case) is case
        assert case["selector"].startswith('[data-sbx-el="SBX-SALY-LOGIN-EL-')
        assert case["color_scheme"] in ("light", "dark") and case["path"] == "/saly-login"
        assert case["derived_from"].startswith("visual_spec SBX-SALY-LOGIN v1: VC-")
    assert suite["covers"] == ["REQ-SBX-SALY-LOGIN-VR-" + x for x in ("BRAND", "CARD", "CONTROLS", "DIALOG", "TYPE")]
    card = next(c for c in suite["cases"] if c["id"] == "ux-sbx-saly-login-desktop-light-layout")
    assert card["box"] == {"width": 500, "x": 470, "tolerance_px": 4}
    assert card["css"]["border-radius"] == "24px"
    dialog = [c for c in suite["cases"] if "setup" in c]
    assert len(dialog) == 6 and all(c["selector"].endswith('ERROR-DIALOG"]') for c in dialog)
    assert dialog[0]["setup"] == [{"click": '[data-sbx-el="SBX-SALY-LOGIN-EL-SUBMIT"]'},
                                  {"wait": '[data-sbx-el="SBX-SALY-LOGIN-EL-ERROR-DIALOG"]'}]
    assert visual_tests.review_items(spec) == []
    assert visual_tests.suite_path(spec) == "frontend/visible-tests/ux-sbx-saly-login.json"


def test_contradictory_criteria_block_generation(spec):
    first = next(c for c in spec["criteria"] if c["check"] == "GATE" and c["kind"] == "CSS")
    spec["criteria"].append({**first, "id": "SBX-SALY-LOGIN-VC-9999", "expected": "999px"})
    with pytest.raises(visual_tests.VisualTestsBlocked, match="VISUAL_TEST_CONTRADICTION"):
        visual_tests.generate(spec)


def test_gate_color_scheme_and_position_keys():
    base = {"id": "c", "selector": "#x", "box": {"x": -12, "y": 40, "width": 10, "tolerance_px": 2}}
    for scheme in ("light", "dark"):
        assert gate.check_case({**base, "color_scheme": scheme})
    with pytest.raises(gate.BrowserBlocked, match="BROWSER_CASE_INVALID"):
        gate.check_case({**base, "color_scheme": "sepia"})
    with pytest.raises(gate.BrowserBlocked, match="BROWSER_CASE_INVALID"):
        gate.check_case({**base, "box": {"x": 20000}})
    found = gate.mutations(base)
    assert {"translate": ["120px", "-120px"]} in found and {"translate": ["0px 120px", "0px -120px"]} in found

    class Page:
        def __init__(self):
            self.calls = []

        def emulate_media(self, **kw):
            self.calls.append(kw["color_scheme"])
    page = Page()
    gate._color_scheme(page, {"id": "a"})              # a suite without color_scheme: no call at all
    assert page.calls == []
    gate._color_scheme(page, {"color_scheme": "dark"})
    gate._color_scheme(page, {"color_scheme": "dark"})
    gate._color_scheme(page, {"id": "b"})               # back to the default for a case without it
    assert page.calls == ["dark", "light"]


# CHG-1057: main just before #1403 (CHG-1000) was integrated. The suites that
# existed then are read from this commit, never from the live repository: a
# later suite (for example GPT's characterization of a screen with light and
# dark themes, req-1426) may use color_scheme or box x/y, and that is legitimate.
PRE_CHG1000 = "106fc53827037a749683dc8a2324a5a73aeaf203"


def _gate_at(sha: str, tmp_path: Path, monkeypatch):
    """playwright_gate.py as it was at ``sha``, loaded under its own name."""
    import importlib.util
    import sys
    source = tmp_path / "gate_at" / "pilot/worker_v08/playwright_gate.py"
    source.parent.mkdir(parents=True)
    source.write_bytes(pinned_repo.show("pilot/worker_v08/playwright_gate.py", sha))
    monkeypatch.setattr(sys, "path", list(sys.path))       # its header prepends its own root
    spec = importlib.util.spec_from_file_location("playwright_gate_pre_chg1000", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_suites_from_before_chg1000_behave_as_before(tmp_path, monkeypatch):
    """CHG-1000 added color_scheme and box x/y as optional keys. The suites of
    the repository before it load to the same cases with the gate of that
    commit and with today's, use none of the new keys, and make no
    color-scheme call: their behaviour is unchanged."""
    paths = [p for p in pinned_repo.files("frontend/visible-tests/", PRE_CHG1000) if p.endswith(".json")]
    assert paths
    root = tmp_path / "repo"
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes(pinned_repo.show(path, PRE_CHG1000))
    cases = gate.load_suite(root, "frontend/visible-tests")
    old = _gate_at(PRE_CHG1000, tmp_path, monkeypatch)
    assert cases and cases == old.load_suite(root, "frontend/visible-tests")
    assert not any("color_scheme" in c or {"x", "y"} & set(c.get("box", {})) for c in cases)

    class Page:
        def __init__(self):
            self.calls = []

        def emulate_media(self, **kw):
            self.calls.append(kw)
    page = Page()
    for case in cases:
        gate._color_scheme(page, case)
    assert page.calls == []


def test_a_later_suite_may_use_the_new_keys(tmp_path):
    """The legitimate case that the old test refused (req-1426): a visible suite
    with light and dark themes and positions loads and is checked as any other."""
    root = tmp_path / "repo"
    (root / "frontend/visible-tests").mkdir(parents=True)
    (root / "frontend/visible-tests/sol-themes.json").write_text(json.dumps({"cases": [
        {"id": "dark", "path": "/", "selector": "main", "color_scheme": "dark", "box": {"x": 0, "y": 0}},
        {"id": "light", "path": "/", "selector": "main", "color_scheme": "light", "count": 1}]}))
    cases = gate.load_suite(root, "frontend/visible-tests")
    assert [c["color_scheme"] for c in cases] == ["dark", "light"]


# --- encrypted prototype store -----------------------------------------------------

def _age_ready() -> bool:
    if not shutil.which("age") or not shutil.which("age-keygen"):
        return False
    try:
        prototype_store.require_age()
    except prototype_store.PrototypeBlocked:
        return False
    return True


needs_age = pytest.mark.skipif(not _age_ready(), reason="age >= 1.3 not installed (CHG-1005)")


def _keypair(tmp_path):
    """A throwaway post-quantum key for the test only (CHG-1005), in tmp_path."""
    key = tmp_path / "k.key"
    done = subprocess.run(["age-keygen", "-pq", "-o", str(key)], capture_output=True, text=True, check=True)
    pub = [x.split(": ", 1)[1] for x in done.stderr.splitlines() if x.startswith("Public key: ")][0]
    return key, pub


@needs_age
def test_register_verify_decrypt_roundtrip(tmp_path):
    root, outside = tmp_path / "repo", tmp_path / "outside"
    (root / "pilot/prototypes").mkdir(parents=True)
    fixture_dir = root / "analysis/fixtures/sbx_demo"
    fixture_dir.mkdir(parents=True)
    key, pub = _keypair(tmp_path)
    (root / prototype_store.RECIPIENT).write_text(pub + "\n")
    shutil.copytree(FIX / "prototype", outside)
    block = prototype_store.register(outside, "sbx_demo", root=root)
    assert block["ref"] == "pilot/prototypes/sbx_demo.prototype.tar.age"
    cipher = root / block["ref"]
    assert cipher.read_bytes().startswith(b"age-encryption.org/v1\n")
    assert b"Iniciar" not in cipher.read_bytes()
    (fixture_dir / "screen_contract.json").write_text(json.dumps({"contract": {"visual": {"prototype": block}}}))
    assert prototype_store.verify(root) == []
    again = prototype_store.register(outside, "sbx_demo", root=root)          # new ciphertext, same content
    assert again["content_sha256"] == block["content_sha256"] and again["ciphertext_sha256"] != \
        block["ciphertext_sha256"]
    assert prototype_store.verify(root) == ["PROTOTYPE_CIPHERTEXT_MISMATCH:sbx_demo"]
    (fixture_dir / "screen_contract.json").write_text(json.dumps({"contract": {"visual": {"prototype": again}}}))
    clear = prototype_store.decrypt(again["ref"], tmp_path / "clear", root=root, identity=key,
                                    expected_content_sha256=again["content_sha256"])
    assert (clear / "index.html").read_bytes() == (outside / "index.html").read_bytes()
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_CLEAR_INSIDE_REPOSITORY"):
        prototype_store.decrypt(again["ref"], root / "tmp", root=root, identity=key)
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_CLEAR_INSIDE_REPOSITORY"):
        prototype_store.register(root / "analysis", "sbx_demo", root=root)
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_FINGERPRINT_MISMATCH"):
        prototype_store.decrypt(again["ref"], tmp_path / "clear2", root=root, identity=key,
                                expected_content_sha256="0" * 64)
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_KEY_NOT_AVAILABLE"):
        prototype_store.decrypt(again["ref"], tmp_path / "clear3", root=root)
    (root / "pilot/prototypes/leak.html").write_text("<p>x</p>")
    (root / "pilot/prototypes/old.prototype.tar.age").write_bytes(b"age-encryption.org/v1\n")
    assert prototype_store.verify(root) == ["PROTOTYPE_STORE_UNEXPECTED_FILE:pilot/prototypes/leak.html",
                                            "PROTOTYPE_UNREFERENCED:pilot/prototypes/old.prototype.tar.age"]


def test_recipient_must_be_configured_by_the_owner(tmp_path):
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_RECIPIENT_NOT_CONFIGURED"):
        prototype_store.recipient(tmp_path)
    (tmp_path / "pilot/prototypes").mkdir(parents=True)
    (tmp_path / prototype_store.RECIPIENT).write_text("AGE-SECRET-KEY-1XXXX\n")
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_RECIPIENT_NOT_CONFIGURED"):
        prototype_store.recipient(tmp_path)
    # CHG-1005: a classic X25519 recipient is refused (post-quantum only).
    (tmp_path / prototype_store.RECIPIENT).write_text(
        "age1ql3z7hjy54pw3hyww5ayyfg7zqgvc7w3j2elw8zmrj2kg5sfn9aqmcac8p\n")
    with pytest.raises(prototype_store.PrototypeBlocked, match="NOT_POST_QUANTUM"):
        prototype_store.recipient(tmp_path)


def test_unsafe_bundles_are_refused(tmp_path):
    for name in ("../evil.html", "/abs.html", "a/./b.html"):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            info = tarfile.TarInfo(name)
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_PATH_INVALID"):
            prototype_store.unpack(buf.getvalue(), tmp_path / "out")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        link = tarfile.TarInfo("index.html")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_PATH_INVALID"):
        prototype_store.unpack(buf.getvalue(), tmp_path / "out2")
    folder = tmp_path / "noindex"
    folder.mkdir()
    (folder / "a.css").write_text("x")
    with pytest.raises(prototype_store.PrototypeBlocked, match="PROTOTYPE_BUNDLE_INVALID"):
        prototype_store.pack(folder)


def test_content_fingerprint_ignores_packing(tmp_path):
    folder = tmp_path / "p"
    shutil.copytree(FIX / "prototype", folder)
    first = prototype_store.content_sha256(folder)
    out = prototype_store.unpack(prototype_store.pack(folder), tmp_path / "again")
    assert prototype_store.content_sha256(out) == first
    assert prototype_store.pack(folder) == prototype_store.pack(out)          # deterministic tar
    (out / "index.html").write_text("<p>changed</p>")
    assert prototype_store.content_sha256(out) != first


def test_live_store_holds_nothing_in_clear():
    assert prototype_store.verify(ROOT) == []


# --- applicability (T7 will call it) ------------------------------------------------

def _cfg(mode="SHADOW", cutoff=None):
    cfg = ux_request.config()
    return {**cfg, "mode": mode, "applies_to_requests_created_after": cutoff}


def test_applicability_rule(spec, contract, ficha):
    d = lambda **kw: ux_request.decide(**{"request_kind": "IMPLEMENT", "areas": ["FRONTEND"],
                                          "contract": contract, "spec": None, "cfg": _cfg(), **kw})
    assert d(areas=["BACKEND", "DATA"])["reason"] == "SIN_AREA_FRONTEND"
    assert d(contract=ficha)["reason"] == "PANTALLA_SIN_PROTOTIPO"
    assert d(request_kind="MODIFY", touches_visual=False)["reason"] == "SOLO_COMPORTAMIENTO"
    shadow = d()
    assert (shadow["outcome"], shadow["reason"], shadow["gaps"], shadow["pauses"]) == \
        ("REQUIRED", "IMPLEMENTA_CON_PROTOTIPO", ["VISUAL_SPEC_MISSING"], False)
    # CHG-1061: ENFORCED only for a request created after the cut.
    assert d(cfg=_cfg("ENFORCED"), request_created_at="2026-12-18T09:00:00Z")["pauses"] is True
    assert d(cfg=_cfg("ENFORCED"), request_created_at="2026-12-17T05:50:41Z")["mode"] == "SHADOW"
    assert d(cfg=_cfg("ENFORCED"))["pauses"] is False
    assert d(request_kind="modifica", touches_visual=True)["reason"] == "MODIFICA_VISUAL"
    assert d(spec=spec)["outcome"] == "SATISFIED"
    moved = copy.deepcopy(contract)
    moved["visual"]["prototype"]["content_sha256"] = "d" * 64
    changed = d(spec=spec, contract=moved, request_kind="MODIFY", touches_visual=False)
    assert (changed["outcome"], changed["reason"], changed["notice"]) == ("REQUIRED", "PROTOTIPO_CAMBIO", None)
    # Owner, 16/12/2026: without a FRONTEND lot in the plan the stage never stops
    # the request; a changed prototype leaves a notice, an unchanged one nothing.
    no_front = d(spec=spec, contract=moved, areas=["BACKEND"], cfg=_cfg("ENFORCED"))
    assert (no_front["outcome"], no_front["reason"], no_front["pauses"], no_front["notice"]) == \
        ("NOT_APPLICABLE", "SIN_AREA_FRONTEND", False, ux_request.NOTICE_PROTOTYPE_NOT_BUILT)
    assert d(spec=spec, areas=["BACKEND"])["notice"] is None
    assert d(spec=None, contract=moved, areas=["BACKEND"])["notice"] is None
    assert d(spec=spec, contract=ficha, areas=["BACKEND"])["notice"] is None
    assert d(cfg=_cfg(cutoff="2026-12-20T00:00:00Z"), request_created_at="2026-12-16T10:00:00Z")["outcome"] \
        == "LEGACY"
    assert d(cfg=_cfg(cutoff="2026-12-20T00:00:00Z"), request_created_at="2026-12-21T10:00:00Z")["outcome"] \
        == "REQUIRED"
    with pytest.raises(ux_request.UxBlocked, match="UX_REQUEST_KIND_INVALID"):
        d(request_kind="DELETE")


def test_every_ficha_on_main_is_out_of_scope_today():
    """Rule 8: no ficha declares a prototype yet, so every request derives as on main."""
    for path in pinned_repo.files("analysis/fixtures/", _main_sha()):
        if path.endswith("/screen_contract.json"):
            contract = pinned_repo.read_json(path, _main_sha())["contract"]
            decision = ux_request.decide(request_kind="IMPLEMENT", areas=["FRONTEND"], contract=contract,
                                         spec=None, cfg=_cfg("ENFORCED"))
            assert decision["outcome"] == "NOT_APPLICABLE", path


def test_ux_request_issue_is_public_safe_and_verifiable(contract):
    decision = ux_request.decide(request_kind="IMPLEMENT", areas=["FRONTEND"], contract=contract, spec=None,
                                 cfg=_cfg())
    issue = ux_request.issue("req-1400", "sbx_saly_login", contract, decision, cfg=_cfg())
    assert issue["title"] == "UX_REQUEST: sbx_saly_login" and issue["labels"] == ["ux-request"]
    assert f"`{SHA}`" in issue["body"] and "LF_UX_REQUEST:req-1400:sbx_saly_login:" in issue["body"]

    class Api:
        def __init__(self, rows):
            self.rows = rows

        def pages(self, path, _):
            return self.rows
    row = {"number": 7, "state": "open", "user": {"login": "github-actions[bot]"}, "title": issue["title"],
           "labels": [{"name": "ux-request"}], "body": issue["body"]}
    assert ux_request.verify_issue(Api([row]), "req-1400", "sbx_saly_login", cfg=_cfg()) == 7
    for bad in ({**row, "user": {"login": "someone"}}, {**row, "body": "x"}):
        with pytest.raises(ux_request.UxBlocked, match="UX_REQUEST_UNVERIFIED"):
            ux_request.verify_issue(Api([bad]), "req-1400", "sbx_saly_login", cfg=_cfg())
    with pytest.raises(ux_request.UxBlocked, match="UX_REQUEST_NOT_REQUIRED"):
        ux_request.issue("req-1400", "sbx_saly_login", contract, {**decision, "outcome": "SATISFIED"}, cfg=_cfg())


# --- the UX routine's PR ------------------------------------------------------------

def test_ux_pr_paths():
    spec_path = "analysis/fixtures/sbx_saly_login/visual_spec.json"
    pin = "analysis/fixtures/sbx_saly_login/SOURCE_PIN.json"
    suite = "analysis/fixtures/sbx_saly_login/visual_tests.json"            # CHG-1006
    asset = "frontend/public/brand/saly/sbx-saly-login-bg.jpg"               # CHG-1053
    assert ux_policy.identity("lf/ux/sbx_saly_login", [spec_path, suite]) == "sbx_saly_login"
    assert ux_policy.identity("lf/ux/sbx_saly_login", [spec_path, suite, asset]) == "sbx_saly_login"
    for branch, paths in (("lf/ux/sbx_saly_login", [pin]),
                          ("lf/ux/sbx_saly_login", [spec_path, suite, pin]),   # CHG-1053: never the pin
                          ("lf/ux/sbx_saly_login", [spec_path, suite, "frontend/public/brand/saly/sbx-x.svg"]),
                          ("lf/ux/sbx_saly_login", [spec_path, suite, "frontend/src/app/saly-login/page.tsx"]),
                          ("lf/ux/sbx_saly_login", [spec_path, pin]),
                          ("lf/ux/sbx_saly_login", [suite, pin]),
                          ("lf/ux/sbx_saly_login", [spec_path, "pilot/prototypes/sbx_saly_login.prototype.tar.age"]),
                          ("lf/ux/sbx_saly_login", [spec_path, "frontend/public/brand/saly/bg.jpg"]),
                          ("lf/ux/sbx_other", [spec_path])):
        with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_PATH_NOT_ALLOWED"):
            ux_policy.identity(branch, paths)
    with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_INVALID"):
        ux_policy.identity("lf/exam/x", [spec_path])


def _pins(spec_bytes, ficha_pin):
    """CHG-1053: the UX PR leaves SOURCE_PIN.json as main has it."""
    return ficha_pin, copy.deepcopy(ficha_pin)


def _suite(raw: bytes) -> bytes:
    """CHG-1006: the visual suite the routine writes beside the spec."""
    return visual_tests.suite_text(visual_tests.generate(json.loads(raw))).encode("utf-8")


def test_ux_pr_integration_class(spec, contract):
    ficha_pin = pinned_repo.read_json("analysis/fixtures/sbx_saly_login/SOURCE_PIN.json", _main_sha())
    raw = json.dumps(spec).encode()
    base_pin, head_pin = _pins(raw, ficha_pin)
    owner = ux_policy.classify(fixture="sbx_saly_login", contract=contract, head_spec_bytes=raw, base_spec=None,
                               base_pin=base_pin, head_pin=head_pin, head_suite_bytes=_suite(raw))
    assert owner == {"integration": "OWNER_REQUIRED",
                     "owner_reasons": ["ACTIVO_NUEVO:IMAGE:SBX-SALY-ASSET-LOGIN-BG"]}
    auto_spec = copy.deepcopy(spec)
    auto_spec["assets"] = auto_spec["assets"][:1]                     # only the approved wide logo
    for layout in auto_spec["composition"]:
        for region in layout["regions"]:
            region.pop("background", None)
    raw = json.dumps(auto_spec).encode()
    base_pin, head_pin = _pins(raw, ficha_pin)
    assert ux_policy.classify(fixture="sbx_saly_login", contract=contract, head_spec_bytes=raw, base_spec=None,
                              base_pin=base_pin, head_pin=head_pin, head_suite_bytes=_suite(raw))["integration"] == "AUTO"
    with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_VISUAL_TESTS_MISSING"):
        ux_policy.classify(fixture="sbx_saly_login", contract=contract, head_spec_bytes=raw, base_spec=None)
    with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_VISUAL_TESTS_STALE"):
        ux_policy.classify(fixture="sbx_saly_login", contract=contract, head_spec_bytes=raw, base_spec=None,
                           head_suite_bytes=_suite(raw).replace(b'"cases"', b'"cases" ', 1))
    tampered = copy.deepcopy(head_pin)
    tampered["files"][0]["sha256"] = "0" * 64
    with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_PIN_CHANGED"):
        ux_policy.classify(fixture="sbx_saly_login", contract=contract, head_spec_bytes=raw, base_spec=None,
                           base_pin=base_pin, head_pin=tampered, head_suite_bytes=_suite(raw))
    stale = copy.deepcopy(contract)
    stale["visual"]["prototype"]["content_sha256"] = "e" * 64
    with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_SPEC_NOT_COMPLETE:VISUAL_SPEC_STALE"):
        ux_policy.classify(fixture="sbx_saly_login", contract=stale, head_spec_bytes=raw, base_spec=None)
    with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_SPEC_VERSION_NOT_BUMPED"):
        ux_policy.classify(fixture="sbx_saly_login", contract=contract, head_spec_bytes=raw, base_spec=auto_spec,
                           head_suite_bytes=_suite(raw))


# --- post-integration review ---------------------------------------------------------

def test_review_reports_only_differences(spec):
    from pilot.ux import ux_review
    measured = _load("measurements.json")        # the result measured exactly like the prototype
    same = ux_review.report(spec, measured, {"DESKTOP:LIGHT:DEFAULT": 0.0}, request="req-1400",
                            task="req1400frontend1", merge_sha="f" * 40)
    assert same["verdict"] == "MATCHES" and same["differences"] == []
    changed = copy.deepcopy(measured)
    for s in changed["samples"]:
        if s["code"].endswith("-EL-SUBMIT") and s.get("visible"):
            s["rect"]["height"] = 44
            s["styles"]["border-radius"] = "12px"
        if s["code"].endswith("-EL-ERROR-DIALOG"):
            s["visible"] = False
    review = ux_review.report(spec, changed, {"DESKTOP:LIGHT:DEFAULT": 0.31}, request="req-1400",
                              task="req1400frontend1", merge_sha="f" * 40)
    codes = {d["code"] for d in review["differences"]}
    assert review["verdict"] == "DIFFERS" and codes == {"UX_BOX_DIFFERS", "UX_STYLE_DIFFERS", "UX_ELEMENT_MISSING"}
    status = {r["id"]: r["status"] for r in review["requirements"]}
    assert status["REQ-SBX-SALY-LOGIN-VR-CONTROLS"] == "DIFFERS" and status["REQ-SBX-SALY-LOGIN-VR-TYPE"] == "MATCHES"
    md = ux_review.markdown(review)
    assert "Revisión UX (SBX-SALY-LOGIN" in md and "31.00%" in md
    assert "secreto" not in json.dumps(review) and "<" not in json.dumps(review["differences"])


def test_synthetic_fixtures_hold_no_asset_or_binary():
    """Rule 3: the rehearsal pages reference the ficha's approved logos at run
    time; no image, font or other binary is ever stored with them."""
    files = [p for p in FIX.rglob("*") if p.is_file()]
    assert files and {p.suffix for p in files} <= {".html", ".json", ".md"}
    for page in FIX.rglob("*.html"):
        assert "SINTÉTICO (CHG-1000)" in page.read_text("utf-8")
