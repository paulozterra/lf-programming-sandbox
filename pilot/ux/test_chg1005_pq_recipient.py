"""CHG-1005: the prototype store's post-quantum recipient (age1pq1...), the
pinned age and the plaintext checks of ``verify``. Offline; the roundtrip
needs age >= 1.3 and uses a throwaway key in tmp_path only."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pilot.ux import prototype_store as ps  # noqa: E402

FIX = ROOT / "pilot/ux/fixtures/synthetic_saly_login"
LIVE = (ROOT / ps.RECIPIENT).read_text("utf-8")
PIN = ps.age_pin()


def _flip(text: str, index: int) -> str:
    c = text[index]
    other = next(x for x in ps.BECH32_CHARSET if x != c)
    return text[:index] + other + text[index + 1:]


def _bech32_encode(hrp: str, payload: bytes) -> str:
    acc, bits, data = 0, 0, []
    for b in payload:
        acc = acc << 8 | b
        bits += 8
        while bits >= 5:
            bits -= 5
            data.append(acc >> bits & 31)
    if bits:
        data.append(acc << (5 - bits) & 31)
    expanded = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    poly = ps._bech32_polymod(expanded + data + [0] * 6) ^ 1
    check = [(poly >> 5 * (5 - i)) & 31 for i in range(6)]
    return hrp + "1" + "".join(ps.BECH32_CHARSET[d] for d in data + check)


# --- the owner's recipient ------------------------------------------------------------

def test_live_recipient_is_the_owners_post_quantum_key():
    assert LIVE.endswith("\n") and LIVE.count("\n") == 1
    line = LIVE.strip()
    assert line.startswith("age1pq1") and ps.recipient_problem(LIVE) is None
    hrp, payload = ps.bech32_decode(line)
    assert hrp == "age1pq"
    # ML-KEM-768 encapsulation key (1184 bytes) + X25519 (32): informative only,
    # the check itself never relies on a fixed length.
    assert len(payload) == 1216
    assert ps.recipient(ROOT) == ROOT / ps.RECIPIENT
    assert hashlib.sha256(LIVE.encode()).hexdigest() == \
        "0956f8a9c2d210d5b9295e7d85fcc1562268800b71fab2fbd101a2b470ce1473"


def test_validation_is_prefix_and_bech32_not_length():
    line = LIVE.strip()
    # any length is fine while the bech32 checksum holds
    for size in (1, 32, 1216, 4000):
        assert ps.recipient_problem(_bech32_encode("age1pq", bytes(range(256)) * (size // 256) + bytes(size % 256))) \
            is None
    # a single changed character, anywhere, breaks the checksum
    for index in (7, 100, len(line) // 2, len(line) - 1):
        assert ps.recipient_problem(_flip(line, index)) == "PROTOTYPE_RECIPIENT_BAD_BECH32"
    assert ps.recipient_problem(line[:-1]) == "PROTOTYPE_RECIPIENT_BAD_BECH32"           # truncated
    assert ps.recipient_problem(line + "q") == "PROTOTYPE_RECIPIENT_BAD_BECH32"          # extended
    assert ps.recipient_problem(line.upper()) == "PROTOTYPE_RECIPIENT_NOT_AGE"           # not lowercase
    assert ps.recipient_problem(line.replace("q", "b", 1)[:7] + line[7:]) is not None    # 'b' not in charset
    assert ps.recipient_problem("age1pq1" + "q" * 10) == "PROTOTYPE_RECIPIENT_BAD_BECH32"
    assert ps.recipient_problem(_bech32_encode("age1pz", b"x" * 40)) == "PROTOTYPE_RECIPIENT_NOT_POST_QUANTUM"
    assert ps.recipient_problem(_bech32_encode("age1pq", b"")) == "PROTOTYPE_RECIPIENT_BAD_BECH32"


def test_classic_secret_and_extra_lines_are_refused():
    classic = _bech32_encode("age", b"\x01" * 32)
    assert classic.startswith("age1") and ps.bech32_decode(classic)[0] == "age"
    assert ps.recipient_problem(classic) == "PROTOTYPE_RECIPIENT_NOT_POST_QUANTUM"
    assert ps.recipient_problem("AGE-SECRET-KEY-PQ-1QQQQ") == "PROTOTYPE_RECIPIENT_IS_A_SECRET_KEY"
    assert ps.recipient_problem("AGE-SECRET-KEY-1QQQQ") == "PROTOTYPE_RECIPIENT_IS_A_SECRET_KEY"
    assert ps.recipient_problem(LIVE + LIVE) == "PROTOTYPE_RECIPIENT_NOT_ONE_LINE"
    assert ps.recipient_problem("") == "PROTOTYPE_RECIPIENT_NOT_ONE_LINE"
    assert ps.recipient_problem("# owner key\n" + LIVE) is None                          # comments are fine
    assert ps.recipient_problem("<html>secret</html>") == "PROTOTYPE_RECIPIENT_NOT_AGE"


# --- pinned age and the minimum version ------------------------------------------------

class _Done:
    def __init__(self, out, rc=0):
        self.stdout, self.stderr, self.returncode = out, "", rc


def test_register_and_decrypt_need_age_1_3(tmp_path):
    assert PIN["version"] == "v1.3.2" and PIN["minimum"] == "1.3.0"
    assert re.fullmatch(r"[0-9a-f]{64}", PIN["sha256"])
    assert PIN["url"].endswith(f"/{PIN['version']}/age-{PIN['version']}-linux-amd64.tar.gz")
    assert ps.require_age(run=lambda *a, **k: _Done("v1.3.2\n")) == "v1.3.2"
    assert ps.require_age(run=lambda *a, **k: _Done("v1.4.0\n")) == "v1.4.0"
    assert ps.require_age(run=lambda *a, **k: _Done("1.3.0\n")) == "1.3.0"
    for old in ("v1.2.1", "1.1.1", "(devel)", ""):
        with pytest.raises(ps.PrototypeBlocked) as exc:
            ps.require_age(run=lambda *a, old=old, **k: _Done(old + "\n"))
        msg = str(exc.value)
        assert msg.startswith("PROTOTYPE_AGE_TOO_OLD") and ">= 1.3.0" in msg and PIN["sha256"] in msg

    def missing(*a, **k):
        raise FileNotFoundError("age")
    with pytest.raises(ps.PrototypeBlocked, match="PROTOTYPE_AGE_NOT_INSTALLED"):
        ps.require_age(run=missing)

    # register stops before encrypting anything when age is too old
    root, outside = tmp_path / "repo", tmp_path / "outside"
    (root / "pilot/prototypes").mkdir(parents=True)
    (root / ps.RECIPIENT).write_text(LIVE)
    shutil.copytree(FIX / "prototype", outside)
    real = ps.subprocess.run
    calls = []

    def old_age(cmd, *a, **k):
        calls.append(cmd)
        if cmd[:2] == ["age", "--version"]:
            return _Done("v1.1.1\n")
        raise AssertionError("must not encrypt with an old age")
    ps.subprocess.run = old_age
    try:
        with pytest.raises(ps.PrototypeBlocked, match="PROTOTYPE_AGE_TOO_OLD"):
            ps.register(outside, "sbx_demo", root=root)
    finally:
        ps.subprocess.run = real
    assert calls == [["age", "--version"]]
    assert not (root / "pilot/prototypes/sbx_demo.prototype.tar.age").exists()


def test_ci_installs_the_pinned_age():
    ci = (ROOT / ".github/workflows/ci.yml").read_text("utf-8")
    assert PIN["url"] in ci and PIN["sha256"] in ci
    for doc in ("pilot/ux/RUTINA_UX.md", "pilot/prototypes/README.md"):
        text = (ROOT / doc).read_text("utf-8")
        assert PIN["version"] in text and PIN["sha256"] in text, doc


# --- verify keeps refusing anything in clear ---------------------------------------------

def _store(tmp_path, recipient_text=LIVE):
    root = tmp_path / "repo"
    (root / "pilot/prototypes").mkdir(parents=True)
    (root / "analysis/fixtures/sbx_demo").mkdir(parents=True)
    if recipient_text is not None:
        (root / ps.RECIPIENT).write_text(recipient_text)
    return root


def _declare(root, payload: bytes):
    cipher = root / "pilot/prototypes/sbx_demo.prototype.tar.age"
    cipher.write_bytes(payload)
    block = {"ref": ps.ref_for("sbx_demo"), "content_sha256": "1" * 64,
             "ciphertext_sha256": hashlib.sha256(payload).hexdigest(), "bundle": ps.BUNDLE}
    (root / "analysis/fixtures/sbx_demo/screen_contract.json").write_text(
        json.dumps({"contract": {"visual": {"prototype": block}}}))


PQ_HEADER = b"age-encryption.org/v1\n-> mlkem768x25519 AAAA\nBBBB\n--- CCCC\n"


def test_verify_refuses_every_kind_of_clear_file(tmp_path):
    root = _store(tmp_path)
    _declare(root, PQ_HEADER + b"\x00binary-payload")
    assert ps.verify(root) == []
    cases = {
        b"<html><p>Iniciar sesion</p></html>": "PROTOTYPE_NOT_ENCRYPTED:sbx_demo",                   # plain html
        b"age-encryption.org/v1\n<html>clear</html>": "PROTOTYPE_NOT_ENCRYPTED:sbx_demo",            # fake magic
        b"age-encryption.org/v1\n--- x\nclear": "PROTOTYPE_NOT_ENCRYPTED:sbx_demo",                  # no stanza
        b"age-encryption.org/v1\n-> X25519 AAAA\nBBBB\n--- C\n": "PROTOTYPE_NOT_POST_QUANTUM:sbx_demo",
        b"age-encryption.org/v1\n-> mlkem768x25519 A\nB\n-> X25519 A\nB\n--- C\n":
            "PROTOTYPE_NOT_POST_QUANTUM:sbx_demo",                                                   # mixed
        b"age-encryption.org/v1\n-> scrypt AAAA 18\nBBBB\n--- C\n": "PROTOTYPE_NOT_POST_QUANTUM:sbx_demo",
    }
    for payload, expected in cases.items():
        _declare(root, payload)
        assert ps.verify(root) == [expected], payload
    _declare(root, PQ_HEADER + b"x")
    store = root / "pilot/prototypes"
    (store / "leak.html").write_text("<p>x</p>")
    (store / "sub").mkdir()
    (store / "sub/README.md").write_text("clear")
    (store / ".hidden").write_text("clear")
    (store / "old.prototype.tar.age").write_bytes(PQ_HEADER)
    (store / "link.prototype.tar.age").symlink_to(store / "leak.html")
    assert ps.verify(root) == sorted([
        "PROTOTYPE_STORE_UNEXPECTED_FILE:pilot/prototypes/leak.html",
        "PROTOTYPE_STORE_UNEXPECTED_FILE:pilot/prototypes/sub/README.md",
        "PROTOTYPE_STORE_UNEXPECTED_FILE:pilot/prototypes/.hidden",
        "PROTOTYPE_UNREFERENCED:pilot/prototypes/old.prototype.tar.age",
        "PROTOTYPE_STORE_UNEXPECTED_FILE:pilot/prototypes/link.prototype.tar.age",
    ])


def test_verify_checks_the_recipient_file(tmp_path):
    for text, code in (("<html>prototype in clear</html>\n", "PROTOTYPE_RECIPIENT_NOT_AGE"),
                       (_bech32_encode("age", b"\x02" * 32) + "\n", "PROTOTYPE_RECIPIENT_NOT_POST_QUANTUM"),
                       ("AGE-SECRET-KEY-PQ-1QQQQ\n", "PROTOTYPE_RECIPIENT_IS_A_SECRET_KEY"),
                       (_flip(LIVE.strip(), 50) + "\n", "PROTOTYPE_RECIPIENT_BAD_BECH32")):
        root = _store(tmp_path / code, text)
        assert ps.verify(root) == ["PROTOTYPE_RECIPIENT_INVALID:" + code]
    root = _store(tmp_path / "symlink", None)
    (root / ps.RECIPIENT).symlink_to(ROOT / ps.RECIPIENT)
    assert ps.verify(root) == ["PROTOTYPE_STORE_UNEXPECTED_FILE:pilot/prototypes/recipient.txt"]
    assert ps.verify(_store(tmp_path / "none", None)) == []           # register refuses; verify allows absence


def test_live_store_is_valid_with_the_owner_recipient():
    assert ps.verify(ROOT) == []


# --- nothing touches pilot/holdouts ------------------------------------------------------

def _tree(path: Path) -> dict:
    return {p.relative_to(path).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(path.rglob("*")) if p.is_file()}


def test_store_never_reads_or_writes_the_exam_holdouts(tmp_path):
    src = (ROOT / "pilot/ux/prototype_store.py").read_text("utf-8")
    code = src.split('"""', 2)[2]                       # past the module docstring
    assert "holdouts" not in code and "PILOT_HOLDOUT_AGE_KEY" not in code
    assert ps.KEY_ENV == "PILOT_PROTOTYPE_AGE_KEY" and ps.STORE == "pilot/prototypes"
    assert (ROOT / ps.RECIPIENT).read_text("utf-8") != (ROOT / "pilot/holdouts/recipient.txt").read_text("utf-8")
    root = _store(tmp_path)
    holdouts = root / "pilot/holdouts"
    holdouts.mkdir(parents=True)
    (holdouts / "recipient.txt").write_text("age1examsrecipient\n")
    (holdouts / "t1.age").write_bytes(b"age-encryption.org/v1\nexam")
    before = _tree(holdouts)
    _declare(root, PQ_HEADER + b"x")
    assert ps.verify(root) == []
    assert _tree(holdouts) == before


def _age_ready() -> bool:
    if not shutil.which("age") or not shutil.which("age-keygen"):
        return False
    try:
        ps.require_age()
    except ps.PrototypeBlocked:
        return False
    return True


@pytest.mark.skipif(not _age_ready(), reason="age >= 1.3 not installed")
def test_roundtrip_with_a_throwaway_post_quantum_key(tmp_path):
    """Real age: register encrypts to a post-quantum recipient only, writes one
    mlkem768x25519 stanza, and decrypt reads it back. Key made in tmp_path."""
    key = tmp_path / "throwaway.key"
    done = subprocess.run(["age-keygen", "-pq", "-o", str(key)], capture_output=True, text=True, check=True)
    pub = [x.split(": ", 1)[1] for x in done.stderr.splitlines() if x.startswith("Public key: ")][0]
    assert pub.startswith("age1pq1") and ps.recipient_problem(pub) is None
    root, outside = _store(tmp_path, pub + "\n"), tmp_path / "outside"
    holdouts = root / "pilot/holdouts"
    holdouts.mkdir(parents=True)
    (holdouts / "recipient.txt").write_text("age1examsrecipient\n")
    before = _tree(holdouts)
    shutil.copytree(FIX / "prototype", outside)
    block = ps.register(outside, "sbx_demo", root=root)
    data = (root / block["ref"]).read_bytes()
    assert ps.header_stanzas(data) == [ps.PQ_STANZA]
    (root / "analysis/fixtures/sbx_demo/screen_contract.json").write_text(
        json.dumps({"contract": {"visual": {"prototype": block}}}))
    assert ps.verify(root) == []
    clear = ps.decrypt(block["ref"], tmp_path / "clear", root=root, identity=key,
                       expected_content_sha256=block["content_sha256"])
    assert (clear / "index.html").read_bytes() == (outside / "index.html").read_bytes()
    assert _tree(holdouts) == before
    # the owner's real recipient also encrypts (no private key needed for that)
    owner = ps.register(outside, "sbx_demo", root=_store(tmp_path / "owner"))
    assert owner["content_sha256"] == block["content_sha256"]
