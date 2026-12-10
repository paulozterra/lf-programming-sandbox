"""CHG-0913: reuse of a file an earlier lot of the same request changed.

Hermetic (tmp_path only): the shared criterion (reuse_evidence), the Worker's
pre-acceptance check (reuse_guard.check) and its gate (native_run._reuse_gate,
also the examiner's T40 control). The registration and the real req-1226 lot
are rehearsed by route-rehearsal.yml (kind reuse-attested).
"""
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "vendor/programming-agent/src"))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))

import native_run  # noqa: E402
import reuse_evidence as ev  # noqa: E402
from reuse_guard import check, DuplicateComponent  # noqa: E402

REQ = "req-990013"
REPORT = f"pilot/runs/{REQ}/reuse_assessment.json"
REUSED = "apps/time-service/src/main/java/demo/AuthController.java"
WRITE = "frontend/src/app/demo/page.tsx"
MERGE = "5b28cc55b4c5380340a6515489325423c2640f10"
BEFORE = "public class AuthController {\npublic String login(String user) { return user; }\n}\n"
AFTER = BEFORE + "// lot 1\n"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write(root: Path, rel: str, text: str) -> None:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text, "utf-8")


def entry(**over) -> dict:
    row = {"request": REQ, "lot": "SOL-001", "area": "BACKEND", "status": "ATTESTED",
           "merge_sha": MERGE, "files": [{"path": REUSED, "sha256": sha(AFTER)}]}
    row.update(over)
    return row


def tree(root: Path, *, current: str = AFTER, entries=None, lots=None) -> Path:
    """T7 pinned BEFORE; lot 1 (SOL-001) writes REUSED; lot 2 reuses it."""
    write(root, REUSED, current)
    write(root, WRITE, "export default function Page() { return null; }\n")
    write(root, REPORT, json.dumps({
        "schema_version": "T7_REUSE_ASSESSMENT_V1",
        "obligations": [{"reuse_context": [{"path": REUSED, "sha256": sha(BEFORE)}]}]}))
    write(root, f"pilot/runs/{REQ}/lots.json", json.dumps({"lots": lots if lots is not None else [
        {"id": "SOL-001", "area": "BACKEND", "write_paths": [REUSED]},
        {"id": "SOL-002", "area": "FRONTEND", "write_paths": [WRITE]}]}))
    if entries is not None:
        write(root, ev.REGISTRY, json.dumps({"schema_version": ev.REGISTRY_SCHEMA,
                                             "entries": entries}))
    return root


def resolve(root: Path, current: str = AFTER) -> dict:
    return ev.attested_change(root, REPORT, REUSED, sha(BEFORE), sha(current))


# --- the shared criterion ---------------------------------------------------

def test_attested_change_of_the_same_request_is_accepted_with_both_shas(tmp_path):
    found = resolve(tree(tmp_path, entries=[entry()]))
    assert found == {"path": REUSED, "t7_sha256": sha(BEFORE), "sha256": sha(AFTER),
                     "request": REQ, "lot": "SOL-001", "merge_sha": MERGE}


@pytest.mark.parametrize("entries, what", [
    (None, ev.NO_REGISTRY),                                              # no registry
    ([], ev.NO_ATTESTATION),                                             # nothing attests it
    ([entry(status="NO_DERIVABLE")], ev.NO_ATTESTATION),                 # not attested
    ([entry(request="req-1005")], ev.NO_ATTESTATION),                    # another request
    ([entry(lot="SOL-002")], ev.NO_ATTESTATION),                         # lot that does not write it
    ([entry(lot="SOL-404")], ev.NO_ATTESTATION),                         # lot not in the request
    ([entry(files=[{"path": REUSED, "sha256": sha(BEFORE + "x")}])], ev.NO_ATTESTATION),
    ([entry(files=[{"path": WRITE, "sha256": sha(AFTER)}])], ev.NO_ATTESTATION),
    ([entry(merge_sha="not-a-sha")], ev.NO_ATTESTATION),
])
def test_anything_short_of_an_attested_integration_stays_closed(tmp_path, entries, what):
    tree(tmp_path, entries=entries)
    with pytest.raises(ev.ReuseEvidenceMissing) as exc:
        resolve(tmp_path)
    # The code names what was missing and the file (no log reading needed).
    assert str(exc.value) == f"REUTILIZACION_INDETERMINADA:{what}:{REUSED}"


def test_registry_and_lots_must_be_regular_and_well_formed(tmp_path):
    tree(tmp_path, entries=[entry()])
    (tmp_path / f"pilot/runs/{REQ}/lots.json").unlink()
    with pytest.raises(ev.ReuseEvidenceMissing, match=ev.NO_LOTS):
        resolve(tmp_path)
    tree(tmp_path, entries=[entry()])
    real = tmp_path / "elsewhere.json"
    real.write_text((tmp_path / ev.REGISTRY).read_text())
    (tmp_path / ev.REGISTRY).unlink()
    os.symlink(real, tmp_path / ev.REGISTRY)
    with pytest.raises(ev.ReuseEvidenceMissing, match=ev.NO_REGISTRY):
        resolve(tmp_path)
    (tmp_path / ev.REGISTRY).unlink()
    write(tmp_path, ev.REGISTRY, json.dumps({"schema_version": "OTHER", "entries": [entry()]}))
    with pytest.raises(ev.ReuseEvidenceMissing, match=ev.NO_REGISTRY):
        resolve(tmp_path)


def test_report_outside_a_request_folder_is_not_evidence(tmp_path):
    tree(tmp_path, entries=[entry()])
    with pytest.raises(ev.ReuseEvidenceMissing, match=ev.NO_REPORT):
        ev.attested_change(tmp_path, "pilot/other/reuse_assessment.json", REUSED,
                           sha(BEFORE), sha(AFTER))


def test_several_attesting_entries_resolve_deterministically(tmp_path):
    other = "0" * 40
    tree(tmp_path, entries=[entry(), entry(merge_sha=other)])
    assert resolve(tmp_path)["merge_sha"] == other


# --- the Worker's check (reuse_guard) -----------------------------------------

def context():
    return [{"path": REUSED, "sha256": sha(BEFORE)}]


def benign():
    return (f"diff --git a/{WRITE} b/{WRITE}\n--- a/{WRITE}\n+++ b/{WRITE}\n"
            "@@ -1,1 +1,2 @@\n export default function Page() { return null; }\n+// ok\n")


def test_check_without_the_report_keeps_the_old_rule(tmp_path):
    tree(tmp_path, entries=[entry()])
    with pytest.raises(DuplicateComponent) as exc:
        check(tmp_path, benign(), context(), writable=[WRITE])
    assert str(exc.value) == "REUTILIZACION_INDETERMINADA"


def test_check_accepts_an_attested_change_and_still_rejects_an_unattested_one(tmp_path):
    tree(tmp_path, entries=[entry()])
    check(tmp_path, benign(), context(), writable=[WRITE], evidence_report=REPORT)
    tree(tmp_path, entries=[])
    with pytest.raises(DuplicateComponent) as exc:
        check(tmp_path, benign(), context(), writable=[WRITE], evidence_report=REPORT)
    assert str(exc.value) == f"REUTILIZACION_INDETERMINADA:{ev.NO_ATTESTATION}:{REUSED}"


def test_unchanged_file_needs_no_registry_at_all(tmp_path):
    tree(tmp_path, current=BEFORE, entries=None)
    check(tmp_path, benign(), context(), writable=[WRITE], evidence_report=REPORT)


def test_a_file_in_the_write_scope_keeps_blocking_as_before(tmp_path):
    tree(tmp_path, entries=[entry()])
    with pytest.raises(DuplicateComponent) as exc:
        check(tmp_path, benign(), context(), writable=[WRITE, REUSED], evidence_report=REPORT)
    assert str(exc.value) == "REUTILIZACION_INDETERMINADA"


def test_modifying_the_reused_file_is_still_a_duplicate_first(tmp_path):
    tree(tmp_path, entries=[entry()])
    patch = (f"diff --git a/{REUSED} b/{REUSED}\n--- a/{REUSED}\n+++ b/{REUSED}\n"
             "@@ -1,1 +1,2 @@\n public class AuthController {\n+// change\n")
    with pytest.raises(DuplicateComponent, match="DUPLICA_COMPONENTE_EXISTENTE:reuse_context:"):
        check(tmp_path, patch, context(), writable=[WRITE], evidence_report=REPORT)


def test_copying_the_attested_component_is_still_rejected(tmp_path):
    """The attested current bytes are the ones compared for duplicates."""
    tree(tmp_path, entries=[entry()])
    copy = "frontend/src/app/demo/Copy.java"
    write(tmp_path, copy, "public class Copy {\n}\n")
    patch = (f"diff --git a/{copy} b/{copy}\n--- a/{copy}\n+++ b/{copy}\n"
             "@@ -1,2 +1,3 @@\n public class Copy {\n"
             "+public String login(String user) { return user; }\n }\n")
    with pytest.raises(DuplicateComponent, match="DUPLICA_COMPONENTE_EXISTENTE:signature:"):
        check(tmp_path, patch, context(), writable=[WRITE, copy], evidence_report=REPORT)


# --- the gate (Worker pre-acceptance and T40 control) -------------------------

def raw_task():
    return {"context_path_patterns": [REUSED, REPORT], "write_path_patterns": [WRITE]}


def test_gate_passes_an_attested_change_and_keeps_its_public_text_otherwise(tmp_path):
    tree(tmp_path, entries=[entry()])
    assert native_run._reuse_gate(tmp_path, raw_task(), benign()) == (True, None)
    tree(tmp_path, entries=[entry(request="req-1005")])
    # Public feedback keeps the bare code, exactly as before.
    assert native_run._reuse_gate(tmp_path, raw_task(), benign()) == (
        True, "REUTILIZACION_INDETERMINADA")


def test_t37_replay_passes_the_report_only_to_a_guard_that_takes_it():
    source = (ROOT / "pilot/orchestrator/route_tool_defect.py").read_text("utf-8")
    assert "'evidence_report' in inspect.signature(check).parameters" in source


# --- observability: CP3.6 keeps the file the code names -----------------------

def _cp36_code(monkeypatch, stderr_line):
    sys.path.insert(0, str(ROOT / "pilot/orchestrator"))
    import subprocess
    import chain_lots
    monkeypatch.setattr(chain_lots.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 1, "", "other line\n" + stderr_line + "\n"))
    with pytest.raises(ValueError) as exc:
        chain_lots.run("python3", "pilot/orchestrator/prepare_native_lot.py")
    return chain_lots, str(exc.value)


def test_cp36_issue_code_names_the_file_and_the_missing_evidence(monkeypatch):
    f = "apps/time-service/src/main/java/lf/sandbox/time/auth/AuthController.java"
    line = ("CP35_BLOCKED:REGISTER_CONTEXT_BLOCK:REUTILIZACION_INDETERMINADA:"
            f"SHA_SIN_INTEGRACION_ATESTIGUADA:{f}:INSPECT_BRANCH_BEFORE_RETRY")
    chain_lots, raw = _cp36_code(monkeypatch, line)
    code = chain_lots.safe_failure_code(ValueError(raw))
    assert code == ("CP36_COMMAND_FAILED:prepare_native_lot.py:CP35_BLOCKED:REGISTER_CONTEXT_BLOCK:"
                    f"REUTILIZACION_INDETERMINADA:SHA_SIN_INTEGRACION_ATESTIGUADA:{f}")


@pytest.mark.parametrize("tail, kept", [
    ("CP35_BLOCKED:REGISTER_CONTEXT_BLOCK:REUTILIZACION_INDETERMINADA:INSPECT_BRANCH_BEFORE_RETRY",
     "CP35_BLOCKED:REGISTER_CONTEXT_BLOCK:REUTILIZACION_INDETERMINADA:INSPECT_BRANCH_BEFORE_RETRY"),
    ("CP35_BLOCKED:X_BLOCK:apps/../etc/passwd:INSPECT_BRANCH_BEFORE_RETRY", "CP35_BLOCKED:X_BLOCK"),
    ("CP35_BLOCKED:X_BLOCK:apps/a b/c.java", "CP35_BLOCKED:X_BLOCK"),
    ("CP35_BLOCKED:X_BLOCK:" + "a/" * 100 + "b", "CP35_BLOCKED:X_BLOCK"),
])
def test_cp36_keeps_only_a_bounded_safe_path(monkeypatch, tail, kept):
    chain_lots, raw = _cp36_code(monkeypatch, tail)
    assert raw.endswith("COMMAND_FAILED:prepare_native_lot.py:" + kept)
