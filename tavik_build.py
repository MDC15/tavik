"""Tiny dependency-free PEP 517/660 backend for the Tavik bootstrap package."""
from __future__ import annotations
import base64
import csv
import hashlib
import io
import os
from pathlib import Path
import tarfile
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parent

def _metadata():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = cfg["project"]
    return cfg, project, project["name"].replace("-", "_") + "-" + project["version"]

def _dist_info(name_version: str) -> dict[str, bytes]:
    _, project, _ = _metadata()
    meta = [
        "Metadata-Version: 2.1",
        f"Name: {project['name']}",
        f"Version: {project['version']}",
        f"Summary: {project.get('description', 'Tavik language compiler')}",
        f"Requires-Python: {project.get('requires-python', '>=3.11')}",
        "License: Apache-2.0; vendored bootstrap code under MIT",
    ]
    for dependency in project.get("dependencies", []):
        meta.append(f"Requires-Dist: {dependency}")
    meta += [
        "",
        "Tavik is an alpha native language compiler and toolchain.",
        "",
    ]
    entry = "[console_scripts]\ntavik = tavik.cli:main\n"
    wheel = "Wheel-Version: 1.0\nGenerator: tavik_build\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    return {
        f"{name_version}.dist-info/METADATA": "\n".join(meta).encode(),
        f"{name_version}.dist-info/WHEEL": wheel.encode(),
        f"{name_version}.dist-info/entry_points.txt": entry.encode(),
    }

def _record(entries: dict[str, bytes], dist_info: str) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    for name, data in sorted(entries.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow((name, "sha256=" + digest, str(len(data))))
    writer.writerow((f"{dist_info}/RECORD", "", ""))
    return output.getvalue().encode()

def _write_wheel(wheel_directory: str, editable: bool) -> str:
    _, project, name_version = _metadata()
    dist_info = f"{name_version}.dist-info"
    entries = _dist_info(name_version)
    if editable:
        entries[f"{project['name'].replace('-', '_')}.pth"] = (str(ROOT) + "\n").encode()
    # Preserve license notices in both regular and editable distributions.
    for license_file in (ROOT / "LICENSE", ROOT / "NOTICE", ROOT / "LICENSES" / "MIT-phach-bootstrap.txt", ROOT / "README.md"):
        if license_file.is_file():
            entries[license_file.relative_to(ROOT).as_posix()] = license_file.read_bytes()
    if not editable:
        for package in (ROOT / "tavik",):
            for file in package.rglob("*.py"):
                if "__pycache__" not in file.parts:
                    entries[file.relative_to(ROOT).as_posix()] = file.read_bytes()
    entries[f"{dist_info}/RECORD"] = _record(entries, dist_info)
    filename = f"{name_version}-py3-none-any.whl"
    destination = Path(wheel_directory)
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination / filename, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return filename

def get_requires_for_build_wheel(config_settings=None): return []
def get_requires_for_build_editable(config_settings=None): return []
def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    _, _, name_version = _metadata()
    path = Path(metadata_directory) / f"{name_version}.dist-info"
    path.mkdir(parents=True, exist_ok=True)
    for name, data in _dist_info(name_version).items():
        (path / Path(name).name).write_bytes(data)
    return path.name
def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    return _write_wheel(wheel_directory, editable=False)
def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    return _write_wheel(wheel_directory, editable=True)
def prepare_metadata_for_build_editable(metadata_directory, config_settings=None):
    return prepare_metadata_for_build_wheel(metadata_directory, config_settings)
def build_sdist(sdist_directory, config_settings=None):
    _, project, name_version = _metadata()
    filename = name_version + ".tar.gz"
    out = Path(sdist_directory); out.mkdir(parents=True, exist_ok=True)
    with tarfile.open(out / filename, "w:gz") as tar:
        for path in ROOT.rglob("*"):
            if any(part in {".venv", "build", "dist", "__pycache__", ".git", ".ruff_cache", ".pytest_cache"} for part in path.parts):
                continue
            if path.is_file():
                tar.add(path, arcname=f"{name_version}/{path.relative_to(ROOT)}")
    return filename
