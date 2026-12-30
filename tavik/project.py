"""Project manifest helpers for tavik.toml."""
from __future__ import annotations
import re
import tomllib
from pathlib import Path

class ManifestError(ValueError):
    pass

def load_manifest(path: str | Path = "tavik.toml") -> dict:
    p = Path(path)
    if not p.is_file():
        raise ManifestError(f"manifest not found: {p}")
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ManifestError(f"invalid manifest {p}: {exc}") from exc
    pkg = data.get("package")
    if not isinstance(pkg, dict):
        raise ManifestError("manifest requires [package]")
    name = pkg.get("name")
    version = pkg.get("version")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
        raise ManifestError("[package].name must be lowercase kebab/snake case")
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ManifestError("[package].version must use semantic version x.y.z")
    return data

def new_project(name: str, root: str | Path = ".") -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_-]*", name):
        raise ManifestError("project name must be lowercase kebab/snake case")
    root = Path(root)
    (root / "src").mkdir(parents=True, exist_ok=True)
    manifest = f'''[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2027"\nlicense = "Apache-2.0"\n\n[build]\nentry = "src/main.tvk"\noptimization = "debug"\n\n[dependencies]\n\n[features]\ndefault = []\n'''
    (root / "tavik.toml").write_text(manifest, encoding="utf-8")
    (root / "src" / "main.tvk").write_text('''import std::io\n\nfn main() -> i32 !{io} {\n    io::println("Hello from Tavik!")\n    return 0\n}\n''', encoding="utf-8")
    (root / ".gitignore").write_text("/build/\n/.tavik/\n*.o\n*.ll\n", encoding="utf-8")
