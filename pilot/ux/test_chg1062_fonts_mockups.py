"""CHG-1062: official fonts (Inter, OFL) and prototype captures (mockups).

The ficha used here is read from a FIXED commit (CHG-1057: never the live
repository), so later fichas or specs cannot change what these tests check.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import struct
import subprocess
import zipfile
import zlib
from pathlib import Path

import pytest

from pilot.ux import mockups, official_fonts, ux_policy, visual_spec, visual_tests
from pilot.ux import spec_testing

ROOT = Path(__file__).resolve().parents[2]
PINNED = "81eeb87e53eefe013c36b16079ff3f4c4f651164"   # main with the login spec (#1430)
FIXTURE = "sbx_saly_login"
FOLDER = f"analysis/fixtures/{FIXTURE}"


def _pinned(rel: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), "show", f"{PINNED}:{rel}"], check=True,
                          capture_output=True).stdout


@pytest.fixture(scope="module")
def base_spec() -> dict:
    # CHG-1077: the pinned spec v2 is not ready under the new rule; these tests
    # are about the PR's class, so they read it as a ready spec.
    return spec_testing.as_enforceable(json.loads(_pinned(f"{FOLDER}/visual_spec.json")))


@pytest.fixture(scope="module")
def contract() -> dict:
    return json.loads(_pinned(f"{FOLDER}/screen_contract.json"))["contract"]


def _png(width: int, height: int) -> bytes:
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = b"".join(b"\x00" + b"\x00" * (width * 3) for _ in range(height))
    return (mockups.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))


def _font_asset() -> dict:
    return official_fonts.asset_row("INTER_4_1", "SBX-FONT-INTER", "Fuente de toda la pantalla")


# --- official fonts --------------------------------------------------------------

def test_registry_is_valid_and_pins_inter_with_its_license():
    fonts = official_fonts.registry()
    inter = fonts["INTER_4_1"]
    assert inter["license"] == "OFL-1.1" and inter["approval_ref"] == "CHG-1062"
    assert inter["archive"]["url"].startswith("https://github.com/rsms/inter/releases/download/v4.1/")
    assert sorted(r["role"] for r in inter["files"]) == ["FONT", "LICENSE"]
    files = official_fonts.public_files()
    assert set(files) == {"frontend/public/fonts/inter-4.1/InterVariable.woff2",
                          "frontend/public/fonts/inter-4.1/LICENSE.txt"}


def test_registry_refuses_a_font_without_license_or_from_elsewhere():
    doc = json.loads(official_fonts.REGISTRY.read_text("utf-8"))
    no_license = copy.deepcopy(doc)
    no_license["fonts"][0]["files"] = [r for r in no_license["fonts"][0]["files"] if r["role"] == "FONT"]
    assert official_fonts.validate(no_license) == ["FONT_REGISTRY_LICENSE:INTER_4_1"]
    elsewhere = copy.deepcopy(doc)
    elsewhere["fonts"][0]["archive"]["url"] = "https://example.test/Inter.zip"
    assert official_fonts.validate(elsewhere) == ["FONT_REGISTRY_INVALID"]


def _fake_font(tmp_path: Path):
    woff, lic = b"wOF2-fake-font", b"SIL OPEN FONT LICENSE (fake)"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("web/InterVariable.woff2", woff)
        zf.writestr("LICENSE.txt", lic)
        zf.writestr("web/inter.css", b"/* not taken */")
    raw = buf.getvalue()
    font = {"code": "FAKE", "approval_ref": "CHG-1062",
            "archive": {"url": "x", "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()},
            "files": [{"role": "FONT", "member": "web/InterVariable.woff2", "path": "frontend/public/fonts/f/F.woff2",
                       "bytes": len(woff), "sha256": hashlib.sha256(woff).hexdigest()},
                      {"role": "LICENSE", "member": "LICENSE.txt", "path": "frontend/public/fonts/f/LICENSE.txt",
                       "bytes": len(lic), "sha256": hashlib.sha256(lic).hexdigest()}]}
    return raw, font


def test_extract_takes_only_the_registry_members_checked_by_sha256(tmp_path):
    raw, font = _fake_font(tmp_path)
    assert sorted(official_fonts.extract(raw, font)) == ["frontend/public/fonts/f/F.woff2",
                                                         "frontend/public/fonts/f/LICENSE.txt"]
    with pytest.raises(official_fonts.FontBlocked, match="FONT_ARCHIVE_SHA256"):
        official_fonts.extract(raw + b"x", font)
    bad = copy.deepcopy(font)
    bad["archive"] = font["archive"]
    bad["files"][0]["sha256"] = "0" * 64
    with pytest.raises(official_fonts.FontBlocked, match="FONT_MEMBER_SHA256"):
        official_fonts.extract(raw, bad)


def test_spec_accepts_the_official_font_and_refuses_any_other_origin(base_spec):
    spec = copy.deepcopy(base_spec)
    spec["assets"].append(_font_asset())
    assert visual_spec.validate(spec) == []
    for change, code in [({"origin": "PROTOTYPE", "approval": "PENDING_OWNER"}, "SPEC_ASSET_FONT_NOT_OFFICIAL"),
                         ({"sha256": "1" * 64}, "SPEC_ASSET_FONT_NOT_OFFICIAL"),
                         ({"source": "OTHER_1"}, "SPEC_ASSET_FONT_SOURCE"),
                         ({"kind": "IMAGE"}, "SPEC_ASSET_FONT_NOT_OFFICIAL")]:
        bad = copy.deepcopy(base_spec)
        asset = {**_font_asset(), **change}
        if change.get("origin") == "PROTOTYPE":
            asset.pop("source")
            asset.pop("approval_ref")
        bad["assets"].append(asset)
        assert f"{code}:SBX-FONT-INTER" in visual_spec.validate(bad), change
    image = copy.deepcopy(base_spec)
    image["assets"][0]["source"] = "INTER_4_1"     # "source" only for an official font
    assert "SPEC_ASSET_FONT_NOT_OFFICIAL:" + image["assets"][0]["code"] in visual_spec.validate(image)


def test_the_registry_files_are_declared_public_files_and_nothing_else(tmp_path):
    (tmp_path / "analysis/fixtures").mkdir(parents=True)
    public = tmp_path / "frontend/public/fonts/inter-4.1"
    public.mkdir(parents=True)
    (public / "InterVariable.woff2").write_bytes(b"not the official bytes")
    assert visual_tests.undeclared_public_files(tmp_path) == [
        "VISUAL_ASSET_UNDECLARED_SHA256:frontend/public/fonts/inter-4.1/InterVariable.woff2"]
    (public / "Other.woff2").write_bytes(b"x")
    assert "VISUAL_ASSET_UNDECLARED:frontend/public/fonts/inter-4.1/Other.woff2" in \
        visual_tests.undeclared_public_files(tmp_path)


# --- mockups --------------------------------------------------------------------

def _ficha_with_mockups(tmp_path: Path, base_spec: dict, contract: dict, dsf: int = 1):
    folder = tmp_path / FOLDER
    shots = folder / "mockups"
    shots.mkdir(parents=True)
    (folder / "screen_contract.json").write_text(json.dumps({"contract": contract}), "utf-8")
    spec = copy.deepcopy(base_spec)
    rows = []
    for key in sorted(mockups.required(spec), key=str):
        viewport, theme, state, element = key
        size = next((v["width"], v["height"]) for v in spec["viewports"] if v["code"] == viewport)
        name = mockups.file_name(*key)
        (shots / name).write_bytes(_png(size[0] * dsf, size[1] * dsf))
        row = {"file": name, "viewport": viewport, "theme": theme, "state": state}
        if element:
            row["element"] = element
        rows.append(row)
    proto = contract["visual"]["prototype"]["content_sha256"]
    index = mockups.build_index(shots, spec, proto, dsf, rows)
    (shots / "index.json").write_text(mockups.index_text(index), "utf-8")
    spec["mockups"] = {"index": mockups.index_path(FIXTURE),
                       "sha256": hashlib.sha256((shots / "index.json").read_bytes()).hexdigest()}
    return spec, shots, proto


def test_required_captures_are_every_viewport_and_theme_plus_the_dialog(base_spec):
    req = mockups.required(base_spec)
    assert len(req) == 12
    assert mockups.dialog_elements(base_spec) == ["SBX-SALY-LOGIN-EL-ERROR-DIALOG"]
    assert mockups.file_name("DESKTOP", "DARK", "DIALOG_OPEN", "SBX-SALY-LOGIN-EL-ERROR-DIALOG") \
        == "desktop-dark-dialog-open-errordialog.png"


def test_a_complete_mockups_folder_is_valid(tmp_path, base_spec, contract):
    spec, shots, proto = _ficha_with_mockups(tmp_path, base_spec, contract)
    assert visual_spec.validate(spec) == []
    assert mockups.check(tmp_path, FIXTURE, spec, proto) == []


@pytest.mark.parametrize("damage, code", [
    ("stray", "MOCKUPS_FILE_NOT_IN_INDEX:notes.png"),
    ("html", "MOCKUPS_FILE_NOT_IN_INDEX:index.html"),
    ("missing", "MOCKUPS_FILE_MISSING:mobile-dark-default.png"),
    ("tampered", "MOCKUPS_FILE_SHA256:mobile-dark-default.png"),
    ("stale", "MOCKUPS_PROTOTYPE_STALE"),
    ("unreferenced", "MOCKUPS_NOT_REFERENCED_BY_SPEC"),
])
def test_check_refuses_what_is_not_the_index(tmp_path, base_spec, contract, damage, code):
    spec, shots, proto = _ficha_with_mockups(tmp_path, base_spec, contract)
    if damage == "stray":
        (shots / "notes.png").write_bytes(_png(10, 10))
    elif damage == "html":
        (shots / "index.html").write_text("<html></html>")
    elif damage == "missing":
        (shots / "mobile-dark-default.png").unlink()
    elif damage == "tampered":
        (shots / "mobile-dark-default.png").write_bytes(_png(390, 844) + b"x")
    elif damage == "stale":
        proto = "f" * 64
    elif damage == "unreferenced":
        spec.pop("mockups")
    assert f"{code}:{FIXTURE}" in mockups.check(tmp_path, FIXTURE, spec, proto)


def test_index_refuses_a_missing_capture_a_wrong_size_and_an_unknown_state(tmp_path, base_spec, contract):
    spec, shots, proto = _ficha_with_mockups(tmp_path, base_spec, contract)
    index = json.loads((shots / "index.json").read_text())
    short = copy.deepcopy(index)
    short["captures"] = [c for c in short["captures"] if c["file"] != "tablet-light-default.png"]
    assert mockups.validate_index(short, spec, proto) == ["MOCKUPS_MISSING:tablet-light-default.png"]
    wrong = copy.deepcopy(index)
    wrong["captures"][0]["width"] += 1
    assert mockups.validate_index(wrong, spec, proto) == ["MOCKUPS_SIZE:" + wrong["captures"][0]["file"]]
    state = copy.deepcopy(index)
    state["captures"][0]["state"] = "HOVER"
    assert "MOCKUPS_INDEX_INVALID" in mockups.validate_index(state, spec, proto)


def test_mockups_without_a_spec_are_refused(tmp_path, base_spec, contract):
    spec, shots, proto = _ficha_with_mockups(tmp_path, base_spec, contract)
    assert mockups.check(tmp_path, FIXTURE, None, proto) == [f"MOCKUPS_WITHOUT_SPEC:{FIXTURE}"]


def test_the_spec_reference_names_its_own_index(base_spec):
    spec = copy.deepcopy(base_spec)
    spec["mockups"] = {"index": "analysis/fixtures/other/mockups/index.json", "sha256": "a" * 64}
    assert "SPEC_MOCKUPS" in visual_spec.validate(spec)


def test_png_size_reads_the_ihdr_only_of_a_png():
    assert mockups.png_size(_png(3, 2)) == (3, 2)
    assert mockups.png_size(b"GIF89a" + b"\x00" * 40) is None


# --- policy of the routine's PR -------------------------------------------------

def test_identity_admits_the_captures_and_the_official_font_only():
    base = [f"{FOLDER}/visual_spec.json", f"{FOLDER}/visual_tests.json"]
    ok = base + [f"{FOLDER}/mockups/index.json", f"{FOLDER}/mockups/desktop-light-default.png",
                 "frontend/public/fonts/inter-4.1/InterVariable.woff2",
                 "frontend/public/fonts/inter-4.1/LICENSE.txt"]
    assert ux_policy.identity(f"lf/ux/{FIXTURE}", ok) == FIXTURE
    for extra in (f"{FOLDER}/mockups/prototype.html", f"{FOLDER}/mockups/sub/desktop-light-default.png",
                  "frontend/public/fonts/inter-4.1/Inter.woff2", "frontend/public/fonts/other/x.woff2",
                  "analysis/fixtures/sbx_saly_home/mockups/index.json"):
        with pytest.raises(ux_policy.UxPolicyBlocked, match="UX_PR_PATH_NOT_ALLOWED"):
            ux_policy.identity(f"lf/ux/{FIXTURE}", base + [extra])


def _classify(spec, base, contract):
    raw = (json.dumps(spec, indent=1, ensure_ascii=False) + "\n").encode()
    return ux_policy.classify(fixture=FIXTURE, contract=contract, head_spec_bytes=raw, base_spec=base,
                              head_suite_bytes=visual_tests.suite_text(visual_tests.generate(spec)).encode())


def test_a_pr_with_captures_or_the_font_waits_for_the_owner(base_spec, contract):
    # The pinned spec still declares the background photo as PENDING_OWNER.
    shots = copy.deepcopy(base_spec)
    shots["spec_version"] += 1
    shots["mockups"] = {"index": mockups.index_path(FIXTURE), "sha256": "b" * 64}
    out = _classify(shots, base_spec, contract)
    assert out == {"integration": "OWNER_REQUIRED", "owner_reasons": ["MAQUETAS"]}
    font = copy.deepcopy(base_spec)
    font["spec_version"] += 1
    font["assets"].append(_font_asset())
    assert _classify(font, base_spec, contract)["owner_reasons"] == ["ACTIVO_NUEVO:FONT:SBX-FONT-INTER"]
    # The same captures as main's spec: nothing new for the owner.
    again = copy.deepcopy(shots)
    again["spec_version"] += 1
    assert _classify(again, shots, contract) == {"integration": "AUTO", "owner_reasons": []}
