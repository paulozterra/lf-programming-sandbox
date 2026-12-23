#!/usr/bin/env python3
"""CHG-1202: the two orders the Worker compares must agree.

The original Worker (``vendor/programming-agent``, ``verify_source_repository``)
lists the repository twice and requires both lists to be identical, in order:

* the tracked files (``git ls-files``) sorted as text, character by character;
* the files found by walking the folders (``sorted(root.rglob("*"))``), which
  sorts each path by its parts (folder by folder).

The two orders differ when a folder ``X/`` sits next to a file or folder whose
name is ``X`` followed by a character that sorts before ``/`` (space, ``!``,
``"``, ``#``, ``$``, ``%``, ``&``, ``'``, ``(``, ``)``, ``*``, ``+``, ``,``,
``-`` or ``.``): ``referencias.json`` next to ``referencias/``, or
``saly-inicio.tsx`` (and also ``saly-x.tsx``) next to ``saly-inicio/``
(``saly/``). Same files, another order: the Worker refuses the task with
``TRACKED_SOURCE_UNIVERSE_MISMATCH missing=[] extra=[]``, and once such a pair
is on main it refuses every task after it.

This module predicts that refusal from a list of paths, with the Worker's own
two sorts (the test checks it against the vendor's code). It is used:

* by the registration (CP3.4 and its simulation in publish_exam and T40),
  on main's tracked files plus what the registration writes;
* by the uncharged precheck and by the native run before the attempt is
  charged, on the source plus the proposal's paths;
* by the CI of every PR, on the PR's tracked files.

Reads only ``git ls-files``; no API call.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

CODE = "ORDEN_RUTAS_INCOMPATIBLE"
BEFORE_SLASH = " !\"#$%&'()*+,-."


class PathOrderConflict(ValueError):
    """str(exc) is ``ORDEN_RUTAS_INCOMPATIBLE:<path>:<folder>/`` plus the advice."""

    def __init__(self, pair: tuple[str, str]):
        self.pair = pair
        super().__init__(message(pair))


def _text_order(paths) -> list[str]:
    # verify_source_repository: tuple(sorted(<git ls-files>)) (str order).
    return sorted(paths)


def _walk_order(paths) -> list[str]:
    # _source_paths: sorted(root.rglob("*")), Path order = parts order.
    return sorted(paths, key=lambda p: tuple(p.split("/")))


def conflict(paths) -> tuple[str, str] | None:
    """None when both orders agree; else (sibling, folder/) of the first
    disagreement: the name that sorts differently and the folder it collides
    with, both as repository paths."""
    paths = sorted(set(paths))
    text, walk = _text_order(paths), _walk_order(paths)
    if text == walk:
        return None
    index = next(i for i, (a, b) in enumerate(zip(text, walk)) if a != b)
    a, b = text[index].split("/"), walk[index].split("/")
    k = next(i for i, (x, y) in enumerate(zip(a, b)) if x != y)
    # In walk order the folder's content comes first: b[k] is the folder.
    prefix = "/".join(a[:k])
    join = (lambda name: f"{prefix}/{name}" if prefix else name)
    sibling = join(a[k]) + ("/" if len(a) > k + 1 else "")
    return sibling, join(b[k]) + "/"


def message(pair: tuple[str, str]) -> str:
    sibling, folder = pair
    return (f"{CODE}:{sibling.rstrip('/')}:{folder} '{sibling}' y la carpeta '{folder}' se ordenan "
            "distinto en git y en el recorrido de carpetas del Worker, que entonces rechaza esta "
            "tarea y todas las siguientes (TRACKED_SOURCE_UNIVERSE_MISMATCH). Cambia el nombre de "
            "uno de los dos: junto a una carpeta X/ no puede haber otro nombre que empiece con X "
            "seguido de un carácter que ordena antes que '/' (espacio ! \" # $ % & ' ( ) * + , - .). "
            "Por ejemplo, usa '_' en vez de '-' o '.', o pon el archivo dentro de la carpeta.")


def check(paths) -> None:
    pair = conflict(paths)
    if pair is not None:
        raise PathOrderConflict(pair)


def tracked(root: Path) -> list[str]:
    done = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached"],
                          capture_output=True, check=True)
    return [p.decode("utf-8") for p in done.stdout.split(b"\0") if p]


def check_tree(root: Path, add=(), remove=()) -> None:
    """The tree ``root`` tracks, with ``add`` written and ``remove`` deleted."""
    gone = set(remove)
    check({p for p in tracked(root) if p not in gone} | (set(add) - gone))


def patch_paths(patch: str) -> tuple[set[str], set[str]]:
    """(written, deleted) paths of a git unified diff, from its headers."""
    written, deleted, current = set(), set(), None
    for line in patch.splitlines():
        if line.startswith("diff --git a/"):
            parts = line[len("diff --git a/"):].split(" b/", 1)
            current = parts[1] if len(parts) == 2 else None
            if current is not None:
                written.add(current)
        elif line.startswith("deleted file mode") and current is not None:
            written.discard(current)
            deleted.add(current)
    return written, deleted


def main(argv: list[str]) -> int:
    root = Path(argv[1] if len(argv) > 1 else ".").resolve()
    try:
        check_tree(root)
    except PathOrderConflict as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("PATH_ORDER_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
