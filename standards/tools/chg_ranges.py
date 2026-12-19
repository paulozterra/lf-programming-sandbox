"""CHG-1065: rangos de numeración de los CHG (owner 19/12/2026). Stdlib.

La ruta (CP3.5 y CP3.6) numera solo en su rango; cada sesión del constructor, en
su serie declarada. Solo se revisan los CHG que trae el PR: los ya integrados
nunca cambian ni se vuelven a revisar (regla 8).
"""
from __future__ import annotations

import json
from pathlib import Path

SCHEMA = "LF_CHG_RANGES_V1"
PATH = "standards/changes/ranges.json"

OUTSIDE_ROUTE = "CHG_ROUTE_OUTSIDE_RANGE"          # un CHG de la ruta fuera de su rango
RESERVED = "CHG_RANGE_RESERVED_FOR_ROUTE"          # un CHG de una persona o sesión en el rango de la ruta
UNDECLARED = "CHG_OUTSIDE_DECLARED_SERIES"         # un CHG fuera de toda serie declarada
INVALID = "CHG_RANGES_INVALID"                     # ranges.json no valida


def _span(item) -> tuple[int, int]:
    low, high = item.get("from"), item.get("to")
    if (not isinstance(low, int) or not isinstance(high, int) or isinstance(low, bool)
            or isinstance(high, bool) or not 1 <= low <= high <= 9999):
        raise ValueError(INVALID)
    return low, high


def validate(doc) -> dict:
    """Devuelve el documento si valida; si no, ValueError(CHG_RANGES_INVALID)."""
    if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA:
        raise ValueError(INVALID)
    route = doc.get("route")
    if not isinstance(route, dict):
        raise ValueError(INVALID)
    spans = [_span(route)]
    prefixes = route.get("title_prefixes")
    if (not isinstance(prefixes, list) or not prefixes
            or not all(isinstance(p, str) and p.strip() for p in prefixes)):
        raise ValueError(INVALID)
    series = doc.get("series")
    if not isinstance(series, list) or not series:
        raise ValueError(INVALID)
    for item in series:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError(INVALID)
        spans.append(_span(item))
    spans.sort()
    if any(spans[i][1] >= spans[i + 1][0] for i in range(len(spans) - 1)):
        raise ValueError(INVALID)
    numbers = (doc.get("grandfathered") or {}).get("numbers", [])
    if not isinstance(numbers, list) or not all(
            isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 9999 for n in numbers):
        raise ValueError(INVALID)
    return doc


def load(root: Path) -> dict:
    try:
        doc = json.loads((Path(root) / PATH).read_text("utf-8"))
    except (OSError, ValueError, UnicodeError):
        raise ValueError(INVALID) from None
    return validate(doc)


def route_span(doc) -> tuple[int, int]:
    return _span(doc["route"])


def is_route_change(doc, change: dict) -> bool:
    title = str(change.get("title", ""))
    return any(title.startswith(p) for p in doc["route"]["title_prefixes"])


def series_of(doc, number: int):
    for item in doc["series"]:
        low, high = _span(item)
        if low <= number <= high:
            return item["id"]
    return None


def check(doc, change: dict) -> list[str]:
    """Hallazgos para un CHG nuevo (el que trae el PR)."""
    try:
        number = int(str(change.get("change_id", ""))[4:])
    except ValueError:
        return []                                   # validate_record ya lo rechaza
    if number in (doc.get("grandfathered") or {}).get("numbers", []):
        return []
    low, high = route_span(doc)
    inside = low <= number <= high
    if is_route_change(doc, change):
        return [] if inside else [OUTSIDE_ROUTE]
    if inside:
        return [RESERVED]
    return [] if series_of(doc, number) else [UNDECLARED]
