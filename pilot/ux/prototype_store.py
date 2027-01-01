"""CHG-1000: private screen prototypes, encrypted in the repository with age.

Layout (SBX_PROTOTYPE_BUNDLE_V1):
- pilot/prototypes/<fixture>.prototype.tar.age: a tar of the prototype folder
  (index.html at its root, plus its css, scripts and assets), encrypted to the
  public recipient pilot/prototypes/recipient.txt. Never in clear in the repo.
- The ficha carries only its reference and its fingerprint, in
  screen_contract.json -> contract.visual.prototype:
  {"ref": ..., "content_sha256": ..., "ciphertext_sha256": ...}.
  content_sha256 is the tree hash of the extracted files (sorted path and
  sha256 of each file): it does not change when the same prototype is
  packed or encrypted again, so it tells a real change of the prototype.
  ciphertext_sha256 lets the public CI check the file without decrypting it.

The recipient is a key of its own, not the exams' one (pilot/holdouts): the
UX routine must decrypt prototypes and must never be able to read an exam
(rule 4), and no workflow of the public repository gets the prototype key.
The private key lives only in the UX routine's private environment and with
the owner. Secrets and protections are set by the owner (CHG-1000).

CHG-1005 (owner decision 16/12/2026): the recipient is post-quantum, an
``age1pq1...`` hybrid ML-KEM-768 + X25519 key. It is checked by its prefix and
its bech32 encoding (charset and checksum), never by a fixed length.
Classic ``age1...`` X25519 recipients are refused: the ciphertexts stay in a
public repository for good, so anyone can keep them today and try them later
("harvest now, decrypt later"), which is the case the hybrid key is for; age
1.4 already calls the classic ones legacy. Every stored prototype must carry
only ``mlkem768x25519`` stanzas (``verify``). Post-quantum recipients need
age >= 1.3.0; ``register`` and ``decrypt`` stop with
``PROTOTYPE_AGE_TOO_OLD`` before that. The pinned build (version, tarball
and its sha256) is in ``pilot/ux/age_pin.json``.

CHG-1082 (owner decision 28/12/2026): a ficha's prototype may also be a pinned
Figma snapshot (``SBX_FIGMA_SNAPSHOT_V1``, ``pilot/ux/figma_snapshot.py``):
the same store file, key and checks, with ``figma_snapshot.json`` at its root
instead of ``index.html``. The ficha block says which one in ``bundle``. An
HTML prototype is packed, hashed and checked exactly as before.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STORE = "pilot/prototypes"
RECIPIENT = f"{STORE}/recipient.txt"
BUNDLE = "SBX_PROTOTYPE_BUNDLE_V1"
FIGMA_BUNDLE = "SBX_FIGMA_SNAPSHOT_V1"
ROOT_FILE = {BUNDLE: "index.html", FIGMA_BUNDLE: "figma_snapshot.json"}   # CHG-1082
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
PQ_HRP = "age1pq"
PQ_STANZA = "mlkem768x25519"
BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
AGE_PIN = Path(__file__).resolve().parent / "age_pin.json"
KEY_ENV = "PILOT_PROTOTYPE_AGE_KEY"
MAX_FILES = 2000
MAX_BYTES = 64 * 1024 * 1024
SAFE_NAME = re.compile(r"[A-Za-z0-9._@+-]{1,128}\Z")


class PrototypeBlocked(ValueError):
    pass


def ref_for(fixture: str) -> str:
    if not FIXTURE.fullmatch(fixture or ""):
        raise PrototypeBlocked("PROTOTYPE_FIXTURE_INVALID")
    return f"{STORE}/{fixture}.prototype.tar.age"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel_ok(rel: str) -> bool:
    parts = rel.split("/")
    return bool(parts) and all(SAFE_NAME.fullmatch(p) and p not in (".", "..") for p in parts)


def _root_file(bundle: str) -> str:
    if bundle not in ROOT_FILE:
        raise PrototypeBlocked("PROTOTYPE_BUNDLE_UNKNOWN")
    return ROOT_FILE[bundle]


def tree_files(folder: Path, bundle: str = BUNDLE) -> list[tuple[str, Path]]:
    """Regular files of a prototype folder, sorted; no links, safe names."""
    root_file = _root_file(bundle)
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise PrototypeBlocked("PROTOTYPE_FOLDER_INVALID")
    out = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            raise PrototypeBlocked("PROTOTYPE_LINK_NOT_ALLOWED")
        if path.is_dir() and not path.is_symlink():
            continue
        if not path.is_file() or not _rel_ok(rel):
            raise PrototypeBlocked("PROTOTYPE_PATH_INVALID")
        out.append((rel, path))
    if not out or len(out) > MAX_FILES or root_file not in {r for r, _ in out}:
        raise PrototypeBlocked("PROTOTYPE_BUNDLE_INVALID")
    if sum(p.stat().st_size for _, p in out) > MAX_BYTES:
        raise PrototypeBlocked("PROTOTYPE_TOO_LARGE")
    return out


def content_sha256(folder: Path, bundle: str = BUNDLE) -> str:
    """Tree hash: sha256 over 'path\\0sha256\\n' of every file, sorted."""
    h = hashlib.sha256()
    for rel, path in tree_files(folder, bundle):
        h.update(f"{rel}\0{sha256_file(path)}\n".encode("utf-8"))
    return h.hexdigest()


def pack(folder: Path, bundle: str = BUNDLE) -> bytes:
    """Deterministic tar (fixed mtime, owner and mode) of a prototype folder."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, path in tree_files(folder, bundle):
            info = tarfile.TarInfo(rel)
            info.size = path.stat().st_size
            info.mtime, info.uid, info.gid, info.mode = 0, 0, 0, 0o644
            info.uname = info.gname = ""
            with open(path, "rb") as fh:
                tar.addfile(info, fh)
    return buf.getvalue()


def unpack(raw: bytes, target: Path) -> Path:
    """Safe extraction: regular files only, relative safe names, size caps."""
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    total = count = 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
        for member in tar.getmembers():
            if member.isdir():
                continue
            if not member.isfile() or not _rel_ok(member.name):
                raise PrototypeBlocked("PROTOTYPE_PATH_INVALID")
            count += 1
            total += member.size
            if count > MAX_FILES or total > MAX_BYTES:
                raise PrototypeBlocked("PROTOTYPE_TOO_LARGE")
            out = target / member.name
            out.parent.mkdir(parents=True, exist_ok=True)
            src = tar.extractfile(member)
            out.write_bytes(src.read() if src else b"")
    return target


def _bech32_polymod(values: list[int]) -> int:
    gen = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    chk = 1
    for value in values:
        top = chk >> 25
        chk = (chk & 0x1FFFFFF) << 5 ^ value
        for i in range(5):
            chk ^= gen[i] if (top >> i) & 1 else 0
    return chk


def bech32_decode(text: str) -> tuple[str, bytes] | None:
    """(hrp, data bytes) of a lowercase bech32 string (BIP 173 checksum, the
    one age uses), or None. No length limit: age keys are longer than the 90
    characters of BIP 173, and the post-quantum ones much longer."""
    if not text or text != text.lower() or not all(33 <= ord(c) <= 126 for c in text):
        return None
    sep = text.rfind("1")
    if sep < 1 or len(text) - sep - 1 < 7:
        return None
    hrp, tail = text[:sep], text[sep + 1:]
    if any(c not in BECH32_CHARSET for c in tail):
        return None
    data = [BECH32_CHARSET.index(c) for c in tail]
    expanded = [ord(c) >> 5 for c in hrp] + [0] + [ord(c) & 31 for c in hrp]
    if _bech32_polymod(expanded + data) != 1:
        return None
    acc, bits, out = 0, 0, bytearray()
    for value in data[:-6]:
        acc = acc << 5 | value
        bits += 5
        while bits >= 8:
            bits -= 8
            out.append(acc >> bits & 0xFF)
    if bits >= 5 or acc & ((1 << bits) - 1):
        return None                      # bad padding: not 8-bit data
    return hrp, bytes(out)


def recipient_problem(text: str) -> str | None:
    """None when the text is one post-quantum age recipient, else the reason."""
    lines = [x.strip() for x in text.splitlines() if x.strip() and not x.strip().startswith("#")]
    if len(lines) != 1:
        return "PROTOTYPE_RECIPIENT_NOT_ONE_LINE"
    line = lines[0]
    if line.upper().startswith("AGE-SECRET-KEY"):
        return "PROTOTYPE_RECIPIENT_IS_A_SECRET_KEY"
    if not line.startswith(PQ_HRP + "1"):
        return "PROTOTYPE_RECIPIENT_NOT_POST_QUANTUM" if line.startswith("age1") else "PROTOTYPE_RECIPIENT_NOT_AGE"
    decoded = bech32_decode(line)
    if decoded is None or decoded[0] != PQ_HRP or not decoded[1]:
        return "PROTOTYPE_RECIPIENT_BAD_BECH32"
    return None


def recipient(root: Path = ROOT) -> Path:
    path = Path(root) / RECIPIENT
    if not path.is_file():
        raise PrototypeBlocked("PROTOTYPE_RECIPIENT_NOT_CONFIGURED")
    problem = recipient_problem(path.read_text("utf-8", errors="replace"))
    if problem:
        raise PrototypeBlocked("PROTOTYPE_RECIPIENT_NOT_CONFIGURED:" + problem)
    return path


def age_pin() -> dict:
    return json.loads(AGE_PIN.read_text("utf-8"))


def _version(text: str) -> tuple[int, int, int] | None:
    m = re.search(r"\bv?(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def require_age(run=None) -> str:
    """The installed age version, or PrototypeBlocked with a clear message when
    it is missing or older than the minimum that reads post-quantum keys."""
    run = run or subprocess.run
    pin = age_pin()
    need = pin["minimum"]
    try:
        done = run(["age", "--version"], capture_output=True, text=True)
    except FileNotFoundError:
        done = None
    if done is None or done.returncode != 0:
        raise PrototypeBlocked(f"PROTOTYPE_AGE_NOT_INSTALLED: install age {pin['version']} "
                               f"(sha256 {pin['sha256']}, pilot/ux/age_pin.json)")
    found = (done.stdout or done.stderr or "").strip()
    have = _version(found)
    if have is None or have < _version(need):
        raise PrototypeBlocked(f"PROTOTYPE_AGE_TOO_OLD: found age '{found}', need >= {need} for "
                               f"post-quantum (age1pq1) keys; install {pin['version']} "
                               f"(sha256 {pin['sha256']}, pilot/ux/age_pin.json)")
    return found


def header_stanzas(data: bytes) -> list[str] | None:
    """The stanza types of an age v1 header, or None when it is not one."""
    if not data.startswith(b"age-encryption.org/v1\n"):
        return None
    end = data.find(b"\n--- ")
    if end < 0:
        return None
    types = []
    for line in data[:end].split(b"\n")[1:]:
        if line.startswith(b"-> "):
            parts = line[3:].split(b" ")
            if not parts or not parts[0]:
                return None
            types.append(parts[0].decode("ascii", "replace"))
    return types or None


def _outside_repo(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return True
    return False


def register(folder: Path, fixture: str, root: Path = ROOT, recipient_file: Path | None = None,
             bundle: str = BUNDLE) -> dict:
    """Encrypt a prototype folder (kept outside the repository) into the store
    and return the block for the ficha. The coordinator runs it; the folder in
    clear never enters the repository."""
    if not _outside_repo(folder, root):
        raise PrototypeBlocked("PROTOTYPE_CLEAR_INSIDE_REPOSITORY")
    if recipient_file:
        rec = Path(recipient_file)
        problem = recipient_problem(rec.read_text("utf-8", errors="replace")) if rec.is_file() else "MISSING"
        if problem:
            raise PrototypeBlocked("PROTOTYPE_RECIPIENT_NOT_CONFIGURED:" + problem)
    else:
        rec = recipient(root)
    _root_file(bundle)
    if bundle == FIGMA_BUNDLE:
        from pilot.ux import figma_snapshot
        problems = figma_snapshot.check(Path(folder))
        if problems:
            raise PrototypeBlocked(problems[0])
    require_age()
    raw = pack(folder, bundle)
    ref = ref_for(fixture)
    out = Path(root) / ref
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["age", "-R", str(rec), "-o", str(out)], input=raw, check=True)
    if header_stanzas(out.read_bytes()[:65536]) != [PQ_STANZA]:
        out.unlink()
        raise PrototypeBlocked("PROTOTYPE_NOT_POST_QUANTUM")
    return {"ref": ref, "content_sha256": content_sha256(folder, bundle), "ciphertext_sha256": sha256_file(out),
            "bundle": bundle}


def decrypt(ref: str, target: Path, root: Path = ROOT, identity: Path | None = None,
            expected_content_sha256: str | None = None, bundle: str = BUNDLE) -> Path:
    """Decrypt a prototype into a private folder outside the repository (the UX
    routine's temporary folder). The identity comes from a file or from
    $PILOT_PROTOTYPE_AGE_KEY; it is written to a 0600 temporary file and
    removed right after."""
    if not _outside_repo(target, root):
        raise PrototypeBlocked("PROTOTYPE_CLEAR_INSIDE_REPOSITORY")
    cipher = Path(root) / ref
    if not re.fullmatch(r"pilot/prototypes/[a-z][a-z0-9_]{0,63}\.prototype\.tar\.age", ref) or not cipher.is_file():
        raise PrototypeBlocked("PROTOTYPE_REF_INVALID")
    require_age()
    temp_key = None
    try:
        if identity is None:
            key = os.environ.get(KEY_ENV, "")
            if not key.strip():
                raise PrototypeBlocked("PROTOTYPE_KEY_NOT_AVAILABLE")
            fd, temp_key = tempfile.mkstemp(prefix="lf-proto-key-")
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(key.strip() + "\n")
            identity = Path(temp_key)
        done = subprocess.run(["age", "-d", "-i", str(identity), str(cipher)], capture_output=True)
        if done.returncode != 0:
            raise PrototypeBlocked("PROTOTYPE_DECRYPT_FAILED")
    finally:
        if temp_key:
            os.unlink(temp_key)
    folder = unpack(done.stdout, Path(target))
    if expected_content_sha256 and content_sha256(folder, bundle) != expected_content_sha256:
        raise PrototypeBlocked("PROTOTYPE_FINGERPRINT_MISMATCH")
    return folder


def ficha_blocks(root: Path = ROOT) -> list[tuple[str, dict]]:
    """(fixture, prototype block) for every ficha that declares a prototype."""
    out = []
    for contract in sorted((Path(root) / "analysis/fixtures").glob("*/screen_contract.json")):
        data = json.loads(contract.read_text("utf-8"))
        visual = ((data.get("contract") or {}).get("visual") or {})
        proto = visual.get("prototype") if isinstance(visual, dict) else None
        if proto is not None:
            out.append((contract.parent.name, proto))
    return out


def verify(root: Path = ROOT) -> list[str]:
    """Public checks (no key): every ficha prototype block names its own store
    file, the file exists and its ciphertext sha256 matches; every store file
    is referenced by a ficha; nothing in clear lives in the store."""
    problems = []
    referenced = set()
    for fixture, proto in ficha_blocks(root):
        if not isinstance(proto, dict) or set(proto) - {"ref", "content_sha256", "ciphertext_sha256", "bundle"} \
                or proto.get("ref") != ref_for(fixture) or proto.get("bundle", BUNDLE) not in ROOT_FILE \
                or not all(re.fullmatch(r"[0-9a-f]{64}", str(proto.get(k)))
                           for k in ("content_sha256", "ciphertext_sha256")):
            problems.append("PROTOTYPE_BLOCK_INVALID:" + fixture)
            continue
        cipher = Path(root) / proto["ref"]
        referenced.add(proto["ref"])
        if not cipher.is_file():
            problems.append("PROTOTYPE_FILE_MISSING:" + fixture)
        elif sha256_file(cipher) != proto["ciphertext_sha256"]:
            problems.append("PROTOTYPE_CIPHERTEXT_MISMATCH:" + fixture)
        else:
            stanzas = header_stanzas(cipher.read_bytes()[:65536])
            if stanzas is None:
                problems.append("PROTOTYPE_NOT_ENCRYPTED:" + fixture)
            elif set(stanzas) != {PQ_STANZA}:
                problems.append("PROTOTYPE_NOT_POST_QUANTUM:" + fixture)
    store = Path(root) / STORE
    rec = store / "recipient.txt"
    if rec.is_file() and not rec.is_symlink():
        problem = recipient_problem(rec.read_text("utf-8", errors="replace"))
        if problem:
            problems.append("PROTOTYPE_RECIPIENT_INVALID:" + problem)
    allowed_plain = {"README.md", "recipient.txt", "recipient.txt.example"}
    for path in sorted(store.rglob("*")) if store.is_dir() else []:
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            problems.append("PROTOTYPE_STORE_UNEXPECTED_FILE:" + rel)
            continue
        if path.is_dir():
            continue
        if path.name in allowed_plain and path.parent == store:
            continue
        if not rel.endswith(".prototype.tar.age"):
            problems.append("PROTOTYPE_STORE_UNEXPECTED_FILE:" + rel)
        elif rel not in referenced:
            problems.append("PROTOTYPE_UNREFERENCED:" + rel)
    return sorted(set(problems))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("register", help="encrypt a prototype folder and print the ficha block")
    r.add_argument("--folder", required=True)
    r.add_argument("--fixture", required=True)
    r.add_argument("--bundle", default=BUNDLE, choices=sorted(ROOT_FILE),
                   help="CHG-1082: SBX_FIGMA_SNAPSHOT_V1 for a Figma snapshot folder")
    d = sub.add_parser("decrypt", help="UX routine only: decrypt into a private folder")
    d.add_argument("--fixture", required=True)
    d.add_argument("--target", required=True)
    d.add_argument("--identity")
    sub.add_parser("verify", help="public checks without the key")
    sub.add_parser("age-check", help="the installed age reads post-quantum keys (pinned version)")
    a = parser.parse_args(argv)
    try:
        if a.cmd == "age-check":
            print("AGE_OK " + require_age())
            return 0
        if a.cmd == "register":
            print(json.dumps(register(Path(a.folder), a.fixture, bundle=a.bundle), indent=1))
            return 0
        if a.cmd == "decrypt":
            blocks = dict(ficha_blocks())
            proto = blocks.get(a.fixture)
            if not proto:
                raise PrototypeBlocked("PROTOTYPE_NOT_DECLARED")
            decrypt(proto["ref"], Path(a.target), identity=Path(a.identity) if a.identity else None,
                    expected_content_sha256=proto["content_sha256"], bundle=proto.get("bundle", BUNDLE))
            print("PROTOTYPE_READY")   # never the folder content
            return 0
        problems = verify()
        for p in problems:
            print(p)
        print("PROTOTYPE_STORE_OK" if not problems else "PROTOTYPE_STORE_INVALID")
        return 0 if not problems else 1
    except PrototypeBlocked as exc:
        print(str(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
