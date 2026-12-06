"""Synthetic project fixture for pilot pytest tests.

Every test using tmp_path receives an explicit, validated project configuration
at that checkout root. Production paths never fall back when config is missing.
"""
from pathlib import Path
import shutil

import pytest


@pytest.fixture(autouse=True)
def configured_pilot_checkout(request):
    if "tmp_path" not in request.fixturenames:
        return
    root = request.getfixturevalue("tmp_path")
    source = Path(__file__).resolve().parent / "config"
    target = root / "pilot/config"
    (target / "projects").mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / "active_project.json", target / "active_project.json")
    shutil.copy2(source / "projects/sandbox.json", target / "projects/sandbox.json")


# CHG-0813: hermetic product tree for route tests.
#
# A route test that reads the product of the live checkout (apps/, frontend/,
# contracts/, the Flyway migrations, the implemented registry) breaks as soon
# as a legitimate request changes the product: a DATA lot that adds V2 broke
# test_t7_schema_index in the integration PR of req-1095. Such a test reads
# instead this tree: every file of one fixed main commit, written from its git
# blobs (no checkout, no working-tree conversion). The pin only moves by an
# explicit change of this constant; a test never follows main.
PRODUCT_PIN = "c5e790f6880389886e7b893a39e05ce965db7acf"   # main, 05/12/2026 (PR #1111): only V1__sbx_b2b_login


def materialize_commit(repo: Path, sha: str, dest: Path) -> Path:
    """Write every regular file of commit `sha` of `repo` under `dest`, byte
    for byte. Fails closed: an unknown commit (shallow clone), a symlink or a
    submodule in the tree is an error, never a partial tree."""
    import subprocess
    if not isinstance(sha, str) or len(sha) != 40:
        raise ValueError("PINNED_PRODUCT_SHA_INVALID")
    listing = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", sha],
                             capture_output=True, check=False)
    if listing.returncode != 0:
        raise RuntimeError("PINNED_PRODUCT_COMMIT_UNAVAILABLE:" + sha +
                           " (the CI checkout needs fetch-depth: 0)")
    rows = []
    for record in listing.stdout.split(b"\0"):
        if not record:
            continue
        meta, _, name = record.partition(b"\t")
        mode, kind, blob = meta.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise RuntimeError("PINNED_PRODUCT_ENTRY_UNSUPPORTED:" + name.decode("utf-8", "replace"))
        rows.append((name.decode("utf-8"), blob.decode("ascii")))
    batch = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"],
                           input="".join(blob + "\n" for _, blob in rows).encode("ascii"),
                           capture_output=True, check=True).stdout
    offset = 0
    for name, blob in rows:
        header_end = batch.index(b"\n", offset)
        header = batch[offset:header_end].split()
        if header[0].decode("ascii") != blob or header[1] != b"blob":
            raise RuntimeError("PINNED_PRODUCT_BLOB_MISMATCH:" + name)
        size = int(header[2])
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(batch[header_end + 1:header_end + 1 + size])
        offset = header_end + 1 + size + 1
    return dest


@pytest.fixture(scope="session")
def pinned_product(tmp_path_factory):
    """(root, sha): the repository tree at PRODUCT_PIN, read-only by contract."""
    repo = Path(__file__).resolve().parents[1]
    root = materialize_commit(repo, PRODUCT_PIN, tmp_path_factory.mktemp("pinned-product"))
    return root, PRODUCT_PIN
