"""CHG-1059: sources of another implementation area give way, last, when a lot does not fit.

generate_chain gives a lot the existing files its reused rules cite. A FRONTEND
lot of a "modifica" request can then read backend sources (the login's
SbxSalyLoginController.java and SbxSalyLoginService.java, 23 665 B in req-1426's
FRONTEND lot) that it can never write: the API it calls is in its context as the
OpenAPI contract, which is what binds it.

When a lot's context still does not fit after every other step of
native_lot_registration.lot_context_registration (CHG-1021's view of the T7
report, the request memory, the EKB), the registration tries once more without
those foreign sources instead of stopping. So:

  * a lot that fits today is registered byte for byte as before (this step is
    only reached where the registration used to stop with
    CP34_CONTEXT_EXCEEDS_MAX_CONTEXT_BYTES or CONTEXT_BUDGET_EXCEEDED);
  * only code files (.java, .ts, .tsx, .sql) under the other area's write
    prefixes yield, never one under the lot's own prefixes, a contract, a
    skeleton, the request's files or the generated context;
  * they stay protected (protected_path_patterns does not change) and in the
    workspace, so the acceptance commands still build and test with them;
  * the receipt lists them (context_yielded_foreign_sources), so the
    registration says what the model did not read.

Only FRONTEND and BACKEND lots: a CONTRATO lot writes the contract from the
sources its own rules cite. Reads no file and makes no API call.
"""
from __future__ import annotations

import sys as _project_sys
from pathlib import Path as _project_Path

_project_sys.path.insert(0, str(_project_Path(__file__).resolve().parents[2]))
from pilot.config import project_config as _project  # noqa: E402

REASON = "CONTEXT_BUDGET"
STATUS = "FOREIGN_SOURCES_YIELDED:" + REASON
RECEIPT_KEY = "context_yielded_foreign_sources"
CODE_SUFFIXES = (".java", ".ts", ".tsx", ".sql")
OTHER_AREA = {"FRONTEND": "BACKEND", "BACKEND": "FRONTEND"}
GLOB = set("*?[")


def foreign_sources(paths, area: str) -> list[str]:
    """The exact code paths of the other implementation area, sorted."""
    other = OTHER_AREA.get(area)
    if other is None:
        return []
    own = _project.area_write_prefixes(area)
    theirs = _project.area_write_prefixes(other)
    return sorted({p for p in paths or [] if isinstance(p, str) and not (GLOB & set(p))
                   and p.endswith(CODE_SUFFIXES) and p.startswith(theirs)
                   and not p.startswith(own)})
