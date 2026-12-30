from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path

from tavik._core.parser import parse, ParseError
from tavik._core.lexer import LexError
from tavik._core.checker import check_program
from tavik._core.runtime import Interpreter, TavikRuntimeError
from tavik._core.node_index import build_index, revision
from tavik._core.patching import apply_patch, PatchError
from tavik._core.formatter import format_program, source_has_line_comments


def diagnostics(source: str):
    return check_program(parse(source), source, "test.tvk")


def error_codes(source: str):
    return {d.code for d in diagnostics(source) if d.severity == "error"}


class ParserTests(unittest.TestCase):
    def test_function_shape_and_contract_parse(self):
        source = '''shape User {\n  health: Int between 0 and 100\n}\nfn main() uses io {\n  var user = User(health: 80)\n  print(user.health)\n}\n'''
        program = parse(source)
        self.assertEqual(len(program.declarations), 2)

    def test_rejects_unknown_top_level_construct(self):
        with self.assertRaises(ParseError):
            parse('app Test { deny process }')

    def test_rejects_unterminated_string(self):
        with self.assertRaises(LexError):
            parse('fn main() { print("oops) }')

    def test_formatter_comment_guard_ignores_comment_markers_in_strings(self):
        self.assertTrue(source_has_line_comments('fn main() { // comment\n }'))
        self.assertFalse(source_has_line_comments('fn main() { print("https://example.test") }'))

    def test_statement_after_if_without_else_is_not_consumed(self):
        source = '''fn main() {\n  var x = 0\n  if true { x = 1 }\n  x += 2\n}\n'''
        program = parse(source)
        self.assertEqual(check_program(program, source), [])

    def test_formatter_is_idempotent_and_round_trips(self):
        source = '''fn main() uses io {
 print("hello");
 if true { print("world") } else { print("!") }
}
'''
        formatted = format_program(parse(source))
        self.assertEqual(format_program(parse(formatted)), formatted)
        self.assertEqual(check_program(parse(formatted), formatted), [])


class TypeCheckerTests(unittest.TestCase):
    def test_effect_must_be_declared(self):
        source = '''fn main() {\n  print("hi")\n}\n'''
        self.assertIn("EFFECT_MISSING_001", error_codes(source))

    def test_effects_propagate_through_call_graph(self):
        source = '''fn emit() uses io { print("x") }\nfn main() { emit() }\n'''
        self.assertIn("EFFECT_MISSING_001", error_codes(source))

    def test_error_call_requires_try_and_failure_declaration(self):
        source = '''fn readText(path: Text) returns Text uses disk fails IoError {\n  return disk.read(path)\n}\n'''
        self.assertIn("ERROR_TRY_REQUIRED_001", error_codes(source))

    def test_units_are_dimension_checked(self):
        source = '''fn bad() returns Duration {\n  return 1ms + 2px\n}\n'''
        self.assertIn("TYPE_BINARY_002", error_codes(source))

    def test_tight_deadline_rejects_blocking_effect(self):
        source = '''fn readText(path: Text) returns Text uses disk fails IoError {\n  return try disk.read(path)\n}\nfn frame() returns Text uses disk fails IoError within 8ms {\n  return try readText("asset.txt")\n}\n'''
        self.assertIn("EFFECT_DEADLINE_001", error_codes(source))

    def test_contract_type_must_be_boolean(self):
        source = '''fn f(x: Int) requires x { return x }\n'''
        self.assertIn("CONTRACT_TYPE_001", error_codes(source))

    def test_unknown_type_rejected(self):
        source = '''fn f(x: Mystery) { }\n'''
        self.assertIn("TYPE_UNKNOWN_001", error_codes(source))

    def test_non_unit_function_must_return_on_all_paths(self):
        source = "fn f(flag: Bool) returns Int {\n  if flag { return 1 }\n}\n"
        self.assertIn("TYPE_RETURN_MISSING_001", error_codes(source))


class RuntimeTests(unittest.TestCase):
    def test_inout_contract_and_shape_invariant(self):
        source = '''shape User {\n  health: Int between 0 and 100\n}\nfn heal(inout user: User, amount: Int)\n  requires amount >= 0\n  ensures user.health between 0 and 100\n{\n  user.health = min(100, user.health + amount)\n}\nfn main() uses io {\n  var user = User(health: 70)\n  heal(user, 20)\n  print(user.health)\n}\n'''
        output = []
        program = parse(source)
        self.assertEqual(check_program(program, source), [])
        Interpreter(program, output.append).run()
        self.assertEqual(output, ["90"])

    def test_option_and_if_let(self):
        source = '''fn find(found: Bool) returns Option<Int> {\n  if found { return some(7) } else { return none }\n}\nfn main() uses io {\n  let result = find(true)\n  if let value = result { print(value) } else { print("none") }\n}\n'''
        output = []
        program = parse(source)
        self.assertEqual(check_program(program, source), [])
        Interpreter(program, output.append).run()
        self.assertEqual(output, ["7"])

    def test_precondition_failure_stops_execution(self):
        source = '''fn positive(x: Int) requires x > 0 { }\nfn main() { positive(0) }\n'''
        program = parse(source)
        self.assertEqual(check_program(program, source), [])
        with self.assertRaisesRegex(TavikRuntimeError, "precondition failed"):
            Interpreter(program, lambda _: None).run()

    def test_shape_constraint_checked_at_runtime(self):
        source = '''shape User { health: Int between 0 and 100 }\nfn main() { let u = User(health: 101) }\n'''
        program = parse(source)
        self.assertEqual(check_program(program, source), [])
        with self.assertRaisesRegex(TavikRuntimeError, "shape invariant failed"):
            Interpreter(program, lambda _: None).run()


class PatchTests(unittest.TestCase):
    def test_rename_symbol_patch_and_revision(self):
        source = 'fn greet() returns Text { return "hi" }\nfn main() uses io { print(greet()) }\n'
        with tempfile.TemporaryDirectory() as td:
            file = Path(td) / "main.tvk"
            file.write_text(source, encoding="utf-8")
            patch = {"schema_version": 1, "base_revision": revision(source), "operation": "rename_symbol",
                     "payload": {"old_name": "greet", "new_name": "salute"}}
            patch_file = Path(td) / "patch.json"
            patch_file.write_text(json.dumps(patch), encoding="utf-8")
            result = apply_patch(str(file), str(patch_file))
            updated = file.read_text(encoding="utf-8")
            self.assertEqual(result["status"], "applied")
            self.assertIn("fn salute", updated)
            self.assertIn("salute()", updated)
            self.assertEqual(check_program(parse(updated), updated), [])

    def test_insert_before_uses_node_id(self):
        source = 'fn main() uses io {\n  print("world")\n}\n'
        with tempfile.TemporaryDirectory() as td:
            file = Path(td) / "main.tvk"
            file.write_text(source, encoding="utf-8")
            program = parse(source)
            idx = build_index(program, source, file.name)
            statement = next(n for n in idx["nodes"] if n["kind"] == "expr")
            patch = {"schema_version": 1, "base_revision": revision(source), "operation": "insert_before",
                     "target_node_id": statement["node_id"], "expected_kind": "statement",
                     "payload": {"source": 'print("hello")'}}
            patch_file = Path(td) / "patch.json"
            patch_file.write_text(json.dumps(patch), encoding="utf-8")
            apply_patch(str(file), str(patch_file))
            updated = file.read_text(encoding="utf-8")
            self.assertLess(updated.index('print("hello")'), updated.index('print("world")'))
            self.assertEqual(check_program(parse(updated), updated), [])

    def test_node_ids_survive_whitespace_only_changes(self):
        source_a = 'fn main() uses io {\n  print("x")\n}\n'
        source_b = 'fn main() uses io {\n    print ( "x" )\n}\n'
        idx_a = build_index(parse(source_a), source_a, "main.tvk")
        idx_b = build_index(parse(source_b), source_b, "main.tvk")
        ids_a = {n["kind"]: n["node_id"] for n in idx_a["nodes"]}
        ids_b = {n["kind"]: n["node_id"] for n in idx_b["nodes"]}
        self.assertEqual(ids_a, ids_b)

    def test_replace_body_patch_rechecks_and_commits(self):
        source = 'fn value() returns Int { return 1 }\nfn main() { }\n'
        with tempfile.TemporaryDirectory() as td:
            file = Path(td) / "main.tvk"
            file.write_text(source, encoding="utf-8")
            idx = build_index(parse(source), source, file.name)
            fn_node = next(n for n in idx["nodes"] if n["kind"] == "function" and n.get("name") == "value")
            patch = {"schema_version": 1, "base_revision": revision(source), "operation": "replace_body",
                     "target_node_id": fn_node["node_id"], "payload": {"source": "return 2"}}
            patch_file = Path(td) / "patch.json"
            patch_file.write_text(json.dumps(patch), encoding="utf-8")
            apply_patch(str(file), str(patch_file))
            updated = file.read_text(encoding="utf-8")
            self.assertIn("return 2", updated)
            self.assertEqual(check_program(parse(updated), updated), [])

    def test_stale_patch_is_rejected(self):
        source = 'fn main() {}\n'
        with tempfile.TemporaryDirectory() as td:
            file = Path(td) / "main.tvk"
            file.write_text(source, encoding="utf-8")
            patch = {"schema_version": 1, "base_revision": "sha256:stale", "operation": "rename_symbol",
                     "payload": {"old_name": "main", "new_name": "run"}}
            patch_file = Path(td) / "patch.json"
            patch_file.write_text(json.dumps(patch), encoding="utf-8")
            with self.assertRaisesRegex(PatchError, "stale patch"):
                apply_patch(str(file), str(patch_file))


if __name__ == "__main__":
    unittest.main(verbosity=2)
