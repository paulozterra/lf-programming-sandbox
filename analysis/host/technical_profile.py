#!/usr/bin/env python3
"""D15: the sandbox technical profile, versioned and pinned by new requests.

Owner decision (13/12/2026): the technical profile v1 the owner approved is
versioned in ``analysis/profile/sandbox_technical_profile_v1.json`` (schema
``sandbox_technical_profile_v1.schema.json`` next to it). Its Markdown view is
generated from the JSON and reproduces the approved text byte for byte.
CHG-0968: v1.1 (``sandbox_technical_profile_v1_1.json``) changes only P2.1 and
P2.2, as the owner approved them on 14/12/2026; new requests pin it, admitted
ones keep their v1 pin (VERSIONS). CHG-1051: v1.2 (``..._v1_2.json``) changes
only P3.5, extended by the owner on 16/12/2026: an HTTP 502 or 504 reaching the
client counts as a network error (the ficha's network error, no reference
code, whatever its body). CHG-1058: v1.3 (``..._v1_3.json``) changes P3.4 and
adds P3.9, as the owner decided on 17/12/2026: the "Vista de referencia" page
links to the default route with a valid session and to the product's login
without one, never to itself; and the client logs out (drops its token and goes
to the login) even when the server does not confirm it. New requests pin v1.3;
earlier pins stay as recorded.

``check(root)`` is what the analysis uses. The profile is valid when the file
exists, is not a link, parses, follows its schema, its ``content_sha256``
matches its content and its rendered view has the approved text's sha256. A
valid profile gives the pin (path and sha256 of the file bytes) that a new
request records; anything else gives the reason, and a NEW request stops with
``REQUIRES_DECISION:PERFIL_TECNICO_AUSENTE`` (D15: without a current profile,
REQUIRES_DECISION). Historical receipts are never re-checked (rule 8).

Nobody reads the profile's content to decide anything yet (examiner, GPT and
lot builder read it in a later change): here it is only pinned.

    technical_profile.py --check           verify the profile and its view
    technical_profile.py --write-view      regenerate the .md view
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# Every approved version, with its schema and its view. The last one is what
# NEW requests check and pin (CHG-0968: v1.1, P2.1 and P2.2 approved by the
# owner on 14/12/2026; CHG-1051: v1.2, P3.5 extended on 16/12/2026; CHG-1058:
# v1.3, P3.4 and P3.9 on 17/12/2026). Earlier
# versions stay in the repository, unchanged and still verifiable: admitted
# requests keep the pin they recorded (rule 8) and PG-06 reads that very file
# at their source commit.
VERSIONS = {
    "analysis/profile/sandbox_technical_profile_v1.json": (
        "analysis/profile/sandbox_technical_profile_v1.schema.json",
        "analysis/profile/sandbox_technical_profile_v1.md"),
    "analysis/profile/sandbox_technical_profile_v1_1.json": (
        "analysis/profile/sandbox_technical_profile_v1_1.schema.json",
        "analysis/profile/sandbox_technical_profile_v1_1.md"),
    # CHG-1051: P3.5 extended (502 and 504 are a network error), owner 16/12/2026.
    "analysis/profile/sandbox_technical_profile_v1_2.json": (
        "analysis/profile/sandbox_technical_profile_v1_2.schema.json",
        "analysis/profile/sandbox_technical_profile_v1_2.md"),
    # CHG-1058: P3.4 (links by session) and P3.9 (client-side logout), owner 17/12/2026.
    "analysis/profile/sandbox_technical_profile_v1_3.json": (
        "analysis/profile/sandbox_technical_profile_v1_3.schema.json",
        "analysis/profile/sandbox_technical_profile_v1_3.md"),
}
PATH = "analysis/profile/sandbox_technical_profile_v1_3.json"
SCHEMA_PATH, VIEW_PATH = VERSIONS[PATH]
SCHEMA_VERSION = "SBX_TECHNICAL_PROFILE_V1"
PIN_VERSION = "SBX_TECHNICAL_PROFILE_PIN_V1"
CODE = "REQUIRES_DECISION:PERFIL_TECNICO_AUSENTE"
CLASSIFICATION = "PERFIL_TECNICO_AUSENTE"
# Why a profile is not current (the decision's value).
ABSENT, UNREADABLE, INVALID, SHA_MISMATCH = ("AUSENTE", "ILEGIBLE", "ESQUEMA_INVALIDO",
                                             "SHA256_NO_COINCIDE")
# Origin classes, read literally from each point's origin text.
ORIGIN_CLASSES = (("B2B", re.compile(r"B2B")), ("STD", re.compile(r"\bSTD\b")),
                  ("REV", re.compile(r"\bREV\b")), ("OWNER", re.compile(r"\bOWNER\b")),
                  ("FICHA", re.compile(r"\b[Ff]icha\b")),
                  ("PRECEDENCIA", re.compile(r"\bPrecedencia\b")))


class ProfileUnavailable(ValueError):
    pass


def canonical(doc: dict) -> bytes:
    return json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def content_sha256(doc: dict) -> str:
    """sha256 of the profile's canonical content, without its own hash field."""
    return hashlib.sha256(canonical({k: v for k, v in doc.items() if k != "content_sha256"})).hexdigest()


def origin_classes(origin) -> list[str]:
    if not isinstance(origin, str):
        return []
    return [name for name, pattern in ORIGIN_CLASSES if pattern.search(origin)]


def render(doc: dict) -> bytes:
    """The Markdown view: the approved text, generated from the JSON."""
    out = ["# " + doc["title"] + "\n\n", doc["preamble"]]
    points = doc["points"]
    for index, section in enumerate(doc["sections"]):
        out.append("## " + section["heading"] + "\n")
        rows = [p for p in points if p["section"] == section["id"]]
        if section["kind"] == "TABLE":
            out.append("\n| " + " | ".join(section["columns"]) + " |\n")
            out.append("|" + "---|" * len(section["columns"]) + "\n")
            out += ["| " + p["id"] + " | " + p["text"] + " | " + p["origin"] + " |\n" for p in rows]
            if index < len(doc["sections"]) - 1:
                out.append("\n")
        else:
            out += [p["text"] for p in rows]
    return "".join(out).encode("utf-8")


def _schema_errors(doc, root: Path, schema_path: str | None = None) -> list[str]:
    import jsonschema
    schema = json.loads((root / (schema_path or SCHEMA_PATH)).read_text("utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    return sorted(e.message for e in validator.iter_errors(doc))


def view_sha256(doc: dict) -> str:
    """The sha256 the rendered view must have: v1's approved text was the whole
    view; from v1.1 the approved document lists the changes, and the profile
    records the whole view's sha256 apart (``view_sha256``)."""
    approved = doc["approved_text"]
    return approved.get("view_sha256", approved["sha256"])


def load(root: Path | None = None, path: str | None = None) -> tuple[dict, bytes]:
    """The verified profile and its file bytes, or ProfileUnavailable(reason).
    ``path``: an approved version other than the current one (VERSIONS)."""
    root = Path(root or ROOT)
    rel = path or PATH
    if rel not in VERSIONS:
        raise ProfileUnavailable(ABSENT)
    schema_path = VERSIONS[rel][0] if path else SCHEMA_PATH
    path = root / rel
    if path.is_symlink() or not path.is_file():
        raise ProfileUnavailable(ABSENT)
    try:
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ProfileUnavailable(UNREADABLE) from exc
    try:
        errors = _schema_errors(doc, root, schema_path)
    except (OSError, UnicodeError, ValueError, ImportError) as exc:
        raise ProfileUnavailable(UNREADABLE) from exc
    if errors:
        raise ProfileUnavailable(INVALID)
    if doc["content_sha256"] != content_sha256(doc):
        raise ProfileUnavailable(SHA_MISMATCH)
    if hashlib.sha256(render(doc)).hexdigest() != view_sha256(doc):
        raise ProfileUnavailable(SHA_MISMATCH)
    if any(p["origin_classes"] != origin_classes(p["origin"]) for p in doc["points"]):
        raise ProfileUnavailable(INVALID)
    return doc, raw


def check(root: Path | None = None, path: str | None = None) -> tuple[dict | None, str | None]:
    """(pin, None) for a current profile, (None, reason) otherwise. ``path``
    checks an earlier approved version instead (VERSIONS)."""
    try:
        doc, raw = load(root, path)
    except ProfileUnavailable as exc:
        return None, str(exc)
    return {"schema_version": PIN_VERSION, "path": path or PATH,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "profile": doc["profile"], "version": doc["version"]}, None


def decision(reason: str, screen) -> dict:
    """The REQUIRES_DECISION of a new request analysed without a current profile."""
    return {
        "code": CODE, "screen": screen, "owner_ref": "PERFIL_TECNICO", "owner_kind": "PROFILE",
        "key": PATH, "value": reason,
        "origin": {"ficha_path": "perfil:" + PATH, "source_refs": []},
        "question": (f"El perfil técnico del sandbox (`{PATH}`) no está vigente ({reason}). "
                     "¿Qué perfil técnico aprobado aplica? Sin perfil vigente nadie decide la parte "
                     "técnica (D15)."),
        "options": [], "classification": CLASSIFICATION,
    }


def stop_fields(decisions: list[dict], fields: dict) -> dict:
    """D15 is the first thing missing: its code leads the analysis stop."""
    if not any(d.get("classification") == CLASSIFICATION for d in decisions):
        return fields
    codes = sorted(d["code"] for d in decisions)
    return {**fields, "blocking_code": CODE,
            "reason": ("No hay perfil técnico vigente (D15); el análisis se detiene con un paquete de "
                       "decisión y no llega a programación: " + ", ".join(codes))}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write-view", action="store_true")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if args.write_view:
        doc = json.loads((args.root / PATH).read_text("utf-8"))
        (args.root / VIEW_PATH).write_bytes(render(doc))
    pin, reason = check(args.root)
    if pin is None:
        print("TECHNICAL_PROFILE:" + CODE + ":" + reason)
        return 1
    view = args.root / VIEW_PATH
    if view.is_symlink() or not view.is_file() or view.read_bytes() != render(load(args.root)[0]):
        print("TECHNICAL_PROFILE:VIEW_DRIFT")
        return 1
    print("TECHNICAL_PROFILE:OK " + pin["path"] + " " + pin["sha256"])
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
