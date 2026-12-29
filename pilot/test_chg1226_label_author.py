"""CHG-1226: who put the destination label, through an app or when GitHub fails.

No network and no token. ``saly`` is on only in an in-memory copy of the list.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pilot"))

from pilot.orchestrator import request_destination as rd  # noqa: E402
from pilot.orchestrator import t7_pending_reconcile as r1  # noqa: E402
from test_chg1224_destination_controls import (  # noqa: E402,F401
    LABEL, REPO, Reads, code, event, issue, saly_on, tree)

APP = {"performed_via_github_app": {"slug": "claude"}}
FAILURES = [RuntimeError("DESTINATION_GATE_GITHUB_FAILED"), ValueError("GITHUB_TRANSITORIO:API"),
            OSError("x"), subprocess.TimeoutExpired("gh", 60)]


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(rd, "WAITS", (0, 0))     # CHG-1227: the tries, without the seconds


def test_a_label_put_through_an_app_is_not_the_admins(tmp_path, saly_on):
    reads = Reads([{**event(), **APP}])
    assert code(tree(tmp_path, destination="saly"), reads) == rd.NOT_ADMIN
    assert reads.calls == [("events", 901)]


def test_the_last_event_decides_app_or_person(tmp_path, saly_on):
    root = tree(tmp_path, destination="saly")
    person = {**event(), "performed_via_github_app": None}
    assert code(root, Reads([{**event(), **APP}, event("unlabeled"), person])) is None
    assert code(root, Reads([person, event("unlabeled"), {**event(), **APP}])) == rd.NOT_ADMIN


@pytest.mark.parametrize("failure", FAILURES, ids=lambda x: type(x).__name__)
@pytest.mark.parametrize("where", ["/events", "/permission"])
def test_t7_refuses_only_the_request_it_could_not_check(tmp_path, saly_on, monkeypatch, failure, where):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    root = tree(tmp_path, destination="saly")
    listing, blocked = tmp_path / "list.txt", tmp_path / "blocked.txt"
    listing.write_text("pilot/runs/req-901/request.md\npilot/runs/req-902/request.md\n")

    def gh(args, payload=None):
        if where in args[-1]:
            raise failure
        if "/events" in args[-1]:
            return [[event()]]
        return issue(LABEL) if args[-1].endswith("/901") else issue(number=902)
    assert rd.t7_filter(listing, blocked, root=root, gh=gh) == ["req-901 DESTINO_AUTOR_NO_COMPROBADO"]
    assert listing.read_text() == "pilot/runs/req-902/request.md\n"


def test_the_sweep_goes_on_and_takes_the_request_when_github_answers(tmp_path, saly_on, monkeypatch):
    root = tree(tmp_path, destination="saly")
    folder = root / "pilot/runs"
    (folder / "req-902").mkdir()
    (folder / "req-902/request.md").write_text("Implementa SBX-DEMO")
    for name in ("req-901", "req-902"):
        (folder / name / "request_meta.json").write_text(json.dumps({"issue": int(name[4:])}))
    down = {"value": True}

    def api_list(path):
        if path == "issues/901/events":
            if down["value"]:
                raise ValueError("GITHUB_TRANSITORIO:API")
            return [event()]
        return []
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: folder)
    monkeypatch.setattr(r1, "request_state",
                        lambda request, api, **k: (api("issues/" + request[4:]), "OPEN")[1])
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: "a" * 40)
    monkeypatch.setattr(r1, "_t7_history", lambda: [])
    monkeypatch.setattr(r1.chain_lots, "api", lambda path: (
        {"permission": "admin"} if path.startswith("collaborators/")
        else issue(LABEL) if path == "issues/901" else issue(number=902)))
    monkeypatch.setattr(r1.chain_lots, "api_list", api_list)
    assert r1.select(root=root) == "pilot/runs/req-902/request.md"
    down["value"] = False
    assert r1.select(root=root) == "pilot/runs/req-901/request.md"


def test_without_a_destination_label_nothing_is_read(tmp_path):
    def fail(*_a):
        raise AssertionError("read")
    assert rd.admission_code("req-901", issue(), root=tmp_path, events=fail, permission=fail) is None


def test_the_notices_say_what_to_do():
    assert "a través de una app no cuenta" in rd.body("req-901", rd.NOT_ADMIN)
    text = rd.body("req-901", rd.UNREAD)
    assert "No hay que hacer nada" in text and "Quita la etiqueta" not in text
    assert rd.UNREAD in rd.CODES
    assert rd.UNREAD in (ROOT / "pilot/ekb/route_error_catalog.json").read_text("utf-8")
