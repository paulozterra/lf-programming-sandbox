"""Rule 8 (CHG-0956): the fichas a historical request pinned, for tests.

The real case of a ficha with pending values was the ``sbx_saly_login`` ficha
req-1323 pinned (v5, the commit its analysis cites). The live ficha moved on
(v6, owner decision 14/12/2026: no pending value, the second factor deferred),
so a test that needs that real case reads ``analysis/fixtures`` as of that
commit, never the live folder. Expectations are unchanged; nothing here is
used by the route.
"""
from __future__ import annotations

import atexit
import functools
import io
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "7da5b633c839256cb6c1fee0698e73c1afcba2f0"   # the base req-1323's analysis cites


@functools.lru_cache(maxsize=None)
def fixtures() -> Path:
    """analysis/fixtures as of COMMIT, extracted once per process (removed at exit)."""
    tmp = Path(tempfile.mkdtemp(prefix="lf-req1323-fichas-"))
    atexit.register(shutil.rmtree, tmp, True)
    archive = subprocess.run(["git", "-C", str(ROOT), "archive", COMMIT, "analysis/fixtures"],
                             check=True, capture_output=True, timeout=120, stdin=subprocess.DEVNULL).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(tmp, filter="data")
    return tmp / "analysis/fixtures"


def pin_into(root: Path) -> Path:
    """Copy those fichas under root (a run's catalogue root); returns root/analysis/fixtures."""
    target = Path(root) / "analysis/fixtures"
    shutil.copytree(fixtures(), target, dirs_exist_ok=True)
    return target
