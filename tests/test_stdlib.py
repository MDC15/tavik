import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tavik.frontend import FrontendError, compile_source, normalize
from tavik._core.runtime import Interpreter
from tavik.vm import TavikVM
from tavik.compiler import ToolchainError, build_native

ROOT = Path(__file__).resolve().parents[1]

STDLIB_SOURCE = """
import std::io
import std::string
import std::math

fn main() -> i32 !{io} {
    io::println(string::len("tavik"))
    io::println(string::contains("hello world", "world"))
    io::println(string::contains("hello", "xyz"))
    io::println(string::starts_with("tavik", "ta"))
    io::println(string::ends_with("tavik", "vik"))
    io::println(string::ends_with("tavik", "longer"))
    io::println(string::concat("ta", "vik"))
    io::println("ta" + "vik")
    io::println("abc" == "abc")
    io::println("abc" != "abd")
    io::println("abc" < "abd")
    io::println(math::sqrt(9.0) == 3.0)
    io::println(math::pow(2.0, 3.0) == 8.0)
    io::println(math::floor(2.9))
    io::println(math::ceil(2.1))
    io::println(math::sin(0.0) == 0.0)
    io::println(math::cos(0.0) == 1.0)
    io::println(math::log(1.0) == 0.0)
    io::println(math::exp(0.0) == 1.0)
    return 0
}
"""


def normalize_output(lines):
    result = []
    for item in lines:
        low = str(item).lower()
        if low in {"true", "false"}:
            result.append(low)
            continue
        try:
            result.append(f"{float(item):g}")
        except ValueError:
            result.append(str(item))
    return result


class StdlibTests(unittest.TestCase):
    def test_imports_and_qualified_calls_normalize(self):
        normalized = normalize(
            "import std::string\nimport std::math\n"
            "fn f() -> i32 !{} { return string::len(\"abc\") + math::floor(1.5) }\n"
        )
        self.assertIn("string.len(\"abc\")", normalized)
        self.assertIn("math.floor(1.5)", normalized)
        normalized = normalize(
            "import std::string\nimport std::math\n"
            "fn f() -> i32 !{} { return std::string::len(\"abc\") }\n"
        )
        self.assertIn("string.len(\"abc\")", normalized)

    def test_interpreter_vm_and_native_match(self):
        checked = compile_source(STDLIB_SOURCE, "stdlib.tvk")
        self.assertFalse([d for d in checked.diagnostics if d.severity == "error"])
        interp_out: list[str] = []
        Interpreter(checked.program, output=interp_out.append).run()
        vm_raw: list[object] = []
        TavikVM(checked.program, output=vm_raw.append).run()
        expected = normalize_output(
            ["5", "true", "false", "true", "true", "false", "tavik", "tavik",
             "true", "true", "true", "true", "true", "2", "3", "true", "true", "true", "true"]
        )
        self.assertEqual(normalize_output(interp_out), expected)
        self.assertEqual(normalize_output(vm_raw), expected)
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_native(STDLIB_SOURCE, Path(tmp) / "stdlib", file="stdlib.tvk")
            proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            self.assertEqual(normalize_output(proc.stdout.strip().splitlines()), expected)

    def test_utf8_len_and_math_domain_edges_match_across_engines(self):
        source = """
import std::io
import std::string
import std::math

fn main() -> i32 !{io} {
    io::println(string::len("é"))
    io::println(len("é"))
    assert(math::sqrt(-1.0) != math::sqrt(-1.0))
    assert(math::log(0.0) < -1.0)
    assert(math::pow(2.0, 10000.0) > 1.0)
    return 0
}
"""
        checked = compile_source(source, "math_edges.tvk")
        self.assertFalse([d for d in checked.diagnostics if d.severity == "error"])
        interp_out: list[object] = []
        Interpreter(checked.program, output=interp_out.append).run()
        vm_out: list[object] = []
        TavikVM(checked.program, output=vm_out.append).run()
        self.assertEqual(normalize_output(interp_out), ["2", "2"])
        self.assertEqual(normalize_output(vm_out), ["2", "2"])
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_native(source, Path(tmp) / "math_edges", file="math_edges.tvk")
            proc = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(normalize_output(proc.stdout.strip().splitlines()), ["2", "2"])

    def test_stdlib_language_test_file_runs_through_cli(self):
        proc = subprocess.run(
            [sys.executable, "-m", "tavik", "test", str(ROOT / "tests/stdlib_test.tvk")],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("3 passed, 0 failed", proc.stdout)

    def test_negative_type_diagnostics(self):
        cases = {
            "contains": ('string::contains("abc", 1)', "TYPE_ARGUMENT_001"),
            "sqrt": ("math::sqrt(\"9\")", "TYPE_ARGUMENT_001"),
            "floor": ("math::floor(true)", "TYPE_ARGUMENT_001"),
            "arity": ("string::concat(\"a\")", "CALL_ARITY_001"),
            "text_subtract": ('"a" - "b"', "TYPE_BINARY_002"),
        }
        for name, (expression, code) in cases.items():
            source = f"fn main() -> Unit !{{}} {{\n    let value = {expression}\n}}\n"
            result = compile_source(source, name + ".tvk")
            self.assertIn(code, [d.code for d in result.diagnostics if d.severity == "error"], name)

    def test_unimplemented_stdlib_modules_rejected_explicitly(self):
        for module in ("std::collections", "std::fs", "std::time", "std::net"):
            with self.assertRaises(FrontendError, msg=module):
                normalize(f"import {module}\nfn main() -> Unit !{{}} {{}}\n")

    def test_legacy_c_backend_rejects_stdlib_builtins_explicitly(self):
        source = (
            "import std::string\n"
            "fn main() -> Unit !{} { let n = string::len(\"abc\") }\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ToolchainError, "does not support call 'string.len'"):
                build_native(source, Path(tmp) / "c_stdlib", file="c_stdlib.tvk", backend="c")


if __name__ == "__main__":
    unittest.main()
