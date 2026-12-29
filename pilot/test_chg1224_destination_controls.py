"""CHG-1224 (E2-d): T7's controls for a destination other than the sandbox.

No network and no token. ``saly`` is off and the validator refuses to turn it
on, so the controls after "is it on" run here on an in-memory copy of the list
with ``saly`` on; the file never changes. The ficha is a fictitious one that
only has its code.
"""
from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pilot.orchestrator import request_destination as rd  # noqa: E402
from pilot.orchestrator import t7_pending_reconcile as r1  # noqa: E402

LABEL = "lf-destino-saly"
OFFICIAL = "SALY-LOGIN-B2B"
REPO = "paulozterra/lf-programming-sandbox"


def issue(*names, number=901):
    return {"number": number, "state": "open", "labels": [{"name": n} for n in ("lf-request", *names)]}


def event(kind="labeled", actor="owner", label=LABEL):
    return {"event": kind, "actor": {"login": actor} if actor else None, "label": {"name": label},
            "created_at": "2026-12-28T00:00:00Z"}


def tree(tmp_path, text=f"Implementa {OFFICIAL}", destination=None):
    for rel in ("pilot/config/route_identity.py", "pilot/config/destinations.json",
                "pilot/config/destinations.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tmp_path / rel)
    for folder, code in (("demo_official", OFFICIAL), ("demo_other", "SBX-DEMO")):
        path = tmp_path / "analysis/fixtures" / folder
        path.mkdir(parents=True)
        (path / "SOURCE_PIN.json").write_text(json.dumps({"fixture_id": code}))
    request = tmp_path / rd.destinations.REQUESTS_ROOT / "req-901"
    request.mkdir(parents=True)
    if text is not None:
        (request / "request.md").write_text(text)
    if destination:
        (request / "destination.json").write_text(json.dumps({
            "schema_version": "LF_REQUEST_DESTINATION_V1", "destination": destination,
            "product_repo": "paulozterra/saly-main", "product_base_sha_at_t7": "a" * 40,
            "labeled_by": "owner", "labeled_at": "2026-12-28T00:00:00Z"}))
    return tmp_path


@pytest.fixture
def saly_on(monkeypatch):
    value = copy.deepcopy(rd.destinations.load())
    value["saly"]["enabled"] = True
    monkeypatch.setattr(rd.destinations, "load", lambda *, root=None: value)


class Reads:
    def __init__(self, events=(event(),), permission="admin"):
        self.rows, self.level, self.calls = list(events), permission, []

    def events(self, number):
        self.calls.append(("events", number))
        return self.rows

    def permission(self, login):
        self.calls.append(("permission", login))
        return {"permission": self.level}


def code(root, reads, *labels):
    return rd.admission_code("req-901", issue(*(labels or (LABEL,))), root=root,
                             events=reads.events, permission=reads.permission)


# ------------------------------------------------------------------ off, as in main

@pytest.mark.parametrize("label", [LABEL, "LF-Destino-Saly"])
def test_saly_is_refused_because_it_is_off_without_any_read(tmp_path, label):
    reads = Reads()
    assert code(tree(tmp_path), reads, label) == rd.DISABLED == "DESTINO_DESHABILITADO"
    assert reads.calls == []


def test_a_request_without_label_reads_nothing(tmp_path):
    reads = Reads()
    assert rd.admission_code("req-901", issue(), root=tmp_path, events=reads.events,
                             permission=reads.permission) is None
    assert reads.calls == []


# ------------------------------------------------------------------ on (in memory only)

def test_the_listed_ficha_labelled_by_an_admin_goes_on(tmp_path, saly_on):
    reads = Reads()
    assert code(tree(tmp_path, destination="saly"), reads) is None
    assert reads.calls == [("events", 901), ("permission", "owner")]


@pytest.mark.parametrize("text", ["Modifica SBX-DEMO", "Implementa SALY-OTRA", "sin pantalla", "",
                                  f"{OFFICIAL} y SBX-DEMO", None])
def test_another_or_unresolved_ficha_is_refused_without_any_read(tmp_path, saly_on, text):
    reads = Reads()
    assert code(tree(tmp_path, text, destination="saly"), reads) == rd.FICHA
    assert reads.calls == []


def test_a_symlinked_request_is_refused(tmp_path, saly_on):
    root = tree(tmp_path, None, destination="saly")
    (tmp_path / "real.md").write_text(OFFICIAL)
    (root / rd.destinations.REQUESTS_ROOT / "req-901/request.md").symlink_to(tmp_path / "real.md")
    assert code(root, Reads()) == rd.FICHA


def test_a_request_without_its_destination_recorded_is_not_admitted(tmp_path, saly_on):
    # CHG-1225: it waits for its draft, and only when an admin put the label.
    root = tree(tmp_path)
    assert code(root, Reads()) == rd.PENDING
    assert code(root, Reads(permission="write")) == rd.NOT_ADMIN


@pytest.mark.parametrize("level", ["write", "maintain", "triage", "read", "none", None])
def test_a_label_by_someone_who_is_not_admin_is_refused(tmp_path, saly_on, level):
    assert code(tree(tmp_path, destination="saly"), Reads(permission=level)) == rd.NOT_ADMIN


@pytest.mark.parametrize("events", [
    [], [event("unlabeled")], [event(), event("unlabeled")],
    [event(actor="github-actions[bot]")], [event(actor=None)], [event(label="lf-destino-otro")]])
def test_a_label_without_a_known_human_author_is_refused(tmp_path, saly_on, events):
    reads = Reads(events)
    assert code(tree(tmp_path, destination="saly"), reads) == rd.NOT_ADMIN
    assert reads.calls == [("events", 901)]


def test_the_last_author_counts_whatever_the_case_of_the_label(tmp_path, saly_on):
    rows = [event(actor="owner"), event("unlabeled"), event(actor="other", label="LF-Destino-Saly")]
    reads = Reads(rows)
    code(tree(tmp_path, destination="saly"), reads)
    assert reads.calls[-1] == ("permission", "other")


def test_without_a_reader_the_author_is_not_trusted(tmp_path, saly_on):
    root = tree(tmp_path, destination="saly")
    assert rd.admission_code("req-901", issue(LABEL), root=root) == rd.NOT_ADMIN


# ------------------------------------------------------------------ wiring

def test_t7_reads_the_author_with_its_own_transport(tmp_path, saly_on, monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    root = tree(tmp_path, destination="saly")
    listing, calls = tmp_path / "list.txt", []
    listing.write_text("pilot/runs/req-901/request.md\n")

    def gh(args, payload=None):
        assert payload is None and "-X" not in args
        calls.append(args[-1])
        if "/events" in args[-1]:
            assert args[:2] == ["--paginate", "--slurp"]
            return [[event(actor="other")], [event("unlabeled"), event()]]
        return {"permission": "admin"} if "/collaborators/" in args[-1] else issue(LABEL)
    assert rd.t7_filter(listing, tmp_path / "blocked.txt", root=root, gh=gh) == []
    assert calls == [f"repos/{REPO}/issues/901", f"repos/{REPO}/issues/901/events?per_page=100",
                     f"repos/{REPO}/collaborators/owner/permission"]
    assert "API_CALLS:T7_DESTINATION:3" in capsys.readouterr().out


def test_the_sweep_uses_the_same_controls(tmp_path, saly_on, monkeypatch):
    root = tree(tmp_path, destination="saly")
    folder = root / rd.destinations.REQUESTS_ROOT
    (folder / "req-901/request_meta.json").write_text(json.dumps({"issue": 901}))
    # The sweep loads the module as a package: the same object as here.
    assert r1.request_destination is rd
    monkeypatch.setattr(r1, "storage_path", lambda *_a, **_k: folder)
    monkeypatch.setattr(r1, "request_state", lambda request, api, **k: (api("issues/901"), "OPEN")[1])
    monkeypatch.setattr(r1, "original_request_merge", lambda *a: "a" * 40)
    monkeypatch.setattr(r1, "_t7_history", lambda: [])
    level = {"permission": "write"}
    monkeypatch.setattr(r1.chain_lots, "api",
                        lambda path: level if path == "collaborators/owner/permission" else issue(LABEL))
    monkeypatch.setattr(r1.chain_lots, "api_list",
                        lambda path: [event()] if path == "issues/901/events" else [])
    assert r1.select(root=root) is None
    level["permission"] = "admin"
    assert r1.select(root=root) == "pilot/runs/req-901/request.md"


@pytest.mark.parametrize("value, words", [
    (rd.DISABLED, "está apagado"), (rd.FICHA, "no acepta la ficha"),
    (rd.NOT_ADMIN, "Un administrador debe quitar la etiqueta y volver a ponerla")])
def test_the_notice_explains_each_new_code(value, words, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    text = rd.body("req-901", value)
    assert words in text and rd.MARKER.search(text).groups() == ("req-901", value)
    blocked = tmp_path / "blocked.txt"
    blocked.write_text(f"req-901 {value}\n")
    posts = []

    def gh(args, payload=None):
        if args[0] == "-X":
            posts.append(payload)
            return {}
        return [[]] if "/comments" in args[-1] else issue(LABEL)
    assert rd.t7_notice(blocked, gh=gh) == 0
    assert posts == [{"body": text}, {"labels": ["lf-request-blocked"]}]
