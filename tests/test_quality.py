import json
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

from tavik.frontend import FrontendError, compile_source, normalize
from tavik._core.lexer import LexError
from tavik._core.parser import ParseError
from tavik._core.runtime import Interpreter
from tavik.vm import TavikVM
from tavik.compiler import ToolchainError, build_native, emit_llvm, emit_mir

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOTS = ROOT / "tests" / "snapshots"

SNAPSHOT_SOURCE = """import std::io
import std::string
import std::math

fn add(a: i32, b: i32) -> i32 !{} {
    return a + b
}

fn main() -> i32 !{io} {
    var i: i32 = 0
    var total: i32 = 0
    while i < 4 {
        if i % 2 == 0 {
            total = add(total, i)
        } else {
            total += 1
        }
        i += 1
    }
    io::println(total)
    io::println(string::concat("t", "v"))
    io::println(math::floor(2.9))
    return total
}
"""

SNAPSHOT_BAD_SOURCE = """fn broken(x: i32) -> i32 !{} {
    let value: bool = x + true
    return missing
}
"""


def portable_ir(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if line.startswith("target triple") or line.startswith("target datalayout"):
            key = line.split("=", 1)[0].strip()
            lines.append(f'{key} = "<host>"')
        else:
            lines.append(line)
    return "\n".join(lines) + "\n"


def normalized_output(values) -> list[str]:
    result = []
    for value in values:
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif isinstance(value, float):
            rendered = format(value, ".9g")
        else:
            rendered = str(value)
        if rendered.lower() in {"true", "false"}:
            rendered = rendered.lower()
        result.append(rendered)
    return result


class SnapshotTests(unittest.TestCase):
    def test_diagnostic_snapshot_is_deterministic(self):
        expected = json.loads((SNAPSHOTS / "diagnostics.json").read_text(encoding="utf-8"))
        for _ in range(2):
            result = compile_source(SNAPSHOT_BAD_SOURCE, "broken.tvk")
            actual = [
                {
                    "code": item.code,
                    "line": item.line,
                    "column": item.column,
                    "severity": item.severity,
                    "message": item.message,
                }
                for item in result.diagnostics
            ]
            self.assertEqual(actual, expected)

    def test_mir_snapshot_is_deterministic(self):
        expected = (SNAPSHOTS / "sample.mir").read_text(encoding="utf-8")
        first = emit_mir(SNAPSHOT_SOURCE, file="sample.tvk")
        second = emit_mir(SNAPSHOT_SOURCE, file="sample.tvk")
        self.assertEqual(first, second)
        self.assertEqual(first, expected)

    def test_llvm_ir_snapshot_is_deterministic(self):
        expected = (SNAPSHOTS / "sample.ll").read_text(encoding="utf-8")
        first = portable_ir(emit_llvm(SNAPSHOT_SOURCE, file="sample.tvk"))
        second = portable_ir(emit_llvm(SNAPSHOT_SOURCE, file="sample.tvk"))
        self.assertEqual(first, second)
        self.assertEqual(first, expected)


class DifferentialMatrixTests(unittest.TestCase):
    PROGRAMS = {
        "scalars": """import std::io
fn fib(n: i32) -> i32 !{} {
    if n < 2 {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}
fn main() -> i32 !{io} {
    io::println(fib(10))
    var i: i32 = 0
    var total: i32 = 0
    while i < 5 {
        total += i
        i += 1
    }
    io::println(total)
    io::println(false || true)
    io::println(false && (1.0 / 0.0 > 1.0))
    return 0
}
""",
        "stdlib": """import std::io
import std::string
import std::math
fn main() -> i32 !{io} {
    io::println(len("é"))
    io::println(string::len("é"))
    io::println(string::contains("tavik", "vi"))
    io::println(string::starts_with("tavik", "ta"))
    io::println(string::ends_with("tavik", "ik"))
    io::println(string::concat("ta", "vik"))
    io::println("abc" < "abd")
    io::println("abc" == "abc")
    io::println(math::sqrt(9.0) == 3.0)
    io::println(math::pow(2.0, 3.0) == 8.0)
    io::println(math::floor(2.9))
    io::println(math::ceil(2.1))
    return 0
}
""",
        "control_flow": """import std::io
fn classify(n: i32) -> i32 !{} {
    if n < 0 {
        return 0 - 1
    } else {
        if n == 0 {
            return 0
        }
    }
    return 1
}
fn main() -> i32 !{io} {
    var i: i32 = 0 - 2
    var sum: i32 = 0
    while i <= 2 {
        sum += classify(i)
        i += 1
    }
    io::println(sum)
    io::println(sum == 0)
    return 0
}
""",
    }

    def run_interpreters(self, source: str):
        checked = compile_source(source, "matrix.tvk")
        errors = [d for d in checked.diagnostics if d.severity == "error"]
        self.assertEqual(errors, [])
        interpreter_out: list[object] = []
        Interpreter(checked.program, output=interpreter_out.append).run()
        vm_out: list[object] = []
        TavikVM(checked.program, output=vm_out.append).run()
        return normalized_output(interpreter_out), normalized_output(vm_out)

    def test_interpreter_vm_native_outputs_match(self):
        for name, source in self.PROGRAMS.items():
            with self.subTest(program=name), tempfile.TemporaryDirectory() as tmp:
                interpreter_out, vm_out = self.run_interpreters(source)
                exe = build_native(source, Path(tmp) / name, file=name + ".tvk")
                proc = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                native_out = normalized_output(proc.stdout.strip().splitlines())
                self.assertEqual(interpreter_out, vm_out)
                self.assertEqual(vm_out, native_out)


class FuzzSmokeTests(unittest.TestCase):
    TOKENS = [
        "fn", "main", "(", ")", "{", "}", "let", "mut", "var", "x", "=", "1",
        "+", "-", "true", "false", "if", "else", "while", "return", ":", "i32",
        "bool", "Text", "String", "->", "!{io}", "shape", "struct", "enum",
        "match", "some", "none", "ok", "err", "try", '"a"', "import", "std::io",
        "std::string", "std::math", "string::len", "math::sqrt", "between",
        "and", "or", "::", ".", "_", "[", "]", ",", ";", "\n", " ", "//",
        "\\", "é",
    ]
    CORPUS = [
        "fn main() -> Unit !{} {\n",
        'fn main() -> Unit !{} {\n    let x: String = "unterminated\n}\n',
        "fn main() -> Unit !{} { let x = (((1 + 2 }\n",
        "import std::unknown\nfn main() -> Unit !{} {}\n",
        "fn f<T>(x: T) -> T !{} { return x }\n",
        "fn main() -> Unit !{} {\n    match 1 {\n        1 => {}\n    }\n}\n",
        "fn main() -> Unit !{} {\n    let x: Option<Option<i32>> = none\n}\n",
        "fn main() -> Unit !{} {\n    let x = 1 / 0\n}\n",
        "/////\nfn main() -> Unit !{} {}\n",
    ]

    def compile_outcome(self, source: str) -> str:
        try:
            result = compile_source(source, "fuzz.tvk")
            return "diag:" + ",".join(sorted(d.code for d in result.diagnostics if d.severity == "error"))
        except FrontendError:
            return "frontend-error"
        except ParseError:
            return "parse-error"
        except LexError:
            return "lex-error"
        except Exception as exc:  # pragma: no cover - failure path
            self.fail(f"unhandled {type(exc).__name__} for source {source!r}: {exc}")

    def test_corpus_and_seeded_random_sources_never_crash(self):
        for source in self.CORPUS:
            self.assertTrue(self.compile_outcome(source))
        def run(seed: int, iterations: int) -> list[str]:
            rng = random.Random(seed)
            outcomes = []
            for _ in range(iterations):
                source = " ".join(rng.choice(self.TOKENS) for _ in range(rng.randint(1, 28)))
                outcomes.append(self.compile_outcome(source))
            return outcomes

        first = run(20261231, 150)
        second = run(20261231, 150)
        self.assertEqual(first, second)

    def test_normalize_preserves_strings_and_line_count(self):
        source = (
            'fn main() -> Unit !{} {\n'
            '    let text: String = "std::string::len && io::println let mut"\n'
            '}\n'
        )
        normalized = normalize(source)
        self.assertEqual(normalized.count("\n"), source.count("\n"))
        self.assertIn('"std::string::len && io::println let mut"', normalized)
        self.assertIn("let text: Text", normalized)


class UnsupportedConstructTests(unittest.TestCase):
    def rejection_message(self, source: str) -> str:
        try:
            result = compile_source(source, "unsupported.tvk")
        except (FrontendError, ParseError, LexError) as exc:
            return str(exc)
        errors = [d for d in result.diagnostics if d.severity == "error"]
        if errors:
            return errors[0].message
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolchainError) as ctx:
                build_native(source, Path(tmp) / "bad", file="unsupported.tvk")
            return str(ctx.exception)

    def test_unsupported_language_surface_fails_with_diagnostics(self):
        cases = {
            "unsupported_module": (
                "import std::fs\nfn main() -> Unit !{} {}\n",
                "not implemented",
            ),
            "async": (
                "async fn fetch() -> i32 !{} { return 1 }\nfn main() -> Unit !{} {}\n",
                "async functions are not implemented",
            ),
            "native_deadline": (
                "fn frame() within 8ms { }\nfn main() -> i32 !{} { return 0 }\n",
                "within-deadlines",
            ),
            "recursive_enum_layout": (
                "enum List { Nil, Cons(List) }\nfn main() -> Unit !{} {\n"
                "    let x: List = List.Cons(List.Nil)\n}\n",
                "recursive enum",
            ),
            "printing_enum": (
                "import std::io\nenum Color { Red, Blue }\nfn main() -> Unit !{io} {\n"
                "    io::println(Color.Red)\n}\n",
                "print does not support type",
            ),
        }
        for name, (source, expected) in cases.items():
            with self.subTest(case=name):
                message = self.rejection_message(source)
                self.assertIn(expected, message)
                self.assertTrue(message.strip())

    def test_borrowed_parameter_escape_is_rejected(self):
        source = (
            "struct P { x: i32 }\n"
            "fn take(view p: P) -> P !{} { return p }\n"
            "fn main() -> Unit !{} {}\n"
        )
        result = compile_source(source, "borrowed_escape.tvk")
        errors = [d for d in result.diagnostics if d.severity == "error"]
        self.assertTrue(errors)
        self.assertIn("OWNERSHIP_BORROW_ESCAPE_001", [d.code for d in errors])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ToolchainError):
                build_native(source, Path(tmp) / "borrowed_escape", file="borrowed_escape.tvk")

    def test_surface_fails_deadline_and_fails_clause_are_rejected(self):
        for source in (
            "fn read() -> i32 fails IoError { return 1 }\nfn main() -> Unit !{} {}\n",
            "fn frame() -> i32 !{} within 8ms { return 1 }\nfn main() -> Unit !{} {}\n",
        ):
            with self.assertRaises((FrontendError, ParseError, LexError)):
                compile_source(source, "unsupported.tvk")


if __name__ == "__main__":
    unittest.main()
