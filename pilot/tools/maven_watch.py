#!/usr/bin/env python3
"""CHG-0782: Maven watcher, thread dumps and network probe (diagnostic only).

When a Maven JVM hangs or runs slowly on a CI runner, this tool records WHAT
it is waiting for: which thread (a JVM thread dump, `jcmd <pid> Thread.print`
or `jstack`), which TCP connections that JVM has open (`ss -tanp`, or
/proc/<pid>/net when `ss` is missing), mapped to the configured Maven
repository hosts, and which local-repository files it holds open.

Nothing here changes how a command runs. `run` starts the command with the
same argv, working directory, environment, stdin/stdout/stderr and process
group, adds NO timeout and returns the same exit code. It never kills or
waits on the command; its diagnostics go only to an artifact folder and to
$GITHUB_STEP_SUMMARY, never to the step's stdout/stderr. A watcher failure
(no /proc, no jcmd) is noted in the summary and never reaches the command.

    maven_watch.py run [--label L] [--threshold 60] [--every 60] [--dumps 3]
                       [--out DIR] [--cwd DIR] -- <command...>
    maven_watch.py sidecar --pidfile F [--out DIR] [...]   # every Maven JVM
    maven_watch.py sidecar-stop --pidfile F
    maven_watch.py dump --pid P [--label L] [--out DIR]
    maven_watch.py probe [--max-seconds 30]               # network timings

Sanitized: from settings.xml only the <url> of repository, pluginRepository
and mirror entries is read (never <servers> or credentials). Every line
written has its URLs cut to host[:port]/path (no scheme, user, query or
fragment) and then goes through the route's redaction patterns
(pilot/ekb/route_ekb.sanitize).
"""
from __future__ import annotations

import argparse
import glob
import ipaddress
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
import zipfile

LAUNCHER = "org.codehaus.plexus.classworlds.launcher.Launcher"
DEFAULT_THRESHOLD = 60
DEFAULT_EVERY = 60
DEFAULT_DUMPS = 3
JCMD_TIMEOUT = 15
INTERESTING_STATES = ("RUNNABLE", "WAITING", "TIMED_WAITING")
NETWORK_FRAME = re.compile(r"aether|resolver|transport|http|socket|ssl|connect|wagon", re.I)
RESOLVER_FRAME = re.compile(r"org\.eclipse\.aether|org\.apache\.maven\.resolver|maven\.wagon", re.I)
SUMMARY_THREADS = 8
SUMMARY_CONNECTIONS = 12
REPO_SUFFIXES = (".tmp", ".part", ".lastupdated", ".lock")
TCP_STATES = {"01": "ESTAB", "02": "SYN-SENT", "03": "SYN-RECV", "04": "FIN-WAIT-1",
              "05": "FIN-WAIT-2", "06": "TIME-WAIT", "07": "CLOSE", "08": "CLOSE-WAIT",
              "09": "LAST-ACK", "0A": "LISTEN", "0B": "CLOSING"}


# ---------------------------------------------------------------- sanitizing
URL = re.compile(r"\b[a-z][a-z0-9+.-]*://(?:[^\s/@]*@)?([^\s/?#]+)([^\s?#]*)(?:\?\S*)?(?:#\S*)?", re.I)
JAVA_MODULE = re.compile(r"\b([\w.]+)@\d[\w.+-]*/")


def compact_url(url: str) -> str:
    """scheme://user:pass@host:port/path?q#f -> host:port/path."""
    match = URL.match(url.strip())
    if not match:
        return ""
    return match.group(1) + (match.group(2) or "")


def clean(line: str) -> str:
    """One sanitized line: URLs cut to host/path, Java module versions dropped
    (java.base@21.0.5/ would look like an e-mail), then the route's redaction."""
    line = URL.sub(lambda m: m.group(1) + (m.group(2) or ""), line)
    line = JAVA_MODULE.sub(r"\1/", line)
    try:
        from pilot.ekb.route_ekb import sanitize
    except Exception:          # never let sanitizing failure leak raw text
        return re.sub(r"(?i)(password|passwd|secret|token|apikey|api_key)\s*[:=]\s*\S+",
                      "[REDACTED]", line)
    return sanitize(line)[0]


# ------------------------------------------------------- Maven configuration
def _xml_urls(text: str) -> list[str]:
    """<url> of repositories, pluginRepositories and mirrors only."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    urls = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag not in ("repository", "pluginRepository", "mirror"):
            continue
        for child in element:
            if child.tag.rsplit("}", 1)[-1] == "url" and child.text and child.text.strip():
                urls.append(child.text.strip())
    return urls


def maven_home() -> Path | None:
    mvn = shutil.which("mvn")
    if not mvn:
        return None
    home = Path(os.path.realpath(mvn)).parent.parent
    return home if (home / "conf").is_dir() else None


PROPERTY = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")
CENTRAL_KEY = "maven.repo.central"
INTERPOLATOR = "org/apache/maven/model/interpolation/ModelInterpolator.class"


def _model_builder_jar(home: Path | None) -> str | None:
    if home is None:
        return None
    jars = sorted(glob.glob(str(home / "lib" / "maven-model-builder-*.jar")))
    return jars[0] if jars else None


def central_default(home: Path | None) -> str | None:
    """Maven >= 3.10 writes ${maven.repo.central} in its super POM; the default
    is a constant of its own ModelInterpolator, read here from the jar."""
    jar = _model_builder_jar(home)
    if jar is None:
        return None
    try:
        with zipfile.ZipFile(jar) as archive:
            raw = archive.read(INTERPOLATOR)
    except (OSError, KeyError, zipfile.BadZipFile):
        return None
    found = re.findall(rb"https?://[!-~]+", raw)
    return found[0].decode("ascii") if found else None


def _defines(args: list[str]) -> dict[str, str]:
    values = {}
    for arg in args:
        if arg.startswith("-D") and "=" in arg:
            key, value = arg[2:].split("=", 1)
            values[key] = value
    return values


def interpolate(url: str, args: list[str] | None = None, home: Path | None = None) -> str:
    """Resolve ${...} the way Maven does for repository URLs: -D of the
    command line (and MAVEN_ARGS/MAVEN_OPTS), env.X, then for Central the
    MAVEN_REPO_CENTRAL variable and Maven's own default."""
    if "${" not in url:
        return url
    defines = _defines((os.environ.get("MAVEN_OPTS", "") + " " + os.environ.get("MAVEN_ARGS", "")).split())
    defines.update(_defines(args or []))

    def value(match: re.Match) -> str:
        key = match.group(1)
        if key in defines:
            return defines[key]
        if key.startswith("env.") and key[4:] in os.environ:
            return os.environ[key[4:]]
        if key == CENTRAL_KEY:
            return os.environ.get("MAVEN_REPO_CENTRAL") or central_default(home) or match.group(0)
        return match.group(0)
    return PROPERTY.sub(value, url)


def super_pom_urls(home: Path | None, args: list[str] | None = None) -> list[str]:
    jar = _model_builder_jar(home)
    if jar is None:
        return []
    try:
        with zipfile.ZipFile(jar) as archive:
            urls = _xml_urls(archive.read("org/apache/maven/model/pom-4.0.0.xml").decode("utf-8"))
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError):
        return []
    return [interpolate(url, args, home) for url in urls]


def settings_files(extra: list[str] | None = None) -> list[Path]:
    home = maven_home()
    files = []
    if home is not None:
        files.append(home / "conf" / "settings.xml")
    files.append(Path.home() / ".m2" / "settings.xml")
    files += [Path(p) for p in (extra or [])]
    return files


def repository_urls(extra_settings: list[str] | None = None,
                    args: list[str] | None = None) -> list[tuple[str, str]]:
    """(source, url) from the real configuration: settings (global, user and
    any -s/-gs of a Maven command line) and Maven's own super POM (Central)."""
    found: list[tuple[str, str]] = []
    for path in settings_files(extra_settings):
        try:
            text = path.read_text("utf-8")
        except OSError:
            continue
        found += [(f"settings:{path.name}", interpolate(url, args)) for url in _xml_urls(text)]
    found += [("super-pom", url) for url in super_pom_urls(maven_home(), args)]
    seen, unique = set(), []
    for source, url in found:
        if url not in seen:
            seen.add(url)
            unique.append((source, url))
    return unique


def _settings_args(cmdline: list[str]) -> list[str]:
    files = []
    for i, arg in enumerate(cmdline):
        for flag in ("-s", "--settings", "-gs", "--global-settings"):
            if arg == flag and i + 1 < len(cmdline):
                files.append(cmdline[i + 1])
            elif arg.startswith(flag + "="):
                files.append(arg.split("=", 1)[1])
    return files


def host_map(urls: list[str]) -> dict[str, str]:
    """IP -> configured repository host (resolved now, at dump time)."""
    mapping: dict[str, str] = {}
    for url in urls:
        match = URL.match(url)
        if not match:
            continue
        host = match.group(1).rsplit("@", 1)[-1]
        name = host.split(":")[0].strip("[]")
        try:
            infos = socket.getaddrinfo(name, None, proto=socket.IPPROTO_TCP)
        except (OSError, UnicodeError):
            continue
        for info in infos:
            mapping.setdefault(info[4][0], name)
    return mapping


# ------------------------------------------------------------------ /proc
def _read(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def cmdline(pid: int) -> list[str]:
    return [a for a in _read(f"/proc/{pid}/cmdline").split("\0") if a]


def _stat(pid: int) -> tuple[int, float] | None:
    """(ppid, start time in seconds since boot)."""
    raw = _read(f"/proc/{pid}/stat")
    if ")" not in raw:
        return None
    fields = raw.rsplit(")", 1)[1].split()
    try:
        return int(fields[1]), int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (IndexError, ValueError, OSError):
        return None


def processes() -> dict[int, int]:
    """pid -> ppid for every visible process."""
    table = {}
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            stat = _stat(int(entry))
            if stat is not None:
                table[int(entry)] = stat[0]
    return table


def descendants(root: int, table: dict[int, int] | None = None) -> list[int]:
    table = processes() if table is None else table
    children: dict[int, list[int]] = {}
    for pid, ppid in table.items():
        children.setdefault(ppid, []).append(pid)
    found, queue = [], [root]
    while queue:
        for child in children.get(queue.pop(), []):
            found.append(child)
            queue.append(child)
    return found


def is_maven(pid: int) -> bool:
    return LAUNCHER in cmdline(pid)


def serving(pid: int) -> bool:
    """`mvn spring-boot:run` lives as long as the app it forked: once that
    Java child exists, its age is the app's uptime, not a slow Maven. (A slow
    start of that app is caught by playwright_gate's own timeout dump.)"""
    if "spring-boot:run" not in cmdline(pid):
        return False
    return any(is_java(child) for child in descendants(pid))


def is_java(pid: int) -> bool:
    try:
        return os.path.basename(os.readlink(f"/proc/{pid}/exe")).startswith("java")
    except OSError:
        argv = cmdline(pid)
        return bool(argv) and os.path.basename(argv[0]).startswith("java")


def age(pid: int) -> float:
    stat = _stat(pid)
    try:
        uptime = float(_read("/proc/uptime").split()[0])
    except (IndexError, ValueError):
        return 0.0
    return max(0.0, uptime - stat[1]) if stat else 0.0


# -------------------------------------------------------------- thread dump
def _jdk_tool(pid: int, name: str) -> str | None:
    try:
        candidate = Path(os.path.realpath(f"/proc/{pid}/exe")).parent / name
        if candidate.is_file():
            return str(candidate)
    except OSError:
        pass
    java_home = os.environ.get("JAVA_HOME")
    if java_home and (Path(java_home) / "bin" / name).is_file():
        return str(Path(java_home) / "bin" / name)
    return shutil.which(name)


def thread_dump(pid: int, timeout: float = JCMD_TIMEOUT) -> tuple[str, str]:
    """(tool or error, dump text). jcmd of the JVM's own JDK, jstack fallback."""
    errors = []
    for tool, args in (("jcmd", [str(pid), "Thread.print"]), ("jstack", [str(pid)])):
        path = _jdk_tool(pid, tool)
        if not path:
            errors.append(f"{tool}:NO_DISPONIBLE")
            continue
        try:
            result = subprocess.run([path, *args], stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, errors="replace", timeout=max(1.0, timeout))
        except subprocess.TimeoutExpired:
            errors.append(f"{tool}:TIMEOUT")
            continue
        except OSError as exc:
            errors.append(f"{tool}:{type(exc).__name__}")
            continue
        if result.returncode == 0 and '"' in result.stdout:
            return tool, result.stdout
        errors.append(f"{tool}:EXIT_{result.returncode}")
    return "SIN_VOLCADO " + " ".join(errors), ""


HEADER = re.compile(r'^"(?P<name>[^"]*)"')
STATE = re.compile(r"^\s*java\.lang\.Thread\.State:\s*(?P<state>[A-Z_]+)")
FRAME = re.compile(r"^\s*at\s+(?P<frame>\S+)")


def parse_threads(dump: str) -> list[dict]:
    threads, current = [], None
    for line in dump.splitlines():
        header = HEADER.match(line)
        if header:
            current = {"name": header.group("name"), "state": "", "frames": []}
            threads.append(current)
            continue
        if current is None:
            continue
        state = STATE.match(line)
        if state:
            current["state"] = state.group("state")
            continue
        frame = FRAME.match(line)
        if frame:
            current["frames"].append(frame.group("frame"))
    return threads


# What a thread is waiting on, from fixed frame names (first match wins).
WAIT_KINDS = (
    ("reintento-429/503", re.compile(r"ServiceUnavailableRetryExec|RetryHandler.*sleep|retryHandler", re.I)),
    ("reintento-io", re.compile(r"execchain\.RetryExec\.execute.*|HttpRequestRetryHandler", re.I)),
    ("conectando", re.compile(r"NioSocketImpl\.(?:connect|timedFinishConnect)|Net\.connect|SSLSocketImpl\.startHandshake")),
    ("leyendo-socket", re.compile(r"NioSocketImpl\.(?:read|timedRead|implRead)|SocketInputStream\.read|SSLSocketImpl.*read")),
    ("dns", re.compile(r"InetAddress.*(?:lookup|getAllByName)|Inet[46]AddressImpl\.lookup")),
)


def wait_kind(frames: list[str]) -> str:
    """Classify on the frames nearest the top; the sleep of a 429/503 retry
    sits above the transport, a socket read below it."""
    top = frames[:12]
    for kind, pattern in WAIT_KINDS[:1]:
        if any(pattern.search(f) for f in top[:4]):
            return kind
    for kind, pattern in WAIT_KINDS[2:]:
        if any(pattern.search(f) for f in top):
            return kind
    if any(WAIT_KINDS[1][1].search(f) for f in top[:4]):
        return WAIT_KINDS[1][0]
    return "otro"


def waiting_threads(threads: list[dict]) -> list[dict]:
    """Threads in RUNNABLE/WAITING/TIMED_WAITING inside network or resolver code."""
    found = []
    for thread in threads:
        if thread["state"] not in INTERESTING_STATES:
            continue
        if not any(NETWORK_FRAME.search(f) for f in thread["frames"]):
            continue
        resolver = next((f for f in thread["frames"] if RESOLVER_FRAME.search(f)), "")
        found.append({"name": thread["name"], "state": thread["state"],
                      "top": thread["frames"][0] if thread["frames"] else "",
                      "resolver": resolver, "kind": wait_kind(thread["frames"])})
    return found


# ------------------------------------------------------------ connections
SS_PID = re.compile(r"pid=(\d+)")


def _plain_ip(ip: str) -> str:
    ip = ip.strip("[]").split("%")[0]
    return ip[7:] if ip.lower().startswith("::ffff:") and "." in ip else ip


def _split_endpoint(endpoint: str) -> tuple[str, str]:
    host, _, port = endpoint.rpartition(":")
    return _plain_ip(host), port


def parse_ss(text: str, pids: set[int]) -> list[dict]:
    """`ss -tanp` lines that belong to one of `pids`."""
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] in ("State", "Netid"):
            continue
        owners = {int(p) for p in SS_PID.findall(line)}
        if not owners & pids:
            continue
        local_ip, local_port = _split_endpoint(parts[3])
        peer_host, peer_port = _split_endpoint(parts[4])
        found.append({"state": parts[0], "local": f"{local_ip}:{local_port}", "peer_ip": peer_host,
                      "peer_port": peer_port})
    return found


def _hex_endpoint(value: str) -> tuple[str, str]:
    address, port = value.split(":")
    raw = bytes.fromhex(address)
    if len(raw) == 4:
        ip = str(ipaddress.IPv4Address(raw[::-1]))
    else:
        words = b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4))
        ip = str(ipaddress.IPv6Address(words))
        if ip.startswith("::ffff:"):
            ip = ip[7:]
    return ip, str(int(port, 16))


def parse_proc_net(text: str, inodes: set[str]) -> list[dict]:
    found = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 10 or parts[9] not in inodes:
            continue
        local_ip, local_port = _hex_endpoint(parts[1])
        peer_ip, peer_port = _hex_endpoint(parts[2])
        found.append({"state": TCP_STATES.get(parts[3].upper(), parts[3]),
                      "local": f"{local_ip}:{local_port}", "peer_ip": peer_ip,
                      "peer_port": peer_port})
    return found


def connections(pids: list[int]) -> tuple[str, list[dict]]:
    ss = shutil.which("ss")
    if ss:
        try:
            result = subprocess.run([ss, "-tanp"], capture_output=True, text=True,
                                    errors="replace", timeout=10)
            if result.returncode == 0:
                return "ss -tanp", parse_ss(result.stdout, set(pids))
        except (OSError, subprocess.TimeoutExpired):
            pass
    rows = []
    for pid in pids:
        inodes = set()
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                target = os.readlink(f"/proc/{pid}/fd/{fd}")
                if target.startswith("socket:["):
                    inodes.add(target[8:-1])
        except OSError:
            continue
        for table in ("tcp", "tcp6"):
            rows += parse_proc_net(_read(f"/proc/{pid}/net/{table}"), inodes)
    return "/proc/<pid>/net", [r for r in rows if r["state"] != "LISTEN"]


def local_repository(argv: list[str]) -> str:
    for arg in argv:
        if arg.startswith("-Dmaven.repo.local="):
            return os.path.realpath(arg.split("=", 1)[1])
    return os.path.realpath(str(Path.home() / ".m2" / "repository"))


def open_repository_files(pid: int, repository: str) -> list[str]:
    """Local-repository files the JVM holds open (download in progress)."""
    found = []
    try:
        fds = os.listdir(f"/proc/{pid}/fd")
    except OSError:
        return found
    for fd in fds:
        try:
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if target.startswith(repository + os.sep) and \
                target.lower().endswith(REPO_SUFFIXES + (".jar", ".pom")):
            found.append(os.path.relpath(target, repository))
    return sorted(set(found))


def recent_repository_entries(repository: str, since: float, limit: int = 3,
                              budget: float = 3.0) -> list[str]:
    """Newest files and folders of the local repository modified after the
    JVM started: the resolver creates the artifact's folder before it asks
    the remote, so while a request hangs this names the artifact path.

    CHG-0806: only leaves are reported. An entry is dropped when any other
    recent entry lies below it, whatever their mtimes (creating a file
    touches its folder, so a parent can be as new as or newer than the
    leaf). Leaves are then ordered by mtime, newest first, and by path on
    ties, so the result does not depend on clock resolution or walk order."""
    deadline = time.monotonic() + budget
    found: list[tuple[float, str]] = []
    for folder, dirs, files in os.walk(repository):
        if time.monotonic() > deadline:
            break
        for name in dirs + files:
            path = os.path.join(folder, name)
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                continue
            if mtime >= since:
                found.append((mtime, os.path.relpath(path, repository)))
    ancestors = set()
    for _, rel in found:
        parent = os.path.dirname(rel)
        while parent and parent not in ancestors:
            ancestors.add(parent)
            parent = os.path.dirname(parent)
    leaves = sorted(((mtime, rel) for mtime, rel in found if rel not in ancestors),
                    key=lambda entry: (-entry[0], entry[1]))
    return [rel for _, rel in leaves[:max(limit, 0)]]


# ------------------------------------------------------------------ dumps
def out_dir(value: str | None) -> Path:
    base = value or os.environ.get("LF_MAVEN_WATCH_DIR") \
        or os.path.join(os.environ.get("RUNNER_TEMP") or "/tmp", "maven-watch")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _label(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "-", text)[:60] or "mvn"


def dump(pid: int, label: str, out: str | None = None, index: int = 1,
         reason: str = "", budget: float = 60.0) -> dict:
    """One dump of a Maven JVM and its Java descendants (e.g. the app JVM of
    spring-boot:run). Writes the sanitized artifact file and the summary."""
    deadline = time.monotonic() + budget
    argv = cmdline(pid)
    jvms = [pid] + [p for p in descendants(pid) if is_java(p)]
    urls = [u for _, u in repository_urls(_settings_args(argv), argv)]
    hosts = host_map(urls)
    source, conns = connections(jvms)
    for row in conns:
        row["host"] = hosts.get(row["peer_ip"], "")
    repository = local_repository(argv)
    started = time.time() - age(pid)
    recent = recent_repository_entries(repository, started)
    lines = [f"# maven_watch {label} pid={pid} volcado={index} {reason}".rstrip(),
             f"# hora={time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} edad={age(pid):.0f}s",
             "# repositorios configurados: " + (", ".join(compact_url(u) or u[:60] for u in urls) or "-"),
             "# recientes en el repositorio local: " + (", ".join(recent) or "-"),
             f"# conexiones ({source}):"]
    for row in conns:
        lines.append(f"#   {row['state']} {row['local']} -> {row['peer_ip']}:{row['peer_port']}"
                     + (f" ({row['host']})" if row["host"] else ""))
    waiting: list[dict] = []
    artifacts: list[str] = []
    tools = []
    for jvm in jvms:
        files = open_repository_files(jvm, repository)
        artifacts += files
        remaining = deadline - time.monotonic()
        if remaining < 1:
            tools.append(f"{jvm}:SIN_TIEMPO")
            continue
        tool, text = thread_dump(jvm, min(JCMD_TIMEOUT, remaining))
        tools.append(f"{jvm}:{tool}")
        kind = "maven" if jvm == pid else "java-hijo"
        lines.append(f"# ---- {kind} pid={jvm} ({tool}) artefactos abiertos: "
                     + (", ".join(files) or "-"))
        lines += text.splitlines()
        for thread in waiting_threads(parse_threads(text)):
            thread["pid"] = jvm
            waiting.append(thread)
    folder = out_dir(out)
    path = folder / f"{_label(label)}-{pid}-{index}.txt"
    path.write_text("\n".join(clean(line) for line in lines) + "\n", "utf-8")
    result = {"path": str(path), "pid": pid, "label": label, "index": index,
              "reason": reason, "tools": tools, "waiting": waiting,
              "connections": conns, "artifacts": sorted(set(artifacts)), "recent": recent,
              "age": round(age(pid))}
    write_summary(result)
    return result


def summary_lines(result: dict) -> list[str]:
    lines = [f"maven_watch {result['label']} pid={result['pid']} volcado={result['index']} "
             f"edad={result['age']}s {result['reason']}".rstrip(),
             "volcado: " + " ".join(result["tools"]),
             "archivo: " + os.path.basename(result["path"])]
    for row in result["connections"][:SUMMARY_CONNECTIONS]:
        lines.append(f"conexion: {row['state']} {row['peer_ip']}:{row['peer_port']}"
                     + (f" ({row['host']})" if row.get("host") else ""))
    if not result["connections"]:
        lines.append("conexion: ninguna TCP abierta")
    for name in result["artifacts"][:SUMMARY_CONNECTIONS]:
        lines.append(f"artefacto abierto: {name}")
    for name in result.get("recent", []):
        lines.append(f"reciente en repositorio local: {name}")
    for thread in result["waiting"][:SUMMARY_THREADS]:
        lines.append(f"hilo: \"{thread['name']}\" {thread['state']} ({thread.get('kind', 'otro')}) en {thread['top']}"
                     + (f" (resolver: {thread['resolver']})" if thread["resolver"] else ""))
    if not result["waiting"]:
        lines.append("hilo: ninguno en red o resolver")
    return [clean(line) for line in lines]


def _append_summary(title: str, lines: list[str]) -> None:
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary:
        return
    fence = "~~~~"
    try:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"\n**{clean(title)}**\n\n{fence}text\n")
            fh.write("\n".join(line.replace(fence, "~ ~ ~ ~") for line in lines))
            fh.write(f"\n{fence}\n")
    except OSError:
        pass


def write_summary(result: dict) -> None:
    _append_summary(f"Maven lento: {result['label']} (volcado {result['index']})",
                    summary_lines(result))


def gate_dump(pid: int, out: str | None = None, budget: float = 30.0) -> tuple[str, list[str]]:
    """For playwright_gate on BACKEND TIMEOUT_90S: one dump, plus short
    fixed-prefix lines (waiting threads and connections) for its detail."""
    result = dump(pid, "gate-backend", out, reason="APP_NO_ARRANCA TIMEOUT", budget=budget)
    lines = [clean(f"ESPERA: {t['name']} {t['state']} {t.get('kind', 'otro')} {t['top']}"
                   + (f" resolver={t['resolver']}" if t["resolver"] else ""))
             for t in result["waiting"][:5]]
    lines += [clean(f"ARTEFACTO: {name}") for name in result.get("recent", [])[:3]]
    lines += [clean(f"CONEXION: {r['state']} {r['peer_ip']}:{r['peer_port']}"
                    + (f" ({r['host']})" if r.get("host") else ""))
              for r in result["connections"][:5]]
    return os.path.basename(result["path"]), lines


# ---------------------------------------------------------------- watcher
class Watcher:
    """Polls every second; dumps each Maven JVM older than `threshold`, then
    every `every` seconds, at most `dumps` times. Never signals a process."""

    def __init__(self, label, threshold, every, dumps, out, scope):
        self.label, self.threshold, self.every, self.dumps = label, threshold, every, dumps
        self.out, self.scope = out, scope
        self.done: dict[int, tuple[int, float]] = {}
        self.stop = threading.Event()

    def candidates(self) -> list[int]:
        if self.scope is None:
            uid = os.getuid()
            pids = [p for p in processes() if _owner(p) == uid]
        else:
            # `mvn` execs the JVM, so the command's own pid may be Maven.
            pids = [self.scope] + descendants(self.scope)
        return [p for p in pids if is_maven(p) and not serving(p)]

    def tick(self) -> None:
        now = time.monotonic()
        for pid in self.candidates():
            count, last = self.done.get(pid, (0, 0.0))
            if count >= self.dumps or (count and now - last < self.every):
                continue
            if age(pid) < self.threshold:
                continue
            self.done[pid] = (count + 1, now)
            try:
                dump(pid, self.label, self.out, count + 1, f"umbral={self.threshold}s")
            except Exception as exc:   # diagnostic only, never reaches the command
                _append_summary(f"Maven lento: {self.label}",
                                [f"maven_watch sin diagnóstico: {type(exc).__name__}"])

    def loop(self) -> None:
        if not os.path.isdir("/proc"):
            _append_summary(f"Maven lento: {self.label}", ["maven_watch sin diagnóstico: sin /proc"])
            return
        while not self.stop.wait(1.0):
            try:
                self.tick()
            except Exception as exc:
                _append_summary(f"Maven lento: {self.label}",
                                [f"maven_watch sin diagnóstico: {type(exc).__name__}"])
                return


def _owner(pid: int) -> int:
    try:
        return os.stat(f"/proc/{pid}").st_uid
    except OSError:
        return -1


def exit_code(returncode: int) -> int:
    return 128 - returncode if returncode < 0 else returncode


def run(command: list[str], label: str, threshold: float, every: float, dumps: int,
        out: str | None, cwd: str | None = None) -> int:
    """Run `command` exactly as the shell would; diagnose only while it runs."""
    try:
        process = subprocess.Popen(command, cwd=cwd)
    except FileNotFoundError:
        print(f"maven_watch: {command[0]}: command not found", file=sys.stderr)
        return 127
    except PermissionError:
        print(f"maven_watch: {command[0]}: Permission denied", file=sys.stderr)
        return 126
    forwarded = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        def forward(signum, _frame):
            if process.poll() is None:
                try:
                    process.send_signal(signum)
                except OSError:
                    pass
        forwarded[sig] = signal.signal(sig, forward)
    watcher = Watcher(label, threshold, every, dumps, out, process.pid)
    thread = threading.Thread(target=watcher.loop, daemon=True)
    thread.start()
    while True:
        try:
            returncode = process.wait()
            break
        except InterruptedError:
            continue
    watcher.stop.set()        # never joined: an in-flight dump must not delay the exit
    for sig, previous in forwarded.items():
        signal.signal(sig, previous)
    return exit_code(returncode)


def sidecar(pidfile: str, label: str, threshold: float, every: float, dumps: int,
            out: str | None) -> int:
    Path(pidfile).write_text(str(os.getpid()), "utf-8")
    watcher = Watcher(label, threshold, every, dumps, out, None)
    signal.signal(signal.SIGTERM, lambda *_: watcher.stop.set())
    watcher.loop()
    return 0


def sidecar_stop(pidfile: str, out: str | None) -> int:
    try:
        pid = int(Path(pidfile).read_text("utf-8").strip())
        os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    folder = out_dir(out)
    count = len(list(folder.glob("*.txt")))
    _append_summary("Maven vigilado (sidecar)", [f"volcados: {count}"])
    return 0


# ------------------------------------------------------------------ probe
CURL_FORMAT = "%{time_namelookup} %{time_connect} %{time_appconnect} " \
              "%{time_starttransfer} %{time_total} %{http_code} %{remote_ip}"


def probe(max_seconds: float = 30.0) -> int:
    """DNS, TCP, TLS and first-byte times to every repository Maven uses on
    this runner, from its real configuration. Never fails."""
    deadline = time.monotonic() + max_seconds
    lines = [f"ImageOS={os.environ.get('ImageOS', '-')} "
             f"ImageVersion={os.environ.get('ImageVersion', '-')} "
             f"runner={os.environ.get('RUNNER_NAME', '-')}"]
    try:
        urls = repository_urls()
    except Exception as exc:
        urls = []
        lines.append(f"configuración no legible: {type(exc).__name__}")
    home = maven_home()
    lines.append(f"maven={home.name if home else '-'}")
    curl = shutil.which("curl")
    lines.append("origen | host/ruta | dns s | tcp s | tls s | primer byte s | total s | http | ip")
    for source, url in urls:
        if not compact_url(url):
            lines.append(f"{source} | URL no legible: {url[:80]}")
            continue
        remaining = deadline - time.monotonic()
        if remaining < 1 or not curl:
            lines.append(f"{source} | {compact_url(url)} | sin medir ("
                         + ("sin tiempo" if curl else "sin curl") + ")")
            continue
        try:
            result = subprocess.run([curl, "-sS", "-o", "/dev/null", "--max-time",
                                     str(max(1, int(min(10, remaining)))), "-w", CURL_FORMAT, url],
                                    capture_output=True, text=True, errors="replace",
                                    timeout=min(12, remaining + 2))
            fields = result.stdout.split()
            error = "" if result.returncode == 0 else f" curl_exit={result.returncode}"
        except (OSError, subprocess.TimeoutExpired) as exc:
            fields, error = [], f" {type(exc).__name__}"
        fields += ["-"] * (7 - len(fields))
        lines.append(f"{source} | {compact_url(url)} | " + " | ".join(fields[:7]) + error)
    if not urls:
        lines.append("sin repositorios (mvn no está en el PATH o sin configuración)")
    lines = [clean(line) for line in lines]
    for line in lines:
        print(f"maven_watch probe: {line}", file=sys.stderr)
    _append_summary("Sondeo de red de Maven", lines)
    return 0


# -------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: list[str] = []
    if "--" in argv:
        split = argv.index("--")
        argv, command = argv[:split], argv[split + 1:]
    parser = argparse.ArgumentParser(prog="maven_watch.py")
    sub = parser.add_subparsers(dest="mode", required=True)
    for name in ("run", "sidecar"):
        p = sub.add_parser(name)
        p.add_argument("--label", default="mvn")
        p.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
        p.add_argument("--every", type=float, default=DEFAULT_EVERY)
        p.add_argument("--dumps", type=int, default=DEFAULT_DUMPS)
        p.add_argument("--out")
        if name == "run":
            p.add_argument("--cwd")
        else:
            p.add_argument("--pidfile", required=True)
    p = sub.add_parser("sidecar-stop")
    p.add_argument("--pidfile", required=True)
    p.add_argument("--out")
    p = sub.add_parser("dump")
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--label", default="mvn")
    p.add_argument("--out")
    p = sub.add_parser("probe")
    p.add_argument("--max-seconds", type=float, default=30.0)
    args = parser.parse_args(argv)
    if args.mode == "run":
        if not command:
            parser.error("run needs -- <command>")
        return run(command, args.label, args.threshold, args.every, args.dumps, args.out, args.cwd)
    if args.mode == "sidecar":
        return sidecar(args.pidfile, args.label, args.threshold, args.every, args.dumps, args.out)
    if args.mode == "sidecar-stop":
        return sidecar_stop(args.pidfile, args.out)
    if args.mode == "dump":
        print(dump(args.pid, args.label, args.out)["path"])
        return 0
    try:
        return probe(args.max_seconds)
    except Exception as exc:   # the probe never fails the job
        print(f"maven_watch probe: sin medir ({type(exc).__name__})", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
