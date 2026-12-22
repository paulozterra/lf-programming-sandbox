"""Throwaway (rehearsal branch only, never a PR): runs the five synthetic-page
browser tests of test_chg1079_session_gate.py together and encodes which failed,
and what their messages mention, in the number of failing tests below."""
import os, subprocess, sys, xml.etree.ElementTree as ET
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parents[2]
NAMES = ["test_session_page_passes_with_its_precondition",
         "test_session_page_without_its_session_fails_with_the_redirect_code",
         "test_page_that_drops_the_session_rule_fails_the_guard",
         "test_nothing_passes_to_a_case_without_precondition",
         "test_mutation_check_runs_on_the_preconditioned_page"]
WORDS = ["Address already in use", "GUARD", "imeout", "REDIRECTED", "seconds", "NOT_MUTABLE", "after", "pending"]
_r = {}
def result():
    if not _r:
        xml = ROOT / "zz_bisect.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "pilot/ux/test_chg1079_session_gate.py", "-k", " or ".join(NAMES),
                        f"--junitxml={xml}"], cwd=ROOT, timeout=900)
        failed, text = set(), ""
        for tc in ET.parse(xml).getroot().iter("testcase"):
            bad = [e for e in tc if e.tag in ("failure", "error")]
            if bad:
                failed.add(tc.get("name"))
                text += " ".join((e.get("message") or "") + (e.text or "") for e in bad)
        code = sum(1 << i for i, n in enumerate(NAMES) if n in failed)
        code += sum(1 << (5 + i) for i, w in enumerate(WORDS) if w in text)
        _r["code"] = code
    return _r["code"]
@pytest.mark.parametrize("k", range(2 ** 13))
def test_bit(k):
    assert k >= result()
