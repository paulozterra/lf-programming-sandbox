"""CHG-1000: end-to-end rehearsal of the UX stage with SYNTHETIC pages.

Everything runs in a temporary folder outside the repository, with a throwaway
age key; nothing is written to the checkout:
1. register the synthetic prototype (encrypt), add its block to a copy of the
   ficha sbx_saly_login, verify the store publicly, decrypt it privately;
2. measure it in a real browser (3 viewports x 2 themes, plus the dialog);
3. derive the visual spec with the stored annotations, leak check included,
   and check completeness against the ficha;
4. generate the visible tests and run them with the real visible gate
   (playwright_gate.run_suite): the faithful page with --mutation-check must
   pass; the page that followed only today's ficha must fail;
5. post-integration review of both pages (every criterion, plus captures
   against the prototype's when Pillow is installed): MATCHES / DIFFERS.

Usage (needs Playwright 1.56 and a Chromium; age and age-keygen >= 1.3, CHG-1005):
  python3 -m pilot.ux.synthetic_rehearsal [--executable <chromium>] [--port 3000]
Prints a summary; exit 0 only if every expectation holds.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import functools
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from pilot.ux import derive_spec, measure, prototype_store, ux_request, ux_review, visual_spec, visual_tests

ROOT = Path(__file__).resolve().parents[2]
FIX = Path(__file__).resolve().parent / "fixtures/synthetic_saly_login"
# The case's codes live in the fixture, not in pilot/ code (T2 guard).
CASE = json.loads((FIX / "rehearsal.json").read_text("utf-8"))
FICHA = CASE["ficha"]
# The synthetic pages show the ficha's approved logos (CHG-0939), read from
# the ficha's own brand_assets: never a copy in the fixtures.
LOGOS = CASE["logos"]


def _asset_paths() -> dict:
    contract = json.loads((ROOT / FICHA / "screen_contract.json").read_text("utf-8"))["contract"]
    paths = {row["code"]: row["path"] for row in contract["visual"]["brand_assets"]}
    return {name: paths[code] for name, code in LOGOS.items()}
# What the live test of req-1364 found missing (prompt of 16/12/2026).
EXPECTED_FINDINGS = {
    "layout": {"css:border-radius", "css:box-shadow", "css:background-color", "box:width", "box:x"},
    "brand-copy": {"css:font-size"}, "heading": {"css:font-size"},
    "submit": {"box:height", "css:font-size", "css:border-radius"},
    "logo": {"box:height"},
}


@contextlib.contextmanager
def serve(folder: Path, port: int, route: str):
    """Serve a synthetic page at <route> from a temporary site (never inside the checkout)."""
    tmp = tempfile.TemporaryDirectory(prefix="lf-ux-site-")
    site = Path(tmp.name)
    (site / route.strip("/")).mkdir(parents=True)
    shutil.copy2(folder / "index.html", site / route.strip("/") / "index.html")
    for name, src in _asset_paths().items():
        shutil.copy2(ROOT / src, site / name)
    handler = functools.partial(measure._Quiet, directory=str(site))
    socketserver.TCPServer.allow_reuse_address = True
    server = socketserver.TCPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        tmp.cleanup()


def run_gate(suite: dict, executable: str | None, mutate: bool) -> list[dict]:
    from playwright.sync_api import sync_playwright
    from pilot.worker_v08 import playwright_gate as gate
    cases = [gate.check_case(c) for c in suite["cases"]]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(**({"executable_path": executable} if executable else {}))
        page = browser.new_page()
        failures, pending = gate.run_suite(page, cases, 8000, mutate)
        browser.close()
    if pending:
        raise SystemExit(f"REHEARSAL_GATE_PENDING:{pending}")
    return failures


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--executable")
    parser.add_argument("--port", type=int, default=3000)
    a = parser.parse_args(argv)
    from pilot.worker_v08 import playwright_gate as gate
    if a.port != gate.FRONTEND_PORT:
        gate.FRONTEND_PORT = a.port
    ok = True
    with tempfile.TemporaryDirectory(prefix="lf-ux-rehearsal-") as tmp:
        tmp = Path(tmp)
        root = tmp / "root"
        shutil.copytree(ROOT / FICHA, root / FICHA)
        (root / "pilot/prototypes").mkdir(parents=True)
        key = tmp / "throwaway.key"
        done = subprocess.run(["age-keygen", "-pq", "-o", str(key)], capture_output=True, text=True,
                              check=True)   # throwaway, post-quantum (CHG-1005)
        pub = [x.split(": ", 1)[1] for x in done.stderr.splitlines() if x.startswith("Public key: ")][0]
        (root / prototype_store.RECIPIENT).write_text(pub + "\n")
        proto_src = tmp / "prototype"
        shutil.copytree(FIX / "prototype", proto_src)
        shutil.copy2(ROOT / _asset_paths()["logo-wide.png"], proto_src / "logo-wide.png")
        block = prototype_store.register(proto_src, "sbx_saly_login", root=root)
        contract_file = root / FICHA / "screen_contract.json"
        data = json.loads(contract_file.read_text("utf-8"))
        data["contract"]["visual"]["prototype"] = block
        contract_file.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        contract = data["contract"]
        print("1 store:", prototype_store.verify(root) or "PROTOTYPE_STORE_OK")
        clear = prototype_store.decrypt(block["ref"], tmp / "clear", root=root, identity=key,
                                        expected_content_sha256=block["content_sha256"])
        decision = ux_request.decide(request_kind="IMPLEMENT", areas=["FRONTEND"], contract=contract, spec=None)
        print("  decision before the spec:", decision["outcome"], decision["reason"], decision["gaps"])
        cfg = ux_request.config()
        probe = json.loads((FIX / "probe.json").read_text("utf-8"))
        measured = measure.run(str(clear), probe, cfg["viewports"], cfg["themes"], a.executable)
        print("2 measured samples:", len(measured["samples"]), "external blocked:",
              measured["external_requests_blocked"])
        spec = derive_spec.derive(measurements=measured,
                                  annotations=json.loads((FIX / "annotations.json").read_text("utf-8")),
                                  contract=contract, fixture="sbx_saly_login", prototype=block,
                                  date="2026-12-16", browser="synthetic rehearsal")
        problems = (visual_spec.validate(spec) + visual_spec.completeness(spec, contract)
                    + visual_spec.leaks(spec, derive_spec.prototype_texts(clear)))
        print("3 spec criteria:", len(spec["criteria"]), "problems:", problems or "none")
        ok &= not problems
        after = ux_request.decide(request_kind="IMPLEMENT", areas=["FRONTEND"], contract=contract, spec=spec)
        print("  decision with the spec:", after["outcome"])
        ok &= after["outcome"] == "SATISFIED"
        suite = visual_tests.generate(spec)
        print("4 visible cases:", len(suite["cases"]), "review items:", len(visual_tests.review_items(spec)))
        with serve(FIX / "impl_good", a.port, spec["route"]):
            good = run_gate(suite, a.executable, mutate=True)
        print("  faithful page, with mutation check: failures", len(good))
        ok &= not good
        with serve(FIX / "impl_old", a.port, spec["route"]):
            old = run_gate(suite, a.executable, mutate=False)
        found = collections.defaultdict(set)
        for f in old:
            if "-desktop-light-" in f["id"]:
                found[f["id"].split("-desktop-light-", 1)[1]].add(f["property"])
        print("  page that followed today's ficha: failures", len(old))
        for element, props in sorted(found.items()):
            print(f"    {element}: {', '.join(sorted(props))}")
        missing = {e: sorted(p - found.get(e, set())) for e, p in EXPECTED_FINDINGS.items() if p - found.get(e, set())}
        print("  expected findings not detected:", missing or "none")
        ok &= not missing
        # 5. post-integration review: measure each page through its hooks and
        # compare with every criterion; captures against the prototype's.
        hooks = {"probe": "SBX_UX_PROBE_V1", "entry": spec["route"], "theme": {"mode": "media"},
                 "elements": {e: visual_spec.hook_selector(spec, e) for e in probe["elements"]},
                 "states": [{**st, "actions": [{"click": visual_spec.hook_selector(spec, CASE["dialog_trigger"])}]}
                            for st in probe["states"]]}
        (tmp / "shots_proto").mkdir()
        measure.run(str(clear), probe, cfg["viewports"], cfg["themes"], a.executable, shots=tmp / "shots_proto")
        for name, page_dir, expect in (("faithful", "impl_good", "MATCHES"), ("today's ficha", "impl_old", "DIFFERS")):
            shots = tmp / f"shots_{page_dir}"
            shots.mkdir()
            with serve(FIX / page_dir, a.port, spec["route"]):
                result = measure.run(f"http://127.0.0.1:{a.port}", hooks, cfg["viewports"], cfg["themes"],
                                     a.executable, shots=shots)
            captures = None
            try:
                captures = {p.stem.replace("_", ":"): ux_review.capture_diff(
                    (tmp / "shots_proto" / p.name).read_bytes(), p.read_bytes()) for p in sorted(shots.glob("*.png"))}
            except ImportError:
                print("  (Pillow not installed: captures not compared)")
            review = ux_review.report(spec, result, captures, request="req-990001", task="rehearsal",
                                      merge_sha="0" * 40)
            codes = collections.Counter(d["code"] for d in review["differences"])
            worst = max((c["different_pixels"] for c in review["captures"]), default=None)
            print(f"5 review of the {name} page: {review['verdict']}, differences {dict(codes)}, "
                  f"worst capture difference {worst}")
            ok &= review["verdict"] == expect
    print("UX_SYNTHETIC_REHEARSAL_OK" if ok else "UX_SYNTHETIC_REHEARSAL_FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
