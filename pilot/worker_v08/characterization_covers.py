#!/usr/bin/env python3
"""Characterization suite coverage: the new case file must name every
requirement it was asked to pin, and only those, with valid cases.
CHG-0960: --test-file checks a BACKEND characterization JUnit class instead.

Browser behavior is verified separately by playwright_gate.py --suite
--mutation-check; this command checks the declared coverage only.
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import argparse
import json
import re
import sys
from pathlib import Path

REQUIREMENT = re.compile(r"[A-Z][A-Z0-9_.-]{0,127}\Z")


class CoverageBlocked(ValueError):
    pass


def check(root: Path, suite_file: str, required: list[str], no_visual: bool = False) -> int:
    """CHG-1075 (owner decision 20/12/2026): with ``no_visual`` (the screen has
    a visual spec, generate_chain passes --sin-visual) no case may pin a style
    (css) or a box: the screen's visual suite owns those values, and a
    characterization that pins them blocks the lot that implements the spec.
    Behavior is pinned with selector, text, title, count and viewport."""
    from pilot.worker_v08.playwright_gate import (BrowserBlocked, PRECONDITION_KEY, check_case,
                                                  check_precondition)
    rel = Path(suite_file)
    if rel.is_absolute() or ".." in rel.parts or rel.suffix != ".json":
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO")
    path = root / rel
    if path.is_symlink() or not path.is_file():
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_AUSENTE")
    if not required or any(not REQUIREMENT.fullmatch(r) for r in required):
        raise CoverageBlocked("CARACTERIZACION_REQUISITOS_INVALIDOS")
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO") from exc
    # CHG-1079: a characterization of a screen that needs a session may carry
    # the suite's precondition (what the gate writes before the page loads).
    if (not isinstance(data, dict) or not {"covers", "cases"} <= set(data)
            or not set(data) <= {"covers", "cases", PRECONDITION_KEY}):
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO")
    if PRECONDITION_KEY in data:
        try:
            check_precondition(data[PRECONDITION_KEY])
        except BrowserBlocked as exc:
            raise CoverageBlocked(str(exc)) from exc
    covers, cases = data["covers"], data["cases"]
    if (not isinstance(covers, list) or len(set(covers)) != len(covers)
            or set(covers) != set(required)):
        missing = sorted(set(required) - set(covers if isinstance(covers, list) else []))
        raise CoverageBlocked("CARACTERIZACION_COBERTURA_INCOMPLETA:" + ",".join(missing))
    if not isinstance(cases, list) or len(cases) < len(required):
        # At least one concrete case per pinned requirement.
        raise CoverageBlocked("CARACTERIZACION_CASOS_INSUFICIENTES")
    try:
        for case in cases:
            check_case(case)
    except BrowserBlocked as exc:
        raise CoverageBlocked(str(exc)) from exc
    if no_visual:
        pinned = [case["id"] for case in cases if "css" in case or "box" in case]
        if pinned:
            raise CoverageBlocked("CARACTERIZACION_VISUAL_FIJADA:" + ",".join(pinned[:10]))
    return len(cases)


_DISPLAY = re.compile(r'@DisplayName\(\s*"((?:[^"\\]|\\.)*)"\s*\)')
_TEST = re.compile(r"@Test(?![A-Za-z0-9_])")
_REQ_TOKEN = re.compile(r"\bREQ-[A-Z0-9_.-]*[A-Z0-9]")


def check_java(root: Path, test_file: str, required: list[str], endpoints: list[str]) -> int:
    """CHG-0960: coverage of a BACKEND characterization test (one JUnit 5
    class). Whether it passes against the current code is decided by the
    lot's mvn package; this check pins what it must name: every requirement it
    was asked to pin (and only those) in @DisplayName, at least one @Test per
    requirement, every reused route literally, no @Disabled. There is no
    mutation check for Java (the FRONTEND suite has one through playwright)."""
    rel = Path(test_file)
    if (rel.is_absolute() or ".." in rel.parts or rel.suffix != ".java"
            or not rel.stem.endswith("CharacterizationTest")):
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO")
    path = root / rel
    if path.is_symlink() or not path.is_file():
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_AUSENTE")
    if not required or any(not REQUIREMENT.fullmatch(r) for r in required):
        raise CoverageBlocked("CARACTERIZACION_REQUISITOS_INVALIDOS")
    if (not endpoints or len(set(endpoints)) != len(endpoints)
            or any(not re.fullmatch(r"[A-Z]+ /[^\s,]*", e) for e in endpoints)):
        raise CoverageBlocked("CARACTERIZACION_ENDPOINTS_INVALIDOS")
    try:
        text = path.read_text("utf-8")
    except (OSError, UnicodeError) as exc:
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO") from exc
    if not re.search(r"\bclass\s+" + re.escape(rel.stem) + r"\b", text):
        raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO")
    if re.search(r"@Disabled(?![A-Za-z0-9_])", text):
        raise CoverageBlocked("CARACTERIZACION_CASO_DESACTIVADO")
    names = _DISPLAY.findall(text)
    named = {r for r in required
             if any(re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(r) + r"(?![A-Za-z0-9_.-])", n)
                    for n in names)}
    extra = sorted({t for n in names for t in _REQ_TOKEN.findall(n)} - set(required))
    if named != set(required) or extra:
        missing = sorted(set(required) - named)
        raise CoverageBlocked("CARACTERIZACION_COBERTURA_INCOMPLETA:" + ",".join(missing or extra))
    count = len(_TEST.findall(text))
    if count < len(required):
        raise CoverageBlocked("CARACTERIZACION_CASOS_INSUFICIENTES")
    routes = sorted({e.split(" ", 1)[1] for e in endpoints})
    absent = [r for r in routes if '"' + r not in text]
    if absent:
        raise CoverageBlocked("CARACTERIZACION_RUTA_AUSENTE:" + ",".join(absent))
    return count


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--suite-file")
    target.add_argument("--test-file")
    parser.add_argument("--requires", required=True)
    parser.add_argument("--endpoints")
    parser.add_argument("--sin-visual", action="store_true",
                        help="CHG-1075: the screen has a visual spec; no case may pin css or box")
    args = parser.parse_args()
    try:
        if args.test_file is not None:
            if args.sin_visual:
                raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO")
            count = check_java(args.root, args.test_file,
                               [r for r in args.requires.split(",") if r],
                               [e for e in (args.endpoints or "").split(",") if e])
        elif args.endpoints is not None:
            raise CoverageBlocked("CARACTERIZACION_ARCHIVO_INVALIDO")
        else:
            count = check(args.root, args.suite_file,
                          [r for r in args.requires.split(",") if r], no_visual=args.sin_visual)
    except CoverageBlocked as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("CARACTERIZACION_COBERTURA_OK:" + str(count))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
