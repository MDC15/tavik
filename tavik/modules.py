"""Local file-based module loading and visibility rules.

The module system is intentionally small and deterministic:

* ``import name`` resolves ``name.tvk`` next to the importing file; nested
  ``import a::b`` resolves ``a/b.tvk``.  Standard-library imports continue to
  be handled by :mod:`tavik.frontend`.
* Imported declarations are referenced with ``alias::member`` (normalized to
  ``alias.member`` in the bootstrap AST).  Only ``pub`` declarations are
  exported; accessing a private declaration is an explicit diagnostic.
* Each imported module is flattened into one checked program with mangled
  declaration names, so the interpreter, MIR, LLVM and C backends need no
  separate linker or module loader.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ._core import ast
from ._core.diagnostics import Diagnostic


class ModuleLoadError(Exception):
    """Raised when a local module file cannot be loaded or is cyclic."""


_IMPORT_LINE = re.compile(
    r"^(?P<indent>[ \t]*)import[ \t]+(?P<name>[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)*)"
    r"[ \t]*(?://.*?)?(?P<newline>\r?\n)?$"
)


def _strip_local_imports(
    source: str,
    base_dir: Path,
    stack: list[Path],
    units: list["_Unit"],
    cache: dict[Path, "_Unit"],
    root_base: Path,
    pending: list[tuple[str, Path, str]],
) -> str:
    """Remove local import lines (preserving line count) and queue imports."""
    out: list[str] = []
    for line in source.splitlines(keepends=True):
        match = _IMPORT_LINE.match(line.rstrip("\n"))
        if match is None:
            out.append(line)
            continue
        name = match.group("name")
        if name.startswith("std::") or name.startswith("std."):
            out.append(line)
            continue
        segments = name.split("::")
        if any(segment in {".", ".."} for segment in segments):
            raise ModuleLoadError(f"invalid module path '{name}'")
        path = (base_dir / Path(*segments)).with_suffix(".tvk").resolve()
        if path in stack:
            raise ModuleLoadError(f"cyclic module import involving '{name}' ({path})")
        if not path.is_file():
            raise ModuleLoadError(
                f"module '{name}' not found at {path}"
            )
        pending.append((name.split("::")[-1], path, name))
        # Keep the exact newline shape so diagnostics keep their line numbers.
        if line.endswith("\r\n"):
            out.append("\r\n")
        elif line.endswith("\n"):
            out.append("\n")
    return "".join(out)


@dataclass
class _Unit:
    key: Path | None
    file: str
    raw_source: str
    normalized: str = ""
    prefix: str = ""
    own_names: dict[str, str] = field(default_factory=dict)
    public_names: dict[str, str] = field(default_factory=dict)
    all_names: set[str] = field(default_factory=set)
    imports: dict[str, "_Unit"] = field(default_factory=dict)
    start_line: int = 1
    start_offset: int = 0
    line_count: int = 0
    declarations: list[ast.Node] = field(default_factory=list)


class ModuleCompilation:
    def __init__(
        self,
        normalized: str,
        program: ast.Program,
        units: list[_Unit],
        resolution_diagnostics: list[Diagnostic],
    ):
        self.normalized = normalized
        self.program = program
        self.units = units
        self.resolution_diagnostics = resolution_diagnostics

    def map_diagnostic(self, diagnostic: Diagnostic) -> Diagnostic:
        line = self.normalized.count("\n", 0, diagnostic.start) + 1
        unit = self._unit_for_line(line)
        if unit is None:
            return diagnostic
        local_line = line - unit.start_line + 1
        line_start = self.normalized.rfind("\n", 0, diagnostic.start) + 1
        column = diagnostic.start - line_start + 1
        offset = unit.start_offset + (diagnostic.start - line_start)
        end_offset = unit.start_offset + max(0, diagnostic.end - diagnostic.start) + offset
        return Diagnostic(
            diagnostic.code,
            diagnostic.severity,
            diagnostic.message,
            unit.file,
            offset,
            end_offset,
            local_line,
            column,
            diagnostic.node_id,
            diagnostic.suggestions,
            diagnostic.call_path,
        )

    def map_diagnostics(self, diagnostics: list[Diagnostic]) -> list[Diagnostic]:
        return [self.map_diagnostic(diagnostic) for diagnostic in diagnostics]

    def _unit_for_line(self, line: int) -> _Unit | None:
        for unit in self.units:
            if unit.start_line <= line < unit.start_line + max(unit.line_count, 1):
                return unit
        return None


def has_local_import(source: str) -> bool:
    for line in source.splitlines():
        match = _IMPORT_LINE.match(line)
        if match is None:
            continue
        name = match.group("name")
        if not (name.startswith("std::") or name.startswith("std.")):
            return True
    return False


class _ModuleLoader:
    def __init__(
        self,
        root_source: str,
        file: str,
        normalize: Callable[[str], str],
    ):
        self.root_source = root_source
        self.file = file
        self.normalize = normalize
        self.units: list[_Unit] = []
        self.cache: dict[Path, _Unit] = {}
        self.used_prefixes: set[str] = set()
        valid_file = file and file != "<memory>" and "://" not in file
        self.root_path = Path(file).resolve() if valid_file else None
        self.root_base = self.root_path.parent if self.root_path is not None else Path.cwd()

    def _prefix_for(self, path: Path) -> str:
        try:
            relative = path.relative_to(self.root_base)
            parts = list(relative.with_suffix("").parts)
        except ValueError:
            parts = [path.stem]
        raw = "__".join(re.sub(r"[^A-Za-z0-9_]", "_", part) for part in parts)
        prefix = f"mod__{raw}"
        candidate = prefix
        index = 1
        while candidate in self.used_prefixes:
            candidate = f"{prefix}_{index}"
            index += 1
        self.used_prefixes.add(candidate)
        return candidate

    def load(self) -> ModuleCompilation:
        if self.root_path is None:
            raise ModuleLoadError("local module imports require a source file path")
        root = self._load_unit(
            self.root_source,
            self.file,
            self.root_path,
            None,
            "",
            [],
            self.root_base,
        )
        self.units.append(root)
        combined_parts: list[str] = []
        current_line = 1
        offset = 0
        for unit in self.units:
            text = unit.normalized
            if not text.endswith("\n"):
                text += "\n"
            unit.start_line = current_line
            unit.start_offset = offset
            unit.line_count = text.count("\n")
            combined_parts.append(text)
            offset += len(text)
            current_line += unit.line_count
        combined = "".join(combined_parts)
        from ._core.parser import parse as parse_core

        program = parse_core(combined)
        self._assign_declarations(program)
        self._collect_names()
        rewriter = _ModuleRewriter(self.units, combined)
        program, resolution_diagnostics = rewriter.rewrite(program)
        return ModuleCompilation(combined, program, self.units, resolution_diagnostics)

    def _load_unit(
        self,
        source: str,
        display_file: str,
        path: Path | None,
        cache_key: Path | None,
        prefix: str,
        stack: list[Path],
        base_dir: Path,
    ) -> _Unit:
        pending: list[tuple[str, Path, str]] = []
        prepared = _strip_local_imports(
            source, base_dir, stack, self.units, self.cache, self.root_base, pending
        )
        # Load dependencies first so their mangled names are known.
        imported: dict[str, _Unit] = {}
        for alias, import_path, _last in pending:
            if alias in imported:
                raise ModuleLoadError(f"duplicate module import alias '{alias}'")
            if import_path in self.cache:
                imported[alias] = self.cache[import_path]
                continue
            child_prefix = self._prefix_for(import_path)
            child_source = import_path.read_text(encoding="utf-8")
            child = self._load_unit(
                child_source,
                str(import_path),
                import_path,
                import_path,
                child_prefix,
                stack + ([path] if path is not None else []),
                import_path.parent,
            )
            self.cache[import_path] = child
            self.units.append(child)
            imported[alias] = child
        normalized = self.normalize(prepared)
        if path is None:
            normalized = normalized
        unit = _Unit(
            key=path,
            file=display_file,
            raw_source=source,
            normalized=normalized,
            prefix=prefix,
            imports=imported,
        )
        return unit

    def _assign_declarations(self, program: ast.Program) -> None:
        for decl in program.declarations:
            for unit in self.units:
                if unit.start_offset <= decl.start < unit.start_offset + max(len(unit.normalized), 1):
                    unit.declarations.append(decl)
                    break

    def _collect_names(self) -> None:
        for unit in self.units:
            for decl in unit.declarations:
                name: str | None = None
                is_public = bool(getattr(decl, "is_public", False))
                if isinstance(decl, (ast.ShapeDecl, ast.EnumDecl, ast.FunctionDecl, ast.TraitDecl)):
                    name = decl.name
                if name is None:
                    continue
                mangled = f"{unit.prefix}__{name}" if unit.prefix else name
                unit.own_names[name] = mangled
                unit.all_names.add(name)
                if is_public:
                    unit.public_names[name] = mangled


class _ModuleRewriter:
    def __init__(self, units: list[_Unit], combined: str):
        self.units = units
        self.combined = combined
        self.diagnostics: list[Diagnostic] = []
        self._reported: set[tuple[str, int, int]] = set()

    def _diag(self, code: str, message: str, node: ast.Node) -> None:
        key = (code, node.start, node.end)
        if key in self._reported:
            return
        self._reported.add(key)
        self.diagnostics.append(
            Diagnostic(code, "error", message, "<module>", node.start, node.end, 1, 1, None, [], [])
        )

    def _resolve_type_token(self, token: str, unit: _Unit, type_params: set[str]) -> str:
        if token in type_params:
            return token
        if "." in token:
            parts = token.split(".")
            alias = parts[0]
            imported = unit.imports.get(alias)
            if imported is not None:
                member = parts[1]
                if member in imported.public_names:
                    return ".".join([imported.public_names[member]] + parts[2:])
                if member in imported.all_names:
                    self._diag(
                        "MODULE_PRIVATE_001",
                        f"declaration '{alias}::{member}' is private to module '{alias}'",
                        ast.Node(0, 0),
                    )
                    return token
                self._diag(
                    "MODULE_MEMBER_UNKNOWN_001",
                    f"module '{alias}' has no declaration '{member}'",
                    ast.Node(0, 0),
                )
                return token
            return token
        if token in unit.own_names:
            return unit.own_names[token]
        return token

    def _rewrite_type(
        self,
        type_name: str,
        unit: _Unit,
        type_params: set[str] | None = None,
        *,
        node: ast.Node | None = None,
    ) -> str:
        params = type_params or set()
        pattern = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")

        def replace(match: re.Match[str]) -> str:
            token = match.group(0)
            if token in {"Int", "Float", "Bool", "Text", "Unit", "Option", "Result", "Tuple"}:
                return token
            parts = token.split(".")
            if "." in token:
                alias = parts[0]
                imported = unit.imports.get(alias)
                if imported is not None:
                    member = parts[1]
                    if member in imported.public_names:
                        return ".".join([imported.public_names[member]] + parts[2:])
                    if node is not None:
                        if member in imported.all_names:
                            self._diag(
                                "MODULE_PRIVATE_001",
                                f"declaration '{alias}::{member}' is private to module '{alias}'",
                                node,
                            )
                        else:
                            self._diag(
                                "MODULE_MEMBER_UNKNOWN_001",
                                f"module '{alias}' has no declaration '{member}'",
                                node,
                            )
                    return token
                return token
            if token in params:
                return token
            return unit.own_names.get(token, token)

        return pattern.sub(replace, type_name)

    def _rewrite_path(
        self,
        path: list[str],
        unit: _Unit,
        node: ast.Node,
    ) -> tuple[list[str], bool]:
        """Resolve a qualified path; return (new_parts, changed)."""
        if not path:
            return path, False
        first = path[0]
        imported = unit.imports.get(first)
        if imported is not None and len(path) >= 2:
            member = path[1]
            if member in imported.public_names:
                return [imported.public_names[member]] + path[2:], True
            if member in imported.all_names:
                self._diag(
                    "MODULE_PRIVATE_001",
                    f"declaration '{first}::{member}' is private to module '{first}'",
                    node,
                )
            else:
                self._diag(
                    "MODULE_MEMBER_UNKNOWN_001",
                    f"module '{first}' has no declaration '{member}'",
                    node,
                )
            return path, False
        if first in unit.own_names:
            mapped = unit.own_names[first]
            if mapped != first:
                return [mapped] + path[1:], True
        return path, False

    @staticmethod
    def _path_parts(node: ast.Node) -> list[str] | None:
        if isinstance(node, ast.Name):
            return [node.value]
        if isinstance(node, ast.FieldAccess):
            base = _ModuleRewriter._path_parts(node.target)
            if base is None:
                return None
            return base + [node.name]
        return None

    @staticmethod
    def _build_path(parts: list[str], node: ast.Node) -> ast.Node:
        result: ast.Node = ast.Name(node.start, node.end, parts[0])
        for part in parts[1:]:
            result = ast.FieldAccess(node.start, node.end, result, part)
        return result

    def _rewrite_qualified(self, node: ast.Node, unit: _Unit) -> ast.Node:
        parts = self._path_parts(node)
        if parts is None:
            return self._rewrite_expr(node, unit)
        new_parts, changed = self._rewrite_path(parts, unit, node)
        if not changed:
            return node
        if len(new_parts) == 1:
            return ast.Name(node.start, node.end, new_parts[0])
        return self._build_path(new_parts, node)

    def _rewrite_expr(self, node: ast.Node, unit: _Unit) -> ast.Node:
        if isinstance(node, ast.Literal):
            return node
        if isinstance(node, ast.Name):
            return node
        if isinstance(node, ast.FieldAccess):
            parts = self._path_parts(node)
            if parts is not None:
                new_parts, changed = self._rewrite_path(parts, unit, node)
                if changed:
                    return self._build_path(new_parts, node)
                # Not a top-level/module path; recurse into an arbitrary target.
                target = self._rewrite_expr(node.target, unit)
                if target is not node.target:
                    return ast.FieldAccess(node.start, node.end, target, node.name)
            return node
        if isinstance(node, ast.Call):
            if isinstance(node.callee, ast.Name):
                callee: ast.Node = node.callee
                parts, changed = self._rewrite_path([callee.value], unit, callee)
                if changed:
                    callee = ast.Name(callee.start, callee.end, parts[0])
            else:
                callee_parts = self._path_parts(node.callee)
                if callee_parts is not None:
                    parts, changed = self._rewrite_path(callee_parts, unit, node.callee)
                    if changed:
                        if len(parts) == 1:
                            callee = ast.Name(node.callee.start, node.callee.end, parts[0])
                        else:
                            callee = self._build_path(parts, node.callee)
                    else:
                        callee = self._rewrite_expr(node.callee, unit)
                else:
                    callee = self._rewrite_expr(node.callee, unit)
            args = [
                ast.Argument(arg.start, arg.end, arg.name, self._rewrite_expr(arg.value, unit))
                for arg in node.arguments
            ]
            return ast.Call(node.start, node.end, callee, args)
        if isinstance(node, ast.Unary):
            return ast.Unary(node.start, node.end, node.operator, self._rewrite_expr(node.value, unit))
        if isinstance(node, ast.Binary):
            return ast.Binary(
                node.start,
                node.end,
                self._rewrite_expr(node.left, unit),
                node.operator,
                self._rewrite_expr(node.right, unit),
            )
        if isinstance(node, ast.Between):
            return ast.Between(
                node.start,
                node.end,
                self._rewrite_expr(node.value, unit),
                self._rewrite_expr(node.lower, unit),
                self._rewrite_expr(node.upper, unit),
            )
        if isinstance(node, ast.TupleExpr):
            return ast.TupleExpr(
                node.start,
                node.end,
                [self._rewrite_expr(item, unit) for item in node.items],
            )
        if isinstance(node, ast.SomeExpr):
            return ast.SomeExpr(node.start, node.end, self._rewrite_expr(node.value, unit))
        return node

    def _rewrite_pattern(self, pattern: ast.MatchPattern, unit: _Unit) -> ast.MatchPattern:
        enum_name = pattern.enum_name
        if enum_name is not None:
            parts = enum_name.split(".")
            new_parts, changed = self._rewrite_path(parts, unit, pattern)
            if changed:
                enum_name = ".".join(new_parts)
        items = [self._rewrite_pattern(item, unit) for item in pattern.items]
        guard = None
        return ast.MatchPattern(
            pattern.start,
            pattern.end,
            enum_name,
            pattern.variant,
            pattern.bindings,
            pattern.kind,
            pattern.literal,
            pattern.literal_type,
            items,
            pattern.name,
        )

    def _rewrite_stmt(self, stmt: ast.Node, unit: _Unit) -> ast.Node:
        if isinstance(stmt, ast.LetStmt):
            annotation = (
                self._rewrite_type(stmt.annotation, unit, node=stmt)
                if stmt.annotation is not None
                else None
            )
            return ast.LetStmt(
                stmt.start,
                stmt.end,
                stmt.name,
                annotation,
                self._rewrite_expr(stmt.value, unit),
                stmt.mutable,
            )
        if isinstance(stmt, ast.AssignStmt):
            return ast.AssignStmt(
                stmt.start,
                stmt.end,
                self._rewrite_expr(stmt.target, unit),
                stmt.operator,
                self._rewrite_expr(stmt.value, unit),
            )
        if isinstance(stmt, ast.IfStmt):
            return ast.IfStmt(
                stmt.start,
                stmt.end,
                self._rewrite_expr(stmt.condition, unit),
                [self._rewrite_stmt(item, unit) for item in stmt.then_body],
                [self._rewrite_stmt(item, unit) for item in stmt.else_body]
                if stmt.else_body is not None
                else None,
            )
        if isinstance(stmt, ast.IfLetStmt):
            return ast.IfLetStmt(
                stmt.start,
                stmt.end,
                stmt.name,
                self._rewrite_expr(stmt.value, unit),
                [self._rewrite_stmt(item, unit) for item in stmt.then_body],
                [self._rewrite_stmt(item, unit) for item in stmt.else_body]
                if stmt.else_body is not None
                else None,
            )
        if isinstance(stmt, ast.ReturnStmt):
            return ast.ReturnStmt(
                stmt.start,
                stmt.end,
                self._rewrite_expr(stmt.value, unit) if stmt.value is not None else None,
            )
        if isinstance(stmt, ast.ExprStmt):
            return ast.ExprStmt(stmt.start, stmt.end, self._rewrite_expr(stmt.expression, unit))
        if isinstance(stmt, ast.ArenaStmt):
            return ast.ArenaStmt(
                stmt.start,
                stmt.end,
                stmt.name,
                [self._rewrite_stmt(item, unit) for item in stmt.body],
            )
        if isinstance(stmt, ast.WhileStmt):
            return ast.WhileStmt(
                stmt.start,
                stmt.end,
                self._rewrite_expr(stmt.condition, unit),
                [self._rewrite_stmt(item, unit) for item in stmt.body],
            )
        if isinstance(stmt, ast.MatchStmt):
            arms = []
            for arm in stmt.arms:
                arms.append(
                    ast.MatchArm(
                        arm.start,
                        arm.end,
                        self._rewrite_pattern(arm.pattern, unit),
                        [self._rewrite_stmt(item, unit) for item in arm.body],
                        self._rewrite_expr(arm.guard, unit) if arm.guard is not None else None,
                    )
                )
            return ast.MatchStmt(
                stmt.start,
                stmt.end,
                self._rewrite_expr(stmt.value, unit),
                arms,
            )
        return stmt

    def _rewrite_function(
        self,
        decl: ast.FunctionDecl,
        unit: _Unit,
        *,
        rename: bool = True,
    ) -> ast.FunctionDecl:
        type_params = set(decl.type_params)
        name = unit.own_names.get(decl.name, decl.name) if rename else decl.name
        params = [
            ast.Param(
                param.start,
                param.end,
                param.name,
                self._rewrite_type(param.type_name, unit, type_params, node=param),
                param.mode,
            )
            for param in decl.params
        ]
        return ast.FunctionDecl(
            decl.start,
            decl.end,
            name,
            params,
            self._rewrite_type(decl.return_type, unit, type_params, node=decl),
            set(decl.effects),
            set(decl.failures),
            decl.within_ns,
            [self._rewrite_expr(node, unit) for node in decl.requires],
            [self._rewrite_expr(node, unit) for node in decl.ensures],
            [self._rewrite_stmt(stmt, unit) for stmt in decl.body],
            decl.body_start,
            decl.body_end,
            list(decl.type_params),
            {
                param: [self._rewrite_type(trait, unit, type_params, node=decl) for trait in traits]
                for param, traits in decl.type_bounds.items()
            },
            decl.is_public,
        )

    def _rewrite_decl(self, decl: ast.Node, unit: _Unit) -> ast.Node:
        if isinstance(decl, ast.ShapeDecl):
            type_params = set(decl.type_params)
            name = unit.own_names.get(decl.name, decl.name)
            fields = [
                ast.FieldDecl(
                    field.start,
                    field.end,
                    field.name,
                    self._rewrite_type(field.type_name, unit, type_params, node=field),
                    self._rewrite_expr(field.lower, unit) if field.lower is not None else None,
                    self._rewrite_expr(field.upper, unit) if field.upper is not None else None,
                )
                for field in decl.fields
            ]
            return ast.ShapeDecl(
                decl.start,
                decl.end,
                name,
                fields,
                list(decl.type_params),
                {
                    param: [self._rewrite_type(trait, unit, type_params, node=decl) for trait in traits]
                    for param, traits in decl.type_bounds.items()
                },
                decl.is_public,
            )
        if isinstance(decl, ast.EnumDecl):
            type_params = set(decl.type_params)
            name = unit.own_names.get(decl.name, decl.name)
            variants = [
                ast.EnumVariant(
                    variant.start,
                    variant.end,
                    variant.name,
                    [
                        self._rewrite_type(payload, unit, type_params, node=variant)
                        for payload in variant.payload_types
                    ],
                )
                for variant in decl.variants
            ]
            return ast.EnumDecl(
                decl.start,
                decl.end,
                name,
                variants,
                list(decl.type_params),
                {
                    param: [self._rewrite_type(trait, unit, type_params, node=decl) for trait in traits]
                    for param, traits in decl.type_bounds.items()
                },
                decl.is_public,
            )
        if isinstance(decl, ast.FunctionDecl):
            return self._rewrite_function(decl, unit)
        if isinstance(decl, ast.TraitDecl):
            type_params = {"Self"}
            methods = []
            for method in decl.methods:
                params = [
                    ast.Param(
                        param.start,
                        param.end,
                        param.name,
                        self._rewrite_type(param.type_name, unit, type_params, node=param),
                        param.mode,
                    )
                    for param in method.params
                ]
                methods.append(
                    ast.FunctionDecl(
                        method.start,
                        method.end,
                        method.name,
                        params,
                        self._rewrite_type(method.return_type, unit, type_params, node=method),
                        set(method.effects),
                        set(method.failures),
                        method.within_ns,
                        [],
                        [],
                        [],
                        method.body_start,
                        method.body_end,
                        list(method.type_params),
                        dict(method.type_bounds),
                        method.is_public,
                    )
                )
            return ast.TraitDecl(
                decl.start,
                decl.end,
                unit.own_names.get(decl.name, decl.name),
                methods,
                decl.is_public,
            )
        if isinstance(decl, ast.ImplDecl):
            trait_name = (
                self._rewrite_type(decl.trait_name, unit, node=decl)
                if decl.trait_name is not None
                else None
            )
            for_type = self._rewrite_type(decl.for_type, unit, node=decl)
            methods = [self._rewrite_function(method, unit, rename=False) for method in decl.methods]
            return ast.ImplDecl(
                decl.start,
                decl.end,
                trait_name,
                for_type,
                methods,
                list(decl.type_params),
                dict(decl.type_bounds),
                decl.is_public,
            )
        return decl

    def rewrite(self, program: ast.Program) -> tuple[ast.Program, list[Diagnostic]]:
        declarations: list[ast.Node] = []
        for unit in self.units:
            for decl in unit.declarations:
                declarations.append(self._rewrite_decl(decl, unit))
        return ast.Program(program.start, program.end, declarations), self.diagnostics


def compile_with_modules(
    source: str,
    file: str,
    normalize: Callable[[str], str],
) -> ModuleCompilation | None:
    if not has_local_import(source):
        return None
    loader = _ModuleLoader(source, file, normalize)
    try:
        return loader.load()
    except ModuleLoadError as exc:
        raise
