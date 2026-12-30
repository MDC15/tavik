from pathlib import Path
import tempfile
import unittest

from tavik.frontend import compile_source, normalize
from tavik.compiler import build_native, emit_llvm, ToolchainError

ROOT = Path(__file__).resolve().parents[1]

class FrontendTests(unittest.TestCase):
    def test_hello_checks(self):
        source = (ROOT / "examples/hello.tvk").read_text()
        result = compile_source(source, "hello.tvk")
        self.assertFalse([d for d in result.diagnostics if d.severity == "error"])

    def test_mutable_binding_normalizes(self):
        normalized = normalize('fn main() -> Unit !{} {\n let mut count: i32 = 0\n count += 1\n}\n')
        self.assertIn("var count: Int", normalized)

    def test_generic_type_arguments_normalize(self):
        source = (
            "struct Boxed { value: Option<i32> }\n"
            "fn find(flag: bool) -> Option<i32> !{} {\n"
            "    if flag { return some(1) } else { return none }\n"
            "}\n"
            "fn main() -> Unit !{} {\n"
            "    let result: Option<i32> = find(true)\n"
            "    let boxed = Boxed(value: result)\n"
            "    if let item = boxed.value { assert(item == 1) }\n"
            "}\n"
        )
        normalized = normalize(source)
        self.assertIn("shape Boxed { value: Option<Int> }", normalized)
        self.assertIn("returns Option<Int>", normalized)
        self.assertIn("let result: Option<Int>", normalized)
        result = compile_source(source, "option.tvk")
        self.assertFalse([d for d in result.diagnostics if d.severity == "error"])

    def test_bad_type_is_rejected(self):
        result = compile_source('fn main() -> Unit !{} {\n let x: i32 = true\n}\n', "bad.tvk")
        self.assertTrue(any(d.severity == "error" for d in result.diagnostics))

    def test_native_build_and_run(self):
        source = (ROOT / "examples/hello.tvk").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            output = build_native(source, Path(tmp) / "hello", file="hello.tvk")
            import subprocess
            proc = subprocess.run([str(output)], text=True, capture_output=True, check=True)
            self.assertEqual(proc.stdout.strip(), "Hello from Tavik!")


    def test_unimplemented_import_is_rejected(self):
        from tavik.frontend import FrontendError
        with self.assertRaises(FrontendError):
            normalize("import std::net\nfn main() -> Unit !{} {}\n")

    def test_integer_main_entry_builds_and_returns_status(self):
        source = "fn main() -> i32 !{} {\n    return 0\n}\n"
        with tempfile.TemporaryDirectory() as tmp:
            output = build_native(source, Path(tmp) / "main", file="main.tvk")
            import subprocess
            proc = subprocess.run([str(output)], check=False)
            self.assertEqual(proc.returncode, 0)

    def test_emit_llvm(self):
        source = (ROOT / "examples/hello.tvk").read_text()
        ir = emit_llvm(source, file="hello.tvk")
        self.assertIn("define", ir)
        self.assertIn("@main", ir)

if __name__ == "__main__":
    unittest.main()
