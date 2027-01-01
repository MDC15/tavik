import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tavik.project import (
    ManifestError,
    add_path_dependency,
    load_manifest,
    new_project,
    read_lockfile,
    remove_dependency,
    resolve_project,
    version_satisfies,
    write_lockfile,
)

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "tavik", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def write_manifest(root: Path, name: str, version: str = "0.1.0", dependencies: str = "") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "tavik.toml").write_text(
        f'[package]\nname = "{name}"\nversion = "{version}"\n\n'
        '[build]\nentry = "src/main.tvk"\noptimization = "debug"\n\n'
        f'[dependencies]\n{dependencies}',
        encoding="utf-8",
    )
    (root / "src/main.tvk").write_text(
        'fn main() -> i32 !{} {\n    return 0\n}\n',
        encoding="utf-8",
    )


class PackageResolverTests(unittest.TestCase):
    def test_path_dependency_resolution_and_deterministic_lockfile(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            new_project("libfoo", base / "libfoo")
            new_project("app", base / "app")
            add_path_dependency(base / "app", "libfoo", "../libfoo", "^0.1.0")
            packages = resolve_project(base / "app")
            self.assertEqual(sorted(packages), ["app", "libfoo"])
            self.assertEqual(packages["app"].dependencies, ["libfoo"])
            self.assertEqual(packages["libfoo"].source, "../libfoo")
            _packages, lock_path, changed = write_lockfile(base / "app")
            self.assertTrue(changed)
            first = lock_path.read_text(encoding="utf-8")
            self.assertIn('source = "path:../libfoo"', first)
            self.assertIn('manifest_hash = "', first)
            _packages, _lock_path, changed_again = write_lockfile(base / "app")
            self.assertFalse(changed_again)
            self.assertEqual(lock_path.read_text(encoding="utf-8"), first)
            parsed = read_lockfile(lock_path)
            self.assertEqual({item["name"] for item in parsed["package"]}, {"app", "libfoo"})

    def test_version_constraints(self):
        self.assertTrue(version_satisfies("0.1.2", "^0.1.0"))
        self.assertFalse(version_satisfies("0.2.0", "^0.1.0"))
        self.assertTrue(version_satisfies("1.4.0", "^1.2.0"))
        self.assertFalse(version_satisfies("2.0.0", "^1.2.0"))
        self.assertTrue(version_satisfies("0.1.9", "~0.1.3"))
        self.assertFalse(version_satisfies("0.2.0", "~0.1.3"))
        self.assertTrue(version_satisfies("2.0.0", ">=1.0.0"))
        self.assertTrue(version_satisfies("1.2.3", "1.2.3"))
        self.assertFalse(version_satisfies("1.2.4", "1.2.3"))
        self.assertTrue(version_satisfies("9.9.9", "*"))

    def test_dependency_errors_are_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_manifest(base / "libfoo", "libfoo", "0.2.0")
            write_manifest(base / "app", "app", "0.1.0",
                           'libfoo = { path = "../libfoo", version = "^0.1.0" }\n')
            with self.assertRaisesRegex(ManifestError, "requires version"):
                resolve_project(base / "app")
            write_manifest(base / "app", "app", "0.1.0", 'missing = { path = "../missing" }\n')
            with self.assertRaisesRegex(ManifestError, "missing package"):
                resolve_project(base / "app")
            write_manifest(base / "app", "app", "0.1.0", 'wrongname = { path = "../libfoo" }\n')
            with self.assertRaisesRegex(ManifestError, "points to package 'libfoo'"):
                resolve_project(base / "app")
            write_manifest(base / "app", "app", "0.1.0", 'libfoo = "^0.1.0"\n')
            with self.assertRaisesRegex(ManifestError, "registry downloads are not supported"):
                resolve_project(base / "app")

    def test_cycle_and_conflicting_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_manifest(base / "a", "a", dependencies='b = { path = "../b" }\n')
            write_manifest(base / "b", "b", dependencies='a = { path = "../a" }\n')
            with self.assertRaisesRegex(ManifestError, "dependency cycle"):
                resolve_project(base / "a")
            write_manifest(base / "lib", "lib")
            write_manifest(base / "other", "other")
            write_manifest(
                base / "root",
                "root",
                dependencies=(
                    'left = { path = "../lib" }\n'
                ),
            )
            # Name must match the target package name.
            with self.assertRaisesRegex(ManifestError, "points to package 'lib'"):
                resolve_project(base / "root")
            write_manifest(base / "one", "one")
            write_manifest(base / "two", "two")
            write_manifest(base / "root2", "root2", dependencies=(
                'one = { path = "../one" }\n'
                'two = { path = "../two" }\n'
            ))
            packages = resolve_project(base / "root2")
            self.assertEqual(sorted(packages), ["one", "root2", "two"])

    def test_manifest_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "bad"
            root.mkdir()
            manifest = root / "tavik.toml"
            manifest.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n\n'
                '[build]\noptimization = "turbo"\n'
            )
            with self.assertRaisesRegex(ManifestError, "optimization"):
                load_manifest(manifest)
            manifest.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n\n'
                '[dependencies]\ndep = { path = "../dep", checksum = "x" }\n'
            )
            with self.assertRaisesRegex(ManifestError, "unknown keys"):
                load_manifest(manifest)
            manifest.write_text(
                '[package]\nname = "app"\nversion = "0.1.0"\n\n'
                '[dependencies]\ndep = { path = "../dep", version = "latest-ish" }\n'
            )
            with self.assertRaises(ManifestError):
                load_manifest(manifest)


class PackageCliAndBuildTests(unittest.TestCase):
    def test_pkg_add_tree_resolve_remove_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            new_project("libfoo", base / "libfoo")
            new_project("app", base / "app")
            proc = run_cli("pkg", "add", "libfoo", "--path", "../libfoo",
                           "--version", "^0.1.0", "--root", str(base / "app"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("added dependency 'libfoo'", proc.stdout)
            locked = base / "app" / "tavik.lock"
            self.assertTrue(locked.is_file())
            self.assertIn("libfoo", load_manifest(base / "app" / "tavik.toml")["dependencies"])
            proc = run_cli("pkg", "add", "libfoo", "--path", "../libfoo", "--root", str(base / "app"))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("already declared", proc.stderr)

            proc = run_cli("pkg", "tree", "--manifest", str(base / "app" / "tavik.toml"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("app v0.1.0", proc.stdout)
            self.assertIn("libfoo v0.1.0", proc.stdout)

            proc = run_cli("pkg", "resolve", "--root", str(base / "app"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("resolved 2 package(s)", proc.stdout)
            self.assertIn("up to date", proc.stdout)

            proc = run_cli("pkg", "remove", "libfoo", "--root", str(base / "app"))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(load_manifest(base / "app" / "tavik.toml")["dependencies"], {})
            self.assertNotIn("libfoo", locked.read_text(encoding="utf-8"))
            proc = run_cli("pkg", "remove", "libfoo", "--root", str(base / "app"))
            self.assertEqual(proc.returncode, 2)

    def test_project_build_incremental_cache_and_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            new_project("libfoo", base / "libfoo")
            new_project("app", base / "app")
            add_path_dependency(base / "app", "libfoo", "../libfoo")
            first = run_cli("project-build", "--root", str(base / "app"))
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertIn("built package app 0.1.0", first.stdout)
            self.assertNotIn("(cached)", first.stdout)
            self.assertTrue((base / "app" / ".tavik" / "build-state.json").is_file())
            second = run_cli("project-build", "--root", str(base / "app"))
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("(cached)", second.stdout)
            # A source change invalidates the cache.
            source = base / "app" / "src" / "main.tvk"
            source.write_text(source.read_text(encoding="utf-8") + "\n// changed\n", encoding="utf-8")
            third = run_cli("project-build", "--root", str(base / "app"))
            self.assertEqual(third.returncode, 0, third.stderr)
            self.assertNotIn("(cached)", third.stdout)
            # A dependency manifest change invalidates the cache too.
            dep_manifest = base / "libfoo" / "tavik.toml"
            dep_manifest.write_text(dep_manifest.read_text(encoding="utf-8") + "\n# note\n", encoding="utf-8")
            fourth = run_cli("project-build", "--root", str(base / "app"))
            self.assertEqual(fourth.returncode, 0, fourth.stderr)
            self.assertNotIn("(cached)", fourth.stdout)
            forced = run_cli("project-build", "--root", str(base / "app"), "--force")
            self.assertEqual(forced.returncode, 0, forced.stderr)
            self.assertNotIn("(cached)", forced.stdout)
            cached_again = run_cli("project-build", "--root", str(base / "app"))
            self.assertIn("(cached)", cached_again.stdout)

    def test_add_and_remove_library_helpers_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            new_project("libfoo", base / "libfoo")
            new_project("app", base / "app")
            add_path_dependency(base / "app", "libfoo", "../libfoo")
            remove_dependency(base / "app", "libfoo")
            self.assertEqual(load_manifest(base / "app" / "tavik.toml")["dependencies"], {})
            with self.assertRaisesRegex(ManifestError, "not declared"):
                remove_dependency(base / "app", "libfoo")
            with self.assertRaisesRegex(ManifestError, "does not match"):
                add_path_dependency(base / "app", "libfoo", "../libfoo", "2.0.0")
            with self.assertRaisesRegex(ManifestError, "not '"):
                add_path_dependency(base / "app", "wrongname", "../libfoo")


if __name__ == "__main__":
    unittest.main()
