"""T54 phase 1: validated, explicit per-project paths. No consumers yet.

All paths are repository-relative; a project config never authorizes a path
outside its declared write roots. Existing symlinks in any path ancestor deny.
"""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from collections.abc import Mapping, Set as AbcSet

ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = "pilot/config/projects"
PROJECT_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
PART = re.compile(r"[A-Za-z0-9._-]+\Z")
TEMPLATE = re.compile(
    r"(?P<root>[A-Za-z0-9._/-]+)/\{request\}/templates/\{task\}\.task\.json\Z"
)
REQUIRED_STORAGE = frozenset({
    "requests_root", "registrations_root", "chain_plans_root",
    "task_template_pattern",
})
# T54 phase 3a: components are an open map (a project may have no frontend,
# or several services). Every component declares the same complete shape;
# optional facts are explicit null / [] rather than absent keys.
COMPONENT_KEYS = frozenset({
    "kind", "root", "build_file", "lock_file", "source_roots", "resource_roots",
    "test_roots", "affected_test_roots", "migrations_root", "config_files", "generated_client",
})
COMPONENT_KINDS = frozenset({"maven", "npm"})
# CHG-1118 (E3 A1, owner 28/12/2026): one optional block per component says how
# the route builds, checks, starts and prepares it. A component of the sandbox
# project may omit it: it then gets today's Spring Boot / Next.js commands
# (legacy_commands), byte for byte. Any other project must declare the block on
# every component and never inherits those commands. A block, when present, is
# complete: every key, with null only where a fact does not apply.
COMPONENT_OPTIONAL_KEYS = frozenset({"commands"})
COMMANDS_VERSION = "LF_COMPONENT_COMMANDS_V1"
LEGACY_COMMANDS_PROJECT = "sandbox"
COMMANDS_KEYS = {
    "maven": frozenset({"schema_version", "maven_settings", "build", "infra_build",
                        "format_check", "service", "rollback_root", "prepare_cache"}),
    "npm": frozenset({"schema_version", "install", "service", "prepare_cache"}),
}
SERVICE_KEYS = frozenset({"run", "start", "stop", "port", "readiness", "contract_url"})
READINESS_KEYS = frozenset({"kind", "path", "timeout_seconds"})
READINESS_KINDS = frozenset({"tcp", "http"})
# The program each command may run: a maven component runs Maven (its service
# also java -jar); an npm component runs npm.
COMMAND_PROGRAMS = {"maven": frozenset({"mvn"}), "npm": frozenset({"npm"})}
SERVICE_PROGRAMS = {"maven": frozenset({"mvn", "java"}), "npm": frozenset({"npm"})}
MAX_ARGV = 32
MAX_PREPARE_COMMANDS = 8
ARG = re.compile(r"[^\x00-\x1f\x7f]{1,512}\Z")
LOCAL_URL = re.compile(r"http://127[.]0[.]0[.]1:(?P<port>[0-9]{1,5})(?P<path>/[A-Za-z0-9/_.?=&-]*)\Z")
COMPONENT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
GENERATED_CLIENT_KEYS = frozenset({"dir", "script", "generator"})
NPM_SCRIPT = re.compile(r"[a-z][a-z0-9:_-]{0,63}\Z")
# Lot areas are route vocabulary (CP3.x); their roots are project facts.
AREA_ORDER = ("CONTRATO", "INFRA", "DATA", "BACKEND", "FRONTEND")
AREAS = frozenset(AREA_ORDER)
# Control-plane protections are a route invariant, not a project choice: no
# project configuration may omit or lift them (review of PR #361, H1/H5).
CONTROL_PLANE_PROTECTED = (".github/**", ".lf/**", "pilot/**", "vendor/**")
AREA_KEYS = frozenset({"write_prefixes", "project_roots"})
LOT_POLICY_AREA_KEYS = frozenset({"unprotect", "unprotect_if_written", "protect", "context_files"})
# CHG-1141: how many files one lot may write. Absent: 6, as before.
DEFAULT_LOT_FILES = 6
MAX_LOT_FILES = 12
REQUIRED_TOP = frozenset({
    "schema_version", "project_id", "storage", "components", "areas",
    "lot_policy", "protected_paths", "write_roots",
})
SCHEMA_VERSION = "LF_PROJECT_CONFIG_V2"
# Optional top-level sections. CHG-1101: "deploy" is how a project is deployed;
# a project without it produces no deployment package (no error).
# CHG-1140: "stack_pins" names, per area, the route skill a product's lots get
# (a file of STACK_PINS_DIR). A project without it (the sandbox) keeps today's
# pinned LF stack and the Next.js pin.
OPTIONAL_TOP = frozenset({"backlog_transfer_delegations", "deploy", "stack_pins"})
STACK_PINS_DIR = "pilot/config/stack_pins"
STACK_PIN_AREAS = frozenset({"BACKEND", "DATA", "FRONTEND"})
DEPLOY_VERSION = "LF_PROJECT_DEPLOY_V1"
DEPLOY_KEYS = frozenset({"schema_version", "project_name", "units", "migrations",
                         "environments", "trigger"})
DEPLOY_UNIT_KEYS = frozenset({"name", "path", "build", "platform", "port", "health_path", "env"})
DEPLOY_BUILD_KEYS = frozenset({"context", "dockerfile"})
DEPLOY_ENV_KEYS = frozenset({"name", "type", "secret", "secret_ref"})
DEPLOY_ENV_PUBLIC_KEYS = frozenset({"name", "type", "secret"})
DEPLOY_MIGRATION_KEYS = frozenset({"tool", "path", "unit"})
DEPLOY_UNIT_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}\Z")
DEPLOY_PROJECT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
DEPLOY_PLATFORMS = frozenset({"linux/arm64", "linux/amd64"})
DEPLOY_ENVIRONMENT = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
DEPLOY_TRIGGERS = frozenset({"workflow_dispatch", "tag"})
DEPLOY_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,127}\Z")
DEPLOY_ENV_TYPES = frozenset({"string", "int", "bool", "url"})
DEPLOY_SECRET_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9/_.-]{0,255}\Z")
DEPLOY_HEALTH = re.compile(r"/[A-Za-z0-9/_.-]*\Z")
DEPLOY_MIGRATION_TOOLS = frozenset({"flyway"})


class ProjectConfigError(ValueError):
    """Configuration is missing, unsafe or inconsistent."""


def _deny() -> None:
    raise ProjectConfigError("PROJECT_CONFIG_INVALID")


def _object(value: object, keys: frozenset[str]) -> dict:
    if type(value) is not dict or set(value) != keys:
        _deny()
    return value


def _path(value: object, root: Path, *, glob: bool = False) -> str:
    if not isinstance(value, str) or not value or "\\" in value or value.startswith("/"):
        _deny()
    if "//" in value or value.endswith("/") or ":" in value or "\x00" in value:
        _deny()
    parts = value.split("/")
    if any(p in ("", ".", "..") for p in parts):
        _deny()
    for p in parts:
        if glob:
            # Only a complete glob segment or a __tests__-style name is allowed.
            if p in ("*", "**"):
                continue
        if not PART.fullmatch(p):
            _deny()
    # Do not follow any symlink, including ancestors of a path that does not
    # exist yet. Path.resolve() alone would conceal the link.
    cursor = root
    for part in parts:
        if part in ("*", "**"):
            break
        cursor = cursor / part
        if cursor.is_symlink():
            _deny()
    return value


def _paths(value: object, root: Path, *, glob: bool = False) -> list[str]:
    if type(value) is not list or not value:
        _deny()
    paths = [_path(v, root, glob=glob) for v in value]
    if len(paths) != len(set(paths)):
        _deny()
    return paths


def _within(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent + "/")


def _optional_path(value: object, root: Path, parent: str) -> str | None:
    if value is None:
        return None
    path = _path(value, root)
    if not _within(path, parent):
        _deny()
    return path


def _list_within(value: object, root: Path, parent: str, *, allow_empty: bool) -> list[str]:
    if type(value) is not list or (not value and not allow_empty):
        _deny()
    paths = [_path(v, root) for v in value]
    if len(paths) != len(set(paths)) or any(not _within(p, parent) for p in paths):
        _deny()
    return paths


def _argv(value: object, programs: frozenset[str]) -> list[str]:
    """A command line: plain arguments, a known program, no absolute path or
    parent segment (it runs from the checkout root)."""
    if type(value) is not list or not value or len(value) > MAX_ARGV:
        _deny()
    for arg in value:
        if not isinstance(arg, str) or not ARG.fullmatch(arg) or arg.startswith("/"):
            _deny()
        if ".." in arg.replace("\\", "/").split("/") or "/../" in arg:
            _deny()
    if value[0] not in programs:
        _deny()
    return value


def _maven_argv(value: object, programs: frozenset[str], item: dict, settings: str | None) -> list[str]:
    """A Maven command builds the component's own build file and passes the
    declared settings with -s (owner D2), or none at all."""
    argv = _argv(value, programs)
    if argv[0] != "mvn":
        return argv
    pairs = [(argv[i], argv[i + 1]) for i in range(len(argv) - 1)]
    if pairs.count(("-f", item["build_file"])) != 1 or argv.count("-f") != 1:
        _deny()
    if settings is None:
        if "-s" in argv or "--settings" in argv:
            _deny()
    elif pairs.count(("-s", settings)) != 1 or argv.count("-s") != 1 or "--settings" in argv:
        _deny()
    return argv


def _service(value: object, item: dict, settings: str | None) -> None:
    service = _object(value, SERVICE_KEYS)
    kind = item["kind"]
    _maven_argv(service["run"], SERVICE_PROGRAMS[kind], item, settings)
    # start/stop are a pair: both null (the route launches "run" and kills it)
    # or both commands that return (Spring Boot's start/stop goals).
    if (service["start"] is None) != (service["stop"] is None):
        _deny()
    for key in ("start", "stop"):
        if service[key] is not None:
            _maven_argv(service[key], COMMAND_PROGRAMS[kind], item, settings)
    port = service["port"]
    if type(port) is not int or not 1024 <= port <= 65535:
        _deny()
    ready = _object(service["readiness"], READINESS_KEYS)
    if ready["kind"] not in READINESS_KINDS:
        _deny()
    if ready["kind"] == "tcp" and ready["path"] is not None:
        _deny()
    if ready["kind"] == "http" and (not isinstance(ready["path"], str)
                                    or not DEPLOY_HEALTH.fullmatch(ready["path"])):
        _deny()
    if type(ready["timeout_seconds"]) is not int or not 1 <= ready["timeout_seconds"] <= 600:
        _deny()
    url = service["contract_url"]
    if url is not None:
        match = LOCAL_URL.fullmatch(url) if isinstance(url, str) else None
        if match is None or int(match["port"]) != port:
            _deny()


def _commands(value: object, item: dict, root: Path) -> None:
    kind = item["kind"]
    block = _object(value, COMMANDS_KEYS[kind])
    if block["schema_version"] != COMMANDS_VERSION:
        _deny()
    settings = None
    if kind == "maven":
        settings = block["maven_settings"]
        if settings is not None:
            settings = _path(settings, root)
        for key in ("build", "infra_build", "format_check"):
            _maven_argv(block[key], COMMAND_PROGRAMS[kind], item, settings)
        if block["rollback_root"] is not None:
            if item["migrations_root"] is None:
                _deny()
            _optional_path(block["rollback_root"], root, item["root"])
            if _within(block["rollback_root"], item["migrations_root"]):
                _deny()  # Flyway would apply the U<n> files as migrations
    else:
        _argv(block["install"], COMMAND_PROGRAMS[kind])
    _service(block["service"], item, settings)
    prepare = block["prepare_cache"]
    if type(prepare) is not list or len(prepare) > MAX_PREPARE_COMMANDS:
        _deny()
    for argv in prepare:
        _maven_argv(argv, COMMAND_PROGRAMS[kind], item, settings)


def _component(item: object, root: Path) -> str:
    keys = COMPONENT_KEYS
    if type(item) is dict:
        keys = COMPONENT_KEYS | (COMPONENT_OPTIONAL_KEYS & set(item))
    item = _object(item, keys)
    if item["kind"] not in COMPONENT_KINDS:
        _deny()
    base = _path(item["root"], root)
    if not _within(_path(item["build_file"], root), base):
        _deny()
    _optional_path(item["lock_file"], root, base)
    _list_within(item["source_roots"], root, base, allow_empty=False)
    _list_within(item["resource_roots"], root, base, allow_empty=True)
    tests = _list_within(item["test_roots"], root, base, allow_empty=True)
    # T54 3c: project tests a lot may legitimately update ("pruebas afectadas");
    # always a subset of the protected test roots.
    affected = _list_within(item["affected_test_roots"], root, base, allow_empty=True)
    if not set(affected) <= set(tests):
        _deny()
    _optional_path(item["migrations_root"], root, base)
    _list_within(item["config_files"], root, base, allow_empty=True)
    client = item["generated_client"]
    if client is not None:
        client = _object(client, GENERATED_CLIENT_KEYS)
        _optional_path(client["dir"], root, base)
        _optional_path(client["generator"], root, base)
        if not isinstance(client["script"], str) or not NPM_SCRIPT.fullmatch(client["script"]):
            _deny()
        if item["kind"] != "npm":
            _deny()
    if "commands" in item:
        _commands(item["commands"], item, root)
    return base


def _prefix(value: object, root: Path) -> str:
    if not isinstance(value, str) or not value.endswith("/"):
        _deny()
    _path(value[:-1], root)
    return value


def _areas(value: object, root: Path) -> None:
    if type(value) is not dict or set(value) != AREAS:
        _deny()
    for area in value.values():
        area = _object(area, AREA_KEYS)
        for key in AREA_KEYS:
            prefixes = area[key]
            if type(prefixes) is not list or not prefixes:
                _deny()
            checked = [_prefix(v, root) for v in prefixes]
            if len(checked) != len(set(checked)):
                _deny()


def _lot_policy(value: object, root: Path) -> None:
    """Per-area protection of generated lot templates (T54 phase 3b).

    protected_base applies to every lot; an area may only unprotect entries of
    the base (never invent a hole), and add globs or exact context files.
    """
    keys = frozenset({"protected_base", "areas"})
    if type(value) is dict and "max_lot_files" in value:
        keys |= {"max_lot_files"}
        if (type(value["max_lot_files"]) is not int
                or not DEFAULT_LOT_FILES <= value["max_lot_files"] <= MAX_LOT_FILES):
            _deny()
    value = _object(value, keys)
    base = _paths(value["protected_base"], root, glob=True)
    if not set(CONTROL_PLANE_PROTECTED) <= set(base):
        _deny()
    areas = value["areas"]
    if type(areas) is not dict or set(areas) != AREAS:
        _deny()
    for area in areas.values():
        area = _object(area, LOT_POLICY_AREA_KEYS)
        for key in LOT_POLICY_AREA_KEYS:
            if type(area[key]) is not list:
                _deny()
            checked = [_path(v, root, glob=key != "context_files") for v in area[key]]
            if len(checked) != len(set(checked)):
                _deny()
        lifted = set(area["unprotect"]) | set(area["unprotect_if_written"])
        if not lifted <= set(base) or lifted & set(CONTROL_PLANE_PROTECTED):
            _deny()
        if set(area["unprotect"]) & set(area["unprotect_if_written"]):
            _deny()


def validate_backlog_transfer_delegations(value: object) -> list[dict]:
    """Validate externally authorized identity bindings, not authority claims.

    A nonempty binding must be installed in governed project configuration
    only after independent GOBERNANZA_LF delegation evidence is established.
    Receipt authors cannot supply or override this configuration.
    """
    from datetime import datetime
    if type(value) is not list:
        _deny()
    seen, logins = set(), set()
    fields = frozenset({"authority", "github_user_id", "github_login",
                        "delegation_ref", "valid_from", "valid_until"})
    for item in value:
        item = _object(item, fields)
        login = item["github_login"]
        uid = item["github_user_id"]
        ref = item["delegation_ref"]
        if (item["authority"] != "GOBERNANZA_LF" or type(uid) is not int or uid <= 0
                or not isinstance(login, str)
                or not re.fullmatch(r"[A-Za-z0-9-]{1,39}(?:\[bot\])?", login)
                or not isinstance(ref, str)
                or not re.fullmatch(
                    r"https://github[.]com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/"
                    r"(?:blob/[0-9a-f]{40}/[A-Za-z0-9_./-]+|"
                    r"(?:issues|pull)/[1-9][0-9]*#issuecomment-[1-9][0-9]*)", ref)):
            _deny()
        times = []
        for key in ("valid_from", "valid_until"):
            stamp = item[key]
            if key == "valid_until" and stamp is None:
                times.append(None)
                continue
            if not isinstance(stamp, str) or not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", stamp):
                _deny()
            try:
                times.append(datetime.fromisoformat(stamp.replace("Z", "+00:00")))
            except ValueError:
                _deny()
        if times[1] is not None and times[1] <= times[0]:
            _deny()
        # Multiple entries for one account are ambiguous, not additive.
        if uid in seen or login.casefold() in logins:
            _deny()
        seen.add(uid)
        logins.add(login.casefold())
    return value


def validate(data: object, *, root: Path = ROOT, project: str | None = None) -> dict:
    """Validate the complete schema, including explicit write boundaries."""
    root = Path(root)
    # Optional, read-only T0 binding. It does not authorize any write path,
    # lifecycle action or database access. No real delegate is installed here.
    keys = REQUIRED_TOP
    if type(data) is dict:
        # Optional keys widen the exact key set only when present.
        keys = REQUIRED_TOP | (OPTIONAL_TOP & set(data))
    obj = _object(data, keys)
    if "backlog_transfer_delegations" in obj:
        validate_backlog_transfer_delegations(obj["backlog_transfer_delegations"])
    if obj["schema_version"] != SCHEMA_VERSION:
        _deny()
    name = obj["project_id"]
    if not isinstance(name, str) or not PROJECT_ID.fullmatch(name):
        _deny()
    if project is not None and name != project:
        _deny()
    storage = _object(obj["storage"], REQUIRED_STORAGE)
    for key in REQUIRED_STORAGE - {"task_template_pattern"}:
        _path(storage[key], root)
    pattern = storage["task_template_pattern"]
    if not isinstance(pattern, str):
        _deny()
    match = TEMPLATE.fullmatch(pattern)
    if match is None or match["root"] != storage["requests_root"]:
        _deny()
    _path(match["root"] + "/req-1/templates/example.task.json", root)
    components = obj["components"]
    if type(components) is not dict or not components:
        _deny()
    component_roots = []
    for name, item in components.items():
        if not isinstance(name, str) or not COMPONENT_NAME.fullmatch(name):
            _deny()
        component_roots.append(_component(item, root))
        # CHG-1118: only the sandbox's components may omit their commands.
        if obj["project_id"] != LEGACY_COMMANDS_PROJECT and "commands" not in item:
            _deny()
    if len(set(component_roots)) != len(component_roots):
        _deny()
    _areas(obj["areas"], root)
    _lot_policy(obj["lot_policy"], root)
    _paths(obj["protected_paths"], root, glob=True)
    write_roots = _paths(obj["write_roots"], root)
    # Every storage and component root must have explicit write authorization.
    for path in [storage[k] for k in REQUIRED_STORAGE - {"task_template_pattern"}] + component_roots:
        if not any(_within(path, allowed) for allowed in write_roots):
            _deny()
    # Area project roots are writable product roots; a coarse write prefix
    # ("apps/") must at least contain an authorized root.
    for area in obj["areas"].values():
        for prefix in area["project_roots"]:
            if not any(_within(prefix.rstrip("/"), allowed) for allowed in write_roots):
                _deny()
        for prefix in area["write_prefixes"]:
            bare = prefix.rstrip("/")
            if not any(_within(bare, allowed) or _within(allowed, bare)
                       for allowed in write_roots):
                _deny()
    if "stack_pins" in obj:
        _stack_pins(obj["stack_pins"], root)
    if "deploy" in obj:
        validate_deploy(obj["deploy"], root=root, write_roots=write_roots)
    return obj


def load(project: str, *, root: Path = ROOT) -> dict:
    """Load one explicitly named project; never fall back to sandbox defaults."""
    if not isinstance(project, str) or not PROJECT_ID.fullmatch(project):
        _deny()
    root = Path(root)
    path = root / CONFIG_DIR / (project + ".json")
    # Check config file and all existing ancestors for symlinks.
    _path(CONFIG_DIR + "/" + project + ".json", root)
    if not path.is_file():
        _deny()
    try:
        return validate(json.loads(path.read_text(encoding="utf-8")),
                        root=root, project=project)
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError) as exc:
        if isinstance(exc, ProjectConfigError):
            raise
        _deny()

# The repository whose pilot/config/ defines the active project (patchable in tests).
CONFIG_ROOT = ROOT

# T54 phase 2b: active project is explicit and validated; no sandbox default.
ACTIVE_PROJECT_PATH = "pilot/config/active_project.json"


# CHG-1218 (E1-b): the job that resolves a request may name its project in
# this variable; it is accepted only if it is the project of an enabled
# destination of pilot/config/destinations.json. Without the variable nothing
# new is read: partial trees that copy only active_project.json keep working.
ACTIVE_PROJECT_ENV = "LF_ACTIVE_PROJECT"


def _override_project(value: str, root: Path) -> str:
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lf_route_destinations", Path(__file__).resolve().parent / "destinations.py")
    destinations = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(destinations)
    try:
        allowed = destinations.enabled_projects(root=root)
    except destinations.DestinationError:
        _deny()
    if not PROJECT_ID.fullmatch(value) or value not in allowed:
        _deny()
    load(value, root=root)
    return value


def active_project(*, root: Path = ROOT) -> str:
    root = Path(root)
    import os
    if ACTIVE_PROJECT_ENV in os.environ:
        return _override_project(os.environ[ACTIVE_PROJECT_ENV], root)
    _path(ACTIVE_PROJECT_PATH, root)
    file = root / ACTIVE_PROJECT_PATH
    if not file.is_file():
        _deny()
    try:
        obj = json.loads(file.read_text(encoding="utf-8"))
        _object(obj, frozenset({"schema_version", "project_id"}))
        if obj["schema_version"] != "LF_ACTIVE_PROJECT_V1":
            _deny()
        name = obj["project_id"]
        if not isinstance(name, str) or not PROJECT_ID.fullmatch(name):
            _deny()
        load(name, root=root)
        return name
    except (OSError, UnicodeError, ValueError, TypeError) as exc:
        if isinstance(exc, ProjectConfigError):
            raise
        _deny()


def storage(*, root: Path = ROOT, project: str | None = None) -> dict[str, str]:
    """Read storage from the configuration repository `root`; no implicit project."""
    name = active_project(root=root) if project is None else project
    return load(name, root=root)["storage"]


def repo_storage(project: str | None = None) -> dict[str, str]:
    """Configuration always comes from the repository holding this code.

    A data root (e.g. --root "$RUNNER_TEMP" for Analysis F0/F5, or a test's
    tmp_path) only says where files live; it never supplies configuration.
    Reading config from the data root made every scratch-dir caller fail
    (T54 fase 2b). Tests that need another config patch CONFIG_ROOT.
    """
    return storage(root=CONFIG_ROOT, project=project)


def storage_path(kind: str, *parts: str, root: Path = ROOT,
                 project: str | None = None) -> Path:
    """Resolve a declared storage root under the data `root`."""
    cfg = repo_storage(project)
    if kind not in ("requests_root", "registrations_root", "chain_plans_root"):
        _deny()
    for part in parts:
        if not isinstance(part, str) or not PART.fullmatch(part) or part in (".", ".."):
            _deny()
    return Path(root) / cfg[kind] / Path(*parts)


def template_path_pattern(request: str, *, root: Path = ROOT,
                          project: str | None = None) -> re.Pattern[str]:
    """Match exactly one request and one task from validated template contract."""
    if not isinstance(request, str) or not re.fullmatch(r"req-[1-9][0-9]*", request):
        _deny()
    template = repo_storage(project)["task_template_pattern"]
    escaped = re.escape(template)
    escaped = escaped.replace(re.escape("{request}"), re.escape(request))
    escaped = escaped.replace(re.escape("{task}"), r"[a-z][a-z0-9_-]{0,31}")
    return re.compile(escaped + r"\Z")


def template_path_any_request(*, root: Path = ROOT,
                              project: str | None = None) -> re.Pattern[str]:
    """Strict Worker template regex for any valid issue request."""
    template = repo_storage(project)["task_template_pattern"]
    escaped = re.escape(template)
    escaped = escaped.replace(re.escape("{request}"), r"req-[1-9][0-9]*")
    escaped = escaped.replace(re.escape("{task}"), r"[a-z][a-z0-9_-]{0,31}")
    return re.compile(escaped + r"\Z")


def request_context_pattern(*, root: Path = ROOT,
                            project: str | None = None) -> re.Pattern[str]:
    """Strict request path prefix used by integration and reuse guards."""
    prefix = re.escape(repo_storage(project)["requests_root"])
    return re.compile(prefix + r"/(req-[1-9][0-9]*)/")


def reuse_assessment_pattern(*, root: Path = ROOT,
                             project: str | None = None) -> re.Pattern[str]:
    prefix = re.escape(repo_storage(project)["requests_root"])
    return re.compile(prefix + r"/[a-z][a-z0-9_-]{0,63}/reuse_assessment[.]json\Z")

def validate_deploy(value: object, *, root: Path = ROOT,
                    write_roots: list[str] | None = None) -> dict:
    """CHG-1101: the generic deploy section of a project profile.

    Units (name, folder, build, platform, port, health, variables by name only),
    migrations, environments and trigger. Every path stays inside the project's
    write roots; a missing Dockerfile or health is an explicit null, which the
    deployment package reports as PACKAGE_GAP.
    """
    obj = _object(value, DEPLOY_KEYS)
    if obj["schema_version"] != DEPLOY_VERSION:
        _deny()
    if not isinstance(obj["project_name"], str) or not DEPLOY_PROJECT_NAME.fullmatch(obj["project_name"]):
        _deny()
    units = obj["units"]
    if type(units) is not list or not units:
        _deny()
    names = []
    for unit in units:
        unit = _object(unit, DEPLOY_UNIT_KEYS)
        name = unit["name"]
        if not isinstance(name, str) or not DEPLOY_UNIT_NAME.fullmatch(name):
            _deny()
        names.append(name)
        base = _path(unit["path"], root)
        if write_roots is not None and not any(_within(base, w) for w in write_roots):
            _deny()
        build = _object(unit["build"], DEPLOY_BUILD_KEYS)
        if not _within(_path(build["context"], root), base):
            _deny()
        _optional_path(build["dockerfile"], root, base)
        if unit["platform"] not in DEPLOY_PLATFORMS:
            _deny()
        port = unit["port"]
        if port is not None and (type(port) is not int or not 1 <= port <= 65535):
            _deny()
        health = unit["health_path"]
        if health is not None and (not isinstance(health, str) or not DEPLOY_HEALTH.fullmatch(health)):
            _deny()
        env = unit["env"]
        if type(env) is not list:
            _deny()
        env_names = set()
        for item in env:
            # Variables by name only: never a value or a default.
            if type(item) is not dict or set(item) not in (DEPLOY_ENV_KEYS, DEPLOY_ENV_PUBLIC_KEYS):
                _deny()
            if (not isinstance(item["name"], str) or not DEPLOY_ENV_NAME.fullmatch(item["name"])
                    or item["type"] not in DEPLOY_ENV_TYPES or type(item["secret"]) is not bool
                    or item["name"] in env_names):
                _deny()
            env_names.add(item["name"])
            ref = item.get("secret_ref")
            if item["secret"] != ("secret_ref" in item):
                _deny()
            if ref is not None and (not isinstance(ref, str) or not DEPLOY_SECRET_REF.fullmatch(ref)):
                _deny()
    if len(set(names)) != len(names):
        _deny()
    migrations = obj["migrations"]
    if migrations is not None:
        migrations = _object(migrations, DEPLOY_MIGRATION_KEYS)
        if migrations["tool"] not in DEPLOY_MIGRATION_TOOLS or migrations["unit"] not in names:
            _deny()
        unit_path = next(u["path"] for u in units if u["name"] == migrations["unit"])
        _optional_path(migrations["path"], root, unit_path)
        if migrations["path"] is None:
            _deny()
    environments = obj["environments"]
    if (type(environments) is not list or not environments
            or len(set(environments)) != len(environments)
            or not all(isinstance(e, str) and DEPLOY_ENVIRONMENT.fullmatch(e) for e in environments)):
        _deny()
    if obj["trigger"] not in DEPLOY_TRIGGERS:
        _deny()
    return obj


def _stack_pins(value: object, root: Path) -> None:
    """CHG-1140: {area: pin file}; the pin itself is checked by stack_pin.load."""
    if type(value) is not dict or not value or not set(value) <= STACK_PIN_AREAS:
        _deny()
    for item in value.values():
        path = _path(item, root)
        if str(PurePosixPath(path).parent) != STACK_PINS_DIR or not path.endswith(".json"):
            _deny()


def stack_pins(project: str | None = None) -> dict[str, str] | None:
    """CHG-1140: the profile's stack_pins, or None (today's pinned LF stack)."""
    found = _repo_config(project).get("stack_pins")
    return None if found is None else dict(found)


def project_ref(project: str | None = None) -> str:
    """CHG-1144 (D6): the name the route's records give the project. The
    sandbox keeps the historical one (route_identity.PROJECT_REF, pinned in the
    selector and in every stored record); a product uses its own project id."""
    name = active_project(root=CONFIG_ROOT) if project is None else project
    if name != LEGACY_COMMANDS_PROJECT:
        load(name, root=CONFIG_ROOT)
        return name
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lf_route_identity", Path(__file__).resolve().parent / "route_identity.py")
    identity = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(identity)
    return identity.PROJECT_REF


def is_other_project(value: object) -> bool:
    """True when `value` names a project of the route that is not the active
    one, or, for a product, anything but its own name. The sandbox's stored
    records keep whatever historical name they carry."""
    if active_project(root=CONFIG_ROOT) != LEGACY_COMMANDS_PROJECT:
        return value != project_ref()
    return (isinstance(value, str) and value != LEGACY_COMMANDS_PROJECT
            and bool(PROJECT_ID.fullmatch(value))
            and (CONFIG_ROOT / CONFIG_DIR / (value + ".json")).is_file())


# T54 phase 3a accessors: configuration always from the code repository.
def _repo_config(project: str | None = None) -> dict:
    name = active_project(root=CONFIG_ROOT) if project is None else project
    return load(name, root=CONFIG_ROOT)


def components(project: str | None = None) -> dict[str, dict]:
    return _repo_config(project)["components"]


def deploy(project: str | None = None) -> dict | None:
    """CHG-1101: the profile's deploy section, or None (the project does not deploy)."""
    return _repo_config(project).get("deploy")


def component(name: str, project: str | None = None) -> dict:
    found = components(project).get(name)
    if found is None:
        _deny()
    return found


def legacy_commands(item: dict) -> dict:
    """CHG-1118: the commands the route writes today for a sandbox component
    without a block (Spring Boot for maven, Next.js for npm), as a block.
    Every argv equals today's literal in generate_chain.acceptance,
    register_task_context.format_command and playwright_gate (pinned by
    test_chg1118_component_commands)."""
    if item["kind"] == "maven":
        pom = item["build_file"]
        mvn = ["mvn", "-B", "-q", "-f", pom]
        migrations = item["migrations_root"]
        return {
            "schema_version": COMMANDS_VERSION,
            "maven_settings": None,
            "build": [*mvn, "package"],
            "infra_build": ["mvn", "-U", "-B", "-q", "-f", pom, "-DskipTests", "package"],
            "format_check": [*mvn, "spotless:check"],
            "service": {
                "run": [*mvn, "spring-boot:run",
                        "-Dspring-boot.run.arguments=--server.address=127.0.0.1",
                        "-Daether.remoteRepositoryFilter.prefixes=false"],
                "start": [*mvn, "spring-boot:start"],
                "stop": [*mvn, "spring-boot:stop"],
                "port": 8080,
                "readiness": {"kind": "tcp", "path": None, "timeout_seconds": 90},
                "contract_url": "http://127.0.0.1:8080/v3/api-docs",
            },
            "rollback_root": (str(PurePosixPath(migrations).parent / "rollback")
                              if migrations else None),
            "prepare_cache": [],
        }
    root = item["root"]
    return {
        "schema_version": COMMANDS_VERSION,
        "install": ["npm", "--prefix", root, "ci"],
        "service": {
            "run": ["npm", "--prefix", root, "run", "dev", "--", "--hostname", "127.0.0.1",
                    "--port", "3000"],
            "start": None,
            "stop": None,
            "port": 3000,
            "readiness": {"kind": "tcp", "path": None, "timeout_seconds": 90},
            "contract_url": None,
        },
        "prepare_cache": [],
    }


def component_commands(item: dict, project: str | None = None) -> dict:
    """CHG-1118: the commands block of a component of `project` (the active
    one by default): its own, or, only for the sandbox, today's commands.
    Returns a copy; callers cannot change the loaded profile."""
    name = active_project(root=CONFIG_ROOT) if project is None else project
    if type(item) is not dict or item.get("kind") not in COMPONENT_KINDS:
        _deny()
    if "commands" in item:
        return json.loads(json.dumps(item["commands"]))
    if name != LEGACY_COMMANDS_PROJECT:
        _deny()
    return legacy_commands(item)


def area_write_prefixes(area: str, project: str | None = None) -> tuple[str, ...]:
    if area not in AREAS:
        _deny()
    return tuple(_repo_config(project)["areas"][area]["write_prefixes"])


def area_project_roots(area: str, project: str | None = None) -> tuple[str, ...]:
    if area not in AREAS:
        _deny()
    return tuple(_repo_config(project)["areas"][area]["project_roots"])


def protected_paths(project: str | None = None) -> tuple[str, ...]:
    return tuple(_repo_config(project)["protected_paths"])


def all_test_roots(project: str | None = None) -> tuple[str, ...]:
    roots: list[str] = []
    for item in components(project).values():
        roots.extend(item["test_roots"])
    return tuple(roots)


def lot_policy(project: str | None = None) -> dict:
    return _repo_config(project)["lot_policy"]


def lot_file_limit(project: str | None = None) -> int:
    """CHG-1141: the files one lot of the project may write."""
    return lot_policy(project).get("max_lot_files", DEFAULT_LOT_FILES)


def area_components(area: str, project: str | None = None) -> list[tuple[str, dict]]:
    """Components that own any project root of the area, sorted by name."""
    roots = area_project_roots(area, project)
    found = []
    for name, item in sorted(components(project).items()):
        if any(_within(r.rstrip("/"), item["root"]) for r in roots):
            found.append((name, item))
    return found


def area_component(area: str, kind: str, project: str | None = None) -> dict:
    """The single component of `kind` serving `area`; anything else denies."""
    matches = [item for _, item in area_components(area, project) if item["kind"] == kind]
    if len(matches) != 1:
        _deny()
    return matches[0]


def product_top_dirs(project: str | None = None) -> tuple[str, ...]:
    """Top-level directories of every area write prefix, e.g. ("apps/", "db/")."""
    tops = []
    for area in sorted(AREAS):
        for prefix in area_write_prefixes(area, project):
            top = prefix.split("/", 1)[0] + "/"
            if top not in tops:
                tops.append(top)
    return tuple(tops)


class AreaTable(Mapping):
    """Read-only area -> roots table resolved on every access (never at import).

    Importing a consumer needs no configuration; an operation that reads a
    root resolves the *current* active project, fail-closed.
    """

    def __init__(self, resolve):
        self._resolve = resolve

    def __getitem__(self, area):
        if area not in AREAS:
            raise KeyError(area)
        return self._resolve(area)

    def __iter__(self):
        return iter(AREA_ORDER)

    def __len__(self):
        return len(AREA_ORDER)

    def __eq__(self, other):
        return isinstance(other, Mapping) and dict(self.items()) == dict(other.items())

    __hash__ = None


class ProductRoots(AbcSet):
    """Every area write prefix of the current project, resolved on access."""

    def _values(self):
        roots = []
        for area in AREA_ORDER:
            for prefix in area_write_prefixes(area):
                if prefix not in roots:
                    roots.append(prefix)
        return roots

    def __contains__(self, value):
        return value in self._values()

    def __iter__(self):
        return iter(self._values())

    def __len__(self):
        return len(self._values())


def generated_client_component(project: str | None = None) -> dict:
    """The FRONTEND npm component that owns the generated API client."""
    found = area_component("FRONTEND", "npm", project)
    if found["generated_client"] is None:
        _deny()
    return found


def affected_test_roots(kind: str | None = None, project: str | None = None) -> tuple[str, ...]:
    roots: list[str] = []
    for item in components(project).values():
        if kind is None or item["kind"] == kind:
            roots.extend(item["affected_test_roots"])
    return tuple(roots)


def free_project_roots(area: str, project: str | None = None) -> tuple[str, ...]:
    """Area project roots that are not inside any configured component."""
    owned = [item["root"] for item in components(project).values()]
    return tuple(prefix for prefix in area_project_roots(area, project)
                 if not any(_within(prefix.rstrip("/"), base) for base in owned))
