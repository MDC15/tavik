from pathlib import Path
import tempfile
import unittest
from tavik.project import new_project, load_manifest, ManifestError

class ProjectTests(unittest.TestCase):
    def test_init_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            new_project("sample-app", tmp)
            data = load_manifest(Path(tmp) / "tavik.toml")
            self.assertEqual(data["package"]["name"], "sample-app")
            source = (Path(tmp) / "src/main.tvk").read_text()
            self.assertIn("fn main() -> i32", source)
            self.assertTrue((Path(tmp) / "src/main.tvk").is_file())

    def test_bad_manifest_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "tavik.toml"
            p.write_text('[package]\nname="bad"\nversion="latest"\n')
            with self.assertRaises(ManifestError):
                load_manifest(p)

if __name__ == "__main__":
    unittest.main()
