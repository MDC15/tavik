import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args, cwd=ROOT):
    return subprocess.run([sys.executable, "-m", "tavik", *args], cwd=cwd, capture_output=True, text=True)


class CliTests(unittest.TestCase):
    def test_check_json_format_matches_schema(self):
        proc = run_cli("check", str(ROOT / "examples/hello.tvk"), "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema"], "tavik.diagnostic.v1")
        self.assertEqual(payload["diagnostics"], [])

    def test_check_project_without_file_uses_manifest_entry(self):
        proc = run_cli("check", cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("examples/hello.tvk", proc.stdout)

    def test_test_command_reports_text_and_json(self):
        proc = run_cli("test", str(ROOT / "tests/language_test.tvk"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("3 passed, 0 failed", proc.stdout)
        proc = run_cli("test", str(ROOT / "tests/language_test.tvk"), "--format", "json")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["schema"], "tavik.test.v1")
        self.assertEqual(payload["status"], "pass")
        self.assertTrue(all(item["status"] == "pass" for item in payload["results"]))

    def test_language_0_3_test_file_runs_through_cli(self):
        proc = run_cli("test", str(ROOT / "tests/language_0_3_test.tvk"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("2 passed, 0 failed", proc.stdout)

    def test_failing_assert_test_returns_nonzero(self):
        source = "fn test_bad() -> Unit !{} {\n assert(false)\n}\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad_test.tvk"
            path.write_text(source, encoding="utf-8")
            proc = run_cli("test", str(path), "--format", "json")
            self.assertEqual(proc.returncode, 1)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["status"], "fail")
            self.assertIn("assertion failed", payload["results"][0]["error"])

    def test_explain_known_and_unknown_codes(self):
        proc = run_cli("explain", "OWNERSHIP_USE_AFTER_MOVE_001")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("moved", proc.stdout.lower())
        proc = run_cli("explain", "NO_SUCH_CODE")
        self.assertEqual(proc.returncode, 2)

    def test_lint_reports_trailing_whitespace(self):
        source = "fn main() -> Unit !{} {   \n}\n"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "lint.tvk"
            path.write_text(source, encoding="utf-8")
            proc = run_cli("lint", str(path), "--format", "json")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertIn("STYLE_TRAILING_WHITESPACE", {w["code"] for w in payload["warnings"]})

    def test_clean_removes_build_artifacts_only_in_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "build").mkdir()
            (root / "build" / "x").write_text("x")
            (root / ".tavik").mkdir()
            (root / "keep.txt").write_text("keep")
            proc = run_cli("clean", "--root", str(root))
            self.assertEqual(proc.returncode, 0)
            self.assertFalse((root / "build").exists())
            self.assertFalse((root / ".tavik").exists())
            self.assertTrue((root / "keep.txt").exists())

    def test_emit_llvm_via_emit_subcommand(self):
        proc = run_cli("emit", "llvm", str(ROOT / "examples/hello.tvk"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("@main", proc.stdout)
        self.assertNotIn("#include", proc.stdout)

    def test_build_profile_flags_compile_and_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            for profile in ("debug", "release"):
                out = Path(tmp) / f"hello_{profile}"
                proc = run_cli(
                    "build", str(ROOT / "examples/hello.tvk"),
                    "--profile", profile, "-o", str(out),
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn("built", proc.stdout)
                executed = subprocess.run([str(out)], capture_output=True, text=True, check=False)
                self.assertEqual(executed.returncode, 0, executed.stderr)
                self.assertEqual(executed.stdout.strip(), "Hello from Tavik!")

    def test_doctor_reports_direct_backend(self):
        proc = run_cli("doctor")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("llvmlite", proc.stdout)
        self.assertIn("MIR -> LLVM", proc.stdout)


if __name__ == "__main__":
    unittest.main()
