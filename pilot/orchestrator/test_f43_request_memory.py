"""F4.3 (CHG-0791): request memory from public bot markers; offline, no network."""
from __future__ import annotations

import builtins
import copy
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "pilot/worker_v08"))
import request_memory as rm  # noqa: E402
import native_s2_signal as s2  # noqa: E402
import native_feedback_delivery as delivery  # noqa: E402
import test_register_task_context as base  # noqa: E402

LOT_FILE = "apps/x/Lot.java"
FORBIDDEN = ("returncode", "exit", "passed_count", "command_count", "result_sha256", "stdout",
             "stderr", "holdout_sha256", "signal", "argv", "caso", "case", "duration",
             "elapsed", "tiempo")
SENTINEL = "CENTINELA-SALIDA-PRIVADA-9431"
HIDDEN_RETURNCODE = 77   # the failing command's returncode in visible(); never memory data
# CHG-0800: git SHAs (40 hex) and sha256 (64 hex) are identifiers, not data
# values; the fixture's commits change them on every run, so a "77" inside one
# is not a leak. Everything else is searched with digit boundaries.
HEX_ID = re.compile(r"(?<![0-9a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-f])")
RETURNCODE_TEXT = re.compile(r"(?<![0-9])" + str(HIDDEN_RETURNCODE) + r"(?![0-9])")


def number_in(text: str, number: str) -> bool:
    """CHG-0806: a number of another request (comment id, run id) appears in
    the text as a number: digit boundaries, hex identifiers excluded. A plain
    substring check fails at random when a fresh SHA or sha256 contains it."""
    return re.search(r"(?<![0-9])" + re.escape(number) + r"(?![0-9])",
                     HEX_ID.sub("", text)) is not None


def _leaves(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _leaves(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _leaves(item)
    else:
        yield value


def returncode_leaks(document: dict, markdown: str) -> list[str]:
    """Where the hidden returncode appears as a value: a JSON number, a JSON
    key or string, or Markdown text (hex identifiers excluded)."""
    found = []
    for leaf in _leaves(document):
        if type(leaf) is int and leaf == HIDDEN_RETURNCODE:
            found.append("json-number")
        elif isinstance(leaf, str) and RETURNCODE_TEXT.search(HEX_ID.sub("", leaf)):
            found.append("json-text:" + leaf[:60])
    if RETURNCODE_TEXT.search(HEX_ID.sub("", json.dumps(document, ensure_ascii=False))):
        found.append("json-dump")
    if RETURNCODE_TEXT.search(HEX_ID.sub("", markdown)):
        found.append("markdown")
    return found


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def rules(text: str) -> bytes:
    return json.dumps({"schema_version": "LF_LOT_BUSINESS_RULES_V1", "area": "BACKEND",
                       "run": "req-11", "note": "fixture", "requirements": [
                           {"requirement_id": "REQ-SBX-ONE", "rule_code": "SBX-ONE",
                            "outcome": text, "acceptance_checks": [text], "evidence_refs": [],
                            "rules": [{"rule_code": "SBX-ONE", "titulo": "t"}]}]},
                      sort_keys=True).encode()


def verdict(task, run_id, sha, attempt, defect="DEFECTO_PROPUESTA", phase="VISIBLE",
            obligation=None, author="github-actions[bot]", comment_id=None):
    value = {"schema_version": s2.SCHEMA, "task": task, "run_id": run_id, "proposal_sha": sha,
             "attempt": attempt, "charged": defect not in ("DEFECTO_EXAMEN", "DEFECTO_INFRAESTRUCTURA"),
             "defect_type": defect, "route_phase": phase,
             "control_scope": "WORKER" if defect == "DEFECTO_PROPUESTA" else "NONE",
             "control_status": "PASS" if defect == "DEFECTO_PROPUESTA" else "NOT_RUN",
             "obligation": obligation, "receipt_sha256": hashlib.sha256(sha.encode()).hexdigest()}
    assert not s2.validate_projection(value), s2.validate_projection(value)
    return {"id": comment_id or run_id % 10_000_000, "user": {"login": author},
            "body": s2.render_verdict(value)}


def visible(task, sha, attempt, failed=("std-be-05-spotless-check",), result="BLOCKED_OR_FAILED",
            author="github-actions[bot]", comment_id=1):
    commands = [{"name": "backend-package", "status": "PASS", "reason": "COMMAND_SUCCEEDED",
                 "returncode": 0, "stdout_excerpt": "ok", "stderr_excerpt": ""}]
    commands += [{"name": name, "status": "FAIL", "reason": "EXIT_NONZERO", "returncode": 77,
                  "stdout_excerpt": SENTINEL + " caso 3 tiempo 12ms",
                  "stderr_excerpt": "signal " + SENTINEL} for name in failed]
    feedback = delivery.parse_feedback(json.dumps(
        {"schema_version": delivery.SCHEMA, "attempt": attempt, "kind": "VISIBLE_ACCEPTANCE_ONLY",
         "commands": commands}).encode(), attempt)
    return {"id": comment_id, "user": {"login": author},
            "body": rm.render_visible(task, sha, attempt, result, feedback)}


SHA1, SHA2, SHA3 = "a" * 40, "b" * 40, "c" * 40


class Fixture:
    """A git repo with two requests (req-11, req-12) and three bases:
    A (registration), B (unrelated change), C (change inside the lot)."""

    def __init__(self, tmp: Path):
        self.root = tmp
        git(tmp, "init", "-q")
        git(tmp, "config", "user.email", "f43@example.invalid")
        git(tmp, "config", "user.name", "F43")
        (tmp / LOT_FILE).parent.mkdir(parents=True)
        (tmp / LOT_FILE).write_text("class Lot {}\n")
        git(tmp, "add", ".")
        git(tmp, "commit", "-qm", "A")
        self.a = git(tmp, "rev-parse", "HEAD")
        (tmp / "docs.md").write_text("unrelated\n")
        git(tmp, "add", ".")
        git(tmp, "commit", "-qm", "B")
        self.b = git(tmp, "rev-parse", "HEAD")
        (tmp / LOT_FILE).write_text("class Lot { int x; }\n")
        git(tmp, "add", ".")
        git(tmp, "commit", "-qm", "C")
        self.c = git(tmp, "rev-parse", "HEAD")
        for request, task in (("req-11", "req11backend1"), ("req-12", "req12backend1")):
            run = tmp / "pilot/runs" / request
            run.mkdir(parents=True)
            (run / "chain_plan.json").write_text(json.dumps({"bindings": [
                {"lot_id": "SOL-001", "task_name": task,
                 "template_path": f"pilot/runs/{request}/templates/{task}.task.json"}]}))
            self.register(task, self.a, "Regla vigente del pedido " + request)
        # Decoys the generator must never open.
        (tmp / "pilot/holdouts").mkdir(parents=True)
        (tmp / "pilot/holdouts/req11backend1.oracle.json.age").write_text("x")
        (tmp / "pilot/runs/req-11/claude_meta").mkdir()
        (tmp / "pilot/runs/req-11/claude_meta/req11backend1.json").write_text(
            json.dumps({"exam_convention": "LF_S2_V2", "holdout_sha256": "f" * 64}))

    def register(self, task, base_sha, rule_text):
        native = self.root / "pilot/worker_v08/native_tasks" / (task + ".json")
        native.parent.mkdir(parents=True, exist_ok=True)
        native.write_text(json.dumps({"task_spec": {"base_head_sha": base_sha}}))
        context = self.root / ".lf/worker-context" / task
        context.mkdir(parents=True, exist_ok=True)
        (context / "reglas_negocio.json").write_bytes(rules(rule_text))

    def spec(self, base_sha):
        return {"base_head_sha": base_sha, "write_path_patterns": [LOT_FILE],
                "context_path_patterns": [".lf/worker-context/req11backend12/profile.md"],
                "protected_path_patterns": []}

    def comments_11(self):
        return [visible("req11backend1", SHA1, 1, comment_id=101),
                verdict("req11backend1", 9100000001, SHA1, 1, comment_id=102),
                visible("req11backend1", SHA2, 2, failed=(), result="PASS", comment_id=103),
                verdict("req11backend1", 9100000002, SHA2, 2, defect="NINGUNO", phase="NINGUNA",
                        comment_id=104)]

    def comments_12(self):
        return [visible("req12backend1", SHA3, 1, failed=("req12-secret-check",), comment_id=201),
                verdict("req12backend1", 9200000001, SHA3, 1, comment_id=202)]

    def render(self, comments, target_base, target_rules=None, request="req-11"):
        document = rm.build(self.root, request, comments)
        raw_rules = target_rules if target_rules is not None else rules(
            "Regla vigente del pedido " + request)
        return document, rm.render(document, target_task="req11backend12", original="req11backend1",
                                   target_rules_raw=raw_rules, target_spec=self.spec(target_base),
                                   changed=rm.git_changed_since(self.root, target_base))


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="f43-")
        self.fx = Fixture(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()


class Derivation(Base):
    def test_attempts_carry_the_public_fields_only(self):
        document = rm.build(self.fx.root, "req-11", self.fx.comments_11())
        first, second = document["attempts"]
        self.assertEqual(first["defect_type"], "DEFECTO_PROPUESTA")
        self.assertEqual(first["route_phase"], "VISIBLE")
        self.assertIsNone(first["obligation"])
        self.assertTrue(first["charged"])
        self.assertEqual(first["visible_failed"], ["std-be-05-spotless-check"])
        self.assertEqual(first["result"], "BLOCKED_OR_FAILED")
        self.assertEqual(first["base_head_sha"], self.fx.a)
        self.assertEqual(second["result"], "PASS")
        self.assertEqual(document["source_run_ids"], [9100000001, 9100000002])

    def test_fake_markers_from_another_author_are_ignored(self):
        forged = [verdict("req11backend1", 9100000009, SHA3, 3, author="someone", comment_id=900),
                  visible("req11backend1", SHA3, 3, author="someone", comment_id=901)]
        document = rm.build(self.fx.root, "req-11", self.fx.comments_11() + forged)
        self.assertNotIn(9100000009, document["source_run_ids"])
        self.assertNotIn(SHA3, json.dumps(document))
        # A bot comment whose body does not re-render byte for byte is not a marker.
        tampered = dict(verdict("req11backend1", 9100000008, SHA3, 3, comment_id=902))
        tampered["body"] = tampered["body"] + "\nextra"
        self.assertEqual(rm.build(self.fx.root, "req-11", [tampered])["attempts"], [])

    def test_request_without_markers_is_an_empty_memory_without_error(self):
        document = rm.build(self.fx.root, "req-11", [])
        self.assertEqual(document["attempts"], [])
        with mock.patch.dict(os.environ, {"LF_REQUEST_MEMORY": "1"}):
            md, status = rm.for_registration(self.fx.root, "req-11", "SOL-001", "req11backend12",
                                             self.fx.spec(self.fx.b), rules("x"),
                                             reader=lambda issue: [],
                                             out_dir=self.fx.root.parent / "f43-out-empty")
        self.assertIsNone(md)
        self.assertEqual(status, "REQUEST_MEMORY_EMPTY")

    def test_only_variants_or_successors_and_only_when_enabled(self):
        kwargs = dict(reader=lambda issue: self.fx.comments_11(),
                      out_dir=self.fx.root.parent / "f43-out")
        with mock.patch.dict(os.environ, {"LF_REQUEST_MEMORY": "0"}):
            self.assertEqual(rm.for_registration(self.fx.root, "req-11", "SOL-001", "req11backend12",
                                                 self.fx.spec(self.fx.b), None, **kwargs)[1],
                             "REQUEST_MEMORY_DISABLED")
        with mock.patch.dict(os.environ, {"LF_REQUEST_MEMORY": "1"}):
            self.assertEqual(rm.for_registration(self.fx.root, "req-11", "SOL-001", "req11backend1",
                                                 self.fx.spec(self.fx.b), None, **kwargs)[1],
                             "REQUEST_MEMORY_NOT_VARIANT")
            md, status = rm.for_registration(
                self.fx.root, "req-11", "SOL-001", "req11backend12", self.fx.spec(self.fx.b),
                rules("Regla vigente del pedido req-11"), **kwargs)
        self.assertTrue(status.startswith("REQUEST_MEMORY_ADDED:"))
        self.assertIn(b"std-be-05-spotless-check", md)
        written = (self.fx.root.parent / "f43-out" / "request_memory.json").read_bytes()
        self.assertEqual(status.split(":", 1)[1], hashlib.sha256(written).hexdigest())

    def test_reader_failure_never_blocks(self):
        def broken(issue):
            raise RuntimeError("network")
        with mock.patch.dict(os.environ, {"LF_REQUEST_MEMORY": "1"}):
            md, status = rm.for_registration(self.fx.root, "req-11", "SOL-001", "req11backend12",
                                             self.fx.spec(self.fx.b), None, reader=broken)
        self.assertIsNone(md)
        self.assertEqual(status, "REQUEST_MEMORY_READ_FAILED:RuntimeError")


class Validity(Base):
    def test_unrelated_base_change_keeps_the_entry_current(self):
        _, md = self.fx.render(self.fx.comments_11(), self.fx.b)
        self.assertEqual(md.count(b"- Estado: VIGENTE"), 2)

    def test_changed_rule_makes_the_entry_historical(self):
        _, md = self.fx.render(self.fx.comments_11(), self.fx.b, target_rules=rules("Regla nueva"))
        self.assertEqual(md.count(b"- Estado: HISTORICA (REGLA_CAMBIADA)"), 2)
        self.assertNotIn(b"VIGENTE\n", md)

    def test_base_that_touches_the_lot_is_historical_with_its_paths(self):
        _, md = self.fx.render(self.fx.comments_11(), self.fx.c)
        self.assertIn(("- Estado: HISTORICA (BASE_TOCA_EL_LOTE: `" + LOT_FILE + "`)").encode(), md)

    def test_the_targets_own_generated_context_is_not_a_lot_change(self):
        root = self.fx.root
        git(root, "checkout", "-q", "-b", "side", self.fx.b)
        own = root / ".lf/worker-context/req11backend12/profile.md"
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text("generated\n")
        git(root, "add", "-f", str(own))
        git(root, "commit", "-qm", "D")
        d = git(root, "rev-parse", "HEAD")
        _, md = self.fx.render(self.fx.comments_11(), d)
        self.assertEqual(md.count(b"- Estado: VIGENTE"), 2)

    def test_historical_obligation_is_never_presented_as_obligation(self):
        hidden = [verdict("req11backend1", 9100000003, SHA3, 3, phase="OCULTO",
                          obligation="REQ-SBX-ONE", comment_id=105)]
        _, current = self.fx.render(hidden, self.fx.b)
        self.assertIn(b"- Obligaci\xc3\xb3n publicada por S2: `REQ-SBX-ONE`", current)
        _, old = self.fx.render(hidden, self.fx.b, target_rules=rules("Regla nueva"))
        self.assertNotIn(b"REQ-SBX-ONE`", old)
        self.assertIn(b"no se presenta (entrada HISTORICA)", old)


class Privacy(Base):
    def test_output_carries_no_hidden_output_codes_signal_cases_or_times(self):
        document, md = self.fx.render(self.fx.comments_11(), self.fx.b)
        for text in (json.dumps(document, ensure_ascii=False), md.decode("utf-8")):
            self.assertNotIn(SENTINEL, text)
            lowered = text.lower()
            for word in FORBIDDEN:
                self.assertNotIn(word, lowered, word)
        # The input really carries the hidden returncode; the output never does.
        self.assertIn('"returncode": %d' % HIDDEN_RETURNCODE, self.fx.comments_11()[0]["body"])
        self.assertEqual(returncode_leaks(document, md.decode("utf-8")), [])

    def test_returncode_check_fails_when_the_memory_really_carries_77(self):
        """CHG-0800 negative case: a generator that copied the hidden returncode
        into the memory, as a JSON field, inside a JSON text or in the Markdown,
        is caught."""
        document, md = self.fx.render(self.fx.comments_11(), self.fx.b)
        text = md.decode("utf-8")
        body = self.fx.comments_11()[0]["body"]
        leaked = json.loads(body.split("```json\n", 1)[1].split("\n```", 1)[0])
        code = next(c["returncode"] for c in leaked["commands"] if c["status"] == "FAIL")
        self.assertEqual(code, HIDDEN_RETURNCODE)
        as_field = copy.deepcopy(document)
        as_field["attempts"][0]["exit_status"] = code
        self.assertIn("json-number", returncode_leaks(as_field, text))
        as_text = copy.deepcopy(document)
        as_text["attempts"][0]["visible_failed"] = [f"std-be-05-spotless-check (rc {code})"]
        self.assertTrue(returncode_leaks(as_text, text))
        in_markdown = text + f"- Código de salida del comando: {code}\n"
        self.assertEqual(returncode_leaks(document, in_markdown), ["markdown"])
        glued = text.replace("- Resultado: BLOCKED_OR_FAILED",
                             f"- Resultado: BLOCKED_OR_FAILED/rc{code}", 1)
        self.assertEqual(returncode_leaks(document, glued), ["markdown"])

    def test_returncode_check_ignores_hex_identifiers_that_contain_77(self):
        """CHG-0800: the instability cause. A git SHA or sha256 that happens to
        contain 77 is an identifier, not the returncode."""
        document, md = self.fx.render(self.fx.comments_11(), self.fx.b)
        unlucky = copy.deepcopy(document)
        unlucky["attempts"][0]["base_head_sha"] = "77" * 20
        unlucky["attempts"][0]["rule_sha256"] = "0" * 30 + "77" + "0" * 32
        text = md.decode("utf-8") + "- request_memory.json sha256: " + "ab77" * 16 + "\n"
        self.assertEqual(returncode_leaks(unlucky, text), [])
        # The old substring check would have failed on exactly this output.
        self.assertIn("77", json.dumps(unlucky) + text)

    def test_generator_never_opens_holdouts_or_claude_meta(self):
        opened = []
        real_open, real_read_bytes, real_read_text = builtins.open, Path.read_bytes, Path.read_text

        def spy_open(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        def spy_bytes(self):
            opened.append(str(self))
            return real_read_bytes(self)

        def spy_text(self, *args, **kwargs):
            opened.append(str(self))
            return real_read_text(self, *args, **kwargs)

        with mock.patch.object(builtins, "open", spy_open), \
                mock.patch.object(Path, "read_bytes", spy_bytes), \
                mock.patch.object(Path, "read_text", spy_text), \
                mock.patch.dict(os.environ, {"LF_REQUEST_MEMORY": "1"}):
            md, _ = rm.for_registration(self.fx.root, "req-11", "SOL-001", "req11backend12",
                                        self.fx.spec(self.fx.b), rules("x"),
                                        reader=lambda issue: self.fx.comments_11(),
                                        out_dir=self.fx.root.parent / "f43-out-spy")
        self.assertIsNotNone(md)
        self.assertTrue(opened)
        normalized = [p.replace("\\", "/") for p in opened]
        self.assertFalse([p for p in normalized if "/holdouts/" in p or "/claude_meta/" in p])


class Isolation(Base):
    def test_request_a_carries_nothing_of_request_b(self):
        mixed = self.fx.comments_11() + self.fx.comments_12()
        document, md = self.fx.render(mixed, self.fx.b)
        for text in (rm.canonical(document).decode("utf-8"), md.decode("utf-8")):
            for leak in ("req12", "req-12", SHA3, "req12-secret-check",
                         "Regla vigente del pedido req-12"):
                self.assertNotIn(leak, text)
            # CHG-0806: request B's comment and run ids are numbers; searched
            # as numbers so a sha256 of request A that contains "202" is not a leak.
            for number in ("9200000001", "201", "202"):
                self.assertFalse(number_in(text, number), number)

    def test_number_check_catches_ids_of_another_request(self):
        """CHG-0806: the number check still sees request B's ids wherever the
        memory would carry them, alone or glued to other text."""
        _, md = self.fx.render(self.fx.comments_11(), self.fx.b)
        text = md.decode("utf-8")
        for number in ("201", "202", "9200000001"):
            self.assertFalse(number_in(text, number), number)
            for leaked in (text.replace("- Comentarios de origen: 101", f"- Comentarios de origen: {number}, 101", 1),
                           text + f"- Runs de origen: {number}\n",
                           text + f"- Comentario #{number}\n",
                           text + f"- id={number};\n"):
                self.assertTrue(number_in(leaked, number), (number, leaked[-40:]))

    def test_number_check_ignores_hex_identifiers_that_contain_the_id(self):
        """CHG-0806: the instability cause (CI of PR #1106, run 47457363594):
        the request_memory.json sha256 of request A contained "202"."""
        _, md = self.fx.render(self.fx.comments_11(), self.fx.b)
        text = (md.decode("utf-8")
                + "- request_memory.json sha256: 36a2a648995e59966a34055d1905bda98d4202e9c236666e33b36779ac759eab\n"
                + "- SHA de propuesta: `" + "201" * 13 + "a`\n")
        for number in ("201", "202"):
            self.assertIn(number, text)          # the old substring check failed here
            self.assertFalse(number_in(text, number), number)

    def test_only_the_request_issue_is_read(self):
        seen = []
        with mock.patch.dict(os.environ, {"LF_REQUEST_MEMORY": "1"}):
            rm.for_registration(self.fx.root, "req-11", "SOL-001", "req11backend12",
                                self.fx.spec(self.fx.b), None,
                                reader=lambda issue: seen.append(issue) or self.fx.comments_11(),
                                out_dir=self.fx.root.parent / "f43-out-iso")
        self.assertEqual(seen, [11])


class Reproducible(Base):
    def test_regenerating_from_the_header_markers_gives_the_same_bytes(self):
        noise = self.fx.comments_12() + [{"id": 5, "user": {"login": "github-actions[bot]"},
                                           "body": "Pedido registrado"}]
        _, md = self.fx.render(self.fx.comments_11() + noise, self.fx.b)
        header = [l for l in md.decode("utf-8").splitlines() if l.startswith("- Comentarios de origen: ")][0]
        ids = {int(x) for x in header.split(": ", 1)[1].split(", ")}
        subset = [c for c in self.fx.comments_11() + noise if c["id"] in ids]
        random.Random(43).shuffle(subset)
        _, again = self.fx.render(subset, self.fx.b)
        self.assertEqual(md, again)


class VisibleRender(unittest.TestCase):
    def test_render_matches_the_publisher_byte_for_byte(self):
        posted = []
        feedback = {"schema_version": delivery.SCHEMA, "attempt": 1,
                    "kind": "VISIBLE_ACCEPTANCE_ONLY", "commands": [
                        {"name": "x", "status": "FAIL", "reason": "EXIT_NONZERO", "returncode": 1,
                         "stdout_excerpt": "á", "stderr_excerpt": ""}]}

        def run(*args):
            if args[:2] == ("gh", "api"):
                return "[]"
            posted.append(args[args.index("--body") + 1])
            return ""
        with mock.patch.object(delivery, "issue_for_task", lambda root, task: 11), \
                mock.patch.object(delivery, "request_state", lambda *a, **k: delivery.OPEN):
            delivery.publish(run, lambda route: {"number": 11, "state": "open"}, "o/r", ROOT,
                             "req11backend1", SHA1, 1, feedback, "FAIL")
        expected = rm.render_visible("req11backend1", SHA1, 1, "FAIL",
                                     delivery.parse_feedback(json.dumps(feedback).encode(), 1))
        self.assertEqual(posted, [expected])
        parsed = rm.parse_visible({"id": 1, "user": {"login": "github-actions[bot]"}, "body": posted[0]})
        self.assertEqual(parsed["visible_failed"], ["x"])


class Receipt(unittest.TestCase):
    MD = ("<!-- Memoria de pedido -->\n# Memoria del pedido req-11 para la tarea ex8\n"
          "- Estado: VIGENTE\n").encode()

    def test_hash_in_receipt_and_absent_is_unchanged(self):
        spec, files = base.run(base.task_spec(), request_memory=self.MD)
        receipt = json.loads(files[".lf/worker-context/ex8/receipt.json"])
        self.assertEqual(receipt["context_sha256"]["memoria_pedido.md"],
                         hashlib.sha256(self.MD).hexdigest())
        self.assertIn(".lf/worker-context/ex8/memoria_pedido.md", receipt["context_paths"])
        self.assertEqual(files[".lf/worker-context/ex8/memoria_pedido.md"], self.MD)
        # Old receipts: without the file, the registration is byte-identical.
        self.assertEqual(base.run(base.task_spec()), base.run(base.task_spec(), request_memory=None))
        old_spec, old_files = base.run(base.task_spec())
        self.assertNotIn("memoria_pedido.md", json.loads(
            old_files[".lf/worker-context/ex8/receipt.json"])["context_sha256"])

    def test_t4_replays_the_committed_bytes_unchanged(self):
        first, files = base.run(base.task_spec(), request_memory=self.MD)
        again, files2 = base.run(base.task_spec(),
                                 request_memory=files[".lf/worker-context/ex8/memoria_pedido.md"])
        self.assertEqual(first, again)
        self.assertEqual(files, files2)
        replay = (ROOT / "pilot/orchestrator/t4_admission.py").read_text("utf-8")
        self.assertIn('prefix + "memoria_pedido.md" in context_paths', replay)
        self.assertIn('{"request_memory": request_memory}', replay)

    def test_invalid_memory_is_refused(self):
        with self.assertRaises(Exception):
            base.run(base.task_spec(), request_memory=b"x" * 16_001)

    def test_lot_registration_is_disabled_without_the_flag(self):
        import native_lot_registration as nlr
        env = {k: v for k, v in os.environ.items() if k != "LF_REQUEST_MEMORY"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(nlr._lot_request_memory(ROOT, ROOT / "pilot/runs/req-1005",
                                                     {"id": "SOL-002"}, "req1005backend12", {}, {}),
                             (None, "REQUEST_MEMORY_DISABLED"))
        chain = (ROOT / ".github/workflows/chain-lots.yml").read_text("utf-8")
        self.assertIn('LF_REQUEST_MEMORY: "1"', chain)


if __name__ == "__main__":
    unittest.main()
