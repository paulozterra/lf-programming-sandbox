"""CHG-1202: the Worker's two orders of the repository, predicted and enforced.

The original Worker (verify_source_repository) refuses a tree whose tracked
files sort differently as text (git) and by folder (its walk of the disk):
req1571frontend4's T40 failed with TRACKED_SOURCE_UNIVERSE_MISMATCH
missing=[] extra=[] because CHG-1049's index referencias.json sat next to the
folder referencias/. The index is now referencias_indice.json, and
path_order predicts the Worker's refusal in the registration, the precheck,
the native run (before the attempt is charged), the reference gate and CI.
Every prediction here is checked against the vendor's own code.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import path_order as po  # noqa: E402
from programming_agent_runner.hashutil import source_snapshot_sha256  # noqa: E402
from programming_agent_runner.worker_workspace import (  # noqa: E402
    WorkspaceError, _source_paths, verify_source_repository)

CASES = {
    "chg1049_index": (["t/referencias.json", "t/referencias/pantalla.json"], ("t/referencias.json", "t/referencias/")),
    "chg1202_index": (["t/referencias_indice.json", "t/referencias/pantalla.json"], None),
    "page_next_to_folder": (["app/saly-inicio.tsx", "app/saly-inicio/page.tsx"], ("app/saly-inicio.tsx", "app/saly-inicio/")),
    "hyphen_file": (["app/saly-x.tsx", "app/saly/page.tsx"], ("app/saly-x.tsx", "app/saly/")),
    "hyphen_folder": (["app/saly-x/page.tsx", "app/saly/page.tsx"], ("app/saly-x/", "app/saly/")),
    "underscore": (["app/saly_x.tsx", "app/saly/page.tsx"], None),
    "top_level": (["x.md", "x/y.md"], ("x.md", "x/")),
    "space": (["a b.txt", "a/c.txt"], ("a b.txt", "a/")),
    "unrelated": (["a/b.txt", "ab/c.txt", "b.txt"], None),
    "non_ascii": (["n/ñ.tsx", "n/ñ/a.tsx"], ("n/ñ.tsx", "n/ñ/")),
}


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@invalid.local",
                           "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp: Path, paths) -> Path:
    tmp.mkdir(parents=True, exist_ok=True)
    _git(tmp, "init", "-q")
    for rel in paths:
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp / rel).write_text(rel + "\n", "utf-8")
    _git(tmp, "add", "-A")
    _git(tmp, "commit", "-q", "-m", "base")
    return tmp


@pytest.mark.parametrize("name", sorted(CASES))
def test_prediction_is_the_vendor_workers_own_verdict(tmp_path, name):
    paths, expected = CASES[name]
    assert po.conflict(paths) == expected
    repo = _repo(tmp_path / name, paths)
    # The vendor's two lists, as verify_source_repository builds them.
    assert (_source_paths(repo) == tuple(sorted(paths))) is (expected is None)
    spec = SimpleNamespace(base_head_sha=_git(repo, "rev-parse", "HEAD"),
                           source_snapshot_sha256=source_snapshot_sha256(repo))
    if expected is None:
        verify_source_repository(repo, spec)
        po.check_tree(repo)
    else:
        with pytest.raises(WorkspaceError, match=r"TRACKED_SOURCE_UNIVERSE_MISMATCH missing=\[\] extra=\[\]"):
            verify_source_repository(repo, spec)
        with pytest.raises(po.PathOrderConflict) as exc:
            po.check_tree(repo)
        assert str(exc.value).startswith(f"{po.CODE}:{expected[0].rstrip('/')}:{expected[1]} ")


def test_the_index_is_renamed_and_sorts_like_its_folder():
    from context_references import FOLDER, INDEX, reference_path
    assert INDEX == "referencias_indice.json" and FOLDER == "referencias"
    task = "req1571frontend4"
    base = f".lf/worker-context/{task}/"
    paths = [base + INDEX, base + "receipt.json", reference_path(task, "pantalla.json"),
             reference_path(task, "especificacion_visual.json")]
    assert po.conflict(paths) is None
    assert po.conflict([base + "referencias.json", *paths[1:]]) is not None


def test_main_today_has_no_pair_and_the_cli_says_so(tmp_path, capsys):
    po.check_tree(ROOT)
    assert po.main(["path_order.py", str(ROOT)]) == 0
    repo = _repo(tmp_path / "bad", ["app/saly-inicio.tsx", "app/saly-inicio/page.tsx"])
    assert po.main(["path_order.py", str(repo)]) == 1
    assert "ORDEN_RUTAS_INCOMPATIBLE:app/saly-inicio.tsx:app/saly-inicio/" in capsys.readouterr().err


def test_the_home_lot_by_reference_fits_main_with_its_context_and_its_pages():
    """req1571frontend4 (SOL-003 of req-1571, by reference since CHG-1049):
    main, its generated context and its write paths sort the same both ways."""
    from pilot import pinned_repo   # CHG-0972: real request data, pinned
    lots = pinned_repo.read_json("pilot/runs/req-1571/lots.json", PRE)
    lot = next(l for l in (lots.get("lots", lots)) if l["id"] == "SOL-003")
    assert lot["context_references"] == ["pantalla.json", "especificacion_visual.json"]
    from context_references import INDEX, reference_path
    task = "req1571frontend4"
    written = [f".lf/worker-context/{task}/{n}" for n in
               ("profile.md", "skills.md", "protocolo.md", "reglas_negocio.json", INDEX, "receipt.json")]
    written += [reference_path(task, n) for n in lot["context_references"]] + lot["write_paths"]
    po.check_tree(ROOT, add=written)
    with pytest.raises(po.PathOrderConflict):
        po.check_tree(ROOT, add=[*written, f".lf/worker-context/{task}/referencias.json"])


def test_the_registration_stops_with_the_code_and_the_seal_checks_the_real_tree(tmp_path):
    import native_lot_registration as nlr
    from native_lot_binding import NativeLotBlocked
    repo = _repo(tmp_path / "main", ["frontend/src/app/saly/page.tsx"])
    nlr._path_order(repo, [".lf/worker-context/t/profile.md", "frontend/src/app/saly_x/page.tsx"])
    with pytest.raises(NativeLotBlocked, match=r"^ORDEN_RUTAS_INCOMPATIBLE:frontend/src/app/saly-x:frontend/src/app/saly/ .frontend/src/app/saly-x/. y la carpeta"):
        nlr._path_order(repo, ["frontend/src/app/saly-x/page.tsx"], strict=False)
    # Not a work tree: the context count (strict=False) skips; the seal never does.
    plain = tmp_path / "plain"
    plain.mkdir()
    nlr._path_order(plain, ["a.json", "a/b.json"], strict=False)
    with pytest.raises(NativeLotBlocked, match="ORDEN_RUTAS_NO_VERIFICABLE"):
        nlr._path_order(plain, (), strict=True)


def test_a_proposal_is_refused_before_its_attempt_and_the_precheck_says_why(tmp_path):
    from native_run import proposal_path_order
    from programming_agent_runner.worker_patch import PatchValidationError
    repo = _repo(tmp_path / "src", ["frontend/src/app/saly-inicio/page.tsx", "frontend/src/app/old.tsx"])
    ok = SimpleNamespace(changed_paths=("frontend/src/app/saly-inicio/page.tsx",
                                        "frontend/src/app/saly_inicio_extra.tsx"), deleted_paths=())
    proposal_path_order(repo, ok)
    bad = SimpleNamespace(changed_paths=("frontend/src/app/saly-inicio.tsx",), deleted_paths=())
    with pytest.raises(PatchValidationError, match=r"^ORDEN_RUTAS_INCOMPATIBLE:frontend/src/app/saly-inicio\.tsx:"):
        proposal_path_order(repo, bad)
    # A deleted path is gone from the tree the Worker will list.
    moved = SimpleNamespace(changed_paths=("frontend/src/app/old.tsx", "frontend/src/app/old/page.tsx"),
                            deleted_paths=("frontend/src/app/old.tsx",))
    proposal_path_order(repo, moved)
    # Both callers run it in the uncharged phase, right after inspect_patch.
    for name in ("native_run.py", "native_precheck.py"):
        text = (ROOT / "pilot/worker_v08" / name).read_text("utf-8")
        assert text.index("proposal_path_order(source, facts)") > text.index("facts = inspect_patch(proposal, spec)")
    run = (ROOT / "pilot/worker_v08/native_run.py").read_text("utf-8")
    assert run.index("proposal_path_order(source, facts)") < run.index('_write(public / "attempt-proof.json"')


def test_patch_paths_and_the_reference_gate(tmp_path):
    patch = ("diff --git a/x/new.tsx b/x/new.tsx\nnew file mode 100644\n--- /dev/null\n+++ b/x/new.tsx\n@@ -0,0 +1 @@\n+a\n"
             "diff --git a/x/old.tsx b/x/old.tsx\ndeleted file mode 100644\n--- a/x/old.tsx\n+++ /dev/null\n@@ -1 +0,0 @@\n-a\n")
    assert po.patch_paths(patch) == ({"x/new.tsx"}, {"x/old.tsx"})
    import exam_rehearsal
    repo = _repo(tmp_path / "ref", ["frontend/src/app/saly/page.tsx"])
    bad = patch.replace("x/new.tsx", "frontend/src/app/saly-x.tsx").replace("x/old.tsx", "frontend/src/app/z.tsx")
    found = exam_rehearsal.reference_gate_detail(ROOT, repo, {}, "t", bad)
    assert found == ("REFERENCE_PATH_ORDER", "ORDEN_RUTAS_INCOMPATIBLE:frontend/src/app/saly-x.tsx:frontend/src/app/saly/")


def test_the_programmer_and_the_examiner_are_told_before_writing():
    modo = (ROOT / "pilot/orchestrator/MODO_CONTINUO.md").read_text("utf-8")
    assert "ORDEN_RUTAS_INCOMPATIBLE" in modo and "sin cobrar" in modo
    exam = (ROOT / "pilot/orchestrator/EXAMINADOR_AUTOMATICO.md").read_text("utf-8")
    assert "REFERENCE_PATH_ORDER" in exam and "referencias_indice.json" in exam
    ci = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    assert "python3 -m pilot.workflow_entrypoint pilot/worker_v08/path_order.py ." in ci


def test_the_lesson_is_catalogued_and_reaches_no_builder_lot():
    sys.path.insert(0, str(ROOT / "pilot/ekb"))
    import route_ekb as r
    from pilot import pinned_repo
    before = pinned_repo.read_json("pilot/ekb/route_error_catalog.json", PRE)["entries"]
    catalog, cfg = r.load_catalog(), r.load_config()
    code = "ORDEN_DE_RUTAS_DISTINTO_EN_EL_WORKER"
    assert list(catalog)[:len(before) + 1] == list(before) + [code]
    for c, entry in before.items():
        assert json.dumps(catalog[c], ensure_ascii=False) == json.dumps(entry, ensure_ascii=False), c
    entry = catalog[code]
    assert set(entry) == set(catalog["REGRESION_CAPACIDAD_EN_USO"]) and r._valid_tags(entry["aplicabilidad"])
    writable = {**r._writable(entry), "codigo": r.route_code(code), "evidencia": "PR #1603; CHG-1202"}
    assert r.validate_entry(writable, cfg)["codigo"] == "LF-ROUTE-ORDEN-DE-RUTAS-DISTINTO-EN-EL-WORKER"
    assert all(r.is_clean(entry[f]) for f in r.WRITE_TEXT)
    for area, skills in (("FRONTEND", ["NEXTJS"]), ("BACKEND", ["SPRINGBOOT_EXP"]), ("DATA", ["FLYWAY_EXP"])):
        profile = r.lot_profile(area, skills)
        assert r.select_codes(catalog, profile) == r.select_codes(before, profile), area


PRE = "c51e3ffcf15c633bd953ff19aadefe65a14a1a8a"   # main before CHG-1202


def test_a_t40_refused_by_the_workers_preflight_is_not_the_examiners():
    """The Worker lists the source (main plus the simulated registration)
    before the reference is applied: that refusal never asks the examiner
    for another round (exam_t40_failure, CHG-1026)."""
    from pilot.orchestrator import exam_t40_failure as ef
    line = "req1571frontend4: REHEARSAL_FAIL:VISIBLE_TRACKED_SOURCE_UNIVERSE_MISMATCH missing=[] extra=[]\n"
    found = ef.cause(ef.verdict(line, "req1571frontend4"))
    assert found["code"] == "VISIBLE_TRACKED_SOURCE_UNIVERSE_MISMATCH" and ef.not_examiner(found)
    other = ef.cause(ef.verdict("t: REHEARSAL_FAIL:VISIBLE_MAX_ATTEMPTS_EXHAUSTED visible_failed=a\n", "t"))
    assert not ef.not_examiner(other)
