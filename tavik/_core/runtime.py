"""Small deterministic interpreter for Tavik's executable subset."""
from __future__ import annotations
from dataclasses import dataclass
import copy
from typing import Any

from ..stdlib_ops import call_math, call_string, utf8_len
from ..traits import impl_function_name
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
        self.impl_methods: dict[tuple[str, str], str] = {}
        for decl in program.declarations:
            if isinstance(decl, ast.ImplDecl):
                for method in decl.methods:
                    self.impl_methods.setdefault(
                        (decl.for_type, method.name),
                        impl_function_name(decl.trait_name, decl.for_type, method.name),
                    )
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
            for arm in stmt.arms:
                bindings = self.match_pattern(arm.pattern, value)
                if bindings is None:
                    continue
                child = Environment(env)
                for name, item in bindings.items():
                    child.define(name, item, mutable=False)
                if arm.guard is not None and not self.truthy(self.eval_expr(arm.guard, child)):
                    continue
                self.exec_block(arm.body, child)
                return
            raise TavikRuntimeError(f"non-exhaustive match at runtime for {self.stringify(value)}")
        if isinstance(stmt, ast.ExprStmt):
            self.eval_expr(stmt.expression, env); return
        if isinstance(stmt, ast.ArenaStmt):
            self.exec_block(stmt.body, env); return
        raise TavikRuntimeError(f"unsupported statement {type(stmt).__name__}")

    def match_pattern(self, pattern: ast.MatchPattern, value: Any) -> dict[str, Any] | None:
        kind = pattern.kind
        if kind in {"wildcard"} or (kind == "variant" and pattern.variant is None):
            return {}
        if kind == "binding":
            return {pattern.name or "": value}
        if kind == "literal":
            if pattern.literal_type == "None":
                return {} if value is NONE else None
            if pattern.literal_type == "Bool":
                if not isinstance(value, bool):
                    return None
            elif pattern.literal_type == "Int":
                if not isinstance(value, int) or isinstance(value, bool):
                    return None
            elif pattern.literal_type == "Float":
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    return None
            elif pattern.literal_type == "Text":
                if not isinstance(value, str):
                    return None
            return {} if value == pattern.literal else None
        if kind == "tuple":
            if not isinstance(value, tuple) or len(value) != len(pattern.items):
                return None
            result: dict[str, Any] = {}
            for item, subvalue in zip(pattern.items, value):
                bindings = self.match_pattern(item, subvalue)
                if bindings is None:
                    return None
                result.update(bindings)
            return result
        if kind == "variant":
            if not isinstance(value, PEnum) or value.name != pattern.enum_name or value.variant != pattern.variant:
                return None
            items = pattern.items
            if not items and pattern.bindings:
                items = [ast.MatchPattern(pattern.start, pattern.end, None, None, [], kind="binding", name=name)
                         for name in pattern.bindings]
            if len(items) != len(value.payload):
                raise TavikRuntimeError(f"variant '{value.variant}' payload arity mismatch")
            result = {}
            for item, subvalue in zip(items, value.payload):
                bindings = self.match_pattern(item, subvalue)
                if bindings is None:
                    return None
                result.update(bindings)
            return result
        if kind == "constructor":
            if pattern.name == "some":
                if not isinstance(value, Some) or len(pattern.items) != 1:
                    return None
                return self.match_pattern(pattern.items[0], value.value)
            if pattern.name in {"ok", "err"}:
                if not isinstance(value, PResult) or len(pattern.items) != 1:
                    return None
                ok = pattern.name == "ok"
                if value.ok != ok:
                    return None
                return self.match_pattern(pattern.items[0], value.value)
            return None
        return None

    def runtime_type_name(self, value: Any) -> str:
        if isinstance(value, PShape):
            return value.name
        if isinstance(value, PEnum):
            return value.name
        if isinstance(value, bool):
            return "Bool"
        if isinstance(value, int):
            return "Int"
        if isinstance(value, float):
            return "Float"
        if isinstance(value, str):
            return "Text"
        if isinstance(value, Some):
            return "Option"
        if isinstance(value, PResult):
            return "Result"
        if isinstance(value, tuple):
            return "Tuple"
        return "Unknown"

    def _root_name(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name):
            return node.value
        if isinstance(node, ast.FieldAccess):
            return self._root_name(node.target)
        return None

    def try_method_call(self, node: ast.Call, env: Environment):
        if not isinstance(node.callee, ast.FieldAccess):
            return None
        receiver_node = node.callee.target
        root = self._root_name(receiver_node)
        if root is not None and env.find_cell(root) is None:
            return None
        receiver = self.eval_expr(receiver_node, env)
        type_name = self.runtime_type_name(receiver)
        function_name = self.impl_methods.get((type_name, node.callee.name))
        if function_name is None or function_name not in self.functions:
            return None
        decl = self.functions[function_name]
        named: dict[str, Any] = {}
        if decl.params:
            named[decl.params[0].name] = receiver
        for index, arg in enumerate(node.arguments):
            param = (
                next((p for p in decl.params[1:] if p.name == arg.name), None)
                if arg.name
                else (decl.params[index + 1] if index + 1 < len(decl.params) else None)
            )
            if arg.name:
                named[arg.name] = self.eval_expr(arg.value, env)
            else:
                named[param.name if param else f"arg{index}"] = self.eval_expr(arg.value, env)
        return self.call_function(function_name, [], named)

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
        if isinstance(node, ast.TupleExpr):
            return tuple(self.eval_expr(item, env) for item in node.items)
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
            if qname == "len": return utf8_len(self.eval_expr(node.arguments[0].value, env))
            if qname.startswith("string."):
                values = [self.eval_expr(arg.value, env) for arg in node.arguments]
                try:
                    return call_string(qname.split(".", 1)[1], values)
                except (ValueError, IndexError) as exc:
                    raise TavikRuntimeError(str(exc)) from exc
            if qname.startswith("math."):
                values = [self.eval_expr(arg.value, env) for arg in node.arguments]
                try:
                    return call_math(qname.split(".", 1)[1], values)
                except (ValueError, IndexError) as exc:
                    raise TavikRuntimeError(str(exc)) from exc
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
            if isinstance(node.callee, ast.FieldAccess):
                root = self._root_name(node.callee.target)
                if root is None or env.find_cell(root) is not None:
                    type_name = self.runtime_type_name(self.eval_expr(node.callee.target, env))
                    function_name = self.impl_methods.get((type_name, node.callee.name))
                    if function_name is not None and function_name in self.functions:
                        decl = self.functions[function_name]
                        receiver_param = decl.params[0] if decl.params else None
                        if receiver_param is not None and receiver_param.mode in {"inout", "viewmut"}:
                            receiver = self.eval_lvalue(node.callee.target, env)
                        else:
                            receiver = self.eval_expr(node.callee.target, env)
                        named: dict[str, Any] = {}
                        if receiver_param is not None:
                            named[receiver_param.name] = receiver
                        for index, arg in enumerate(node.arguments):
                            param = (
                                next((p for p in decl.params[1:] if p.name == arg.name), None)
                                if arg.name
                                else (decl.params[index + 1] if index + 1 < len(decl.params) else None)
                            )
                            if arg.name:
                                named[arg.name] = self.eval_expr(arg.value, env)
                            else:
                                named[param.name if param else f"arg{index}"] = self.eval_expr(arg.value, env)
                        return self.call_function(function_name, [], named)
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
        if isinstance(value, tuple):
            return "(" + ", ".join(self.stringify(item) for item in value) + ")"
        if isinstance(value, Quantity): return str(value)
        if isinstance(value, PShape): return f"{value.name}({', '.join(f'{k}: {self.stringify(v)}' for k,v in value.fields.items())})"
        return str(value)

class _NoneSentinel: pass
NONE = _NoneSentinel()
