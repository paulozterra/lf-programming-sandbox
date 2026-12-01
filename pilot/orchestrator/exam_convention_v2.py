"""S2 (CHG-0729): LF exam convention v2 (an LF version; the vendor oracle
manifest keeps ``schema_version: 1`` and a single command).

* The examiner's ``exam.py`` does NOT define ``fail``. ``publish_exam``
  injects a fixed preamble that defines ``fail(code)``, ``lf_cleanup(fn)`` and
  ``lf_popen(...)``, runs the exam body once (preparation -> cases ->
  cleanup in ``finally``) and exits with:
  - 0 when the body completes;
  - the private exit code of the failure code (64-125, deterministic: sorted
    codes, 64 + index) when ``fail("CODE...")`` is called;
  - 1 for any other exception or interpreter error ("not determined").
  Signals and kills give a negative code ("not determined").
* An AST lint forbids ``sys.exit``, ``os._exit``, ``exit``, ``quit``,
  ``SystemExit``, ``os.exec*``, redefining ``fail`` or the preamble names,
  dynamic code (``exec``/``eval``/``compile``/``__import__``) and broad
  ``except`` clauses that could swallow ``fail``. A subprocess exit code
  therefore cannot become the exam's exit code.
* ``signal`` maps each private exit code to a public obligation
  (``REQ-*`` of the lot, a ``STD-*`` of the delivered context,
  ``CONTRACT:<public path>``, ``REQUEST``) or ``None`` (``env:``).
"""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

CONVENTION = "LF_S2_V2"
EXIT_MIN, EXIT_MAX = 64, 125
FAIL_CODE = re.compile(r"""fail\(\s*f?["']([A-Z][A-Z0-9_]*)""")
RESERVED = frozenset({"fail", "lf_cleanup", "lf_popen"})
EXIT_NAMES = frozenset({"exit", "quit", "SystemExit"})
EXIT_ATTRS = frozenset({"exit", "_exit", "execv", "execve", "execl", "execle", "execlp",
                        "execlpe", "execvp", "execvpe", "fexecve"})
DYNAMIC = frozenset({"exec", "eval", "compile", "__import__"})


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
    """Reject a v2 exam that could fake or propagate an exit code."""
    try:
        tree = ast.parse(script)
    except SyntaxError:
        raise ConventionBlocked("EXAM_LINT_SYNTAX") from None
    for node in ast.walk(tree):
        bound = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.append(node.name)
        elif isinstance(node, (ast.Assign,)):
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
            for alias in node.names:
                bound.append(alias.asname or alias.name.split(".")[0])
                if isinstance(node, ast.ImportFrom) and alias.name in EXIT_ATTRS | EXIT_NAMES:
                    raise ConventionBlocked("EXAM_V2_LINT_EXIT")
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
            if node.id.lower().startswith("_lf_"):
                raise ConventionBlocked("EXAM_V2_LINT_RESERVED_NAME")
        if isinstance(node, ast.Attribute) and node.attr in EXIT_ATTRS:
            raise ConventionBlocked("EXAM_V2_LINT_EXIT")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and (
                node.value in EXIT_ATTRS or node.value in EXIT_NAMES):
            # getattr(sys, "exit") and similar indirections.
            raise ConventionBlocked("EXAM_V2_LINT_EXIT")
        if isinstance(node, ast.ExceptHandler):
            if node.type is None or (isinstance(node.type, ast.Name)
                                     and node.type.id == "BaseException"):
                raise ConventionBlocked("EXAM_V2_LINT_BROAD_EXCEPT")
            if isinstance(node.type, ast.Tuple) and any(
                    isinstance(e, ast.Name) and e.id == "BaseException" for e in node.type.elts):
                raise ConventionBlocked("EXAM_V2_LINT_BROAD_EXCEPT")


PREAMBLE = '''import sys as _lf_sys
import os as _lf_os
import re as _lf_re
_LF_EXIT = {exit_map}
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
    _lf_sys.stdout.flush()
    _lf_sys.stderr.flush()
finally:
    _lf_os._exit(_lf_rc)
'''


def wrap(script: str) -> str:
    """The single-command v2 exam: fixed preamble + the exam body as data."""
    mapping = exit_map(script)
    return PREAMBLE.format(exit_map=json.dumps(mapping, sort_keys=True),
                           body=repr(script))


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


def functional_failure(returncode, signal: dict) -> bool:
    """A mutant counts only if it fails with a mapped, non-null obligation."""
    return (type(returncode) is int and EXIT_MIN <= returncode <= EXIT_MAX
            and signal.get(str(returncode)) is not None)
