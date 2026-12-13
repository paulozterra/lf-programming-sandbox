"""Pending values of a ficha become decisions, never programming input.

Owner decision (13/12/2026): a ficha with a pending value does not reach
programming; the analysis stops with REQUIRES_DECISION and a decision packet.

``detect(pinned, applicable, screen)`` walks, over the SHA-pinned fixture
readback (never prose, never an exam):

* the ``config`` (effective readback) and ``valor_config`` (direct readback)
  of every applicable rule;
* the ``parameters`` of every policy object the screen links;
* the screen contract itself (except its ``rules``/``policies`` index lists,
  whose values live in the two sources above).

A value is pending when it *is* a marker of ``pending_decisions_v1.json``
(``PENDIENTE…`` in upper case, ``TBD``, ``por decidir``...), compared with the
whole value, or ``null`` in a mandatory key (policy parameters, a rule's whole
configuration). Each pending value is one decision with a stable code
``REQUIRES_DECISION:<pantalla>:<regla>#<clave>``, its origin (``ficha:`` path
and source reference) and the question to ask. Pure function: same pinned
bytes, same list, sorted by code.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

VOCAB_FILE = Path(__file__).with_name("pending_decisions_v1.json")
TOKEN = re.compile(r"[A-Za-z0-9_.-]+\Z")


def vocabulary() -> dict:
    return json.loads(VOCAB_FILE.read_text("utf-8"))


def vocabulary_sha256() -> str:
    return hashlib.sha256(VOCAB_FILE.read_bytes()).hexdigest()


def is_marker(value, vocab: dict | None = None) -> bool:
    if not isinstance(value, str):
        return False
    vocab = vocab or vocabulary()
    text = value.strip()
    for prefix in vocab["markers"]["uppercase_prefix"]:
        if text == prefix or (text.startswith(prefix) and re.fullmatch(
                re.escape(prefix) + r"[ _-][A-Z0-9_ -]*", text)):
            return True
    return text.casefold() in {m.casefold() for m in vocab["markers"]["whole_value_case_insensitive"]}


def _walk(node, path=()):
    if isinstance(node, dict):
        for key in sorted(node, key=str):
            yield from _walk(node[key], path + (str(key),))
    elif isinstance(node, list):
        for index, item in enumerate(node):
            label = None
            if isinstance(item, dict):
                for k in ("code", "error_code", "field_code", "kind", "region"):
                    if isinstance(item.get(k), str) and TOKEN.fullmatch(item[k]):
                        label = item[k]
                        break
            yield from _walk(item, path + (label if label is not None else str(index),))
    else:
        yield path, node


def _options(container: dict, key: str, vocab: dict) -> list:
    """Options the source itself suggests for ``key``: a sibling
    ``<key>_options``/``<key>_opciones`` list, or an ``options`` mapping."""
    for name in vocab["options_keys"]:
        sibling = container.get(f"{key}_{name}") if isinstance(container, dict) else None
        if isinstance(sibling, list) and sibling:
            return list(sibling)
        mapping = container.get(name) if isinstance(container, dict) else None
        if isinstance(mapping, dict) and isinstance(mapping.get(key), list) and mapping[key]:
            return list(mapping[key])
    return []


def _parent(root, path):
    node = root
    for part in path[:-1]:
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list):
            hits = [x for x in node if isinstance(x, dict) and part in
                    (x.get("code"), x.get("error_code"), x.get("field_code"), x.get("kind"), x.get("region"))]
            node = hits[0] if len(hits) == 1 else (node[int(part)] if part.isdigit() and int(part) < len(node) else None)
        else:
            return None
    return node


class _Out:
    def __init__(self, screen: str, vocab: dict):
        self.screen, self.vocab, self.rows = screen, vocab, {}

    def add(self, owner: str, kind: str, key: str, origin: str, source_ref, value, question: str,
            options: list):
        code = f"{self.vocab['code_prefix']}:{self.screen}:{owner}#{key}"
        if code in self.rows:
            # The same key pending in the effective and direct readback is one decision.
            refs = self.rows[code]["origin"]["source_refs"]
            if source_ref and source_ref not in refs:
                refs.append(source_ref)
                refs.sort()
            return
        self.rows[code] = {
            "code": code, "screen": self.screen, "owner_ref": owner, "owner_kind": kind,
            "key": key, "value": value,
            "origin": {"ficha_path": origin, "source_refs": [source_ref] if source_ref else []},
            "question": question, "options": options,
            "classification": "FICHA_PENDING_VALUE",
        }


def _value_text(value) -> str:
    return "null" if value is None else str(value)


def _rule_question(code: str, title, key: str, value) -> str:
    name = f" ({title})" if isinstance(title, str) and title else ""
    return (f"¿Qué valor toma `{key}` en la regla {code}{name}? "
            f"La ficha dice {_value_text(value)}.")


def _scan_rule(out: _Out, code: str, title, config, source_ref, vocab: dict, origin_root: str):
    if config is None:
        if vocab["mandatory_null"]["rule_config_root"]:
            out.add(code, "RULE", "config", f"ficha:rules/{code}/config", source_ref, None,
                    f"¿Cuál es la configuración de la regla {code}? La ficha no la define (null).", [])
        return
    for path, value in _walk(config):
        if not path or not is_marker(value, vocab):
            continue
        key = ".".join(path)
        out.add(code, "RULE", key, f"ficha:rules/{code}/{origin_root}/" + "/".join(path),
                source_ref, value, _rule_question(code, title, key, value),
                _options(_parent(config, path), path[-1], vocab))


def detect(pinned: dict, applicable, screen: str, vocab: dict | None = None) -> list[dict]:
    """Every pending decision of the pinned ficha, sorted by code."""
    vocab = vocab or vocabulary()
    applicable = set(applicable or ())
    out = _Out(screen, vocab)
    effective = (pinned.get("effective_rules.json") or {}).get("rules") or []
    for row in effective:
        if isinstance(row, dict) and row.get("code") in applicable and "config" in row:
            _scan_rule(out, row["code"], row.get("title"), row.get("config"),
                       row.get("source_ref"), vocab, "config")
    direct = pinned.get("direct_rules.json") or {}
    titles = {r.get("code"): r.get("title") for r in direct.get("linked_rules") or []
              if isinstance(r, dict)}
    refs = {r.get("code"): r.get("source_ref") for r in direct.get("linked_rules") or []
            if isinstance(r, dict)}
    for row in direct.get("valor_config") or []:
        if isinstance(row, dict) and row.get("code") in applicable and "valor_config" in row:
            _scan_rule(out, row["code"], titles.get(row["code"]), row.get("valor_config"),
                       refs.get(row["code"]), vocab, "valor_config")
    policies = pinned.get("policies.json") or {}
    for obj in policies.get("policy_objects") or []:
        if not isinstance(obj, dict) or not isinstance(obj.get("policy_code"), str):
            continue
        code, params = obj["policy_code"], obj.get("parameters")
        if not isinstance(params, dict):
            out.add(code, "POLICY", "parameters", f"ficha:policies/{code}/parameters",
                    obj.get("source_ref"), params,
                    f"¿Cuáles son los parámetros de la política {code}? La ficha no los define.", [])
            continue
        for path, value in _walk(params):
            if not path:
                continue
            mandatory_null = value is None and vocab["mandatory_null"]["policy_parameters"]
            if not (mandatory_null or is_marker(value, vocab)):
                continue
            key = ".".join(path)
            out.add(code, "POLICY", key, f"ficha:policies/{code}/parameters/" + "/".join(path),
                    obj.get("source_ref"), value,
                    f"¿Qué valor toma `{key}` en la política {code}? La ficha dice {_value_text(value)}.",
                    _options(_parent(params, path), path[-1], vocab))
    contract = (pinned.get("screen_contract.json") or {}).get("contract") or {}
    excluded = set(vocab["contract_sections_excluded"])
    for path, value in _walk({k: v for k, v in contract.items() if k not in excluded}
                             if isinstance(contract, dict) else {}):
        if not path or not is_marker(value, vocab):
            continue
        key = ".".join(path)
        out.add(vocab["contract_slot"], "CONTRACT", key, "ficha:" + "/".join(path),
                (pinned.get("screen_contract.json") or {}).get("source_ref"), value,
                f"¿Qué valor toma `{key}` en el contrato de la pantalla {screen}? "
                f"La ficha dice {_value_text(value)}.",
                _options(_parent(contract, path), path[-1], vocab))
    return [out.rows[k] for k in sorted(out.rows)]


def stop_fields(decisions: list[dict], vocab: dict | None = None) -> dict:
    """The A8 research_stop fields of a stop for pending ficha values."""
    vocab = vocab or vocabulary()
    codes = sorted(d["code"] for d in decisions)
    return {
        "decision": "REQUIRES_DECISION",
        "decision_stable": False,
        "unresolved_decision_changing_questions": codes,
        "blocking_code": vocab["blocking_code"],
        "reason": ("La ficha tiene valores pendientes; el análisis se detiene con un paquete de "
                   "decisión y no llega a programación: " + ", ".join(codes)),
    }
