"""Monomorphization for user-defined generic functions, structs and enums.

The MIR/native pipeline is monomorphic: this pass clones generic declarations
for each concrete instantiation discovered from non-generic roots (``main`` and
other non-generic functions) and rewrites calls, constructors, patterns and
type annotations to mangled concrete names.  The reference interpreter is
dynamically typed and runs the original AST; this pass keeps native lowering
honest while preserving explicit diagnostics for uninferable instantiations.
"""
from __future__ import annotations

from collections import deque
from typing import Any

from ._core import ast
from .traits import impl_function_name


class MonomorphizeError(RuntimeError):
    pass


def _split_generic(type_name: str) -> tuple[str, list[str]] | None:
    if "<" not in type_name or not type_name.endswith(">"):
        return None
    name, rest = type_name.split("<", 1)
    body = rest[:-1]
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(body):
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:index].strip())
            start = index + 1
    parts.append(body[start:].strip())
    return name.strip(), [part for part in parts if part]


def _mangle_type(type_name: str) -> str:
    generic = _split_generic(type_name)
    if generic is not None:
        name, args = generic
        return name + "__" + "__".join(_mangle_type(arg) for arg in args)
    result = []
    for char in type_name:
        result.append(char if char.isalnum() or char == "_" else "_")
    return "".join(result)


def _mangle(name: str, args: list[str]) -> str:
    return name + "__" + "__".join(_mangle_type(arg) for arg in args)


def _qualified_name(node: ast.Node) -> str | None:
    if isinstance(node, ast.Name):
        return node.value
    if isinstance(node, ast.FieldAccess):
        base = _qualified_name(node.target)
        return f"{base}.{node.name}" if base else None
    return None


def _base_and_args(type_name: str) -> tuple[str, list[str]]:
    generic = _split_generic(type_name)
    if generic is None:
        return type_name, []
    return generic


class Monomorphizer:
    def __init__(self, program: ast.Program):
        self.program = program
        self.shapes = {
            d.name: d for d in program.declarations if isinstance(d, ast.ShapeDecl)
        }
        self.enums = {
            d.name: d for d in program.declarations if isinstance(d, ast.EnumDecl)
        }
        self.functions = {
            d.name: d for d in program.declarations if isinstance(d, ast.FunctionDecl)
        }
        self.impl_methods: dict[tuple[str, str], str] = {}
        for decl in program.declarations:
            if isinstance(decl, ast.ImplDecl):
                for method in decl.methods:
                    self.impl_methods[(decl.for_type, method.name)] = impl_function_name(
                        decl.trait_name, decl.for_type, method.name
                    )
        self.concrete_shapes: dict[str, ast.ShapeDecl] = {}
        self.concrete_enums: dict[str, ast.EnumDecl] = {}
        self.concrete_functions: dict[str, ast.FunctionDecl] = {}
        self._shape_queue: deque[tuple[str, list[str]]] = deque()
        self._enum_queue: deque[tuple[str, list[str]]] = deque()
        self._function_queue: deque[tuple[str, list[str]]] = deque()
        self._pending_shape_names: dict[tuple[str, tuple[str, ...]], str] = {}
        self._pending_enum_names: dict[tuple[str, tuple[str, ...]], str] = {}
        self._pending_function_names: dict[tuple[str, tuple[str, ...]], str] = {}
        self._rewritten_root_functions: dict[str, ast.FunctionDecl] = {}
        self._rewritten_root_processed: set[str] = set()

    # -- instantiation bookkeeping -----------------------------------------
    def _request_shape(self, name: str, args: list[str]) -> str:
        key = (name, tuple(args))
        if key in self._pending_shape_names:
            return self._pending_shape_names[key]
        mangled = _mangle(name, args)
        self._pending_shape_names[key] = mangled
        self._shape_queue.append((name, list(args)))
        return mangled

    def _request_enum(self, name: str, args: list[str]) -> str:
        key = (name, tuple(args))
        if key in self._pending_enum_names:
            return self._pending_enum_names[key]
        mangled = _mangle(name, args)
        self._pending_enum_names[key] = mangled
        self._enum_queue.append((name, list(args)))
        return mangled

    def _request_function(self, name: str, args: list[str]) -> str:
        key = (name, tuple(args))
        if key in self._pending_function_names:
            return self._pending_function_names[key]
        mangled = _mangle(name, args)
        self._pending_function_names[key] = mangled
        self._function_queue.append((name, list(args)))
        return mangled

    # -- type substitution --------------------------------------------------
    def _sub_type(self, type_name: str, mapping: dict[str, str]) -> str:
        if type_name in mapping:
            return mapping[type_name]
        generic = _split_generic(type_name)
        if generic is None:
            return type_name
        name, args = generic
        mapped_args = [self._sub_type(arg, mapping) for arg in args]
        if name in {"Option", "Result", "Tuple"}:
            return name + "<" + ", ".join(mapped_args) + ">"
        decl = self.shapes.get(name) or self.enums.get(name)
        if decl is not None and decl.type_params:
            if name in self.shapes:
                return self._request_shape(name, mapped_args)
            return self._request_enum(name, mapped_args)
        return name + "<" + ", ".join(mapped_args) + ">"

    def _concrete_type_name(self, type_name: str) -> str:
        base, args = _base_and_args(type_name)
        if not args:
            return type_name
        if base in self.shapes and self.shapes[base].type_params:
            return _mangle(base, args)
        if base in self.enums and self.enums[base].type_params:
            return _mangle(base, args)
        return type_name

    # -- generic pattern matching for inference ----------------------------
    def _bind_pattern(
        self,
        pattern: str,
        actual: str,
        type_params: list[str],
        mapping: dict[str, str],
    ) -> bool:
        if pattern in type_params:
            if pattern in mapping:
                return mapping[pattern] == actual or actual in {"Unknown", "Error", "None"}
            if actual in {"Unknown", "Error", "None"}:
                return False
            mapping[pattern] = actual
            return True
        pattern_generic = _split_generic(pattern)
        actual_generic = _split_generic(actual)
        if pattern_generic is not None:
            if actual_generic is None or pattern_generic[0] != actual_generic[0]:
                return False
            if len(pattern_generic[1]) != len(actual_generic[1]):
                return False
            return all(
                self._bind_pattern(p, a, type_params, mapping)
                for p, a in zip(pattern_generic[1], actual_generic[1])
            )
        # Generic user type may be written without args in a pattern; only exact
        # matches are possible here.
        if actual == pattern or actual in {"Unknown", "Error"}:
            return True
        if actual == "None" and pattern.startswith("Option<"):
            return True
        return False

    # -- shapes/enums -------------------------------------------------------
    def _instantiate_shape(self, name: str, args: list[str]) -> None:
        mangled = self._request_shape(name, args)
        if mangled in self.concrete_shapes:
            return
        decl = self.shapes[name]
        mapping = {param: arg for param, arg in zip(decl.type_params, args)}
        fields: list[ast.FieldDecl] = []
        for field in decl.fields:
            field_type = self._sub_type(field.type_name, mapping)
            lower = self._rewrite_expr(field.lower, {}, {})[0] if field.lower is not None else None
            upper = self._rewrite_expr(field.upper, {}, {})[0] if field.upper is not None else None
            fields.append(ast.FieldDecl(field.start, field.end, field.name, field_type, lower, upper))
        self.concrete_shapes[mangled] = ast.ShapeDecl(decl.start, decl.end, mangled, fields, [])

    def _instantiate_enum(self, name: str, args: list[str]) -> None:
        mangled = self._request_enum(name, args)
        if mangled in self.concrete_enums:
            return
        decl = self.enums[name]
        mapping = {param: arg for param, arg in zip(decl.type_params, args)}
        variants = [
            ast.EnumVariant(
                variant.start,
                variant.end,
                variant.name,
                [self._sub_type(payload, mapping) for payload in variant.payload_types],
            )
            for variant in decl.variants
        ]
        self.concrete_enums[mangled] = ast.EnumDecl(decl.start, decl.end, mangled, variants, [])

    def _ensure_shape(self, type_name: str) -> ast.ShapeDecl | None:
        if type_name in self.concrete_shapes:
            return self.concrete_shapes[type_name]
        for (name, args), mangled in self._pending_shape_names.items():
            if mangled == type_name:
                self._instantiate_shape(name, list(args))
                return self.concrete_shapes.get(type_name)
        return self.shapes.get(type_name)

    def _ensure_enum(self, type_name: str) -> ast.EnumDecl | None:
        if type_name in self.concrete_enums:
            return self.concrete_enums[type_name]
        for (name, args), mangled in self._pending_enum_names.items():
            if mangled == type_name:
                self._instantiate_enum(name, list(args))
                return self.concrete_enums.get(type_name)
        return self.enums.get(type_name)

    # -- functions ----------------------------------------------------------
    def _instantiate_function(self, name: str, args: list[str]) -> None:
        mangled = self._request_function(name, args)
        if mangled in self.concrete_functions:
            return
        decl = self.functions[name]
        mapping = {param: arg for param, arg in zip(decl.type_params, args)}
        params = [
            ast.Param(
                param.start,
                param.end,
                param.name,
                self._sub_type(param.type_name, mapping),
                param.mode,
            )
            for param in decl.params
        ]
        return_type = self._sub_type(decl.return_type, mapping)
        env = {param.name: param.type_name for param in params}
        body = [self._rewrite_stmt(stmt, env, mapping, return_type) for stmt in decl.body]
        requires = [self._rewrite_expr(node, {}, mapping)[0] for node in decl.requires]
        ensures = [self._rewrite_expr(node, env, mapping)[0] for node in decl.ensures]
        self.concrete_functions[mangled] = ast.FunctionDecl(
            decl.start,
            decl.end,
            mangled,
            params,
            return_type,
            set(decl.effects),
            set(decl.failures),
            decl.within_ns,
            requires,
            ensures,
            body,
            decl.body_start,
            decl.body_end,
            [],
        )

    def _rewrite_root_function(self, decl: ast.FunctionDecl) -> ast.FunctionDecl:
        if decl.name in self._rewritten_root_processed:
            return self._rewritten_root_functions[decl.name]
        self._rewritten_root_processed.add(decl.name)
        params = [
            ast.Param(
                param.start,
                param.end,
                param.name,
                self._sub_type(param.type_name, {}),
                param.mode,
            )
            for param in decl.params
        ]
        return_type = self._sub_type(decl.return_type, {})
        env = {param.name: param.type_name for param in params}
        body = [self._rewrite_stmt(stmt, env, {}, return_type) for stmt in decl.body]
        requires = [self._rewrite_expr(node, {}, {})[0] for node in decl.requires]
        ensures = [self._rewrite_expr(node, env, {})[0] for node in decl.ensures]
        result = ast.FunctionDecl(
            decl.start,
            decl.end,
            decl.name,
            params,
            return_type,
            set(decl.effects),
            set(decl.failures),
            decl.within_ns,
            requires,
            ensures,
            body,
            decl.body_start,
            decl.body_end,
            [],
        )
        self._rewritten_root_functions[decl.name] = result
        return result

    # -- statements ---------------------------------------------------------
    def _rewrite_stmt(
        self,
        stmt: ast.Node,
        env: dict[str, str],
        mapping: dict[str, str],
        return_type: str,
    ) -> ast.Node:
        if isinstance(stmt, ast.LetStmt):
            annotation = (
                self._sub_type(stmt.annotation, mapping)
                if stmt.annotation is not None
                else None
            )
            expected = self._concrete_type_name(annotation) if annotation else None
            value, value_type = self._rewrite_expr(stmt.value, env, mapping, expected)
            declared = annotation or value_type
            env[stmt.name] = declared
            return ast.LetStmt(stmt.start, stmt.end, stmt.name, annotation, value, stmt.mutable)
        if isinstance(stmt, ast.AssignStmt):
            target = self._rewrite_expr(stmt.target, env, mapping)[0]
            target_type = self._static_type(stmt.target, env, mapping)
            value = self._rewrite_expr(stmt.value, env, mapping, target_type)[0]
            return ast.AssignStmt(stmt.start, stmt.end, target, stmt.operator, value)
        if isinstance(stmt, ast.ReturnStmt):
            value = (
                self._rewrite_expr(stmt.value, env, mapping, return_type)[0]
                if stmt.value is not None
                else None
            )
            return ast.ReturnStmt(stmt.start, stmt.end, value)
        if isinstance(stmt, ast.ExprStmt):
            expr = self._rewrite_expr(stmt.expression, env, mapping)[0]
            return ast.ExprStmt(stmt.start, stmt.end, expr)
        if isinstance(stmt, ast.IfStmt):
            condition = self._rewrite_expr(stmt.condition, env, mapping, "Bool")[0]
            then_body = [
                self._rewrite_stmt(item, dict(env), mapping, return_type)
                for item in stmt.then_body
            ]
            else_body = (
                [
                    self._rewrite_stmt(item, dict(env), mapping, return_type)
                    for item in stmt.else_body
                ]
                if stmt.else_body is not None
                else None
            )
            return ast.IfStmt(stmt.start, stmt.end, condition, then_body, else_body)
        if isinstance(stmt, ast.IfLetStmt):
            value, value_type = self._rewrite_expr(stmt.value, env, mapping)
            option_inner = self._option_inner(value_type)
            result_inner = self._result_inner(value_type)
            bound_type = option_inner
            if bound_type is None and result_inner is not None:
                bound_type = result_inner[0]
            if bound_type is None:
                bound_type = "Unknown"
            then_env = dict(env)
            then_env[stmt.name] = bound_type
            then_body = [
                self._rewrite_stmt(item, dict(then_env), mapping, return_type)
                for item in stmt.then_body
            ]
            else_body = (
                [
                    self._rewrite_stmt(item, dict(env), mapping, return_type)
                    for item in stmt.else_body
                ]
                if stmt.else_body is not None
                else None
            )
            return ast.IfLetStmt(stmt.start, stmt.end, stmt.name, value, then_body, else_body)
        if isinstance(stmt, ast.WhileStmt):
            condition = self._rewrite_expr(stmt.condition, env, mapping, "Bool")[0]
            body = [
                self._rewrite_stmt(item, dict(env), mapping, return_type)
                for item in stmt.body
            ]
            return ast.WhileStmt(stmt.start, stmt.end, condition, body)
        if isinstance(stmt, ast.ArenaStmt):
            body = [
                self._rewrite_stmt(item, dict(env), mapping, return_type)
                for item in stmt.body
            ]
            return ast.ArenaStmt(stmt.start, stmt.end, stmt.name, body)
        if isinstance(stmt, ast.MatchStmt):
            value, value_type = self._rewrite_expr(stmt.value, env, mapping)
            arms: list[ast.MatchArm] = []
            for arm in stmt.arms:
                pattern = self._rewrite_pattern(arm.pattern, value_type)
                arm_env = dict(env)
                self._collect_pattern_types(pattern, value_type, arm_env)
                guard = (
                    self._rewrite_expr(arm.guard, arm_env, mapping, "Bool")[0]
                    if arm.guard is not None
                    else None
                )
                body = [
                    self._rewrite_stmt(item, dict(arm_env), mapping, return_type)
                    for item in arm.body
                ]
                arms.append(ast.MatchArm(arm.start, arm.end, pattern, body, guard))
            return ast.MatchStmt(stmt.start, stmt.end, value, arms)
        raise MonomorphizeError(f"monomorphizer does not support statement {type(stmt).__name__}")

    # -- pattern helpers ----------------------------------------------------
    def _option_inner(self, type_name: str) -> str | None:
        generic = _split_generic(type_name)
        if generic is not None and generic[0] == "Option" and len(generic[1]) == 1:
            return generic[1][0]
        return None

    def _result_inner(self, type_name: str) -> tuple[str, str] | None:
        generic = _split_generic(type_name)
        if generic is not None and generic[0] == "Result" and len(generic[1]) == 2:
            return generic[1][0], generic[1][1]
        return None

    def _rewrite_pattern(self, pattern: ast.MatchPattern, value_type: str) -> ast.MatchPattern:
        if pattern.kind == "variant":
            enum_decl = self.enums.get(pattern.enum_name or "")
            concrete_name = pattern.enum_name
            if enum_decl is not None and enum_decl.type_params:
                if value_type in self._pending_enum_names.values() or value_type in self.concrete_enums:
                    concrete_name = value_type
                else:
                    base, args = _base_and_args(value_type)
                    if base.startswith((pattern.enum_name or "") + "__"):
                        concrete_name = base
            return ast.MatchPattern(
                pattern.start,
                pattern.end,
                concrete_name,
                pattern.variant,
                list(pattern.bindings),
                pattern.kind,
                pattern.literal,
                pattern.literal_type,
                [
                    self._rewrite_pattern(item, self._variant_payload_type(value_type, pattern, index))
                    for index, item in enumerate(pattern.items)
                ],
                pattern.name,
            )
        if pattern.kind == "tuple":
            args: list[str] = []
            generic = _split_generic(value_type)
            if generic is not None and generic[0] == "Tuple":
                args = generic[1]
            return ast.MatchPattern(
                pattern.start,
                pattern.end,
                None,
                None,
                list(pattern.bindings),
                pattern.kind,
                pattern.literal,
                pattern.literal_type,
                [
                    self._rewrite_pattern(item, args[index] if index < len(args) else "Unknown")
                    for index, item in enumerate(pattern.items)
                ],
                pattern.name,
            )
        if pattern.kind == "constructor":
            inner = None
            if pattern.name == "some":
                inner = self._option_inner(value_type)
            elif pattern.name in {"ok", "err"}:
                result = self._result_inner(value_type)
                inner = result[0 if pattern.name == "ok" else 1] if result else None
            return ast.MatchPattern(
                pattern.start,
                pattern.end,
                None,
                None,
                list(pattern.bindings),
                pattern.kind,
                pattern.literal,
                pattern.literal_type,
                [
                    self._rewrite_pattern(item, inner or "Unknown")
                    for item in pattern.items
                ],
                pattern.name,
            )
        return pattern

    def _variant_payload_type(
        self, value_type: str, pattern: ast.MatchPattern, index: int
    ) -> str:
        base, _args = _base_and_args(value_type)
        enum_decl = self._ensure_enum(base)
        if enum_decl is None:
            return "Unknown"
        variant = next((v for v in enum_decl.variants if v.name == pattern.variant), None)
        if variant is None or index >= len(variant.payload_types):
            return "Unknown"
        return variant.payload_types[index]

    def _collect_pattern_types(
        self, pattern: ast.MatchPattern, value_type: str, env: dict[str, str]
    ) -> None:
        if pattern.kind == "binding" and pattern.name:
            env[pattern.name] = value_type
        if pattern.kind == "tuple":
            args: list[str] = []
            generic = _split_generic(value_type)
            if generic is not None and generic[0] == "Tuple":
                args = generic[1]
            for index, item in enumerate(pattern.items):
                self._collect_pattern_types(
                    item, args[index] if index < len(args) else "Unknown", env
                )
        if pattern.kind == "variant":
            for index, item in enumerate(pattern.items):
                self._collect_pattern_types(
                    item, self._variant_payload_type(value_type, pattern, index), env
                )
        if pattern.kind == "constructor":
            inner = "Unknown"
            if pattern.name == "some":
                inner = self._option_inner(value_type) or "Unknown"
            elif pattern.name in {"ok", "err"}:
                result = self._result_inner(value_type)
                if result:
                    inner = result[0 if pattern.name == "ok" else 1]
            for item in pattern.items:
                self._collect_pattern_types(item, inner, env)

    # -- expressions --------------------------------------------------------
    def _static_type(
        self, node: ast.Node, env: dict[str, str], mapping: dict[str, str]
    ) -> str:
        """Best-effort static type used for assignment and pattern context."""
        if isinstance(node, ast.Name):
            if node.value in env:
                return env[node.value]
            return "Unknown"
        if isinstance(node, ast.FieldAccess):
            base = self._static_type(node.target, env, mapping)
            shape = self._ensure_shape(base)
            if shape is not None:
                field = next((f for f in shape.fields if f.name == node.name), None)
                if field is not None:
                    if shape.type_params:
                        return field.type_name
                    return field.type_name
        return "Unknown"

    def _rewrite_expr(
        self,
        node: ast.Node,
        env: dict[str, str],
        mapping: dict[str, str],
        expected: str | None = None,
    ) -> tuple[ast.Node, str]:
        if isinstance(node, ast.Literal):
            return node, node.type_name
        if isinstance(node, ast.Name):
            if node.value == "none":
                return node, "None"
            if node.value in env:
                return node, env[node.value]
            return node, "Unknown"
        if isinstance(node, ast.Unary):
            value, value_type = self._rewrite_expr(node.value, env, mapping)
            if node.operator == "try":
                result = self._result_inner(value_type)
                return ast.Unary(node.start, node.end, node.operator, value), (
                    result[0] if result else "Unknown"
                )
            if node.operator in {"!", "not"}:
                return ast.Unary(node.start, node.end, node.operator, value), "Bool"
            return ast.Unary(node.start, node.end, node.operator, value), value_type
        if isinstance(node, ast.Binary):
            left, left_type = self._rewrite_expr(node.left, env, mapping)
            right, right_type = self._rewrite_expr(node.right, env, mapping)
            if node.operator in {"==", "!=", "<", "<=", ">", ">=", "and", "or"}:
                return ast.Binary(node.start, node.end, left, node.operator, right), "Bool"
            if node.operator == "/":
                return ast.Binary(node.start, node.end, left, node.operator, right), "Float"
            if "Float" in {left_type, right_type}:
                result_type = "Float"
            else:
                result_type = left_type
            return ast.Binary(node.start, node.end, left, node.operator, right), result_type
        if isinstance(node, ast.Between):
            value, _ = self._rewrite_expr(node.value, env, mapping)
            lower, _ = self._rewrite_expr(node.lower, env, mapping)
            upper, _ = self._rewrite_expr(node.upper, env, mapping)
            return ast.Between(node.start, node.end, value, lower, upper), "Bool"
        if isinstance(node, ast.TupleExpr):
            items: list[ast.Node] = []
            types: list[str] = []
            for item in node.items:
                new_item, item_type = self._rewrite_expr(item, env, mapping)
                items.append(new_item)
                types.append(item_type)
            return ast.TupleExpr(node.start, node.end, items), "Tuple<" + ", ".join(types) + ">"
        if isinstance(node, ast.FieldAccess):
            qname = _qualified_name(node)
            if qname and "." in qname:
                enum_name, variant_name = qname.rsplit(".", 1)
                if enum_name in self.enums:
                    enum_decl = self.enums[enum_name]
                    variant = next(
                        (v for v in enum_decl.variants if v.name == variant_name), None
                    )
                    if variant is not None:
                        if enum_decl.type_params:
                            concrete = self._concrete_type_from_expected(enum_decl, expected, mapping, [])
                            if concrete is None:
                                raise MonomorphizeError(
                                    f"cannot infer type arguments for generic enum '{enum_name}'; "
                                    "add an explicit type annotation"
                                )
                            target = ast.Name(node.start, node.end, concrete)
                            concrete_decl = self.concrete_enums.get(concrete)
                            payload_type = (
                                concrete_decl.variants[enum_decl.variants.index(variant)].payload_types
                                if concrete_decl is not None
                                else []
                            )
                            return ast.FieldAccess(node.start, node.end, target, node.name), concrete
                        return node, enum_name
            target, target_type = self._rewrite_expr(node.target, env, mapping)
            shape = self._ensure_shape(target_type)
            if shape is not None:
                field = next((f for f in shape.fields if f.name == node.name), None)
                if field is not None:
                    return ast.FieldAccess(node.start, node.end, target, node.name), field.type_name
            return ast.FieldAccess(node.start, node.end, target, node.name), "Unknown"
        if isinstance(node, ast.Call):
            return self._rewrite_call(node, env, mapping, expected)
        raise MonomorphizeError(f"monomorphizer does not support expression {type(node).__name__}")

    def _concrete_type_from_expected(
        self,
        decl: ast.ShapeDecl | ast.EnumDecl,
        expected: str | None,
        mapping: dict[str, str],
        payload_types: list[str],
    ) -> str | None:
        local = dict(mapping)
        if expected:
            if expected in self._pending_enum_names.values() or expected in self._pending_shape_names.values():
                return expected
            base, args = _base_and_args(expected)
            if base == decl.name and len(args) == len(decl.type_params):
                for param, arg in zip(decl.type_params, args):
                    local[param] = arg
                if all(param in local for param in decl.type_params):
                    return _mangle(decl.name, [local[p] for p in decl.type_params])
        if all(param in local for param in decl.type_params):
            return _mangle(decl.name, [local[p] for p in decl.type_params])
        return None

    def _rewrite_call(
        self,
        node: ast.Call,
        env: dict[str, str],
        mapping: dict[str, str],
        expected: str | None,
    ) -> tuple[ast.Node, str]:
        qname = _qualified_name(node.callee)
        if qname is not None and "." in qname:
            enum_name, variant_name = qname.rsplit(".", 1)
            if enum_name in self.enums:
                enum_decl = self.enums[enum_name]
                variant = next(
                    (v for v in enum_decl.variants if v.name == variant_name), None
                )
                if variant is not None:
                    return self._rewrite_enum_call(node, enum_decl, variant, env, mapping, expected)
        if qname in self.shapes:
            return self._rewrite_shape_call(node, self.shapes[qname], env, mapping, expected)
        if qname in self.functions:
            decl = self.functions[qname]
            if decl.type_params:
                return self._rewrite_generic_function_call(node, decl, env, mapping, expected)
            ordered, rewritten_args, arg_types = self._rewrite_arguments(
                node, decl.params, env, mapping
            )
            callee = ast.Name(node.callee.start, node.callee.end, qname)
            new_call = ast.Call(node.start, node.end, callee, rewritten_args)
            return new_call, self._concrete_type_name(decl.return_type)
        if isinstance(node.callee, ast.FieldAccess) and qname not in self.shapes and qname not in self.functions:
            # Static method dispatch on a value receiver (concrete type after
            # monomorphization).
            receiver, receiver_type = self._rewrite_expr(node.callee.target, env, mapping)
            method_name = node.callee.name
            function_name = self.impl_methods.get((receiver_type, method_name))
            if function_name is not None and function_name in self.functions:
                decl = self.functions[function_name]
                concrete_params = [
                    ast.Param(p.start, p.end, p.name, self._sub_type(p.type_name, mapping), p.mode)
                    for p in decl.params
                ]
                raw_args = list(node.arguments)
                if any(arg.name is not None for arg in raw_args):
                    by_name = {arg.name: arg for arg in raw_args if arg.name is not None}
                    ordered = [by_name.get(p.name) for p in concrete_params[1:]]
                    if any(arg is None for arg in ordered):
                        raise MonomorphizeError(
                            f"method '{method_name}' is missing required named arguments"
                        )
                    raw_args = list(ordered) + [arg for arg in raw_args if arg.name is None]
                final_args: list[ast.Argument] = [
                    ast.Argument(receiver.start, receiver.end, None, receiver)
                ]
                for index, arg in enumerate(raw_args):
                    expected_param = (
                        concrete_params[index + 1].type_name
                        if index + 1 < len(concrete_params)
                        else None
                    )
                    value, _ = self._rewrite_expr(arg.value, env, mapping, expected_param)
                    final_args.append(ast.Argument(arg.start, arg.end, None, value))
                callee = ast.Name(node.callee.start, node.callee.end, function_name)
                return ast.Call(node.start, node.end, callee, final_args), self._sub_type(
                    decl.return_type, mapping
                )
        # builtins and ordinary calls (no generic user callee)
        args: list[ast.Argument] = []
        arg_types: list[str] = []
        for arg in node.arguments:
            value, arg_type = self._rewrite_expr(arg.value, env, mapping)
            args.append(ast.Argument(arg.start, arg.end, arg.name, value))
            arg_types.append(arg_type)
        callee, _ = self._rewrite_expr(node.callee, env, mapping)
        new_call = ast.Call(node.start, node.end, callee, args)
        return new_call, self._builtin_type(qname, arg_types, expected)

    def _builtin_type(
        self, name: str | None, arg_types: list[str], expected: str | None
    ) -> str:
        if name in {"min", "max", "abs"}:
            return arg_types[0] if arg_types else "Unknown"
        if name in {"len", "string.len", "math.floor", "math.ceil"}:
            return "Int"
        if name in {"string.contains", "string.starts_with", "string.ends_with", "assert"}:
            return "Bool" if name.startswith("string.") else "Unit"
        if name in {"string.concat"}:
            return "Text"
        if name and name.startswith("math."):
            return "Float"
        if name in {"print"}:
            return "Unit"
        if name == "some":
            return f"Option<{arg_types[0]}>" if arg_types else "Unknown"
        if name in {"ok", "err"}:
            if expected:
                result = self._result_inner(expected)
                if result is not None:
                    return f"Result<{result[0]}, {result[1]}>"
            return "Unknown"
        return "Unknown"

    def _rewrite_arguments(
        self,
        node: ast.Call,
        params: list[ast.Param],
        env: dict[str, str],
        mapping: dict[str, str],
    ) -> tuple[list[ast.Node], list[ast.Argument], list[str]]:
        # Map named arguments onto parameter order.
        ordered_args: list[ast.Argument] = []
        if any(arg.name is not None for arg in node.arguments):
            by_name = {arg.name: arg for arg in node.arguments if arg.name is not None}
            for param in params:
                if param.name in by_name:
                    ordered_args.append(by_name[param.name])
            ordered_args.extend(arg for arg in node.arguments if arg.name is None)
        else:
            ordered_args = list(node.arguments)
        rewritten: list[ast.Argument] = []
        types: list[str] = []
        for index, arg in enumerate(ordered_args):
            expected = (
                self._sub_type(params[index].type_name, mapping)
                if index < len(params)
                else None
            )
            value, value_type = self._rewrite_expr(arg.value, env, mapping, expected)
            rewritten.append(ast.Argument(arg.start, arg.end, arg.name, value))
            types.append(value_type)
        return [], rewritten, types

    def _rewrite_generic_function_call(
        self,
        node: ast.Call,
        decl: ast.FunctionDecl,
        env: dict[str, str],
        mapping: dict[str, str],
        expected: str | None,
    ) -> tuple[ast.Node, str]:
        # First rewrite arguments without a context; use their types to infer.
        raw_args: list[ast.Argument] = []
        arg_types: list[str] = []
        if any(arg.name is not None for arg in node.arguments):
            by_name = {arg.name: arg for arg in node.arguments if arg.name is not None}
            ordered = [by_name.get(param.name) for param in decl.params]
            if any(arg is None for arg in ordered):
                ordered = [arg for arg in (by_name.get(p.name) for p in decl.params) if arg is not None]
            ordered = list(ordered) + [arg for arg in node.arguments if arg.name is None]
        else:
            ordered = list(node.arguments)
        for arg in ordered:
            value, value_type = self._rewrite_expr(arg.value, env, mapping)
            raw_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
            arg_types.append(value_type)
        inferred: dict[str, str] = {}
        for param, arg_type in zip(decl.params, arg_types):
            self._bind_pattern(param.type_name, arg_type, decl.type_params, inferred)
        if expected is not None:
            self._bind_pattern(decl.return_type, expected, decl.type_params, inferred)
        # Substitute outer mapping into inferred type arguments.
        resolved = {
            param: self._sub_type(inferred[param], mapping)
            for param in decl.type_params
            if param in inferred and inferred[param] not in {"Unknown", "Error", "None"}
        }
        missing = [param for param in decl.type_params if param not in resolved]
        if missing:
            raise MonomorphizeError(
                f"cannot infer type argument(s) {', '.join(missing)} for generic function "
                f"'{decl.name}'; add an explicit type annotation"
            )
        type_args = [resolved[param] for param in decl.type_params]
        mangled = self._request_function(decl.name, type_args)
        # Re-rewrite arguments with concrete parameter expectations so nested
        # constructors such as `none` get the right contextual type.
        concrete_params = [
            ast.Param(
                p.start, p.end, p.name, self._sub_type(p.type_name, resolved), p.mode
            )
            for p in decl.params
        ]
        final_args: list[ast.Argument] = []
        for index, arg in enumerate(ordered):
            expected_param = concrete_params[index].type_name if index < len(concrete_params) else None
            value, _ = self._rewrite_expr(arg.value, env, mapping, expected_param)
            final_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
        callee = ast.Name(node.callee.start, node.callee.end, mangled)
        return ast.Call(node.start, node.end, callee, final_args), self._sub_type(
            decl.return_type, resolved
        )

    def _rewrite_shape_call(
        self,
        node: ast.Call,
        decl: ast.ShapeDecl,
        env: dict[str, str],
        mapping: dict[str, str],
        expected: str | None,
    ) -> tuple[ast.Node, str]:
        fields = {field.name: field for field in decl.fields}
        raw_args: list[ast.Argument] = []
        arg_types: dict[str, str] = {}
        for arg in node.arguments:
            value, value_type = self._rewrite_expr(arg.value, env, mapping)
            raw_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
            if arg.name is not None:
                arg_types[arg.name] = value_type
        inferred: dict[str, str] = {}
        if decl.type_params:
            for field in decl.fields:
                if field.name in arg_types:
                    self._bind_pattern(field.type_name, arg_types[field.name], decl.type_params, inferred)
            if expected is not None:
                base, args = _base_and_args(expected)
                if base == decl.name and len(args) == len(decl.type_params):
                    for param, arg in zip(decl.type_params, args):
                        inferred.setdefault(param, arg)
                elif expected in self._pending_shape_names.values():
                    pass
            resolved = {
                param: self._sub_type(inferred[param], mapping)
                for param in decl.type_params
                if param in inferred and inferred[param] not in {"Unknown", "Error", "None"}
            }
            if expected is not None and expected in self._pending_shape_names.values():
                for (pname, pargs), mname in self._pending_shape_names.items():
                    if mname == expected and pname == decl.name:
                        for param, arg in zip(decl.type_params, pargs):
                            inferred.setdefault(param, arg)
                resolved = {
                    param: self._sub_type(inferred[param], mapping)
                    for param in decl.type_params
                    if param in inferred and inferred[param] not in {"Unknown", "Error", "None"}
                }
            missing = [param for param in decl.type_params if param not in resolved]
            if missing:
                raise MonomorphizeError(
                    f"cannot infer type argument(s) {', '.join(missing)} for generic shape "
                    f"'{decl.name}'; add an explicit type annotation"
                )
            mangled = self._request_shape(decl.name, [resolved[p] for p in decl.type_params])
            concrete_fields = {
                field.name: self._sub_type(field.type_name, resolved)
                for field in decl.fields
            }
            final_args: list[ast.Argument] = []
            for arg in node.arguments:
                expected_field = concrete_fields.get(arg.name or "") if arg.name else None
                value, _ = self._rewrite_expr(arg.value, env, mapping, expected_field)
                final_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
            callee = ast.Name(node.callee.start, node.callee.end, mangled)
            return ast.Call(node.start, node.end, callee, final_args), mangled
        callee = ast.Name(node.callee.start, node.callee.end, decl.name)
        final_args = []
        for arg in node.arguments:
            expected_field = fields[arg.name].type_name if arg.name in fields else None
            value, _ = self._rewrite_expr(arg.value, env, mapping, expected_field)
            final_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
        return ast.Call(node.start, node.end, callee, final_args), decl.name

    def _rewrite_enum_call(
        self,
        node: ast.Call,
        enum_decl: ast.EnumDecl,
        variant: ast.EnumVariant,
        env: dict[str, str],
        mapping: dict[str, str],
        expected: str | None,
    ) -> tuple[ast.Node, str]:
        raw_args: list[ast.Argument] = []
        arg_types: list[str] = []
        for arg in node.arguments:
            value, value_type = self._rewrite_expr(arg.value, env, mapping)
            raw_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
            arg_types.append(value_type)
        if enum_decl.type_params:
            inferred: dict[str, str] = {}
            for payload_type, arg_type in zip(variant.payload_types, arg_types):
                self._bind_pattern(payload_type, arg_type, enum_decl.type_params, inferred)
            if expected is not None:
                base, args = _base_and_args(expected)
                if base == enum_decl.name and len(args) == len(enum_decl.type_params):
                    for param, arg in zip(enum_decl.type_params, args):
                        inferred.setdefault(param, arg)
            resolved = {
                param: self._sub_type(inferred[param], mapping)
                for param in enum_decl.type_params
                if param in inferred and inferred[param] not in {"Unknown", "Error", "None"}
            }
            if expected is not None and expected in self._pending_enum_names.values():
                for (ename, eargs), mname in self._pending_enum_names.items():
                    if mname == expected and ename == enum_decl.name:
                        for param, arg in zip(enum_decl.type_params, eargs):
                            inferred.setdefault(param, arg)
                resolved = {
                    param: self._sub_type(inferred[param], mapping)
                    for param in enum_decl.type_params
                    if param in inferred and inferred[param] not in {"Unknown", "Error", "None"}
                }
            missing = [param for param in enum_decl.type_params if param not in resolved]
            if missing:
                raise MonomorphizeError(
                    f"cannot infer type argument(s) {', '.join(missing)} for generic enum "
                    f"'{enum_decl.name}'; add an explicit type annotation"
                )
            mangled = self._request_enum(enum_decl.name, [resolved[p] for p in enum_decl.type_params])
            concrete_payloads = [self._sub_type(p, resolved) for p in variant.payload_types]
            final_args: list[ast.Argument] = []
            for index, arg in enumerate(node.arguments):
                expected_payload = concrete_payloads[index] if index < len(concrete_payloads) else None
                value, _ = self._rewrite_expr(arg.value, env, mapping, expected_payload)
                final_args.append(ast.Argument(arg.start, arg.end, arg.name, value))
            callee = ast.FieldAccess(
                node.callee.start, node.callee.end, ast.Name(node.callee.start, node.callee.start, mangled), variant.name
            )
            return ast.Call(node.start, node.end, callee, final_args), mangled
        return node, enum_decl.name

    # -- driver -------------------------------------------------------------
    def run(self) -> ast.Program:
        # Rewrite all non-generic roots first; their calls enqueue concrete
        # generic instantiations.
        roots: list[ast.FunctionDecl] = []
        for decl in self.program.declarations:
            if isinstance(decl, ast.FunctionDecl) and not decl.type_params:
                roots.append(self._rewrite_root_function(decl))
        # Drain work queues until no new instantiations are discovered.
        while self._shape_queue or self._enum_queue or self._function_queue:
            while self._shape_queue:
                name, args = self._shape_queue.popleft()
                self._instantiate_shape(name, args)
            while self._enum_queue:
                name, args = self._enum_queue.popleft()
                self._instantiate_enum(name, args)
            while self._function_queue:
                name, args = self._function_queue.popleft()
                self._instantiate_function(name, args)
        declarations: list[ast.Node] = []
        for decl in self.program.declarations:
            if isinstance(decl, ast.ShapeDecl):
                if decl.type_params:
                    continue
                if decl.name not in self.concrete_shapes:
                    # Keep non-generic shapes even if unreferenced.
                    self.concrete_shapes[decl.name] = ast.ShapeDecl(
                        decl.start, decl.end, decl.name, decl.fields, []
                    )
            elif isinstance(decl, ast.EnumDecl):
                if decl.type_params:
                    continue
                if decl.name not in self.concrete_enums:
                    self.concrete_enums[decl.name] = ast.EnumDecl(
                        decl.start, decl.end, decl.name, decl.variants, []
                    )
        # Deterministic order: original declaration order for roots, then
        # instantiated declarations ordered by first discovery.
        for decl in self.program.declarations:
            if isinstance(decl, ast.ShapeDecl) and not decl.type_params:
                declarations.append(self.concrete_shapes[decl.name])
            elif isinstance(decl, ast.EnumDecl) and not decl.type_params:
                declarations.append(self.concrete_enums[decl.name])
            elif isinstance(decl, ast.FunctionDecl) and not decl.type_params:
                declarations.append(self._rewritten_root_functions[decl.name])
        for name, decl in self.concrete_shapes.items():
            if name not in {d.name for d in self.shapes.values()}:
                declarations.append(decl)
        for name, decl in self.concrete_enums.items():
            if name not in {d.name for d in self.enums.values()}:
                declarations.append(decl)
        for name, decl in self.concrete_functions.items():
            declarations.append(decl)
        return ast.Program(self.program.start, self.program.end, declarations)


def monomorphize(program: ast.Program) -> ast.Program:
    return Monomorphizer(program).run()
