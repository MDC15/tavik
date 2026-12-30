from pathlib import Path
import unittest
from tavik.frontend import compile_source
from tavik.vm import TavikVM

ROOT = Path(__file__).resolve().parents[1]

class VMTests(unittest.TestCase):
    def run_example(self, filename):
        source = (ROOT / "examples" / filename).read_text(encoding="utf-8")
        result = compile_source(source, filename)
        self.assertFalse([d for d in result.diagnostics if d.severity == "error"])
        output = []
        value = TavikVM(result.program, output=output.append).run()
        return output, value

    def test_vm_hello(self):
        output, value = self.run_example("hello.tvk")
        self.assertEqual(output, ["Hello from Tavik!"])
        self.assertIsNone(value)

    def test_vm_recursive_function(self):
        output, value = self.run_example("fibonacci.tvk")
        self.assertEqual(output, [55])
        self.assertIsNone(value)

    def test_vm_loop_and_assignments(self):
        output, value = self.run_example("game_loop.tvk")
        self.assertEqual(output, [240.0])
        self.assertIsNone(value)


    def test_vm_boolean_operators_short_circuit(self):
        source = '''import std::io
fn side_effect() -> bool !{io} {
    io::println("should-not-print")
    return true
}
fn main() -> Unit !{io} {
    if false and side_effect() {
        io::println("bad-and")
    }
    if true or side_effect() {
        io::println("short-circuit-ok")
    }
}
'''
        result = compile_source(source, "short-circuit.tvk")
        self.assertFalse([d for d in result.diagnostics if d.severity == "error"])
        output = []
        TavikVM(result.program, output=output.append).run()
        self.assertEqual(output, ["short-circuit-ok"])

    def test_vm_contract_example(self):
        output, value = self.run_example("contracts.tvk")
        self.assertEqual(output, [100])
        self.assertIsNone(value)

if __name__ == "__main__":
    unittest.main()
