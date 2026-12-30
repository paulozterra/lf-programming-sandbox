"""S2 (CHG-0729): LF exam convention v2 (an LF version; the vendor oracle
manifest keeps ``schema_version: 1`` and a single command).

* The examiner's ``exam.py`` does NOT define ``fail``. ``publish_exam``
  injects a fixed preamble that defines ``fail(code)``, ``lf_cleanup(fn)`` and
  ``lf_popen(...)``, runs the exam body once (preparation -> cases ->
  cleanup in ``finally``) and exits with:
  - 0 when the body completes;
  - the private exit code of the failure code (64-125, deterministic: sorted
    codes, 64 + index) when ``fail("CODE...")`` is called;
  - 1 for any other exception, interpreter error or unknown code ("not
    determined"). Signals and kills give a negative code ("not determined").
* R1 B2: the candidate is examined only through external interfaces (HTTP,
  SQL, a subprocess whose own exit code is never propagated). The preamble
  removes the working directory (the candidate workspace) from ``sys.path``
  before any other import, installs an import guard that refuses any module
  located outside the interpreter's own installation, and turns a reserved
  code into 1 if a module from the workspace was loaded anyway. The AST lint
  is the examiner's DISCIPLINE (it rejects exits, dynamic resolution, import
  machinery and broad excepts), not a Python sandbox.
* R1 B4: the oracle itself commits to the diagnostic map: the preamble
  carries ``_LF_SIGNAL_SHA256``, the digest of the private ``signal`` map.
  holdout_sha256 (registered at publication, immutable) therefore pins the
  map; a reference whose map does not match gives no signal, and a new trace
  produces a different oracle (a new exam version), never a silent reassign.
* CHG-1034 (owner, 18/12/2026): a body may run independent cases with
  ``lf_case(fn)`` (usually as a decorator: the case runs right there). A
  ``fail`` inside a case ends only that case. The exit code stays the FIRST
  failure in execution order, so everything that reads the exit code reads
  what a sequential exam gives; the preamble then writes, as the LAST stderr
  line and after closing every process it started, ``LF_S2_FAILS:<codes>``
  with every failure in order. An unknown code or any exception still gives
  1 for the whole exam. Only a body that calls ``lf_case`` gets this; every
  other oracle (published ones included) keeps its bytes.
* CHG-1232: a body may start the screen with ``lf_start_screen()`` instead of
  writing its own start: the project's own install and run commands, the wait
  and the single retry of the browser gate, and the whole process tree closed
  (``lf_stop_screen()``, also in ``finally``). It returns the base URL, or
  None after writing one closed cause (ENV_CAUSES) to stderr; the body then
  calls ``fail`` with its own ``env:`` code. Injected only into a body that
  names it; every other oracle keeps its bytes.
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from pathlib import Path

CONVENTION = "LF_S2_V2"
SIGNAL_SCHEMA = "LF_S2_SIGNAL_V1"
EXIT_MIN, EXIT_MAX = 64, 125
FAIL_CODE = re.compile(r"""fail\(\s*f?["']([A-Z][A-Z0-9_]*)""")
SIGNAL_DIGEST = re.compile(r'\A(?:[^\n]*\n){0,40}?_LF_SIGNAL_SHA256 = "([0-9a-f]{64})"\n')
RESERVED = frozenset({"fail", "lf_cleanup", "lf_popen", "lf_case",
                      "lf_start_screen", "lf_stop_screen"})
EXIT_NAMES = frozenset({"exit", "quit", "SystemExit"})
# Only exits that could carry a chosen code. kill/abort give a negative code
# ("not determined") and process.kill() is legitimate cleanup.
EXIT_ATTRS = frozenset({"exit", "_exit", "execv", "execve", "execl", "execle", "execlp",
                        "execlpe", "execvp", "execvpe", "fexecve"})
DYNAMIC = frozenset({"exec", "eval", "compile", "__import__", "getattr", "setattr",
                     "delattr", "vars", "globals", "locals", "breakpoint"})
IMPORT_MACHINERY = frozenset({"importlib", "runpy", "imp", "pkgutil", "zipimport", "ctypes",
                              "cffi", "code", "codeop", "builtins", "inspect", "gc", "operator",
                              "site", "sysconfig", "marshal"})
SYS_ATTRS = frozenset({"path", "meta_path", "path_hooks", "path_importer_cache", "modules",
                       "addaudithook", "settrace", "setprofile", "excepthook"})


class ConventionBlocked(RuntimeError):
    pass


def codes(script: str) -> list[str]:
    return sorted(set(FAIL_CODE.findall(script)))


def exit_map(script: str) -> dict[str, int]:
    found = codes(script)
    if not found:
        raise ConventionBlocked("EXAM_TRACE_NO_FAIL_CODES")
    if len(found) > EXIT_MAX - EXIT_MIN + 1:
        raise ConventionBlocked("EXAM_V2_TOO_MANY_FAIL_CODES")
    return {code: EXIT_MIN + index for index, code in enumerate(found)}


def _bound_names(node) -> list[str]:
    names = []
    if isinstance(node, ast.Name):
        names.append(node.id)
    elif isinstance(node, (ast.Tuple, ast.List)):
        for item in node.elts:
            names.extend(_bound_names(item))
    elif isinstance(node, ast.Starred):
        names.extend(_bound_names(node.value))
    return names


def lint(script: str) -> None:
    """Examiner discipline for a v2 exam. NOT a sandbox: it rejects the
    known ways an exam could fake or propagate an exit code, reach the
    import machinery or resolve names dynamically. Interaction with the
    candidate must go through external interfaces only."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        raise ConventionBlocked("EXAM_LINT_SYNTAX") from None
    sys_aliases = {"sys"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sys":
                    sys_aliases.add(alias.asname or "sys")
    for node in ast.walk(tree):
        bound = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.append(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                bound.extend(_bound_names(target))
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            bound.extend(_bound_names(node.target))
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            bound.extend(_bound_names(node.target))
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            bound.extend(_bound_names(node.optional_vars))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.append(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.extend(node.names)
        elif isinstance(node, ast.Delete):
            for target in node.targets:
                bound.extend(_bound_names(target))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            if isinstance(node, ast.ImportFrom) and (node.level or 0) > 0:
                raise ConventionBlocked("EXAM_V2_LINT_CANDIDATE_IMPORT")
            for alias in node.names:
                root = (node.module if isinstance(node, ast.ImportFrom) else alias.name) or ""
                if root.split(".")[0] in IMPORT_MACHINERY:
                    raise ConventionBlocked("EXAM_V2_LINT_IMPORT_MACHINERY")
                bound.append(alias.asname or alias.name.split(".")[0])
                if alias.name == "*":
                    raise ConventionBlocked("EXAM_V2_LINT_STAR_IMPORT")
                if isinstance(node, ast.ImportFrom) and alias.name in EXIT_ATTRS | EXIT_NAMES:
                    raise ConventionBlocked("EXAM_V2_LINT_EXIT")
                if isinstance(node, ast.ImportFrom) and node.module == "sys" and alias.name in SYS_ATTRS:
                    raise ConventionBlocked("EXAM_V2_LINT_IMPORT_MACHINERY")
        elif isinstance(node, ast.arg):
            bound.append(node.arg)
        if any(name in RESERVED for name in bound):
            raise ConventionBlocked("EXAM_V2_LINT_FAIL_REDEFINED")
        if any(name.lower().startswith("_lf_") for name in bound):
            raise ConventionBlocked("EXAM_V2_LINT_RESERVED_NAME")
        if isinstance(node, ast.Name):
            if node.id in EXIT_NAMES:
                raise ConventionBlocked("EXAM_V2_LINT_EXIT")
            if node.id in DYNAMIC:
                raise ConventionBlocked("EXAM_V2_LINT_DYNAMIC_CODE")
            if node.id.lower().startswith("_lf_") or (node.id.startswith("__") and node.id.endswith("__")
                                                       and node.id not in ("__name__", "__file__")):
                raise ConventionBlocked("EXAM_V2_LINT_RESERVED_NAME")
        if isinstance(node, ast.Attribute):
            if node.attr in EXIT_ATTRS:
                raise ConventionBlocked("EXAM_V2_LINT_EXIT")
            if node.attr.startswith("__") and node.attr.endswith("__"):
                raise ConventionBlocked("EXAM_V2_LINT_DYNAMIC_CODE")
            if isinstance(node.value, ast.Name) and node.value.id in sys_aliases and node.attr in SYS_ATTRS:
                raise ConventionBlocked("EXAM_V2_LINT_IMPORT_MACHINERY")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and (
                node.value in EXIT_ATTRS or node.value in EXIT_NAMES):
            raise ConventionBlocked("EXAM_V2_LINT_EXIT")
        if isinstance(node, ast.ExceptHandler):
            if node.type is None or (isinstance(node.type, ast.Name)
                                     and node.type.id == "BaseException"):
                raise ConventionBlocked("EXAM_V2_LINT_BROAD_EXCEPT")
            if isinstance(node.type, ast.Tuple) and any(
                    isinstance(e, ast.Name) and e.id == "BaseException" for e in node.type.elts):
                raise ConventionBlocked("EXAM_V2_LINT_BROAD_EXCEPT")


# The first statements touch only built-in modules. The working directory
# (the candidate workspace) leaves sys.path before any other import, so a
# candidate file such as re.py can never shadow the standard library.
PREAMBLE = '''import sys as _lf_sys
_lf_sys.path[:] = [_lf_p for _lf_p in _lf_sys.path if _lf_p not in ("", ".")]
_lf_sys.dont_write_bytecode = True
import posix as _lf_posix
_LF_SIGNAL_SHA256 = "{signal_sha256}"
_LF_EXIT = {exit_map}
_lf_cwd = _lf_posix.getcwd()
_lf_sys.path[:] = [_lf_p for _lf_p in _lf_sys.path
                   if not (_lf_p == _lf_cwd or _lf_p.startswith(_lf_cwd.rstrip("/") + "/"))]
import os as _lf_os
import re as _lf_re
import importlib.machinery as _lf_machinery
_lf_cwd = _lf_os.path.realpath(_lf_cwd)
_LF_ROOTS = tuple(sorted({{_lf_os.path.realpath(_lf_r) for _lf_r in (
    _lf_sys.prefix, _lf_sys.base_prefix, _lf_sys.exec_prefix, _lf_sys.base_exec_prefix)}}))
def _lf_allowed(_lf_origin):
    _lf_real = _lf_os.path.realpath(_lf_origin)
    if _lf_real == _lf_cwd or _lf_real.startswith(_lf_cwd + _lf_os.sep):
        return False
    return any(_lf_real.startswith(_lf_root + _lf_os.sep) for _lf_root in _LF_ROOTS)
class _LFImportGuard:
    @classmethod
    def find_spec(cls, name, path=None, target=None):
        spec = _lf_machinery.PathFinder.find_spec(name, path, target)
        if spec is None:
            return None
        places = list(spec.submodule_search_locations or [])
        if spec.origin not in (None, "built-in", "frozen"):
            places.append(spec.origin)
        if not places or not all(_lf_allowed(_lf_place) for _lf_place in places):
            raise ImportError("LF_EXAM_IMPORT_OUTSIDE_RUNTIME")
        return spec
_lf_sys.meta_path.insert(0, _LFImportGuard)
_LF_BODY = {body}
class _LFExamFail(BaseException):
    def __init__(self, rc):
        BaseException.__init__(self)
        self.rc = rc
_lf_hooks = []
_lf_procs = []
def fail(code="", *args, **kwargs):
    text = str(code)
    match = _lf_re.match(r"[A-Z][A-Z0-9_]*", text)
    rc = _LF_EXIT.get(match.group(0), 1) if match else 1
    try:
        print("FAIL " + text, file=_lf_sys.stderr, flush=True)
    except BaseException:
        pass
    raise _LFExamFail(rc)
def lf_cleanup(function):
    _lf_hooks.append(function)
    return function
def lf_popen(*args, **kwargs):
    import subprocess as _lf_subprocess
    process = _lf_subprocess.Popen(*args, **kwargs)
    _lf_procs.append(process)
    return process
def _lf_finish():
    for function in reversed(_lf_hooks):
        try:
            function()
        except BaseException:
            pass
    for process in reversed(_lf_procs):
        try:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
        except BaseException:
            pass
def _lf_foreign_code_loaded():
    for _lf_module in list(_lf_sys.modules.values()):
        _lf_file = getattr(_lf_module, "__file__", None)
        if isinstance(_lf_file, str) and not _lf_allowed(_lf_file):
            return True
    return False
_lf_rc = 1
try:
    _lf_namespace = {{"__name__": "__main__", "fail": fail, "lf_cleanup": lf_cleanup,
                     "lf_popen": lf_popen}}
    exec(compile(_LF_BODY, "<lf-exam>", "exec"), _lf_namespace)
    _lf_rc = 0
except _LFExamFail as _lf_error:
    _lf_rc = _lf_error.rc
except BaseException:
    _lf_rc = 1
finally:
    _lf_finish()
try:
    if _lf_rc != 0 and _lf_foreign_code_loaded():
        _lf_rc = 1
finally:
    try:
        _lf_sys.stdout.flush()
        _lf_sys.stderr.flush()
    finally:
        _lf_os._exit(_lf_rc)
'''


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def signal_digest(signal: dict) -> str:
    """Commitment of the private map, carried inside the oracle (B4)."""
    return hashlib.sha256(canonical({"schema_version": SIGNAL_SCHEMA, "signal": signal})).hexdigest()


# CHG-0931 (convention v3): the helper that serves a declared simulated API
# response. Injected only when the body declares LF_API_RESPONSES, so the
# oracle of every other exam (published ones included: --add-reference
# re-wraps them and must give the same bytes) is unchanged. The declaration
# is embedded here as data (_LF_API): the oracle commits to what it serves.
API_HELPER = r'''_LF_API = __LF_API_JSON__
def lf_api_route(target, name):
    import json as _lf_json
    import urllib.parse as _lf_parse
    _lf_entry = _lf_json.loads(_LF_API)[name]
    _lf_method, _lf_sep, _lf_template = _lf_entry["operation"].partition(" ")
    _lf_parts = []
    for _lf_seg in _lf_template.split("/"):
        if _lf_re.fullmatch(r"\{[^/{}]+\}", _lf_seg):
            _lf_parts.append("[^/]+")
        else:
            _lf_parts.append(_lf_re.escape(_lf_seg))
    _lf_pattern = _lf_re.compile("(?:/.*)?" + "/".join(_lf_parts) + "/?")
    _lf_status = _lf_entry["status"]
    _lf_has_body = "body" in _lf_entry
    _lf_text = _lf_json.dumps(_lf_entry.get("body"), ensure_ascii=False)
    def _lf_match(url):
        return _lf_pattern.fullmatch(_lf_parse.urlsplit(url).path) is not None
    def _lf_handle(route, *_lf_rest):
        if route.request.method.upper() != _lf_method:
            route.fallback()
        elif _lf_has_body:
            route.fulfill(status=_lf_status, content_type="application/json", body=_lf_text)
        else:
            route.fulfill(status=_lf_status, body="")
    target.route(_lf_match, _lf_handle)
'''
API_ANCHOR = "_lf_rc = 1\ntry:\n"
API_NAMESPACE = ('"lf_popen": lf_popen}', '"lf_popen": lf_popen, "lf_api_route": lf_api_route}')


def _declared_api(script: str):
    import sys
    worker = str(Path(__file__).resolve().parents[1] / "worker_v08")
    if worker not in sys.path:
        sys.path.insert(0, worker)
    from exam_api_contract import declared_responses, ApiContractError
    try:
        return declared_responses(script)
    except ApiContractError as exc:
        raise ConventionBlocked(str(exc)) from None


def wrap(script: str, signal_sha256: str = "0" * 64) -> str:
    """The single-command v2 exam: fixed preamble + the exam body as data.
    CHG-0931: a body that declares LF_API_RESPONSES also gets lf_api_route."""
    if not re.fullmatch(r"[0-9a-f]{64}", signal_sha256):
        raise ConventionBlocked("EXAM_SIGNAL_DIGEST_INVALID")
    mapping = exit_map(script)
    wrapped = PREAMBLE.format(exit_map=json.dumps(mapping, sort_keys=True),
                              body=repr(script), signal_sha256=signal_sha256)
    if uses_cases(script):
        wrapped = wrap_cases(wrapped)
    if uses_screen(script):
        wrapped = wrap_screen(wrapped)
    declared = _declared_api(script)
    if declared is None:
        return wrapped
    helper = API_HELPER.replace("__LF_API_JSON__", repr(json.dumps(
        declared, sort_keys=True, separators=(",", ":"), ensure_ascii=False)))
    if wrapped.count(API_ANCHOR) != 1 or wrapped.count(API_NAMESPACE[0]) != 1:
        raise ConventionBlocked("EXAM_PREAMBLE_ANCHOR_MISSING")
    wrapped = wrapped.replace(API_ANCHOR, helper + API_ANCHOR)
    return wrapped.replace(*API_NAMESPACE)


def _names(script: str) -> set[str]:
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return set()
    return {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}


def uses_cases(script: str) -> bool:
    """CHG-1034: the body runs independent cases with lf_case."""
    return CASE_NAME in _names(script)


def uses_screen(script: str) -> bool:
    """CHG-1232: the body names the common start (or its close)."""
    return bool({"lf_start_screen", "lf_stop_screen"} & _names(script))


# CHG-1232: ways to start a process in Python, for own_start().
PROCESS_MODULES = frozenset({"subprocess", "pty", "multiprocessing"})
PROCESS_CALLS = re.compile(r"(?:system|popen|Popen|fork|forkpty|posix_spawnp?|spawn[lv]p?e?"
                           r"|create_subprocess_(?:exec|shell))\Z")
SHELLS = frozenset({"sh", "bash", "/bin/sh", "/bin/bash"})
BROWSER_GATE_NAME = "playwright_gate.py"


def own_start(script: str) -> bool:
    """CHG-1232: the body starts processes and never asks for the common start
    (naming only lf_stop_screen does not count). Calling the browser gate with
    a plain ``subprocess.run`` is not an own start: the gate brings its own."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        return False
    if "lf_start_screen" in _names(script):
        return False
    starts = background = gate = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            starts |= any(a.name.split(".")[0] in PROCESS_MODULES for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            starts |= (node.module or "").split(".")[0] in PROCESS_MODULES
            background |= any(PROCESS_CALLS.match(a.name) for a in node.names)
        elif isinstance(node, ast.Attribute):
            background |= bool(PROCESS_CALLS.match(node.attr))
        elif isinstance(node, ast.Name):
            background |= node.id == "lf_popen"
        elif isinstance(node, ast.keyword):
            background |= node.arg == "shell"
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            background |= node.value in SHELLS
            gate |= node.value.endswith(BROWSER_GATE_NAME)
    return background or (starts and not gate)


def screen_plan() -> dict:
    """CHG-1232: how the active project starts its screen and its backend,
    from the profile (project_config.component_commands), never written by
    hand in an exam. Embedded in the oracle as data, so the oracle commits to
    it: if the profile changes later, the exam is a new version."""
    import sys
    root = str(Path(__file__).resolve().parents[2])
    if root not in sys.path:
        sys.path.insert(0, root)
    from pilot.config import project_config as pc

    def service(area: str, kind: str) -> dict:
        item = pc.area_component(area, kind)
        commands = pc.component_commands(item)
        run = commands["service"]
        return {"run": run["run"], "port": run["port"], "readiness": run["readiness"],
                "install": commands.get("install"),
                "installed": item["root"].rstrip("/") + "/node_modules" if kind == "npm" else None}
    try:
        plan = {"screen": service("FRONTEND", "npm")}
    except (ValueError, KeyError, TypeError):
        raise ConventionBlocked("EXAM_SCREEN_NOT_CONFIGURED") from None
    try:
        plan["backend"] = service("BACKEND", "maven")
    except (ValueError, KeyError, TypeError):
        plan["backend"] = None
    return plan


def wrap_screen(wrapped: str) -> str:
    """CHG-1232: the lf_start_screen variant of an already wrapped oracle."""
    if wrapped.count(API_ANCHOR) != 1 or wrapped.count(SCREEN_NAMESPACE[0]) != 1:
        raise ConventionBlocked("EXAM_PREAMBLE_ANCHOR_MISSING")
    helper = SCREEN_HELPER.replace("__LF_SCREEN_JSON__", repr(json.dumps(
        screen_plan(), sort_keys=True, separators=(",", ":"))))
    return wrapped.replace(API_ANCHOR, helper + API_ANCHOR).replace(*SCREEN_NAMESPACE)


def env_cause(stderr) -> str | None:
    """CHG-1232: the last closed cause the common start wrote, or None. Only
    a word of ENV_CAUSES ever leaves this function."""
    if not isinstance(stderr, str):
        return None
    found = [line[len(ENV_MARKER):] for line in stderr.splitlines() if line.startswith(ENV_MARKER)]
    return found[-1] if found and found[-1] in ENV_CAUSES else None


def declared_env_causes(script: str, trace: dict) -> dict[str, str]:
    """CHG-1232: exit code -> cause for the ``env:`` codes whose trace starts
    with a word of ENV_CAUSES (``env:NAVEGADOR_NO_DISPONIBLE ...``)."""
    out = {}
    for code, exit_code in exit_map(script).items():
        kind, _, value = str(trace.get(code, "")).partition(":")
        word = (value.split() or [""])[0]
        if kind == "env" and word in ENV_CAUSES:
            out[str(exit_code)] = word
    return out


# CHG-1232: the only words about an environment failure that become public.
# They say what the machine did, never what the exam checks.
ENV_MARKER = "LF_ENV_CAUSE:"
ENV_UNDECLARED = "CAUSA_NO_DECLARADA"
SCREEN_DIED = "PANTALLA_CAIDA"
ENV_CAUSES = {
    "PUERTO_OCUPADO": "otro proceso ya usaba el puerto de la aplicación",
    "PUERTO_NO_LIBERADO": "la aplicación anterior no terminó de cerrarse",
    "TIEMPO_AGOTADO": "la aplicación no respondió dentro del tiempo de espera",
    "PROCESO_TERMINADO": "el proceso de la aplicación terminó antes de responder",
    SCREEN_DIED: "la aplicación arrancó y se cayó durante el examen",
    "NO_SE_PUDO_LANZAR": "el comando de arranque no se pudo ejecutar",
    "DEPENDENCIAS_NO_INSTALADAS": "la instalación de dependencias falló o quedó incompleta",
    "SERVICIO_NO_CONFIGURADO": "el proyecto no declara cómo se arranca ese servicio",
    "COMPILACION_FALLIDA": "la compilación previa al examen falló",
    "NAVEGADOR_NO_DISPONIBLE": "el navegador de pruebas no arrancó",
    "BASE_NO_DISPONIBLE": "la base de datos desechable no respondió",
    "HERRAMIENTA_AUSENTE": "falta una herramienta en el entorno",
    "SERVICIO_NO_ARRANCA": "un servicio que el examen necesita no arrancó",
    ENV_UNDECLARED: "falló la preparación del entorno; el examen no declaró la causa",
}
SCREEN_NAMESPACE = ('"fail": fail, "lf_cleanup"',
                    '"fail": fail, "lf_start_screen": lf_start_screen, '
                    '"lf_stop_screen": lf_stop_screen, "lf_cleanup"')
# The processes stay in the exam's own session and group (a Worker timeout
# kills the group), so they are found by a private mark in their environment
# plus ancestry: killing npm alone leaves Next.js alive on the port.
SCREEN_HELPER = r'''_LF_SCREEN = __LF_SCREEN_JSON__
import json as _lf_json_screen
import signal as _lf_signal
import socket as _lf_socket
import time as _lf_time
_lf_services = _lf_json_screen.loads(_LF_SCREEN)
_lf_screen_mark = _lf_os.urandom(16).hex()
_lf_screen_procs = []
_lf_screen_ports = set()
_lf_screen_live = []
_lf_screen_started = []
_lf_screen_uninstalled = set()
def _lf_screen_pids():
    parents, found = {}, set()
    mark = ("LF_EXAM_SCREEN=" + _lf_screen_mark).encode()
    for entry in _lf_os.listdir("/proc"):
        if not entry.isdigit() or int(entry) == _lf_os.getpid():
            continue
        try:
            with open("/proc/" + entry + "/stat") as handle:
                raw = handle.read()
            fields = raw[raw.rindex(")") + 2:].split()
            if fields[0] in ("Z", "X"):
                continue
            parents[int(entry)] = int(fields[1])
            with open("/proc/" + entry + "/environ", "rb") as handle:
                if mark in handle.read().split(b"\0"):
                    found.add(int(entry))
        except (OSError, ValueError, IndexError):
            continue
    found.update(p.pid for p in _lf_screen_procs if p.poll() is None and p.pid in parents)
    grown = True
    while grown:
        new = {pid for pid, parent in parents.items() if parent in found and pid not in found}
        grown = bool(new)
        found |= new
    return found
def _lf_port_busy(port):
    with _lf_socket.socket(_lf_socket.AF_INET, _lf_socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0
def lf_stop_screen():
    # A screen that had started and is gone before anyone closed it.
    if any(p.poll() is not None or not _lf_port_busy(port) for p, port in _lf_screen_live):
        print("LF_ENV_CAUSE:PANTALLA_CAIDA", file=_lf_sys.stderr, flush=True)
    _lf_screen_live.clear()
    deadline = _lf_time.monotonic() + 15
    clean = 0
    while _lf_time.monotonic() < deadline:
        pids = _lf_screen_pids()
        for pid in pids:
            try:
                _lf_os.kill(pid, _lf_signal.SIGKILL)
            except OSError:
                pass
        for process in _lf_screen_procs:
            process.poll()
        clean = 0 if pids or any(_lf_port_busy(p) for p in _lf_screen_ports) else clean + 1
        if clean >= 2:
            _lf_screen_procs.clear()
            _lf_screen_ports.clear()
            return True
        _lf_time.sleep(0.1)
    return False
_lf_hooks.append(lf_stop_screen)
def _lf_screen_spawn(argv, log):
    import subprocess
    process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                               env={**_lf_os.environ, "CI": "true", "NEXT_TELEMETRY_DISABLED": "1",
                                    "LF_EXAM_SCREEN": _lf_screen_mark})
    _lf_screen_procs.append(process)
    return process
def _lf_screen_ready(service, seconds):
    # An open port is not a running screen: Next.js opens it before it
    # compiles and may die there. Any complete answer counts (an error page is
    # the exam's to judge); a profile with an http path needs its 200.
    if not _lf_port_busy(service["port"]):
        return False
    import http.client
    path = service["readiness"]["path"] if service["readiness"]["kind"] == "http" else None
    link = http.client.HTTPConnection("127.0.0.1", service["port"], timeout=max(1, min(30, seconds)))
    try:
        link.request("GET", path or "/")
        answer = link.getresponse()
        answer.read(65536)
        return path is None or answer.status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        link.close()
def _lf_screen_cause(log, default):
    size = _lf_os.fstat(log.fileno()).st_size
    tail = _lf_os.pread(log.fileno(), 65536, max(0, size - 65536)).lower()
    if _lf_re.search(rb"eaddrinuse|address already in use|port [0-9]+ (?:is|was already) in use", tail):
        return "PUERTO_OCUPADO"
    if _lf_re.search(rb"cannot find module|module not found|next: not found", tail):
        return "DEPENDENCIAS_NO_INSTALADAS"
    return default
def _lf_screen_installed(path):
    # Only a finished install of this copy counts: npm writes its lock last.
    # A link to another folder is not one (Next.js rejects it); only the link
    # goes, because npm ci would empty the folder behind it.
    if _lf_os.path.islink(path):
        _lf_os.unlink(path)
    return _lf_os.path.isfile(path + "/.package-lock.json")
def _lf_screen_ended(name, log):
    cause = _lf_screen_cause(log, "PROCESO_TERMINADO")
    if cause == "DEPENDENCIAS_NO_INSTALADAS":
        _lf_screen_uninstalled.add(name)     # present but unusable: the retry installs
    return cause
def _lf_screen_service(name, deadline):
    import tempfile
    service = _lf_services[name]
    if service is None:
        return "SERVICIO_NO_CONFIGURADO"
    with tempfile.TemporaryFile() as log:
        try:
            if service["install"] and (name in _lf_screen_uninstalled
                                       or not _lf_screen_installed(service["installed"])):
                _lf_screen_uninstalled.add(name)
                process = _lf_screen_spawn(service["install"], log)
                while process.poll() is None and _lf_time.monotonic() < deadline:
                    _lf_time.sleep(0.2)
                if process.poll() != 0:
                    return "DEPENDENCIAS_NO_INSTALADAS"
                _lf_screen_uninstalled.discard(name)
            free = min(deadline, _lf_time.monotonic() + 10)
            while _lf_port_busy(service["port"]):
                if _lf_time.monotonic() >= free:
                    return "PUERTO_OCUPADO"
                _lf_time.sleep(0.3)
            process = _lf_screen_spawn(service["run"], log)
            _lf_screen_ports.add(service["port"])
        except OSError:
            return "NO_SE_PUDO_LANZAR"
        limit = min(deadline, _lf_time.monotonic() + service["readiness"]["timeout_seconds"])
        while _lf_time.monotonic() < limit:
            if process.poll() is not None:
                return _lf_screen_ended(name, log)
            if _lf_screen_ready(service, limit - _lf_time.monotonic()):
                _lf_time.sleep(0.5)
                if process.poll() is None and _lf_port_busy(service["port"]):
                    _lf_screen_started.append((process, service["port"]))
                    return None
            _lf_time.sleep(0.3)
        return _lf_screen_cause(log, "TIEMPO_AGOTADO")
def lf_start_screen(backend=False, seconds=240):
    deadline = _lf_time.monotonic() + seconds
    cause = None
    for attempt in (1, 2):
        if cause is not None:
            if deadline - _lf_time.monotonic() < 15:
                break
            _lf_time.sleep(5)
        cause = None if lf_stop_screen() else "PUERTO_NO_LIBERADO"
        _lf_screen_started.clear()
        for name in (("backend", "screen") if backend else ("screen",)):
            cause = cause or _lf_screen_service(name, deadline)
        if cause is None:
            _lf_screen_live.extend(_lf_screen_started)
            return "http://127.0.0.1:" + str(_lf_services["screen"]["port"])
        lf_stop_screen()
    print("LF_ENV_CAUSE:" + cause, file=_lf_sys.stderr, flush=True)
    return None
'''


def wrap_cases(wrapped: str) -> str:
    """CHG-1034: the lf_case variant of an already wrapped oracle. The exit
    code is still the FIRST failure in execution order (the same code a
    sequential exam would give: mutants, T40, derivation and rule coverage
    read it as before); the last stderr line lists every failure."""
    for old, _new in CASE_EDITS:
        if wrapped.count(old) != 1:
            raise ConventionBlocked("EXAM_PREAMBLE_ANCHOR_MISSING")
    for old, new in CASE_EDITS:
        wrapped = wrapped.replace(old, new)
    if wrapped.count(API_ANCHOR) != 1:
        raise ConventionBlocked("EXAM_PREAMBLE_ANCHOR_MISSING")
    return wrapped.replace(API_ANCHOR, CASE_HELPER + API_ANCHOR)


def oracle_uses_cases(oracle_manifest: bytes | dict) -> bool:
    """CHG-1034: whether a pinned oracle is an lf_case oracle. Read from the
    preamble's own lines only: the body is one repr line and never matches."""
    try:
        manifest = (json.loads(oracle_manifest) if isinstance(oracle_manifest, (bytes, str))
                    else oracle_manifest)
        commands = manifest["commands"]
        if not isinstance(commands, list) or len(commands) != 1:
            return False
        argv = commands[0]["argv"]
        script = "".join(argv[3:]) if len(argv) > 3 else ""
    except (KeyError, TypeError, ValueError, IndexError):
        return False
    return CASE_EDITS[0][1] in script


def parse_fails(stderr) -> tuple[int, ...] | str | None:
    """CHG-1034: the failures an lf_case oracle reports. None when there is
    no marker (an exam without cases, or a lost marker: one obligation, as
    before); FAILS_INVALID for any doubt (more than one marker, not the last
    line, bad shape, out of range or repeated code); otherwise the exit codes
    in execution order. Only integers ever leave this function."""
    if not isinstance(stderr, str):
        return None
    if CASE_MARKER not in stderr:
        return None
    lines = stderr.rstrip("\n").split("\n")
    if sum(CASE_MARKER in line for line in lines) != 1:
        return FAILS_INVALID
    match = FAILS_LINE.fullmatch(lines[-1])
    if not match:
        return FAILS_INVALID
    parts = match.group(1).split(",")
    values = tuple(int(part) for part in parts)
    if (any(part != str(value) for part, value in zip(parts, values))
            or len(set(values)) != len(values)
            or not all(EXIT_MIN <= value <= EXIT_MAX for value in values)):
        return FAILS_INVALID
    return values


# CHG-1034 (owner, 18/12/2026: the verdict names every failed rule). Only a
# body that calls lf_case gets this; every other oracle keeps its bytes.
CASE_NAME = "lf_case"
CASE_MARKER = "LF_S2_FAILS:"
FAILS_INVALID = "LF_S2_FAILS_INVALID"
FAILS_LINE = re.compile(r"LF_S2_FAILS:([0-9]{2,3}(?:,[0-9]{2,3}){0,61})\Z")
CASE_HELPER = '''_lf_failed = []
def lf_case(function):
    try:
        function()
    except _LFExamFail as _lf_case_error:
        if _lf_case_error.rc == 1:
            raise
        _lf_failed.append(_lf_case_error.rc)
    return function
'''
CASE_EDITS = (
    ('    exec(compile(_LF_BODY, "<lf-exam>", "exec"), _lf_namespace)\n    _lf_rc = 0\n',
     '    _lf_namespace["lf_case"] = lf_case\n'
     '    exec(compile(_LF_BODY, "<lf-exam>", "exec"), _lf_namespace)\n'
     '    _lf_rc = _lf_failed[0] if _lf_failed else 0\n'),
    ('except _LFExamFail as _lf_error:\n    _lf_rc = _lf_error.rc\n',
     'except _LFExamFail as _lf_error:\n    _lf_rc = _lf_error.rc\n'
     '    if _lf_rc != 1:\n        _lf_failed.append(_lf_rc)\n        _lf_rc = _lf_failed[0]\n'),
    ('    try:\n        _lf_sys.stdout.flush()\n        _lf_sys.stderr.flush()\n',
     '    try:\n        _lf_sys.stdout.flush()\n'
     '        if _lf_rc not in (0, 1) and _lf_failed and _lf_failed[0] == _lf_rc:\n'
     '            print("LF_S2_FAILS:" + ",".join(str(_lf_code) for _lf_code in dict.fromkeys(_lf_failed)),\n'
     '                  file=_lf_sys.stderr)\n'
     '        _lf_sys.stderr.flush()\n'),
)


def oracle_signal_digest(oracle_manifest: bytes | dict) -> str | None:
    """The map commitment of a v2 oracle (None for a legacy oracle). Read
    from the fixed preamble header only, never from the exam body."""
    try:
        manifest = (json.loads(oracle_manifest) if isinstance(oracle_manifest, (bytes, str))
                    else oracle_manifest)
        commands = manifest["commands"]
        if not isinstance(commands, list) or len(commands) != 1:
            return None
        argv = commands[0]["argv"]
        script = "".join(argv[3:]) if len(argv) > 3 else ""
    except (KeyError, TypeError, ValueError, IndexError):
        return None
    match = SIGNAL_DIGEST.match(script)
    digest = match.group(1) if match else None
    return digest if digest and digest != "0" * 64 else None


def obligation_for(target: str, *, lot_rules: set[str], delivered_standards,
                   public_path) -> str | None:
    """Public obligation of one trace target, or None for env:. Raises
    ConventionBlocked when the target is not public to this constructor."""
    kind, _, value = str(target).partition(":")
    value = value.strip()
    if kind == "env":
        return None
    if kind == "request":
        return "REQUEST"
    if kind == "contract":
        if not public_path(value):
            raise ConventionBlocked("EXAM_SIGNAL_CONTRACT_NOT_PUBLIC:" + value)
        return "CONTRACT:" + value
    if kind == "rule":
        if value.startswith("STD-"):
            if value not in delivered_standards():
                raise ConventionBlocked("EXAM_SIGNAL_STD_NOT_DELIVERED:" + value)
            return value
        requirement = "REQ-" + value
        if requirement not in lot_rules:
            raise ConventionBlocked("EXAM_SIGNAL_RULE_NOT_IN_LOT:" + value)
        return requirement
    raise ConventionBlocked("EXAM_SIGNAL_TRACE_KIND_INVALID")


def build_signal(script: str, trace: dict, *, lot_rules: set[str], delivered_standards,
                 public_path) -> dict[str, str | None]:
    """{"<exit code>": obligation | None}, validated against the lot and the
    context delivered to the constructor."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "worker_v08"))
    from native_exam_control import validate_signal, valid_obligation
    mapping = exit_map(script)
    if set(trace) != set(mapping):
        raise ConventionBlocked("EXAM_SIGNAL_TRACE_MISMATCH")
    signal = {}
    for code, exit_code in sorted(mapping.items()):
        obligation = obligation_for(trace[code], lot_rules=lot_rules,
                                    delivered_standards=delivered_standards,
                                    public_path=public_path)
        if obligation is not None and not valid_obligation(obligation):
            raise ConventionBlocked("EXAM_SIGNAL_OBLIGATION_INVALID:" + code)
        signal[str(exit_code)] = obligation
    try:
        validate_signal(signal)
    except ValueError:
        raise ConventionBlocked("EXAM_SIGNAL_INVALID") from None
    return signal


def functional_failure(result, signal: dict) -> bool:
    """B5: a mutant counts only as the Worker would see it: status FAIL,
    reason EXIT_NONZERO and a reserved exit code mapped to an obligation."""
    status = getattr(result, "status", None)
    reason = getattr(result, "reason", None)
    returncode = getattr(result, "returncode", None)
    return (status == "FAIL" and reason == "EXIT_NONZERO"
            and type(returncode) is int and EXIT_MIN <= returncode <= EXIT_MAX
            and signal.get(str(returncode)) is not None)
