"""CHG-0863: PG-13 evidence no longer changes on every run.

The pinned producer prints the commit and tag object SHAs of a disposable git
repository it creates on each run. Only those two values are normalized before
hashing; anything else in its output still changes the hash.
"""
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pg37_evidence as ev  # noqa: E402

PIN = Path(__file__).resolve().parents[1] / "lf_producers_pinned/pg13_freeze_candidate/tools"


def output(commit="a" * 40, tag="b" * 40, extra=""):
    attacks = "".join(f"PG13_C3_{name}_BLOCK=PASS\n" for name in "ABCDE")
    return (attacks + extra + f"PG13_C3_FROZEN_COMMIT_SHA={commit}\n"
            f"PG13_C3_FROZEN_TAG_OBJECT_SHA={tag}\nPG13_C3_PRODUCTION_FREEZE_VERIFIED=FALSE\n")


def test_two_real_runs_of_the_pinned_producer_give_the_same_record():
    first = ev.run_stage("PG-13", {})
    second = ev.run_stage("PG-13", {})
    assert first == second
    assert first["local_git_attacks"] == 5 and first["production_freeze_verified"] is False
    assert first["stdout_normalized"] == ["PG13_C3_FROZEN_COMMIT_SHA", "PG13_C3_FROZEN_TAG_OBJECT_SHA"]


def test_only_the_two_disposable_values_are_replaced():
    stable = ev.pg13_stable_stdout(output())
    assert stable == ev.pg13_stable_stdout(output(commit="c" * 40, tag="d" * 40))
    assert "PG13_C3_FROZEN_COMMIT_SHA=DISPOSABLE\n" in stable
    assert "PG13_C3_FROZEN_TAG_OBJECT_SHA=DISPOSABLE\n" in stable
    assert stable.replace("=DISPOSABLE", "") == output().replace("=" + "a" * 40, "").replace("=" + "b" * 40, "")


def test_any_other_line_still_changes_the_hash():
    def h(raw):
        return hashlib.sha256(ev.pg13_stable_stdout(raw).encode()).hexdigest()
    assert h(output()) != h(output(extra="PG13_C3_DELETE_REFS_UNCHANGED=FALSE\n"))


@pytest.mark.parametrize("raw", [
    output().replace("PG13_C3_FROZEN_COMMIT_SHA=" + "a" * 40 + "\n", ""),          # missing
    output(extra="PG13_C3_FROZEN_TAG_OBJECT_SHA=" + "e" * 40 + "\n"),              # duplicated
    output(commit="not-a-sha"),                                                    # not 40 hex
    output(tag="B" * 40),                                                          # not lowercase hex
])
def test_unexpected_disposable_lines_fail_closed(raw):
    with pytest.raises(ValueError, match="CP37_PG13_DISPOSABLE_SHA_INVALID"):
        ev.pg13_stable_stdout(raw)


def test_the_pinned_producer_still_prints_both_lines_unchanged():
    source = (PIN / "pg13_disposable_git_mutation_test_v1.py").read_text("utf-8")
    assert 'print("PG13_C3_FROZEN_COMMIT_SHA="+frozen_sha)' in source
    assert 'print("PG13_C3_FROZEN_TAG_OBJECT_SHA="+tag_oid)' in source
