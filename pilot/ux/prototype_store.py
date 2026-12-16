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
FIXTURE = re.compile(r"[a-z][a-z0-9_]{0,63}\Z")
AGE_RECIPIENT = re.compile(r"age1[0-9a-z]{58}\Z")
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


def tree_files(folder: Path) -> list[tuple[str, Path]]:
    """Regular files of a prototype folder, sorted; no links, safe names."""
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        raise PrototypeBlocked("PROTOTYPE_FOLDER_INVALID")
    out = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            raise PrototypeBlocked("PROTOTYPE_LINK_NOT_ALLOWED")
        if path.is_dir():
            continue
        if not path.is_file() or not _rel_ok(rel):
            raise PrototypeBlocked("PROTOTYPE_PATH_INVALID")
        out.append((rel, path))
    if not out or len(out) > MAX_FILES or "index.html" not in {r for r, _ in out}:
        raise PrototypeBlocked("PROTOTYPE_BUNDLE_INVALID")
    if sum(p.stat().st_size for _, p in out) > MAX_BYTES:
        raise PrototypeBlocked("PROTOTYPE_TOO_LARGE")
    return out


def content_sha256(folder: Path) -> str:
    """Tree hash: sha256 over 'path\\0sha256\\n' of every file, sorted."""
    h = hashlib.sha256()
    for rel, path in tree_files(folder):
        h.update(f"{rel}\0{sha256_file(path)}\n".encode("utf-8"))
    return h.hexdigest()


def pack(folder: Path) -> bytes:
    """Deterministic tar (fixed mtime, owner and mode) of a prototype folder."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, path in tree_files(folder):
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


def recipient(root: Path = ROOT) -> Path:
    path = Path(root) / RECIPIENT
    lines = [x.strip() for x in path.read_text("utf-8").splitlines()
             if x.strip() and not x.startswith("#")] if path.is_file() else []
    if len(lines) != 1 or not AGE_RECIPIENT.fullmatch(lines[0]):
        raise PrototypeBlocked("PROTOTYPE_RECIPIENT_NOT_CONFIGURED")
    return path


def _outside_repo(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return True
    return False


def register(folder: Path, fixture: str, root: Path = ROOT, recipient_file: Path | None = None) -> dict:
    """Encrypt a prototype folder (kept outside the repository) into the store
    and return the block for the ficha. The coordinator runs it; the folder in
    clear never enters the repository."""
    if not _outside_repo(folder, root):
        raise PrototypeBlocked("PROTOTYPE_CLEAR_INSIDE_REPOSITORY")
    rec = Path(recipient_file) if recipient_file else recipient(root)
    raw = pack(folder)
    ref = ref_for(fixture)
    out = Path(root) / ref
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["age", "-R", str(rec), "-o", str(out)], input=raw, check=True)
    return {"ref": ref, "content_sha256": content_sha256(folder), "ciphertext_sha256": sha256_file(out),
            "bundle": BUNDLE}


def decrypt(ref: str, target: Path, root: Path = ROOT, identity: Path | None = None,
            expected_content_sha256: str | None = None) -> Path:
    """Decrypt a prototype into a private folder outside the repository (the UX
    routine's temporary folder). The identity comes from a file or from
    $PILOT_PROTOTYPE_AGE_KEY; it is written to a 0600 temporary file and
    removed right after."""
    if not _outside_repo(target, root):
        raise PrototypeBlocked("PROTOTYPE_CLEAR_INSIDE_REPOSITORY")
    cipher = Path(root) / ref
    if not re.fullmatch(r"pilot/prototypes/[a-z][a-z0-9_]{0,63}\.prototype\.tar\.age", ref) or not cipher.is_file():
        raise PrototypeBlocked("PROTOTYPE_REF_INVALID")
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
    if expected_content_sha256 and content_sha256(folder) != expected_content_sha256:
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
                or proto.get("ref") != ref_for(fixture) or proto.get("bundle", BUNDLE) != BUNDLE \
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
        elif not cipher.read_bytes().startswith(b"age-encryption.org/v1\n"):
            problems.append("PROTOTYPE_NOT_ENCRYPTED:" + fixture)
    store = Path(root) / STORE
    allowed_plain = {"README.md", "recipient.txt", "recipient.txt.example"}
    for path in sorted(store.rglob("*")) if store.is_dir() else []:
        rel = path.relative_to(root).as_posix()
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
    d = sub.add_parser("decrypt", help="UX routine only: decrypt into a private folder")
    d.add_argument("--fixture", required=True)
    d.add_argument("--target", required=True)
    d.add_argument("--identity")
    sub.add_parser("verify", help="public checks without the key")
    a = parser.parse_args(argv)
    try:
        if a.cmd == "register":
            print(json.dumps(register(Path(a.folder), a.fixture), indent=1))
            return 0
        if a.cmd == "decrypt":
            blocks = dict(ficha_blocks())
            proto = blocks.get(a.fixture)
            if not proto:
                raise PrototypeBlocked("PROTOTYPE_NOT_DECLARED")
            decrypt(proto["ref"], Path(a.target), identity=Path(a.identity) if a.identity else None,
                    expected_content_sha256=proto["content_sha256"])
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
