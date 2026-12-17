"""CHG-0968 (owner decision 14/12/2026, point 6): the technical profile v1.1.

Only P2.1 and P2.2 change (approved by the owner on 14/12/2026, 19:27 Lima):
parameters are read with ``@Value("${app.<producto>.<área>.<parámetro>:<valor>}")``
and the Spring properties file is not required. New requests pin v1.1; the
requests already admitted keep their v1 pin and the v1 file stays, unchanged,
where PG-06 reads it (rule 8).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from analysis.host import technical_profile as tp
from pilot import pinned_repo
from pilot.orchestrator import reuse_assessment as ra

ROOT = Path(__file__).resolve().parents[2]
V1 = "analysis/profile/sandbox_technical_profile_v1.json"
V1_SHA256 = "a610710a198ba103ea690c7c778c846ad8ff5765da1a8384ca9c8420dd67b147"


V1_1 = "analysis/profile/sandbox_technical_profile_v1_1.json"


def test_new_requests_pin_v1_1():
    """CHG-1051: new requests now pin v1.2 (the last version); v1.1 stays an
    approved version that a request admitted with it still verifies."""
    pin, reason = tp.check(ROOT, path=V1_1)
    assert reason is None and pin["path"] == V1_1 != V1
    assert pin["profile"] == "sandbox_technical_profile_v1_1" and pin["version"] == "1.1"
    assert ra._technical_profile_valid(pin)
    assert list(tp.VERSIONS)[-1] == tp.PATH and V1 in tp.VERSIONS and V1_1 in tp.VERSIONS


def test_admitted_receipts_keep_their_v1_pin_and_the_file_is_unchanged():
    """The receipts admitted before v1.1, as they were on main at 7e5c611
    (CHG-0972: a request admitted later legitimately pins v1.1); the v1 file
    itself must stay unchanged on the live tree (rule 8)."""
    receipts = {}
    for receipt in pinned_repo.files("pilot/runs", pinned_repo.MAIN_7E5C611):
        if not re.fullmatch(r"pilot/runs/req-[0-9]+/reuse_assessment\.json", receipt):
            continue
        pin = pinned_repo.read_json(receipt, pinned_repo.MAIN_7E5C611).get("technical_profile")
        if pin is not None:
            receipts[receipt.split("/")[2]] = pin
    assert "req-1338" in receipts
    for request, pin in receipts.items():
        assert ra._technical_profile_valid(pin), request
        assert pin["path"] == V1 and pin["sha256"] == V1_SHA256, request
    assert hashlib.sha256((ROOT / V1).read_bytes()).hexdigest() == V1_SHA256
    assert tp.check(ROOT, path=V1)[0]["sha256"] == V1_SHA256


def test_pin_validation_accepts_both_versions_only():
    pin = tp.check(ROOT)[0]
    for version in (1, "1.1", "2"):
        assert ra._technical_profile_valid({**pin, "version": version})
    for version in ("v1.1", "1.", "", None, 1.1):
        assert not ra._technical_profile_valid({**pin, "version": version})


def test_a_receipt_with_the_v1_1_pin_reads_back(tmp_path):
    """stored_technical_profile (T7 replays) accepts a v1.1 pin as recorded."""
    folder = tmp_path / "pilot/runs/req-990098"
    folder.mkdir(parents=True)
    pin = tp.check(ROOT, path=V1_1)[0]
    (folder / "reuse_assessment.json").write_text(json.dumps({"technical_profile": pin}), "utf-8")
    assert ra.stored_technical_profile(tmp_path, "req-990098") == (True, pin)
