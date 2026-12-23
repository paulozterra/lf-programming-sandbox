"""CHG-1049: screen-wide material read by exact reference, when no split fits.

Owner decision (20/12 and 21/12/2026): a lot whose context does not fit is
split by component (CHG-1047, CHG-1048). When it cannot be split, or no split
fits, what concerns the whole screen is given by exact reference on demand;
if even then it does not fit, the owner decides (REPARTO_INSUFICIENTE).

The plan marks such a lot (lot_split ``context_references``: the material
names, in REFERENCE_MATERIAL order). Its registration then:

  * keeps each named file, byte for byte as T33/CHG-1009 build it, in the
    lot's generated folder on main: ``.lf/worker-context/<task>/referencias/<name>``
    (protected by ``.lf/**`` and listed in protected_path_patterns; not in
    context_path_patterns, so the Worker does not put it in the task pack);
  * puts in the context ``referencias_indice.json`` (CHG-1202; it was
    ``referencias.json``, which sorts apart from ``referencias/`` in the Worker):
    for each file its path, size
    and sha256, and the instruction to read it from the repository at the
    task's base commit (``base_head_sha``), where the registration committed it;
  * records the same list in the receipt (``context_references``).

Nothing is truncated: the file is the same one the lot would have read in its
context. The lot's own rules (reglas_negocio.json) never go by reference.
CHG-1112 (owner, 21/12/2026): reglas_reexaminadas.json may, and then its list
(code and title of each rule, reglas_reexaminadas_lista.json) stays in the
context (business_context.reexamined_list).
Reads no file and makes no API call.
"""
from __future__ import annotations

import hashlib
import json

SCHEMA = "LF_CONTEXT_REFERENCES_V1"
FOLDER = "referencias"
# CHG-1202: not "referencias.json": "." sorts before "/" as text but after
# the folder in the Worker's walk (path_order); "_" sorts after "/" in both.
INDEX = "referencias_indice.json"
# Same order as pilot/orchestrator/lot_split.REFERENCE_MATERIAL.
MATERIAL = ("pantalla.json", "especificacion_visual.json", "reglas_reexaminadas.json")
NOTE = ("Material de toda la pantalla que no cupo en el contexto de este lote (CHG-1049). "
        "Es parte del paquete y es obligatorio como si estuviera en él: lee cada archivo tal cual del "
        "repositorio en el commit base de la tarea (base_head_sha), en la ruta indicada, y comprueba que "
        "su sha256 coincide antes de usarlo. Si no puedes leerlo o el sha256 no coincide, no programes "
        "la propuesta: es un defecto de la ruta (ROUTE_DEFECT), no de tu código.")


class ReferencesInvalid(ValueError):
    pass


def reference_path(task_name: str, name: str) -> str:
    return f".lf/worker-context/{task_name}/{FOLDER}/{name}"


def split_material(business: dict[str, bytes], names) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """(what stays in the context, what goes by reference). Every name must
    be screen-wide material that the lot actually has."""
    if (not isinstance(names, list) or not names
            or names != [m for m in MATERIAL if m in names]):
        raise ReferencesInvalid("REFERENCIAS_MATERIAL_INVALIDO")
    missing = [n for n in names if n not in business]
    if missing:
        raise ReferencesInvalid("REFERENCIAS_SIN_MATERIAL:" + missing[0])
    kept = {k: v for k, v in business.items() if k not in names}
    return kept, {k: business[k] for k in names}


def index_bytes(task_name: str, referenced: dict[str, bytes]) -> bytes:
    doc = {"schema_version": SCHEMA, "note": NOTE, "task": task_name,
           "references": [{"name": k, "path": reference_path(task_name, k), "bytes": len(v),
                           "sha256": hashlib.sha256(v).hexdigest()}
                          for k, v in sorted(referenced.items(), key=lambda kv: MATERIAL.index(kv[0]))]}
    return (json.dumps(doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def stored_material(raw: bytes) -> list[str] | None:
    """The material names a stored index (INDEX) lists (T4 replay), or None."""
    try:
        doc = json.loads(raw.decode("utf-8"))
        names = [r["name"] for r in doc["references"]]
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None
    if doc.get("schema_version") != SCHEMA or names != [m for m in MATERIAL if m in names] or not names:
        return None
    return names
