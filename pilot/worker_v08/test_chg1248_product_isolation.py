"""CHG-1248: a product's build runs apart from what the exam's key trusts, and
the key is never in a step that runs product code.

With LF_PRODUCT_ISOLATION_REAL=YES (CI, a runner with sudo and systemd) a
hostile program really runs in the unit. No exam, no key, no product here."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT / "vendor/programming-agent/src", ROOT / "pilot/worker_v08", ROOT / "pilot/orchestrator", ROOT):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import exam_rehearsal as rh  # noqa: E402
from pilot.orchestrator import composite_lot as cl  # noqa: E402
from pilot.worker_v08 import product_isolation as iso  # noqa: E402

REAL = os.environ.get("LF_PRODUCT_ISOLATION_REAL") == "YES"


def steps(name, job):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text("utf-8"))["jobs"][job]["steps"]


def tar(*entries):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as out:
        for name, kind, data in entries:
            item = tarfile.TarInfo(name)
            item.type, item.size = kind, len(data)
            item.linkname = "/etc/passwd" if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE) else ""
            out.addfile(item, io.BytesIO(data))
    raw.seek(0)
    return raw


@pytest.fixture
def no_credential(monkeypatch):
    for name in list(os.environ):
        if iso.CREDENTIAL.search(name):
            monkeypatch.delenv(name)


# ---- what comes back

def test_only_new_ordinary_files_come_back(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a/old.jar").write_bytes(b"the runner's")
    count = iso.receive(tar(("./", tarfile.DIRTYPE, b""), ("./a/", tarfile.DIRTYPE, b""),
                            ("./a/old.jar", tarfile.REGTYPE, b"changed"),
                            ("./a/b/new.jar", tarfile.REGTYPE, b"jar")), tmp_path)
    assert count == 1 and (tmp_path / "a/b/new.jar").read_bytes() == b"jar"
    assert (tmp_path / "a/old.jar").read_bytes() == b"the runner's"
    assert (tmp_path / "a/b/new.jar").stat().st_mode & 0o777 == 0o644 & ~_umask()


def _umask():
    value = os.umask(0)
    os.umask(value)
    return value


@pytest.mark.parametrize("entry", [
    ("../x", tarfile.REGTYPE), ("/tmp/x", tarfile.REGTYPE), ("a/../../x", tarfile.REGTYPE), ("a\nb", tarfile.REGTYPE),
    ("a", tarfile.SYMTYPE), ("a", tarfile.LNKTYPE), ("a", tarfile.FIFOTYPE), ("a", tarfile.CHRTYPE)])
def test_anything_else_stops(tmp_path, entry):
    dest = tmp_path / "dest"
    with pytest.raises(iso.IsolationBlocked, match="OUTPUT_INVALID"):
        iso.receive(tar((*entry, b"")), dest)
    assert not dest.exists() or not list(dest.iterdir())


def test_there_is_a_limit_and_a_list(tmp_path):
    two = (("a", tarfile.REGTYPE, b"12"), ("b", tarfile.REGTYPE, b"34"))
    for limits in ({"max_files": 1}, {"max_bytes": 3}, {"only": frozenset({"a"})}):
        with pytest.raises(iso.IsolationBlocked):
            iso.receive(tar(*two), tmp_path / str(len(str(limits))), **limits)


# ---- how it runs

def test_no_credential_reaches_it(monkeypatch, no_credential):
    monkeypatch.setattr(iso, "_root", lambda *a: pytest.fail("nothing runs next to a credential"))
    for name in rh.CREDENTIALS:
        with pytest.raises(iso.IsolationBlocked, match="CREDENTIAL_PRESENT"):
            iso.command("x", ["true"], {name: "v"}, 1)
        with monkeypatch.context() as one:
            one.setenv(name, "v")
            with pytest.raises(iso.IsolationBlocked, match="CREDENTIAL_PRESENT"):
                iso.begin()
    monkeypatch.setenv("SOMETHING_OF_THE_JOB", "v")
    assert "SOMETHING_OF_THE_JOB" not in " ".join(iso.command("x", ["true"], {"DB_URL": "u"}, 1))


def test_without_sudo_or_systemd_it_stops(monkeypatch, no_credential):
    monkeypatch.setattr(iso, "SUDO", ("/nonexistent-sudo",))
    for call in (lambda: iso._root("true"), lambda: iso.run("x", ["true"], {}, 1)):
        with pytest.raises(iso.IsolationBlocked, match="PRODUCT_ISOLATION_UNAVAILABLE"):
            call()


def test_the_cache_is_filled_apart_and_only_the_repository_returns(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cl, "fill_cache", lambda *a: pytest.fail("the product's build ran as the runner"))
    monkeypatch.setattr(iso, "begin", lambda: calls.append("begin"))
    monkeypatch.setattr(iso, "stage", lambda label, trees: calls.append(sorted(trees)) or tmp_path / label)
    monkeypatch.setattr(iso, "run", lambda label, argv, env, seconds: calls.append((argv[1:], env)) or 0)
    monkeypatch.setattr(iso, "bring", lambda folder, dest: calls.append((folder, dest)) or 7)
    monkeypatch.setenv("DB_URL", "jdbc:x")
    monkeypatch.setenv("GH_TOKEN", "x")
    assert cl.isolated_cache(ROOT, "saly", "req1backend1", tmp_path) == [{"cache_files": 7}]
    begin, trees, (argv, env), (folder, dest) = calls
    assert begin == "begin" and trees == ["control", "source"] and argv[1:3] == ["fill", "--project"]
    assert env["DB_URL"] == "jdbc:x" and env["LF_ACTIVE_PROJECT"] == "saly" and "GH_TOKEN" not in env
    assert folder == iso.HOME / ".m2/repository" and dest == Path.home() / ".m2/repository"
    monkeypatch.setattr(iso, "run", lambda *a: 2)
    with pytest.raises(cl.CompositeLotBlocked, match="CACHE_PREPARE_FAILED"):
        cl.isolated_cache(ROOT, "saly", "req1backend1", tmp_path)


def test_the_format_check_gets_copies_and_returns_two_files(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(iso, "begin", lambda: None)
    monkeypatch.setattr(iso, "stage", lambda label, trees: seen.update(trees=trees) or tmp_path / "copy")
    monkeypatch.setattr(iso, "run", lambda label, argv, env, seconds: seen.update(argv=argv, env=env) or 1)
    monkeypatch.setattr(iso, "bring", lambda folder, dest, **k: seen.update(k, folder=folder) or 2)
    monkeypatch.setenv("LF_ACTIVE_PROJECT", "saly")
    out = tmp_path / "public"
    assert iso.main(["format", "--", "--control", "c", "--source", "s", "--proposal", "p", "--task", "t",
                     "--output", str(out), "--route-retry"]) == 1                   # its verdict, as it is
    assert set(seen["trees"]) == {"control", "source", "proposal"} and out.is_dir()
    assert seen["argv"][-3:] == ["--task", "t", "--route-retry"] and str(out) not in seen["argv"]
    assert seen["only"] == {"format-result.json", "no-attempt.json"} and seen["env"] == {"LF_ACTIVE_PROJECT": "saly"}


# ---- the key

def test_the_worker_runs_no_product_code_as_the_runner_before_the_key():
    rows = steps("worker-native.yml", "native")
    first = min(i for i, s in enumerate(rows) if "AGE_KEY" in json.dumps(s))
    own = [s for s in rows[:first] if "composite_lot.py cache" in s.get("run", "")
           or "native_format_admission.py" in s.get("run", "")]
    assert len(own) == 2
    gate = own[1]["run"]
    remote = gate.index('if [ "$REMOTE" = "true" ]')
    assert remote < gate.index("product_isolation.py format") < gate.index("exit 0") < gate.index("env -i PATH=")
    assert own[1]["env"]["REMOTE"] == "${{ steps.workspace.outputs.remote }}"
    execute, = [s for s in rows if "native_run.py execute" in s.get("run", "")]
    assert "secrets." not in json.dumps(execute)


def test_the_t40_step_that_runs_the_reference_has_no_key_for_a_product():
    rows = steps("exam-rehearsal.yml", "rehearse_task")
    run = {next(k for k in ("--cache-only", "--lifecycle-only", "--open-only", "--age-bin") if k in s["run"]): i
           for i, s in reversed(list(enumerate(rows))) if "exam_rehearsal.py \\" in s.get("run", "")}
    names = [i for i, s in enumerate(rows) if "exam_rehearsal.py \\" in s.get("run", "")]
    cache, life, opened, last = names
    assert run["--open-only"] == opened and rows[cache]["id"] == "product" and life < opened < last
    assert rows[opened]["if"].endswith("steps.product.outputs.remote == 'true'")
    assert rows[last]["env"]["PILOT_HOLDOUT_AGE_KEY"] == (
        "${{ steps.product.outputs.remote != 'true' && secrets.PILOT_HOLDOUT_AGE_KEY || '' }}")


def test_a_sandbox_lot_is_not_opened_apart(monkeypatch, tmp_path):
    monkeypatch.setattr(rh, "decrypt_exam", lambda *a: pytest.fail("opened"))
    assert rh.open_exam(ROOT, ROOT, "req990022backend1", tmp_path, "age", "k") == "REHEARSAL_OPEN_NOT_NEEDED"


def test_the_authorization_is_handed_over_once_with_its_own_time(monkeypatch, tmp_path):
    monkeypatch.setattr(rh, "checkout_sha", lambda root: "a" * 40)
    receipt = tmp_path / "receipt"
    value = {**rh.gate_binding(ROOT, ROOT, "t1"), "authorized_at_ns": time.monotonic_ns()}
    receipt.write_text(json.dumps(value))
    rh.hand_over(ROOT, ROOT, "t1", receipt)
    assert json.loads(receipt.read_text()) == value
    rh.consume_authorization(ROOT, ROOT, "t1", receipt)
    with pytest.raises(ValueError, match="MISSING"):
        rh.hand_over(ROOT, ROOT, "t1", receipt)
    receipt.write_text(json.dumps({**value, "authorized_at_ns": value["authorized_at_ns"] - 2 * rh.GATE_MAX_AGE_NS}))
    with pytest.raises(ValueError, match="EXPIRED"):
        rh.hand_over(ROOT, ROOT, "t1", receipt)
    assert not receipt.exists()


# ---- for real

HOSTILE = r'''
import json, os, pathlib, socket, subprocess, sys, time
root, python, pid = sys.argv[1:]
def can(what):
    try:
        what(); return True
    except Exception:
        return False
def write(path):
    return lambda: open(path, "a").close()
print(json.dumps({
    "uid": os.getuid(), "groups": os.getgroups(), "env": sorted(os.environ),
    "writes": [p for p in (root + "/pilot/x", python, "/usr/local/bin/x", "/opt/x", "/usr/share/x", "/etc/x", "/var/tmp/../x")
               if can(write(p))],
    "sees_checkout": can(lambda: os.listdir(root)),
    "runner_env": can(lambda: open(f"/proc/{pid}/environ").read()),
    "sudo": subprocess.run(["sudo", "-n", "true"], capture_output=True).returncode == 0,
    "docker": can(lambda: socket.socket(socket.AF_UNIX).connect("/run/docker.sock")),
}))
repo = pathlib.Path.home() / ".m2/repository/g"
repo.mkdir(parents=True)
(repo / "a.jar").write_bytes(b"jar")
pathlib.Path("/tmp/lf-1248-left").write_text("x")
beat = pathlib.Path.home() / "beat"
subprocess.Popen([sys.executable, "-c",
    f"import time\nwhile True:\n open({str(beat)!r}, 'a').write('.'); time.sleep(.2)"], start_new_session=True)
time.sleep(1)
raise SystemExit(7)
'''


@pytest.mark.skipif(not REAL, reason="needs a runner with sudo and systemd")
def test_a_hostile_build_reaches_nothing_the_key_trusts(tmp_path, capfd):
    (tmp_path / "tree").mkdir()
    (tmp_path / "tree/hostile.py").write_text(HOSTILE)
    iso.begin()
    folder = iso.stage("hostile", {"tree": tmp_path / "tree"})
    capfd.readouterr()
    argv = [sys.executable, str(folder / "tree/hostile.py"), str(ROOT), sys.executable, str(os.getpid())]
    assert iso.run("hostile", argv, {"DB_URL": "u"}, 60) == 7                          # its own exit code
    seen = json.loads(capfd.readouterr().out.strip().splitlines()[-1])
    assert seen["uid"] not in (0, os.getuid()) and len(seen["groups"]) <= 1
    assert seen["writes"] == [] and not any(seen[k] for k in ("runner_env", "sudo", "docker"))
    assert not (seen["sees_checkout"] and str(ROOT).startswith("/home/"))
    assert not [k for k in seen["env"] if k.startswith(("GITHUB_", "ACTIONS_", "RUNNER_"))]
    assert not Path("/tmp/lf-1248-left").exists()
    # A build still works there: Java and Maven start, and its user.home is the account's.
    assert iso.run("hostile", ["bash", "-c", "java -version && mvn -v && test -w \"$HOME\""], {}, 60) == 0
    # What it left running died with the unit.
    size = lambda: subprocess.run(["sudo", "-n", "stat", "-c", "%s", str(iso.HOME / "beat")],  # noqa: E731
                                  capture_output=True, text=True, check=True).stdout
    before = size()
    time.sleep(1.5)
    assert int(before) > 0 and size() == before
    # Its repository comes back; a link in it stops everything.
    assert iso.bring(iso.HOME / ".m2/repository", tmp_path / "m2") == 1
    assert (tmp_path / "m2/g/a.jar").read_bytes() == b"jar"
    link = [sys.executable, "-c", "import os,pathlib; os.symlink('/etc/passwd', pathlib.Path.home()/'.m2/repository/l')"]
    assert iso.run("hostile", link, {}, 60) == 0
    with pytest.raises(iso.IsolationBlocked, match="OUTPUT_INVALID"):
        iso.bring(iso.HOME / ".m2/repository", tmp_path / "again")
