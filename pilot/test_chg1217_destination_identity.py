"""CHG-1217 (E1-a, owner 27/12/2026): the destination label prefix and the
destinations file live in the route's identity module.

Nothing reads them yet: E1-b adds the destinations file and E1-c the check.
No test reaches the network and none needs a token.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "pilot/config"
if str(CONFIG) not in sys.path:
    sys.path.insert(0, str(CONFIG))

import route_identity as ri  # noqa: E402
import route_identity_inventory as inv  # noqa: E402

CHECKS = inv._checks_pattern(ROOT)


def test_the_destination_constants():
    assert ri.LABEL_DESTINATION_PREFIX == "lf-destino-"
    assert ri.DESTINATIONS_FILE == "pilot/config/destinations.json"
    # A prefix, not a label of the repository: the label set does not change.
    assert not any(label.startswith(ri.LABEL_DESTINATION_PREFIX) for label in ri.LABELS)
    assert len(ri.LABELS) == 17


@pytest.mark.parametrize("labels,expected", [
    (None, []),
    ([], []),
    (["lf-request"], []),
    ([{"name": "lf-request"}, {"name": "ready-to-merge"}], []),
    ([{"name": "lf-request"}, {"name": "lf-destino-prueba"}], ["lf-destino-prueba"]),
    (["lf-destino-saly", "lf-request", "lf-destino-a"], ["lf-destino-a", "lf-destino-saly"]),
    ([{"name": "lf-destino-"}], ["lf-destino-"]),                 # malformed: still one
    ([{"name": "LF-DESTINO-x"}, {"name": " lf-destino-x"}, {"name": "lf-destinox"}], []),
    ([{"name": None}, {}, 7, {"name": ["lf-destino-x"]}], []),
])
def test_destination_labels(labels, expected):
    assert ri.destination_labels(labels) == expected


@pytest.mark.parametrize("source", [
    'l = "lf-destino-saly"\n',
    'p = "lf-destino-"\n',
    'name = f"lf-destino-{destination}"\n',
])
def test_a_new_destination_literal_outside_the_module_is_seen(source):
    """The inventory freezes the prefix like any label: a literal written by
    hand in route code is counted, so ROUTE_IDENTITY_INVENTORY_MISMATCH."""
    for path in ("pilot/orchestrator/x.py", ".github/workflows/x.yml"):
        assert inv.scan_text(path, source, CHECKS)["label"] == 1, (path, source)
    assert inv.excluded("pilot/config/route_identity.py") is not None


def test_the_inventory_is_unchanged_by_the_prefix():
    """Today no route file names the prefix: the recorded inventory stands."""
    result = subprocess.run([sys.executable, str(CONFIG / "route_identity_inventory.py"), "--check"],
                            cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0 and "ROUTE_IDENTITY_INVENTORY_OK" in result.stdout, result.stdout


def test_the_module_still_loads_alone():
    """Scripts load it by its path, without the package (python3 -I)."""
    code = ("import importlib.util as u; s=u.spec_from_file_location('ri', %r); m=u.module_from_spec(s); "
            "s.loader.exec_module(m); print(m.LABEL_DESTINATION_PREFIX, m.DESTINATIONS_FILE, "
            "m.destination_labels([{'name': 'lf-destino-x'}]))") % str(CONFIG / "route_identity.py")
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "lf-destino- pilot/config/destinations.json ['lf-destino-x']", out.stderr
