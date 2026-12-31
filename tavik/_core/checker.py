"""Static checker for Tavik's first runnable subset."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any
from . import ast
from .diagnostics import Diagnostic

BUILTINS: dict[str, dict[str, Any]] = {
    "min": {"params": ["T", "T"], "return": "T", "effects": set(), "fails": set()},
    "max": {"params": ["T", "T"], "return": "T", "effects": set(), "fails": set()},
    "abs": {"params": ["T"], "return": "T", "effects": set(), "fails": set()},
    "len": {"params": ["Text"], "return": "Int", "effects": set(), "fails": set()},
    "print": {"params": ["T"], "return": "Unit", "effects": {"io"}, "fails": set()},
    "assert": {"params": ["Bool"], "return": "Unit", "effects": set(), "fails": set()},
    "some": {"params": ["T"], "return": "Option<T>", "effects": set(), "fails": set()},
    "ok": {"params": ["T"], "return": "Result<T, Unknown>", "effects": set(), "fails": set()},
    "err": {"params": ["T"], "return": "Result<Unknown, T>", "effects": set(), "fails": set()},
    "net.get": {"params": ["Text"], "return": "Text", "effects": {"net"}, "fails": {"NetworkError"}},
    "disk.read": {"params": ["Text"], "return": "Text", "effects": {"disk"}, "fails": {"IoError"}},
    "ui.submit": {"params": ["T"], "return": "Unit", "effects": {"ui"}, "fails": set()},
}

NUMERIC = {"Int", "Float", "Duration", "Bytes", "Length", "Frequency", "Percent"}
DIMENSION_TYPES = {"Duration", "Bytes", "Length", "Frequency", "Percent"}


def split_type_args(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def parse_generic_type(type_name: str) -> tuple[str, list[str]] | None:
    if "<" not in type_name or not type_name.endswith(">"):
        return None
    name, rest = type_name.split("<", 1)
    return name.strip(), split_type_args(rest[:-1])




@dataclass
class VarInfo:
    type_name: str
    mutable: bool = False
    mode: str = "own"

@dataclass
class FunctionInfo:
    decl: ast.FunctionDecl
    direct_effects: set[str] = field(default_factory=set)
    direct_failures: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)
    transitive_effects: set[str] = field(default_factory=set)
    transitive_failures: set[str] = field(default_factory=set)


class TypeChecker:
    def __init__(self, program: ast.Program, file: str = "<memory>"):
        self.program = program
        self.file = file
        self.diagnostics: list[Diagnostic] = []
        self.shapes: dict[str, ast.ShapeDecl] = {}
        self.enums: dict[str, ast.EnumDecl] = {}
        self.functions: dict[str, FunctionInfo] = {}
        self.scopes: list[dict[str, VarInfo]] = []
        self.current_fn: FunctionInfo | None = None
        self.current_return = "Unit"
        self.try_depth = 0
        self.node_ids: dict[int, str] = {}
        self.moved_variables: set[str] = set()

    def add_diag(self, code: str, message: str, node: ast.Node, severity: str = "error", suggestions=None, call_path=None):
        line = self.program_line(node.start)
        column = self.program_column(node.start)
        node_id = self.node_ids.get((node.start, node.end))
        self.diagnostics.append(Diagnostic(code, severity, message, self.file, node.start, node.end,
                                           line, column, node_id, suggestions or [], call_path or []))

    def program_line(self, offset: int) -> int:
        # Parser source is attached by check_source; fallback still points at line 1.
        source = getattr(self, "source", "")
        return source.count("\n", 0, offset) + 1

    def program_column(self, offset: int) -> int:
        source = getattr(self, "source", "")
        last = source.rfind("\n", 0, offset)
        return offset - last

    def push(self): self.scopes.append({})
    def pop(self): self.scopes.pop()
    def define(self, name: str, info: VarInfo, node: ast.Node):
        if not self.scopes:
            self.push()
        if name in self.scopes[-1]:
            self.add_diag("NAME_DUPLICATE_001", f"'{name}' is already declared in this scope", node)
        self.scopes[-1][name] = info
    def lookup(self, name: str) -> VarInfo | None:
        for scope in reversed(self.scopes):
            if name in scope: return scope[name]
        return None

    def check(self, source: str = "") -> list[Diagnostic]:
        self.source = source
        from .node_index import build_index
        try:
            idx = build_index(self.program, source, self.file)
            self.node_ids = {(n["start"], n["end"]): n["node_id"] for n in idx["nodes"]}
        except Exception:
            self.node_ids = {}
        for decl in self.program.declarations:
            if isinstance(decl, ast.ShapeDecl):
                if decl.name in self.shapes or decl.name in self.enums or decl.name in self.functions:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate declaration '{decl.name}'", decl)
                self.shapes[decl.name] = decl
            elif isinstance(decl, ast.EnumDecl):
                if decl.name in self.shapes or decl.name in self.enums or decl.name in self.functions:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate declaration '{decl.name}'", decl)
                self.enums[decl.name] = decl
            elif isinstance(decl, ast.FunctionDecl):
                if decl.name in self.shapes or decl.name in self.enums or decl.name in self.functions:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate declaration '{decl.name}'", decl)
                self.functions[decl.name] = FunctionInfo(decl)
        for shape in self.shapes.values():
            seen_fields = set()
            for field_decl in shape.fields:
                if field_decl.name in seen_fields:
                    self.add_diag("FIELD_DUPLICATE_001", f"duplicate field '{field_decl.name}' in shape {shape.name}", field_decl)
                seen_fields.add(field_decl.name)
                if not self.valid_type(field_decl.type_name):
                    self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{field_decl.type_name}'", field_decl)
        for enum_decl in self.enums.values():
            if not enum_decl.variants:
                self.add_diag("ENUM_EMPTY_001", f"enum '{enum_decl.name}' must declare at least one variant", enum_decl)
            seen_variants: set[str] = set()
            for variant in enum_decl.variants:
                if variant.name in seen_variants:
                    self.add_diag("ENUM_VARIANT_DUPLICATE_001", f"duplicate variant '{variant.name}' in enum {enum_decl.name}", variant)
                seen_variants.add(variant.name)
                for payload_type in variant.payload_types:
                    if not self.valid_type(payload_type):
                        self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{payload_type}'", variant)
        for info in self.functions.values():
            self.check_function(info)
        self._compute_transitive_effects()
        for name, info in self.functions.items():
            missing = info.transitive_effects - info.decl.effects
            if missing:
                self.add_diag("EFFECT_MISSING_001",
                              f"function '{name}' must declare effects: {', '.join(sorted(missing))}", info.decl,
                              suggestions=[{"kind": "add_uses", "description": f"Declare uses {', '.join(sorted(missing))}"}])
            if info.decl.within_ns is not None and info.decl.within_ns <= 8_000_000:
                blocked = info.transitive_effects & {"disk", "process"}
                if blocked:
                    self.add_diag("EFFECT_DEADLINE_001",
                                  f"function '{name}' has a tight deadline but reaches blocking effect(s): {', '.join(sorted(blocked))}",
                                  info.decl,
                                  suggestions=[{"kind": "move_io_outside_frame", "description": "Perform blocking I/O before entering the frame-critical function"}])
            missing_failures = info.transitive_failures - info.decl.failures
            if missing_failures:
                self.add_diag("ERROR_MISSING_001",
                              f"function '{name}' must declare failures: {', '.join(sorted(missing_failures))}", info.decl,
                              suggestions=[{"kind": "add_fails", "description": f"Declare fails {' | '.join(sorted(missing_failures))}"}])
        return self.diagnostics

    def _compute_transitive_effects(self):
        for info in self.functions.values():
            info.transitive_effects = set(info.direct_effects)
            info.transitive_failures = set(info.direct_failures)
        changed = True
        while changed:
            changed = False
            for info in self.functions.values():
                e, f = set(info.transitive_effects), set(info.transitive_failures)
                for target in info.calls:
                    if target in self.functions:
                        e |= self.functions[target].transitive_effects
                        f |= self.functions[target].transitive_failures
                if e != info.transitive_effects or f != info.transitive_failures:
                    info.transitive_effects, info.transitive_failures = e, f
                    changed = True

    def check_function(self, info: FunctionInfo):
        self.current_fn = info
        self.moved_variables = set()
        self.current_return = info.decl.return_type
        self.push()
        for param in info.decl.params:
            if not self.valid_type(param.type_name):
                self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{param.type_name}'", param)
            self.define(param.name, VarInfo(param.type_name, mutable=(param.mode in {"inout", "viewmut"}), mode=param.mode), param)
        for contract in info.decl.requires + info.decl.ensures:
            typ = self.infer(contract)
            if typ != "Bool":
                self.add_diag("CONTRACT_TYPE_001", f"contract must have type Bool, found {typ}", contract)
        self.check_block(info.decl.body, new_scope=False)
        if info.decl.return_type != "Unit" and not self.block_always_returns(info.decl.body):
            self.add_diag("TYPE_RETURN_MISSING_001", f"function '{info.decl.name}' may finish without returning {info.decl.return_type}", info.decl)
        self.pop()

    def block_always_returns(self, statements: list[ast.Node]) -> bool:
        for stmt in statements:
            if isinstance(stmt, ast.ReturnStmt):
                return True
            if isinstance(stmt, ast.IfStmt) and stmt.else_body is not None:
                if self.block_always_returns(stmt.then_body) and self.block_always_returns(stmt.else_body):
                    return True
            if isinstance(stmt, ast.IfLetStmt) and stmt.else_body is not None:
                if self.block_always_returns(stmt.then_body) and self.block_always_returns(stmt.else_body):
                    return True
            if isinstance(stmt, ast.MatchStmt) and stmt.arms:
                value_type = self.infer_for_analysis(stmt.value)
                enum_decl = self.enums.get(value_type)
                exhaustive = False
                seen: set[str] = set()
                has_wildcard = False
                for arm in stmt.arms:
                    if arm.pattern.variant is None:
                        has_wildcard = True
                    else:
                        seen.add(arm.pattern.variant)
                if enum_decl is not None:
                    exhaustive = has_wildcard or seen >= {v.name for v in enum_decl.variants}
                if exhaustive and all(self.block_always_returns(arm.body) for arm in stmt.arms):
                    return True
        return False

    def infer_for_analysis(self, node: ast.Node) -> str:
        # Non-mutating type probe for control-flow analysis; suppress diagnostics.
        saved = list(self.diagnostics)
        try:
            return self.infer(node)
        finally:
            self.diagnostics = saved

    def check_block(self, statements: list[ast.Node], new_scope: bool = True):
        if new_scope: self.push()
        for stmt in statements:
            if isinstance(stmt, ast.LetStmt):
                value_type = self.infer(stmt.value)
                if isinstance(stmt.value, ast.Name) and not self.is_copy_type(value_type):
                    source_info = self.lookup(stmt.value.value)
                    if source_info and source_info.mode in {"view", "viewmut", "share", "inout"}:
                        self.add_diag("OWNERSHIP_MOVE_BORROWED_001", f"cannot move borrowed value '{stmt.value.value}'", stmt.value)
                    else:
                        self.moved_variables.add(stmt.value.value)
                target_type = stmt.annotation or value_type
                if stmt.annotation and not self.assignable(value_type, stmt.annotation):
                    self.add_diag("TYPE_MISMATCH_001", f"cannot assign {value_type} to {stmt.annotation}", stmt.value)
                self.define(stmt.name, VarInfo(target_type, stmt.mutable), stmt)
            elif isinstance(stmt, ast.AssignStmt):
                target_type = self.infer(stmt.target)
                if not self.is_mutable_target(stmt.target):
                    self.add_diag("OWNERSHIP_MUTATION_001", "assignment requires a mutable binding or inout parameter", stmt.target,
                                  suggestions=[{"kind": "use_var_or_inout", "description": "Use var for a local binding or inout for a mutable parameter"}])
                value_type = self.infer(stmt.value)
                if stmt.operator == "=":
                    if not self.assignable(value_type, target_type):
                        self.add_diag("TYPE_MISMATCH_001", f"cannot assign {value_type} to {target_type}", stmt.value)
                else:
                    op = stmt.operator[0]
                    result = self.binary_type(target_type, op, value_type, stmt)
                    if not self.assignable(result, target_type):
                        self.add_diag("TYPE_MISMATCH_002", f"compound assignment produces {result}, expected {target_type}", stmt)
            elif isinstance(stmt, ast.WhileStmt):
                cond = self.infer(stmt.condition)
                if cond != "Bool": self.add_diag("TYPE_CONDITION_001", f"while condition must be Bool, found {cond}", stmt.condition)
                self.check_block(stmt.body)
            elif isinstance(stmt, ast.IfStmt):
                cond = self.infer(stmt.condition)
                if cond != "Bool": self.add_diag("TYPE_CONDITION_001", f"if condition must be Bool, found {cond}", stmt.condition)
                before_moves = set(self.moved_variables)
                self.check_block(stmt.then_body)
                then_moves = set(self.moved_variables)
                self.moved_variables = set(before_moves)
                if stmt.else_body is not None:
                    self.check_block(stmt.else_body)
                    else_moves = set(self.moved_variables)
                    self.moved_variables = then_moves | else_moves
                else:
                    self.moved_variables = before_moves | then_moves
            elif isinstance(stmt, ast.IfLetStmt):
                source_type = self.infer(stmt.value)
                inner = self.bind_inner(source_type)
                if inner is None:
                    self.add_diag("TYPE_OPTION_001", f"if let requires Option<T> or Result<T, E>, found {source_type}", stmt.value)
                    inner = "Error"
                before_moves = set(self.moved_variables)
                self.push(); self.define(stmt.name, VarInfo(inner, mutable=False, mode="view"), stmt)
                self.check_block(stmt.then_body, new_scope=False); self.pop()
                then_moves = set(self.moved_variables)
                self.moved_variables = set(before_moves)
                if stmt.else_body is not None:
                    self.check_block(stmt.else_body)
                    self.moved_variables |= then_moves
                else:
                    self.moved_variables = before_moves | then_moves
            elif isinstance(stmt, ast.MatchStmt):
                self.check_match(stmt)
            elif isinstance(stmt, ast.ReturnStmt):
                if stmt.value is not None:
                    place = self.place_path(stmt.value)
                    if place:
                        root = place.split(".", 1)[0]
                        source_info = self.lookup(root)
                        if source_info and source_info.mode in {"view", "viewmut", "share", "inout"} and not self.is_copy_type(self.lookup(root).type_name if "." not in place else self.infer(stmt.value)):
                            self.add_diag("OWNERSHIP_BORROW_ESCAPE_001", f"borrowed value '{root}' cannot escape through a return", stmt.value)
                actual = "Unit" if stmt.value is None else self.infer(stmt.value)
                if not self.assignable(actual, self.current_return):
                    self.add_diag("TYPE_RETURN_001", f"function returns {self.current_return}, but this return has type {actual}", stmt)
            elif isinstance(stmt, ast.ExprStmt):
                self.infer(stmt.expression)
            elif isinstance(stmt, ast.ArenaStmt):
                self.push(); self.check_block(stmt.body, new_scope=False); self.pop()

        if new_scope: self.pop()

    def valid_type(self, t: str) -> bool:
        if t in {"Bool", "Int", "Float", "Text", "Unit", "Duration", "Bytes", "Length", "Frequency", "Percent", "Vec2", "Error"}:
            return True
        generic = parse_generic_type(t)
        if generic is not None:
            name, args = generic
            if name == "Option":
                return len(args) == 1 and self.valid_type(args[0])
            if name == "Result":
                return len(args) == 2 and all(self.valid_type(arg) for arg in args)
            return False
        return t in self.shapes or t in self.enums

    def option_inner(self, t: str) -> str | None:
        generic = parse_generic_type(t)
        if generic and generic[0] == "Option" and len(generic[1]) == 1:
            return generic[1][0]
        return None

    def result_types(self, t: str) -> tuple[str, str] | None:
        generic = parse_generic_type(t)
        if generic and generic[0] == "Result" and len(generic[1]) == 2:
            return generic[1][0], generic[1][1]
        return None

    def bind_inner(self, t: str) -> str | None:
        inner = self.option_inner(t)
        if inner is not None:
            return inner
        result = self.result_types(t)
        return result[0] if result is not None else None

    def _type_arg_assignable(self, actual: str, expected: str) -> bool:
        if actual == "Unknown" or expected == "Unknown":
            return True
        return self.assignable(actual, expected)

    def assignable(self, actual: str, expected: str) -> bool:
        if actual == "Error" or expected == "Error": return True
        if actual == expected: return True
        if actual == "None" and self.option_inner(expected) is not None: return True
        actual_generic = parse_generic_type(actual)
        expected_generic = parse_generic_type(expected)
        if actual_generic and expected_generic and actual_generic[0] == expected_generic[0]:
            name, actual_args = actual_generic
            _, expected_args = expected_generic
            if len(actual_args) == len(expected_args) and name in {"Option", "Result"}:
                return all(self._type_arg_assignable(a, e) for a, e in zip(actual_args, expected_args))
        return False

    def check_match(self, stmt: ast.MatchStmt):
        value_type = self.infer(stmt.value)
        enum_decl = self.enums.get(value_type)
        if enum_decl is None:
            self.add_diag("MATCH_TYPE_001", f"match requires an enum value, found {value_type}", stmt.value)
        variants = {v.name: v for v in enum_decl.variants} if enum_decl else {}
        seen: set[str] = set()
        wildcard_seen = False
        before_moves = set(self.moved_variables)
        merged_moves: set[str] = set()
        for arm in stmt.arms:
            pattern = arm.pattern
            self.moved_variables = set(before_moves)
            self.push()
            if pattern.variant is None:
                if wildcard_seen:
                    self.add_diag("MATCH_DUPLICATE_001", "duplicate wildcard match arm", pattern)
                wildcard_seen = True
            else:
                if enum_decl is not None and pattern.enum_name != enum_decl.name:
                    self.add_diag("MATCH_ENUM_001",
                                  f"pattern enum '{pattern.enum_name}' does not match value enum '{enum_decl.name}'",
                                  pattern)
                variant = variants.get(pattern.variant or "")
                if enum_decl is not None and variant is None:
                    self.add_diag("MATCH_VARIANT_001",
                                  f"enum '{enum_decl.name}' has no variant '{pattern.variant}'", pattern)
                elif variant is not None:
                    if pattern.variant in seen:
                        self.add_diag("MATCH_DUPLICATE_001",
                                      f"duplicate match arm for variant '{pattern.variant}'", pattern)
                    seen.add(pattern.variant)
                    if wildcard_seen:
                        self.add_diag("MATCH_UNREACHABLE_001",
                                      f"match arm for '{pattern.variant}' is unreachable after wildcard", pattern)
                    if len(pattern.bindings) != len(variant.payload_types):
                        self.add_diag("MATCH_BINDING_ARITY_001",
                                      f"variant '{variant.name}' expects {len(variant.payload_types)} binding(s), found {len(pattern.bindings)}",
                                      pattern)
                    for index, binding_name in enumerate(pattern.bindings):
                        payload_type = variant.payload_types[index] if index < len(variant.payload_types) else "Error"
                        if binding_name in {b for b in pattern.bindings[:index]}:
                            self.add_diag("NAME_DUPLICATE_001",
                                          f"'{binding_name}' is already bound in this pattern", pattern)
                        self.define(binding_name, VarInfo(payload_type, mutable=False, mode="view"), pattern)
            self.check_block(arm.body, new_scope=False)
            self.pop()
            merged_moves |= self.moved_variables
        self.moved_variables = before_moves | merged_moves
        if not stmt.arms:
            self.add_diag("MATCH_EMPTY_001", "match statement requires at least one arm", stmt)
        elif enum_decl is not None and not wildcard_seen and seen != set(variants):
            missing = sorted(set(variants) - seen)
            self.add_diag("MATCH_NON_EXHAUSTIVE_001",
                          f"match on '{enum_decl.name}' is not exhaustive; missing: {', '.join(missing)}", stmt)

    def is_mutable_target(self, node: ast.Node) -> bool:
        if isinstance(node, ast.Name):
            info = self.lookup(node.value)
            return bool(info and info.mutable)
        if isinstance(node, ast.FieldAccess):
            return self.is_mutable_target(node.target)
        return False

    def infer(self, node: ast.Node) -> str:
        if isinstance(node, ast.Literal): return node.type_name
        if isinstance(node, ast.Name):
            info = self.lookup(node.value)
            if info:
                if node.value in self.moved_variables:
                    self.add_diag("OWNERSHIP_USE_AFTER_MOVE_001", f"use of '{node.value}' after it was moved", node)
                return info.type_name
            if node.value in self.shapes: return f"ShapeType:{node.value}"
            self.add_diag("NAME_UNDEFINED_001", f"unknown name '{node.value}'", node)
            return "Error"
        if isinstance(node, ast.Unary):
            if node.operator == "try":
                self.try_depth += 1
                t = self.infer(node.value)
                self.try_depth -= 1
                result = self.result_types(t)
                if result is not None:
                    ok_type, error_type = result
                    enclosing = self.result_types(self.current_return)
                    if enclosing is None:
                        self.add_diag("ERROR_TRY_RESULT_001",
                                      f"try on Result requires the enclosing function to return Result<T, E>, found {self.current_return}",
                                      node)
                    elif not self.assignable(error_type, enclosing[1]):
                        self.add_diag("ERROR_TRY_ERROR_001",
                                      f"try error type {error_type} is not compatible with function error type {enclosing[1]}",
                                      node)
                    return ok_type
                return t
            t = self.infer(node.value)
            if node.operator in {"!", "not"}:
                if t != "Bool": self.add_diag("TYPE_UNARY_001", f"operator {node.operator} requires Bool, found {t}", node)
                return "Bool"
            if node.operator == "-":
                if t not in NUMERIC and t != "Error": self.add_diag("TYPE_UNARY_002", f"unary - requires numeric type, found {t}", node)
                return t
        if isinstance(node, ast.Binary):
            left = self.infer(node.left); right = self.infer(node.right)
            return self.binary_type(left, node.operator, right, node)
        if isinstance(node, ast.Between):
            value_t = self.infer(node.value); lower_t = self.infer(node.lower); upper_t = self.infer(node.upper)
            if value_t != lower_t or value_t != upper_t or value_t not in NUMERIC | {"Text"}:
                self.add_diag("TYPE_BETWEEN_001", f"between requires three values of the same ordered type, found {value_t}, {lower_t}, {upper_t}", node)
            return "Bool"
        if isinstance(node, ast.FieldAccess):
            qname = self.qualified_name(node)
            if qname in BUILTINS: return f"Builtin:{qname}"
            enum_variant = self.enum_constructor(qname)
            if enum_variant is not None:
                enum_decl, variant = enum_variant
                if variant.payload_types:
                    self.add_diag("ENUM_VARIANT_ARITY_001",
                                  f"variant '{variant.name}' of enum '{enum_decl.name}' requires {len(variant.payload_types)} payload argument(s)",
                                  node)
                    return "Error"
                return enum_decl.name
            base = self.infer(node.target)
            if base.startswith("ShapeType:"):
                base = base.split(":", 1)[1]
            shape = self.shapes.get(base)
            if shape:
                for f in shape.fields:
                    if f.name == node.name: return f.type_name
                self.add_diag("FIELD_UNKNOWN_001", f"type {base} has no field '{node.name}'", node)
                return "Error"
            self.add_diag("FIELD_ACCESS_001", f"cannot access field '{node.name}' on {base}", node)
            return "Error"
        if isinstance(node, ast.Call):
            qname = self.qualified_name(node.callee)
            if qname in self.shapes:
                return self.infer_shape_constructor(qname, node)
            enum_variant = self.enum_constructor(qname)
            if enum_variant is not None:
                return self.infer_enum_constructor(enum_variant[0], enum_variant[1], node)
            if qname in BUILTINS:
                return self.infer_builtin(qname, node)
            if qname in self.functions:
                info = self.functions[qname]
                if self.current_fn:
                    self.current_fn.calls.add(qname)
                self.check_call_args(info.decl.params, node.arguments, node)
                if self.try_depth == 0 and info.decl.failures:
                    self.add_diag("ERROR_TRY_REQUIRED_001", f"call to '{qname}' can fail; prefix it with try", node,
                                  suggestions=[{"kind": "add_try", "description": f"Use try {qname}(...)"}])
                elif self.try_depth > 0 and self.current_fn:
                    self.current_fn.direct_failures |= info.decl.failures
                return info.decl.return_type
            if isinstance(node.callee, ast.Name):
                self.add_diag("CALL_UNKNOWN_001", f"unknown function '{qname}'", node.callee)
            else:
                self.infer(node.callee)
            for arg in node.arguments: self.infer(arg.value)
            return "Error"
        self.add_diag("TYPE_INTERNAL_001", f"unsupported expression node {type(node).__name__}", node)
        return "Error"

    def qualified_name(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name): return node.value
        if isinstance(node, ast.FieldAccess):
            base = self.qualified_name(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def enum_constructor(self, qname: str | None) -> tuple[ast.EnumDecl, ast.EnumVariant] | None:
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

    def infer_enum_constructor(self, enum_decl: ast.EnumDecl, variant: ast.EnumVariant, node: ast.Call) -> str:
        if any(arg.name is not None for arg in node.arguments):
            self.add_diag("CALL_NAMED_ARGS_001", f"enum variant {enum_decl.name}.{variant.name} uses positional payloads", node)
        if len(node.arguments) != len(variant.payload_types):
            self.add_diag("ENUM_VARIANT_ARITY_001",
                          f"variant '{variant.name}' expects {len(variant.payload_types)} argument(s), found {len(node.arguments)}",
                          node)
        for index, arg in enumerate(node.arguments):
            actual = self.infer(arg.value)
            if index < len(variant.payload_types):
                expected = variant.payload_types[index]
                if not self.assignable(actual, expected):
                    self.add_diag("TYPE_ARGUMENT_001",
                                  f"variant payload {index + 1} expects {expected}, found {actual}", arg.value)
        return enum_decl.name

    def infer_shape_constructor(self, name: str, node: ast.Call) -> str:
        shape = self.shapes[name]
        fields = {f.name: f for f in shape.fields}
        seen: set[str] = set()
        positional = [a for a in node.arguments if a.name is None]
        if positional:
            self.add_diag("CALL_NAMED_ARGS_001", f"shape constructor {name} requires named arguments", node)
        for arg in node.arguments:
            if arg.name is None: continue
            field = fields.get(arg.name)
            if not field:
                self.add_diag("FIELD_UNKNOWN_001", f"{name} has no field '{arg.name}'", arg)
                self.infer(arg.value)
                continue
            if arg.name in seen: self.add_diag("CALL_ARGUMENT_DUPLICATE_001", f"field '{arg.name}' provided more than once", arg)
            seen.add(arg.name)
            at = self.infer(arg.value)
            if not self.assignable(at, field.type_name):
                self.add_diag("TYPE_MISMATCH_001", f"field '{arg.name}' expects {field.type_name}, found {at}", arg.value)
        missing = set(fields) - seen
        if missing: self.add_diag("CALL_ARGUMENT_MISSING_001", f"missing fields for {name}: {', '.join(sorted(missing))}", node)
        return name

    def infer_builtin(self, name: str, node: ast.Call) -> str:
        spec = BUILTINS[name]
        if self.current_fn:
            self.current_fn.direct_effects |= spec["effects"]
            if self.try_depth > 0: self.current_fn.direct_failures |= spec["fails"]
        if spec["fails"] and self.try_depth == 0:
            self.add_diag("ERROR_TRY_REQUIRED_001", f"call to '{name}' can fail; prefix it with try", node,
                          suggestions=[{"kind": "add_try", "description": f"Use try {name}(...)"}])
        types = [self.infer(a.value) for a in node.arguments]
        expected = spec["params"]
        if name in {"min", "max"}:
            if len(types) != 2: self.add_diag("CALL_ARITY_001", f"{name} expects 2 arguments, found {len(types)}", node)
            elif types[0] != types[1]: self.add_diag("TYPE_ARGUMENT_001", f"{name} arguments must have same type, found {types[0]} and {types[1]}", node)
            elif types[0] not in NUMERIC and types[0] != "Error": self.add_diag("TYPE_ARGUMENT_001", f"{name} requires numeric values", node)
            return types[0] if types else "Error"
        if name == "abs":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"abs expects 1 argument, found {len(types)}", node)
            elif types[0] not in NUMERIC and types[0] != "Error": self.add_diag("TYPE_ARGUMENT_001", f"abs requires numeric value, found {types[0]}", node)
            return types[0] if types else "Error"
        if name == "some":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"some expects 1 argument, found {len(types)}", node)
            return f"Option<{types[0]}>" if types else "Error"
        if name == "ok":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"ok expects 1 argument, found {len(types)}", node)
            return f"Result<{types[0]}, Unknown>" if types else "Error"
        if name == "err":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"err expects 1 argument, found {len(types)}", node)
            return f"Result<Unknown, {types[0]}>" if types else "Error"
        if name == "net.get":
            if len(types) not in {1, 2} or not types or types[0] != "Text":
                self.add_diag("CALL_ARGUMENT_001", "net.get expects url: Text and optional timeout: Duration", node)
            if len(types) == 2 and types[1] != "Duration":
                self.add_diag("CALL_ARGUMENT_001", "net.get timeout must have type Duration", node.arguments[1])
            return "Text"
        if len(types) != len(expected):
            self.add_diag("CALL_ARITY_001", f"{name} expects {len(expected)} argument(s), found {len(types)}", node)
        for i, (actual, want) in enumerate(zip(types, expected)):
            if want != "T" and not self.assignable(actual, want):
                self.add_diag("TYPE_ARGUMENT_001", f"argument {i+1} to {name} expects {want}, found {actual}", node.arguments[i])
        return spec["return"]

    def check_call_args(self, params: list[ast.Param], args: list[ast.Argument], call: ast.Call):
        if len(params) != len(args):
            self.add_diag("CALL_ARITY_001", f"function expects {len(params)} argument(s), found {len(args)}", call)
        by_name = {p.name: p for p in params}
        ordered_params = params
        named = any(a.name is not None for a in args)
        if named and not all(a.name is not None for a in args):
            self.add_diag("CALL_ARGUMENT_STYLE_001", "do not mix named and positional arguments", call)
        used: set[str] = set()
        for i, arg in enumerate(args):
            param = by_name.get(arg.name) if arg.name else (ordered_params[i] if i < len(ordered_params) else None)
            actual = self.infer(arg.value)
            if not param: continue
            if param.name in used: self.add_diag("CALL_ARGUMENT_DUPLICATE_001", f"argument '{param.name}' provided more than once", arg)
            used.add(param.name)
            if not self.assignable(actual, param.type_name):
                self.add_diag("TYPE_ARGUMENT_001", f"parameter '{param.name}' expects {param.type_name}, found {actual}", arg.value)
            if param.mode in {"inout", "viewmut"} and not self.is_mutable_target(arg.value):
                self.add_diag("OWNERSHIP_BORROW_MUT_001", f"argument for {param.mode} parameter '{param.name}' must be a mutable place", arg.value)
            if param.mode in {"view", "viewmut"} and self.place_path(arg.value) is None:
                self.add_diag("OWNERSHIP_BORROW_TEMP_001", f"argument for {param.mode} parameter '{param.name}' must be a named place", arg.value)
            if param.mode == "own" and not self.is_copy_type(actual):
                place = self.place_path(arg.value)
                if place:
                    root = place.split(".", 1)[0]
                    source_info = self.lookup(root)
                    if source_info and source_info.mode in {"view", "viewmut", "share", "inout"}:
                        self.add_diag("OWNERSHIP_MOVE_BORROWED_001", f"cannot move borrowed value '{root}' into own parameter '{param.name}'", arg.value)
                    else:
                        self.moved_variables.add(root)
        # Borrow aliases are checked per call. view/share are shared read borrows;
        # viewmut/inout are exclusive borrows. A named place may not be passed twice
        # when either use is exclusive.
        borrowed: list[tuple[str, str, ast.Argument, str]] = []
        for i, arg in enumerate(args):
            param = by_name.get(arg.name) if arg.name else (ordered_params[i] if i < len(ordered_params) else None)
            if not param or param.mode == "own":
                continue
            place = self.place_path(arg.value)
            if place is None:
                continue
            mode = "exclusive" if param.mode in {"viewmut", "inout"} else "shared"
            for previous_place, previous_mode, previous_arg, previous_name in borrowed:
                overlaps = place == previous_place or place.startswith(previous_place + ".") or previous_place.startswith(place + ".")
                if overlaps and (mode == "exclusive" or previous_mode == "exclusive"):
                    self.add_diag("OWNERSHIP_BORROW_ALIAS_001",
                                  f"conflicting borrows of '{place}' for parameters '{previous_name}' and '{param.name}'",
                                  arg.value, suggestions=[{"kind": "split_borrow", "description": "Pass non-overlapping places or perform the mutable operation in a separate call"}])
            borrowed.append((place, mode, arg, param.name))
        call_places: list[tuple[str, str, str, ast.Argument]] = []
        for i, arg in enumerate(args):
            param = by_name.get(arg.name) if arg.name else (ordered_params[i] if i < len(ordered_params) else None)
            if not param:
                continue
            place = self.place_path(arg.value)
            if place is not None:
                call_places.append((place, param.mode, param.name, arg))
        for place, mode, param_name, arg in call_places:
            if mode != "own":
                continue
            for other_place, other_mode, other_name, _other_arg in call_places:
                overlaps = place == other_place or place.startswith(other_place + ".") or other_place.startswith(place + ".")
                if other_name != param_name and overlaps and other_mode in {"view", "viewmut", "share", "inout"}:
                    self.add_diag("OWNERSHIP_MOVE_BORROWED_001",
                                  f"cannot move '{place}' into own parameter '{param_name}' while it is also borrowed by '{other_name}'", arg.value)
                    break
        missing = [p.name for p in params if p.name not in used]
        if missing: self.add_diag("CALL_ARGUMENT_MISSING_001", f"missing argument(s): {', '.join(missing)}", call)

    def is_copy_type(self, type_name: str, _seen: set[str] | None = None) -> bool:
        if type_name in {"Bool", "Int", "Float", "Text", "Unit", "Duration", "Bytes", "Length", "Frequency", "Percent"}:
            return True
        generic = parse_generic_type(type_name)
        if generic is not None:
            name, args = generic
            if name in {"Option", "Result"}:
                return all(self.is_copy_type(arg, _seen) for arg in args)
            return False
        enum_decl = self.enums.get(type_name)
        if enum_decl is not None:
            seen = set(_seen or ())
            if type_name in seen:
                return False
            seen.add(type_name)
            return all(self.is_copy_type(payload_type, seen)
                       for variant in enum_decl.variants
                       for payload_type in variant.payload_types)
        return False

    def place_path(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name):
            return node.value if self.lookup(node.value) is not None else None
        if isinstance(node, ast.FieldAccess):
            base = self.place_path(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def binary_type(self, left: str, op: str, right: str, node: ast.Node) -> str:
        if "Error" in {left, right}: return "Error"
        if op in {"and", "or"}:
            if left != "Bool" or right != "Bool": self.add_diag("TYPE_BINARY_001", f"{op} requires Bool operands, found {left} and {right}", node)
            return "Bool"
        if op in {"==", "!="}:
            if left != right and not (left == "None" and right.startswith("Option<")) and not (right == "None" and left.startswith("Option<")):
                self.add_diag("TYPE_COMPARE_001", f"cannot compare {left} with {right}", node)
            return "Bool"
        if op in {"<", "<=", ">", ">="}:
            if left != right or (left not in NUMERIC and left != "Text"):
                self.add_diag("TYPE_COMPARE_001", f"cannot order-compare {left} and {right}", node)
            return "Bool"
        if op in {"+", "-"}:
            if left != right or left not in NUMERIC | {"Text"}:
                self.add_diag("TYPE_BINARY_002", f"operator {op} does not support {left} and {right}", node)
                return "Error"
            return left
        if op in {"*", "/", "%"}:
            if op == "*" and left == "Length" and right == "Float": return "Length"
            if op == "/" and left == right and left in DIMENSION_TYPES: return "Float"
            if left == right and left in {"Int", "Float"}: return left if op != "/" else "Float"
            if left in {"Int", "Float"} and right in {"Int", "Float"}: return "Float" if "Float" in {left, right} else "Int"
            self.add_diag("TYPE_BINARY_002", f"operator {op} does not support {left} and {right}", node)
            return "Error"
        return "Error"


def check_program(program: ast.Program, source: str = "", file: str = "<memory>") -> list[Diagnostic]:
    return TypeChecker(program, file).check(source)
