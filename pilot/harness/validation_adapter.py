#!/usr/bin/env python3
"""CHG-1250 (P2 del plan del Harness, owner 28/12/2026): adaptador de los
reportes de validación de la ruta al formato común del Harness LF,
``lf-validation-report/v1`` (verdict, domains, failures con domain/code y
detail, failure_count, domains_not_run; todos los fallos, fail-closed).

Solo traduce. No cambia ni reemplaza a ningún validador: lee lo que ya
devuelven y lo escribe en el formato del Harness, en sombra (regla 8). Hasta
que se fusione la etapa E4 del puente no se editan ``closure_policy.py``,
``policy_c_handoff.py`` ni ``audit/validate_report.py`` (sección 4b del plan).
No escribe en ninguna base y no llama a la red.

Dos fuentes:

* ``audit_report``: la lista de errores de ``audit/validate_report.validate``
  (o una línea JSON de su salida). Ese validador ya acumula errores; aquí cada
  error se ubica en su dominio, en el orden en que corre:
  input → route → ekb → ficha → provenance → skill. Si la entrada no se pudo
  leer, los demás dominios quedan en ``domains_not_run``; si la procedencia
  falla, ``skill`` no corrió. ``ekb`` se declara solo si la corrida consultó el
  EKB (``--ekb``, como en audit-stage.yml).
* ``closure_gate``: el resultado de ``closure_policy.verify`` (dict) o su
  ``ClosureBlocked``. Esa puerta corta en el primer bloqueo, así que su reporte
  tiene a lo sumo un fallo. Los códigos de espera (``WAIT``) se marcan
  ``waiting`` en el detail.

Cada reporte lleva el destino del pedido (``destination``: id, repo y modo,
de ``pilot/config/destinations.json``). Si el destino no es el propio sandbox
(``mode`` distinto de ``in_repo``), el texto libre de un fallo se reemplaza
por su sha256: al sandbox público solo vuelven rutas, hashes y códigos.

``action`` no se inventa: ninguno de estos validadores trae una acción por
código, así que no se escribe (reglas_como_datos §2.3 del Harness).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "lf-validation-report/v1"
ADAPTER = "LF_ROUTE_VALIDATION_ADAPTER_V1"
PASS, FAIL, NOT_RUN = "PASS", "FAIL", "NOT_RUN"
REPORT_DIR_ENV = "LF_VALIDATION_REPORT_DIR"
IN_REPO = "in_repo"
DETAIL_MAX = 300

AUDIT_DOMAINS = ("input", "route", "ekb", "ficha", "provenance", "skill")
# (prefijo exacto del error, dominio, ¿el resto tras ":" es detalle variable?)
AUDIT_CODES = (
    ("AUDIT_REPORT_INVALID:UNREADABLE", "input", False),
    ("AUDIT_REPORT_INVALID:NOT_OBJECT", "input", False),
    ("AUDIT_REPORT_INVALID:SOURCE_REVISION_NOT_REQUEST_CLOSE", "route", False),
    ("AUDIT_REPORT_INVALID:PROMOTION_NOT_ALLOWED", "route", False),
    ("AUDIT_CRITERIA_UNCOVERED", "route", True),
    ("AUDIT_CRITERIA_UNJUSTIFIED", "route", True),
    ("AUDIT_EKB_CODE_UNKNOWN", "ekb", True),
    # CHG-1125: finding_verifications.json next to the report (route check).
    ("AUDIT_FINDING_VERIFICATION_INVALID", "route", True),
    ("AUDIT_FINDING_FICHA_BRECHA_INVALID", "ficha", True),
    ("AUDIT_FINDING_FICHA_BRECHA", "ficha", True),
    ("AUDIT_FICHA_GAPS_UNRESOLVED", "ficha", False),
    ("AUDIT_PROVENANCE", "provenance", True),
    ("AUDIT_SKILL_VALIDATOR_UNAVAILABLE", "skill", True),
    ("SKILL", "skill", True),
)
BLOCKED = "BLOCKED"                          # línea de validate_report.py sin reporte (CHG-1251)
BLOCKED_CODE = "AUDIT_STAGE_BLOCKED"
BLOCKED_REASON = re.compile(r"[A-Z][A-Z0-9_:]{0,79}")
SKILL_CODE = "AUDIT_SKILL_FINDING"          # SKILL:<texto libre del validador de la skill>
UNCLASSIFIED = "unclassified"
ADAPTER_DOMAIN = "adapter"
DESTINATION_DOMAIN = "destination"
REQUEST = re.compile(r"req-[1-9][0-9]{0,8}\Z")
AUDIT_REPORT_PATH = re.compile(r"pilot/runs/(req-[1-9][0-9]{0,8})/audit/report\.json\Z")
CLOSURE_KINDS = ("evidence", "chain-complete", "deploy-package")


def _load(name: str, path: Path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
    return sys.modules[name]


def resolve_destination(request: str | None, *, root: Path = ROOT) -> tuple[dict | None, str | None]:
    """(destino, código de error). Lee destinations.json con el validador del
    sandbox; nunca supone el sandbox si el registro del pedido es incoherente."""
    try:
        dst = _load("lf_route_destinations", Path(root) / "pilot/config/destinations.py")
        if request is None:
            name = dst.SANDBOX
        else:
            name = dst.request_destination(request, root=root)
        item = dst.load(root=root)[name]
    except Exception as exc:  # noqa: BLE001 - cualquier fallo del registro es FAIL
        return None, _code_of(str(exc)) or "DESTINATION_UNRESOLVED"
    return {"id": name, "repo": item["repo"], "mode": item["mode"]}, None


def _code_of(text: str) -> str:
    head = text.split(":", 1)[0].strip()
    return head if re.fullmatch(r"[A-Z][A-Z0-9_]{2,79}", head) else ""


class _Report:
    """Misma semántica que ValidationReport del Harness: un dominio no
    evaluado cuenta como FAIL y se lista en domains_not_run."""

    def __init__(self, name: str, domains, destination: dict | None):
        self.name = name
        self.domains = {d: NOT_RUN for d in domains}
        self.failures: list[dict] = []
        self.destination = destination

    def ran(self, domain: str) -> None:
        if self.domains.get(domain, NOT_RUN) == NOT_RUN:
            self.domains[domain] = PASS

    def fail(self, domain: str, code: str, detail=None) -> None:
        self.domains[domain] = FAIL
        item = {"domain": domain, "code": code}
        if detail not in (None, "", {}):
            item["detail"] = detail
        self.failures.append(item)

    def text(self, value: str):
        """Texto libre de un fallo: tal cual (recortado) si el código vive en
        el sandbox; su sha256 si vive en otro repo."""
        value = str(value)
        if self.destination is not None and self.destination.get("mode") == IN_REPO:
            return value[:DETAIL_MAX]
        return {"sha256": hashlib.sha256(value.encode("utf-8")).hexdigest()}

    def result(self, **extra) -> dict:
        missing = [d for d, s in self.domains.items() if s == NOT_RUN]
        passed = not self.failures and not missing
        out = {
            "schema_version": SCHEMA,
            "name": self.name,
            "verdict": PASS if passed else FAIL,
            "domains": dict(self.domains),
            "failures": list(self.failures),
            "failure_count": len(self.failures),
            "domains_not_run": missing,
            "adapter": ADAPTER,
            "destination": self.destination,
        }
        out.update(extra)
        return out


def _classify(error: str) -> tuple[str, str, str | None]:
    for prefix, domain, variable in AUDIT_CODES:
        if error == prefix:
            return domain, (SKILL_CODE if prefix == "SKILL" else prefix), None
        if variable and error.startswith(prefix + ":"):
            rest = error[len(prefix) + 1:]
            return domain, (SKILL_CODE if prefix == "SKILL" else prefix), rest
    return UNCLASSIFIED, _code_of(error) or "AUDIT_ERROR_UNCLASSIFIED", error


def audit_report(errors: list[str], *, request: str | None, ekb_checked: bool,
                 error_count: int | None = None, subject: dict | None = None,
                 root: Path = ROOT) -> dict:
    """Traduce los errores de validate_report.validate a lf-validation-report/v1."""
    destination, dest_error = resolve_destination(request, root=root)
    domains = [d for d in AUDIT_DOMAINS if d != "ekb" or ekb_checked]
    rep = _Report("audit_report", [DESTINATION_DOMAIN, *domains], destination)
    if dest_error:
        rep.fail(DESTINATION_DOMAIN, dest_error)
    else:
        rep.ran(DESTINATION_DOMAIN)
    if not isinstance(errors, list) or not all(isinstance(e, str) for e in errors):
        rep.fail(ADAPTER_DOMAIN, "ADAPTER_INPUT_INVALID")
        return rep.result(subject=subject)
    classified = [_classify(e) for e in errors]
    hit = {domain for domain, _, _ in classified}
    if "input" in hit:
        ran = ["input"]                         # validate() vuelve sin correr nada más
    else:
        ran = [d for d in domains if d != "skill" or "provenance" not in hit]
    for domain in ran:
        rep.ran(domain)
    for domain, code, detail in classified:
        if domain == "ekb" and not ekb_checked:
            domain = UNCLASSIFIED
        rep.fail(domain, code, None if detail is None else rep.text(detail))
    if error_count is not None and (not isinstance(error_count, int) or error_count != len(errors)):
        # validate_report.main recorta a 50 errores: lo que no llegó no se da por bueno.
        rep.fail(ADAPTER_DOMAIN, "ADAPTER_ERRORS_TRUNCATED",
                 {"reported": len(errors), "error_count": error_count})
    return rep.result(subject=subject)


def audit_report_from_line(line: dict, *, ekb_checked: bool, root: Path = ROOT) -> dict:
    """Una línea JSON de ``validate_report.py`` (report, status, errors, error_count)."""
    path = line.get("report") if isinstance(line, dict) else None
    match = AUDIT_REPORT_PATH.fullmatch(path) if isinstance(path, str) else None
    subject = {"path": path} if isinstance(path, str) else None
    if match is not None and (Path(root) / path).is_file():
        subject["sha256"] = hashlib.sha256((Path(root) / path).read_bytes()).hexdigest()
    errors = line.get("errors") if isinstance(line, dict) else None
    report = audit_report(errors, request=match.group(1) if match else None,
                          ekb_checked=ekb_checked, subject=subject, root=root,
                          error_count=line.get("error_count") if isinstance(line, dict) else None)
    status = line.get("status") if isinstance(line, dict) else None
    expected = "AUDIT_REPORT_VALID" if not errors else "AUDIT_REPORT_INVALID"
    if match is None:
        _append(report, ADAPTER_DOMAIN, "ADAPTER_SUBJECT_INVALID")
    if status != expected:
        _append(report, ADAPTER_DOMAIN, "ADAPTER_STATUS_MISMATCH", {"status": str(status)[:40]})
    return report


def blocked_report(line: dict, *, ekb_checked: bool) -> dict:
    """CHG-1251: ``validate_report.py`` imprime ``{"status": "BLOCKED", "reason"}``
    y sale con 1 cuando no puede leer la configuración del proyecto o el EKB
    (``--ekb``); entonces no validó ningún reporte. Antes el adaptador saltaba
    esa línea y salía con 0. Ahora es un FAIL con el código de la ruta (en
    ``ekb`` si es del EKB y la corrida lo pidió; si no, en ``input``) y los
    demás dominios en ``domains_not_run``. Sin pedido no hay destino; el
    motivo solo se copia si es un código."""
    domains = [d for d in AUDIT_DOMAINS if d != "ekb" or ekb_checked]
    rep = _Report("audit_report", domains, None)
    reason = line.get("reason") if isinstance(line.get("reason"), str) else ""
    code = _code_of(reason) or BLOCKED_CODE
    domain = "ekb" if ekb_checked and code.startswith("AUDIT_EKB_") else "input"
    rest = reason.split(":", 1)[1] if ":" in reason else ""
    rep.fail(domain, code, {"reason": rest} if BLOCKED_REASON.fullmatch(rest) else None)
    return rep.result(subject=None)


def closure_gate(kind: str, outcome, *, request: str | None, subject: dict | None = None,
                 root: Path = ROOT) -> dict:
    """Traduce closure_policy.verify: ``outcome`` es su dict (PASS) o la
    excepción ClosureBlocked (FAIL con su código)."""
    destination, dest_error = resolve_destination(request, root=root)
    domain = kind if kind in CLOSURE_KINDS else UNCLASSIFIED
    rep = _Report("closure_gate", [DESTINATION_DOMAIN, domain], destination)
    if dest_error:
        rep.fail(DESTINATION_DOMAIN, dest_error)
    else:
        rep.ran(DESTINATION_DOMAIN)
    if domain == UNCLASSIFIED:
        rep.fail(UNCLASSIFIED, "CLOSURE_KIND_UNKNOWN")
        return rep.result(subject=subject)
    rep.ran(domain)
    if isinstance(outcome, BaseException):
        text = str(outcome)
        code = _code_of(text) or "CLOSURE_BLOCKED_UNCODED"
        waiting = code in _closure_wait(root)
        detail = {"waiting": waiting}
        if ":" in text:
            detail["detail"] = rep.text(text.split(":", 1)[1])
        rep.fail(domain, code, detail)
    elif not isinstance(outcome, dict) or outcome.get("kind") != kind:
        rep.fail(domain, "CLOSURE_OUTCOME_INVALID")
    return rep.result(subject=subject)


def _closure_wait(root: Path) -> frozenset:
    """Los códigos de espera de la política de cierre, leídos de su fuente sin
    importarla (importarla arrastra auto_integrate y la API)."""
    try:
        text = (Path(root) / "pilot/closure_policy.py").read_text("utf-8")
        block = re.search(r"^WAIT = frozenset\(\{(.*?)\}\)", text, re.S | re.M).group(1)
        return frozenset(re.findall(r'"([A-Z][A-Z0-9_]+)"', block))
    except (OSError, AttributeError):
        return frozenset()


def _append(report: dict, domain: str, code: str, detail=None) -> None:
    item = {"domain": domain, "code": code}
    if detail is not None:
        item["detail"] = detail
    report["failures"].append(item)
    report["domains"][domain] = FAIL
    report["failure_count"] = len(report["failures"])
    report["verdict"] = FAIL


def shape_errors(report) -> list[str]:
    """Forma mínima de lf-validation-report/v1 (Harness, carril §2 y
    reglas_como_datos §2.3) y su coherencia interna. Todos los errores."""
    if not isinstance(report, dict):
        return ["SHAPE_NOT_OBJECT"]
    errs = []
    if report.get("schema_version") != SCHEMA:
        errs.append("SHAPE_SCHEMA_VERSION")
    if report.get("verdict") not in (PASS, FAIL):
        errs.append("SHAPE_VERDICT")
    domains = report.get("domains")
    if not isinstance(domains, dict) or not all(v in (PASS, FAIL, NOT_RUN) for v in domains.values()):
        errs.append("SHAPE_DOMAINS")
        domains = {}
    failures = report.get("failures")
    if not isinstance(failures, list) or not all(
            isinstance(f, dict) and isinstance(f.get("domain"), str) and isinstance(f.get("code"), str)
            and f["code"] for f in failures):
        errs.append("SHAPE_FAILURES")
        failures = []
    if report.get("failure_count") != len(failures):
        errs.append("SHAPE_FAILURE_COUNT")
    not_run = report.get("domains_not_run")
    if not isinstance(not_run, list) or sorted(not_run) != sorted(d for d, s in domains.items() if s == NOT_RUN):
        errs.append("SHAPE_DOMAINS_NOT_RUN")
    if any(domains.get(f["domain"]) != FAIL for f in failures):
        errs.append("SHAPE_FAILURE_DOMAIN_NOT_FAIL")
    expected = PASS if not failures and not not_run else FAIL
    if report.get("verdict") != expected:
        errs.append("SHAPE_VERDICT_INCOHERENT")
    destination = report.get("destination")
    if destination is not None and not (isinstance(destination, dict)
                                        and isinstance(destination.get("repo"), str)):
        errs.append("SHAPE_DESTINATION")
    return errs


def write(report: dict, directory: Path) -> Path:
    """Un archivo nuevo por reporte (<name>-<aleatorio>.json), atómico."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{report['name']}-{uuid.uuid4().hex[:12]}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Traduce la salida de validate_report.py a lf-validation-report/v1")
    ap.add_argument("audit_lines", type=Path, help="archivo con las líneas JSON de validate_report.py")
    ap.add_argument("--ekb", action="store_true", help="la corrida consultó el EKB (--ekb)")
    ap.add_argument("--out", type=Path, default=None, help=f"carpeta de salida (o ${REPORT_DIR_ENV})")
    a = ap.parse_args(argv)
    out = a.out or (Path(os.environ[REPORT_DIR_ENV]) if os.environ.get(REPORT_DIR_ENV) else None)
    status = 0
    for raw in a.audit_lines.read_text("utf-8").splitlines():
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
        except ValueError:
            line = None
        if isinstance(line, dict) and line.get("status") == BLOCKED and "report" not in line:
            report = blocked_report(line, ekb_checked=a.ekb)   # CHG-1251: la etapa no validó nada
        elif not isinstance(line, dict) or "report" not in line:
            continue                                    # NO_AUDIT_REPORTS: no hay reporte que traducir
        else:
            report = audit_report_from_line(line, ekb_checked=a.ekb)
        if out is not None:
            write(report, out)
        print(json.dumps({"report": line.get("report"), "verdict": report["verdict"],
                          "failure_count": report["failure_count"],
                          "domains_not_run": report["domains_not_run"]}, ensure_ascii=False))
        status |= report["verdict"] != PASS
    return status


if __name__ == "__main__":
    raise SystemExit(main())
