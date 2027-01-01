"""Optional register-free stack bytecode VM for Tavik's scalar subset."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Callable
from ._core import ast
from .stdlib_ops import call_math, call_string, utf8_len

class VMCompileError(Exception): pass
class VMRuntimeError(Exception): pass

@dataclass(frozen=True)
class Instruction:
    op: str
    arg: Any = None

@dataclass
class BytecodeFunction:
    name: str
    params: list[str]
    local_count: int
    code: list[Instruction]

class FunctionCompiler:
    def __init__(self, decl: ast.FunctionDecl):
        self.decl = decl
        self.code: list[Instruction] = []
        self.scopes: list[dict[str, int]] = [{}]
        self.local_count = 0
        for param in decl.params:
            self.scopes[0][param.name] = self.local_count
            self.local_count += 1

    def emit(self, op: str, arg: Any = None) -> int:
        self.code.append(Instruction(op, arg))
        return len(self.code) - 1

    def patch(self, index: int, target: int) -> None:
        old = self.code[index]
        self.code[index] = Instruction(old.op, target)

    def push_scope(self): self.scopes.append({})
    def pop_scope(self): self.scopes.pop()

    def define(self, name: str) -> int:
        if name in self.scopes[-1]:
            raise VMCompileError(f"duplicate local binding '{name}'")
        slot = self.local_count
        self.local_count += 1
        self.scopes[-1][name] = slot
        return slot

    def lookup(self, name: str) -> int:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise VMCompileError(f"unknown local '{name}'")

    def expression(self, node: ast.Node):
        if isinstance(node, ast.Literal):
            self.emit("CONST", node.value)
        elif isinstance(node, ast.Name):
            self.emit("LOAD", self.lookup(node.value))
        elif isinstance(node, ast.Unary):
            self.expression(node.value)
            if node.operator == "-": self.emit("NEG")
            elif node.operator in {"!", "not"}: self.emit("NOT")
            else: raise VMCompileError(f"unary operator '{node.operator}' is not supported by the VM")
        elif isinstance(node, ast.Binary):
            if node.operator == "and":
                self.expression(node.left)
                false_jump = self.emit("JUMP_IF_FALSE", -1)
                self.expression(node.right)
                end_jump = self.emit("JUMP", -1)
                self.patch(false_jump, len(self.code))
                self.emit("CONST", False)
                self.patch(end_jump, len(self.code))
                return
            if node.operator == "or":
                self.expression(node.left)
                evaluate_right = self.emit("JUMP_IF_FALSE", -1)
                self.emit("CONST", True)
                end_jump = self.emit("JUMP", -1)
                self.patch(evaluate_right, len(self.code))
                self.expression(node.right)
                self.patch(end_jump, len(self.code))
                return
            self.expression(node.left)
            self.expression(node.right)
            op_map = {
                "+": "ADD", "-": "SUB", "*": "MUL", "/": "DIV", "%": "MOD",
                "==": "EQ", "!=": "NE", "<": "LT", "<=": "LE", ">": "GT", ">=": "GE",
            }
            if node.operator not in op_map:
                raise VMCompileError(f"binary operator '{node.operator}' is not supported by the VM")
            self.emit(op_map[node.operator])
        elif isinstance(node, ast.Call):
            name = self.qualified_name(node.callee)
            if name is None:
                raise VMCompileError("indirect calls are not supported by the VM")
            if any(arg.name is not None for arg in node.arguments):
                raise VMCompileError("named arguments are not supported by the VM yet")
            for arg in node.arguments:
                self.expression(arg.value)
            self.emit("CALL", (name, len(node.arguments)))
        else:
            raise VMCompileError(f"expression {type(node).__name__} is not supported by the VM")

    @staticmethod
    def qualified_name(node: ast.Node) -> str | None:
        if isinstance(node, ast.Name): return node.value
        if isinstance(node, ast.FieldAccess):
            base = FunctionCompiler.qualified_name(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def statement(self, node: ast.Node):
        if isinstance(node, ast.LetStmt):
            self.expression(node.value)
            self.emit("STORE", self.define(node.name))
        elif isinstance(node, ast.AssignStmt):
            if not isinstance(node.target, ast.Name):
                raise VMCompileError("VM assignment currently supports local variables only")
            slot = self.lookup(node.target.value)
            if node.operator != "=":
                self.emit("LOAD", slot)
            self.expression(node.value)
            if node.operator != "=":
                op = {"+=": "ADD", "-=": "SUB", "*=": "MUL", "/=": "DIV"}.get(node.operator)
                if op is None: raise VMCompileError(f"assignment operator '{node.operator}' is unsupported")
                self.emit(op)
            self.emit("STORE", slot)
        elif isinstance(node, ast.ReturnStmt):
            if node.value is None:
                self.emit("RET_UNIT")
            else:
                self.expression(node.value)
                self.emit("RET")
        elif isinstance(node, ast.ExprStmt):
            expr = node.expression
            if isinstance(expr, ast.Call) and self.qualified_name(expr.callee) in {"print", "io.println", "io.print", "std.io.println", "std.io.print"}:
                if len(expr.arguments) != 1:
                    raise VMCompileError("print expects exactly one argument")
                self.expression(expr.arguments[0].value)
                self.emit("PRINT")
            else:
                self.expression(expr)
                self.emit("POP")
        elif isinstance(node, ast.IfStmt):
            self.expression(node.condition)
            branch = self.emit("JUMP_IF_FALSE", -1)
            self.push_scope()
            for child in node.then_body: self.statement(child)
            self.pop_scope()
            if node.else_body is not None:
                jump_end = self.emit("JUMP", -1)
                self.patch(branch, len(self.code))
                self.push_scope()
                for child in node.else_body: self.statement(child)
                self.pop_scope()
                self.patch(jump_end, len(self.code))
            else:
                self.patch(branch, len(self.code))
        elif isinstance(node, ast.WhileStmt):
            loop_start = len(self.code)
            self.expression(node.condition)
            exit_jump = self.emit("JUMP_IF_FALSE", -1)
            self.push_scope()
            for child in node.body: self.statement(child)
            self.pop_scope()
            self.emit("JUMP", loop_start)
            self.patch(exit_jump, len(self.code))
        elif isinstance(node, ast.ArenaStmt):
            self.push_scope()
            for child in node.body: self.statement(child)
            self.pop_scope()
        else:
            raise VMCompileError(f"statement {type(node).__name__} is not supported by the VM")

    def compile(self) -> BytecodeFunction:
        for stmt in self.decl.body:
            self.statement(stmt)
        if not self.code or self.code[-1].op not in {"RET", "RET_UNIT"}:
            self.emit("RET_UNIT")
        return BytecodeFunction(self.decl.name, [p.name for p in self.decl.params], self.local_count, self.code)

class TavikVM:
    def __init__(self, program: ast.Program, output: Callable[[Any], None] = print, max_depth: int = 1024):
        self.output = output
        self.max_depth = max_depth
        self.depth = 0
        declarations = [d for d in program.declarations if isinstance(d, ast.FunctionDecl)]
        self.functions = {d.name: FunctionCompiler(d).compile() for d in declarations}

    def run(self, entry: str = "main"):
        return self.call(entry, [])

    def call(self, name: str, args: list[Any]):
        if name == "min": return min(args)
        if name == "max": return max(args)
        if name == "len": return utf8_len(args[0])
        if name == "abs": return abs(args[0])
        if name.startswith("string."):
            try:
                return call_string(name.split(".", 1)[1], args)
            except (ValueError, IndexError, TypeError) as exc:
                raise VMRuntimeError(str(exc)) from exc
        if name.startswith("math."):
            try:
                return call_math(name.split(".", 1)[1], args)
            except (ValueError, IndexError, TypeError) as exc:
                raise VMRuntimeError(str(exc)) from exc
        if name == "assert":
            if len(args) != 1: raise VMRuntimeError("assert expects one argument")
            if not args[0]: raise VMRuntimeError("assertion failed")
            return None
        if name in {"print", "io.println", "io.print", "std.io.println", "std.io.print"}:
            if len(args) != 1: raise VMRuntimeError("print expects one argument")
            value = args[0]
            if isinstance(value, bool):
                self.output("true" if value else "false")
            else:
                self.output(value)
            return None
        function = self.functions.get(name)
        if function is None: raise VMRuntimeError(f"unknown function '{name}'")
        if len(args) != len(function.params):
            raise VMRuntimeError(f"{name} expects {len(function.params)} arguments, got {len(args)}")
        self.depth += 1
        if self.depth > self.max_depth:
            self.depth -= 1
            raise VMRuntimeError("maximum VM call depth exceeded")
        locals_: list[Any] = [None] * function.local_count
        for index, value in enumerate(args): locals_[index] = value
        stack: list[Any] = []
        ip = 0
        try:
            while ip < len(function.code):
                inst = function.code[ip]
                ip += 1
                op, arg = inst.op, inst.arg
                if op == "CONST": stack.append(arg)
                elif op == "LOAD": stack.append(locals_[arg])
                elif op == "STORE": locals_[arg] = stack.pop()
                elif op == "POP": stack.pop()
                elif op == "NEG": stack.append(-stack.pop())
                elif op == "NOT": stack.append(not stack.pop())
                elif op == "ADD":
                    b, a = stack.pop(), stack.pop(); stack.append(a + b)
                elif op == "SUB":
                    b, a = stack.pop(), stack.pop(); stack.append(a - b)
                elif op == "MUL":
                    b, a = stack.pop(), stack.pop(); stack.append(a * b)
                elif op == "DIV":
                    b, a = stack.pop(), stack.pop()
                    if b == 0: raise VMRuntimeError("division by zero")
                    stack.append(a / b)
                elif op == "MOD":
                    b, a = stack.pop(), stack.pop()
                    if b == 0: raise VMRuntimeError("modulo by zero")
                    stack.append(a % b)
                elif op == "EQ":
                    b, a = stack.pop(), stack.pop(); stack.append(a == b)
                elif op == "NE":
                    b, a = stack.pop(), stack.pop(); stack.append(a != b)
                elif op == "LT":
                    b, a = stack.pop(), stack.pop(); stack.append(a < b)
                elif op == "LE":
                    b, a = stack.pop(), stack.pop(); stack.append(a <= b)
                elif op == "GT":
                    b, a = stack.pop(), stack.pop(); stack.append(a > b)
                elif op == "GE":
                    b, a = stack.pop(), stack.pop(); stack.append(a >= b)
                elif op == "AND":
                    b, a = stack.pop(), stack.pop(); stack.append(bool(a) and bool(b))
                elif op == "OR":
                    b, a = stack.pop(), stack.pop(); stack.append(bool(a) or bool(b))
                elif op == "JUMP": ip = arg
                elif op == "JUMP_IF_FALSE":
                    if not stack.pop(): ip = arg
                elif op == "CALL":
                    target, count = arg
                    call_args = stack[-count:] if count else []
                    if count: del stack[-count:]
                    stack.append(self.call(target, call_args))
                elif op == "PRINT": self.output(stack.pop())
                elif op == "RET": return stack.pop()
                elif op == "RET_UNIT": return None
                else: raise VMRuntimeError(f"unknown opcode '{op}'")
            return None
        except (IndexError, ZeroDivisionError, TypeError, ValueError, OverflowError) as exc:
            raise VMRuntimeError(f"invalid VM operation in {name}: {exc}") from exc
        finally:
            self.depth -= 1
