import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tavik._core.native import compile_c, emit_c, NativeCompileError


@unittest.skipUnless(shutil.which("cc") or shutil.which("gcc"), "C compiler unavailable")
class NativeBackendTests(unittest.TestCase):
    def test_compile_and_run_scalar_program_with_frame_stats(self):
        source = '''fn twice(x: Int) returns Int { return x * 2 }\nfn main() uses io {\n  var frame = 0\n  while frame < 100 { frame += 1 }\n  print(twice(21))\n}\n'''
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "native-test"
            compile_c(source, exe, cc=shutil.which("cc") or shutil.which("gcc"), measure_frames=True)
            result = subprocess.run([str(exe)], capture_output=True, text=True, check=True)
            self.assertIn("42\n", result.stdout)
            self.assertRegex(result.stdout, r"TAVIK_FRAME_STATS count=100 p50_ns=\d+ p99_ns=\d+")

    def test_emit_c_for_particle_function_without_main(self):
        source = "fn step(x: Float, velocity: Float, dt: Float) returns Float { return x + velocity * dt }\n"
        code = emit_c(source)
        self.assertIn("double tvk_fn_step(double x, double velocity, double dt)", code)

    def test_backend_rejects_fallible_functions_and_within_deadlines(self):
        fallible = "fn read() returns Int fails IoError { return 1 }\n"
        with self.assertRaisesRegex(NativeCompileError, "fallible function"):
            emit_c(fallible)
        deadline = "fn frame() within 8ms { }\n"
        with self.assertRaisesRegex(NativeCompileError, "within-deadlines"):
            emit_c(deadline)

    def test_backend_rejects_borrowed_parameter_lowering_until_pointer_abi_exists(self):
        source = "shape Actor { health: Int }\nfn inspect(view actor: Actor) returns Int { return actor.health }\n"
        with self.assertRaisesRegex(NativeCompileError, "borrowed parameter modes"):
            emit_c(source)


if __name__ == "__main__": unittest.main()
