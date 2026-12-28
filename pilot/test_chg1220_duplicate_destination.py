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


# ------------------------------------------------------------------ CP3.6 hold notice

from pilot.orchestrator import request_destination as rd     # noqa: E402

BOT = {"login": "github-actions[bot]"}


def hold_issue(*names):
    return {"number": 901, "state": "open", "labels": [{"name": n} for n in ("lf-request", *names)]}


class Hub:
    def __init__(self, comments=()):
        self.comments, self.reads, self.writes = list(comments), 0, []

    def read(self, number):
        assert number == 901
        self.reads += 1
        return list(self.comments)

    def comment(self, number, text):
        self.writes.append(("comment", text))
        self.comments.append({"user": BOT, "body": text})

    def label(self, number, name):
        self.writes.append(("label", name))


def notice(hub, issue, code):
    return rd.cp36_notice("req-901", issue, code, comments=hub.read, comment=hub.comment,
                          add_label=hub.label)


@pytest.mark.parametrize("code", [rd.CHANGED, rd.INCOHERENT, rd.INVALID])
def test_each_cp36_hold_code_is_explained_once_with_its_marker(code, capsys):
    hub = Hub()
    assert notice(hub, hold_issue("lf-destino-saly"), code) == "DESTINATION_NOTICE_POSTED"
    text = hub.writes[0][1]
    assert text.startswith(rd.hold_marker("req-901", code)) and f"`{code}`" in text
    assert "no se crean ramas, reclamos ni intentos" in text
    assert hub.writes[1] == ("label", "lf-request-blocked")
    assert "API_CALLS:CP36_DESTINATION_NOTICE:3" in capsys.readouterr().out
    # The following sweeps read the issue request_state already has: 0 calls.
    for _ in range(3):
        assert notice(hub, hold_issue("lf-destino-saly", "lf-request-blocked"), code) == \
            "DESTINATION_NOTICE_ALREADY_FLAGGED"
    assert hub.reads == 1 and len(hub.writes) == 2
    assert capsys.readouterr().out.count("API_CALLS:CP36_DESTINATION_NOTICE:0") == 3


def test_how_to_go_on_is_said_for_each_code():
    assert "Quita la etiqueta" in rd.hold_body("req-901", rd.CHANGED)
    assert "Lo revisa el owner" in rd.hold_body("req-901", rd.INCOHERENT)
    assert "Se corrige por PR" in rd.hold_body("req-901", rd.INVALID)


def test_a_removed_blocked_label_is_put_back_without_a_second_comment():
    hub = Hub([{"user": BOT, "body": rd.hold_marker("req-901", rd.CHANGED) + "\nantes"}])
    assert notice(hub, hold_issue("lf-destino-saly"), rd.CHANGED) == "DESTINATION_NOTICE_LABELLED"
    assert hub.writes == [("label", "lf-request-blocked")]


def test_a_forged_marker_or_another_code_does_not_count():
    forged = {"user": {"login": "someone"}, "body": rd.hold_marker("req-901", rd.CHANGED)}
    other = {"user": BOT, "body": rd.hold_marker("req-901", rd.INVALID)}
    hub = Hub([forged, other])
    assert notice(hub, hold_issue("lf-destino-saly"), rd.CHANGED) == "DESTINATION_NOTICE_POSTED"


def test_the_hold_marker_never_releases_a_t7_block():
    body = rd.hold_body("req-901", rd.CHANGED)
    assert rd.released_after([{"user": BOT, "body": body, "created_at": "2026-12-28T10:00:00Z"}],
                             "req-901") == ""


def test_other_codes_or_no_issue_write_nothing():
    hub = Hub()
    assert notice(hub, hold_issue("lf-destino-saly"), rd.UNKNOWN) == "DESTINATION_NOTICE_SKIPPED"
    assert notice(hub, None, rd.CHANGED) == "DESTINATION_NOTICE_SKIPPED"
    assert hub.reads == 0 and hub.writes == []


def test_a_failed_notice_keeps_the_hold(monkeypatch):
    from pilot.orchestrator import chain_lots
    monkeypatch.setattr(chain_lots, "lifecycle_api", lambda path: hold_issue("lf-destino-saly"))
    monkeypatch.setattr(chain_lots, "request_state", lambda request, api, **k: (api("issues/901"), "OPEN")[1])

    def broken(path):
        raise OSError("network")
    monkeypatch.setattr(chain_lots, "api_list", broken)
    monkeypatch.setattr(chain_lots, "completed_lots", lambda *a, **k: pytest.fail("went past the hold"))
    out = chain_lots.process_one_plan("req-901", {"lots": []}, {}, {}, "a" * 40, "TRAIN", True, False,
                                      None, [])
    assert out == [{"request": "req-901", "status": "DESTINATION_HOLD", "reason_code": rd.CHANGED,
                    "notice": "DESTINATION_NOTICE_FAILED"}]
