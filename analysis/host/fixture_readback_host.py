"""F1: strictly offline source-pinned readback host, with dual untrusted references.

The supabase:// values are syntactic compatibility identifiers only; no provider
is ever contacted, no source authority/currentness is asserted, and every
file read is bound to fixture://<name>@SHA256 in a separate provenance ledger.
Do not import this host from production workflows.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib.util
import json
import re
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
STAGE = PROJECT / "analysis/programming_analysis"
def default_fixtures() -> Path:
    """Legacy offline tests may omit a fixture only when exactly one F1 pin exists."""
    catalog = PROJECT / "analysis/fixtures"
    candidates = []
    for pin in sorted(catalog.glob("*/SOURCE_PIN.json")):
        if pin.is_symlink() or pin.parent.is_symlink():
            continue
        try:
            obj = json.loads(pin.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if obj.get("schema_version") == "SBX_FIXTURE_PIN_V1":
            candidates.append(pin.parent)
    if len(candidates) != 1:
        raise ValueError("PEDIDO_AMBIGUO")
    return candidates[0]


DEFAULT_FIXTURES = None  # No eager, ambiguous catalogue resolution during import.
FILES = (
    "screen_contract.json", "direct_rules.json", "effective_rules.json",
    "policies.json", "elements.json", "states.json", "variants.json",
    "relations.json", "inventory.json", "ekb.json", "adr.json",
    "decision_asof.json", "semantic_signals.json",
)


class FixtureBlocked(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def block(code):
    raise FixtureBlocked(code)


def load_stage(step: str):
    path = STAGE / "steps" / step / "validators" / "run.py"
    spec = importlib.util.spec_from_file_location("sbx_f1_" + step, path)
    if spec is None or spec.loader is None:
        block("SBX_STAGE_MODULE_MISSING:" + step)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if step == "a2":
        # The legacy A2 adapter references the old skills/ root. Rebind its
        # schema read to the actual pinned A1 source. No producer is changed.
        source_schema = STAGE / "steps/a1/schemas/output.schema.json"
        if not source_schema.is_file() or source_schema.is_symlink():
            block("SBX_A1_SCHEMA_MISSING")
        if not module.A1_SCHEMA.is_file():
            module.A1_SCHEMA = source_schema
    return module


class FixtureHost:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root is not None else default_fixtures()
        self.provenance = {}
        self.target = None
        self.raw = None
        self.deferred = None
        self.alcance = None
        self.source_prefix = "fixture://" + self.root.name + "/"

    def read_all(self, request_text: str | None = None):
        pin = self.root / "SOURCE_PIN.json"
        if not pin.is_file():
            block("SBX_SOURCE_PIN_MISSING")
        try:
            manifest = json.loads(pin.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            block("SBX_SOURCE_PIN_INVALID")
        if manifest.get("schema_version") == "SOURCE_SCREEN_PIN_V1":
            if request_text is None:
                block("ANALISIS_SENALES_NO_DERIVABLES")
            from analysis.host.fixture_normalize import normalize, NormalizeBlocked
            try:
                target, data, evidence = normalize(self.root, request_text)
            except NormalizeBlocked as exc:
                block(str(exc))
            if set(data) != set(FILES):
                block("ANALISIS_FUENTE_NO_COMPATIBLE")
            self.target = target
            self.provenance = evidence
            return self._from_request(self._deferred(data), request_text)
        entries = manifest.get("files")
        target = manifest.get("fixture_id")
        names = [x.get("file") for x in entries if isinstance(x, dict)] if isinstance(entries, list) else None
        # The ficha's alcance.json (SBX_FICHA_ALCANCE_V1) is optional and, when
        # pinned, is the last entry. Without it the pin reads as before.
        from analysis.host import alcance
        scoped = bool(names) and names[-1] == alcance.FILE
        if scoped:
            names = names[:-1]
        # semantic_signals.json is a legacy optional source, not an admission
        # dependency for newly pinned 12-source or 13-source screens.
        if (manifest.get("schema_version") != "SBX_FIXTURE_PIN_V1"
                or not isinstance(target, str) or not target
                or manifest.get("simulation") is not True
                or names not in (list(FILES), list(FILES[:-1]))):
            block("SBX_SOURCE_PIN_INVALID")
        data = {}
        self.target = target
        self.provenance = {}
        self.alcance = None
        for entry in entries:
            if (not isinstance(entry, dict)
                    or not isinstance(entry.get("file"), str)
                    or not isinstance(entry.get("sha256"), str)
                    or len(entry["sha256"]) != 64):
                block("SBX_SOURCE_PIN_INVALID")
            name = entry["file"]
            path = self.root / name
            if not path.is_file():
                block("SBX_FIXTURE_MISSING:" + name)
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != entry.get("sha256"):
                block("SBX_FIXTURE_SHA256_MISMATCH:" + name)
            try:
                obj = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                block("SBX_FIXTURE_JSON_INVALID:" + name)
            if not isinstance(obj, dict) or obj.get("imitates") != entry.get("imitates"):
                block("SBX_FIXTURE_SOURCE_IDENTITY_INVALID:" + name)
            data[name] = obj
            self.provenance[name] = self.source_prefix + name + "@" + digest
        scope_doc = data.pop(alcance.FILE, None) if scoped else None
        if scoped:
            try:
                self.alcance = alcance.check(scope_doc, data, target)
            except alcance.AlcanceInvalido as exc:
                block(str(exc))
        data = self._deferred(data)
        if request_text is not None:
            legacy = data.get("semantic_signals.json", {})
            if legacy.get("request_text") != request_text:
                data = self._from_request(data, request_text)
        elif "semantic_signals.json" not in data:
            block("ANALISIS_SENALES_NO_DERIVABLES")
        if self.alcance is not None and "semantic_signals.json" in data:
            alcance.filter_signals(data["semantic_signals.json"], self.alcance)
        return data

    def _deferred(self, data: dict) -> dict:
        """Owner decision 14/12/2026: what the pinned ficha defers
        (``decision_asof.json`` ``deferred``) leaves the readback, so no
        stage sees it. Without the mark the readback is the same object
        (byte for byte as before); the report keeps what was deferred and
        what the coherence check found (BLOQUEA for a new request)."""
        from analysis.host import deferred_items
        self.raw = data
        filtered, self.deferred = deferred_items.apply(data, self.target)
        if self.deferred is not None and "semantic_signals.json" in filtered:
            # A normalized source carries its rules' obligations as signals.
            rules = deferred_items.excluded_rules(self.deferred["items"])
            signals = filtered["semantic_signals.json"]
            if isinstance(signals.get("source_obligations"), list) and rules:
                signals["source_obligations"] = [
                    o for o in signals["source_obligations"]
                    if not (isinstance(o, dict) and o.get("source_requirement_id") in rules)]
        return filtered

    def _from_request(self, data: dict, request: str) -> dict:
        from analysis.host.request_trace import signals, RequestTraceBlocked
        # A catalogue copied to an isolated workspace must use that same
        # workspace's registry/code index; never bind a different checkout.
        candidate = self.root.parents[2] if len(self.root.parents) >= 3 else PROJECT
        source_root = (candidate if self.root.parent.name == "fixtures"
                       and self.root.parent.parent.name == "analysis" else PROJECT)
        try:
            derived = signals(source_root, self.target, request, data)
        except RequestTraceBlocked as exc:
            block(str(exc))
        # Semantic evidence is derived, not a file readback pretending to
        # have a historical SHA pin. All other readbacks remain byte-pinned.
        raw = json.dumps(derived, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":")).encode("utf-8")
        data["semantic_signals.json"] = derived
        self.provenance["semantic_signals.json"] = (
            "fixture://" + self.root.name + "/request-derived.json@"
            + hashlib.sha256(raw).hexdigest())
        return data

    def as_is_readback(self, semantic, data):
        """A3 AS-IS from the verified implementation evidence of the target.

        Code: the checkout's commit and the git blob of each verified file.
        Authority: the pinned screen contract at its numeric version.
        Nothing is attested; A3 keeps its own unattested gaps.
        """
        files = semantic.get("implementation_evidence")
        head = semantic.get("implementation_source")
        screen = data["screen_contract.json"]
        version = re.search(r"(\d+)$", str(screen.get("contract_version", "")))
        if (not isinstance(files, list) or not files or not isinstance(head, dict)
                or not version):
            block("SBX_A3_AS_IS_EVIDENCE_MISSING")
        components = []
        for item in files:
            if not isinstance(item, dict) or not isinstance(item.get("blob_sha1"), str):
                block("SBX_A3_AS_IS_EVIDENCE_MISSING")
            components.append({"path": item["path"], "blob_sha1": item["blob_sha1"],
                               "scope": str(item.get("area") or "UNKNOWN")})
        return {
            "business": "LF", "target_ref": self.target,
            "github": {"repository": head.get("repository"),
                       "commit_sha": head.get("commit_sha"),
                       "source_attested": False, "currentness_attested": False,
                       "runtime_authorized": False,
                       "observed_components": components},
            "authority": {"source_ref": "contract://" + self.target + "@"
                                        + str(screen.get("contract_version")),
                          "status": screen.get("screen_status"),
                          "version_id": int(version.group(1)),
                          "logical_only": False, "runtime_activation": False,
                          "currentness_attested": False,
                          "physical_binding": {"implementation_root":
                                               "impl://" + self.target}},
        }

    def existing_readback(self, semantic, a3):
        """MODIFY readback from the request-derived registry evidence only.

        The object is the implemented screen; its impact rows are the
        SHA-verified files of ATTESTED lots. No graph provider exists here,
        so dependency rows stay empty rather than invented.
        """
        files = semantic.get("implementation_evidence")
        screen_ref = (a3.get("target_resolution") or {}).get("source_ref")
        if (not isinstance(files, list) or not files
                or screen_ref not in a3.get("source_refs", [])):
            block("SBX_A4_EXISTING_EVIDENCE_MISSING")
        root = "impl://" + self.target
        rows = []
        for item in files:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                block("SBX_A4_EXISTING_EVIDENCE_MISSING")
            rows.append({"depth": 1, "affected_ref": "repo://" + item["path"]
                         + "@" + item["sha256"],
                         "affected_type": "SOURCE_FILE:" + str(item.get("area")),
                         "via_relation": ("SHARED_WITH_OTHER_TARGET"
                                          if item.get("shared_with") else "IMPLEMENTED_BY"),
                         "min_confidence": 1.0})
        return {
            "inventory_object": {"object_ref": root, "active": True,
                                 "object_type": "IMPLEMENTED_SCREEN",
                                 "currentness": "CURRENT"},
            "identity_binding": {"target_ref": self.target,
                                 "inventory_object_ref": root,
                                 "source_ref": screen_ref,
                                 "source_attested": False},
            "impact_readback": {"source_function": "inventory.fn_impact_analysis_v1",
                                "parameters": {"p_object_ref": root, "p_max_depth": 3,
                                               "p_min_confidence": 0.8},
                                "source_attested": False, "rows": rows},
            "dependency_readback": {"source_function": "inventory.fn_dependencies_v1",
                                    "parameters": {"p_object_ref": root,
                                                   "p_direction": "BOTH",
                                                   "p_max_depth": 2},
                                    "source_attested": False, "rows": []},
        }

    def source_arguments(self, data):
        screen, direct = data["screen_contract.json"], data["direct_rules.json"]
        effective, policies = data["effective_rules.json"], data["policies.json"]
        if screen.get("target_ref") != self.target or screen.get("screen_status") != "VIGENTE":
            block("SBX_SCREEN_IDENTITY_INVALID")
        if (screen.get("schema_version") != "SBX_SCREEN_CONTRACT_FIXTURE_V1"
                or not isinstance(screen.get("contract_version"), str)
                or not screen["contract_version"]):
            block("SBX_SCREEN_CONTRACT_INCOMPLETE")
        sections = screen.get("contract")
        names = {"fields", "errors", "visual", "context", "metadata",
                 "profiles", "analytics", "evidence", "rules", "policies"}
        if not isinstance(sections, dict) or set(sections) != names:
            block("SBX_SCREEN_CONTRACT_INCOMPLETE")
        # A3's material contract is eight sections, exactly as the fixed producer
        # expects; raw contract rules/policies are separate typed readbacks.
        material = {key: deepcopy(sections[key]) for key in (
            "fields", "errors", "visual", "context",
            "metadata", "profiles", "analytics", "evidence")}
        if (not isinstance(material["fields"], list)
                or not isinstance(material["errors"], list)
                or not isinstance(material["visual"], dict)):
            block("SBX_SCREEN_CONTRACT_INCOMPLETE")
        rows, configs = direct.get("linked_rules"), direct.get("valor_config")
        if not isinstance(rows, list) or not isinstance(configs, list):
            block("SBX_DIRECT_RULES_INCOMPLETE")
        cfg = {item.get("code"): item for item in configs if isinstance(item, dict)}
        if len(cfg) != len(configs):
            block("SBX_DIRECT_RULE_CONFIG_INVALID")
        for row in rows:
            code = row.get("code") if isinstance(row, dict) else None
            if code not in cfg or "valor_config" not in cfg[code]:
                block("SBX_VIGENTE_VALOR_CONFIG_MISSING:" + str(code))
        links = effective.get("rules")
        if (effective.get("schema_version") != "LF_EFFECTIVE_RULE_LINKS_FIXTURE_V1"
                or type(effective.get("screen_id")) is not int
                or effective["screen_id"] < 1
                or effective.get("consumer") != "INPUT_GOVERNANCE"
                or not isinstance(links, list) or not links):
            block("SBX_EFFECTIVE_RULES_INCOMPLETE")
        for row in links:
            if not isinstance(row, dict) or "config" not in row:
                block("SBX_EFFECTIVE_VALOR_CONFIG_MISSING")
        if (policies.get("schema_version") != "LF_SCREEN_POLICIES_READBACK_V1"
                or not isinstance(policies.get("policy_links"), list)
                or not isinstance(policies.get("policy_objects"), list)):
            block("SBX_POLICY_BACKUP_MISSING")
        if (data["inventory.json"].get("schema_version") != "A4_EXISTING_IMPACT_CORE_READBACK_V1"
                or data["inventory.json"].get("target_ref") != self.target
                or data["inventory.json"].get("source_attested") is not False
                or not isinstance(data["inventory.json"].get("objects"), list)
                or not isinstance(data["inventory.json"].get("impacts"), list)
                or not isinstance(data["inventory.json"].get("dependencies"), list)):
            block("SBX_INVENTORY_READBACK_INCOMPLETE")
        for name,field in (("elements.json","elements"),("states.json","states"),
                           ("variants.json","variants"),("relations.json","relations"),
                           ("ekb.json","entries"),("adr.json","records")):
            if not isinstance(data[name].get(field), list):
                block("SBX_FIXTURE_REQUIRED_FIELD_MISSING:" + name + ":" + field)
        if data["decision_asof.json"].get("state") not in ("UNKNOWN", "RESOLVED"):
            block("SBX_DECISION_ASOF_INVALID")
        eff_ref = ("supabase://programacion.fn_input_effective_rule_links_v1/"
                   + str(effective["screen_id"]) + "/INPUT_GOVERNANCE")
        policy_objects = deepcopy(policies["policy_objects"])
        backup_refs = [x["source_ref"] for x in policy_objects if x.get("read_origin") == "DIRECT_CANONICAL_POLICY_LOOKUP"]
        return {
            "schema_version": "LF_SCREEN_SOURCE_READBACK_V1",
            "business": "LF", "source_function": "lf_ops.fn_screen_contract_v1",
            "target_ref": self.target, "screen_ref": ("supabase://lf_ops.pantallas/" + self.target),
            "screen_status": screen["screen_status"],
            "contract_version": screen.get("contract_version", ""),
            "contract_sections": material,
            "linked_rules": deepcopy(rows),
            "policy_links": deepcopy(policies["policy_links"]),
            "effective_rule_readback": {
                "screen_id": effective["screen_id"], "business": "LF",
                "target_ref": self.target, "consumer": "INPUT_GOVERNANCE",
                "source_function": "programacion.fn_input_effective_rule_links_v1",
                "source_ref": eff_ref, "source_attested": False,
                "rules": deepcopy(links),
            },
            "policy_resolution_readback": {
                "schema_version": "LF_SCREEN_POLICIES_READBACK_V1",
                "source_function": "lf_ops.fn_screen_contract_v1",
                "business": "LF", "target_ref": self.target,
                "source_ref": ("supabase://lf_ops.pantallas/" + self.target), "source_attested": False,
                "policy_objects": policy_objects,
                "supplemental_policy_source_refs": backup_refs,
            },
        }

    def run(self, request_text: str):
        data = self.read_all(request_text)  # pin-checked or deterministic 13-source projection
        semantic = data["semantic_signals.json"]
        if semantic.get("simulation") is not True or request_text != semantic.get("request_text"):
            block("ANALISIS_SENALES_NO_DERIVABLES")
        a1_input = deepcopy(semantic.get("a1_structured"))
        a2_input = deepcopy(semantic.get("a2_signals"))
        if not isinstance(a1_input, dict) or not isinstance(a2_input, dict):
            block("SBX_SEMANTIC_SIGNALS_INCOMPLETE")
        if a1_input.get("objective", {}).get("problem_statement") != request_text:
            block("SBX_SEMANTIC_REQUEST_DRIFT")
        # Rebind all external A1/A2 fixture evidence to verified file bytes.
        # No bare fixture path is a trusted source reference.
        semantic_ref = self.provenance["semantic_signals.json"]
        a1_input["request_identity"]["request_ref"] = semantic_ref
        a1_input["source_refs"] = [semantic_ref]
        for fact in a1_input["provided_facts"]:
            fact["source_ref"] = semantic_ref
        a2_input["evidence_refs"] = [semantic_ref]
        # Exact approved model-independent host signal; no prompt interpretation.
        a1 = load_stage("a1").run(a1_input)
        if a1.get("status") != "VALID_OUTPUT":
            block("SBX_A1_BLOCKED:" + ",".join(a1.get("blocking_codes", [])))
        a2 = load_stage("a2").run(a1, a2_input)
        if not isinstance(a2.get("classification"), dict):
            block("SBX_A2_BLOCKED:" + ",".join(a2.get("blocking_codes", [])))
        a3_sources = self.source_arguments(data)
        if a2["classification"].get("change_type") == "MODIFY":
            a3_sources["as_is_readback"] = self.as_is_readback(semantic, data)
        a3 = load_stage("a3").run({
            "REQUEST_CONTEXT_V1": a1["payload"],
            "ANALYSIS_CHANGE_CLASSIFICATION_V1": a2["classification"],
        }, a3_sources)
        if a3.get("status") == "BLOCKED":
            block("SBX_A3_BLOCKED:" + ",".join(a3.get("blocking_codes", [])))
        # alcance.json (when pinned): A3 takes currentness from its groups.
        from analysis.host import alcance
        a3 = alcance.apply_a3(a3, self.alcance)
        inventory = data["inventory.json"]
        readback = {
            "schema_version": "A4_EXISTING_IMPACT_CORE_READBACK_V1",
            "business": "LF", "target_ref": self.target, "source_attested": False,
            "inventory_object": None, "identity_binding": None,
            "impact_readback": None, "dependency_readback": None,
            "synthetic_inventory_empty": not inventory["objects"],
        }
        if a2["classification"].get("change_type") == "MODIFY":
            readback.update(self.existing_readback(semantic, a3))
        a4 = load_stage("a4").run(a3, a2["classification"], readback)
        # A4 gaps without a projected identity must surface as A4's own codes,
        # not as a later A5 identity drift.
        if a4.get("status") == "BLOCKED" or (
                a4.get("blocking_codes") and a4.get("business") != "LF"):
            block("SBX_A4_BLOCKED:" + ",".join(a4.get("blocking_codes", [])))
        a4 = alcance.apply_a4(a4, self.alcance)
        policy = json.loads((STAGE / "steps/a5/contracts/deterministic_decision_sources_v1.json").read_text())
        a5_sources = {
            "schema_version": "A5_GOVERNED_DECISION_READBACK_V1",
            "business": "LF", "target_ref": self.target, "source_attested": False,
            "adr_trigger_review": {
                "flags": {key: False for key in policy["material_adr_triggers"]},
                "evidence_ref": a3["source_refs"][0],
                "source_attested": False,
            },
            "asof_resolution": {
                "schema_version": "LF_DECISION_CONTEXT_ASOF_RESOLUTION_V1",
                "state": "UNKNOWN", "subject_ref": self.target,
            },
            "material_decisions": [],
        }
        a5 = load_stage("a5").run({
            "REQUEST_CONTEXT_V1": a1["payload"],
            "ANALYSIS_CHANGE_CLASSIFICATION_V1": a2["classification"],
            "TARGETED_EVIDENCE_SET_V1": a3,
            "SHARED_CHANGE_IMPACT_ANALYSIS": a4,
        }, a5_sources)
        # A4 and A5 run unchanged. Only the offline host adds a separately
        # labeled, independently Git-verified dependency evidence ledger.
        # Preserve their unresolved codes for the existing F2 admission gate.
        if inventory["dependencies"]:
            from analysis.host.dependency_attestation import attest
            a4["host_simulated_dependency_attestation"] = attest(
                self.root, inventory, data, self.provenance,
                {"A1": a1, "A2": a2, "A3": a3, "A4": a4, "A5": a5})
        if a5.get("status") == "BLOCKED":
            block("SBX_A5_BLOCKED:" + ",".join(a5.get("blocking_codes", [])))
        return {
            "simulation": True, "production_authority": False,
            "source_attested": False, "currentness_attested": False,
            "business_binding": "LF_FOR_PRODUCER_COMPATIBILITY_ONLY",
            "target_ref": self.target, "request_text": request_text,
            "fixture_provenance": deepcopy(self.provenance),
            "canonical_source_identities_are_simulated": True,
            "stages": {"A1": a1, "A2": a2, "A3": a3, "A4": a4, "A5": a5},
        }
