"""Small deterministic interpreter for Tavik's executable subset."""
from __future__ import annotations
from dataclasses import dataclass
import copy
from typing import Any
from . import ast
from .values import Quantity

class TavikRuntimeError(Exception): pass

@dataclass
class Some:
    value: Any

@dataclass
class PShape:
    name: str
    fields: dict[str, Any]

@dataclass
class PEnum:
    name: str
    variant: str
    payload: list[Any]

@dataclass
class PResult:
    ok: bool
    value: Any

class ErrSignal(Exception):
    def __init__(self, value): self.value = value

class Cell:
    def __init__(self, value: Any, mutable: bool = False):
        self.value = value
        self.mutable = mutable

class FieldCell:
    def __init__(self, shape: PShape, field: str, mutable: bool):
        self.shape = shape
        self.field = field
        self.mutable = mutable
    @property
    def value(self): return self.shape.fields[self.field]
    @value.setter
    def value(self, v): self.shape.fields[self.field] = v

class Environment:
    def __init__(self, parent: Environment | None = None):
        self.parent = parent
        self.values: dict[str, Cell | FieldCell] = {}
    def define(self, name: str, value: Any, mutable: bool = False):
        self.values[name] = Cell(value, mutable)
    def define_cell(self, name: str, cell: Cell | FieldCell):
        self.values[name] = cell
    def find_cell(self, name: str):
        if name in self.values: return self.values[name]
        return self.parent.find_cell(name) if self.parent else None
    def get(self, name: str):
        cell = self.find_cell(name)
        if cell is None: raise TavikRuntimeError(f"unknown name '{name}'")
        return cell.value
    def assign(self, name: str, value: Any):
        cell = self.find_cell(name)
        if cell is None: raise TavikRuntimeError(f"unknown name '{name}'")
        if not cell.mutable: raise TavikRuntimeError(f"'{name}' is immutable")
        cell.value = value

class ReturnSignal(Exception):
    def __init__(self, value): self.value = value

class Interpreter:
    def __init__(self, program: ast.Program, output=None):
        self.program = program
        self.functions = {d.name: d for d in program.declarations if isinstance(d, ast.FunctionDecl)}
        self.shapes = {d.name: d for d in program.declarations if isinstance(d, ast.ShapeDecl)}
        self.enums = {d.name: d for d in program.declarations if isinstance(d, ast.EnumDecl)}
        self.output = output or print
        self.global_env = Environment()

    def run(self, entry: str = "main"):
        if entry not in self.functions: raise TavikRuntimeError(f"entry function '{entry}' was not found")
        return self.call_function(entry, [])

    def call_function(self, name: str, args: list[Any], named: dict[str, Any] | None = None):
        decl = self.functions[name]
        named = named or {}
        if named:
            values = dict(named)
        else:
            values = {p.name: a for p, a in zip(decl.params, args)}
        env = Environment(self.global_env)
        for param in decl.params:
            if param.name not in values: raise TavikRuntimeError(f"missing argument '{param.name}'")
            value = values[param.name]
            if param.mode in {"inout", "viewmut"}:
                if not isinstance(value, (Cell, FieldCell)):
                    raise TavikRuntimeError(f"inout argument '{param.name}' must be a mutable reference")
                env.define_cell(param.name, value)
            elif param.mode == "share":
                # Share has explicit aliasing semantics; checker prohibits mutation.
                env.define(param.name, value, mutable=False)
            else:
                env.define(param.name, copy.deepcopy(value), mutable=False)
        for contract in decl.requires:
            if not self.truthy(self.eval_expr(contract, env)):
                raise TavikRuntimeError(f"precondition failed in {name}")
        result = None
        try:
            self.exec_block(decl.body, env)
        except ReturnSignal as signal:
            result = signal.value
        except ErrSignal as signal:
            result = signal.value
        for contract in decl.ensures:
            if not self.truthy(self.eval_expr(contract, env)):
                raise TavikRuntimeError(f"postcondition failed in {name}")
        return result

    def exec_block(self, statements: list[ast.Node], parent: Environment):
        env = Environment(parent)
        for stmt in statements:
            self.exec_stmt(stmt, env)

    def exec_stmt(self, stmt: ast.Node, env: Environment):
        if isinstance(stmt, ast.LetStmt):
            value = self.eval_expr(stmt.value, env)
            env.define(stmt.name, value, mutable=stmt.mutable)
            return
        if isinstance(stmt, ast.AssignStmt):
            cell = self.eval_lvalue(stmt.target, env)
            if not cell.mutable: raise TavikRuntimeError("assignment target is immutable")
            value = self.eval_expr(stmt.value, env)
            if stmt.operator == "=": cell.value = value
            else: cell.value = self.binary(cell.value, stmt.operator[0], value)
            return
        if isinstance(stmt, ast.ReturnStmt):
            raise ReturnSignal(None if stmt.value is None else self.eval_expr(stmt.value, env))
        if isinstance(stmt, ast.WhileStmt):
            iterations = 0
            while self.truthy(self.eval_expr(stmt.condition, env)):
                self.exec_block(stmt.body, env)
                iterations += 1
                if iterations > 10_000_000:
                    raise TavikRuntimeError("loop iteration safety limit exceeded")
            return
        if isinstance(stmt, ast.IfStmt):
            if self.truthy(self.eval_expr(stmt.condition, env)):
                self.exec_block(stmt.then_body, env)
            elif stmt.else_body is not None:
                self.exec_block(stmt.else_body, env)
            return
        if isinstance(stmt, ast.IfLetStmt):
            value = self.eval_expr(stmt.value, env)
            if isinstance(value, Some):
                child = Environment(env); child.define(stmt.name, value.value, mutable=False)
                self.exec_block(stmt.then_body, child)
            elif isinstance(value, PResult):
                if value.ok:
                    child = Environment(env); child.define(stmt.name, value.value, mutable=False)
                    self.exec_block(stmt.then_body, child)
                elif stmt.else_body is not None:
                    self.exec_block(stmt.else_body, env)
            elif value is not None and value is not NONE:
                raise TavikRuntimeError("if let expects Option<T> or Result<T, E>")
            elif stmt.else_body is not None:
                self.exec_block(stmt.else_body, env)
            return
        if isinstance(stmt, ast.MatchStmt):
            value = self.eval_expr(stmt.value, env)
            if not isinstance(value, PEnum):
                raise TavikRuntimeError("match expects an enum value")
            for arm in stmt.arms:
                pattern = arm.pattern
                if pattern.variant is None:
                    self.exec_block(arm.body, env)
                    return
                if pattern.enum_name == value.name and pattern.variant == value.variant:
                    if len(pattern.bindings) != len(value.payload):
                        raise TavikRuntimeError(f"variant '{value.variant}' payload arity mismatch")
                    child = Environment(env)
                    for name, item in zip(pattern.bindings, value.payload):
                        child.define(name, item, mutable=False)
                    self.exec_block(arm.body, child)
                    return
            raise TavikRuntimeError(f"non-exhaustive match at runtime for {value.name}.{value.variant}")
        if isinstance(stmt, ast.ExprStmt):
            self.eval_expr(stmt.expression, env); return
        if isinstance(stmt, ast.ArenaStmt):
            self.exec_block(stmt.body, env); return
        raise TavikRuntimeError(f"unsupported statement {type(stmt).__name__}")

    def eval_expr(self, node: ast.Node, env: Environment):
        if isinstance(node, ast.Literal): return node.value
        if isinstance(node, ast.Name):
            if node.value == "none": return NONE
            return env.get(node.value)
        if isinstance(node, ast.Unary):
            if node.operator == "try":
                value = self.eval_expr(node.value, env)
                if isinstance(value, PResult):
                    if value.ok:
                        return value.value
                    raise ErrSignal(value)
                return value
            value = self.eval_expr(node.value, env)
            if node.operator in {"!", "not"}: return not self.truthy(value)
            if node.operator == "-": return -value if not isinstance(value, Quantity) else Quantity(value.dimension, -value.base_value, value.display_unit)
        if isinstance(node, ast.Binary):
            left = self.eval_expr(node.left, env)
            if node.operator == "and" and not self.truthy(left): return False
            if node.operator == "or" and self.truthy(left): return True
            right = self.eval_expr(node.right, env)
            return self.binary(left, node.operator, right)
        if isinstance(node, ast.Between):
            value = self.eval_expr(node.value, env)
            lower = self.eval_expr(node.lower, env)
            upper = self.eval_expr(node.upper, env)
            return lower <= value <= upper
        if isinstance(node, ast.FieldAccess):
            qname = self.qualified_name(node)
            variant = self.enum_variant(qname)
            if variant is not None:
                enum_decl, variant_decl = variant
                if variant_decl.payload_types:
                    raise TavikRuntimeError(f"variant '{variant_decl.name}' requires payload arguments")
                return PEnum(enum_decl.name, variant_decl.name, [])
            target = self.eval_expr(node.target, env)
            if isinstance(target, PShape): return target.fields[node.name]
            if isinstance(target, dict): return target[node.name]
            raise TavikRuntimeError(f"cannot read field '{node.name}'")
        if isinstance(node, ast.Call):
            qname = self.qualified_name(node.callee)
            if qname in self.shapes:
                return self.make_shape(qname, node, env)
            variant = self.enum_variant(qname)
            if variant is not None:
                enum_decl, variant_decl = variant
                if any(arg.name is not None for arg in node.arguments):
                    raise TavikRuntimeError(f"variant {enum_decl.name}.{variant_decl.name} uses positional payloads")
                payload = [self.eval_expr(arg.value, env) for arg in node.arguments]
                if len(payload) != len(variant_decl.payload_types):
                    raise TavikRuntimeError(f"variant '{variant_decl.name}' payload arity mismatch")
                return PEnum(enum_decl.name, variant_decl.name, payload)
            if qname in self.functions:
                params = self.functions[qname].params
                refs = {}
                positional = []
                named = {}
                for i, arg in enumerate(node.arguments):
                    param = next((p for p in params if p.name == arg.name), None) if arg.name else (params[i] if i < len(params) else None)
                    if param and param.mode in {"inout", "viewmut"}: value = self.eval_lvalue(arg.value, env)
                    else: value = self.eval_expr(arg.value, env)
                    if arg.name: named[arg.name] = value
                    else: positional.append(value)
                return self.call_function(qname, positional, named if named else None)
            if qname == "min": return min(self.eval_expr(a.value, env) for a in node.arguments)
            if qname == "max": return max(self.eval_expr(a.value, env) for a in node.arguments)
            if qname == "abs": return abs(self.eval_expr(node.arguments[0].value, env))
            if qname == "len": return len(self.eval_expr(node.arguments[0].value, env))
            if qname == "print":
                self.output(self.stringify(self.eval_expr(node.arguments[0].value, env))); return None
            if qname == "assert":
                if not self.truthy(self.eval_expr(node.arguments[0].value, env)):
                    raise TavikRuntimeError("assertion failed")
                return None
            if qname == "some": return Some(self.eval_expr(node.arguments[0].value, env))
            if qname == "ok": return PResult(True, self.eval_expr(node.arguments[0].value, env))
            if qname == "err": return PResult(False, self.eval_expr(node.arguments[0].value, env))
            if qname == "none": return NONE
            if qname == "ui.submit": return None
            if qname in {"net.get", "disk.read"}:
                raise TavikRuntimeError(f"host capability '{qname}' is not connected to the Tavik runtime")
            raise TavikRuntimeError(f"unknown function '{qname}'")
        raise TavikRuntimeError(f"unsupported expression {type(node).__name__}")

    def make_shape(self, name: str, call: ast.Call, env: Environment):
        decl = self.shapes[name]
        values = {a.name: self.eval_expr(a.value, env) for a in call.arguments if a.name is not None}
        for field in decl.fields:
            value = values[field.name]
            if field.lower is not None and field.upper is not None:
                lower = self.eval_expr(field.lower, env)
                upper = self.eval_expr(field.upper, env)
                if not (lower <= value <= upper):
                    raise TavikRuntimeError(f"shape invariant failed: {name}.{field.name} must be between {lower} and {upper}")
        return PShape(name, values)

    def eval_lvalue(self, node: ast.Node, env: Environment):
        if isinstance(node, ast.Name):
            cell = env.find_cell(node.value)
            if cell is None: raise TavikRuntimeError(f"unknown name '{node.value}'")
            return cell
        if isinstance(node, ast.FieldAccess):
            target = self.eval_expr(node.target, env)
            if not isinstance(target, PShape): raise TavikRuntimeError("field assignment requires a shape value")
            parent_mutable = True
            if isinstance(node.target, ast.Name):
                c = env.find_cell(node.target.value); parent_mutable = bool(c and c.mutable)
            return FieldCell(target, node.name, parent_mutable)
        raise TavikRuntimeError("expression is not assignable")

    def qualified_name(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name): return node.value
        if isinstance(node, ast.FieldAccess):
            base = self.qualified_name(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def enum_variant(self, qname: str | None):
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

    def binary(self, a: Any, op: str, b: Any):
        if isinstance(a, Quantity) or isinstance(b, Quantity):
            if not isinstance(a, Quantity) or not isinstance(b, Quantity):
                if op == "*" and isinstance(a, Quantity): return Quantity(a.dimension, a.base_value * b, a.display_unit)
                raise TavikRuntimeError("unit mismatch")
            if a.dimension != b.dimension: raise TavikRuntimeError("unit mismatch")
            if op == "+": return Quantity(a.dimension, a.base_value + b.base_value, a.display_unit)
            if op == "-": return Quantity(a.dimension, a.base_value - b.base_value, a.display_unit)
            if op == "/": return a.base_value / b.base_value
            if op == "==": return a.base_value == b.base_value
            if op == "!=": return a.base_value != b.base_value
            if op == "<": return a.base_value < b.base_value
            if op == "<=": return a.base_value <= b.base_value
            if op == ">": return a.base_value > b.base_value
            if op == ">=": return a.base_value >= b.base_value
        ops = {
            "+": lambda: a + b, "-": lambda: a - b, "*": lambda: a * b,
            "/": lambda: a / b, "%": lambda: a % b,
            "==": lambda: a == b, "!=": lambda: a != b,
            "<": lambda: a < b, "<=": lambda: a <= b, ">": lambda: a > b, ">=": lambda: a >= b,
            "and": lambda: self.truthy(a) and self.truthy(b), "or": lambda: self.truthy(a) or self.truthy(b),
        }
        if op not in ops: raise TavikRuntimeError(f"unsupported operator {op}")
        return ops[op]()

    def truthy(self, value): return bool(value)
    def stringify(self, value):
        if value is NONE or value is None: return "none"
        if isinstance(value, bool): return "true" if value else "false"
        if isinstance(value, Some): return f"some({self.stringify(value.value)})"
        if isinstance(value, PResult):
            if value.ok:
                return f"ok({self.stringify(value.value)})"
            return f"err({self.stringify(value.value)})"
        if isinstance(value, PEnum):
            if value.payload:
                args = ", ".join(self.stringify(item) for item in value.payload)
                return f"{value.name}.{value.variant}({args})"
            return f"{value.name}.{value.variant}"
        if isinstance(value, Quantity): return str(value)
        if isinstance(value, PShape): return f"{value.name}({', '.join(f'{k}: {self.stringify(v)}' for k,v in value.fields.items())})"
        return str(value)

class _NoneSentinel: pass
NONE = _NoneSentinel()
