"""CHG-1220 (E1-d): the duplicate key is (destination, screen); offline."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from pilot import request_duplicate as dup
from pilot.orchestrator import issue_intake
from pilot.test_t12_concurrency import IssueAPI, request

ROOT = Path(__file__).resolve().parents[1]
EARLY, NOW = "2026-11-15T02:00:00Z", "2026-11-15T02:03:00Z"


def labels(*names):
    return [{"name": "lf-request"}] + [{"name": n} for n in names]


def pair(old_labels=(), new_labels=()):
    earlier = request(186, EARLY, "Implementa SBX-REM-LIST", labels=labels(*old_labels))
    current = request(188, NOW, "implementa  SBX-REM-LIST ", labels=labels(*new_labels))
    with patch.object(dup, "screen", return_value="SBX-REM-LIST"):
        return dup.candidate(IssueAPI([earlier, current]), current,
                             issue_intake.request_text(current["body"]), root=Path("."))


def test_without_destination_labels_the_result_is_the_same_as_before():
    assert pair() == 186
    assert pair(("ficha-incompleta",), ("lf-lot-ready",)) == 186   # other labels do not count


def test_the_no_label_path_reads_no_destination_file(monkeypatch):
    module = dup._destinations()
    monkeypatch.setattr(module, "load", lambda **k: pytest.fail("destinations.json was read"))
    assert dup.destination({"labels": [{"name": "lf-request"}]}) == "sandbox"
    assert dup.destination({}) == "sandbox"
    assert pair() == 186


@pytest.mark.parametrize("old, new", [
    ((), ("lf-destino-saly",)),
    (("lf-destino-saly",), ()),
    (("lf-destino-saly",), ("lf-destino-otro",)),
    (("lf-destino-saly",), ("lf-destino-saly", "lf-destino-otro")),
])
def test_another_destination_is_not_a_duplicate(old, new):
    assert pair(old, new) is None


@pytest.mark.parametrize("old, new", [
    (("lf-destino-saly",), ("lf-destino-saly",)),
    (("LF-Destino-saly",), ("lf-destino-saly",)),                 # GitHub ignores case
    (("lf-destino-a", "lf-destino-b"), ("LF-DESTINO-B", "lf-destino-a")),
])
def test_the_same_destination_and_screen_is_a_duplicate(old, new):
    assert pair(old, new) == 186


def test_the_destination_key():
    assert dup.destination({"labels": [{"name": "LF-Destino-Saly"}]}) == "lf-destino-saly"
    assert dup.destination({"labels": [{"name": "lf-destino-b"}, {"name": "lf-destino-a"}]}) \
        == "lf-destino-a+lf-destino-b"
    assert dup.destination({"labels": ["odd", {"name": None}]}) == "sandbox"


def test_no_registry_entry_has_another_destination():
    """Valid with any state of the registry in E1 (CHG-1153): the sandbox is the
    only destination, so an entry names it or names none. A request written for
    another destination must never land in the sandbox's registry."""
    entries = json.loads((ROOT / "pilot/registry/implemented.json").read_text())["entries"]
    assert all(entry.get("destination", "sandbox") == "sandbox" for entry in entries)
    enabled = json.loads((ROOT / "pilot/config/destinations.json").read_text())
    assert [name for name, item in enabled["destinations"].items() if item["enabled"]] == ["sandbox"]
