"""CHG-0709: re-planning over a baseline that already holds integrated artifacts.

M1: a characterization suite already integrated at the deterministic path is
reused (no new lot, dependent carries characterization_ref) or blocks typed.
M2: a contract already integrated that satisfies the skeleton is reused (no
CONTRATO lot, dependents keep contract_context_ref + contract_reuse).

Synthetic screen only ("demo-widget"); nothing here describes a real screen.
"""
import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import baseline_artifact  # noqa: E402
import generate_chain  # noqa: E402
import plan_lots  # noqa: E402
from contract_validate import required_contract_operations  # noqa: E402
from intake import canonical  # noqa: E402
from test_chain_lots import configure_root  # noqa: E402

MODULE = "demo-widget"
CONTRACT = f"contracts/{MODULE}.openapi.yaml"
PAGE = "frontend/src/app/demo-widget/page.tsx"
LIB = "frontend/src/lib/demo-widget.ts"
JAVA = "apps/time-service/src/main/java/lf/sandbox/time/demowidget/DemoWidgetController.java"
RUN = "req-7001"
CASE = {"id": "c1", "selector": "#demo", "css": {"color": "rgb(0, 0, 0)"}}


# --------------------------------------------------------------- helpers

def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def repo(tmp_path, files):
    """A real git repo whose HEAD is the planning base."""
    configure_root(tmp_path)
    git(tmp_path, "init", "-q")
    for rel, data in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    git(tmp_path, "add", "-A")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base", "--allow-empty")
    return tmp_path


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode("utf-8")).hexdigest()


PKG = {"classification": {"implementation_state": "EXISTING"},
       "non_atomized_fronts": [{"obligation_mode": "MODIFY_SCOPE",
                                "candidate_ref": f"repo://{PAGE}@" + "a" * 64}]}


def fe_lots():
    return [{"id": "SOL-001", "area": "FRONTEND", "profile_code": "P", "depends_on": [],
             "requirement_ids": ["REQ-DEMO-NEW"], "write_paths": [PAGE, LIB]},
            {"id": "SOL-002", "area": "BACKEND", "profile_code": "B", "depends_on": [],
             "requirement_ids": ["REQ-DEMO-B"], "write_paths": [JAVA]}]


def reuse_folder(tmp_path):
    folder = tmp_path / "pilot/runs" / RUN
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "reuse_assessment.json").write_text(json.dumps({"obligations": [
        {"requirement_id": "REQ-DEMO-KEEP-1", "decision": "REUSE_AS_IS",
         "reuse_context": [{"path": PAGE, "sha256": "a" * 64}]},
        {"requirement_id": "REQ-DEMO-KEEP-2", "decision": "REUSE_AS_IS",
         "reuse_context": [{"path": LIB, "sha256": "a" * 64}]},
        {"requirement_id": "REQ-DEMO-NEW", "decision": "BUILD_NEW", "reuse_context": []}]}))
    return folder


@pytest.fixture
def char_base(tmp_path):
    """Planner output on a base without the suite (today's behavior)."""
    base = repo(tmp_path / "empty", {"README.md": "x"})
    folder = reuse_folder(base)
    out = plan_lots._characterization_lots(PKG, folder, fe_lots(), root=base)
    char = next(x for x in out if x.get("lot_kind") == "CHARACTERIZATION")
    return out, char


def suite_bytes(covers, cases=None):
    return json.dumps({"covers": covers, "cases": cases if cases is not None
                       else [dict(CASE, id=f"c{i}") for i in range(len(covers))]}).encode()


# --------------------------------------------------------------- M1

def test_m1_1_absent_suite_plans_characterization_lot_as_today(char_base):
    out, char = char_base
    assert char["characterized_requirement_ids"] == ["REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2"]
    dependent = next(x for x in out if x["id"] == "SOL-001")
    assert dependent["characterized_by"] == char["id"] and char["id"] in dependent["depends_on"]
    assert "characterization_ref" not in dependent


def test_m1_2_existing_covering_suite_is_reused_and_protected(tmp_path, char_base):
    _, char = char_base
    rel = char["write_paths"][0]
    data = suite_bytes(char["characterized_requirement_ids"])
    page = b"export default function Page() { return null }\n"
    lib = b"export const demo = 1\n"
    root = repo(tmp_path / "base", {rel: data, PAGE: page, LIB: lib})
    folder = reuse_folder(root)
    out = plan_lots._characterization_lots(PKG, folder, fe_lots(), root=root)
    assert not [x for x in out if x.get("lot_kind") == "CHARACTERIZATION"]
    dependent = next(x for x in out if x["id"] == "SOL-001")
    assert "characterized_by" not in dependent and dependent["depends_on"] == []
    assert dependent["characterization_ref"] == {
        "suite_path": rel, "suite_sha256": sha(data),
        "characterized_files": sorted([PAGE, LIB]),
        "characterized_requirement_ids": ["REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2"],
        "coverage": "CARACTERIZACION_COBERTURA_OK:2"}
    # Generation: the reused suite protects the retained behavior.
    result = _generate(root, out, page=page, lib=lib)
    spec = next(t["task_spec"] for t in result["templates"].values()
                if t["task_spec"]["write_path_patterns"] == sorted([PAGE, LIB]))
    assert rel in spec["protected_path_patterns"]
    assert rel not in spec["write_path_patterns"]
    # retained_behavior is rendered into the objective: one entry per pinned
    # file, each naming the reused suite as its protected test.
    assert spec["objective"].count("no modificar sus tests protegidos: " + rel) == 2


def test_m1_3_existing_suite_missing_a_requirement_blocks_typed(tmp_path, char_base):
    _, char = char_base
    rel = char["write_paths"][0]
    root = repo(tmp_path / "base", {rel: suite_bytes(["REQ-DEMO-KEEP-1"])})
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^CARACTERIZACION_SUITE_EXISTENTE_NO_CUBRE:REQ-DEMO-KEEP-2$"):
        plan_lots._characterization_lots(PKG, reuse_folder(root), fe_lots(), root=root)


@pytest.mark.parametrize("data,code", [
    (b"not json", "CARACTERIZACION_ARCHIVO_INVALIDO"),
    (json.dumps({"covers": ["REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2"],
                 "cases": [CASE]}).encode(), "CARACTERIZACION_CASOS_INSUFICIENTES"),
])
def test_m1_4_existing_suite_invalid_or_short_of_cases_blocks_typed(tmp_path, char_base, data, code):
    _, char = char_base
    rel = char["write_paths"][0]
    root = repo(tmp_path / "base", {rel: data})
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:" + code + "$"):
        plan_lots._characterization_lots(PKG, reuse_folder(root), fe_lots(), root=root)


@pytest.mark.parametrize("kind", ["symlink", "untracked", "edited"])
def test_m1_5_symlinked_untracked_or_unversioned_suite_blocks(tmp_path, char_base, kind):
    _, char = char_base
    rel = char["write_paths"][0]
    good = suite_bytes(char["characterized_requirement_ids"])
    if kind == "symlink":
        root = repo(tmp_path / "base", {"frontend/visible-tests/real.json": good})
        (root / rel).symlink_to("real.json")
        git(root, "add", "-A")
        git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "link")
    else:
        root = repo(tmp_path / "base", {"README.md": "x"} if kind == "untracked" else {rel: good})
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(good + (b" " if kind == "edited" else b""))
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:NO_VERSIONADA$"):
        plan_lots._characterization_lots(PKG, reuse_folder(root), fe_lots(), root=root)


def test_m1_6_suite_changed_between_planning_and_generation_blocks(tmp_path, char_base):
    _, char = char_base
    rel = char["write_paths"][0]
    page = b"export default function Page() { return null }\n"
    lib = b"export const demo = 1\n"
    root = repo(tmp_path / "base", {rel: suite_bytes(char["characterized_requirement_ids"]),
                                    PAGE: page, LIB: lib})
    out = plan_lots._characterization_lots(PKG, reuse_folder(root), fe_lots(), root=root)
    _generate(root, out, page=page, lib=lib)  # baseline still valid
    (root / rel).write_bytes(suite_bytes(char["characterized_requirement_ids"]) + b"\n")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "drift")
    with pytest.raises(ValueError, match=r"^CARACTERIZACION_SUITE_EXISTENTE_DERIVA$"):
        _generate(root, out, page=page, lib=lib)


# --------------------------------------------------------------- M2

SKELETON = {"schema_version": "T2_CONTRACT_SKELETON_V1", "functional_module": MODULE,
            "production_authority": False,
            "fields": [{"field_code": "DEMO-F-NAME", "required": True,
                        "api_name": "name", "tipo_dato": "text"}],
            "errors": [{"error_code": "DEMO-E-INVALID", "generic": True}],
            "requirement_ids": ["REQ-DEMO-A", "REQ-DEMO-B"], "rules": [],
            "required_contract_operations": required_contract_operations([])}


def contract_for(skeleton, requirement_ids=None):
    return yaml.safe_dump({
        "openapi": "3.1.0", "info": {"title": MODULE, "version": "1.0.0"},
        "paths": {"/api/demo-widget": {"post": {
            "operationId": "demo_widget",
            "x-requirement-ids": requirement_ids or skeleton["requirement_ids"],
            "requestBody": {"required": True, "content": {"application/json": {"schema": {
                "type": "object", "properties": {"name": {"type": "string"}}}}}},
            "responses": {"200": {"description": "ok"},
                          "400": {"description": "err", "x-error-codes": ["DEMO-E-INVALID"]}}}}},
    }, sort_keys=True)


FIXTURE = {"atoms": [
    {"atom_id": "DEMO-ATOM-C9", "area": "CONTRATO", "depends_on": [], "paths": [CONTRACT],
     "source_refs": ["fixture://demo-widget/contract"], "functional_module": MODULE,
     "requirement_ids": ["REQ-DEMO-A", "REQ-DEMO-B"]},
    {"atom_id": "DEMO-ATOM-B1", "area": "BACKEND", "functional_module": MODULE, "paths": [JAVA]},
    {"atom_id": "DEMO-ATOM-F1", "area": "FRONTEND", "functional_module": MODULE,
     "paths": [PAGE, LIB]}]}


@pytest.fixture
def skeleton(monkeypatch):
    """The T7 skeleton of this synthetic run (generation itself is covered by
    the existing T2 tests); validation below is the real contract_validate."""
    value = copy.deepcopy(SKELETON)
    monkeypatch.setattr(generate_chain, "contract_skeleton",
                        lambda root, run, module, ids: copy.deepcopy(value))
    return value


def test_m2_7_absent_contract_plans_contrato_lot_as_today(tmp_path, skeleton):
    root = repo(tmp_path, {"README.md": "x"})
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    assert out == plan_lots._t2_contract_lots(FIXTURE, fe_lots())
    contract = next(x for x in out if x["area"] == "CONTRATO")
    assert contract["id"] == "SOL-CC9" and contract["write_paths"] == [CONTRACT]
    for lot in (x for x in out if x["area"] in ("BACKEND", "FRONTEND")):
        assert contract["id"] in lot["depends_on"] and lot["contract_context_ref"] == CONTRACT
        assert "contract_reuse" not in lot


def test_m2_8_existing_satisfied_contract_is_reused(tmp_path, skeleton):
    text = contract_for(skeleton)
    page = b"export default function Page() { return null }\n"
    lib = b"export const demo = 1\n"
    root = repo(tmp_path, {CONTRACT: text, PAGE: page, LIB: lib})
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    assert not [x for x in out if x["area"] == "CONTRATO"]
    for lot in out:
        assert lot["depends_on"] == []
        assert lot["contract_context_ref"] == CONTRACT and lot["contract_module"] == MODULE
        assert lot["contract_reuse"] == {"path": CONTRACT, "sha256": sha(text),
                                         "validated_with": "contract_validate"}
    result = _generate(root, out, page=page, lib=lib, reuse=False)
    for template in result["templates"].values():
        spec = template["task_spec"]
        assert "contracts/**" in spec["protected_path_patterns"]
        assert CONTRACT in spec["context_path_patterns"]
    from implemented_registry import _contract_endpoints
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=True).stdout.strip()
    endpoints = _contract_endpoints(root, head, out[0])
    assert endpoints and any("/api/demo-widget" in e for e in endpoints)


def test_m2_9_existing_contract_missing_coverage_plans_extension_lot(tmp_path, skeleton):
    root = repo(tmp_path, {CONTRACT: contract_for(skeleton, ["REQ-DEMO-A"])})
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    assert out == plan_lots._t2_contract_lots(FIXTURE, fe_lots())
    assert [x["id"] for x in out if x["area"] == "CONTRATO"] == ["SOL-CC9"]


@pytest.mark.parametrize("text,code", [
    ("openapi: [unclosed\n", "CONTRACT_YAML_INVALID"),
    ("openapi: '2.0'\ninfo: {title: x, version: '1'}\npaths: {}\n", "CONTRACT_OPENAPI_INVALID"),
])
def test_m2_10_existing_unreadable_contract_blocks_typed(tmp_path, skeleton, text, code):
    root = repo(tmp_path, {CONTRACT: text})
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:" + code + "$"):
        plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    root2 = repo(tmp_path / "untracked", {"README.md": "x"})
    (root2 / CONTRACT).parent.mkdir(parents=True, exist_ok=True)
    (root2 / CONTRACT).write_text(contract_for(skeleton))
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:NO_VERSIONADA$"):
        plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root2, RUN)


def test_m2_11_contract_changed_between_planning_and_generation_blocks(tmp_path, skeleton):
    page = b"export default function Page() { return null }\n"
    lib = b"export const demo = 1\n"
    root = repo(tmp_path, {CONTRACT: contract_for(skeleton), PAGE: page, LIB: lib})
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    _generate(root, out, page=page, lib=lib, reuse=False)
    (root / CONTRACT).write_text(contract_for(skeleton) + "# drift\n")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "drift")
    with pytest.raises(ValueError, match=r"^T2_CONTRACT_EXISTENTE_DERIVA$"):
        _generate(root, out, page=page, lib=lib, reuse=False)
    # A forged reference (path not equal to the context ref) is refused too.
    forged = copy.deepcopy(out)
    forged[0]["contract_reuse"]["path"] = "contracts/other.openapi.yaml"
    with pytest.raises(ValueError, match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:REFERENCIA$"):
        _generate(root, forged, page=page, lib=lib, reuse=False)


# --------------------------------------------------------------- common

def _both(tmp_path, skeleton):
    """Plan with M2 then M1 (the planner's order) over a base holding both."""
    page = b"export default function Page() { return null }\n"
    lib = b"export const demo = 1\n"
    empty = repo(tmp_path / "empty", {"README.md": "x"})
    char = next(x for x in plan_lots._characterization_lots(
        PKG, reuse_folder(empty), fe_lots(), root=empty) if x.get("lot_kind"))
    rel = char["write_paths"][0]
    root = repo(tmp_path / "base", {CONTRACT: contract_for(skeleton), PAGE: page, LIB: lib,
                                    rel: suite_bytes(char["characterized_requirement_ids"])})
    lots = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    lots = plan_lots._characterization_lots(PKG, reuse_folder(root), lots, root=root)
    return root, lots, rel, page, lib


def test_common_12_cp36_regeneration_is_byte_identical(tmp_path, skeleton):
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    assert [x["id"] for x in lots] == ["SOL-001", "SOL-002"]
    first = _generate(root, lots, page=page, lib=lib)
    document = _lots_document(lots)
    backend = next(x for x in lots if x["area"] == "BACKEND")
    completed = {backend["id"]: {"lot_id": backend["id"], "expected_files": backend["write_paths"]}}
    again = generate_chain.generate(root, RUN, document, persist=False,
                                    allow_source_drift=set(backend["write_paths"]),
                                    completed=completed)
    assert canonical(again["plan"]) == canonical(first["plan"])
    assert {k: canonical(v) for k, v in again["templates"].items()} == \
           {k: canonical(v) for k, v in first["templates"].items()}


def test_common_13_t7_regeneration_on_same_main_is_deterministic(tmp_path, skeleton):
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    again = plan_lots._characterization_lots(
        PKG, reuse_folder(root), plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN), root=root)
    assert canonical(again) == canonical(lots)
    one = _generate(root, lots, page=page, lib=lib)
    two = _generate(root, again, page=page, lib=lib)
    assert canonical(one["plan"]) == canonical(two["plan"])
    assert {k: canonical(v) for k, v in one["templates"].items()} == \
           {k: canonical(v) for k, v in two["templates"].items()}
    from chain_contract import validate_plan
    validate_plan(one["plan"], _lots_document(lots), RUN)


def test_common_14_rerequest_without_integrated_artifacts_plans_as_today(tmp_path, skeleton):
    root = repo(tmp_path, {"README.md": "x"})
    folder = reuse_folder(root)
    with_m = plan_lots._characterization_lots(
        PKG, folder, plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN), root=root)
    legacy = plan_lots._characterization_lots(
        PKG, folder, plan_lots._t2_contract_lots(FIXTURE, fe_lots()), root=root)
    assert canonical(with_m) == canonical(legacy)
    assert {x.get("lot_kind") or x["area"] for x in with_m} == {
        "CONTRATO", "BACKEND", "FRONTEND", "CHARACTERIZATION"}
    assert not any("contract_reuse" in x or "characterization_ref" in x for x in with_m)


def test_codes_are_cp36_propagable():
    import re
    source = (HERE / "plan_lots.py").read_text("utf-8") + (HERE / "generate_chain.py").read_text("utf-8")
    for code in ("CARACTERIZACION_SUITE_EXISTENTE_NO_CUBRE", "CARACTERIZACION_SUITE_EXISTENTE_INVALIDA",
                 "CARACTERIZACION_SUITE_EXISTENTE_DERIVA", "T2_CONTRACT_EXISTENTE_INVALIDO",
                 "T2_CONTRACT_EXISTENTE_DERIVA"):
        assert code in source and re.fullmatch(r"[A-Z0-9_]{1,80}", code)


# --------------------------------------------------------------- generation fixture

def _lots_document(lots):
    return {"schema_version": "CP33_LOTS_CANDIDATE_V1", "production_authority": False,
            "handoff_allowed": False, "worker_invoked": False, "lots": copy.deepcopy(lots)}


def _generate(root, lots, *, page, lib, reuse=True):
    """generate() over a synthetic run whose reuse report pins PAGE and LIB."""
    folder = root / "pilot/runs" / RUN
    folder.mkdir(parents=True, exist_ok=True)
    requirements = [{"requirement_id": r, "scope_id": "SCOPE-DEMO-FRONTEND", "outcome": "demo " + r}
                    for r in ("REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2", "REQ-DEMO-NEW")]
    requirements += [{"requirement_id": "REQ-DEMO-B", "scope_id": "SCOPE-DEMO-BACKEND",
                      "outcome": "demo backend"}]
    analysis = {"classification": {"implementation_state": "EXISTING"},
                "non_atomized_fronts": [
                    {"obligation_mode": "MODIFY_SCOPE", "candidate_ref": f"repo://{PAGE}@{sha(page)}"},
                    {"obligation_mode": "MODIFY_SCOPE", "candidate_ref": f"repo://{LIB}@{sha(lib)}"}],
                "requirements": requirements}
    (folder / "analysis.json").write_text(json.dumps(analysis))
    obligations = ([
        {"requirement_id": "REQ-DEMO-KEEP-1", "decision": "REUSE_AS_IS",
         "reuse_context": [{"path": PAGE, "sha256": sha(page)}]},
        {"requirement_id": "REQ-DEMO-KEEP-2", "decision": "REUSE_AS_IS",
         "reuse_context": [{"path": LIB, "sha256": sha(lib)}]}] if reuse else [])
    (folder / "reuse_assessment.json").write_text(json.dumps(
        {"schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": obligations}))
    return generate_chain.generate(root, RUN, _lots_document(lots), persist=False)


# =============================================================== R1-R7 (GPT R1)

def _commit(root, message="c"):
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)


# ---- R1: HEAD is the primary source (ls-tree), then index and working tree

def test_r1_versioned_reads_head_first_then_index_and_worktree(tmp_path):
    rel = "frontend/visible-tests/demo.json"
    root = repo(tmp_path, {rel: b"{}", "README.md": "x"})
    assert baseline_artifact.versioned(root, rel) == (baseline_artifact.OK, b"{}")
    assert baseline_artifact.versioned(root, "frontend/visible-tests/none.json") == (
        baseline_artifact.ABSENT, None)


def test_r1_git_rm_but_present_in_head_is_invalid(tmp_path):
    rel = "frontend/visible-tests/demo.json"
    root = repo(tmp_path, {rel: b"{}"})
    git(root, "rm", "-q", "--", rel)                 # gone from index and tree
    assert baseline_artifact.versioned(root, rel)[0] == baseline_artifact.INVALID
    root2 = repo(tmp_path / "cached", {rel: b"{}"})
    git(root2, "rm", "-q", "--cached", "--", rel)    # gone from index only
    assert baseline_artifact.versioned(root2, rel)[0] == baseline_artifact.INVALID


def test_r1_mode_100755_in_head_with_100644_index_is_invalid(tmp_path):
    rel = "contracts/demo-widget.openapi.yaml"
    root = repo(tmp_path, {rel: b"openapi: 3.1.0\n"})
    git(root, "update-index", "--chmod=+x", "--", rel)
    _commit(root, "exec")                            # HEAD: 100755
    git(root, "update-index", "--chmod=-x", "--", rel)   # index: 100644
    tree = subprocess.run(["git", "-C", str(root), "ls-tree", "HEAD", "--", rel],
                          capture_output=True, text=True, check=True).stdout
    assert tree.startswith("100755 ")
    assert baseline_artifact.versioned(root, rel)[0] == baseline_artifact.INVALID


def test_r1_staged_but_uncommitted_or_staged_edit_is_invalid(tmp_path):
    rel = "frontend/visible-tests/demo.json"
    root = repo(tmp_path, {"README.md": "x"})
    (root / "frontend/visible-tests").mkdir(parents=True)
    (root / rel).write_bytes(b"{}")
    git(root, "add", "--", rel)                      # index only, not in HEAD
    assert baseline_artifact.versioned(root, rel)[0] == baseline_artifact.INVALID
    root2 = repo(tmp_path / "edit", {rel: b"{}"})
    (root2 / rel).write_bytes(b"[]")
    git(root2, "add", "--", rel)                     # staged edit
    (root2 / rel).write_bytes(b"{}")                 # worktree back to HEAD bytes
    assert baseline_artifact.versioned(root2, rel)[0] == baseline_artifact.INVALID


# ---- R2: structural suite errors are typed, never TypeError

@pytest.mark.parametrize("covers", [
    [{"a": 1}, "REQ-DEMO-KEEP-2"], [["REQ-DEMO-KEEP-1"], "REQ-DEMO-KEEP-2"],
    [1, 2], [None, "REQ-DEMO-KEEP-2"], "REQ-DEMO-KEEP-1", {"REQ-DEMO-KEEP-1": 1}, 7, None])
def test_r2_covers_with_non_string_items_blocks_typed(tmp_path, char_base, covers):
    _, char = char_base
    rel = char["write_paths"][0]
    data = json.dumps({"covers": covers, "cases": [CASE, dict(CASE, id="c2")]}).encode()
    root = repo(tmp_path / "base", {rel: data})
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:CARACTERIZACION_COVERS_INVALIDO$"):
        plan_lots._characterization_lots(PKG, reuse_folder(root), fe_lots(), root=root)


@pytest.mark.parametrize("data", [
    [], "x", {"covers": ["REQ-DEMO-KEEP-1"]},
    {"covers": ["REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2"], "cases": "c"},
    {"covers": ["REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2"], "cases": [1, 2]},
    {"covers": ["REQ-DEMO-KEEP-1", "REQ-DEMO-KEEP-2"], "cases": [CASE, CASE], "extra": 1}])
def test_r2_suite_with_invalid_structure_blocks_typed(tmp_path, char_base, data):
    _, char = char_base
    rel = char["write_paths"][0]
    root = repo(tmp_path / "base", {rel: json.dumps(data).encode()})
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:CARACTERIZACION_ARCHIVO_INVALIDO$"):
        plan_lots._characterization_lots(PKG, reuse_folder(root), fe_lots(), root=root)


# ---- R3: skeleton/context errors block with their own code, no CONTRATO lot

@pytest.mark.parametrize("mutate,code", [
    (lambda s: s.update(schema_version="X"), "CONTRACT_SKELETON_INVALID"),
    (lambda s: s["fields"].append("not-a-dict"), "CONTRACT_SKELETON_FIELD_INVALID"),
    (lambda s: s["fields"].append(dict(s["fields"][0])), "CONTRACT_SKELETON_DUPLICATE"),
    (lambda s: s["fields"][0].update(api_name="bad name"), "CAMPO_SIN_NOMBRE_API"),
    (lambda s: s.update(reused_endpoints=["POST /api/demo-widget"] * 2), "REUTILIZACION_INDETERMINADA"),
])
def test_r3_skeleton_errors_block_planning_with_own_code(tmp_path, monkeypatch, mutate, code):
    bad = copy.deepcopy(SKELETON)
    mutate(bad)
    monkeypatch.setattr(generate_chain, "contract_skeleton", lambda *a: copy.deepcopy(bad))
    root = repo(tmp_path, {CONTRACT: contract_for(SKELETON)})
    with pytest.raises(plan_lots.PlanningBlocked, match=r"^" + code + r"$"):
        plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)


def test_r3_context_error_while_computing_skeleton_blocks_with_own_code(tmp_path, monkeypatch):
    def broken(*args):
        raise ValueError("REUTILIZACION_INDETERMINADA")
    monkeypatch.setattr(generate_chain, "contract_skeleton", broken)
    root = repo(tmp_path, {CONTRACT: contract_for(SKELETON)})
    with pytest.raises(plan_lots.PlanningBlocked, match=r"^REUTILIZACION_INDETERMINADA$"):
        plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)


# ---- R6: a secret example in the existing contract blocks; other semantics extend

def test_r6_secret_example_in_existing_contract_blocks(tmp_path, skeleton):
    doc = yaml.safe_load(contract_for(skeleton))
    schema = doc["paths"]["/api/demo-widget"]["post"]["requestBody"]["content"]["application/json"]
    schema["example"] = {"password": "hunter2-demo"}
    root = repo(tmp_path, {CONTRACT: yaml.safe_dump(doc, sort_keys=True)})
    with pytest.raises(plan_lots.PlanningBlocked,
                       match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:CONTRACT_SECRET_EXAMPLE$"):
        plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)


def test_r6_other_semantic_errors_still_plan_an_extension_lot(tmp_path, monkeypatch):
    reused = dict(copy.deepcopy(SKELETON), reused_endpoints=["POST /api/demo-widget"])
    monkeypatch.setattr(generate_chain, "contract_skeleton", lambda *a: copy.deepcopy(reused))
    root = repo(tmp_path, {CONTRACT: contract_for(SKELETON)})   # DUPLICA_COMPONENTE_EXISTENTE
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    assert [x["id"] for x in out if x["area"] == "CONTRATO"] == ["SOL-CC9"]


# ---- R5: adversarial reference types block typed, never TypeError

@pytest.mark.parametrize("field,value", [
    ("characterized_files", [1]), ("characterized_files", [{"a": 1}]),
    ("characterized_files", "frontend/src/app/demo-widget/page.tsx"), ("characterized_files", []),
    ("characterized_files", ["../escape.ts"]),
    ("characterized_requirement_ids", [None]), ("characterized_requirement_ids", "REQ-DEMO-KEEP-1"),
    ("characterized_requirement_ids", [["REQ-DEMO-KEEP-1"]]),
    ("suite_path", ["frontend/visible-tests/x.json"]), ("suite_path", 7),
    ("suite_sha256", 5), ("suite_sha256", "Z" * 64), ("coverage", ["x"]), ("coverage", "OK"),
])
def test_r5_characterization_ref_types_are_checked(tmp_path, skeleton, field, value):
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    bad = copy.deepcopy(lots)
    frontend = next(x for x in bad if x["area"] == "FRONTEND")
    frontend["characterization_ref"][field] = value
    with pytest.raises(ValueError, match=r"^CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:REFERENCIA$"):
        _generate(root, bad, page=page, lib=lib)


@pytest.mark.parametrize("field,value", [
    ("path", ["contracts/demo-widget.openapi.yaml"]), ("path", 3), ("sha256", 1),
    ("sha256", "g" * 64), ("validated_with", ["contract_validate"]),
    ("contract_context_ref", ["contracts/demo-widget.openapi.yaml"]),
    ("contract_context_ref", {"p": 1}), ("contract_module", ["demo-widget"]),
])
def test_r5_contract_reuse_types_are_checked(tmp_path, skeleton, field, value):
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    bad = copy.deepcopy(lots)
    for lot in bad:
        if field in ("contract_context_ref", "contract_module"):
            lot[field] = value
        else:
            lot["contract_reuse"][field] = value
    with pytest.raises(ValueError, match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:REFERENCIA$"):
        _generate(root, bad, page=page, lib=lib)



# ---- R4: end-to-end skeleton, no monkeypatch, equal to ordinary T7 generation

E2E_REQS = ["REQ-DEMO-A", "REQ-DEMO-B"]


def _e2e_run(root):
    """A synthetic T7 run whose skeleton carries reused and extended endpoints."""
    folder = root / "pilot/runs" / RUN
    folder.mkdir(parents=True, exist_ok=True)
    package = {
        "requirements": [
            {"requirement_id": "REQ-DEMO-A", "scope_id": "SCOPE-DEMO-BACKEND", "outcome": "demo a"},
            {"requirement_id": "REQ-DEMO-B", "scope_id": "SCOPE-DEMO-FRONTEND", "outcome": "demo b"}],
        "applicable_rules": [
            {"rule_code": "DEMO-R-A", "requirement_id": "REQ-DEMO-A", "source_ref": "fixture://demo/a"},
            {"rule_code": "DEMO-R-B", "requirement_id": "REQ-DEMO-B", "source_ref": "fixture://demo/b"}],
        "programming_context_snapshot": {"decision_context": {"material_ledger": {"source_detail": {
            "a3_material_contract": {"contract_sections": {
                "fields": [{"field_code": "DEMO-F-NAME", "status": "VIGENTE", "required": True,
                            "nombre": "name", "tipo_dato": "text"}],
                "errors": [{"error_code": "DEMO-E-INVALID", "status": "VIGENTE", "generic": True}]}}}}}}}
    (folder / "analysis.json").write_text(json.dumps(package))
    (folder / "atomized_inputs.json").write_text(json.dumps({"atoms": [
        {"atom_id": "DEMO-ATOM-B1", "area": "BACKEND", "functional_module": MODULE,
         "requirement_ids": ["REQ-DEMO-A"], "paths": [JAVA]},
        {"atom_id": "DEMO-ATOM-F1", "area": "FRONTEND", "functional_module": MODULE,
         "requirement_ids": ["REQ-DEMO-B"], "paths": [PAGE, LIB]}]}))
    (folder / "reuse_assessment.json").write_text(json.dumps({
        "schema_version": "T7_REUSE_ASSESSMENT_V1", "obligations": [
            {"requirement_id": "REQ-DEMO-A", "decision": "EXTEND", "path": JAVA,
             "reused_endpoints": ["POST /api/demo-widget"], "reuse_context": [], "write_paths": []},
            {"requirement_id": "REQ-DEMO-B", "decision": "REUSE_AS_IS",
             "reused_endpoints": ["GET /api/demo-widget"], "reuse_context": []}]}))
    return folder


def test_r4_planning_skeleton_equals_ordinary_t7_generation(tmp_path):
    root = repo(tmp_path, {"README.md": "x"})
    folder = _e2e_run(root)
    contract_lot = {"id": "SOL-CC9", "area": "CONTRATO", "profile_code": "B",
                    "write_paths": [CONTRACT], "depends_on": [], "requirement_ids": E2E_REQS,
                    "contract_module": MODULE, "contract_source_refs": ["fixture://demo"],
                    "production_authority": False, "handoff_allowed": False}
    backend = {"id": "SOL-002", "area": "BACKEND", "profile_code": "B", "depends_on": ["SOL-CC9"],
               "requirement_ids": ["REQ-DEMO-A"], "write_paths": [JAVA],
               "contract_context_ref": CONTRACT}
    generate_chain.generate(root, RUN, _lots_document([contract_lot, backend]), persist=True)
    ordinary = json.loads((folder / "templates" / f"{MODULE}.skeleton.json").read_text("utf-8"))
    planning = generate_chain.contract_skeleton(root, RUN, MODULE, E2E_REQS)
    assert canonical(planning) == canonical(ordinary)
    assert ordinary["reused_endpoints"] == ["GET /api/demo-widget", "POST /api/demo-widget"]
    assert ordinary["extended_endpoints"] == ["POST /api/demo-widget"]
    # And the real (unpatched) M2 path reuses a contract built for it: it
    # declares the extended POST; the reused-only GET must not be redeclared.
    text = contract_for(planning)
    (root / CONTRACT).parent.mkdir(parents=True, exist_ok=True)
    (root / CONTRACT).write_text(text)
    git(root, "add", "-A")
    _commit(root, "contract")
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    assert not [x for x in out if x["area"] == "CONTRATO"]
    assert all(x["contract_reuse"]["sha256"] == sha(text) for x in out)
    # Redeclaring the reused-only GET is a semantic gap: an extension lot.
    doc = yaml.safe_load(text)
    doc["paths"]["/api/demo-widget"]["get"] = {
        "operationId": "demo_widget_get", "x-requirement-ids": ["REQ-DEMO-B"],
        "responses": {"200": {"description": "ok"}}}
    (root / CONTRACT).write_text(yaml.safe_dump(doc, sort_keys=True))
    git(root, "add", "-A")
    _commit(root, "contract get")
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    assert [x["id"] for x in out if x["area"] == "CONTRATO"] == ["SOL-CC9"]


# ---- R7: real chain_lots regeneration after integrating a lot keeps the refs

def test_r7_chain_lots_regeneration_after_integration_keeps_reused_refs(tmp_path, skeleton):
    import chain_lots
    import pending_plan_refresh as ppr
    from chain_contract import validate_plan
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    _generate(root, lots, page=page, lib=lib)          # writes the run inputs
    document = _lots_document(lots)
    first = generate_chain.generate(root, RUN, document, persist=False)
    bindings = validate_plan(first["plan"], document, RUN)
    folder = root / "pilot/runs" / RUN
    for path, template in first["templates"].items():
        generate_chain.save(root / path, template)
    (folder / "lots.json").write_bytes(canonical(document))
    (folder / "state.json").write_bytes(canonical(
        {"lots_sha256": hashlib.sha256(canonical(document)).hexdigest()}))
    (folder / "chain_plan.json").write_bytes(canonical(first["plan"]))
    git(root, "add", "-A")
    _commit(root, "plan")
    # Integrate the BACKEND lot: its file changes in main.
    backend = next(x for x in lots if x["area"] == "BACKEND")
    frontend = next(x for x in lots if x["area"] == "FRONTEND")
    (root / JAVA).parent.mkdir(parents=True, exist_ok=True)
    (root / JAVA).write_text("class DemoWidgetController {}\n")
    git(root, "add", "-A")
    _commit(root, "integrate backend")
    completed = {backend["id"]: {"lot_id": backend["id"], "expected_files": backend["write_paths"],
                                 "task_name": bindings[backend["id"]]["task_name"]}}
    stored_lots = (folder / "lots.json").read_bytes()
    assert ppr.refresh(root, RUN, completed) == []
    binding = bindings[frontend["id"]]
    stored = json.loads((root / binding["template_path"]).read_text("utf-8"))
    fresh = chain_lots.regenerate_template(root, RUN, binding, completed, stored)
    assert fresh == stored
    after = json.loads((folder / "lots.json").read_bytes())
    assert (folder / "lots.json").read_bytes() == stored_lots
    regenerated = {x["id"]: x for x in after["lots"]}
    assert regenerated[frontend["id"]]["characterization_ref"] == frontend["characterization_ref"]
    for lot in after["lots"]:
        assert lot["contract_reuse"] == next(x for x in lots if x["id"] == lot["id"])["contract_reuse"]
        assert lot["contract_context_ref"] == CONTRACT
    assert rel in fresh["task_spec"]["protected_path_patterns"]


# =============================================================== R6.1, R1.1, R5.1 (GPT R2)

def _with_secret(text):
    doc = yaml.safe_load(text)
    body = doc["paths"]["/api/demo-widget"]["post"]["requestBody"]["content"]["application/json"]
    body["example"] = {"password": "hunter2-demo"}
    return yaml.safe_dump(doc, sort_keys=True)


DUPLICATED = dict(copy.deepcopy(SKELETON), reused_endpoints=["POST /api/demo-widget"])


@pytest.mark.parametrize("case,skeleton_value,contract,expected", [
    ("valid_no_secret", SKELETON, lambda: contract_for(SKELETON), "REUSE"),
    ("short_no_secret", SKELETON, lambda: contract_for(SKELETON, ["REQ-DEMO-A"]), "LOT"),
    ("secret_full", SKELETON, lambda: _with_secret(contract_for(SKELETON)), "BLOCK"),
    ("secret_short", SKELETON, lambda: _with_secret(contract_for(SKELETON, ["REQ-DEMO-A"])), "BLOCK"),
    ("secret_duplicated", DUPLICATED, lambda: _with_secret(contract_for(SKELETON)), "BLOCK"),
])
def test_r6_1_secret_blocks_whatever_other_defects(tmp_path, monkeypatch, case,
                                                    skeleton_value, contract, expected):
    monkeypatch.setattr(generate_chain, "contract_skeleton",
                        lambda *a: copy.deepcopy(skeleton_value))
    root = repo(tmp_path, {CONTRACT: contract()})
    if expected == "BLOCK":
        with pytest.raises(plan_lots.PlanningBlocked,
                           match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:CONTRACT_SECRET_EXAMPLE$"):
            plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
        return
    out = plan_lots._t2_contract_lots(FIXTURE, fe_lots(), root, RUN)
    contract_lots = [x["id"] for x in out if x["area"] == "CONTRATO"]
    if expected == "REUSE":
        assert contract_lots == [] and all("contract_reuse" in x for x in out)
    else:
        assert contract_lots == ["SOL-CC9"] and not any("contract_reuse" in x for x in out)


def test_r6_1_secret_with_short_coverage_is_reported_last_by_validate(tmp_path):
    """The counterexample: validate() alone stops at coverage, never at the secret."""
    from contract_validate import ContractBlocked, validate
    root = repo(tmp_path, {CONTRACT: _with_secret(contract_for(SKELETON, ["REQ-DEMO-A"]))})
    with pytest.raises(ContractBlocked, match="CONTRACT_REQ_COVERAGE_MISSING"):
        validate(root / CONTRACT, copy.deepcopy(SKELETON), MODULE)


def test_r1_1_symlinked_intermediate_directory_is_invalid(tmp_path):
    rel = "frontend/visible-tests/demo.json"
    root = repo(tmp_path, {rel: b"{}", "elsewhere/demo.json": b"{}"})
    assert baseline_artifact.versioned(root, rel)[0] == baseline_artifact.OK
    import shutil
    shutil.rmtree(root / "frontend/visible-tests")
    (root / "frontend/visible-tests").symlink_to(root / "elsewhere", target_is_directory=True)
    assert (root / rel).read_bytes() == b"{}"        # same bytes through the link
    assert baseline_artifact.versioned(root, rel) == (baseline_artifact.INVALID, None)
    shutil.rmtree(root / "frontend")                  # now a symlinked top-level dir
    (root / "frontend").symlink_to(root / "elsewhere", target_is_directory=True)
    assert baseline_artifact.versioned(root, "frontend/demo.json")[0] == baseline_artifact.INVALID


def test_r5_1_nul_byte_paths_are_rejected_before_git(tmp_path):
    assert baseline_artifact.versioned(tmp_path, "frontend/visible-tests/a\x00.json") == (
        baseline_artifact.INVALID, None)
    assert not baseline_artifact._safe("contracts/demo\x00.openapi.yaml")


@pytest.mark.parametrize("field,value", [
    ("suite_path", "frontend/visible-tests/sol-k\x00.json"),
    ("characterized_files", ["frontend/src/app/demo-widget/page\x00.tsx"]),
])
def test_r5_1_nul_byte_in_characterization_ref_is_reference_error(tmp_path, skeleton, field, value):
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    bad = copy.deepcopy(lots)
    next(x for x in bad if x["area"] == "FRONTEND")["characterization_ref"][field] = value
    with pytest.raises(ValueError, match=r"^CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:REFERENCIA$"):
        _generate(root, bad, page=page, lib=lib)


def test_r5_1_nul_byte_in_contract_reference_is_reference_error(tmp_path, skeleton):
    root, lots, rel, page, lib = _both(tmp_path, skeleton)
    bad = copy.deepcopy(lots)
    for lot in bad:
        lot["contract_context_ref"] = "contracts/demo\x00.openapi.yaml"
        lot["contract_reuse"]["path"] = "contracts/demo\x00.openapi.yaml"
    with pytest.raises(ValueError, match=r"^T2_CONTRACT_EXISTENTE_INVALIDO:REFERENCIA$"):
        _generate(root, bad, page=page, lib=lib)
