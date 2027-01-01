"""CFG-based static ownership and borrow checker for the bootstrap AST.

The checker is deliberately independent of the existing ``checker.py`` so it
can be used as an additional analysis pass.  It builds a small basic-block CFG
per function, then runs a forward dataflow analysis over ownership state
(moved places and call/scope scoped loans).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import ast
from .diagnostics import Diagnostic

COPY_LEAVES = {
    "Bool", "Int", "Float", "Text", "Unit", "Duration", "Bytes",
    "Length", "Frequency", "Percent",
}
BORROWED_MODES = {"view", "viewmut", "share", "inout"}
SHARED_MODES = {"view", "share"}
EXCLUSIVE_MODES = {"viewmut", "inout"}
BUILTINS = {
    "min", "max", "abs", "len", "print", "some", "ok", "err",
    "net.get", "disk.read", "ui.submit",
}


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


def is_copy_type(type_name: str, enums: dict[str, ast.EnumDecl] | None = None,
                 _seen: set[str] | None = None) -> bool:
    if type_name in COPY_LEAVES:
        return True
    generic = _split_generic(type_name)
    if generic is not None:
        name, args = generic
        if name in {"Option", "Result"}:
            return all(is_copy_type(arg, enums, _seen) for arg in args)
        return False
    if enums:
        enum_decl = enums.get(type_name)
        if enum_decl is not None:
            seen = set(_seen or ())
            if type_name in seen:
                return False
            seen.add(type_name)
            return all(
                is_copy_type(payload_type, enums, seen)
                for variant in enum_decl.variants
                for payload_type in variant.payload_types
            )
    return False


def overlaps(left: str, right: str) -> bool:
    return left == right or left.startswith(right + ".") or right.startswith(left + ".")


@dataclass(frozen=True)
class Binding:
    key: str
    name: str
    type_name: str
    mutable: bool = False
    mode: str = "own"
    # True when the binding is a borrowed function parameter (or a pattern
    # binding derived from one); unresolved generic parameters then cannot be
    # copied out because an instantiation may be a non-copy aggregate.
    strict_borrow: bool = False

    @property
    def borrowed(self) -> bool:
        return self.mode in BORROWED_MODES


@dataclass(frozen=True)
class Loan:
    place: str
    kind: str  # "shared" or "exclusive"
    scope: int = 0


@dataclass(frozen=True)
class State:
    moved: frozenset[str] = frozenset()
    loans: tuple[Loan, ...] = ()


def merge_states(first: State, second: State) -> State:
    return State(first.moved | second.moved, first.loans + second.loans)


@dataclass
class CFGNode:
    id: int
    kind: str
    payload: Any
    env: dict[str, Binding]
    succ: list[int] = field(default_factory=list)


class _BorrowFlowChecker:
    def __init__(self, program: ast.Program, source: str, file: str):
        self.program = program
        self.source = source
        self.file = file
        self.diagnostics: list[Diagnostic] = []
        self._seen: set[tuple[str, int, int]] = set()
        self.shapes: dict[str, ast.ShapeDecl] = {}
        self.enums: dict[str, ast.EnumDecl] = {}
        self.functions: dict[str, ast.FunctionDecl] = {}
        self.display: dict[str, str] = {}
        self._counter = 0
        self._nodes: list[CFGNode] = []
        for decl in program.declarations:
            if isinstance(decl, ast.ShapeDecl):
                self.shapes[decl.name] = decl
            elif isinstance(decl, ast.EnumDecl):
                self.enums[decl.name] = decl
            elif isinstance(decl, ast.FunctionDecl):
                self.functions[decl.name] = decl

    # ------------------------------------------------------------------ utils
    def new_key(self, name: str) -> str:
        self._counter += 1
        key = f"{name}#{self._counter}"
        self.display[key] = name
        return key

    def display_place(self, path: str) -> str:
        root, dot, rest = path.partition(".")
        return self.display.get(root, root) + (dot + rest if dot else "")

    def add_diag(self, code: str, message: str, node: ast.Node, suggestions=None):
        key = (code, node.start, node.end)
        if key in self._seen:
            return
        self._seen.add(key)
        line = self.source.count("\n", 0, node.start) + 1
        last = self.source.rfind("\n", 0, node.start)
        column = node.start - last
        self.diagnostics.append(
            Diagnostic(code, "error", message, self.file, node.start, node.end,
                       line, column, None, suggestions or [], [])
        )

    def field_type(self, type_name: str, field_name: str) -> str:
        shape = self.shapes.get(type_name)
        if shape:
            for field_decl in shape.fields:
                if field_decl.name == field_name:
                    return field_decl.type_name
        return "Error"

    def qualified_name(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name):
            return node.value
        if isinstance(node, ast.FieldAccess):
            base = self.qualified_name(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def option_inner(self, type_name: str) -> str | None:
        generic = _split_generic(type_name)
        if generic and generic[0] == "Option" and len(generic[1]) == 1:
            return generic[1][0]
        return None

    def pattern_bindings(self, pattern: ast.MatchPattern, value_type: str,
                         result: dict[str, str]) -> None:
        if pattern.kind == "binding" and pattern.name:
            result[pattern.name] = value_type
            return
        if pattern.kind == "tuple":
            generic = _split_generic(value_type)
            args = generic[1] if generic and generic[0] == "Tuple" else []
            for index, item in enumerate(pattern.items):
                self.pattern_bindings(item, args[index] if index < len(args) else "Error", result)
            return
        if pattern.kind == "variant":
            enum_decl = self.enums.get(pattern.enum_name or "")
            if enum_decl is not None and pattern.variant is not None:
                generic = _split_generic(value_type)
                mapping = {}
                if generic and generic[0] == enum_decl.name:
                    mapping = {p: a for p, a in zip(enum_decl.type_params, generic[1])}
                variant = next((v for v in enum_decl.variants if v.name == pattern.variant), None)
                if variant is not None:
                    items = pattern.items
                    if not items and pattern.bindings:
                        items = [ast.MatchPattern(pattern.start, pattern.end, None, None, [],
                                                  kind="binding", name=name)
                                 for name in pattern.bindings]
                    for index, item in enumerate(items):
                        payload = variant.payload_types[index] if index < len(variant.payload_types) else "Error"
                        for param, arg in mapping.items():
                            payload = payload.replace(param, arg) if payload == param else payload
                        self.pattern_bindings(item, payload, result)
            return
        if pattern.kind == "constructor":
            inner = "Error"
            if pattern.name == "some":
                inner = self.option_inner(value_type) or "Error"
            elif pattern.name in {"ok", "err"}:
                generic = _split_generic(value_type)
                if generic and generic[0] == "Result" and len(generic[1]) == 2:
                    inner = generic[1][0 if pattern.name == "ok" else 1]
            for item in pattern.items:
                self.pattern_bindings(item, inner, result)

    def bind_inner(self, type_name: str) -> str | None:
        inner = self.option_inner(type_name)
        if inner is not None:
            return inner
        generic = _split_generic(type_name)
        if generic and generic[0] == "Result" and len(generic[1]) == 2:
            return generic[1][0]
        return None

    def copy_type(self, type_name: str) -> bool:
        if type_name in getattr(self, "current_type_params", set()):
            return True
        return is_copy_type(type_name, self.enums)

    def borrowed_copy_type(self, type_name: str, binding: Binding | None = None) -> bool:
        """Whether a borrowed value may be copied out of its borrow.

        Unresolved generic type parameters are treated as potentially owning:
        an instantiation may be a non-copy aggregate, so returning or moving a
        borrowed parameter of type ``T`` is rejected. Pattern bindings derived
        from an owned value keep the usual generic-copy behaviour.
        """
        if type_name in getattr(self, "current_type_params", set()):
            if binding is None or binding.strict_borrow:
                return False
            return True
        return self.copy_type(type_name)

    def enum_variant(self, qname: str | None) -> tuple[ast.EnumDecl, ast.EnumVariant] | None:
        if not qname or "." not in qname:
            return None
        enum_name, variant_name = qname.rsplit(".", 1)
        enum_decl = self.enums.get(enum_name)
        if enum_decl is None:
            return None
        for variant in enum_decl.variants:
            if variant.name == variant_name:
                return enum_decl, variant
        return None

    def resolve_place(self, node: ast.Node, env: dict[str, Binding]) -> tuple[str | None, Binding | None]:
        if isinstance(node, ast.Name):
            binding = env.get(node.value)
            if binding is None:
                return None, None
            return binding.key, binding
        if isinstance(node, ast.FieldAccess):
            path, binding = self.resolve_place(node.target, env)
            if path is None or binding is None:
                return None, None
            return f"{path}.{node.name}", binding
        return None, None

    def place_type(self, path: str, binding: Binding) -> str:
        type_name = binding.type_name
        rest = path.split(".", 1)[1] if "." in path else ""
        if rest:
            for field_name in rest.split("."):
                type_name = self.field_type(type_name, field_name)
        return type_name

    # ------------------------------------------------------------------ state
    def overlaps_moved(self, state: State, path: str) -> bool:
        return any(overlaps(path, moved) for moved in state.moved)

    def active_loan(self, state: State, path: str, *, exclusive_only: bool = False) -> Loan | None:
        for loan in state.loans:
            if exclusive_only and loan.kind != "exclusive":
                continue
            if overlaps(path, loan.place):
                return loan
        return None

    def check_read(self, state: State, path: str, node: ast.Node):
        if self.overlaps_moved(state, path):
            self.add_diag(
                "OWNERSHIP_USE_AFTER_MOVE_001",
                f"use of '{self.display_place(path)}' after it was moved",
                node,
            )

    def move_place(self, state: State, path: str, binding: Binding, node: ast.Node) -> State:
        display = self.display_place(path)
        type_name = self.place_type(path, binding)
        if binding.borrowed and not self.borrowed_copy_type(type_name, binding):
            self.add_diag(
                "OWNERSHIP_MOVE_BORROWED_001",
                f"cannot move borrowed value '{binding.name}'",
                node,
            )
            return state
        if self.overlaps_moved(state, path):
            self.add_diag(
                "OWNERSHIP_USE_AFTER_MOVE_001",
                f"use of '{display}' after it was moved",
                node,
            )
            return state
        loan = self.active_loan(state, path)
        if loan is not None:
            self.add_diag(
                "OWNERSHIP_MOVE_BORROWED_001",
                f"cannot move '{display}' while it is borrowed",
                node,
            )
            return state
        return State(state.moved | {path}, state.loans)

    # ----------------------------------------------------------- static types
    def static_type(self, node: ast.Node, env: dict[str, Binding]) -> str:
        if isinstance(node, ast.Literal):
            return node.type_name
        if isinstance(node, ast.Name):
            binding = env.get(node.value)
            if binding is not None:
                return binding.type_name
            if node.value in self.shapes:
                return f"ShapeType:{node.value}"
            return "Error"
        if isinstance(node, ast.FieldAccess):
            qname = self.qualified_name(node)
            variant = self.enum_variant(qname)
            if variant is not None:
                return variant[0].name
            if qname in self.shapes or qname in self.functions or qname in BUILTINS:
                return "Error"
            base = self.static_type(node.target, env)
            if base.startswith("ShapeType:"):
                base = base.split(":", 1)[1]
            return self.field_type(base, node.name)
        if isinstance(node, ast.Unary):
            inner = self.static_type(node.value, env)
            if node.operator in {"!", "not"}:
                return "Bool"
            if node.operator == "try":
                generic = _split_generic(inner)
                if generic and generic[0] == "Result" and len(generic[1]) == 2:
                    return generic[1][0]
            return inner
        if isinstance(node, ast.Binary):
            left = self.static_type(node.left, env)
            right = self.static_type(node.right, env)
            if node.operator in {"and", "or", "==", "!=", "<", "<=", ">", ">="}:
                return "Bool"
            if node.operator in {"+", "-", "*", "/", "%"}:
                return left if left != "Error" else right
            return "Error"
        if isinstance(node, ast.Between):
            return "Bool"
        if isinstance(node, ast.SomeExpr):
            return f"Option<{self.static_type(node.value, env)}>"
        if isinstance(node, ast.Call):
            qname = self.qualified_name(node.callee)
            if qname in self.shapes:
                return qname
            variant = self.enum_variant(qname)
            if variant is not None:
                return variant[0].name
            if qname in self.functions:
                return self.functions[qname].return_type
            if qname == "some":
                inner = self.static_type(node.arguments[0].value, env) if node.arguments else "Error"
                return f"Option<{inner}>"
            if qname == "ok":
                inner = self.static_type(node.arguments[0].value, env) if node.arguments else "Error"
                return f"Result<{inner}, Unknown>"
            if qname == "err":
                inner = self.static_type(node.arguments[0].value, env) if node.arguments else "Error"
                return f"Result<Unknown, {inner}>"
            if qname in {"min", "max", "abs"}:
                return self.static_type(node.arguments[0].value, env) if node.arguments else "Error"
            if qname == "len":
                return "Int"
            if qname in {"print", "ui.submit"}:
                return "Unit"
            if qname in {"net.get", "disk.read"}:
                return "Text"
        return "Error"

    # ----------------------------------------------------------- expressions
    def eval_expr(self, node: ast.Node, env: dict[str, Binding], state: State) -> tuple[str, State]:
        if isinstance(node, ast.Literal):
            return node.type_name, state
        if isinstance(node, (ast.Name, ast.FieldAccess)):
            path, binding = self.resolve_place(node, env)
            if path is not None and binding is not None:
                self.check_read(state, path, node)
                return self.place_type(path, binding), state
            if isinstance(node, ast.Name):
                if node.value in self.shapes:
                    return f"ShapeType:{node.value}", state
                return "Error", state
            variant = self.enum_variant(self.qualified_name(node))
            if variant is not None:
                return variant[0].name, state
            base_type, state = self.eval_expr(node.target, env, state)
            if base_type.startswith("ShapeType:"):
                base_type = base_type.split(":", 1)[1]
            return self.field_type(base_type, node.name), state
        if isinstance(node, ast.Unary):
            inner, state = self.eval_expr(node.value, env, state)
            if node.operator in {"!", "not"}:
                return "Bool", state
            if node.operator == "try":
                generic = _split_generic(inner)
                if generic and generic[0] == "Result" and len(generic[1]) == 2:
                    return generic[1][0], state
            return inner, state
        if isinstance(node, ast.Binary):
            left, state = self.eval_expr(node.left, env, state)
            right, state = self.eval_expr(node.right, env, state)
            if node.operator in {"and", "or", "==", "!=", "<", "<=", ">", ">="}:
                return "Bool", state
            if node.operator in {"+", "-", "*", "/", "%"}:
                return (left if left != "Error" else right), state
            return "Error", state
        if isinstance(node, ast.Between):
            _, state = self.eval_expr(node.value, env, state)
            _, state = self.eval_expr(node.lower, env, state)
            _, state = self.eval_expr(node.upper, env, state)
            return "Bool", state
        if isinstance(node, ast.SomeExpr):
            inner, state = self.eval_expr(node.value, env, state)
            return f"Option<{inner}>", state
        if isinstance(node, ast.Call):
            return self.eval_call(node, env, state)
        return "Error", state

    def eval_call(self, node: ast.Call, env: dict[str, Binding], state: State) -> tuple[str, State]:
        qname = self.qualified_name(node.callee)
        if qname in self.shapes:
            return self.eval_shape_ctor(qname, node, env, state)
        variant = self.enum_variant(qname)
        if variant is not None:
            enum_decl, variant_decl = variant
            for index, arg in enumerate(node.arguments):
                if index >= len(variant_decl.payload_types):
                    _, state = self.eval_expr(arg.value, env, state)
                    continue
                payload_type = variant_decl.payload_types[index]
                path, binding = self.resolve_place(arg.value, env)
                if path is not None and binding is not None and (
                    not self.copy_type(payload_type)
                    or (binding.borrowed and not self.borrowed_copy_type(payload_type, binding))
                ):
                    self.check_read(state, path, arg.value)
                    state = self.move_place(state, path, binding, arg.value)
                    continue
                _, state = self.eval_expr(arg.value, env, state)
            return enum_decl.name, state
        if qname in self.functions:
            decl = self.functions[qname]
            state = self.process_call_args(decl.params, node.arguments, env, state)
            return decl.return_type, state
        if qname in BUILTINS:
            types: list[str] = []
            for arg in node.arguments:
                if qname in {"some", "ok", "err"}:
                    path, binding = self.resolve_place(arg.value, env)
                    if path is not None and binding is not None:
                        self.check_read(state, path, arg.value)
                        arg_type = self.place_type(path, binding)
                        if not self.copy_type(arg_type) or (
                            binding.borrowed and not self.borrowed_copy_type(arg_type, binding)
                        ):
                            state = self.move_place(state, path, binding, arg.value)
                    else:
                        arg_type, state = self.eval_expr(arg.value, env, state)
                    types.append(arg_type)
                    continue
                arg_type, state = self.eval_expr(arg.value, env, state)
                types.append(arg_type)
            if qname in {"min", "max", "abs"}:
                return (types[0] if types else "Error"), state
            if qname == "len":
                return "Int", state
            if qname == "some":
                return f"Option<{types[0] if types else 'Error'}>", state
            if qname == "ok":
                return f"Result<{types[0] if types else 'Error'}, Unknown>", state
            if qname == "err":
                return f"Result<Unknown, {types[0] if types else 'Error'}>", state
            if qname in {"print", "ui.submit"}:
                return "Unit", state
            if qname in {"net.get", "disk.read"}:
                return "Text", state
            return "Error", state
        # Unknown/qualified callee: evaluate any sub-expressions for diagnostics.
        if not isinstance(node.callee, ast.Name) and self.qualified_name(node.callee) not in BUILTINS:
            _, state = self.eval_expr(node.callee, env, state)
        for arg in node.arguments:
            _, state = self.eval_expr(arg.value, env, state)
        return "Error", state

    def eval_shape_ctor(self, qname: str, node: ast.Call,
                        env: dict[str, Binding], state: State) -> tuple[str, State]:
        shape = self.shapes[qname]
        fields = {field_decl.name: field_decl for field_decl in shape.fields}
        for arg in node.arguments:
            field_decl = fields.get(arg.name) if arg.name else None
            field_type = field_decl.type_name if field_decl else None
            if field_type is not None:
                path, binding = self.resolve_place(arg.value, env)
                if path is not None and binding is not None and (
                    not self.copy_type(field_type)
                    or (binding.borrowed and not self.borrowed_copy_type(field_type, binding))
                ):
                    self.check_read(state, path, arg.value)
                    state = self.move_place(state, path, binding, arg.value)
                    continue
            _, state = self.eval_expr(arg.value, env, state)
        return qname, state

    def process_call_args(self, params: list[ast.Param], args: list[ast.Argument],
                          env: dict[str, Binding], state: State) -> State:
        by_name = {param.name: param for param in params}
        pairs: list[tuple[ast.Param | None, ast.Argument]] = []
        for index, arg in enumerate(args):
            if arg.name:
                param = by_name.get(arg.name)
            else:
                param = params[index] if index < len(params) else None
            pairs.append((param, arg))

        # Pre-scan named place arguments for conflicts that span the call.
        place_entries: list[tuple[ast.Param, ast.Argument, str, Binding, str]] = []
        for param, arg in pairs:
            if param is None:
                continue
            path, binding = self.resolve_place(arg.value, env)
            if path is None or binding is None:
                continue
            place_entries.append((param, arg, path, binding, self.place_type(path, binding)))

        borrow_entries = [entry for entry in place_entries if entry[0].mode in BORROWED_MODES]
        for index, (param, arg, path, binding, ptype) in enumerate(borrow_entries):
            kind = "exclusive" if param.mode in EXCLUSIVE_MODES else "shared"
            display = self.display_place(path)
            for loan in state.loans:
                if overlaps(path, loan.place) and (kind == "exclusive" or loan.kind == "exclusive"):
                    self.add_diag(
                        "OWNERSHIP_BORROW_ALIAS_001",
                        f"conflicting borrows of '{display}' for parameter '{param.name}'",
                        arg.value,
                        suggestions=[{"kind": "split_borrow", "description": "Pass non-overlapping places or perform the mutable operation in a separate call"}],
                    )
                    break
            for prev_param, prev_arg, prev_path, _prev_binding, _prev_type in borrow_entries[:index]:
                prev_kind = "exclusive" if prev_param.mode in EXCLUSIVE_MODES else "shared"
                if overlaps(path, prev_path) and (kind == "exclusive" or prev_kind == "exclusive"):
                    self.add_diag(
                        "OWNERSHIP_BORROW_ALIAS_001",
                        f"conflicting borrows of '{display}' for parameters '{prev_param.name}' and '{param.name}'",
                        arg.value,
                        suggestions=[{"kind": "split_borrow", "description": "Pass non-overlapping places or perform the mutable operation in a separate call"}],
                    )

        own_entries = [entry for entry in place_entries
                       if entry[0].mode == "own" and not self.copy_type(entry[4])]
        for param, arg, path, binding, ptype in own_entries:
            for borrow_param, borrow_arg, borrow_path, _bb, _bt in borrow_entries:
                if overlaps(path, borrow_path):
                    self.add_diag(
                        "OWNERSHIP_MOVE_BORROWED_001",
                        f"cannot move '{self.display_place(path)}' into own parameter '{param.name}' while it is also borrowed by '{borrow_param.name}'",
                        arg.value,
                    )
                    break

        loans_before = state.loans
        for param, arg in pairs:
            if param is None:
                _, state = self.eval_expr(arg.value, env, state)
                continue
            mode = param.mode
            path, binding = self.resolve_place(arg.value, env)
            if mode == "own":
                if path is not None and binding is not None:
                    ptype = self.place_type(path, binding)
                    self.check_read(state, path, arg.value)
                    if not self.copy_type(ptype) or (
                        binding.borrowed and not self.borrowed_copy_type(ptype, binding)
                    ):
                        state = self.move_place(state, path, binding, arg.value)
                else:
                    _, state = self.eval_expr(arg.value, env, state)
            elif mode in SHARED_MODES:
                if path is None or binding is None:
                    if mode == "view":
                        self.add_diag(
                            "OWNERSHIP_BORROW_TEMP_001",
                            f"argument for {mode} parameter '{param.name}' must be a named place",
                            arg.value,
                        )
                    _, state = self.eval_expr(arg.value, env, state)
                else:
                    self.check_read(state, path, arg.value)
                    for loan in state.loans:
                        if overlaps(path, loan.place) and loan.kind == "exclusive":
                            self.add_diag(
                                "OWNERSHIP_BORROW_ALIAS_001",
                                f"conflicting borrows of '{self.display_place(path)}' for parameter '{param.name}'",
                                arg.value,
                            )
                            break
                    state = State(state.moved, state.loans + (Loan(path, "shared", 0),))
            elif mode in EXCLUSIVE_MODES:
                if path is None or binding is None:
                    if mode == "viewmut":
                        self.add_diag(
                            "OWNERSHIP_BORROW_TEMP_001",
                            f"argument for {mode} parameter '{param.name}' must be a named place",
                            arg.value,
                        )
                    self.add_diag(
                        "OWNERSHIP_BORROW_MUT_001",
                        f"argument for {mode} parameter '{param.name}' must be a mutable place",
                        arg.value,
                    )
                    _, state = self.eval_expr(arg.value, env, state)
                else:
                    self.check_read(state, path, arg.value)
                    if not binding.mutable:
                        self.add_diag(
                            "OWNERSHIP_BORROW_MUT_001",
                            f"argument for {mode} parameter '{param.name}' must be a mutable place",
                            arg.value,
                        )
                    for loan in state.loans:
                        if overlaps(path, loan.place):
                            self.add_diag(
                                "OWNERSHIP_BORROW_ALIAS_001",
                                f"conflicting borrows of '{self.display_place(path)}' for parameter '{param.name}'",
                                arg.value,
                            )
                            break
                    state = State(state.moved, state.loans + (Loan(path, "exclusive", 0),))
            else:
                _, state = self.eval_expr(arg.value, env, state)
        # Calls end all borrows created for their arguments.
        return State(state.moved, loans_before)

    # ------------------------------------------------------------ statements
    def exec_let(self, payload: Any, env: dict[str, Binding], state: State) -> State:
        stmt, new_binding = payload
        path, binding = self.resolve_place(stmt.value, env)
        if path is not None and binding is not None:
            value_type = self.place_type(path, binding)
            self.check_read(state, path, stmt.value)
            if not self.copy_type(value_type):
                state = self.move_place(state, path, binding, stmt.value)
        else:
            _, state = self.eval_expr(stmt.value, env, state)
        if new_binding.key in state.moved or any(
            moved == new_binding.key or moved.startswith(new_binding.key + ".")
            for moved in state.moved
        ):
            state = State(
                frozenset(m for m in state.moved
                          if m != new_binding.key and not m.startswith(new_binding.key + ".")),
                state.loans,
            )
        return state

    def exec_assign(self, stmt: ast.AssignStmt, env: dict[str, Binding], state: State) -> State:
        path, binding = self.resolve_place(stmt.target, env)
        if path is not None and binding is not None and not binding.mutable:
            if binding.mode in SHARED_MODES:
                message = f"cannot mutate '{binding.name}' through shared borrow '{binding.mode}'"
            else:
                message = "assignment requires a mutable binding or viewmut/inout parameter"
            self.add_diag(
                "OWNERSHIP_MUTATION_001", message, stmt.target,
                suggestions=[{"kind": "use_var_or_inout", "description": "Use var for a local binding or viewmut/inout for a mutable parameter"}],
            )
        if stmt.operator != "=":
            if path is not None:
                self.check_read(state, path, stmt.target)
            _, state = self.eval_expr(stmt.value, env, state)
            return state

        # '=' reassigns/reinitializes the target.
        if path is not None:
            # Writing a field of an already moved parent is still a moved use.
            parent_moved = any(moved != path and path.startswith(moved + ".")
                               for moved in state.moved)
            if parent_moved:
                self.add_diag(
                    "OWNERSHIP_USE_AFTER_MOVE_001",
                    f"use of '{self.display_place(path)}' after it was moved",
                    stmt.target,
                )
        value_path, value_binding = self.resolve_place(stmt.value, env)
        if value_path is not None and value_binding is not None:
            value_type = self.place_type(value_path, value_binding)
            self.check_read(state, value_path, stmt.value)
            if not self.copy_type(value_type) and value_path != path:
                state = self.move_place(state, value_path, value_binding, stmt.value)
        else:
            _, state = self.eval_expr(stmt.value, env, state)
        if path is not None:
            state = State(
                frozenset(m for m in state.moved if not overlaps(m, path)),
                state.loans,
            )
        return state

    def exec_return(self, stmt: ast.ReturnStmt, env: dict[str, Binding], state: State) -> State:
        if stmt.value is None:
            return state
        path, binding = self.resolve_place(stmt.value, env)
        value_type, state = self.eval_expr(stmt.value, env, state)
        if path is not None and binding is not None and binding.borrowed and not self.borrowed_copy_type(value_type, binding):
            self.add_diag(
                "OWNERSHIP_BORROW_ESCAPE_001",
                f"borrowed value '{binding.name}' cannot escape through a return",
                stmt.value,
            )
        return state

    # -------------------------------------------------------------------- CFG
    def new_node(self, kind: str, payload: Any, env: dict[str, Binding]) -> int:
        node = CFGNode(len(self._nodes), kind, payload, dict(env))
        self._nodes.append(node)
        return node.id

    def connect(self, preds: list[int], target: int):
        for pred in preds:
            if target not in self._nodes[pred].succ:
                self._nodes[pred].succ.append(target)

    def compile_block(self, stmts: list[ast.Node], env: dict[str, Binding], preds: list[int]) -> list[int]:
        current = preds
        for stmt in stmts:
            if not current:
                break
            current = self.compile_stmt(stmt, env, current)
        return current

    def compile_stmt(self, stmt: ast.Node, env: dict[str, Binding], preds: list[int]) -> list[int]:
        if isinstance(stmt, ast.LetStmt):
            binding_type = stmt.annotation or self.static_type(stmt.value, env)
            new_binding = Binding(self.new_key(stmt.name), stmt.name, binding_type,
                                  stmt.mutable, "own")
            node_id = self.new_node("let", (stmt, new_binding), env)
            self.connect(preds, node_id)
            env[stmt.name] = new_binding
            return [node_id]
        if isinstance(stmt, ast.AssignStmt):
            node_id = self.new_node("assign", stmt, env)
            self.connect(preds, node_id)
            return [node_id]
        if isinstance(stmt, ast.ExprStmt):
            node_id = self.new_node("expr", stmt, env)
            self.connect(preds, node_id)
            return [node_id]
        if isinstance(stmt, ast.ReturnStmt):
            node_id = self.new_node("return", stmt, env)
            self.connect(preds, node_id)
            return []
        if isinstance(stmt, ast.ArenaStmt):
            child_env = dict(env)
            return self.compile_block(stmt.body, child_env, preds)
        if isinstance(stmt, ast.IfStmt):
            cond_id = self.new_node("cond", stmt.condition, env)
            self.connect(preds, cond_id)
            then_env = dict(env)
            then_exits = self.compile_block(stmt.then_body, then_env, [cond_id])
            if stmt.else_body is not None:
                else_env = dict(env)
                else_exits = self.compile_block(stmt.else_body, else_env, [cond_id])
            else:
                else_exits = [cond_id]
            exits: list[int] = []
            for exit_id in then_exits + else_exits:
                if exit_id not in exits:
                    exits.append(exit_id)
            return exits
        if isinstance(stmt, ast.IfLetStmt):
            eval_id = self.new_node("iflet", stmt, env)
            self.connect(preds, eval_id)
            inner = self.bind_inner(self.static_type(stmt.value, env)) or "Error"
            then_env = dict(env)
            _source_path, source_binding = self.resolve_place(stmt.value, env)
            pattern_binding = Binding(
                self.new_key(stmt.name), stmt.name, inner, False, "view",
                bool(source_binding and source_binding.strict_borrow),
            )
            then_env[stmt.name] = pattern_binding
            then_exits = self.compile_block(stmt.then_body, then_env, [eval_id])
            if stmt.else_body is not None:
                else_env = dict(env)
                else_exits = self.compile_block(stmt.else_body, else_env, [eval_id])
            else:
                else_exits = [eval_id]
            exits: list[int] = []
            for exit_id in then_exits + else_exits:
                if exit_id not in exits:
                    exits.append(exit_id)
            return exits
        if isinstance(stmt, ast.MatchStmt):
            match_id = self.new_node("match", stmt, env)
            self.connect(preds, match_id)
            value_type = self.static_type(stmt.value, env)
            _source_path, source_binding = self.resolve_place(stmt.value, env)
            source_strict_borrow = bool(source_binding and source_binding.strict_borrow)
            exits: list[int] = []
            for arm in stmt.arms:
                arm_env = dict(env)
                bindings: dict[str, str] = {}
                self.pattern_bindings(arm.pattern, value_type, bindings)
                for binding_name, binding_type in bindings.items():
                    key = self.new_key(binding_name)
                    arm_env[binding_name] = Binding(
                        key, binding_name, binding_type, False, "view",
                        source_strict_borrow,
                    )
                arm_exits = self.compile_block(arm.body, arm_env, [match_id])
                for exit_id in arm_exits:
                    if exit_id not in exits:
                        exits.append(exit_id)
            # A wildcard/exhaustive match always continues; if all arms diverge,
            # there is no successor.
            return exits
        if isinstance(stmt, ast.WhileStmt):
            cond_id = self.new_node("cond", stmt.condition, env)
            self.connect(preds, cond_id)
            body_env = dict(env)
            body_exits = self.compile_block(stmt.body, body_env, [cond_id])
            self.connect(body_exits, cond_id)  # loop back-edge
            return [cond_id]
        # Unknown statement: evaluate as expression statement best-effort.
        node_id = self.new_node("expr", ast.ExprStmt(stmt.start, stmt.end, stmt), env)
        self.connect(preds, node_id)
        return [node_id]

    def execute_node(self, node: CFGNode, state: State) -> State:
        if node.kind == "start":
            return state
        if node.kind == "cond":
            _, state = self.eval_expr(node.payload, node.env, state)
            return state
        if node.kind == "iflet":
            _, state = self.eval_expr(node.payload.value, node.env, state)
            return state
        if node.kind == "match":
            _, state = self.eval_expr(node.payload.value, node.env, state)
            return state
        if node.kind == "let":
            return self.exec_let(node.payload, node.env, state)
        if node.kind == "assign":
            return self.exec_assign(node.payload, node.env, state)
        if node.kind == "expr":
            _, state = self.eval_expr(node.payload.expression, node.env, state)
            return state
        if node.kind == "return":
            return self.exec_return(node.payload, node.env, state)
        return state

    def analyze_function(self, decl: ast.FunctionDecl):
        self.current_type_params = set(decl.type_params)
        self._nodes = []
        env: dict[str, Binding] = {}
        for param in decl.params:
            key = self.new_key(param.name)
            binding = Binding(
                key, param.name, param.type_name,
                param.mode in {"inout", "viewmut"}, param.mode,
                param.mode in BORROWED_MODES,
            )
            env[param.name] = binding
        entry = self.new_node("start", None, env)
        self.compile_block(decl.body, env, [entry])

        in_states: dict[int, State] = {entry: State()}
        out_states: dict[int, State] = {}
        worklist = [entry]
        while worklist:
            node_id = worklist.pop()
            node = self._nodes[node_id]
            state_in = in_states.get(node_id)
            if state_in is None:
                continue
            state_out = self.execute_node(node, state_in)
            previous = out_states.get(node_id)
            if previous is not None and previous == state_out:
                continue
            out_states[node_id] = state_out
            for succ in node.succ:
                old = in_states.get(succ)
                merged = state_out if old is None else merge_states(old, state_out)
                if old is None or merged != old:
                    in_states[succ] = merged
                    worklist.append(succ)

    def check(self) -> list[Diagnostic]:
        for decl in self.program.declarations:
            if isinstance(decl, ast.FunctionDecl):
                self.analyze_function(decl)
        self.diagnostics.sort(key=lambda diag: (diag.start, diag.end, diag.code, diag.message))
        return self.diagnostics


def check_borrows(program: ast.Program, source: str = "", file: str = "<memory>") -> list[Diagnostic]:
    """Run CFG-based ownership/borrow analysis over a bootstrap AST program."""
    return _BorrowFlowChecker(program, source, file).check()
