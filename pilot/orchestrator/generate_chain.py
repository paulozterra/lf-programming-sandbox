#!/usr/bin/env python3
"""T1 deterministic chain-plan and task-template generation, no registration."""
from __future__ import annotations
# Resolve the trusted repository package when executed as a script.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config.project_config import storage_path
from pilot.config import project_config as _project

import hashlib
import json
import re
from pathlib import Path

from chain_contract import validate_plan
from worker_template_contract import validate_template_worker
from native_write_scope import validate_write_paths
from affected_tests import is_project_test, project_test_files, project_test_globs

def canonical(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False)+"\n").encode("utf-8")

def save(path, value):
    content=canonical(value)
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_symlink():
        raise ValueError("T1_OUTPUT_SYMLINK")
    if path.exists():
        if path.read_bytes()!=content:
            raise ValueError("T1_OUTPUT_DRIFT:"+str(path))
    else:
        with path.open("xb") as f:
            f.write(content)

# CHG-1203 (owner, 22/12/2026): the patch budget of a lot. A FRONTEND lot that
# runs the screen's visual suite builds a whole screen (req-1571: a reference
# of ~80 KB) and cannot be split further: 120 000 bytes. Every other lot keeps
# 60 000. The vendor Worker admits up to 1 000 000. One rule for the planner,
# T26's regeneration, the simulated registration of publish_exam/T40 and the
# programmer's uncharged precheck.
MAX_PATCH_BYTES = 60000
MAX_PATCH_BYTES_VISUAL = 120000
VISUAL_SUITE_COMMAND = "frontend-visual-suite"   # pilot.ux.visual_lot.COMMAND


def patch_limit(visual_suite) -> int:
    """The lot's max_patch_bytes: VISUAL when it runs the visual suite."""
    return MAX_PATCH_BYTES_VISUAL if visual_suite is not None else MAX_PATCH_BYTES


def spec_patch_limit(spec: dict) -> int:
    """The same rule read from a task_spec: its acceptance runs the visual
    suite exactly when the generator gave the lot one (FRONTEND only)."""
    commands = spec.get("acceptance_commands") if isinstance(spec, dict) else None
    visual = any(isinstance(c, dict) and c.get("name") == VISUAL_SUITE_COMMAND
                 for c in commands or [])
    return MAX_PATCH_BYTES_VISUAL if visual else MAX_PATCH_BYTES


def enforce_generated_scope(area: str, paths: list[str]) -> None:
    """No generator may issue a path that CP3.5 rejects for its area."""
    try:
        validate_write_paths(paths, area=area)
    except ValueError as exc:
        raise ValueError("SCOPE_GENERACION_INTEGRACION_DIVERGE:" + str(area)) from exc


def lot_protection(area, paths):
    """T54 phase 3b: protected patterns of a generated lot, from project config.

    protected_base minus the area's unprotect entries (and unprotect_if_written
    entries the lot actually writes), plus the area's own protections.
    """
    policy=_project.lot_policy()
    rules=policy["areas"][area]
    protected=list(policy["protected_base"])
    for entry in rules["unprotect_if_written"]:
        if entry in paths:
            protected.remove(entry)
    for entry in rules["unprotect"]:
        protected.remove(entry)
    protected += rules["protect"]
    # Defense in depth: control-plane protection is unconditional.
    for entry in _project.CONTROL_PLANE_PROTECTED:
        if entry not in protected:
            protected.append(entry)
    return protected


# CHG-0795: the prefix of every DATA "V2" psql visible. The guard aborts the
# whole transaction (-1, ON_ERROR_STOP) before anything is dropped unless the
# session is the job's disposable database (pilot or lf_ci, role pilot) over
# TCP. A Unix-socket session has inet_server_addr() NULL and is refused. The
# 127.0.0.1 host itself is fixed on the client side: the argv carries no
# connection option and worker_db_env derives PGHOST=127.0.0.1 only from the
# validated DB_URL (the Worker's postgres service is a container, so the
# server-side address is the container's, not 127.0.0.1).
DATA_VISIBLE_GUARD = (
    "DO $lf_guard$ BEGIN "
    "IF current_database() NOT IN ('pilot','lf_ci') OR current_user <> 'pilot' "
    "OR inet_server_addr() IS NULL THEN "
    "RAISE EXCEPTION 'LF_DATA_VISIBLE_DATABASE_UNTRUSTED'; "
    "END IF; END $lf_guard$")
DATA_VISIBLE_PREFIX = ("-c", DATA_VISIBLE_GUARD,
                       "-c", "DROP SCHEMA IF EXISTS public CASCADE",
                       "-c", "CREATE SCHEMA public")
DATA_VERSION = re.compile(r"V([1-9][0-9]*)__[a-z][a-z0-9_]*[.]sql\Z")


def _data_roots(project=None):
    """CHG-1119: (migrations root, rollback root) of the project's DATA maven
    component. The rollback root is the profile's commands.rollback_root (the
    sandbox, without a block: <parent of migrations_root>/rollback, as the
    registration's own check in register_task_context requires)."""
    component=_project.area_component("DATA","maven",project)
    root=component["migrations_root"]
    if not root:
        raise ValueError("ATOM_MIGRATIONS_ROOT_NOT_CONFIGURED")
    rollback=_project.component_commands(component,project)["rollback_root"]
    return root.rstrip("/")+"/", (rollback.rstrip("/")+"/U" if rollback else None)


def data_chain_paths(paths, chain, migration=None, project=None):
    """CHG-0795: (migration, rollback, prior migrations) of a DATA "V2" lot.
    The prior migrations are the lot's data_prior_migrations: paths in the
    configured migrations root, strictly ascending versions, all older than
    the lot's own migration. CHG-0873: a lot that only rewrites an integrated
    rollback U<n> passes its integrated migration V<n> (data_lot_migration,
    read-only); the lot then writes that U and no migration."""
    root,rollback=_data_roots(project)
    written=[p for p in paths if p.startswith(root) and DATA_VERSION.fullmatch(p[len(root):])]
    undo=[p for p in paths if rollback is not None and p.startswith(rollback)]
    if migration is not None:
        if (written or len(undo)!=1 or not isinstance(migration,str)
                or not migration.startswith(root)
                or not DATA_VERSION.fullmatch(migration[len(root):])
                or Path(migration).name[1:]!=Path(undo[0]).name[1:]):
            raise ValueError("T3_DATA_MIGRATIONS_MISSING")
        written=[migration]
    migration=written
    if len(migration)!=1 or len(undo)!=1 or not isinstance(chain,list):
        raise ValueError("T3_DATA_MIGRATIONS_MISSING")
    versions=[]
    for p in chain:
        match=(DATA_VERSION.fullmatch(p[len(root):])
               if isinstance(p,str) and p.startswith(root) else None)
        if match is None:
            raise ValueError("T3_DATA_CHAIN_INVALID")
        versions.append(int(match.group(1)))
    own=int(DATA_VERSION.fullmatch(migration[0][len(root):]).group(1))
    if versions!=sorted(set(versions)) or (versions and versions[-1]>=own):
        raise ValueError("T3_DATA_CHAIN_INVALID")
    return migration[0],undo[0],list(chain)


def lot_data_chain(lot):
    """CHG-0795: the prior migrations of a lot planned with data_visible "V2"
    (or "V3", CHG-0871, which adds the real Flyway restart)."""
    chain=lot.get("data_prior_migrations")
    if lot.get("data_visible") not in ("V2","V3") or not isinstance(chain,list):
        raise ValueError("T3_DATA_CHAIN_INVALID")
    return chain


def lot_data_flyway(lot):
    """CHG-0871: lots planned with data_visible "V3" also get the Flyway
    history lint and data-flyway-restart-visible; "V2" lots regenerate their
    three commands byte for byte."""
    return lot.get("data_visible")=="V3"


def lot_data_migration(lot):
    """CHG-0873: the integrated migration of a lot that only rewrites its
    rollback (planned by plan_lots as data_lot_migration); None otherwise."""
    return lot.get("data_lot_migration")


SERVICE_TOOL="pilot/orchestrator/component_service.py"


def _area_component_named(area, kind, project=None):
    """(name, component) of the single `kind` component serving `area`."""
    component=_project.area_component(area,kind,project)
    return next(n for n,c in _project.area_components(area,project) if c==component),component


def service_start_argv(name, service, lease):
    """CHG-1119: the visible command that starts a foreground service and
    returns once it is ready (component_service.py)."""
    ready=service["readiness"]
    argv=["python3",SERVICE_TOOL,"start","--name",name,"--port",str(service["port"]),
          "--ready",ready["kind"]]
    if ready["path"] is not None:
        argv += ["--path",ready["path"]]
    return [*argv,"--ready-timeout",str(ready["timeout_seconds"]),"--lease",str(lease),
            "--",*service["run"]]


def service_stop_argv(name, service):
    return ["python3",SERVICE_TOOL,"stop","--name",name,"--port",str(service["port"])]


def acceptance(area, paths, *, run=None, module=None, has_contract=False, skeleton_path=None, infra_dependencies=None,
               data_chain=None, data_flyway=False, data_migration=None, visual_suite=None,
               visual_elements=None, visual_part_elements=None, project=None, visible_groups=1):
    # CHG-1119: every build, install and service command comes from the
    # project profile's component commands (project_config.component_commands;
    # the sandbox, without a block, gets today's, byte for byte).
    def item(name, argv, timeout=600):
        if argv and Path(argv[0]).name in ("python", "python2", "python3", "python3.12"):
            argv = ["lf-python", *argv[1:]]
        if argv and (Path(argv[0]).name.startswith("python")
                     and argv[0] != "lf-python"):
            raise ValueError("TEMPLATE_PYTHON_NO_FIJADO:" + area)
        return {"name":name,"argv":argv,"timeout_seconds":timeout,"max_output_bytes":32000}
    if area=="CONTRATO":
        if not run or not module or len(paths)!=1 or not skeleton_path:
            raise ValueError("T2_CONTRACT_ACCEPTANCE_SOURCE_MISSING")
        return [item("contract-source-coverage",
            ["python3","pilot/orchestrator/contract_validate.py",
             "--contract",paths[0],"--skeleton",
             skeleton_path,
             "--module",module])]
    if area=="BACKEND":
        # T54 phase 3b: build file from the project's maven component.
        name,component=_area_component_named("BACKEND","maven",project)
        commands=_project.component_commands(component,project)
        result=[item("backend-package",commands["build"])]
        if has_contract:
            service=commands["service"]
            if service["contract_url"] is None:
                raise ValueError("T2_CONTRACT_URL_NOT_CONFIGURED")
            contract=item("backend-contract-operations",
                          ["python3","pilot/orchestrator/contract_validate.py",
                           "--compare-live",service["contract_url"]])
            if service["start"] is not None:
                # spring-boot:start returns once the application is up.
                start=item("backend-start-openapi",service["start"])
                stop=item("backend-stop-openapi",service["stop"])
            else:
                # A foreground service (Quarkus: java -jar): component_service
                # keeps it alive for the next command and always stops it.
                stop=item("backend-stop-openapi",service_stop_argv(name,service))
                lease=contract["timeout_seconds"]+stop["timeout_seconds"]+60
                start=item("backend-start-openapi",service_start_argv(name,service,lease),
                           service["readiness"]["timeout_seconds"]+60)
            result += [start,contract,stop]
        return result
    if area=="FRONTEND":
        web=_project.area_component("FRONTEND","npm",project)
        client=web["generated_client"]
        result=[item("frontend-install",_project.component_commands(web,project)["install"]),
                item("frontend-lint",["python3","standards/tools/stack_checks.py","run","--set","nextjs","--check-id","next-lint"]),
                item("frontend-types",["python3","standards/tools/stack_checks.py","run","--set","nextjs","--check-id","next-typecheck"]),
                item("frontend-build",["python3","standards/tools/stack_checks.py","run","--set","nextjs","--check-id","next-build"]),
                item("frontend-prettier",["python3","standards/tools/stack_checks.py","run","--set","nextjs","--check-id","next-prettier"]),
                # One pinned trusted browser command. Encrypted oracles run the
                # exact same gate with examiner-selected routes/assertions.
                item("frontend-browser-visible",["python3","pilot/worker_v08/playwright_gate.py",
                                                 "--path","/","--selector","body"],240)]
        # Declarative browser cases kept in the component's visible test root
        # protect existing behavior; an empty suite passes without cases.
        suites=[r for r in web["test_roots"] if r.rstrip("/").endswith("visible-tests")]
        if len(suites)==1:
            # CHG-1246: one command per group of the suite; one group: as before.
            for n in range(1,visible_groups+1):
                result.append(item("frontend-visible-suite"+(f"-{n}" if n>1 else ""),
                    ["python3","pilot/worker_v08/playwright_gate.py","--suite",suites[0].rstrip("/"),
                     "--mutation-check",*(["--group",f"{n}/{visible_groups}"] if visible_groups>1 else [])],420))
        if visual_suite is not None:
            # CHG-1006: the screen's visual suite (ENFORCED stage only).
            from pilot.ux import visual_lot
            result.append(item(visual_lot.COMMAND,visual_lot.command(
                visual_suite,visual_elements,visual_part_elements),420))
        if has_contract:
            if client is None:
                raise ValueError("T2_GENERATED_CLIENT_NOT_CONFIGURED")
            result += [
                item("frontend-generate-api",["npm","--prefix",web["root"],"run",client["script"]]),
                item("frontend-typed-client-diff",["python3","pilot/orchestrator/contract_validate.py",
                                                "--check-client","."]),
                item("frontend-no-manual-fetch",["python3","pilot/orchestrator/contract_validate.py",
                                                "--check-frontend","."]),
            ]
        return result
    if area=="INFRA":
        if not isinstance(infra_dependencies, list):
            raise ValueError("T3_INFRA_DEPENDENCIES_MISSING")
        argv=["python3","pilot/orchestrator/infra_validate.py",
              "--check-infra","--root","."]
        for dependency in infra_dependencies:
            argv += ["--dependency-id",dependency["id"]]
        infra=_project.area_components("INFRA",project)
        if any(cfg_file in paths for _,c in infra if c["kind"]=="maven"
               for cfg_file in c["config_files"]):
            argv += ["--database"]
        result=[item("infra-allowlist-and-env",argv)]
        for _,c in infra:
            if c["kind"]=="maven" and c["build_file"] in paths:
                result.append(item("infra-build",_project.component_commands(c,project)["infra_build"]))
        for _,c in infra:
            if c["kind"]=="npm" and c["build_file"] in paths:
                result.append(item("infra-npm-ci",_project.component_commands(c,project)["install"]))
                if c["generated_client"] is not None:
                    result.append(item("infra-generated-client",
                        ["npm","--prefix",c["root"],"run",c["generated_client"]["script"]]))
        return result
    if area=="DATA" and data_chain is not None:
        # CHG-0795 (lots planned with data_visible "V2" only): every psql
        # visible is self-contained. One transaction (-1): the guard, a reset
        # of the disposable database's public schema (the Worker resets the
        # database once per attempt, not per command), the integrated
        # migrations fixed at planning in version order, then the lot's. The
        # rollback visible also reverts and reapplies the lot's migration
        # (STD-DB-08). The recreation gate runs inside check_data (--objects).
        migration,undo,chain=data_chain_paths(paths,data_chain,data_migration,project)
        prefix=["psql","-X","-v","ON_ERROR_STOP=1","-1",*DATA_VISIBLE_PREFIX]
        files=[x for p in [*chain,migration] for x in ("-f",p)]
        rollback=[*prefix,*files,"-f",undo,"-f",migration]
        if len(rollback)>64:
            raise ValueError("T3_DATA_CHAIN_TOO_LONG")
        # CHG-0873: a lot that only rewrites an integrated rollback names its
        # integrated migration to the lint (nothing changes for other lots).
        lot_migration=["--lot-migration",data_migration] if data_migration is not None else []
        if not data_flyway:
            return [item("data-classpath-migrations",["python3","pilot/orchestrator/infra_validate.py",
                                                      "--objects",*lot_migration,"--check-data",*paths]),
                    item("data-migration-visible",[*prefix,*files],180),
                    item("data-rollback-visible",rollback,180)]
        # CHG-1119/1149: data_flyway_restart starts the sandbox's Spring
        # service, or runs the Flyway goal a component with its own commands
        # declares; without one there is no restart to check.
        data=_project.area_component("DATA","maven",project)
        if "commands" in data:
            from data_flyway_restart import migrate_goal
            if migrate_goal(data) is None:
                raise ValueError("T3_DATA_FLYWAY_RESTART_NOT_CONFIGURED")
        # CHG-0871 ("V3" lots, STD-DB-08): the lint also requires the lot's
        # U<n> to remove its own version from Flyway's history, and a fourth
        # visible starts the real service with Flyway, applies U<n> and starts
        # it again: Flyway must apply V<n> again.
        return [item("data-classpath-migrations",["python3","pilot/orchestrator/infra_validate.py",
                                                  "--objects","--flyway-history",*lot_migration,
                                                  "--check-data",*paths]),
                item("data-migration-visible",[*prefix,*files],180),
                item("data-rollback-visible",rollback,180),
                item("data-flyway-restart-visible",["python3","pilot/orchestrator/data_flyway_restart.py",
                                                     "--undo",undo],900)]
    if area=="DATA":
        return [item("data-classpath-migrations",["python3","pilot/orchestrator/infra_validate.py",
                                                  "--check-data",*paths]),
                item("data-migration-visible",["psql","-X","-v","ON_ERROR_STOP=1","-f",paths[0]],180)]
    raise ValueError("T1_AREA_INVALID")

def _existing_behavior_tests(root, source_path, endpoints):
    """Discover exact existing Java/controller tests and reused endpoint tests."""
    source = Path(source_path)
    if (source.suffix != ".java" or not source.name
            or not isinstance(endpoints, list) or not endpoints
            or not all(isinstance(ep, str) and " " in ep for ep in endpoints)):
        raise ValueError("REUTILIZACION_INDETERMINADA")
    routes = {ep.split(" ", 1)[1] for ep in endpoints}
    matched = []
    for name in _project.area_component("BACKEND", "maven")["test_roots"]:
        directory = Path(root) / name
        if directory.is_symlink():
            raise ValueError("REUTILIZACION_INDETERMINADA")
        if not directory.is_dir():
            continue
        for file in sorted(directory.rglob("*")):
            if file.is_symlink():
                raise ValueError("REUTILIZACION_INDETERMINADA")
            if not file.is_file() or file.suffix not in (".java", ".py", ".ts", ".tsx"):
                continue
            paired = file.stem in (source.stem + "Test", source.stem + "Tests",
                                  source.stem + "IT")
            try:
                route_match = any(route in file.read_text(encoding="utf-8")
                                  for route in routes)
            except (UnicodeError, OSError) as exc:
                raise ValueError("REUTILIZACION_INDETERMINADA") from exc
            if paired or route_match:
                matched.append(file.relative_to(root).as_posix())
    if not matched:
        raise ValueError("REUTILIZACION_INDETERMINADA")
    return sorted(set(matched))


def _visible_suite_root():
    roots=[r.rstrip("/") for r in _project.area_component("FRONTEND","npm")["test_roots"]
           if r.rstrip("/").endswith("visible-tests")]
    return roots[0] if len(roots)==1 else None


def suite_group_count(root):
    """CHG-1246: the groups a FRONTEND lot runs the visible suite in: the single
    command of before while one more file of the largest size (MAX_CASES) fits
    in it, and every group from then on. A group without cases ends at once, and
    a fixed count keeps the templates (and the exam requests that carry their
    fingerprint) as they are while the suite grows. A suite the gate refuses
    gets every group too, and the first one says why."""
    from pilot.worker_v08 import playwright_gate as gate
    suite=_visible_suite_root()
    if suite is None:
        return 1
    try:
        cases=len(gate.load_suite(Path(root),suite))
    except gate.BrowserBlocked:
        return gate.MAX_SUITE_GROUPS
    return 1 if cases+gate.MAX_CASES<=gate.MAX_SUITE_CASES else gate.MAX_SUITE_GROUPS


def _item(name, argv, timeout=600):
    return {"name":name,"argv":argv,"timeout_seconds":timeout,"max_output_bytes":32000}


# CHG-1075 (owner decision 20/12/2026): on a screen with a visual spec the
# visual values (styles and boxes) belong to the spec's suite; a FRONTEND
# characterization pins behavior only, or it blocks the lot that implements
# the spec. Appended only then: every other template stays byte for byte.
CHARACTERIZATION_NO_VISUAL = (". La pantalla tiene especificación visual ({suite}): sus valores visuales los mide"
                              " esa suite; los casos de esta caracterización no usan css ni box (estilos ni"
                              " cajas), solo selector, text, title, count y viewport; characterization-covers"
                              " lo comprueba (--sin-visual)")


def _characterization_objective(lot, requirement_by_id, visual_suite=None):
    rules = "; ".join(
        r + (": " + requirement_by_id[r]["outcome"]
             if isinstance(requirement_by_id.get(r, {}).get("outcome"), str) else "")
        for r in lot["characterized_requirement_ids"])
    if lot.get("area") == "BACKEND":
        # CHG-0960: the BACKEND twin pins the current behavior as one JUnit 5
        # class; the FRONTEND text below stays byte for byte.
        import backend_characterization as bc
        return ("Caracterizar el comportamiento EXISTENTE (no cambiar código) de "
                + ", ".join(lot["characterized_files"])
                + " creando solo " + lot["write_paths"][0]
                + ": una clase JUnit 5 " + bc.class_name(lot["id"]) + " del paquete "
                + bc.java_package(lot["characterized_files"])
                + " que ejercite contra el código actual (como las pruebas existentes del componente,"
                " p. ej. MockMvc o el contexto Spring de prueba) los endpoints reutilizados "
                + ", ".join(lot["characterized_endpoints"])
                + ", con aserciones concretas de estado y cuerpo, y que pase sin cambiar ningún archivo de"
                " producción; cada ruta reutilizada debe aparecer literal en el archivo; un método @Test por"
                " requisito con el id del requisito en su @DisplayName, exactamente: "
                + ", ".join(lot["characterized_requirement_ids"]) + ". Reglas a conservar: " + rules)
    return ("Caracterizar el comportamiento EXISTENTE (no cambiar código) de "
            + ", ".join(lot["characterized_files"])
            + " creando solo " + lot["write_paths"][0]
            + ": casos JSON declarativos para playwright_gate.py (claves id, path, selector, text, title,"
            " count, css, box, viewport; cada caso con al menos una aserción concreta; los de css/box deben"
            " fallar si ese valor cambia) que pasen contra la app actual; campo covers con exactamente: "
            + ", ".join(lot["characterized_requirement_ids"]) + ". Reglas a conservar: " + rules
            + (CHARACTERIZATION_NO_VISUAL.format(suite=visual_suite) if visual_suite else ""))


def _characterization_scope_ok(lot, paths, suite_root):
    """The single file a characterization lot may write: the FRONTEND suite
    under the visible-tests root (as before) or, CHG-0960, the BACKEND JUnit
    file whose path derives from the lot id and its characterized sources."""
    if len(paths) != 1:
        return False
    if lot.get("area") == "BACKEND":
        import backend_characterization as bc
        endpoints = lot.get("characterized_endpoints")
        if (not _str_list(endpoints) or not all(" " in e for e in endpoints)
                or not _str_list(lot.get("characterized_files"))):
            return False
        try:
            return paths == [bc.test_path(lot.get("id"), lot["characterized_files"])]
        except bc.CharacterizationPathError:
            return False
    return bool(suite_root) and paths[0].startswith(suite_root + "/")


def _backend_characterization_examples(root, target):
    """Up to three existing tests of the component: those of the target's own
    package first, then the rest in path order (never the target itself)."""
    import backend_characterization as bc
    base = Path(root) / bc.test_root()
    if not base.is_dir() or base.is_symlink():
        raise ValueError("CARACTERIZACION_ALCANCE_INVALIDO")
    package = Path(root) / Path(target).parent
    existing = sorted(f for f in base.rglob("*.java") if f.is_file() and not f.is_symlink())
    ordered = ([f for f in existing if f.parent == package]
               + [f for f in existing if f.parent != package])
    return [f.relative_to(root).as_posix() for f in ordered][:3]


def _unprotect_affected(root, protected, affected):
    """Make exactly the lot's affected tests writable; keep every other test protected."""
    result = [p for p in protected if p not in affected]
    test_globs = project_test_globs()
    if any(g in result for g in test_globs):
        result = [p for p in result if p not in test_globs]
        result.extend(f.relative_to(root).as_posix() for f in project_test_files(Path(root))
                      if f.relative_to(root).as_posix() not in affected)
    return result


def _skeleton_from(contract_generate, module, requirement_ids, package, atoms,
                   reuse_rows, scope_by_requirement):
    """T2 skeleton of one contract module: the source-only generator plus the
    T7 reuse context (reused/extended endpoints of the same source scopes).
    reuse_rows=None means no T7 reuse report (legacy chain)."""
    skeleton=contract_generate.generate(module,package,atoms)
    if reuse_rows is not None:
        source_scopes={scope_by_requirement[r] for r in requirement_ids
                       if r in scope_by_requirement}
        reused=sorted({endpoint for row in reuse_rows
                       if scope_by_requirement.get(row.get("requirement_id")) in source_scopes
                       for endpoint in row.get("reused_endpoints",[])})
        if reused:
            skeleton["reused_endpoints"]=reused
            extended=sorted({endpoint for row in reuse_rows
                             if row.get("decision")=="EXTEND"
                             and scope_by_requirement.get(row.get("requirement_id")) in source_scopes
                             for endpoint in row.get("reused_endpoints",[])})
            if extended:
                skeleton["extended_endpoints"]=extended
    return skeleton


def contract_skeleton(root, run, module, requirement_ids):
    """CHG-0709 (M2): the exact skeleton generate() would write for a CONTRATO
    lot of this run, computed from the same run inputs. Planning uses it to
    decide whether the contract already integrated in the base satisfies it."""
    import sys
    directory=Path(__file__).parent
    if str(directory) not in sys.path:
        sys.path.insert(0,str(directory))
    import contract_generate
    folder=storage_path("requests_root", root=Path(root))/run
    report_path=folder/"reuse_assessment.json"
    reuse_rows=None
    scope_by_requirement={}
    package=json.loads((folder/"analysis.json").read_text(encoding="utf-8"))
    if report_path.exists():
        if report_path.is_symlink():
            raise ValueError("REUTILIZACION_INDETERMINADA")
        assessment=json.loads(report_path.read_text(encoding="utf-8"))
        if assessment.get("schema_version")!="T7_REUSE_ASSESSMENT_V1":
            raise ValueError("REUTILIZACION_INDETERMINADA")
        reuse_rows=assessment.get("obligations",[])
        if not isinstance(reuse_rows,list):
            raise ValueError("REUTILIZACION_INDETERMINADA")
        scope_by_requirement={r["requirement_id"]:r["scope_id"]
                              for r in package["requirements"]}
    atoms=json.loads((folder/"atomized_inputs.json").read_text(encoding="utf-8"))["atoms"]
    return _skeleton_from(contract_generate,module,requirement_ids,package,atoms,
                          reuse_rows,scope_by_requirement)


CONTRACT_REUSE_KEYS={"path","sha256","validated_with"}
# CHG-1321: the lot names its module's contract in a request that builds only
# one area (no skeleton to validate it against: plan_lots._own_contract_links).
OWN_CONTRACT="own_module_contract"
CHARACTERIZATION_REF_KEYS={"suite_path","suite_sha256","characterized_files",
                           "characterized_requirement_ids","coverage"}
_HEX64=re.compile(r"[0-9a-f]{64}")
_REQ=re.compile(r"[A-Z][A-Z0-9_.-]{0,127}")
_COVERAGE=re.compile(r"CARACTERIZACION_COBERTURA_OK:[1-9][0-9]{0,5}")


def _str_list(value, pattern=None):
    """Non-empty list of unique, non-empty strings (optionally matching)."""
    return (isinstance(value,list) and bool(value)
            and all(isinstance(v,str) and v for v in value)
            and len(set(value))==len(value)
            and (pattern is None or all(pattern.fullmatch(v) for v in value)))


def _repo_path(value):
    import baseline_artifact
    return isinstance(value,str) and baseline_artifact._safe(value)


def _reused_contracts(root, lots, contract_by_path):
    """CHG-0709 (M2): bind each contract reused from the base (no CONTRATO lot
    in this plan) to its module, re-checking its versioned bytes. Every field
    is type-checked before use (R5): a malformed reference blocks typed, never
    with TypeError."""
    import baseline_artifact
    reused={}
    for lot in lots["lots"]:
        if "contract_reuse" not in lot:
            continue
        reuse=lot["contract_reuse"]
        ref=lot.get("contract_context_ref")
        module=lot.get("contract_module")
        if (not isinstance(reuse,dict) or set(reuse)!=CONTRACT_REUSE_KEYS
                or not _repo_path(ref) or not ref.endswith(".openapi.yaml")
                or not isinstance(reuse["path"],str) or reuse["path"]!=ref
                or not isinstance(reuse["sha256"],str) or not _HEX64.fullmatch(reuse["sha256"])
                or reuse["validated_with"] not in ("contract_validate",OWN_CONTRACT)
                or lot.get("area") not in ("BACKEND","FRONTEND")
                or not isinstance(module,str) or not module
                or ref in contract_by_path or reused.get(ref,module)!=module):
            raise ValueError("T2_CONTRACT_EXISTENTE_INVALIDO:REFERENCIA")
        state,data=baseline_artifact.versioned(root,ref)
        if state!=baseline_artifact.OK or baseline_artifact.sha256(data)!=reuse["sha256"]:
            raise ValueError("T2_CONTRACT_EXISTENTE_DERIVA")
        reused[ref]=module
    return reused


def _existing_characterization(root, lot, suite_root):
    """CHG-0709 (M1): the characterization suite reused from the base for this
    dependent lot, re-checking its versioned bytes. None if the lot has none.
    Every field is type-checked before use (R5)."""
    if "characterization_ref" not in lot:
        return None
    ref=lot["characterization_ref"]
    import baseline_artifact
    if (not isinstance(ref,dict) or set(ref)!=CHARACTERIZATION_REF_KEYS
            or not isinstance(suite_root,str) or not suite_root
            or not _repo_path(ref["suite_path"])
            or not ref["suite_path"].startswith(suite_root+"/")
            or not ref["suite_path"].endswith(".json")
            or lot.get("area")!="FRONTEND" or "characterized_by" in lot
            or lot.get("lot_kind")
            or not _str_list(ref["characterized_files"])
            or not all(_repo_path(p) for p in ref["characterized_files"])
            or not _str_list(ref["characterized_requirement_ids"],_REQ)
            or not isinstance(ref["suite_sha256"],str) or not _HEX64.fullmatch(ref["suite_sha256"])
            or not isinstance(ref["coverage"],str) or not _COVERAGE.fullmatch(ref["coverage"])):
        raise ValueError("CARACTERIZACION_SUITE_EXISTENTE_INVALIDA:REFERENCIA")
    state,data=baseline_artifact.versioned(root,ref["suite_path"])
    if state!=baseline_artifact.OK or baseline_artifact.sha256(data)!=ref["suite_sha256"]:
        raise ValueError("CARACTERIZACION_SUITE_EXISTENTE_DERIVA")
    return ref


def generate(root, run, lots, *, persist=True, allow_source_drift=frozenset(),
             completed=None):
    """Build the chain plan and task templates.

    persist=False returns {"plan": plan, "templates": {path: template}} without
    writing, so CP3.6 can regenerate a pending lot with the current generator.
    allow_source_drift lists files that already-integrated lots of the same
    request legitimately changed; their analysis-time reuse hashes are not
    re-checked when regenerating later lots. completed carries the verified
    CP3.6 merge receipts for preserving already-integrated characterization
    templates during read-only regeneration, never during initial planning.
    """
    allow_source_drift=frozenset(allow_source_drift)
    completed = {} if completed is None else completed
    if completed and persist:
        raise ValueError("T1_COMPLETED_REGENERATION_ONLY")
    folder=storage_path("requests_root", root=Path(root))/run
    report_path=folder/"reuse_assessment.json"
    reuse_rows=[]
    modify_scope={}
    package_for_reuse=None
    scope_by_requirement={}
    requirement_by_id={}
    if report_path.exists():
        if report_path.is_symlink():
            raise ValueError("REUTILIZACION_INDETERMINADA")
        assessment=json.loads(report_path.read_text(encoding="utf-8"))
        if assessment.get("schema_version")!="T7_REUSE_ASSESSMENT_V1":
            raise ValueError("REUTILIZACION_INDETERMINADA")
        reuse_rows=assessment.get("obligations",[])
        if not isinstance(reuse_rows,list):
            raise ValueError("REUTILIZACION_INDETERMINADA")
        package_for_reuse=json.loads((folder/"analysis.json").read_text(encoding="utf-8"))
        scope_by_requirement={r["requirement_id"]:r["scope_id"]
                              for r in package_for_reuse["requirements"]}
        requirement_by_id={r["requirement_id"]:r
                           for r in package_for_reuse["requirements"]}
        # A modification may write the target's own existing files (A9
        # MODIFY_SCOPE, SHA-pinned); behavior reused there is retained and
        # protected by its existing tests, as for an explicit EXTEND.
        modify_scope={}
        if package_for_reuse.get("classification",{}).get("implementation_state")=="EXISTING":
            for front in package_for_reuse.get("non_atomized_fronts",[]):
                ref=front.get("candidate_ref") if isinstance(front,dict) else None
                if front.get("obligation_mode")=="MODIFY_SCOPE" and isinstance(ref,str) \
                        and ref.startswith("repo://") and "@" in ref:
                    path,_,digest=ref[len("repo://"):].rpartition("@")
                    modify_scope[path]=digest
    contract_lots=[lot for lot in lots["lots"] if lot["area"]=="CONTRATO"]
    contract_by_path={lot["write_paths"][0]:lot["contract_module"]
                      for lot in contract_lots}
    # CHG-0709 (M2): a contract already integrated in the base and satisfied
    # by the skeleton has no CONTRATO lot; its dependents keep referencing it.
    contract_by_path.update(_reused_contracts(root, lots, dict(contract_by_path)))
    policy=json.loads((Path(__file__).parent/"atomize_rules_v1.json").read_text())
    skeleton_template=policy.get("contract_lot", {}).get("skeleton_path")
    if report_path.exists() and contract_lots:
        # T7's generated bot PR may write only under its own run directory.
        # Keep generated skeletons beside the task templates, not under
        # contracts/, and let T2's existing validator consume that location.
        skeleton_template=f"pilot/runs/{run}/templates/{{module}}.skeleton.json"
    if contract_lots:
        import sys
        directory=Path(__file__).parent
        if str(directory) not in sys.path:
            sys.path.insert(0,str(directory))
        import contract_generate
        if not isinstance(skeleton_template,str) or "{module}" not in skeleton_template:
            raise ValueError("T2_SKELETON_PATH_POLICY_INVALID")
        package=json.loads((folder/"analysis.json").read_text(encoding="utf-8"))
        atoms=json.loads((folder/"atomized_inputs.json").read_text(encoding="utf-8"))["atoms"]
        for lot in contract_lots:
            module=lot["contract_module"]
            skeleton=_skeleton_from(contract_generate,module,lot["requirement_ids"],package,atoms,
                                    reuse_rows if report_path.exists() else None,
                                    scope_by_requirement)
            path=Path(root)/skeleton_template.format(module=module)
            if persist:
                save(path,skeleton)
    # T7 only: a typed, evidence-backed reuse report is optional for legacy
    # chains. No report means no claim of reuse, never an implicit BUILD_NEW.
    rows=[]
    output={}
    # CHG-1006: None in SHADOW and for requests created before the UX stage's
    # cutoff, so their templates stay byte for byte as they were.
    visual=None
    if any(lot["area"]=="FRONTEND" and lot.get("lot_kind")!="CHARACTERIZATION" for lot in lots["lots"]):
        from pilot.ux import visual_lot
        visual=visual_lot.binding(Path(root),run)
    # CHG-1078: reference views (P3.4) the request's technical profile changed;
    # empty for requests created before the cut, so their templates stay as
    # they were.
    refresh=[]
    if package_for_reuse is not None and any(lot["area"]=="FRONTEND" and lot.get("lot_kind")!="CHARACTERIZATION"
                                             for lot in lots["lots"]):
        from pilot.orchestrator import provisional_refresh
        try:
            refresh=provisional_refresh.for_request(Path(root),run,package_for_reuse,
                                                    assessment.get("technical_profile"))
        except provisional_refresh.RefreshBlocked as exc:
            raise ValueError(str(exc)) from exc
    suite_groups=(suite_group_count(root) if any(lot["area"]=="FRONTEND" for lot in lots["lots"]) else 1)
    for pos,lot in enumerate(lots["lots"],1):
        task=f"{run.replace('-','')[:16]}{lot['area'].lower()}{pos}"
        if len(task)>32 or not task[0].isalpha():
            raise ValueError("T1_TASK_INVALID")
        tpath=f"pilot/runs/{run}/templates/{task}.task.json"
        rows.append({"lot_id":lot["id"],"task_name":task,"template_path":tpath,
                     "holdout_metadata_path":f"pilot/runs/{run}/claude_meta/{task}.json"})
        paths=sorted(lot["write_paths"])
        enforce_generated_scope(lot["area"], paths)
        # CHG-0709 (M1): characterization suite reused from the base.
        existing_char=(_existing_characterization(root, lot, _visible_suite_root())
                       if "characterization_ref" in lot else None)
        if lot.get("lot_kind") == "CHARACTERIZATION" and lot["id"] in completed:
            # A completed suite is historical evidence, not a new writable file.
            # Keep its original binding/template; do not run CREATE admission
            # on it or accidentally protect the suite against itself.
            suite_root = _visible_suite_root()
            proof = completed[lot["id"]]
            if (not _characterization_scope_ok(lot, paths, suite_root)
                    or proof.get("lot_id") != lot["id"]
                    or proof.get("expected_files") != paths
                    or paths[0] not in allow_source_drift):
                raise ValueError("CARACTERIZACION_ALCANCE_INVALIDO")
            suite = Path(root) / paths[0]
            historical = Path(root) / tpath
            if (not suite.is_file() or suite.is_symlink()
                    or not historical.is_file() or historical.is_symlink()):
                raise ValueError("CARACTERIZACION_ALCANCE_INVALIDO")
            template = json.loads(historical.read_text(encoding="utf-8"))
            spec = template.get("task_spec", {}) if isinstance(template, dict) else {}
            if (not isinstance(spec, dict)
                    or spec.get("task_id") != "LF-WORKER-NATIVE-" + task.upper()
                    or spec.get("write_path_patterns") != paths):
                raise ValueError("CARACTERIZACION_ALCANCE_INVALIDO")
            output[tpath] = template
            continue
        protected=lot_protection(lot["area"], paths)
        dependency_contract=lot.get("contract_context_ref")
        if dependency_contract and dependency_contract not in contract_by_path:
            raise ValueError("T2_CONTRACT_CONTEXT_UNBOUND")
        module=lot.get("contract_module") or contract_by_path.get(dependency_contract)
        if dependency_contract:
            protected.append("contracts/**")
        elif lot["area"]=="CONTRATO":
            protected.append("contracts/*.skeleton.json")
        if lot["area"]=="INFRA":
            from pilot.orchestrator.infra_lot import policy_ref
            context_paths=([policy_ref()]
                           + list(_project.lot_policy()["areas"]["INFRA"]["context_files"]))
        else:
            context_paths=(
                [skeleton_template.format(module=module)]
                if lot["area"]=="CONTRATO" else [dependency_contract]
                if dependency_contract else [])
        if lot.get("infra_context_ref"):
            context_paths.append(lot["infra_context_ref"])
        retained_behavior=[]
        if report_path.exists():
            import hashlib as _hashlib
            active_scopes={scope_by_requirement[r] for r in lot["requirement_ids"]
                           if r in scope_by_requirement}
            selected=[r for r in reuse_rows
                      if scope_by_requirement.get(r.get("requirement_id")) in active_scopes]
            # An existing REUSE_AS_IS source is writable only if another
            # obligation in THIS lot explicitly extends that exact file.
            extended = {}
            for row in selected:
                if (row.get("decision") == "EXTEND"
                        and row.get("requirement_id") in lot["requirement_ids"]):
                    for path in row.get("write_paths", []):
                        if path in paths:
                            extended.setdefault(path, []).append(row)
            for obligation in selected:
                for reference in obligation.get("reuse_context", []):
                    src, sha = reference.get("path"), reference.get("sha256")
                    if (not isinstance(src, str) or not isinstance(sha, str)
                            or not (Path(root)/src).is_file()
                            or (src not in allow_source_drift and
                                _hashlib.sha256((Path(root)/src).read_bytes()).hexdigest()!=sha)):
                        raise ValueError("REUTILIZACION_INDETERMINADA")
                    if src in paths:
                        matching = [row for row in extended.get(src, [])
                                    if row.get("path") == src
                                    and (row.get("sha256") == sha
                                         or src in allow_source_drift)]
                        in_scope = (obligation.get("decision") == "REUSE_AS_IS"
                                    and modify_scope.get(src) == sha)
                        # CHG-1112: a reused rule whose file this lot rewrites
                        # is examined again in this lot (reexamined_requirement_ids,
                        # only for a receipt with the policy); the lot may write
                        # that file, its retained behavior stays protected below.
                        reexamined = (obligation.get("decision") == "REUSE_AS_IS"
                                      and obligation.get("requirement_id")
                                          in lot.get("reexamined_requirement_ids", []))
                        if obligation.get("decision") != "REUSE_AS_IS" or not (
                                matching or in_scope or reexamined):
                            raise ValueError("REUTILIZACION_INDETERMINADA")
                        endpoints = obligation.get("reused_endpoints", [])
                        char = next((x for x in lots["lots"]
                                     if x["id"] == lot.get("characterized_by")
                                     and x.get("lot_kind") == "CHARACTERIZATION"
                                     and src in x.get("characterized_files", [])
                                     and obligation["requirement_id"]
                                         in x.get("characterized_requirement_ids", [])), None)
                        if (char is None and existing_char is not None
                                and src in existing_char["characterized_files"]
                                and obligation["requirement_id"]
                                    in existing_char["characterized_requirement_ids"]):
                            char = {"write_paths": [existing_char["suite_path"]]}
                        # Non-Java retained behavior is protected by the
                        # characterization suite this lot depends on (or, CHG-0709,
                        # the one already integrated in the base).
                        # CHG-0873: in a DATA lot (an integrated rollback a
                        # finding reopens) the retained schema behavior is
                        # protected by the lot's own DATA visibles (STD-DB-08:
                        # migration, rollback and reapply, Flyway restart),
                        # not by application tests.
                        tests = (list(char["write_paths"]) if char is not None
                                 else [] if lot["area"] == "DATA"
                                 else _existing_behavior_tests(root, src, endpoints))
                        protected.extend(tests)
                        retained_behavior.append({
                            "path":src,"endpoints":sorted(set(endpoints)),
                            "protected_tests":tests,
                            "reuse_requirement_id":obligation["requirement_id"],
                            "existing_outcome":requirement_by_id.get(
                                obligation["requirement_id"],{}).get("outcome"),
                            "extend_requirement_ids":sorted(
                                row["requirement_id"] for row in matching)})
                        continue
                    if src not in context_paths:
                        context_paths.append(src)
                    protected.append(src)
            context_paths.append("pilot/runs/"+run+"/reuse_assessment.json")
        # Every generated task needs an existing public source anchor: the
        # real Worker rejects empty context_path_patterns.
        # T26.3: only as a last resort. analysis.json is large; adding it to a
        # task that already has real context can exceed max_context_bytes.
        visual_suite=(visual["path"] if visual is not None and lot["area"]=="FRONTEND"
                      and lot.get("lot_kind")!="CHARACTERIZATION" else None)
        # CHG-1061: the suite file is no longer listed in the context: every
        # case travels, compact, in the lot's especificacion_visual.json
        # (business_context.visual_material). The file stays in the workspace
        # and frontend-visual-suite runs it as before.
        if not context_paths:
            context_paths.append("pilot/runs/" + run + "/analysis.json")
        context_paths=sorted(set(context_paths))
        # T26: project tests planned into this lot ("pruebas afectadas") are
        # writable; every other project test stays protected.
        affected_tests={p for p in paths if is_project_test(p)}
        if affected_tests:
            protected=_unprotect_affected(root, protected, affected_tests)
        characterization = lot.get("lot_kind") == "CHARACTERIZATION"
        if characterization and lot["area"] == "BACKEND":
            # CHG-0960: one new JUnit file, already writable as a project test
            # (affected_tests above: every existing test stays protected one by
            # one). Context: the characterized sources and a few existing tests
            # of the component as the house style to follow.
            if (not _characterization_scope_ok(lot, paths, None)
                    or (Path(root)/paths[0]).exists()):
                raise ValueError("CARACTERIZACION_ALCANCE_INVALIDO")
            context_paths = sorted(set(lot["characterized_files"]
                                       + _backend_characterization_examples(root, paths[0])))
        elif characterization:
            suite_root = _visible_suite_root()
            if (not suite_root or len(paths) != 1
                    or not paths[0].startswith(suite_root + "/") or (Path(root)/paths[0]).exists()):
                raise ValueError("CARACTERIZACION_ALCANCE_INVALIDO")
            # Only its own new file is writable; every existing case stays protected.
            protected = [p for p in protected if p != suite_root + "/**"]
            protected += sorted(f.relative_to(root).as_posix()
                                for f in (Path(root)/suite_root).glob("*.json"))
            context_paths = sorted(set(lot["characterized_files"]
                                       + ["pilot/worker_v08/playwright_gate.py"]
                                       + [f.relative_to(root).as_posix()
                                          for f in sorted((Path(root)/suite_root).glob("*.json"))][:3]))
        protected=sorted(set(protected))
        behavior_note = ("; conservar el comportamiento existente: "
                         + "; ".join(
                             (", ".join(row["endpoints"]) + " en " if row["endpoints"] else "")
                             + row["path"]
                             + ("; debe seguir funcionando: " + row["existing_outcome"]
                                if isinstance(row["existing_outcome"],str) and row["existing_outcome"]
                                else "")
                             + ("; no modificar sus tests protegidos: "
                                + ", ".join(t for t in row["protected_tests"]
                                            if t not in affected_tests)
                                if [t for t in row["protected_tests"] if t not in affected_tests]
                                else "")
                             for row in retained_behavior)) if retained_behavior else ""
        if visual_suite is not None and "split_of" in lot:
            # CHG-1047: a part of a lot split by component.
            behavior_note += ("; parte " + str(lot["split_part"]) + " de " + str(lot["split_parts"])
                              + " del lote " + lot["split_of"] + " (reparto por componente, CHG-1047): "
                              "componentes " + ", ".join(lot["visual_components"])
                              + "; criterios visuales medibles de esos componentes: " + visual_suite
                              + " (sus casos, en .lf/worker-context/<tarea>/especificacion_visual.json"
                              + ("; también corren, sin romperse, los de las partes anteriores)"
                                 if lot["split_part"] > 1 and "visual_gate_elements" in lot else
                                 "; corre la prueba visual completa de la pantalla)"
                                 if "visual_gate_elements" not in lot else ")"))
        elif visual_suite is not None:
            behavior_note += ("; criterios visuales medibles de la pantalla: " + visual_suite
                              + " (todos sus casos, con tamaño de pantalla y tema, en "
                              ".lf/worker-context/<tarea>/especificacion_visual.json)")
        lot_refresh=([row for row in refresh if row["path"] in paths]
                     if lot["area"]=="FRONTEND" and lot.get("lot_kind")!="CHARACTERIZATION" else [])
        if lot_refresh:
            behavior_note += provisional_refresh.note(lot_refresh)
        if affected_tests:
            behavior_note += ("; pruebas afectadas (editables): "
                              + ", ".join(sorted(affected_tests))
                              + "; adaptar solo sus precondiciones al nuevo comportamiento,"
                              " sin eliminar ni debilitar sus aserciones existentes")
        template={"task_spec":{
            "schema_version":1,"task_id":"LF-WORKER-NATIVE-"+task.upper(),
            "base_head_sha":"<FILL_AT_REGISTRATION>",
            "source_snapshot_sha256":"<FILL_AT_REGISTRATION>",
            "max_attempts":1,"allow_deletions":False,"max_changed_files":len(paths),
            "max_context_bytes":200000,"max_patch_bytes":patch_limit(visual_suite),
            "objective":(_characterization_objective(lot, requirement_by_id,
                                                     visual["path"] if visual is not None
                                                     and lot["area"] == "FRONTEND" else None)
                         if characterization else
                         "Aplicar exclusivamente dependencias y configuración de la allowlist T3"
                         if lot["area"]=="INFRA" else
                         "Implementar "+lot["area"]+" en "+run+"; requisitos "+", ".join(
                            lot["requirement_ids"])+"; seguir package A9 sin inferencias"+behavior_note
                         # CHG-1112: reused rules whose files this lot rewrites;
                         # its exam examines them again (absent: text unchanged).
                         +("; reglas reutilizadas que este lote reescribe y su examen vuelve a examinar"
                           " (deben seguir cumpliéndose; su texto en reglas_reexaminadas.json): "
                           + ", ".join(lot["reexamined_requirement_ids"])
                           if lot.get("reexamined_requirement_ids") else "")),
            "write_path_patterns":paths,
            "context_path_patterns":context_paths,
            "protected_path_patterns":protected,
            "acceptance_commands":(acceptance(lot["area"],paths,run=run,visible_groups=suite_groups) + [
                _item("characterization-covers",["lf-python","pilot/worker_v08/characterization_covers.py",
                      "--suite-file",paths[0],"--requires",",".join(lot["characterized_requirement_ids"])]
                      + (["--sin-visual"] if visual is not None else []),120)]
                if characterization and lot["area"] != "BACKEND" else
                # CHG-0960: mvn package runs the new test against the current
                # code; the covers check pins its ids and reused routes.
                acceptance(lot["area"],paths,run=run) + [
                _item("characterization-covers",["lf-python","pilot/worker_v08/characterization_covers.py",
                      "--test-file",paths[0],"--requires",",".join(lot["characterized_requirement_ids"]),
                      "--endpoints",",".join(lot["characterized_endpoints"])],120)]
                if characterization else
                acceptance(lot["area"],paths,run=run,module=module,
                                             has_contract=bool(dependency_contract),
                                             visible_groups=suite_groups,
                                             **({"visual_suite":visual_suite} if visual_suite else {}),
                                             # CHG-1047: a part runs its components' cases.
                                             **({"visual_elements":lot.get("visual_gate_elements"),
                                                 "visual_part_elements":lot["visual_elements"]}
                                                if visual_suite and "split_of" in lot else {}),
                                             skeleton_path=(skeleton_template.format(module=module)
                                                            if module and skeleton_template else None),
                                             infra_dependencies=lot.get("infra_missing_dependencies"),
                                             # CHG-0795: only lots planned with the
                                             # schema index; older lots regenerate
                                             # their two original commands byte for byte.
                                             **({"data_chain":lot_data_chain(lot),
                                                 "data_flyway":lot_data_flyway(lot),
                                                 **({"data_migration":lot_data_migration(lot)}
                                                    if "data_lot_migration" in lot else {})}
                                                if lot["area"]=="DATA" and "data_visible" in lot
                                                else {}))),
        }}
        if lot_refresh:
            # CHG-1078: one visible check per rewritten reference view.
            template["task_spec"]["acceptance_commands"] += provisional_refresh.acceptance(lot_refresh)
        validate_template_worker(template, lot["area"], pending_shas=True)
        output[tpath]=template
    plan={"schema_version":"CP36_CHAIN_PLAN_V1","request_id":run,
          "production_authority":False,
          "lots_sha256":hashlib.sha256(canonical(lots)).hexdigest(),
          "bindings":rows}
    validate_plan(plan,lots,run)
    if not persist:
        return {"plan": plan, "templates": output}
    for path,data in sorted(output.items()):
        save(Path(root)/path,data)
    save(storage_path("chain_plans_root", root=Path(root))/(run+".json"),plan)
    return plan
