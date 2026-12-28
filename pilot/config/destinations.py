"""CHG-1218 (E1-b, owner 27/12/2026): the closed list of a request's destinations.

``pilot/config/destinations.json`` (LF_ROUTE_DESTINATIONS_V1) says where the
route can write a request's code. E1 has one destination, ``sandbox``: this
repository, the ``sandbox`` project, no label and the implemented registry of
today. Its values must equal the route's identity (route_identity) and the
registry file, or loading fails: the file can never quietly point somewhere
else. A remote destination (another repository) is not accepted until E2.

A request's destination is ``pilot/runs/<request>/destination.json``. With no
file the request is the sandbox's, byte for byte as before E1. Nothing writes
that file in E1 (its draft is E2), so in E1 a file that exists is always
incoherent: no enabled destination other than the sandbox takes one.

Plain standard library, loaded by path like route_identity: scripts that run
without the package can use it. Nothing here reads the network.
"""
from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_RI = importlib.util.spec_from_file_location(
    "lf_route_identity", Path(__file__).resolve().parent / "route_identity.py")
route_identity = importlib.util.module_from_spec(_RI)
_RI.loader.exec_module(route_identity)

SCHEMA_VERSION = "LF_ROUTE_DESTINATIONS_V1"
REQUEST_SCHEMA_VERSION = "LF_REQUEST_DESTINATION_V1"
SANDBOX = "sandbox"
SANDBOX_PROJECT = "sandbox"
SANDBOX_REGISTRY = "pilot/registry/implemented.json"
MODES = frozenset({"in_repo"})                      # E2 adds "remote"
DESTINATION_KEYS = frozenset({"repo", "project", "mode", "label", "enabled", "registry_path"})
REQUEST_KEYS = frozenset({"schema_version", "destination", "product_repo",
                          "product_base_sha_at_t7", "labeled_by", "labeled_at"})
DESTINATION_ID = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")
REQUEST = re.compile(r"req-[1-9][0-9]{0,8}\Z")
REQUEST_FILE = "destination.json"
REQUESTS_ROOT = "pilot/runs"


class DestinationError(ValueError):
    """The destinations file, or a request's destination, is not valid."""


def _deny(code: str = "DESTINATIONS_INVALID") -> None:
    raise DestinationError(code)


def _pairs(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        _deny()
    return dict(pairs)


def _read(path: Path, code: str):
    for part in (path, *path.parents):
        if part.is_symlink():
            _deny(code)
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_pairs)
    except DestinationError:
        _deny(code)
    except (OSError, UnicodeError, ValueError, TypeError, RecursionError):
        _deny(code)


def validate(data: object) -> dict:
    """The destinations, checked; raise DestinationError otherwise."""
    if type(data) is not dict or set(data) != {"schema_version", "destinations"}:
        _deny()
    if data["schema_version"] != SCHEMA_VERSION or type(data["destinations"]) is not dict:
        _deny()
    destinations = data["destinations"]
    if SANDBOX not in destinations:
        _deny()
    for name, item in destinations.items():
        if not isinstance(name, str) or not DESTINATION_ID.fullmatch(name):
            _deny()
        if type(item) is not dict or set(item) != DESTINATION_KEYS:
            _deny()
        if item["mode"] not in MODES or type(item["enabled"]) is not bool:
            _deny()
    sandbox = destinations[SANDBOX]
    # The sandbox is the route itself: its values are the route's own.
    if (sandbox["repo"] != route_identity.ROUTE_REPO or sandbox["project"] != SANDBOX_PROJECT
            or sandbox["mode"] != "in_repo" or sandbox["label"] is not None
            or sandbox["enabled"] is not True or sandbox["registry_path"] != SANDBOX_REGISTRY):
        _deny()
    # E1: the sandbox is the only destination (a remote one arrives in E2).
    if set(destinations) != {SANDBOX}:
        _deny()
    return destinations


def load(*, root: Path = ROOT) -> dict:
    return validate(_read(Path(root) / route_identity.DESTINATIONS_FILE, "DESTINATIONS_INVALID"))


def enabled_projects(*, root: Path = ROOT) -> frozenset[str]:
    """The projects of the enabled destinations (E1: {"sandbox"})."""
    return frozenset(item["project"] for item in load(root=root).values() if item["enabled"])


def label_destination(label: str, *, root: Path = ROOT) -> str | None:
    """The enabled destination that ``label`` names, or None (unknown). E1:
    the sandbox takes no label, so every destination label is unknown."""
    for name, item in load(root=root).items():
        if item["enabled"] and item["label"] is not None and item["label"] == label:
            return name
    return None


def request_destination(request: str, *, root: Path = ROOT) -> str:
    """The destination of ``request``: "sandbox" when it has no
    destination.json (every request today). A file that exists must name an
    enabled destination that takes one; in E1 none does, so it is incoherent."""
    if not isinstance(request, str) or not REQUEST.fullmatch(request):
        _deny("REQUEST_DESTINATION_INVALID")
    path = Path(root) / REQUESTS_ROOT / request / REQUEST_FILE
    if not path.exists() and not path.is_symlink():
        return SANDBOX
    value = _read(path, "REGISTRO_DESTINO_INCOHERENTE")
    if type(value) is not dict or set(value) != REQUEST_KEYS or value["schema_version"] != REQUEST_SCHEMA_VERSION:
        _deny("REGISTRO_DESTINO_INCOHERENTE")
    destinations = load(root=root)
    item = destinations.get(value["destination"]) if isinstance(value["destination"], str) else None
    if item is None or not item["enabled"] or item["label"] is None or value["destination"] == SANDBOX:
        _deny("REGISTRO_DESTINO_INCOHERENTE")
    return value["destination"]
