"""CHG-0960: BACKEND characterization lots (the BACKEND twin of CHG-0709's
FRONTEND browser suite).

Before a BACKEND lot rewrites existing Java sources whose reused behavior no
visible test protects (generate_chain._existing_behavior_tests finds no paired
<Class>Test/Tests/IT nor a test naming a reused endpoint route), T7 plans a
characterization lot first. It writes exactly one NEW JUnit file under the
component's affected test root, pins the CURRENT behavior of the reused
endpoints and changes no code. The test names every reused route, so once it
is integrated _existing_behavior_tests finds it for any later request.

Every location comes from the project configuration (T54): the maven
component's source root, its affected test root and the source root's last
segment ("java"). No route, package or request is written here.
"""
from __future__ import annotations

import re
import sys as _project_sys
from pathlib import Path as _project_Path, PurePosixPath

_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config import project_config as _project  # noqa: E402

LOT_ID = re.compile(r"SOL-K[0-9a-f]{12}")
_JAVA_SEGMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class CharacterizationPathError(ValueError):
    pass


def class_name(lot_id: str) -> str:
    """SOL-K<hex12> -> SolK<hex12>CharacterizationTest (a surefire *Test)."""
    if not isinstance(lot_id, str) or not LOT_ID.fullmatch(lot_id):
        raise CharacterizationPathError("CARACTERIZACION_ALCANCE_INVALIDO")
    return "SolK" + lot_id[len("SOL-K"):] + "CharacterizationTest"


def _component():
    return _project.area_component("BACKEND", "maven")


def test_root() -> str:
    """<affected test root>/<last segment of the source root>, both read from
    the BACKEND maven component of the project configuration."""
    component = _component()
    sources = [r.rstrip("/") for r in component["source_roots"]]
    affected = [r.rstrip("/") for r in component["affected_test_roots"]]
    if len(sources) != 1 or len(affected) != 1:
        raise CharacterizationPathError("CARACTERIZACION_SIN_RAIZ_DE_PRUEBAS")
    return affected[0] + "/" + PurePosixPath(sources[0]).name


def package_dir(characterized_files: list[str]) -> str:
    """Java package directory shared by the characterized sources (the test
    lives beside them so it can reach package-private members)."""
    component = _component()
    sources = [r.rstrip("/") + "/" for r in component["source_roots"]]
    dirs = set()
    for path in characterized_files:
        if not isinstance(path, str) or not path.endswith(".java"):
            raise CharacterizationPathError("CARACTERIZACION_ALCANCE_INVALIDO")
        root = next((s for s in sources if path.startswith(s)), None)
        if root is None:
            raise CharacterizationPathError("CARACTERIZACION_ALCANCE_INVALIDO")
        rel = PurePosixPath(path[len(root):]).parent
        if (str(rel) in ("", ".") or rel.is_absolute()
                or not all(_JAVA_SEGMENT.fullmatch(p) for p in rel.parts)):
            raise CharacterizationPathError("CARACTERIZACION_ALCANCE_INVALIDO")
        dirs.add(rel.as_posix())
    if len(dirs) != 1:
        # One test file, one package: sources spread over packages are not
        # characterized by a single lot (typed block, never a guess).
        raise CharacterizationPathError("CARACTERIZACION_PAQUETES_MULTIPLES")
    return next(iter(dirs))


def test_path(lot_id: str, characterized_files: list[str]) -> str:
    return (test_root() + "/" + package_dir(characterized_files) + "/"
            + class_name(lot_id) + ".java")


def java_package(characterized_files: list[str]) -> str:
    return package_dir(characterized_files).replace("/", ".")
