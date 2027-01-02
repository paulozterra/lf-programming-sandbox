"""CHG-0913: a later lot may reuse a file an earlier lot of the same request changed.

The T7 report (pilot/runs/<request>/reuse_assessment.json) pins the sha256 of
every file a lot reuses as it was when the request entered the route. In a
request of several lots, an earlier lot can change one of those files (req-1226:
req1226backend3 changed AuthController.java, then req1226frontend5 reuses it).
The report's sha then no longer matches, and every gate that compared only
against it stopped with REUTILIZACION_INDETERMINADA.

One criterion, the same for the registration (register_task_context), the
Worker's pre-acceptance gate (native_run._reuse_gate -> reuse_guard.check), the
examiner's T40 reference control (exam_rehearsal, through _reuse_gate) and the
T37 replay (route_tool_defect): the current bytes are accepted only when the
implementation registry of the same tree (pilot/registry/implemented.json)
attests them:

  * an entry with status ATTESTED,
  * of the same request (the report's folder),
  * whose lot is a lot of that request (pilot/runs/<request>/lots.json) with
    the file in its write_paths (a lot exists only after the request's T7, so
    its integration is later than the report),
  * listing the file with exactly the current sha256.

CHG-1331: the workspace of a lot whose product is another repository has
neither that registry nor lots.json. Composing it
leaves pilot/runs/<request>/integrated_lots.json instead: the files each lot
of the request left in the product, each proved there by the merge of exactly
the branch CP3.5 built for it, inside its write_paths
(remote_chain.integrated_files). Only such a workspace is asked for it (its
active project is not the sandbox's), and it is the only evidence there.

Anything else stays closed (REUTILIZACION_INDETERMINADA), and the code names
the file and the evidence that was missing. Only the tree is read: no git, no
network, no exam. The caller keeps its own checks (write scope, symlinks,
unchanged sha) exactly as before; this is consulted only when the current sha
differs from the report's.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PurePosixPath

REPORT = re.compile(r"pilot/runs/([a-z][a-z0-9_-]{0,63})/reuse_assessment[.]json")
REGISTRY = "pilot/registry/implemented.json"
REGISTRY_SCHEMA = "T7_IMPLEMENTED_REGISTRY_V1"
INTEGRATIONS = "integrated_lots.json"
INTEGRATIONS_SCHEMA = "LF_REMOTE_INTEGRATED_LOTS_V1"
ACTIVE_PROJECT = "pilot/config/active_project.json"
SANDBOX_PROJECT = "sandbox"
SHA64 = re.compile(r"[0-9a-f]{64}")
SHA40 = re.compile(r"[0-9a-f]{40}")
CODE = "REUTILIZACION_INDETERMINADA"
# What was missing, named in the blocking code (after the code, before the path).
NO_REPORT = "INFORME_T7_NO_RECONOCIDO"
NO_REGISTRY = "REGISTRO_IMPLEMENTADOS_NO_DISPONIBLE"
NO_LOTS = "LOTES_DEL_PEDIDO_NO_DISPONIBLES"
NO_ATTESTATION = "SHA_SIN_INTEGRACION_ATESTIGUADA"


class ReuseEvidenceMissing(ValueError):
    """The current file is not the report's and no attested integration explains it."""


def _missing(what: str, path: str) -> ReuseEvidenceMissing:
    return ReuseEvidenceMissing(f"{CODE}:{what}:{path}")


def _regular(path: Path) -> bool:
    return not path.is_symlink() and path.is_file()


def _safe(rel) -> bool:
    return (isinstance(rel, str) and bool(rel) and not rel.startswith("/") and "\\" not in rel
            and "\x00" not in rel and not any(p in (".", "..") for p in PurePosixPath(rel).parts))


def _json(path: Path):
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None


def _requests_root(root: Path, request: str) -> Path:
    """The request folder under the project's declared storage (T54)."""
    import sys
    top = str(Path(__file__).resolve().parents[2])
    if top not in sys.path:
        sys.path.insert(0, top)
    from pilot.config.project_config import storage_path
    return storage_path("requests_root", request, root=root)


def attested_change(root: Path, report: str, path: str, report_sha: str,
                    current_sha: str) -> dict:
    """The attested integration that explains ``current_sha``, or raise.

    Returns {"path", "t7_sha256", "sha256", "request", "lot", "merge_sha"}.
    Deterministic: with several attesting entries, the first by (merge_sha, lot).
    """
    root = Path(root)
    match = REPORT.fullmatch(report) if isinstance(report, str) else None
    if (match is None or not _safe(path) or not isinstance(report_sha, str)
            or not isinstance(current_sha, str) or not SHA64.fullmatch(current_sha)
            or current_sha == report_sha):
        raise _missing(NO_REPORT, path if _safe(path) else "?")
    request = match.group(1)
    if _of_a_product(root):
        return _integrated_change(root, request, path, report_sha, current_sha)
    registry = _json(root / REGISTRY) if _regular(root / REGISTRY) else None
    if (not isinstance(registry, dict) or registry.get("schema_version") != REGISTRY_SCHEMA
            or not isinstance(registry.get("entries"), list)):
        raise _missing(NO_REGISTRY, path)
    try:
        lots_file = _requests_root(root, request) / "lots.json"
    except Exception:  # undeclared storage: no evidence, closed
        raise _missing(NO_LOTS, path) from None
    lots = _json(lots_file) if _regular(lots_file) else None
    if not isinstance(lots, dict) or not isinstance(lots.get("lots"), list):
        raise _missing(NO_LOTS, path)
    writers = {lot["id"] for lot in lots["lots"]
               if isinstance(lot, dict) and isinstance(lot.get("id"), str)
               and isinstance(lot.get("write_paths"), list) and path in lot["write_paths"]}
    found = []
    for row in registry["entries"]:
        if (not isinstance(row, dict) or row.get("status") != "ATTESTED"
                or row.get("request") != request or row.get("lot") not in writers
                or not isinstance(row.get("merge_sha"), str)
                or not SHA40.fullmatch(row["merge_sha"])
                or not isinstance(row.get("files"), list)):
            continue
        if any(isinstance(item, dict) and item.get("path") == path
               and item.get("sha256") == current_sha for item in row["files"]):
            found.append((row["merge_sha"], row["lot"]))
    if not found:
        raise _missing(NO_ATTESTATION, path)
    merge_sha, lot = sorted(found)[0]
    return {"path": path, "t7_sha256": report_sha, "sha256": current_sha,
            "request": request, "lot": lot, "merge_sha": merge_sha}


def _of_a_product(root: Path) -> bool:
    """CHG-1331: a workspace composed for another repository's product."""
    active = _json(root / ACTIVE_PROJECT) if _regular(root / ACTIVE_PROJECT) else None
    return isinstance(active, dict) and active.get("project_id") != SANDBOX_PROJECT


def _integrated_change(root: Path, request: str, path: str, report_sha: str, current_sha: str) -> dict:
    """attested_change in such a workspace (remote_chain.integrated_files)."""
    try:
        file = _requests_root(root, request) / INTEGRATIONS
    except Exception:  # undeclared storage: no evidence, closed
        raise _missing(NO_LOTS, path) from None
    value = _json(file) if _regular(file) else None
    if value is None:
        raise _missing(NO_ATTESTATION, path)
    try:
        if (value["schema_version"], value["request"]) != (INTEGRATIONS_SCHEMA, request):
            raise ValueError
        found = sorted((row["merge_sha"], row["lot"]) for row in value["lots"]
                       if SHA40.fullmatch(row["merge_sha"])
                       and {"path": path, "sha256": current_sha} in row["files"])
    except (KeyError, TypeError, ValueError):
        raise _missing(NO_LOTS, path) from None
    if not found:
        raise _missing(NO_ATTESTATION, path)
    return {"path": path, "t7_sha256": report_sha, "sha256": current_sha,
            "request": request, "lot": found[0][1], "merge_sha": found[0][0]}


def current_sha256(file: Path) -> str:
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()
