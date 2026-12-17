"""CHG-1027: the output limit of the visible commands that run a test suite.

The Worker's acceptance runner (vendor ``run_acceptance_command``) stops a
visible command once stdout+stderr pass its ``max_output_bytes`` and fails it
with ``OUTPUT_LIMIT_EXCEEDED``. ``generate_chain`` writes 32000 for every
command. ``mvn ... package`` runs the backend's whole test suite, and its
output grows with every Spring context a test adds (about 2.9 KB each,
measured 17/12/2026 on main with the Worker's environment):

    extra @SpringBootTest   0       2       5       7       8       9
    bytes                   31052   34378   44348   50997   54458   190090 (FAIL)

Main alone is at 97 % of 32000; two more contexts exceed it (req1426backend2,
T40 of #1460). Nine more exhaust PostgreSQL's 100 connections (Hikari pool
of 10 per cached context): the suite fails for that reason, whatever the
limit. So the largest passing output today is about 54.5 KB.

MAVEN_SUITE_LIMIT = 128000 (4 times the old limit, 2.35 times the largest
passing output) leaves room for about 33 more contexts than main if that
connection ceiling is ever raised, and for the other tests' own lines. It
is raised only for the commands that run a Maven test suite: a lifecycle
goal that includes ``test`` (test, package, verify, install) without
``-DskipTests`` / ``-Dmaven.test.skip``. Every other command keeps its limit.

What the builder (GPT) receives does not grow: the Worker keeps only the last
4000 characters of stdout and of stderr of each command (vendor worker.py,
``_output_record``) and the feedback delivery caps the whole at 24000 bytes
(native_feedback_delivery.MAX_BYTES). A larger limit only moves that tail to
the real end of the output, instead of the point where the command was cut.

The lot templates are not changed (no exam key, T26 or T7 receipt changes):
the registration raises the limit (register_task_context.register), as it
already adds the Spotless command. A registration written before CHG-1027
keeps its 32000 and is replayed with the rule it was written with
(``limits_applied``).
"""
from __future__ import annotations

import copy
from pathlib import Path

MAVEN_SUITE_LIMIT = 128000
_SUITE_GOALS = frozenset({"test", "package", "verify", "install"})
_SKIP = ("-DskipTests", "-Dmaven.test.skip")


def runs_maven_suite(argv) -> bool:
    """A Maven invocation whose lifecycle runs the test suite."""
    if not isinstance(argv, (list, tuple)) or not argv or not all(isinstance(a, str) for a in argv):
        return False
    if Path(argv[0]).name not in ("mvn", "mvnw"):
        return False
    if any(a == s or a.startswith(s + "=") for a in argv for s in _SKIP):
        return False
    return any(a in _SUITE_GOALS for a in argv[1:])


def limit_for(command: dict) -> int | None:
    """The limit the registration gives ``command`` (its own, or the suite's)."""
    own = command.get("max_output_bytes") if isinstance(command, dict) else None
    if type(own) is not int:
        return None
    if runs_maven_suite(command.get("argv")):
        return max(own, MAVEN_SUITE_LIMIT)
    return own


def with_visible_limits(commands: list) -> list:
    """Copies of ``commands`` with the suite limit applied; others unchanged."""
    out = []
    for command in commands:
        item = copy.deepcopy(command)
        if isinstance(item, dict) and limit_for(item) is not None:
            item["max_output_bytes"] = limit_for(item)
        out.append(item)
    return out


def same_command(template_command: dict, registered_command: dict) -> bool:
    """The registered command is the template's, as written or with the limit."""
    if registered_command == template_command:
        return True
    if not isinstance(template_command, dict):
        return False
    return with_visible_limits([template_command])[0] == registered_command


def limits_applied(spec: dict) -> bool:
    """Was this registered spec written with CHG-1027's rule?

    False when any suite command keeps a limit below MAVEN_SUITE_LIMIT; a spec
    without suite commands gives the same result either way (True)."""
    commands = spec.get("acceptance_commands") if isinstance(spec, dict) else None
    for command in commands if isinstance(commands, list) else []:
        if (isinstance(command, dict) and runs_maven_suite(command.get("argv"))
                and type(command.get("max_output_bytes")) is int
                and command["max_output_bytes"] < MAVEN_SUITE_LIMIT):
            return False
    return True
