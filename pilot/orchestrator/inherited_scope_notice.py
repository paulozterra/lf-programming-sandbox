"""CHG-1241: say on the request issue, at planning time, which inherited audit
defects need a file that their lot may not write.

In req-1673 the correction the auditor proposed for two defects needed a file
outside the lot; nobody was told, and one was corrected only in part. T7
compares each inherited defect's ``correction.targets`` with the write scope
of the final plan (inherited_defects.outside_scope) and hands this step a
report only when there is something to say; the step comments it once.

Warning only: it never stops a request or a lot and never widens a write
scope itself. What the registry attributes to the same rule and area was opened
before, in the receipt (CHG-1328): this names only what stayed closed. The text is identifiers and repository paths, checked against a closed
shape; never the auditor's text nor a holdout path. No report, no GitHub call.
"""
from __future__ import annotations
# Resolve the trusted repository package for direct script execution.
import sys as _project_sys
from pathlib import Path as _project_Path
_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))

import json
import os
import re
import sys
from pathlib import Path

from pilot.orchestrator import context_fit_notice as base
from pilot.orchestrator.inherited_defects import AUDIT_FINDING

REPORT_DIR_ENV = "LF_INHERITED_SCOPE_REPORT_DIR"
PREFIX = "INHERITED_SCOPE_NOTICE"
PATH = re.compile(r"[A-Za-z0-9_.@()\[\]-]+(?:/[A-Za-z0-9_.@()\[\]-]+)*/?\Z")
HIDDEN = "RUTA_NO_MOSTRADA"


def _path(value) -> str:
    text = str(value)
    shown = len(text) <= 240 and PATH.fullmatch(text) and "holdout" not in text.lower()
    return text if shown else HIDDEN


def _name(value) -> str:
    return str(value) if base.NAME.fullmatch(str(value)) else "?"


def _finding(value) -> str:
    return str(value) if AUDIT_FINDING.fullmatch(str(value)) else "?"


def log_lines(rows) -> list[str]:
    """One line per file outside the lot, or per defect that could not be read."""
    out = []
    for row in rows:
        head = "T7_INHERITED_SCOPE:" + _finding(row["finding"]) + ":"
        if row.get("problem"):
            out.append(head + "INDETERMINADO:" + base.cause(row["problem"]))
        out += [head + ("OTRO_LOTE:" + ",".join(map(_name, f["other_lots"])) if f["other_lots"]
                        else "NINGUN_LOTE") + ":" + _path(f["path"]) for f in row["files"]]
    return out


def write(slug: str, base_sha, rows, chain) -> None:
    """T7's side: the report, with the task names of the final chain. Nothing
    is written when every correction fits its lot, nor outside the T7
    workflow. Never raises: the notice must not change the admission."""
    out = os.environ.get(REPORT_DIR_ENV)
    try:
        rows = [r for r in rows if r["files"]]
        if not out or not rows:
            return
        names = {b["lot_id"]: b["task_name"] for b in (chain or {}).get("bindings", [])}
        defects = [{"finding": r["finding"], "area": r["area"],
                    "tasks": [names.get(x, x) for x in r["lots"]],
                    "files": [{"path": f["path"], "other_tasks": [names.get(x, x) for x in f["other_lots"]]}
                              for f in r["files"]]} for r in rows]
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / (slug + ".json")).write_text(json.dumps(
            {"request": slug, "base_sha": base_sha, "defects": defects},
            ensure_ascii=False, indent=2, sort_keys=True) + "\n", "utf-8")
    except Exception as exc:  # noqa: BLE001 - reported, the admission goes on
        print("T7_INHERITED_SCOPE_NOTICE:REPORT_NOT_WRITTEN:" + type(exc).__name__, file=sys.stderr)


def marker(report: dict) -> str:
    return f"<!-- LF_INHERITED_SCOPE:{report['request']}:{report['base_sha']} -->"


def _tasks(values) -> str:
    return ", ".join(f"`{_name(v)}`" for v in values)


def body(report: dict) -> str:
    lines = [marker(report), "**Aviso al planificar: correcciones que no caben en su lote** (T7, CHG-1241)",
             "La corrección que propuso el auditor para estos defectos heredados cambia archivos que su lote "
             "no puede escribir. Si no hay otra forma de corregirlos, pueden quedar corregidos solo en parte:",
             ""]
    for row in report["defects"]:
        lines.append(f"- `{_finding(row['finding'])}`, lote {_tasks(row['tasks'])} ({_name(row['area'])}):")
        for file in row["files"]:
            others = file["other_tasks"]
            lines.append(f"  - `{_path(file['path'])}`: " + (
                f"lo escribe otro lote ({_tasks(others)})." if others
                else "ningún lote de este pedido puede escribirlo."))
    lines += ["", "**No detiene el pedido ni los lotes, y la ruta solo abre los archivos que el registro ya atribuye a esa regla y área.** "
                  "Si el archivo hace falta, lo decide el owner."]
    return "\n".join(lines)


def notify(root: Path, report_file: Path, repo: str, gh=base.notices._gh) -> str:
    return base.post_once(root, report_file, repo, gh, prefix=PREFIX, sign=marker, text=body,
                          valid=lambda report: report.get("defects"))


def main(argv=None) -> int:
    return base.run(argv, PREFIX, notify)


if __name__ == "__main__":
    raise SystemExit(main())
