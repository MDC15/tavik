import subprocess
import tempfile
import unittest
from pathlib import Path

from tavik._core.runtime import Interpreter
from tavik.compiler import ToolchainError, build_native, emit_mir
from tavik.frontend import compile_source


TRAITS_SOURCE = """
import std::io

struct Point { x: i32, y: i32 }

trait Show {
    fn show(self: Self) -> String !{}
}

trait Score {
    fn score(self: Self) -> i32 !{}
}

fn label(value: Point) -> String !{} {
    if value.x == 0 {
        return "origin"
    }
    return "point"
}

impl Show for Point {
    fn show(self: Self) -> String !{} {
        return label(self)
    }
}

impl Score for Point {
    fn score(self: Self) -> i32 !{} {
        return self.x + self.y
    }
}

impl Show for i32 {
    fn show(self: i32) -> String !{} {
        return "int"
    }
}

impl Point {
    fn moved(self: Point, dx: i32) -> Point !{} {
        return Point(x: self.x + dx, y: self.y)
    }
}

fn render<T: Show>(value: T) -> String !{} {
    return value.show()
}

fn render_twice<T: Show + Score>(value: T) -> i32 !{} {
    return value.score() + len(render(value))
}

fn main() -> i32 !{io} {
    let origin: Point = Point(x: 0, y: 2)
    let moved: Point = origin.moved(3)
    io::println(origin.show())
    io::println(moved.show())
    io::println(render(7))
    io::println(render(moved))
    let final: Point = Point(x: 3, y: 2)
    io::println(render_twice(final))
    return 0
}
"""


class TraitTests(unittest.TestCase):
    def test_traits_match_interpreter_and_native(self):
        checked = compile_source(TRAITS_SOURCE, "traits.tvk")
        errors = [d for d in checked.diagnostics if d.severity == "error"]
        self.assertEqual(errors, [])
        output: list[str] = []
        Interpreter(checked.program, output=output.append).run()
        expected = ["origin", "point", "int", "point", "10"]
        self.assertEqual(output, expected)
        mir = emit_mir(TRAITS_SOURCE, file="traits.tvk")
        self.assertIn("trait__Show__Point__show", mir)
        self.assertIn("call render__Point", mir)
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_native(TRAITS_SOURCE, Path(tmp) / "traits", file="traits.tvk")
            proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            self.assertEqual(proc.stdout.strip().splitlines(), expected)

    def test_inline_trait_and_impl_syntax(self):
        source = """
import std::io
struct P { value: i32 }
trait Show { fn show(self: Self) -> String !{} }
impl Show for P { fn show(self: Self) -> String !{} { return "p" } }
fn main() -> i32 !{io} {
    let p: P = P(value: 1)
    io::println(p.show())
    return 0
}
"""
        checked = compile_source(source, "inline_traits.tvk")
        self.assertEqual([d for d in checked.diagnostics if d.severity == "error"], [])
        output: list[str] = []
        Interpreter(checked.program, output=output.append).run()
        self.assertEqual(output, ["p"])
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_native(source, Path(tmp) / "inline", file="inline_traits.tvk")
            proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            self.assertEqual(proc.stdout.strip().splitlines(), ["p"])

    def test_trait_tokens_inside_strings_and_comments_are_untouched(self):
        source = (
            'import std::io\n'
            'fn main() -> i32 !{io} {\n'
            '    io::println("trait Show { fn show(self: Self) -> String !{} }")\n'
            '    return 0\n'
            '}\n'
        )
        checked = compile_source(source, "trait_string.tvk")
        output: list[str] = []
        Interpreter(checked.program, output=output.append).run()
        self.assertEqual(output, ["trait Show { fn show(self: Self) -> String !{} }"])

    def test_trait_negative_diagnostics(self):
        cases = {
            "bound_not_implemented": (
                "struct P { value: i32 }\n"
                "trait Show { fn show(self: Self) -> String !{} }\n"
                "fn render<T: Show>(x: T) -> String !{} { return x.show() }\n"
                "fn main() -> Unit !{} { let p: P = P(value: 1); let s: String = render(p) }\n",
                "TRAIT_BOUND_001",
            ),
            "method_not_in_bounds": (
                "trait Show { fn show(self: Self) -> String !{} }\n"
                "fn bad<T: Show>(x: T) -> i32 !{} { return x.missing() }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_BOUND_001",
            ),
            "missing_impl_method": (
                "struct P { value: i32 }\n"
                "trait Show { fn show(self: Self) -> String !{} }\n"
                "impl Show for P { fn other(self: Self) -> String !{} { return \"x\" } }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_IMPL_MISSING_001",
            ),
            "unknown_trait": (
                "struct P { value: i32 }\n"
                "impl Missing for P { fn show(self: Self) -> String !{} { return \"x\" } }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_UNKNOWN_001",
            ),
            "wrong_receiver": (
                "struct P { value: i32 }\n"
                "trait Show { fn show(self: Self) -> String !{} }\n"
                "impl Show for P { fn show(self: P, extra: P) -> String !{} { return \"x\" } }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_IMPL_SIGNATURE_001",
            ),
            "duplicate_impl": (
                "struct P { value: i32 }\n"
                "trait Show { fn show(self: Self) -> String !{} }\n"
                "impl Show for P { fn show(self: Self) -> String !{} { return \"x\" } }\n"
                "impl Show for P { fn show(self: Self) -> String !{} { return \"y\" } }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_IMPL_DUPLICATE_001",
            ),
            "unknown_bound": (
                "fn f<T: Missing>(x: T) -> T !{} { return x }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_UNKNOWN_001",
            ),
            "generic_impl": (
                "trait Show { fn show(self: Self) -> String !{} }\n"
                "struct Box<T> { value: T }\n"
                "impl<T> Show for Box<T> { fn show(self: Box<T>) -> String !{} { return \"x\" } }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_IMPL_GENERIC_001",
            ),
            "no_receiver": (
                "trait Show { fn show(value: i32) -> String !{} }\n"
                "fn main() -> Unit !{} {}\n",
                "TRAIT_METHOD_RECEIVER_001",
            ),
            "unknown_method": (
                "struct P { value: i32 }\n"
                "fn main() -> Unit !{} { let p: P = P(value: 1); let x = p.nope() }\n",
                "TRAIT_METHOD_UNKNOWN_001",
            ),
            "ambiguous_method": (
                "struct P { value: i32 }\n"
                "trait A { fn get(self: Self) -> i32 !{} }\n"
                "trait B { fn get(self: Self) -> i32 !{} }\n"
                "impl A for P { fn get(self: Self) -> i32 !{} { return 1 } }\n"
                "impl B for P { fn get(self: Self) -> i32 !{} { return 2 } }\n"
                "fn main() -> Unit !{} { let p: P = P(value: 1); let x = p.get() }\n",
                "TRAIT_METHOD_AMBIGUOUS_001",
            ),
        }
        for name, (source, code) in cases.items():
            with self.subTest(case=name):
                result = compile_source(source, name + ".tvk")
                codes = [d.code for d in result.diagnostics if d.severity == "error"]
                self.assertIn(code, codes)

    def test_borrowed_trait_receivers_run_in_interpreter_and_native(self):
        source = (
            "import std::io\n"
            "struct Point { x: i32, y: i32 }\n"
            "trait Show { fn show(self: &Self) -> i32 !{} }\n"
            "impl Show for Point { fn show(self: &Self) -> i32 !{} { return self.x + self.y } }\n"
            "trait Add { fn add(self: &mut Self, n: i32) -> Unit !{} }\n"
            "impl Add for Point {\n"
            "    fn add(self: &mut Self, n: i32) -> Unit !{} {\n"
            "        self.x += n\n"
            "        self.y += n\n"
            "    }\n"
            "}\n"
            "fn main() -> i32 !{io} {\n"
            "    var p: Point = Point(x: 1, y: 2)\n"
            "    p.add(5)\n"
            "    io::println(p.show())\n"
            "    return 0\n"
            "}\n"
        )
        expected = ["13"]
        checked = compile_source(source, "borrowed_receiver.tvk")
        self.assertEqual([d for d in checked.diagnostics if d.severity == "error"], [])
        output: list[str] = []
        Interpreter(checked.program, output=output.append).run()
        self.assertEqual(output, expected)
        with tempfile.TemporaryDirectory() as tmp:
            exe = build_native(source, Path(tmp) / "borrowed", file="borrowed_receiver.tvk")
            proc = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            self.assertEqual(proc.stdout.strip().splitlines(), expected)


if __name__ == "__main__":
    unittest.main()
