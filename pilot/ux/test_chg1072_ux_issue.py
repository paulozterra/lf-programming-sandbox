"""CHG-1072: the UX routine validates each issue with its own format (one
place, ux_stage_v1.json), comments and blocks instead of ending in silence,
the watchdog also covers ux-review, and a ux-request whose spec is already in
main closes. Fixed commit, never the live repository (CHG-1057)."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from pilot import pinned_repo
from pilot.ux import spec_testing
from pilot.ux import ux_issue, ux_request, ux_review_request, ux_watchdog, visual_closure

# main after #1514 and #1517: req-1426 closed with its visual ledger, the login's
# spec v2 in main and #1512 already opened by T48.
MAIN = "ead1d31354121a227f4e5aba0dbcf8c84dc459be"
FIXTURE, REQUEST = "sbx_saly_login", "req-1426"
STATE = f"pilot/runs/{REQUEST}/state.json"
FICHA = f"analysis/fixtures/{FIXTURE}"
BOT = {"login": "github-actions[bot]"}
NOW = dt.datetime(2026, 12, 19, 12, 0, tzinfo=dt.timezone.utc)
# The body of the real issue #1512, exactly as T48 opened it.
REAL_1512 = (
    "- Pedido: req-1426\n- Ficha: sbx_saly_login\n- Pantalla: SBX-SALY-LOGIN\n"
    "- Especificación visual: `9ee8a75f15f71ffb509715a3f9a4d08a4b361adb03475ebe8c36f7bbbf958c0f`\n"
    "- Prototipo (huella): `e14ab59b650a2fc583c5b816f326f0981559ead017f465c92789f41085aac71b`\n"
    "- Estado al cierre: `SIN_COMPUERTA:SOMBRA`\n\n"
    "Revisión UX después de integrar el FRONTEND (CHG-1007). La rutina UX mide la página integrada y la "
    "compara en privado con el prototipo; publica aquí **solo el informe de diferencias** "
    "(`ux_review.markdown`). Lo que falte entra a la siguiente versión de la ficha. La auditoría mira "
    "reglas y comportamiento; esta revisión, solo los requisitos visuales:\n\n"
    "- `SBX-SALY-LOGIN-VR-LAYOUT`: 46 criterios, SIN_COMPUERTA:SOMBRA\n"
    "- `SBX-SALY-LOGIN-VR-BRAND`: 91 criterios, SIN_COMPUERTA:SOMBRA\n"
    "- `SBX-SALY-LOGIN-VR-TYPE`: 72 criterios, SIN_COMPUERTA:SOMBRA\n"
    "- `SBX-SALY-LOGIN-VR-CONTROLS`: 426 criterios, SIN_COMPUERTA:SOMBRA\n"
    "- `SBX-SALY-LOGIN-VR-LINKS`: 150 criterios, SIN_COMPUERTA:SOMBRA\n"
    "- `SBX-SALY-LOGIN-VR-DIALOG`: 54 criterios, SIN_COMPUERTA:SOMBRA\n")
PROTO_SHA = "e14ab59b650a2fc583c5b816f326f0981559ead017f465c92789f41085aac71b"


@pytest.fixture(scope="module")
def root(tmp_path_factory) -> Path:
    """The pieces of main the validator reads: req-1426's state and the login ficha."""
    out = tmp_path_factory.mktemp("main")
    for path in [STATE, f"{FICHA}/screen_contract.json", f"{FICHA}/visual_spec.json"]:
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        (out / path).write_bytes(pinned_repo.show(path, MAIN))
    # CHG-1077: the pinned spec v2 is not ready under the new rule; these tests
    # are about the issue's answer, so they read it as a ready spec.
    spec = spec_testing.as_enforceable(json.loads((out / FICHA / "visual_spec.json").read_text("utf-8")))
    (out / FICHA / "visual_spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", "utf-8")
    return out


@pytest.fixture(scope="module")
def ledger(root) -> dict:
    return visual_closure.from_state(json.loads((root / STATE).read_text("utf-8")))


def _review(number=1512, body=REAL_1512, **extra) -> dict:
    return {"number": number, "state": "open", "user": BOT, "title": "UX_REVIEW: sbx_saly_login (req-1426)",
            "labels": [{"name": "ux-review"}], "body": body, "created_at": "2026-12-19T00:37:42Z", **extra}


def _request(number=1428, sha=PROTO_SHA, **extra) -> dict:
    body = (f"- Pedido: `req-1400`\n- Ficha: `{FIXTURE}`\n- Pantalla: `SBX-SALY-LOGIN`\n"
            f"- Huella del prototipo: `{sha}`\n")
    return {"number": number, "state": "open", "user": BOT, "title": "UX_REQUEST: sbx_saly_login",
            "labels": [{"name": "ux-request"}], "body": body, "created_at": "2026-12-17T06:00:50Z", **extra}


# --- one format, two openers, two validators ---------------------------------------

def test_t48_opens_exactly_the_real_review_and_it_validates(root, ledger):
    """Parity: what T48 writes (title, label, body) is the real #1512, and the
    validator accepts it; the old check (ux-request format) never could."""
    cfg = ux_request.config()
    assert ledger["review"]["issue_title"] == "UX_REVIEW: sbx_saly_login (req-1426)"
    assert ux_review_request.body(ledger) == REAL_1512 and ux_review_request.REVIEW_LABEL == "ux-review"
    issue = _review()
    assert ux_request.verify_review_issue(ux_issue._Rows([issue]), REQUEST, FIXTURE, cfg) == 1512
    assert ux_issue.check(issue, [issue], cfg, root) == "UX_ISSUE_OK:ux-review:req-1426:sbx_saly_login"
    with pytest.raises(ux_request.UxBlocked, match="UX_REQUEST_UNVERIFIED"):
        ux_request.verify_issue(ux_issue._Rows([issue]), REQUEST, FIXTURE, cfg)


def test_ux_request_format_is_byte_identical_and_still_validates(root):
    """Rule 8: the ux-request lines are the same bytes as before CHG-1072 and
    verify_issue (Policy C) accepts and rejects exactly as before."""
    cfg = ux_request.config()
    assert ux_request.render(cfg, "issue", "request_line", request="req-1400") == "- Pedido: `req-1400`"
    assert ux_request.render(cfg, "issue", "fixture_line", fixture=FIXTURE) == "- Ficha: `sbx_saly_login`"
    assert ux_request.title(cfg, "issue", fixture=FIXTURE) == "UX_REQUEST: sbx_saly_login"
    issue = _request(sha="c" * 64)
    assert ux_request.verify_issue(ux_issue._Rows([issue]), "req-1400", FIXTURE, cfg) == 1428
    assert ux_issue.check(issue, [issue], cfg, root) == "UX_ISSUE_OK:ux-request:req-1400:sbx_saly_login"
    for bad in ({**issue, "user": {"login": "someone"}}, {**issue, "body": "x"}, {**issue, "title": "x"}):
        with pytest.raises(ux_request.UxBlocked, match="UX_REQUEST_UNVERIFIED"):
            ux_request.verify_issue(ux_issue._Rows([bad]), "req-1400", FIXTURE, cfg)
    with pytest.raises(ux_request.UxBlocked, match="UX_REVIEW_UNVERIFIED"):
        ux_request.verify_review_issue(ux_issue._Rows([issue]), "req-1400", FIXTURE, cfg)


def test_the_formats_live_only_in_the_config():
    """No opener or validator writes the issue format by hand any more."""
    for name in ("ux_request.py", "ux_review_request.py", "visual_closure.py", "ux_issue.py", "ux_watchdog.py"):
        source = (Path(ux_request.__file__).with_name(name)).read_text("utf-8")
        for literal in ('"- Pedido:', 'f"- Pedido', '"- Ficha:', '"UX_REVIEW: ', '"ux-review"'):
            assert literal not in source, (name, literal)
    cfg = json.loads(Path(ux_request.CONFIG).read_text("utf-8"))
    assert cfg["review_issue"] == {"label": "ux-review", "title": "UX_REVIEW: {fixture} ({request})",
                                   "request_line": "- Pedido: {request}", "fixture_line": "- Ficha: {fixture}"}
    broken = dict(cfg, review_issue={"label": "ux-review"})
    path = Path(pinned_repo.ROOT) / ".pytest-chg1072.json"
    try:
        path.write_text(json.dumps(broken), "utf-8")
        with pytest.raises(ux_request.UxBlocked, match="UX_STAGE_CONFIG_INVALID"):
            ux_request.config(path)
    finally:
        path.unlink(missing_ok=True)


# --- every way an issue is not recognised has its own reason -----------------------

@pytest.mark.parametrize("change,reason", [
    ({"state": "closed"}, "STATE"),
    ({"pull_request": {"url": "x"}}, "STATE"),
    ({"user": {"login": "someone"}}, "AUTHOR"),
    ({"labels": []}, "LABEL"),
    ({"labels": [{"name": "ux-review"}, {"name": "ux-request"}]}, "LABEL"),
    ({"title": "UX_REVIEW: sbx_saly_login"}, "TITLE"),
    ({"body": "- Pedido: `req-1426`\n- Ficha: `sbx_saly_login`"}, "BODY"),
    ({"body": REAL_1512.replace("- Pedido: req-1426", "- Pedido: req-1427")}, "MISMATCH"),
    ({"title": "UX_REVIEW: sbx_saly_login (req-1427)",
      "body": REAL_1512.replace("- Pedido: req-1426", "- Pedido: req-1427")}, "LEDGER"),
])
def test_each_problem_has_its_reason(root, change, reason):
    issue = _review(**change)
    with pytest.raises(ux_issue.Unverified) as exc:
        ux_issue.check(issue, [issue], ux_request.config(), root)
    assert str(exc.value) == f"UX_ISSUE_UNVERIFIED:{reason}"


def test_two_open_reviews_of_the_same_request_are_a_duplicate(root):
    one, two = _review(), _review(number=1600)
    with pytest.raises(ux_issue.Unverified, match="DUPLICATE"):
        ux_issue.check(one, [one, two], ux_request.config(), root)


# --- closure of a ux-request whose spec is already in main -------------------------

def test_a_request_answered_in_main_is_satisfied_only_for_its_fingerprint(root):
    cfg = ux_request.config()
    issue = _request()
    line = ux_issue.check(issue, [issue], cfg, root)
    assert line.startswith("UX_REQUEST_SATISFIED:sbx_saly_login:") and len(line.rsplit(":", 1)[1]) == 64
    moved = _request(sha="d" * 64)   # the prototype changed since: still work to do
    assert ux_issue.check(moved, [moved], cfg, root).startswith("UX_ISSUE_OK:ux-request:")


class FakeGitHub:
    def __init__(self, issues):
        self.issues = {x["number"]: x for x in issues}
        self.comments: dict[int, list] = {}
        self.writes: list[tuple] = []
        self.reads: list[str] = []

    def __call__(self, args, payload=None):
        path = args[-1]
        if args[0] == "-X":
            self.writes.append((args[1], path, payload))
            if path.endswith("/comments"):
                self.comments.setdefault(int(path.split("/")[-2]), []).append({"body": payload["body"],
                                                                               "user": BOT})
            return {}
        self.reads.append(path)
        if "/comments?" in path:
            return [self.comments.get(int(path.split("/")[-2]), [])]
        if "pulls?state=open" in path:
            return [[]]
        if "issues?state=open" in path:
            label = path.split("labels=")[1].split("&")[0]
            rows = [x for x in self.issues.values() if any(lb["name"] == label for lb in x["labels"])]
            return [rows] if "--slurp" in args else rows
        return self.issues.get(int(path.rsplit("/", 1)[-1]))


def test_mark_never_ends_in_silence(root):
    cfg = ux_request.config()
    bad = _review(number=1700, title="UX_REVIEW: x")
    gh = FakeGitHub([bad, _review(), _request()])
    assert ux_issue.run("o/r", 1700, mark=True, gh=gh, root=root, cfg=cfg) == "UX_ISSUE_UNVERIFIED:TITLE"
    assert ux_issue.run("o/r", 1700, mark=True, gh=gh, root=root, cfg=cfg) == "UX_ISSUE_UNVERIFIED:TITLE"
    assert len(gh.comments[1700]) == 1 and "UX_ISSUE_UNVERIFIED:TITLE" in gh.comments[1700][0]["body"]
    assert ("POST", "repos/o/r/issues/1700/labels", {"labels": ["ux-blocked"]}) in gh.writes
    gh.writes.clear()
    assert ux_issue.run("o/r", 1512, mark=True, gh=gh, root=root, cfg=cfg).startswith("UX_ISSUE_OK:ux-review")
    assert gh.writes == []   # a valid issue: the routine works it, nothing is written here
    assert ux_issue.run("o/r", 1428, mark=True, gh=gh, root=root, cfg=cfg).startswith("UX_REQUEST_SATISFIED")
    assert ("PATCH", "repos/o/r/issues/1428", {"state": "closed", "state_reason": "completed"}) in gh.writes
    assert "UX_REQUEST_SATISFIED" in gh.comments[1428][0]["body"]


def test_main_prints_the_line_and_its_api_calls(monkeypatch, capsys, root):
    gh = FakeGitHub([_review()])
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(ux_issue, "_gh", gh)
    assert ux_issue.main(["--number", "1512", "--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "UX_ISSUE_OK:ux-review:req-1426:sbx_saly_login" in out and "API_CALLS:UX_ISSUE:2" in out


# --- the watchdog also covers ux-review --------------------------------------------

def _aged(issue: dict, hours: float) -> dict:
    return {**issue, "created_at": (NOW - dt.timedelta(hours=hours)).isoformat().replace("+00:00", "Z")}


def test_watchdog_alerts_a_silent_review_once_only_on_itself(root):
    gh = FakeGitHub([_aged(_review(), 7)])
    assert ux_watchdog.sweep("o/r", NOW, gh, root=root) == ["1512:UX_RUTINA_SIN_RESPUESTA"]
    assert ux_watchdog.sweep("o/r", NOW, gh, root=root) == ["1512:UX_RUTINA_SIN_RESPUESTA"]
    assert list(gh.comments) == [1512] and len(gh.comments[1512]) == 1
    assert "la revisión UX #1512" in gh.comments[1512][0]["body"]
    assert not any("pulls" not in r and r.startswith("repos/o/r/issues/1426") for r in gh.reads)


def test_watchdog_quiet_cases_and_the_satisfied_request(root):
    cases = [_aged(_review(), 2), _aged(_review(number=1513, labels=[{"name": "ux-review"},
                                                                       {"name": "ux-working"}]), 9),
             _aged(_request(), 9)]
    gh = FakeGitHub(cases)
    assert ux_watchdog.sweep("o/r", NOW, gh, root=root) == ["1428:UX_REQUEST_SATISFIED", "1512:UX_WATCHDOG_OK",
                                                            "1513:UX_WATCHDOG_OK"]
    assert gh.comments == {}


def test_the_routine_validates_by_label_and_never_ends_silently():
    text = (Path(ux_request.__file__).with_name("RUTINA_UX.md")).read_text("utf-8")
    for needle in ("python3 -m pilot.ux.ux_issue --number", "UX_ISSUE_UNVERIFIED", "UX_REQUEST_SATISFIED",
                   "REQUEST_CLOSED", "CHG-1072"):
        assert needle in text, needle
