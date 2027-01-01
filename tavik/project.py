"""Project manifest, local resolution, lockfile and package helpers for tavik.toml."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_NAME_RE = re.compile(r"[a-z][a-z0-9_-]*")
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
LOCKFILE_NAME = "tavik.lock"
ALLOWED_IMPORTS = {"std::io", "std::string", "std::math"}


class ManifestError(ValueError):
    pass


def parse_version(value: str) -> tuple[int, int, int]:
    if not isinstance(value, str):
        raise ManifestError(f"version must be a string, got {type(value).__name__}")
    match = VERSION_RE.fullmatch(value.strip())
    if not match:
        raise ManifestError(f"version '{value}' must use semantic version x.y.z")
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def validate_constraint(constraint: str) -> str:
    if not isinstance(constraint, str) or not constraint.strip():
        raise ManifestError("dependency version constraint must be a non-empty string")
    value = constraint.strip()
    if value in {"*", "latest"}:
        return value
    if value[0] in {"^", "~"}:
        parse_version(value[1:])
        return value
    if value.startswith(">="):
        parse_version(value[2:])
        return value
    parse_version(value)
    return value


def version_satisfies(version: str, constraint: str) -> bool:
    constraint = validate_constraint(constraint)
    current = parse_version(version)
    if constraint in {"*", "latest"}:
        return True
    if constraint.startswith("^"):
        base = parse_version(constraint[1:])
        if current < base:
            return False
        if base[0] > 0:
            upper = (base[0] + 1, 0, 0)
        elif base[1] > 0:
            upper = (0, base[1] + 1, 0)
        else:
            upper = (0, 0, base[2] + 1)
        return current < upper
    if constraint.startswith("~"):
        base = parse_version(constraint[1:])
        return base <= current < (base[0], base[1] + 1, 0)
    if constraint.startswith(">="):
        return current >= parse_version(constraint[2:])
    return current == parse_version(constraint)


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
    if not isinstance(name, str) or not PACKAGE_NAME_RE.fullmatch(name):
        raise ManifestError("[package].name must be lowercase kebab/snake case")
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ManifestError("[package].version must use semantic version x.y.z")
    build = data.get("build", {})
    if not isinstance(build, dict):
        raise ManifestError("[build] must be a table")
    entry = build.get("entry", "src/main.tvk")
    if not isinstance(entry, str) or not entry:
        raise ManifestError("[build].entry must be a non-empty relative path")
    optimization = build.get("optimization", "debug")
    if optimization not in {"debug", "release"}:
        raise ManifestError("[build].optimization must be 'debug' or 'release'")
    dependencies = data.get("dependencies", {})
    if not isinstance(dependencies, dict):
        raise ManifestError("[dependencies] must be a table")
    for dep_name, spec in dependencies.items():
        if not isinstance(dep_name, str) or not PACKAGE_NAME_RE.fullmatch(dep_name):
            raise ManifestError(f"invalid dependency name '{dep_name}'")
        if isinstance(spec, str):
            validate_constraint(spec)
        elif isinstance(spec, dict):
            unknown = set(spec) - {"path", "version"}
            if unknown:
                raise ManifestError(f"dependency '{dep_name}' has unknown keys: {', '.join(sorted(unknown))}")
            dep_path = spec.get("path")
            if not isinstance(dep_path, str) or not dep_path.strip():
                raise ManifestError(f"dependency '{dep_name}' requires a non-empty path")
            if "version" in spec:
                validate_constraint(spec["version"])
        else:
            raise ManifestError(f"dependency '{dep_name}' must be a version string or {{ path, version }} table")
    return data


@dataclass
class ResolvedPackage:
    name: str
    version: str
    root: Path
    manifest: dict
    source: str
    dependencies: list[str] = field(default_factory=list)


def resolve_project(root: str | Path) -> dict[str, ResolvedPackage]:
    """Resolve the root package and local path dependencies.

    No network access is performed. Registry-style string dependencies are
    rejected with an explicit diagnostic.
    """
    root_path = Path(root)
    manifest_path = root_path / "tavik.toml"
    root_manifest = load_manifest(manifest_path)
    root_path = manifest_path.resolve().parent
    packages: dict[str, ResolvedPackage] = {}
    stack: list[str] = []

    def visit(pkg_root: Path, manifest: dict, source: str) -> ResolvedPackage:
        name = manifest["package"]["name"]
        if name in stack:
            chain = " -> ".join(stack + [name])
            raise ManifestError(f"dependency cycle detected: {chain}")
        if name in packages:
            existing = packages[name]
            if existing.root.resolve() != pkg_root.resolve():
                raise ManifestError(
                    f"dependency name '{name}' resolves to two different paths: "
                    f"{existing.root} and {pkg_root}"
                )
            return existing
        stack.append(name)
        resolved = ResolvedPackage(
            name=name,
            version=manifest["package"]["version"],
            root=pkg_root.resolve(),
            manifest=manifest,
            source=source,
        )
        dependencies = manifest.get("dependencies", {})
        child_names: list[str] = []
        for dep_name, spec in sorted(dependencies.items()):
            if isinstance(spec, str) or "path" not in spec:
                raise ManifestError(
                    f"dependency '{dep_name}' of '{name}' uses a registry version without a path; "
                    "registry downloads are not supported (declare { path = ..., version = ... })"
                )
            dep_root = (pkg_root / spec["path"]).resolve()
            dep_manifest_path = dep_root / "tavik.toml"
            if not dep_manifest_path.is_file():
                raise ManifestError(
                    f"dependency '{dep_name}' of '{name}' points to a missing package: {dep_manifest_path}"
                )
            dep_manifest = load_manifest(dep_manifest_path)
            actual_name = dep_manifest["package"]["name"]
            if actual_name != dep_name:
                raise ManifestError(
                    f"dependency '{dep_name}' of '{name}' points to package '{actual_name}' at {dep_root}"
                )
            constraint = spec.get("version", "*")
            if not version_satisfies(dep_manifest["package"]["version"], constraint):
                raise ManifestError(
                    f"dependency '{dep_name}' requires version '{constraint}' but "
                    f"{dep_manifest_path} has {dep_manifest['package']['version']}"
                )
            child = visit(dep_root, dep_manifest, spec["path"])
            child_names.append(child.name)
        stack.pop()
        resolved.dependencies = sorted(child_names)
        packages[name] = resolved
        return resolved

    visit(root_path, root_manifest, "root")
    return packages


def root_package_name(root: str | Path) -> str:
    manifest = load_manifest(Path(root) / "tavik.toml")
    return manifest["package"]["name"]


def render_lockfile(root: str | Path, packages: dict[str, ResolvedPackage] | None = None) -> str:
    root_path = Path(root).resolve()
    packages = packages or resolve_project(root_path)
    root_name = root_package_name(root_path)
    lines = ["# This file is generated by `tavik pkg resolve`. Do not edit.", "version = 1", ""]
    ordered = sorted(packages.values(), key=lambda item: (item.name != root_name, item.name))
    for package in ordered:
        lines.append("[[package]]")
        lines.append(f'name = "{package.name}"')
        lines.append(f'version = "{package.version}"')
        if package.name == root_name:
            lines.append('source = "root"')
        else:
            relative = os.path.relpath(package.root, root_path).replace(os.sep, "/")
            lines.append(f'source = "path:{relative}"')
        deps = ", ".join(json.dumps(name) for name in package.dependencies)
        lines.append(f"dependencies = [{deps}]")
        digest = hashlib.sha256((package.root / "tavik.toml").read_bytes()).hexdigest()
        lines.append(f'manifest_hash = "{digest}"')
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_lockfile(root: str | Path, *, write: bool = True) -> tuple[dict[str, ResolvedPackage], Path, bool]:
    root_path = Path(root).resolve()
    packages = resolve_project(root_path)
    text = render_lockfile(root_path, packages)
    path = root_path / LOCKFILE_NAME
    changed = not path.is_file() or path.read_text(encoding="utf-8") != text
    if write and changed:
        path.write_text(text, encoding="utf-8")
    return packages, path, changed


def read_lockfile(path: str | Path = "tavik.lock") -> dict:
    p = Path(path)
    if not p.is_file():
        raise ManifestError(f"lockfile not found: {p}")
    try:
        data = tomllib.loads(p.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ManifestError(f"invalid lockfile {p}: {exc}") from exc
    if data.get("version") != 1 or not isinstance(data.get("package"), list):
        raise ManifestError(f"unsupported lockfile format in {p}")
    return data


def _dependency_line(name: str, relative_path: str, constraint: str) -> str:
    return f'{name} = {{ path = "{relative_path}", version = "{constraint}" }}\n'


def add_path_dependency(root: str | Path, name: str, path: str | Path, version: str | None = None) -> Path:
    root_path = Path(root).resolve()
    manifest_path = root_path / "tavik.toml"
    manifest = load_manifest(manifest_path)
    if not PACKAGE_NAME_RE.fullmatch(name):
        raise ManifestError("dependency name must be lowercase kebab/snake case")
    if name in manifest.get("dependencies", {}):
        raise ManifestError(f"dependency '{name}' is already declared")
    target_root = (root_path / path).resolve()
    target_manifest_path = target_root / "tavik.toml"
    if not target_manifest_path.is_file():
        raise ManifestError(f"dependency path does not contain tavik.toml: {target_root}")
    target = load_manifest(target_manifest_path)
    if target["package"]["name"] != name:
        raise ManifestError(
            f"package at {target_root} is named '{target['package']['name']}', not '{name}'"
        )
    constraint = validate_constraint(version if version is not None else "^" + target["package"]["version"])
    if not version_satisfies(target["package"]["version"], constraint):
        raise ManifestError(
            f"version constraint '{constraint}' does not match package version {target['package']['version']}"
        )
    relative = os.path.relpath(target_root, root_path).replace(os.sep, "/")
    new_line = _dependency_line(name, relative, constraint)
    original = manifest_path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    section_start = None
    for index, line in enumerate(lines):
        if re.match(r"^\s*\[dependencies\]\s*(?:#.*)?$", line):
            section_start = index
            break
    if section_start is None:
        updated = original
        if updated and not updated.endswith("\n"):
            updated += "\n"
        if updated and not updated.endswith("\n\n"):
            updated += "\n"
        updated += "[dependencies]\n" + new_line
    else:
        section_end = len(lines)
        for index in range(section_start + 1, len(lines)):
            if re.match(r"^\s*\[", lines[index]):
                section_end = index
                break
        insert_at = section_end
        while insert_at > section_start + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
            lines[insert_at - 1] += "\n"
        lines.insert(insert_at, new_line)
        updated = "".join(lines)
    manifest_path.write_text(updated, encoding="utf-8")
    try:
        load_manifest(manifest_path)
    except ManifestError:
        manifest_path.write_text(original, encoding="utf-8")
        raise
    return manifest_path


def remove_dependency(root: str | Path, name: str) -> Path:
    root_path = Path(root).resolve()
    manifest_path = root_path / "tavik.toml"
    manifest = load_manifest(manifest_path)
    if name not in manifest.get("dependencies", {}):
        raise ManifestError(f"dependency '{name}' is not declared")
    original = manifest_path.read_text(encoding="utf-8")
    lines = original.splitlines(keepends=True)
    in_section = False
    removed = False
    kept: list[str] = []
    for line in lines:
        if re.match(r"^\s*\[dependencies\]\s*(?:#.*)?$", line):
            in_section = True
            kept.append(line)
            continue
        if in_section and re.match(r"^\s*\[", line):
            in_section = False
        if in_section and re.match(rf"^\s*{re.escape(name)}\s*=", line):
            removed = True
            continue
        kept.append(line)
    if not removed:
        raise ManifestError(f"dependency '{name}' could not be removed from [dependencies]")
    updated = "".join(kept)
    manifest_path.write_text(updated, encoding="utf-8")
    try:
        load_manifest(manifest_path)
    except ManifestError:
        manifest_path.write_text(original, encoding="utf-8")
        raise
    return manifest_path


def new_project(name: str, root: str | Path = ".") -> None:
    if not PACKAGE_NAME_RE.fullmatch(name):
        raise ManifestError("project name must be lowercase kebab/snake case")
    root = Path(root)
    (root / "src").mkdir(parents=True, exist_ok=True)
    manifest = f'''[package]\nname = "{name}"\nversion = "0.1.0"\nedition = "2027"\nlicense = "Apache-2.0"\n\n[build]\nentry = "src/main.tvk"\noptimization = "debug"\n\n[dependencies]\n\n[features]\ndefault = []\n'''
    (root / "tavik.toml").write_text(manifest, encoding="utf-8")
    (root / "src" / "main.tvk").write_text('''import std::io\n\nfn main() -> i32 !{io} {\n    io::println("Hello from Tavik!")\n    return 0\n}\n''', encoding="utf-8")
    (root / ".gitignore").write_text("/build/\n/.tavik/\n*.o\n*.ll\n", encoding="utf-8")
