"""Trait declarations, impl blocks and static dispatch support.

Traits are a pure front-end/checker construct: each impl method is desugared
into a top-level function named `trait__<Trait>__<Type>__<method>` (or
`trait__<Type>__<method>` for inherent impls).  The checker validates trait
conformance and method calls; the monomorphizer resolves method calls to direct
calls using the concrete receiver type; the interpreter dispatches by runtime
type.  No runtime trait objects exist.
"""
from __future__ import annotations

import re
from dataclasses import replace

from ._core import ast


class TraitError(RuntimeError):
    pass


def sanitize_type_name(type_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", type_name)


def impl_function_name(trait_name: str | None, for_type: str, method_name: str) -> str:
    safe_type = sanitize_type_name(for_type)
    if trait_name:
        return f"trait__{trait_name}__{safe_type}__{method_name}"
    return f"trait__{safe_type}__{method_name}"


def substitute_self_type(type_name: str, for_type: str) -> str:
    return re.sub(r"\bSelf\b", for_type, type_name)


def _rewrite_expr_self(node: ast.Node, for_type: str) -> ast.Node:
    if isinstance(node, ast.Call):
        return ast.Call(
            node.start,
            node.end,
            _rewrite_expr_self(node.callee, for_type),
            [
                ast.Argument(arg.start, arg.end, arg.name, _rewrite_expr_self(arg.value, for_type))
                for arg in node.arguments
            ],
        )
    if isinstance(node, ast.FieldAccess):
        return ast.FieldAccess(
            node.start, node.end, _rewrite_expr_self(node.target, for_type), node.name
        )
    if isinstance(node, ast.Unary):
        return ast.Unary(
            node.start, node.end, node.operator, _rewrite_expr_self(node.value, for_type)
        )
    if isinstance(node, ast.Binary):
        return ast.Binary(
            node.start,
            node.end,
            _rewrite_expr_self(node.left, for_type),
            node.operator,
            _rewrite_expr_self(node.right, for_type),
        )
    if isinstance(node, ast.Between):
        return ast.Between(
            node.start,
            node.end,
            _rewrite_expr_self(node.value, for_type),
            _rewrite_expr_self(node.lower, for_type),
            _rewrite_expr_self(node.upper, for_type),
        )
    if isinstance(node, ast.TupleExpr):
        return ast.TupleExpr(
            node.start,
            node.end,
            [_rewrite_expr_self(item, for_type) for item in node.items],
        )
    if isinstance(node, ast.Name) and node.value == "Self":
        return ast.Name(node.start, node.end, for_type)
    return node


def _rewrite_stmt_self(node: ast.Node, for_type: str) -> ast.Node:
    if isinstance(node, ast.LetStmt):
        annotation = (
            substitute_self_type(node.annotation, for_type)
            if node.annotation is not None
            else None
        )
        return ast.LetStmt(
            node.start,
            node.end,
            node.name,
            annotation,
            _rewrite_expr_self(node.value, for_type),
            node.mutable,
        )
    if isinstance(node, ast.AssignStmt):
        return ast.AssignStmt(
            node.start,
            node.end,
            _rewrite_expr_self(node.target, for_type),
            node.operator,
            _rewrite_expr_self(node.value, for_type),
        )
    if isinstance(node, ast.ReturnStmt):
        return ast.ReturnStmt(
            node.start,
            node.end,
            _rewrite_expr_self(node.value, for_type) if node.value is not None else None,
        )
    if isinstance(node, ast.ExprStmt):
        return ast.ExprStmt(
            node.start, node.end, _rewrite_expr_self(node.expression, for_type)
        )
    if isinstance(node, ast.IfStmt):
        return ast.IfStmt(
            node.start,
            node.end,
            _rewrite_expr_self(node.condition, for_type),
            [_rewrite_stmt_self(item, for_type) for item in node.then_body],
            [_rewrite_stmt_self(item, for_type) for item in node.else_body]
            if node.else_body is not None
            else None,
        )
    if isinstance(node, ast.IfLetStmt):
        return ast.IfLetStmt(
            node.start,
            node.end,
            node.name,
            _rewrite_expr_self(node.value, for_type),
            [_rewrite_stmt_self(item, for_type) for item in node.then_body],
            [_rewrite_stmt_self(item, for_type) for item in node.else_body]
            if node.else_body is not None
            else None,
        )
    if isinstance(node, ast.WhileStmt):
        return ast.WhileStmt(
            node.start,
            node.end,
            _rewrite_expr_self(node.condition, for_type),
            [_rewrite_stmt_self(item, for_type) for item in node.body],
        )
    if isinstance(node, ast.ArenaStmt):
        return ast.ArenaStmt(
            node.start,
            node.end,
            node.name,
            [_rewrite_stmt_self(item, for_type) for item in node.body],
        )
    if isinstance(node, ast.MatchStmt):
        arms = []
        for arm in node.arms:
            arms.append(
                ast.MatchArm(
                    arm.start,
                    arm.end,
                    arm.pattern,
                    [_rewrite_stmt_self(item, for_type) for item in arm.body],
                    _rewrite_expr_self(arm.guard, for_type) if arm.guard is not None else None,
                )
            )
        return ast.MatchStmt(
            node.start, node.end, _rewrite_expr_self(node.value, for_type), arms
        )
    return node


def _rewrite_function_self(decl: ast.FunctionDecl, for_type: str) -> ast.FunctionDecl:
    params = [
        ast.Param(
            param.start,
            param.end,
            param.name,
            substitute_self_type(param.type_name, for_type),
            param.mode,
        )
        for param in decl.params
    ]
    return ast.FunctionDecl(
        decl.start,
        decl.end,
        decl.name,
        params,
        substitute_self_type(decl.return_type, for_type),
        set(decl.effects),
        set(decl.failures),
        decl.within_ns,
        [_rewrite_expr_self(node, for_type) for node in decl.requires],
        [_rewrite_expr_self(node, for_type) for node in decl.ensures],
        [_rewrite_stmt_self(stmt, for_type) for stmt in decl.body],
        decl.body_start,
        decl.body_end,
        list(decl.type_params),
        dict(decl.type_bounds),
    )


def _replace_method_name(decl: ast.FunctionDecl, name: str) -> ast.FunctionDecl:
    return ast.FunctionDecl(
        decl.start,
        decl.end,
        name,
        decl.params,
        decl.return_type,
        set(decl.effects),
        set(decl.failures),
        decl.within_ns,
        decl.requires,
        decl.ensures,
        decl.body,
        decl.body_start,
        decl.body_end,
        list(decl.type_params),
        dict(decl.type_bounds),
    )


def desugar_traits(program: ast.Program) -> ast.Program:
    declarations: list[ast.Node] = list(program.declarations)
    generated: list[ast.FunctionDecl] = []
    for index, decl in enumerate(declarations):
        if not isinstance(decl, ast.ImplDecl):
            continue
        rewritten_methods: list[ast.FunctionDecl] = []
        for method in decl.methods:
            method = _rewrite_function_self(method, decl.for_type)
            function_name = impl_function_name(decl.trait_name, decl.for_type, method.name)
            generated.append(_replace_method_name(method, function_name))
            rewritten_methods.append(method)
        declarations[index] = replace(decl, methods=rewritten_methods)
    declarations.extend(generated)
    return ast.Program(program.start, program.end, declarations)


def trait_map(program: ast.Program) -> dict[str, ast.TraitDecl]:
    return {
        decl.name: decl
        for decl in program.declarations
        if isinstance(decl, ast.TraitDecl)
    }


def impl_map(program: ast.Program) -> dict[tuple[str, str], ast.ImplDecl]:
    """Map (for_type, method_name) to its unique impl declaration, if unique."""
    result: dict[tuple[str, str], ast.ImplDecl] = {}
    ambiguous: set[tuple[str, str]] = set()
    for decl in program.declarations:
        if not isinstance(decl, ast.ImplDecl):
            continue
        for method in decl.methods:
            key = (decl.for_type, method.name)
            if key in result and result[key] is not decl:
                ambiguous.add(key)
            else:
                result[key] = decl
    for key in ambiguous:
        result.pop(key, None)
    return result


def impl_decls_by_type(program: ast.Program) -> dict[str, list[ast.ImplDecl]]:
    result: dict[str, list[ast.ImplDecl]] = {}
    for decl in program.declarations:
        if isinstance(decl, ast.ImplDecl):
            result.setdefault(decl.for_type, []).append(decl)
    return result
