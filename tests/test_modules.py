import subprocess
import tempfile
import unittest
from pathlib import Path

from tavik._core.runtime import Interpreter
from tavik.compiler import build_native, emit_mir
from tavik.frontend import FrontendError, compile_source


class ModuleTests(unittest.TestCase):
    def write_tree(self, root: Path, files: dict[str, str]) -> Path:
        for relative, content in files.items():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return root / "main.tvk"

    def test_local_modules_run_in_interpreter_and_native(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = self.write_tree(root, {
                "geometry.tvk": (
                    "pub struct Point { x: i32, y: i32 }\n"
                    "pub fn area_scale(p: Point, factor: i32) -> i32 !{} {\n"
                    "    return (p.x + p.y) * factor\n"
                    "}\n"
                    "fn secret() -> i32 !{} { return 42 }\n"
                    "pub enum Color { Red, Blue }\n"
                    "pub trait Show { fn show(self: Self) -> String !{} }\n"
                    "impl Show for Point {\n"
                    "    fn show(self: Self) -> String !{} { return \"point\" }\n"
                    "}\n"
                ),
                "pkg/util.tvk": (
                    "pub fn twice(value: i32) -> i32 !{} {\n"
                    "    return value * 2\n"
                    "}\n"
                ),
                "extra.tvk": (
                    "import geometry\n"
                    "import pkg::util\n"
                    "pub fn describe(c: geometry::Color) -> String !{} {\n"
                    "    match c {\n"
                    "        geometry::Color.Red => { return \"red\" }\n"
                    "        geometry::Color.Blue => { return \"blue\" }\n"
                    "    }\n"
                    "}\n"
                    "pub fn double_twice(value: i32) -> i32 !{} {\n"
                    "    return util::twice(util::twice(value))\n"
                    "}\n"
                ),
                "main.tvk": (
                    "import std::io\n"
                    "import geometry\n"
                    "import extra\n"
                    "fn main() -> i32 !{io} {\n"
                    "    let p: geometry::Point = geometry::Point(x: 2, y: 3)\n"
                    "    io::println(p.show())\n"
                    "    io::println(geometry::area_scale(p, 4))\n"
                    "    io::println(extra::describe(geometry::Color.Red))\n"
                    "    io::println(extra::double_twice(5))\n"
                    "    return 0\n"
                    "}\n"
                ),
            })
            source = main.read_text(encoding="utf-8")
            checked = compile_source(source, str(main))
            self.assertEqual([d for d in checked.diagnostics if d.severity == "error"], [])
            output: list[str] = []
            Interpreter(checked.program, output=output.append).run()
            expected = ["point", "20", "red", "20"]
            self.assertEqual(output, expected)
            mir = emit_mir(source, file=str(main))
            self.assertIn("geometry", mir)
            self.assertIn("twice", mir)
            with tempfile.TemporaryDirectory() as outdir:
                exe = build_native(source, Path(outdir) / "modules", file=str(main))
                proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
                self.assertEqual(proc.stdout.strip().splitlines(), expected)

    def test_same_named_declarations_in_different_modules_do_not_collide(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = self.write_tree(root, {
                "alpha.tvk": "pub fn helper() -> i32 !{} { return 1 }\n",
                "beta.tvk": "pub fn helper() -> i32 !{} { return 2 }\n",
                "main.tvk": (
                    "import alpha\n"
                    "import beta\n"
                    "fn main() -> i32 !{} {\n"
                    "    return alpha::helper() + beta::helper()\n"
                    "}\n"
                ),
            })
            checked = compile_source(main.read_text(encoding="utf-8"), str(main))
            self.assertEqual([d for d in checked.diagnostics if d.severity == "error"], [])
            output: list[str] = []
            value = Interpreter(checked.program).run()
            self.assertEqual(value, 3)

    def test_visibility_and_missing_member_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "geometry.tvk").write_text(
                "pub struct Point { x: i32 }\n"
                "fn secret() -> i32 !{} { return 42 }\n",
                encoding="utf-8",
            )
            cases = {
                "private_function": (
                    "import geometry\n"
                    "fn main() -> i32 !{} {\n"
                    "    return geometry::secret()\n"
                    "}\n",
                    "MODULE_PRIVATE_001",
                    3,
                ),
                "private_type": (
                    "import geometry\n"
                    "fn main() -> i32 !{} {\n"
                    "    let x: geometry::Missing = 1\n"
                    "    return 0\n"
                    "}\n",
                    "MODULE_MEMBER_UNKNOWN_001",
                    3,
                ),
                "missing_member": (
                    "import geometry\n"
                    "fn main() -> i32 !{} {\n"
                    "    return geometry::nope()\n"
                    "}\n",
                    "MODULE_MEMBER_UNKNOWN_001",
                    3,
                ),
            }
            for name, (source, code, line) in cases.items():
                with self.subTest(case=name):
                    path = root / f"{name}.tvk"
                    path.write_text(source, encoding="utf-8")
                    result = compile_source(source, str(path))
                    matching = [d for d in result.diagnostics if d.code == code]
                    self.assertTrue(matching, [d.code for d in result.diagnostics])
                    self.assertEqual(matching[0].file, str(path))
                    self.assertEqual(matching[0].line, line)

    def test_diagnostics_in_imported_module_point_to_module_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = self.write_tree(root, {
                "broken.tvk": (
                    "pub fn bad() -> i32 !{} {\n"
                    "    let value: bool = 1 + true\n"
                    "    return value\n"
                    "}\n"
                ),
                "main.tvk": (
                    "import broken\n"
                    "fn main() -> i32 !{} { return broken::bad() }\n"
                ),
            })
            result = compile_source(main.read_text(encoding="utf-8"), str(main))
            errors = [d for d in result.diagnostics if d.severity == "error"]
            self.assertTrue(errors)
            module_errors = [d for d in errors if Path(d.file).name == "broken.tvk"]
            self.assertTrue(module_errors, [(d.code, d.file) for d in errors])
            self.assertEqual(module_errors[0].line, 2)

    def test_module_load_errors_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.tvk").write_text("import b\npub fn a() -> i32 !{} { return b::b() }\n", encoding="utf-8")
            (root / "b.tvk").write_text("import a\npub fn b() -> i32 !{} { return a::a() }\n", encoding="utf-8")
            main = root / "main.tvk"
            main.write_text("import a\nfn main() -> i32 !{} { return a::a() }\n", encoding="utf-8")
            with self.assertRaisesRegex(FrontendError, "cyclic module import"):
                compile_source(main.read_text(encoding="utf-8"), str(main))
            missing = root / "missing_main.tvk"
            missing_source = "import not_here\nfn main() -> Unit !{} {}\n"
            missing.write_text(missing_source, encoding="utf-8")
            with self.assertRaisesRegex(FrontendError, "module 'not_here' not found"):
                compile_source(missing_source, str(missing))
            source = "import a\nfn main() -> Unit !{} {}\n"
            with self.assertRaisesRegex(FrontendError, "source file path"):
                compile_source(source, "<memory>")

    def test_duplicate_import_alias_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.tvk").write_text("pub fn value() -> i32 !{} { return 1 }\n", encoding="utf-8")
            main = root / "main.tvk"
            source = (
                "import a\n"
                "import a\n"
                "fn main() -> i32 !{} { return a::value() }\n"
            )
            main.write_text(source, encoding="utf-8")
            with self.assertRaisesRegex(FrontendError, "duplicate module import alias"):
                compile_source(source, str(main))


if __name__ == "__main__":
    unittest.main()
