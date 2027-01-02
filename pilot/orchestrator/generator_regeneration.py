#!/usr/bin/env python3
"""CHG-1119: regenerate the chain of every stored request with the generator
of one checkout, on the data of another, and print one canonical JSON line
{request: {"templates": {...}, "plan": {...}} or {"error": "..."}}, plus
acceptance() of every stored lot with and without a contract.

Used by test_chg1119_generator_profile to prove that main's generator and this
branch's give the same bytes for every stored request (rule 8). Reads only the
data checkout; never writes (generate(..., persist=False)).

CHG-1333: a plan may say that it reuses a contract with a mark added after the
pinned generator (CHG-1321). The generator only checks that mark; it writes
nothing with it. So both generators get the plan with the mark the pinned one
knows, in memory, and the request stays in the comparison. ``--recorded`` gives
them the plan as it is stored.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

CODE = Path(sys.argv[1]).resolve()
DATA = Path(sys.argv[2]).resolve()
sys.path[:0] = [str(CODE / "pilot/orchestrator"), str(CODE)]

import generate_chain  # noqa: E402
from pilot.config.project_config import storage_path  # noqa: E402


LATER_CONTRACT_MARKS = {"own_module_contract": "contract_validate"}


def comparable(lots):
    """The plan with only the later contract marks replaced."""
    for lot in lots.get("lots", []) if isinstance(lots, dict) else []:
        reuse = lot.get("contract_reuse") if isinstance(lot, dict) else None
        if isinstance(reuse, dict) and isinstance(reuse.get("validated_with"), str):
            reuse["validated_with"] = LATER_CONTRACT_MARKS.get(reuse["validated_with"], reuse["validated_with"])
    return lots


def main() -> int:
    recorded = "--recorded" in sys.argv[3:]
    out = {}
    for folder in sorted(storage_path("requests_root", root=DATA).glob("req-*/")):
        lots_file = folder / "lots.json"
        if not lots_file.is_file():
            continue
        request = folder.name
        try:
            lots = json.loads(lots_file.read_text("utf-8"))
            lots = lots if recorded else comparable(lots)
            drift = {p for lot in lots.get("lots", []) for p in lot.get("write_paths", []) if "*" not in p}
            result = generate_chain.generate(str(DATA), request, lots, persist=False,
                                             allow_source_drift=drift)
            value = {"templates": result["templates"], "plan": result["plan"]}
        except Exception as exc:   # the refusal is part of the behaviour
            value = {"error": type(exc).__name__ + ":" + str(exc).split("\n")[0][:300]}
        out[request] = value
        # Every stored lot through acceptance() itself, with and without a
        # contract: covers the lots whose request no longer regenerates whole.
        for lot in (lots.get("lots", []) if isinstance(lots, dict) else []):
            for has_contract in (False, True):
                key = f"{request}/{lot.get('id')}/contract={has_contract}"
                kwargs = {"has_contract": has_contract, "run": "probe", "module": "probe",
                          "skeleton_path": "contracts/probe.openapi.yaml",
                          "infra_dependencies": []}
                if lot.get("data_visible") in ("V2", "V3"):
                    kwargs.update(data_chain=lot.get("data_prior_migrations"),
                                  data_flyway=lot.get("data_visible") == "V3",
                                  data_migration=lot.get("data_lot_migration"))
                try:
                    out[key] = generate_chain.acceptance(lot.get("area"), lot.get("write_paths", []), **kwargs)
                except Exception as exc:
                    out[key] = {"error": type(exc).__name__ + ":" + str(exc).split("\n")[0][:300]}
    text = json.dumps(out, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    print(json.dumps({"entries": len(out), "sha256": hashlib.sha256(text.encode()).hexdigest()}))
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
