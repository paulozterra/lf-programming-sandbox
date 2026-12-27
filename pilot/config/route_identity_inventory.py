"""CHG-1204 (E0, PR 1): every use of the route's identity, file by file.

    python3 pilot/config/route_identity_inventory.py            # print the scan
    python3 pilot/config/route_identity_inventory.py --check    # compare with the JSON
    python3 pilot/config/route_identity_inventory.py --write    # rewrite the JSON

The scan reads the tracked code files (git ls-files) and counts, per file and
kind, each literal the route repeats by hand: its repository, owner and name,
the pulls ``head=`` filters, the Train's merge subject, GITHUB_REPOSITORY
guards, its bots, required checks, project_ref, labels and branch prefixes.
It searches the text, so f-strings are seen too, and parses each Python file
to find a literal split into pieces (``"paulo" + "zterra/..."``, or an
f-string whose constant parts join into one).

It scans only the route's own code. The roots a lot or the route's data write
(the active project's ``write_roots`` and its areas' write prefixes, in
pilot/config/projects/<project>.json:
pilot/runs/, the registrations and chain plans, and the product's roots such as
apps/, frontend/, contracts/, db/) are not route code: a bot PR that writes an
audit reproducer or a product page with these words never trips the check.
They are read from the configuration, never from a second list here.

route_identity_inventory.json is the inventory of today's uses. The check
fails when the scan and the inventory differ: a new literal outside
pilot/config/route_identity.py and the justified exceptions (EXCLUDED) fails;
a later E0 PR that replaces literals rewrites the inventory with --write, so
each PR shows exactly which uses it removed.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import project_config  # noqa: E402
import route_identity as ri  # noqa: E402

INVENTORY = HERE / "route_identity_inventory.json"
SCHEMA = "LF_ROUTE_IDENTITY_INVENTORY_V1"

# Code files: the literals the later PRs replace live here.
EXTENSIONS = (".py", ".sh", ".bash", ".yml", ".yaml", ".mjs", ".cjs", ".js", ".ts", ".tsx")

# Justified exceptions: never scanned, and never rewritten by E0.
EXCLUDED = (
    ("vendor/", "código del vendor fijado (su procedencia se verifica); no se toca"),
    ("pilot/lf_producers_pinned/", "productores LF fijados por hash; no se tocan"),
    ("pilot/lf_profiles_pinned/", "perfiles LF fijados por hash; no se tocan"),
    ("pilot/holdouts/", "exámenes cifrados (regla 4); no se leen ni se tocan"),
    ("evidence/", "evidencia histórica ya integrada; sus bytes no cambian"),
    # Data the bot PR families write outside write_roots (Policy C allowlists).
    (".lf/", "contexto generado de cada tarea registrada (PR de registro); datos, no código"),
    ("analysis/fixtures/", "fichas, especificación visual, suites y capturas (PR UX); datos"),
    ("deploy/packages/", "paquetes de despliegue de cada pedido (PR de paquete); datos"),
    ("pilot/registry/", "registro de implementados (PR del registro); datos"),
    ("standards/changes/", "CHG de cada cambio, también los de cierre; datos"),
    ("pilot/config/route_identity.py", "la fuente única de estos valores"),
    # CHG-1206: the programmer routine downloads this script alone from main and
    # runs it before any clone exists, so it cannot read route_identity.py; its
    # two URLs are the bootstrap pointer, and test_chg1206_identity_zone2 checks
    # they equal ROUTE_REPO (and the curl line of PROGRAMADOR_AUTOMATICO.md too).
    ("pilot/orchestrator/programmer_env.sh",
     "arranque del programador: corre descargado solo, antes de clonar; sus URL se comparan con ROUTE_REPO"),
    ("pilot/config/route_identity_inventory.py", "el inventario nombra los literales que busca"),
)
TEST_REASON = ("las pruebas fijan los bytes esperados: cada constante reemplazada "
               "se compara con su valor anterior")
DATA_REASON = (".json y .md no se escanean: plantillas, recibos, registros, CHG, informes "
               "e instrucciones son datos o texto cuyos bytes no cambian en E0")

KINDS = ("repo", "owner", "name", "head_filter", "merge_subject", "repo_env_guard",
         "repo_env_other", "bot", "bot_alias", "required_check", "project_ref", "label",
         "branch_prefix", "split")

_REPO = re.compile(re.escape(ri.ROUTE_REPO))
_HEAD = re.compile(r"head=" + re.escape(ri.ROUTE_OWNER) + ":")
_OWNER = re.compile(r"(?<![\w-])" + re.escape(ri.ROUTE_OWNER) + r"(?![\w-])")
_NAME = re.compile(r"(?<![\w-])" + re.escape(ri.ROUTE_NAME) + r"(?![\w-])")
_MERGE = re.compile(r"via sandbox-train")
_ENV = re.compile(r"GITHUB_REPOSITORY")
_COMPARE = re.compile(r"!=|==|\bnot in\b")
_BOT = re.compile("|".join(re.escape(b) for b in ri.BOTS))
# CHG-1211: the Actions bot's other spellings, as quoted literals.
_ALIAS = re.compile(r"[\"'](?:" + "|".join(re.escape(a) for a in ri.ACTIONS_BOT_ALIASES) + r")[\"']")
_PROJECT = re.compile(r"[\"']" + re.escape(ri.PROJECT_REF) + r"[\"']")
# CHG-1217: the destination label prefix counts as a label (it is followed by
# the destination id, so it has no right boundary).
_LABEL = re.compile(r"(?<![\w-])(?:(?:" + "|".join(re.escape(x) for x in
                    sorted(ri.LABELS, key=len, reverse=True)) + r")(?![\w-])|"
                    + re.escape(ri.LABEL_DESTINATION_PREFIX) + ")")
_PREFIX = re.compile(r"[\"'`](?:" + "|".join(re.escape(x) for x in
                     sorted(ri.BRANCH_PREFIXES, key=len, reverse=True)) + ")")


def _main_gate_jobs(root: Path) -> tuple[str, ...]:
    try:
        jobs = json.loads((root / ri.MAIN_CI_GATE_FILE).read_text("utf-8"))["required_jobs"]
    except (OSError, ValueError, KeyError):
        return ri.REQUIRED_PR_CHECKS
    return tuple(dict.fromkeys([*ri.REQUIRED_PR_CHECKS, *jobs]))


def _checks_pattern(root: Path) -> re.Pattern:
    names = sorted(_main_gate_jobs(root), key=len, reverse=True)
    return re.compile("|".join(re.escape(n) for n in names))


WRITE_ROOTS_REASON = ("raíz donde escriben los lotes o los datos de la ruta (write_roots y "
                      "prefijos de las áreas del proyecto activo): código del producto, reproductores de auditoría, "
                      "registros y planes; no es código de la ruta")


def write_roots(root: Path = ROOT) -> tuple[str, ...]:
    """The active project's write_roots plus every area's write_prefixes and
    project_roots (an area may declare a coarser prefix, such as ``apps/``),
    as ``prefix/``, without the ones another already covers. Fails closed:
    an unreadable configuration raises."""
    project = project_config.active_project(root=root)
    config = project_config.load(project, root=root)
    found = {r.rstrip("/") + "/" for r in config["write_roots"]}
    for area in config["areas"].values():
        for key in ("write_prefixes", "project_roots"):
            found.update(r.rstrip("/") + "/" for r in area[key])
    return tuple(sorted(r for r in found
                        if not any(o != r and r.startswith(o) for o in found)))


def excluded(path: str, roots: tuple[str, ...] = ()) -> str | None:
    """The reason ``path`` is not scanned, or None."""
    for prefix in roots:
        if path.startswith(prefix):
            return WRITE_ROOTS_REASON
    for prefix, reason in EXCLUDED:
        if path == prefix or (prefix.endswith("/") and path.startswith(prefix)):
            return reason
    name = path.rsplit("/", 1)[-1]
    if name.startswith("test_") or name.endswith("_test.py") or "/tests/" in "/" + path:
        return TEST_REASON
    if not path.endswith(EXTENSIONS):
        return DATA_REASON
    return None


def _outside(spans: list[tuple[int, int]], match: re.Match) -> bool:
    return not any(a <= match.start() and match.end() <= b for a, b in spans)


def scan_text(path: str, text: str, checks: re.Pattern) -> dict[str, int]:
    """Counts of each kind in one file's text (no exclusion applied)."""
    counts = dict.fromkeys(KINDS, 0)
    python_or_shell = path.endswith((".py", ".sh", ".bash"))
    for line in text.splitlines():
        repo = [m.span() for m in _REPO.finditer(line)]
        head = [m.span() for m in _HEAD.finditer(line)]
        counts["repo"] += len(repo)
        counts["head_filter"] += len(head)
        counts["owner"] += sum(1 for m in _OWNER.finditer(line) if _outside(repo + head, m))
        counts["name"] += sum(1 for m in _NAME.finditer(line) if _outside(repo, m))
        counts["merge_subject"] += len(_MERGE.findall(line))
        if python_or_shell and _ENV.search(line):
            counts["repo_env_guard" if _COMPARE.search(line) else "repo_env_other"] += 1
        counts["bot"] += len(_BOT.findall(line))
        counts["bot_alias"] += len(_ALIAS.findall(line))
        counts["required_check"] += len(checks.findall(line))
        counts["project_ref"] += len(_PROJECT.findall(line))
        counts["label"] += len(_LABEL.findall(line))
        counts["branch_prefix"] += len(_PREFIX.findall(line))
    if path.endswith(".py"):
        counts["split"] = len(split_literals(text))
    return counts


_TOKENS = (ri.ROUTE_REPO, ri.ROUTE_OWNER, ri.ROUTE_NAME)


def _pieces(node) -> list[str] | None:
    """The constant string pieces of a string expression (an f-string's
    constant parts, or a ``+`` chain of strings), or None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        return [v.value for v in node.values if isinstance(v, ast.Constant) and isinstance(v.value, str)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _pieces(node.left), _pieces(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def split_literals(text: str) -> list[int]:
    """Lines where an identity token appears only once the pieces of a string
    expression are joined (none of its pieces has it whole)."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.JoinedStr, ast.BinOp)):
            continue
        pieces = _pieces(node)
        if not pieces or len(pieces) < 2:
            continue
        joined = "".join(pieces)
        for token in _TOKENS:
            if token in joined and not any(token in piece for piece in pieces):
                found.append(node.lineno)
                break
    return sorted(set(found))


def tracked(root: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], check=True,
                         capture_output=True).stdout.decode("utf-8")
    return sorted(p for p in out.split("\0") if p)


def scan(root: Path = ROOT, paths: list[str] | None = None) -> dict:
    checks = _checks_pattern(root)
    roots = write_roots(root)
    kinds: dict[str, dict[str, int]] = {k: {} for k in KINDS}
    for path in paths if paths is not None else tracked(root):
        if excluded(path, roots) is not None:
            continue
        file = root / path
        if file.is_symlink() or not file.is_file():
            continue
        try:
            text = file.read_text("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for kind, n in scan_text(path, text, checks).items():
            if n:
                kinds[kind][path] = n
    return {
        "schema_version": SCHEMA,
        "note": ("CHG-1204: usos de la identidad de la ruta escritos a mano, por archivo; "
                 "regenerar con pilot/config/route_identity_inventory.py --write"),
        "excluded": [{"prefix": p, "reason": WRITE_ROOTS_REASON} for p in roots]
                    + [{"prefix": p, "reason": r} for p, r in EXCLUDED]
                    + [{"prefix": "test_*.py, *_test.py, */tests/", "reason": TEST_REASON},
                       {"prefix": "(otras extensiones)", "reason": DATA_REASON}],
        "totals": {k: {"files": len(v), "uses": sum(v.values())} for k, v in kinds.items()},
        "kinds": {k: dict(sorted(v.items())) for k, v in kinds.items()},
    }


def render(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1) + "\n"


def differences(current: dict, recorded: dict) -> list[str]:
    """Human-readable differences, by kind and file."""
    out = []
    for kind in KINDS:
        now, then = current["kinds"].get(kind, {}), recorded.get("kinds", {}).get(kind, {})
        for path in sorted(set(now) | set(then)):
            a, b = then.get(path, 0), now.get(path, 0)
            if a != b:
                out.append(f"{kind}: {path}: inventario {a}, ahora {b}")
    return out


def main(argv: list[str]) -> int:
    current = scan()
    if "--write" in argv:
        INVENTORY.write_text(render(current), "utf-8")
        return 0
    if "--check" in argv:
        recorded = json.loads(INVENTORY.read_text("utf-8"))
        diff = differences(current, recorded)
        if diff or render(current) != INVENTORY.read_text("utf-8"):
            print("ROUTE_IDENTITY_INVENTORY_MISMATCH: usa pilot/config/route_identity.py "
                  "(o regenera el inventario si quitaste usos)")
            print("\n".join(diff))
            return 1
        print("ROUTE_IDENTITY_INVENTORY_OK")
        return 0
    sys.stdout.write(render(current))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
