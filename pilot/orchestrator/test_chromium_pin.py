"""CHG-0910: the pinned Chromium (chromium_pin.json) and its copy for the examiner."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from pilot.orchestrator import chromium_pin as cp

ROOT = Path(__file__).resolve().parents[2]
ENV_SCRIPT = ROOT / "pilot/orchestrator/examiner_env.sh"
MIRROR_YML = ROOT / ".github/workflows/chromium-pin-mirror.yml"
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="exec bits and symlinks: POSIX only")


def test_manifest_describes_the_playwright_the_route_pins():
    """The lint: a Playwright bump without a new manifest blocks here, naming the fix."""
    pin = cp.load()
    assert cp.check(pin)["status"] == "CHROMIUM_PIN_OK"
    assert pin["playwright"] == cp.required_playwright()
    assert pin["executable"] == "chrome-linux/headless_shell"
    assert pin["official_url"].endswith(f"/builds/chromium/{pin['revision']}/chromium-headless-shell-linux.zip")
    assert re.fullmatch(r"[0-9a-f]{64}", pin["archive_sha256"]) and re.fullmatch(r"[0-9a-f]{64}", pin["tree_sha256"])
    assert cp.mirror_url(pin) == ("https://github.com/paulozterra/lf-programming-sandbox/releases/download/"
                                  f"lf-chromium-headless-shell-{pin['revision']}/"
                                  f"chromium-headless-shell-linux-{pin['revision']}.zip")
    assert (ROOT / pin["mirror"]["notice"]).is_file()


def test_a_playwright_bump_without_a_new_manifest_is_stale(tmp_path):
    requirements = tmp_path / "req.txt"
    requirements.write_text("PyYAML==6.0.3\nplaywright==1.99.0\n")
    with pytest.raises(cp.PinError) as err:
        cp.check(cp.load(), requirements)
    assert err.value.status == "CHROMIUM_PIN_STALE"
    assert "chromium_pin.py refresh" in err.value.detail and "chromium-pin-mirror.yml" in err.value.detail


def test_installed_playwright_installs_the_pinned_revision():
    bundled = cp.bundled_browsers()
    if bundled is None or bundled[0] != cp.load()["playwright"]:
        pytest.skip("the pinned Playwright is not installed in this interpreter")
    version, entry = bundled
    pin = cp.load()
    assert (entry["revision"], entry["browserVersion"]) == (pin["revision"], pin["browser_version"])


# ---------------------------------------------------------------- fake build

def _build(tmp_path, body=b"#!/bin/sh\necho shell\n"):
    archive = tmp_path / "build.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(zipfile.ZipInfo("chrome-linux/"), b"")
        exe = zipfile.ZipInfo("chrome-linux/headless_shell")
        exe.external_attr = (0o100755 << 16)
        z.writestr(exe, body)
        data = zipfile.ZipInfo("chrome-linux/icudtl.dat")
        data.external_attr = (0o100644 << 16)
        z.writestr(data, b"icu")
    raw = archive.read_bytes()
    manifest = json.loads(cp.MANIFEST.read_text("utf-8"))
    manifest.update(revision="4242", archive_sha256=hashlib.sha256(raw).hexdigest(), archive_size=len(raw),
                    tree_sha256=cp.tree_of_zip(archive),
                    mirror={**manifest["mirror"], "tag": cp.mirror_tag("4242"), "asset": cp.mirror_asset("4242")})
    path = tmp_path / "pin.json"
    path.write_text(json.dumps(manifest))
    return archive, path, cp.load(path)


@POSIX
def test_fetch_installs_the_copy_and_verify_matches_the_archive(tmp_path):
    archive, _, pin = _build(tmp_path)
    browsers = tmp_path / "browsers"
    assert cp.verify(pin, browsers)["status"] == "CHROMIUM_PIN_ABSENT"
    result = cp.fetch(pin, browsers, archive.as_uri())
    assert result["status"] == "CHROMIUM_PIN_OK"
    folder = cp.browser_dir(browsers, pin)
    assert os.access(folder / "chrome-linux/headless_shell", os.X_OK)
    assert (folder / "INSTALLATION_COMPLETE").is_file()
    assert cp.tree_of_dir(folder) == pin["tree_sha256"]
    assert cp.fetch(pin, browsers, "file:///nowhere")["source"] == "installed"   # idempotent


def test_fetch_refuses_an_archive_that_is_not_the_pinned_one(tmp_path):
    archive, _, pin = _build(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    tampered, _, _ = _build(other, body=b"#!/bin/sh\necho other build\n")
    with pytest.raises(cp.PinError) as err:
        cp.fetch(pin, tmp_path / "browsers", tampered.as_uri())
    assert err.value.status == "CHROMIUM_PIN_HASH_MISMATCH"
    assert not cp.browser_dir(tmp_path / "browsers", pin).exists()
    with pytest.raises(cp.PinError) as err:
        cp.fetch(pin, tmp_path / "browsers", (tmp_path / "missing.zip").as_uri())
    assert err.value.status == "CHROMIUM_PIN_UNREACHABLE"


@POSIX
def test_the_old_fallback_link_is_never_the_pinned_build(tmp_path):
    """CHROMIUM_FALLBACK linked another build at the pinned path: verify says so
    and clear removes it, so nothing launches it as if it were the pinned one."""
    _, _, pin = _build(tmp_path)
    image = tmp_path / "image-shell"
    image.write_text("#!/bin/sh\n")
    image.chmod(0o755)
    folder = cp.browser_dir(tmp_path / "browsers", pin) / "chrome-linux"
    folder.mkdir(parents=True)
    (folder / "headless_shell").symlink_to(image)
    assert cp.verify(pin, tmp_path / "browsers")["status"] == "CHROMIUM_PIN_NOT_PINNED"
    assert cp.clear(pin, tmp_path / "browsers")["removed"] is True
    assert cp.verify(pin, tmp_path / "browsers")["status"] == "CHROMIUM_PIN_ABSENT"


def test_cli_prints_one_typed_json_line(tmp_path):
    archive, path, _ = _build(tmp_path)
    run = lambda *a: subprocess.run([sys.executable, "-I", str(ROOT / "pilot/orchestrator/chromium_pin.py"), *a,  # noqa: E731
                                     "--manifest", str(path)], capture_output=True, text=True, timeout=60)
    absent = run("verify", "--browsers", str(tmp_path / "b"))
    assert absent.returncode == 1 and json.loads(absent.stdout)["status"] == "CHROMIUM_PIN_ABSENT"
    bad = run("archive", "--out", str(tmp_path / "a.zip"), "--url", (tmp_path / "none.zip").as_uri())
    assert bad.returncode == 1 and json.loads(bad.stdout)["status"] == "CHROMIUM_PIN_UNREACHABLE"
    good = run("archive", "--out", str(tmp_path / "a.zip"), "--url", archive.as_uri())
    assert good.returncode == 0 and json.loads(good.stdout)["status"] == "CHROMIUM_PIN_OK"


# ------------------------------------------------------------- examiner_env.sh

def test_examiner_env_tries_the_worker_source_then_the_checked_copy_then_says_so():
    script = ENV_SCRIPT.read_text()
    section = script[script.index("# ---------------------------------------------------------------- Chromium"):
                     script.index("# ---------------------------------------------------------------- env file")]
    order = [section.index(x) for x in ("pin clear", "playwright install --with-deps --only-shell chromium",
                                        "pin fetch", "WARNING CHROMIUM_FALLBACK")]
    assert order == sorted(order)
    assert 'pinned() { pin verify >/dev/null 2>&1 && launch; }' in section
    assert "EXAMINER_ENV_PARTIAL:chromium-pinned-build:%s" in script and "return 3" in script
    assert 'die "chromium-pinned-build:$CHROMIUM_UNPINNED"' in section


@POSIX
def test_examiner_env_check_is_partial_when_chromium_is_not_the_pinned_build(tmp_path):
    """--check: every Worker tool present, but chromium_pin verify fails: exit 3,
    typed, never EXAMINER_ENV_READY."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    tools = {"lf-python": 'case "$*" in *chromium_pin.py*) echo \'{"status": "CHROMIUM_PIN_NOT_PINNED"}\'; exit 1;; esac; exit 0',
             "java": "echo 'openjdk version \"21.0.5\" 2024-10-15' >&2", "javac": "exit 0", "jar": "exit 0",
             "mvn": "echo 'Apache Maven 3.9.11'; echo 'Java version: 21.0.5, vendor: test'",
             "node": "echo v22.11.0", "npm": "echo 10.9.0", "psql": "echo 1", "pg_isready": "exit 0"}
    for name, body in tools.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body + "\n")
        (bin_dir / name).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "JAVA_HOME"}
    env.update(LF_EXAMINER_BIN_DIR=str(bin_dir), LF_EXAMINER_FIXED_PATH=f"{bin_dir}:/usr/bin:/bin",
               LF_EXAMINER_ENV_FILE=str(tmp_path / "none.env"))
    result = subprocess.run(["bash", str(ENV_SCRIPT), "--check"], env=env, capture_output=True, text=True, timeout=120)
    assert (result.returncode, result.stdout) == (3, "EXAMINER_ENV_PARTIAL:chromium-pinned-build:CHROMIUM_PIN_NOT_PINNED\n")


# ------------------------------------------------------- chromium-pin-mirror.yml

def test_mirror_workflow_publishes_only_a_checked_archive_and_never_replaces_one():
    import yaml
    data = yaml.safe_load(MIRROR_YML.read_text("utf-8"))
    on = data[True] if True in data else data["on"]
    assert set(on) == {"push", "workflow_dispatch"} and on["push"]["branches"] == ["main"]
    assert data["permissions"] == {"contents": "read"}
    job = data["jobs"]["mirror"]
    assert job["permissions"] == {"contents": "write"}
    runs = "\n".join(str(s.get("run", "")) for s in job["steps"])
    assert runs.index("chromium_pin.py archive") < runs.index("gh release upload")
    assert "--clobber" not in runs and "gh release delete" not in runs
    assert "chromium_pin.py fetch" in runs and "--prerelease --latest=false" in runs
