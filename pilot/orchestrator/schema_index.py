"""CHG-0795: bounded index of the database objects created by integrated
Flyway migrations (T7_SCHEMA_INDEX_V1).

Pure and deterministic: it reads only the versioned migrations of the DATA
component (migrations_root, V<n>__<module>.sql) and recognizes a fixed subset
of PostgreSQL DDL. Comments, string literals and dollar-quoted bodies are
blanked first, so text inside a function body or a literal never counts. A
statement outside the subset adds nothing: the index never invents objects.

Used by T7 (reuse_assessment: a DATA requirement of a module whose migration
already exists is EXTEND, not a BUILD_NEW that recreates it) and by the DATA
visible gate (infra_validate --check-data-objects: T3_DATA_OBJECT_RECREATED).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

VERSION = "T7_SCHEMA_INDEX_V1"
MIGRATION = re.compile(r"V([0-9]+)__([a-z][a-z0-9_]*)[.]sql\Z")
ROLLBACK = re.compile(r"U([0-9]+)__([a-z][a-z0-9_]*)[.]sql\Z")

_IDENT = r'(?:"[^"]+"|[A-Za-z_][A-Za-z0-9_$]*)'
_NAME = rf"({_IDENT}(?:\s*\.\s*{_IDENT})?)"
_FLAGS = re.IGNORECASE | re.DOTALL
CREATE_TABLE = re.compile(
    rf"\ACREATE\s+(?:(?:GLOBAL|LOCAL)\s+)?(?:UNLOGGED\s+|TEMP(?:ORARY)?\s+)?TABLE\s+"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?{_NAME}\s*\((.*)\)", _FLAGS)
CREATE_INDEX = re.compile(
    rf"\ACREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?{_NAME}\s+ON\s",
    _FLAGS)
CREATE_SIMPLE = re.compile(
    rf"\ACREATE\s+(OR\s+REPLACE\s+)?(?:MATERIALIZED\s+)?(SEQUENCE|TYPE|VIEW)\s+"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?{_NAME}", _FLAGS)
CREATE_FUNCTION = re.compile(
    rf"\ACREATE\s+(?:OR\s+REPLACE\s+)?(?:FUNCTION|PROCEDURE)\s+{_NAME}\s*\(", _FLAGS)
CREATE_TRIGGER = re.compile(
    rf"\ACREATE\s+(?:OR\s+REPLACE\s+)?(?:CONSTRAINT\s+)?TRIGGER\s+{_NAME}\s", _FLAGS)
CREATE_POLICY = re.compile(rf"\ACREATE\s+POLICY\s+{_NAME}\s+ON\s+{_NAME}", _FLAGS)
ALTER_TABLE = re.compile(
    rf"\AALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_NAME}\s+(.*)", _FLAGS)
ADD_COLUMN = re.compile(rf"\AADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?({_IDENT})", _FLAGS)
ADD_CONSTRAINT = re.compile(rf"\AADD\s+CONSTRAINT\s+({_IDENT})", _FLAGS)
DROP = re.compile(
    rf"\ADROP\s+(TABLE|INDEX|SEQUENCE|TYPE|VIEW|MATERIALIZED\s+VIEW)\s+(?:CONCURRENTLY\s+)?"
    rf"(?:IF\s+EXISTS\s+)?(.*?)(?:\s+(?:CASCADE|RESTRICT))?\Z", _FLAGS)
NOT_COLUMN = frozenset({"constraint", "check", "primary", "unique", "foreign", "exclude", "like"})


def _blank(sql: str) -> str:
    """Comments, literals and dollar-quoted bodies replaced by spaces."""
    out, i, n = [], 0, len(sql)
    while i < n:
        if sql.startswith("--", i):
            end = sql.find("\n", i)
            i = n if end < 0 else end
        elif sql.startswith("/*", i):
            end = sql.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
        elif sql[i] == "'":
            j = i + 1
            while j < n and not (sql[j] == "'" and not sql.startswith("''", j)):
                j += 2 if sql.startswith("''", j) else 1
            out.append("''")
            i = j + 1
        elif sql[i] == "$":
            tag = re.match(r"\$[A-Za-z_]*\$", sql[i:])
            if tag:
                end = sql.find(tag.group(0), i + len(tag.group(0)))
                i = n if end < 0 else end + len(tag.group(0))
                out.append(" ")
            else:
                out.append(sql[i])
                i += 1
        else:
            out.append(sql[i])
            i += 1
    return "".join(out)


def _name(raw: str) -> str:
    parts = [p.strip() for p in re.split(r"\s*\.\s*", raw.strip())]
    parts = [p[1:-1] if p.startswith('"') else p.lower() for p in parts]
    if len(parts) == 2 and parts[0] == "public":
        parts = parts[1:]
    return ".".join(parts)


def _top_level(body: str) -> list[str]:
    items, depth, start = [], 0, 0
    for i, char in enumerate(body):
        depth += char == "("
        depth -= char == ")"
        if char == "," and depth == 0:
            items.append(body[start:i])
            start = i + 1
    items.append(body[start:])
    return [x.strip() for x in items if x.strip()]


def statements(sql: str) -> list[tuple[str, str, str]]:
    """Ordered (action, kind, name) of the recognized DDL of one migration.
    action is CREATE, CREATE_OR_REPLACE or DROP."""
    found = []
    for statement in _blank(sql).split(";"):
        text = " ".join(statement.split())
        if not text:
            continue
        match = CREATE_TABLE.match(text)
        if match:
            table = _name(match.group(1))
            found.append(("CREATE", "table", table))
            for item in _top_level(match.group(2)):
                head = item.split()[0]
                if head.lower() == "constraint" and len(item.split()) > 1:
                    found.append(("CREATE", "constraint", table + "." + _name(item.split()[1])))
                elif head.lower() not in NOT_COLUMN:
                    found.append(("CREATE", "column", table + "." + _name(head)))
            continue
        match = CREATE_INDEX.match(text)
        if match:
            found.append(("CREATE", "index", _name(match.group(1))))
            continue
        match = CREATE_SIMPLE.match(text)
        if match:
            action = "CREATE_OR_REPLACE" if match.group(1) else "CREATE"
            found.append((action, match.group(2).lower(), _name(match.group(3))))
            continue
        match = CREATE_FUNCTION.match(text)
        if match:
            found.append(("CREATE_OR_REPLACE", "function", _name(match.group(1))))
            continue
        match = CREATE_TRIGGER.match(text)
        if match:
            found.append(("CREATE", "trigger", _name(match.group(1))))
            continue
        match = CREATE_POLICY.match(text)
        if match:
            found.append(("CREATE", "policy", _name(match.group(2)) + "." + _name(match.group(1))))
            continue
        match = ALTER_TABLE.match(text)
        if match:
            table = _name(match.group(1))
            for action in _top_level(match.group(2)):
                constraint = ADD_CONSTRAINT.match(action)
                column = ADD_COLUMN.match(action)
                if constraint:
                    found.append(("CREATE", "constraint", table + "." + _name(constraint.group(1))))
                elif column and column.group(1).lower() not in NOT_COLUMN:
                    found.append(("CREATE", "column", table + "." + _name(column.group(1))))
            continue
        match = DROP.match(text)
        if match:
            kind = "view" if "VIEW" in match.group(1).upper() else match.group(1).lower()
            for name in match.group(2).split(","):
                if name.strip():
                    found.append(("DROP", kind, _name(name)))
    return found


def objects(sql: str) -> list[str]:
    """Sorted "<kind>:<name>" created by one migration (not dropped again)."""
    alive = {}
    for action, kind, name in statements(sql):
        if action == "DROP":
            alive.pop((kind, name), None)
            if kind == "table":
                for key in [k for k in alive if k[0] in ("column", "constraint")
                            and k[1].startswith(name + ".")]:
                    alive.pop(key)
        else:
            alive[(kind, name)] = True
    return sorted(f"{kind}:{name}" for kind, name in alive)


def migration_files(root: Path, migrations_root: str) -> list[tuple[int, str, str]]:
    """(version, module, relative path) of the versioned migrations, by version."""
    folder = Path(root) / migrations_root
    if not folder.is_dir() or folder.is_symlink():
        return []
    rows = []
    for file in folder.iterdir():
        match = MIGRATION.fullmatch(file.name)
        if match and file.is_file() and not file.is_symlink():
            rows.append((int(match.group(1)), match.group(2),
                         migrations_root.rstrip("/") + "/" + file.name))
    return sorted(rows)


def rollback_for(root: Path, migration: str) -> str | None:
    """The rollback U<n>__<module>.sql beside a migration, if it exists."""
    path = Path(migration)
    match = MIGRATION.fullmatch(path.name)
    if match is None:
        return None
    rel = (path.parent.parent / "rollback" / ("U" + path.name[1:])).as_posix()
    file = Path(root) / rel
    return rel if file.is_file() and not file.is_symlink() else None


def module_files(root: Path, migrations_root: str, module: str) -> list[dict]:
    """Integrated migrations (and their rollbacks) of one functional module,
    with sha256: the read-only context of an EXTEND of that module."""
    key = module.replace("-", "_")
    result = []
    for _, name, rel in migration_files(root, migrations_root):
        if name != key:
            continue
        for path in (rel, rollback_for(root, rel)):
            if path is not None:
                raw = (Path(root) / path).read_bytes()
                result.append({"path": path, "sha256": hashlib.sha256(raw).hexdigest()})
    return result


def recreated(prior_sql: list[str], lot_sql: str) -> list[str]:
    """Objects of earlier migrations that the lot's migration creates again:
    any table, and an index, sequence, type or view not dropped before by
    the same migration (CREATE OR REPLACE is a change, not a recreation).
    Functions, triggers and policies are not judged."""
    prior = set()
    for sql in prior_sql:
        prior.update(objects(sql))
    dropped, hits = set(), []
    for action, kind, name in statements(lot_sql):
        key = f"{kind}:{name}"
        if action == "DROP":
            dropped.add(key)
        elif action == "CREATE" and key in prior and (
                kind == "table" or (kind in ("index", "sequence", "type", "view")
                                    and key not in dropped)):
            hits.append(key)
    return sorted(set(hits))
