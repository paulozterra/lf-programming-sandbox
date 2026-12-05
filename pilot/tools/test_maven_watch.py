"""CHG-0782: Maven watcher (diagnostic only).

Unit tests run anywhere. The real test (LF_TEST_REAL_MAVEN_WATCH=YES, Linux
with a JDK and mvn) points Maven at a local server that accepts the
connection and never answers, and checks that the watcher's thread dump
shows the thread reading that socket, the connection to that host and port,
and the job summary; and that a fast mvn produces no dump and keeps its exit
code.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

import pytest

from pilot.tools import maven_watch as mw

ROOT = Path(__file__).resolve().parents[2]

DUMP = '''2026-12-03 10:00:00
Full thread dump OpenJDK 64-Bit Server VM (21.0.5+11-LTS mixed mode, sharing):

"main" #1 [1234] prio=5 os_prio=0 cpu=900.00ms elapsed=75.00s tid=0x00007f00 nid=1234 runnable  [0x00007f01]
   java.lang.Thread.State: RUNNABLE
\tat sun.nio.ch.Net.poll(java.base@21.0.5/Native Method)
\tat sun.nio.ch.NioSocketImpl.park(java.base@21.0.5/NioSocketImpl.java:191)
\tat sun.nio.ch.NioSocketImpl.read(java.base@21.0.5/NioSocketImpl.java:309)
\tat org.apache.http.impl.io.SessionInputBufferImpl.fillBuffer(SessionInputBufferImpl.java:153)
\tat org.eclipse.aether.transport.http.HttpTransporter.implGet(HttpTransporter.java:478)
\tat org.apache.maven.cli.MavenCli.main(MavenCli.java:206)

"Reference Handler" #9 [1240] daemon prio=10 os_prio=0 tid=0x00007f02 nid=1240 waiting on condition  [0x0]
   java.lang.Thread.State: RUNNABLE
\tat java.lang.ref.Reference.waitForReferencePendingList(java.base@21.0.5/Native Method)

"BasicRepositoryConnector-repo.example.test-0-0" #30 [1300] prio=5 tid=0x00007f03 nid=1300 waiting on condition
   java.lang.Thread.State: TIMED_WAITING (sleeping)
\tat java.lang.Thread.sleep(java.base@21.0.5/Native Method)
\tat org.eclipse.aether.connector.basic.BasicRepositoryConnector$GetTaskRunner.runTask(BasicRepositoryConnector.java:400)

"idle" #31 prio=5 tid=0x1 nid=1301 waiting on condition
   java.lang.Thread.State: WAITING (parking)
\tat jdk.internal.misc.Unsafe.park(java.base@21.0.5/Native Method)
'''


def test_parse_threads_and_select_network_waits():
    threads = mw.parse_threads(DUMP)
    assert [t["name"] for t in threads] == [
        "main", "Reference Handler", "BasicRepositoryConnector-repo.example.test-0-0", "idle"]
    waiting = mw.waiting_threads(threads)
    assert [(t["name"], t["state"]) for t in waiting] == [
        ("main", "RUNNABLE"), ("BasicRepositoryConnector-repo.example.test-0-0", "TIMED_WAITING")]
    assert waiting[0]["top"] == "sun.nio.ch.Net.poll(java.base@21.0.5/Native"
    assert waiting[0]["resolver"].startswith("org.eclipse.aether.transport.http.HttpTransporter.implGet")
    assert [t["kind"] for t in waiting] == ["leyendo-socket", "otro"]
    retry = ["java.lang.Thread.sleep0(java.base@21/Native", "java.lang.Thread.sleep(Thread.java:509)",
             "org.apache.http.impl.execchain.ServiceUnavailableRetryExec.execute(ServiceUnavailableRetryExec.java:95)",
             "org.eclipse.aether.transport.apache.ApacheTransporter.execute(ApacheTransporter.java:490)"]
    assert mw.wait_kind(retry) == "reintento-429/503"
    assert mw.wait_kind(["sun.nio.ch.Net.connect0(Native", "sun.nio.ch.NioSocketImpl.connect(NioSocketImpl.java:592)"])         == "conectando"


def test_parse_ss_keeps_only_watched_pids():
    text = (
        "State    Recv-Q Send-Q Local Address:Port   Peer Address:Port Process\n"
        "ESTAB    0      0      10.1.0.4:41234       142.250.1.207:443  users:((\"java\",pid=1234,fd=40))\n"
        "SYN-SENT 0      1      10.1.0.4:41236       [2607:f8b0::1]:443 users:((\"java\",pid=1300,fd=41))\n"
        "ESTAB    0      0      [::ffff:127.0.0.1]:51184 [::ffff:127.0.0.1]:47953 users:((\"java\",pid=1234,fd=42))\n"
        "ESTAB    0      0      10.1.0.4:22          10.0.0.9:51000     users:((\"sshd\",pid=99,fd=3))\n")
    rows = mw.parse_ss(text, {1234, 1300})
    assert [(r["state"], r["peer_ip"], r["peer_port"]) for r in rows] == [
        ("ESTAB", "142.250.1.207", "443"), ("SYN-SENT", "2607:f8b0::1", "443"),
        ("ESTAB", "127.0.0.1", "47953")]
    assert rows[2]["local"] == "127.0.0.1:51184"


def test_recent_repository_entries_name_the_artifact_in_flight(tmp_path):
    tmp_path = tmp_path / "repository"   # the pilot conftest fills tmp_path itself
    old = tmp_path / "org/old/old/1.0"
    old.mkdir(parents=True)
    (old / "old-1.0.jar").write_text("x")
    for path in (old / "old-1.0.jar", old, tmp_path / "org/old/old", tmp_path / "org/old"):
        os.utime(path, (1, 1))
    since = time.time() - 1
    fresh = tmp_path / "org/apache/maven/plugins/maven-help-plugin/3.4.0"
    fresh.mkdir(parents=True)
    assert mw.recent_repository_entries(str(tmp_path), since) == [
        os.path.join("org", "apache", "maven", "plugins", "maven-help-plugin", "3.4.0")]


# CHG-0806: the leaf selection must not depend on mtime order, clock ties or
# walk order. The CI of PR #1103 (run 47455072404, attempt 1) got the parent
# 'maven-help-plugin' as well as '3.4.0' because both had a recent mtime and
# the parent sorted first.
def _tree(root, entries):
    """entries: {relative path: mtime}; a path ending in '/' is a folder.
    Folders get their mtime after their children are created."""
    for rel in sorted(entries, key=len):
        path = root / rel.rstrip("/")
        if rel.endswith("/"):
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x")
    for rel in sorted(entries, key=len, reverse=True):
        os.utime(root / rel.rstrip("/"), (entries[rel], entries[rel]))
    for folder in sorted({p for p in root.rglob("*") if p.is_dir()}, key=lambda p: -len(p.parts)):
        rel = folder.relative_to(root).as_posix()
        if rel + "/" not in entries:
            os.utime(folder, (1, 1))


def _rel(*parts):
    return os.path.join(*parts)


def test_recent_entries_parent_with_same_mtime_as_leaf_is_not_reported(tmp_path):
    root = tmp_path / "repository"
    _tree(root, {"org/": 100, "org/x/": 100, "org/x/x/": 100, "org/x/x/1.0/": 100})
    assert mw.recent_repository_entries(str(root), 50) == [_rel("org", "x", "x", "1.0")]


def test_recent_entries_parent_newer_than_leaf_is_not_reported(tmp_path):
    root = tmp_path / "repository"
    _tree(root, {"org/": 300, "org/x/": 200, "org/x/x/": 150, "org/x/x/1.0/": 100,
                 "org/x/x/1.0/x-1.0.pom": 90})
    assert mw.recent_repository_entries(str(root), 50) == [_rel("org", "x", "x", "1.0", "x-1.0.pom")]


def test_recent_entries_several_leaves_newest_first_path_on_ties(tmp_path):
    root = tmp_path / "repository"
    _tree(root, {"a/": 500, "a/one/": 400, "a/two/": 300, "b/": 500, "b/three/": 300,
                 "c/old/": 10})
    assert mw.recent_repository_entries(str(root), 50) == [
        _rel("a", "one"), _rel("a", "two"), _rel("b", "three")]


def test_recent_entries_limit_counts_leaves_only(tmp_path):
    root = tmp_path / "repository"
    _tree(root, {"a/": 900, "a/l1/": 100, "a/l2/": 200, "a/l3/": 300, "a/l4/": 400})
    assert mw.recent_repository_entries(str(root), 50, limit=2) == [_rel("a", "l4"), _rel("a", "l3")]
    assert mw.recent_repository_entries(str(root), 50, limit=0) == []
    assert mw.recent_repository_entries(str(root), 50, limit=9) == [
        _rel("a", "l4"), _rel("a", "l3"), _rel("a", "l2"), _rel("a", "l1")]


def test_recent_entries_same_result_for_any_walk_order_and_mtime_ties(tmp_path, monkeypatch):
    """500 seeded combinations of walk order and mtimes (with forced ties and
    parents newer than leaves): the result is always the expected leaves."""
    import random
    root = tmp_path / "repository"
    shape = ["g/", "g/a/", "g/a/1.0/", "g/a/1.0/a-1.0.jar", "g/b/", "g/b/2.0/", "h/", "h/c/"]
    leaves = {"g/a/1.0/a-1.0.jar", "g/b/2.0/", "h/c/"}
    real_walk = os.walk
    rng = random.Random(803)
    for _ in range(500):
        mtimes = {rel: rng.choice([100, 100, 200, 300]) for rel in shape}
        _tree(root, mtimes)
        order = rng.random()

        def shuffled_walk(top, _order=order):
            local = random.Random(_order)
            for folder, dirs, files in real_walk(top):
                local.shuffle(dirs)
                local.shuffle(files)
                yield folder, dirs, files

        monkeypatch.setattr(mw.os, "walk", shuffled_walk)
        got = mw.recent_repository_entries(str(root), 50, limit=9)
        monkeypatch.setattr(mw.os, "walk", real_walk)
        expected = sorted(leaves, key=lambda rel: (-mtimes[rel], os.path.normpath(rel.rstrip("/"))))
        assert got == [os.path.normpath(rel.rstrip("/")) for rel in expected]


def test_parse_proc_net_by_socket_inode():
    text = ("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            "   0: 0100007F:A1B2 0100007F:4E20 01 00000000:00000000 00:00000000 00000000  1001        0 5555 1\n"
            "   1: 0100007F:A1B3 0100007F:4E21 01 00000000:00000000 00:00000000 00000000  1001        0 6666 1\n")
    rows = mw.parse_proc_net(text, {"5555"})
    assert rows == [{"state": "ESTAB", "local": "127.0.0.1:41394",
                     "peer_ip": "127.0.0.1", "peer_port": "20000"}]


def test_urls_cut_to_host_and_path_and_secrets_redacted():
    assert mw.compact_url("https://user:pa55@repo.example.test:8443/maven2/org/x/1.0/x-1.0.pom?token=abc#f") \
        == "repo.example.test:8443/maven2/org/x/1.0/x-1.0.pom"
    line = mw.clean("GET https://u:secretpw@repo.example.test/maven2/a.jar?sig=XYZ password=hunter2 "
                    "ghp_abcdefghijklmnopqrstuv at java.base@21.0.5/sun.nio.ch.NioSocketImpl.read")
    assert "repo.example.test/maven2/a.jar" in line
    for leaked in ("secretpw", "XYZ", "hunter2", "ghp_abcdefghijklmnopqrstuv", "https://"):
        assert leaked not in line
    assert "java.base/sun.nio.ch.NioSocketImpl.read" in line


def test_settings_urls_never_read_servers(tmp_path):
    text = """<settings xmlns="http://maven.apache.org/SETTINGS/1.2.0">
      <servers><server><id>s</id><username>bob</username><password>pw</password>
        <configuration><url>https://not-a-repo.example.test/</url></configuration></server></servers>
      <mirrors><mirror><id>m</id><mirrorOf>*</mirrorOf><url>https://mirror.example.test/m2/</url></mirror></mirrors>
      <profiles><profile><repositories><repository><id>r</id><url>https://repo.example.test/r/</url></repository></repositories>
      <pluginRepositories><pluginRepository><id>p</id><url>https://plugins.example.test/p/</url></pluginRepository></pluginRepositories>
      </profile></profiles></settings>"""
    assert mw._xml_urls(text) == ["https://mirror.example.test/m2/", "https://repo.example.test/r/",
                                  "https://plugins.example.test/p/"]
    assert mw._settings_args(["java", "Launcher", "-B", "-s", "/x/s.xml", "--global-settings=/y/g.xml"]) \
        == ["/x/s.xml", "/y/g.xml"]


def test_super_pom_central_resolved_like_maven_3_10(tmp_path, monkeypatch):
    """Maven >= 3.10: <url>${maven.repo.central}</url>; -D wins over
    MAVEN_REPO_CENTRAL, which wins over Maven's own default constant."""
    import zipfile
    home = tmp_path / "apache-maven-9.9.9"
    (home / "lib").mkdir(parents=True)
    with zipfile.ZipFile(home / "lib/maven-model-builder-9.9.9.jar", "w") as jar:
        jar.writestr("org/apache/maven/model/pom-4.0.0.xml",
                     "<project><repositories><repository><id>central</id>"
                     "<url>${maven.repo.central}</url></repository></repositories></project>")
        jar.writestr(mw.INTERPOLATOR, b"\xca\xfe\x01\x00\x24https://central.example.test/maven2\x01")
    monkeypatch.delenv("MAVEN_REPO_CENTRAL", raising=False)
    monkeypatch.delenv("MAVEN_ARGS", raising=False)
    monkeypatch.delenv("MAVEN_OPTS", raising=False)
    assert mw.super_pom_urls(home) == ["https://central.example.test/maven2"]
    monkeypatch.setenv("MAVEN_REPO_CENTRAL", "https://env.example.test/m2")
    assert mw.super_pom_urls(home) == ["https://env.example.test/m2"]
    assert mw.super_pom_urls(home, ["java", "-Dmaven.repo.central=https://cli.example.test/m2"]) \
        == ["https://cli.example.test/m2"]
    assert mw.interpolate("${unknown.key}/x") == "${unknown.key}/x"


def test_summary_lists_hosts_threads_and_artifacts(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    result = {"path": str(tmp_path / "pkg-1234-1.txt"), "pid": 1234, "label": "pkg", "index": 1,
              "reason": "umbral=60s", "tools": ["1234:jcmd"], "age": 75,
              "waiting": mw.waiting_threads(mw.parse_threads(DUMP)),
              "connections": [{"state": "ESTAB", "local": "10.1.0.4:41234", "peer_ip": "142.250.1.207",
                               "peer_port": "443", "host": "repo.example.test"}],
              "artifacts": ["org/x/x/1.0/x-1.0.jar.part"]}
    mw.write_summary(result)
    text = summary.read_text("utf-8")
    assert "Maven lento: pkg (volcado 1)" in text
    assert "conexion: ESTAB 142.250.1.207:443 (repo.example.test)" in text
    assert "artefacto abierto: org/x/x/1.0/x-1.0.jar.part" in text
    assert 'hilo: "main" RUNNABLE (leyendo-socket) en sun.nio.ch.Net.poll' in text


def test_watcher_threshold_interval_and_cap(monkeypatch):
    dumps, clock = [], {"now": 1000.0}
    monkeypatch.setattr(mw, "descendants", lambda pid, table=None: [])
    monkeypatch.setattr(mw, "is_maven", lambda pid: True)
    ages = {"value": 10.0}
    monkeypatch.setattr(mw, "age", lambda pid: ages["value"])
    monkeypatch.setattr(mw, "dump", lambda pid, label, out, index, reason: dumps.append(index))
    monkeypatch.setattr(mw.time, "monotonic", lambda: clock["now"])
    watcher = mw.Watcher("pkg", 60, 60, 3, None, 4242)
    watcher.tick()
    assert dumps == []                      # younger than the threshold: nothing
    ages["value"] = 61
    for step in range(0, 400, 10):
        clock["now"] = 1000.0 + step
        watcher.tick()
    assert dumps == [1, 2, 3]               # then every 60 s, at most 3


def test_run_keeps_exit_code_and_output(tmp_path, capfd):
    code = mw.run([sys.executable, "-c", "import sys; print('visible'); sys.exit(3)"],
                  "x", 60, 60, 3, str(tmp_path))
    assert code == 3
    assert capfd.readouterr().out.strip() == "visible"
    assert mw.run([sys.executable, "-c", "pass"], "x", 60, 60, 3, str(tmp_path)) == 0
    assert list(tmp_path.glob("*.txt")) == []


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="POSIX signals")
def test_run_maps_signal_like_the_shell(tmp_path):
    code = mw.run([sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"],
                  "x", 60, 60, 3, str(tmp_path))
    assert code == 128 + signal.SIGTERM


def test_probe_never_fails_without_maven(monkeypatch, tmp_path):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(mw, "repository_urls", lambda extra=None: [])
    assert mw.main(["probe", "--max-seconds", "1"]) == 0
    assert "Sondeo de red de Maven" in summary.read_text("utf-8")


# ------------------------------------------------------------- real Maven
REAL = os.environ.get("LF_TEST_REAL_MAVEN_WATCH") == "YES"


def _watch(args: list[str], out: Path, summary: Path, **kwargs) -> subprocess.Popen:
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(summary)}
    return subprocess.Popen([sys.executable, "-m", "pilot.workflow_entrypoint", "pilot/tools/maven_watch.py",
                             "run", "--label", "prueba", "--out", str(out), *args],
                            cwd=ROOT, env=env, **kwargs)


@pytest.mark.skipif(not REAL, reason="LF_TEST_REAL_MAVEN_WATCH=YES (Linux, JDK and mvn)")
def test_real_hung_maven_is_dumped_with_the_silent_host(tmp_path):
    assert shutil.which("mvn"), "mvn is required"
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(16)
    port = server.getsockname()[1]
    held: list[socket.socket] = []
    stop = threading.Event()

    def accept_and_never_answer():
        server.settimeout(0.5)
        while not stop.is_set():
            try:
                held.append(server.accept()[0])
            except OSError:
                continue
    threading.Thread(target=accept_and_never_answer, daemon=True).start()
    settings = tmp_path / "settings.xml"
    settings.write_text(f"""<settings><mirrors><mirror><id>silent</id><mirrorOf>*</mirrorOf>
      <url>http://127.0.0.1:{port}/maven2</url></mirror></mirrors></settings>""", "utf-8")
    out, summary = tmp_path / "watch", tmp_path / "summary.md"
    watched = _watch(["--threshold", "5", "--every", "5", "--dumps", "2", "--",
                      "mvn", "-B", "-s", str(settings), f"-Dmaven.repo.local={tmp_path / 'repo'}",
                      "help:help"], out, summary, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and len(list(out.glob("*.txt"))) < 2:
            assert watched.poll() is None, "mvn ended instead of hanging"
            time.sleep(1)
        dumps = sorted(out.glob("*.txt"))
        assert len(dumps) == 2, "the watcher did not dump the hung Maven JVM"
        assert watched.poll() is None, "the watcher must never end the command"
    finally:
        os.killpg(watched.pid, signal.SIGKILL)   # the test ends mvn, never the watcher
        watched.wait(timeout=30)
        stop.set()
        for conn in held:
            conn.close()
        server.close()
    text = dumps[-1].read_text("utf-8")
    print(text[:6000])
    assert "jcmd" in text or "jstack" in text, text[:2000]
    assert any(frame in text for frame in ("NioSocketImpl", "SocketInputStream", "socketRead",
                                           "SocketDispatcher.read")), text[:4000]
    assert f"-> 127.0.0.1:{port}" in text
    shown = summary.read_text("utf-8")
    print(shown)
    assert f"127.0.0.1:{port}" in shown
    assert "hilo: " in shown and "ninguno en red" not in shown


@pytest.mark.skipif(not REAL, reason="LF_TEST_REAL_MAVEN_WATCH=YES (Linux, JDK and mvn)")
def test_real_fast_maven_keeps_exit_code_and_makes_no_dump(tmp_path):
    out, summary = tmp_path / "watch", tmp_path / "summary.md"
    for argv in (["mvn", "-v"], ["mvn", "-B", "-q", "-f", str(tmp_path / "no-existe.xml"), "validate"]):
        direct = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=120)
        watched = _watch(["--", *argv], out, summary, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True)
        stdout, stderr = watched.communicate(timeout=120)
        assert watched.returncode == direct.returncode, (argv, stderr)
        assert stdout == direct.stdout
    assert [direct.returncode] == [1]
    assert not out.exists() or list(out.glob("*.txt")) == []
    assert not summary.exists() or "Maven lento" not in summary.read_text("utf-8")
