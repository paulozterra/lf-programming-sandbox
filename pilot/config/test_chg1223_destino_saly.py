"""CHG-1223 (E2-c, owner 28/12/2026; ficha changed by the owner at 14:25): the
``saly`` destination, off, accepting only the ficha ``SALY-LOGIN-B2B``.

``saly`` is born with ``enabled: false`` and its list of fichas names only
``SALY-LOGIN-B2B`` (the official ficha ``saly_login_b2b``). That ficha's folder
does not exist yet: the configuration validates without it, and no test creates
it in the repository (the passing case uses a temporary fictitious ficha in a
temporary tree, with nothing but its ``fixture_id``). ``SBX-SALY-LOGIN`` and
``SBX-SALY-HOME`` stay the sandbox's and are refused in ``saly``. The sandbox
behaves as today. Runs offline, without a token.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "pilot/config"
for path in (str(ROOT), str(CONFIG)):
    if path not in sys.path:
        sys.path.insert(0, path)

import destinations as dst  # noqa: E402
import route_identity as ri  # noqa: E402
from analysis.host import request_catalog  # noqa: E402
from pilot.config import project_config as pc  # noqa: E402

FILE = json.loads((CONFIG / "destinations.json").read_text("utf-8"))
SALY = {"repo": "paulozterra/saly-main", "project": "saly", "mode": "remote",
        "label": "lf-destino-saly", "enabled": False,
        "registry_path": "pilot/registry/destinations/saly/implemented.json",
        "fichas": ["SALY-LOGIN-B2B"]}
OFFICIAL = "SALY-LOGIN-B2B"
OFFICIAL_FOLDER = "saly_login_b2b"


def _root(tmp_path, value):
    target = tmp_path / ri.DESTINATIONS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value), "utf-8")
    return tmp_path


def _saly(**fields):
    value = json.loads(json.dumps(FILE))
    value["destinations"]["saly"].update(fields)
    return value


def test_saly_is_listed_off_with_only_the_official_ficha():
    loaded = dst.load()
    assert set(loaded) == {"sandbox", "saly"}
    assert loaded["saly"] == SALY
    assert loaded["sandbox"]["fichas"] is None


def test_saly_stays_off_everywhere():
    assert dst.enabled_projects() == frozenset({"sandbox"})
    assert dst.label_destination("lf-destino-saly") is None
    assert pc.active_project() == "sandbox"


def test_the_official_ficha_does_not_exist_and_the_file_still_validates():
    assert not (ROOT / "analysis/fixtures" / OFFICIAL_FOLDER).exists()
    assert OFFICIAL not in request_catalog.catalogue(ROOT)
    assert not (ROOT / SALY["registry_path"]).exists()
    dst.validate(FILE)


def test_the_remote_project_has_a_valid_profile_in_the_repo():
    for name, item in dst.load().items():
        if name != dst.SANDBOX:
            assert pc.load(item["project"])["project_id"] == item["project"]


@pytest.mark.parametrize("request_text,code", [("implementa SBX-SALY-HOME", "SBX-SALY-HOME"),
                                               ("modifica SBX-SALY-LOGIN", "SBX-SALY-LOGIN")])
def test_the_sandbox_fichas_are_refused_in_saly(request_text, code):
    resolved, _ = request_catalog.resolve(ROOT, request_text.encode())
    assert resolved == code
    with pytest.raises(dst.DestinationError, match="^DESTINO_FICHA_NO_HABILITADA$"):
        dst.check_ficha("saly", resolved)
    dst.check_ficha("sandbox", resolved)


def test_the_official_ficha_passes_with_a_temporary_fictitious_one(tmp_path):
    tree = tmp_path / "tree"
    fixtures = tree / "analysis/fixtures"
    for name in ("sbx_saly_login", "sbx_saly_home"):
        (fixtures / name).mkdir(parents=True)
        shutil.copy2(ROOT / "analysis/fixtures" / name / "SOURCE_PIN.json", fixtures / name / "SOURCE_PIN.json")
    # Fictitious: only its code, no text of the official ficha.
    (fixtures / OFFICIAL_FOLDER).mkdir()
    (fixtures / OFFICIAL_FOLDER / "SOURCE_PIN.json").write_text(json.dumps({"fixture_id": OFFICIAL}))
    resolved, folder = request_catalog.resolve(tree, ("implementa " + OFFICIAL).encode())
    assert (resolved, folder.name) == (OFFICIAL, OFFICIAL_FOLDER)
    dst.check_ficha("saly", resolved)
    dst.check_ficha("sandbox", resolved)
    # The fictitious ficha does not change how the sandbox's codes resolve.
    assert request_catalog.resolve(tree, b"modifica SBX-SALY-LOGIN")[0] == "SBX-SALY-LOGIN"
    assert request_catalog.resolve(tree, b"implementa SBX-SALY-HOME")[0] == "SBX-SALY-HOME"
    assert not (ROOT / "analysis/fixtures" / OFFICIAL_FOLDER).exists()


def test_the_sandbox_accepts_every_ficha_as_today():
    for code in request_catalog.catalogue(ROOT):
        dst.check_ficha("sandbox", code)


@pytest.mark.parametrize("destination,code,error", [
    ("saly", "SALY-LOGIN", "DESTINO_FICHA_NO_HABILITADA"),
    ("saly", "SALY-LOGIN-B2B-X", "DESTINO_FICHA_NO_HABILITADA"),
    ("saly", "saly-login-b2b", "DESTINO_FICHA_NO_HABILITADA"),
    ("saly", "saly_login_b2b", "DESTINO_FICHA_NO_HABILITADA"),
    ("saly", "", "DESTINO_FICHA_NO_HABILITADA"),
    ("saly", None, "DESTINO_FICHA_NO_HABILITADA"),
    ("sandbox", "not a code", "DESTINO_FICHA_NO_HABILITADA"),
    ("prueba", OFFICIAL, "DESTINO_DESCONOCIDO"),
    ("Saly", OFFICIAL, "DESTINO_DESCONOCIDO"),
    (None, OFFICIAL, "DESTINO_DESCONOCIDO"),
])
def test_the_control_codes(destination, code, error):
    with pytest.raises(dst.DestinationError, match="^" + error + "$"):
        dst.check_ficha(destination, code)


def _two(**fields):
    value = json.loads(json.dumps(FILE))
    value["destinations"]["otro"] = dict(SALY, repo="paulozterra/otro", project="otro",
                                         label="lf-destino-otro",
                                         registry_path="pilot/registry/destinations/otro/implemented.json")
    value["destinations"]["otro"].update(fields)
    return value


@pytest.mark.parametrize("value", [
    _saly(enabled=True), _saly(enabled=None), _saly(mode="in_repo"), _saly(mode="x"),
    _saly(repo=ri.ROUTE_REPO), _saly(repo=ri.ROUTE_REPO.upper()), _saly(repo="saly-main"),
    _saly(repo="https://github.com/paulozterra/saly-main"), _saly(repo=""),
    _saly(project="sandbox"), _saly(project="Saly"), _saly(project=""),
    _saly(label=None), _saly(label="lf-destino-otro"), _saly(label="LF-Destino-saly"),
    _saly(registry_path="pilot/registry/implemented.json"),
    _saly(registry_path="pilot/registry/destinations/otro/implemented.json"),
    _saly(fichas=None), _saly(fichas=[]), _saly(fichas=[OFFICIAL, OFFICIAL]),
    _saly(fichas=["saly_login_b2b"]), _saly(fichas=[OFFICIAL.lower()]), _saly(fichas=OFFICIAL),
    _saly(fichas=["X-" + str(n) for n in range(65)]),
    _two(repo="paulozterra/saly-main"), _two(project="saly"),
])
def test_an_invalid_remote_destination_is_rejected(value, tmp_path):
    with pytest.raises(dst.DestinationError, match="^DESTINATIONS_INVALID$"):
        dst.load(root=_root(tmp_path, value))


def test_an_extra_or_missing_key_is_rejected(tmp_path):
    for value in (_saly(extra=1),):
        with pytest.raises(dst.DestinationError, match="^DESTINATIONS_INVALID$"):
            dst.load(root=_root(tmp_path / "extra", value))
    value = json.loads(json.dumps(FILE))
    del value["destinations"]["saly"]["fichas"]
    with pytest.raises(dst.DestinationError, match="^DESTINATIONS_INVALID$"):
        dst.load(root=_root(tmp_path / "missing", value))


def test_a_request_naming_saly_is_still_incoherent(tmp_path):
    root = _root(tmp_path, FILE)
    folder = root / "pilot/runs/req-7"
    folder.mkdir(parents=True)
    (folder / "destination.json").write_text(json.dumps({
        "schema_version": "LF_REQUEST_DESTINATION_V1", "destination": "saly",
        "product_repo": "paulozterra/saly-main", "product_base_sha_at_t7": "a" * 40,
        "labeled_by": "paulozterra", "labeled_at": "2026-12-28T00:00:00Z"}))
    with pytest.raises(dst.DestinationError, match="^REGISTRO_DESTINO_INCOHERENTE$"):
        dst.request_destination("req-7", root=root)
