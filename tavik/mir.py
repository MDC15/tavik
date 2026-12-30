"""Typed MIR: explicit control-flow graph between the Tavik AST and backends.

The MIR is intentionally small but explicit: functions own a set of typed
locals, each basic block has straight-line instructions and exactly one
terminator, and branches reference block labels. Backends consume MIR rather
than walking the frontend AST directly.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ._core import ast


class MirError(RuntimeError):
    pass


# --- types -----------------------------------------------------------------

SCALAR_TYPES = {"Int", "Float", "Bool", "Unit", "Text", "Duration", "Bytes", "Length", "Frequency", "Percent"}


def is_scalar_type(type_name: str) -> bool:
    return type_name in SCALAR_TYPES


# --- instructions ----------------------------------------------------------

@dataclass
class Const:
    dest: str
    value: Any
    type_name: str


@dataclass
class LoadLocal:
    dest: str
    local: str
    type_name: str


@dataclass
class StoreLocal:
    local: str
    value: str
    type_name: str


@dataclass
class UnaryOp:
    dest: str
    operator: str
    operand: str
    type_name: str


@dataclass
class BinaryOp:
    dest: str
    operator: str
    left: str
    right: str
    type_name: str


@dataclass
class Call:
    dest: str | None
    callee: str
    args: list[str]
    arg_types: list[str]
    return_type: str


@dataclass
class BuiltinCall:
    dest: str | None
    name: str
    args: list[str]
    arg_types: list[str]
    return_type: str


@dataclass
class Assert:
    condition: str
    message: str


@dataclass
class ShapeConstruct:
    dest: str
    shape_name: str
    fields: list[tuple[str, str]]
    type_name: str


@dataclass
class FieldLoad:
    dest: str
    base: str
    field_name: str
    type_name: str


@dataclass
class InsertField:
    dest: str
    base: str
    field_name: str
    value: str
    type_name: str


@dataclass
class OptionSome:
    dest: str
    value: str
    type_name: str


@dataclass
class OptionNone:
    dest: str
    type_name: str


@dataclass
class OptionIsSome:
    dest: str
    value: str
    type_name: str = "Bool"


@dataclass
class OptionUnwrap:
    dest: str
    value: str
    type_name: str = ""


# --- terminators -----------------------------------------------------------

@dataclass
class Jump:
    target: str


@dataclass
class Branch:
    condition: str
    true_label: str
    false_label: str


@dataclass
class Return:
    value: str | None
    type_name: str


@dataclass
class Unreachable:
    pass


# --- containers ------------------------------------------------------------

@dataclass
class Local:
    name: str
    type_name: str
    mutable: bool = False
    is_param: bool = False
    mode: str = "own"


@dataclass
class BasicBlock:
    label: str
    instructions: list[Any] = field(default_factory=list)
    terminator: Any | None = None


@dataclass
class MirFunction:
    name: str
    params: list[Local]
    locals: dict[str, Local]
    return_type: str
    blocks: list[BasicBlock]
    entry: str
    effects: set[str] = field(default_factory=set)
    failures: set[str] = field(default_factory=set)
    within_ns: int | None = None


@dataclass
class MirModule:
    functions: list[MirFunction]
    shapes: dict[str, ast.ShapeDecl] = field(default_factory=dict)
    source_file: str = "<memory>"


# --- verification ----------------------------------------------------------

def option_inner(type_name: str) -> str | None:
    if type_name.startswith("Option<") and type_name.endswith(">"):
        return type_name[7:-1].strip()
    return None


def _result_dest(inst: Any) -> str | None:
    if isinstance(inst, (Const, LoadLocal, UnaryOp, BinaryOp, ShapeConstruct, FieldLoad, InsertField)):
        return inst.dest
    if isinstance(inst, (OptionSome, OptionNone, OptionIsSome, OptionUnwrap)):
        return inst.dest
    if isinstance(inst, (Call, BuiltinCall)):
        return inst.dest
    return None


def verify_module(module: MirModule) -> None:
    names: set[str] = set()
    for fn in module.functions:
        if fn.name in names:
            raise MirError(f"duplicate MIR function '{fn.name}'")
        names.add(fn.name)
    for fn in module.functions:
        _verify_function(fn, names)


def _verify_function(fn: MirFunction, function_names: set[str]) -> None:
    labels = [block.label for block in fn.blocks]
    if len(labels) != len(set(labels)):
        raise MirError(f"MIR function '{fn.name}' has duplicate block labels")
    label_set = set(labels)
    if fn.entry not in label_set:
        raise MirError(f"MIR function '{fn.name}' entry block '{fn.entry}' does not exist")
    defined = set(fn.locals)
    for param in fn.params:
        if param.name not in defined:
            raise MirError(f"MIR function '{fn.name}' parameter '{param.name}' missing from locals")
    for block in fn.blocks:
        for inst in block.instructions:
            for operand in _inst_operands(inst):
                if operand not in defined:
                    raise MirError(f"MIR function '{fn.name}' block '{block.label}' uses undefined value '{operand}'")
            dest = _result_dest(inst)
            if dest is not None and dest not in defined:
                raise MirError(f"MIR function '{fn.name}' defines unknown local '{dest}'")
            if isinstance(inst, Call) and inst.callee not in function_names:
                raise MirError(f"MIR function '{fn.name}' calls unknown function '{inst.callee}'")
            _verify_option_inst(fn, inst)
        term = block.terminator
        if term is None:
            raise MirError(f"MIR function '{fn.name}' block '{block.label}' has no terminator")
        if isinstance(term, Jump):
            if term.target not in label_set:
                raise MirError(f"MIR function '{fn.name}' jumps to unknown block '{term.target}'")
        elif isinstance(term, Branch):
            if term.condition not in defined:
                raise MirError(f"MIR condition '{term.condition}' is undefined")
            if term.true_label not in label_set or term.false_label not in label_set:
                raise MirError(f"MIR function '{fn.name}' branches to unknown block")
        elif isinstance(term, Return):
            if term.value is not None and term.value not in defined:
                raise MirError(f"MIR function '{fn.name}' returns undefined value '{term.value}'")
            if (term.value is None) != (fn.return_type == "Unit"):
                raise MirError(f"MIR function '{fn.name}' return type mismatch")
        elif not isinstance(term, Unreachable):
            raise MirError(f"MIR function '{fn.name}' has invalid terminator {type(term).__name__}")


def _verify_option_inst(fn: MirFunction, inst: Any) -> None:
    if isinstance(inst, OptionSome):
        inner = option_inner(fn.locals[inst.dest].type_name)
        if inner is None:
            raise MirError(f"MIR option some result '{inst.dest}' must be Option<T>")
        if fn.locals[inst.value].type_name != inner:
            raise MirError(f"MIR option some payload type mismatch in function '{fn.name}'")
    elif isinstance(inst, OptionNone):
        if option_inner(fn.locals[inst.dest].type_name) is None:
            raise MirError(f"MIR option none result '{inst.dest}' must be Option<T>")
    elif isinstance(inst, OptionIsSome):
        if option_inner(fn.locals[inst.value].type_name) is None:
            raise MirError(f"MIR option tag operand '{inst.value}' must be Option<T>")
    elif isinstance(inst, OptionUnwrap):
        inner = option_inner(fn.locals[inst.value].type_name)
        if inner is None:
            raise MirError(f"MIR option unwrap operand '{inst.value}' must be Option<T>")
        if fn.locals[inst.dest].type_name != inner:
            raise MirError(f"MIR option unwrap result type mismatch in function '{fn.name}'")


def _inst_operands(inst: Any) -> list[str]:
    if isinstance(inst, StoreLocal):
        return [inst.value]
    if isinstance(inst, OptionSome):
        return [inst.value]
    if isinstance(inst, (OptionIsSome, OptionUnwrap)):
        return [inst.value]
    if isinstance(inst, UnaryOp):
        return [inst.operand]
    if isinstance(inst, BinaryOp):
        return [inst.left, inst.right]
    if isinstance(inst, (Call, BuiltinCall)):
        return list(inst.args)
    if isinstance(inst, Assert):
        return [inst.condition]
    if isinstance(inst, ShapeConstruct):
        return [value for _, value in inst.fields]
    if isinstance(inst, FieldLoad):
        return [inst.base]
    if isinstance(inst, InsertField):
        return [inst.base, inst.value]
    return []


# --- lowering --------------------------------------------------------------

_COPY_TYPES = {
    "Int", "Float", "Bool", "Unit", "Text", "Duration", "Bytes",
    "Length", "Frequency", "Percent",
}


class MirLowerer:
    """Lower a checked bootstrap AST program to typed CFG MIR."""

    def __init__(self, program: ast.Program, file: str = "<memory>"):
        self.program = program
        self.file = file
        self.functions = {
            d.name: d for d in program.declarations if isinstance(d, ast.FunctionDecl)
        }
        self.shapes = {
            d.name: d for d in program.declarations if isinstance(d, ast.ShapeDecl)
        }
        self.module: MirModule | None = None

    # -- module/function setup
    def lower(self) -> MirModule:
        funcs: list[MirFunction] = []
        for decl in self.program.declarations:
            if isinstance(decl, ast.FunctionDecl):
                funcs.append(self._lower_function(decl))
        module = MirModule(funcs, dict(self.shapes), self.file)
        verify_module(module)
        return module

    def _lower_function(self, decl: ast.FunctionDecl) -> MirFunction:
        self.decl = decl
        self.scopes: list[dict[str, str]] = [{}]
        self.locals: dict[str, Local] = {}
        self.params: list[Local] = []
        self.blocks: list[BasicBlock] = []
        self._temp_counter = 0
        self._label_counter = 0
        self._local_counter = 0
        for param in decl.params:
            local_name = self._fresh_name("param_" + param.name)
            local = Local(local_name, self._canonical_type(param.type_name), mutable=param.mode in {"inout", "viewmut"}, is_param=True, mode=param.mode)
            self.locals[local_name] = local
            self.params.append(local)
            self.scopes[0][param.name] = local_name
        entry = self._new_block("entry")
        self.current = entry
        # Contract checks are part of the executable semantics.
        for contract in decl.requires:
            cond = self._expr(contract)
            self.current.instructions.append(Assert(cond, f"precondition failed in {decl.name}"))
        self._stmts(decl.body)
        if self.current.terminator is None:
            if decl.return_type == "Unit":
                for contract in decl.ensures:
                    cond = self._expr(contract)
                    self.current.instructions.append(Assert(cond, f"postcondition failed in {decl.name}"))
                self.current.terminator = Return(None, "Unit")
            else:
                raise MirError(f"function '{decl.name}' can finish without returning {decl.return_type}")
        return MirFunction(
            name=decl.name,
            params=self.params,
            locals=self.locals,
            return_type=self._canonical_type(decl.return_type),
            blocks=self.blocks,
            entry=entry.label,
            effects=set(decl.effects),
            failures=set(decl.failures),
            within_ns=decl.within_ns,
        )

    # -- helpers
    def _canonical_type(self, type_name: str) -> str:
        return type_name

    def _fresh_name(self, base: str) -> str:
        name = f"{base}.{self._local_counter}"
        self._local_counter += 1
        return name

    def _new_local(self, base: str, type_name: str, mutable: bool = False, is_param: bool = False, mode: str = "own") -> str:
        name = self._fresh_name(base)
        self.locals[name] = Local(name, type_name, mutable, is_param, mode)
        return name

    def _temp(self, type_name: str, base: str = "tmp") -> str:
        self._temp_counter += 1
        name = f"_t{self._temp_counter}.{base}"
        self.locals[name] = Local(name, type_name, mutable=False)
        return name

    def _new_block(self, prefix: str) -> BasicBlock:
        label = f"{prefix}.{self._label_counter}"
        self._label_counter += 1
        block = BasicBlock(label)
        self.blocks.append(block)
        return block

    def _switch(self, block: BasicBlock) -> None:
        if block.terminator is not None:
            raise MirError("cannot switch to a terminated block")
        self.current = block

    def _ensure_open_block(self) -> BasicBlock:
        if self.current.terminator is None:
            return self.current
        block = self._new_block("dead")
        self._switch(block)
        return block

    def _terminate(self, terminator: Any) -> None:
        if self.current.terminator is not None:
            # Ignore unreachable statements after an explicit terminator.
            return
        self.current.terminator = terminator

    def _push_scope(self) -> None:
        self.scopes.append({})

    def _pop_scope(self) -> None:
        self.scopes.pop()

    def _lookup(self, name: str) -> str:
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        raise MirError(f"unknown local '{name}'")

    def _function_type(self, name: str) -> str:
        decl = self.functions.get(name)
        if decl is None:
            raise MirError(f"unknown function '{name}'")
        return decl.return_type

    def _qualified_name(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name):
            return node.value
        if isinstance(node, ast.FieldAccess):
            base = self._qualified_name(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    # -- statements
    def _stmts(self, statements: list[ast.Node]) -> None:
        for stmt in statements:
            if self.current.terminator is not None:
                # Remaining statements are unreachable; keep lowering in a dead block
                # so MIR stays structurally valid.
                self._ensure_open_block()
            self._stmt(stmt)

    def _stmt(self, stmt: ast.Node) -> None:
        if isinstance(stmt, ast.LetStmt):
            annotation = self._canonical_type(stmt.annotation) if stmt.annotation else None
            value = self._expr(stmt.value, annotation)
            type_name = self._canonical_type(annotation or self._expr_type(value))
            local = self._new_local(stmt.name, type_name, mutable=stmt.mutable)
            self.current.instructions.append(StoreLocal(local, value, type_name))
            self.scopes[-1][stmt.name] = local
            return
        if isinstance(stmt, ast.AssignStmt):
            root, path = self._place_path(stmt.target)
            target_type = self._place_type(root, path)
            value = self._expr(stmt.value, target_type)
            if stmt.operator != "=":
                op = stmt.operator[0]
                current = self._load_place(root, path)
                result = self._temp(target_type, "assign")
                self.current.instructions.append(BinaryOp(result, op, current, value, target_type))
                value = result
            self._store_place(root, path, value)
            return
        if isinstance(stmt, ast.ReturnStmt):
            return_type = self._canonical_type(self.decl.return_type)
            value = self._expr(stmt.value, return_type) if stmt.value is not None else None
            self._terminate(Return(value, return_type))
            return
        if isinstance(stmt, ast.ExprStmt):
            self._expr_stmt(stmt.expression)
            return
        if isinstance(stmt, ast.IfStmt):
            self._if_stmt(stmt)
            return
        if isinstance(stmt, ast.IfLetStmt):
            self._if_let_stmt(stmt)
            return
        if isinstance(stmt, ast.WhileStmt):
            self._while_stmt(stmt)
            return
        if isinstance(stmt, ast.ArenaStmt):
            self._push_scope()
            self._stmts(stmt.body)
            self._pop_scope()
            return
        raise MirError(f"MIR lowering does not support statement {type(stmt).__name__}")

    def _expr_stmt(self, expr: ast.Node) -> None:
        if isinstance(expr, ast.Call):
            name = self._qualified_name(expr.callee)
            if name == "print":
                if len(expr.arguments) != 1:
                    raise MirError("print expects one argument")
                value = self._expr(expr.arguments[0].value)
                self.current.instructions.append(BuiltinCall(None, "print", [value], [self._expr_type(value)], "Unit"))
                return
        self._expr(expr)

    def _if_stmt(self, stmt: ast.IfStmt) -> None:
        cond = self._expr(stmt.condition)
        then_block = self._new_block("then")
        else_block = self._new_block("else") if stmt.else_body is not None else None
        merge_block = self._new_block("merge")
        self._terminate(Branch(cond, then_block.label, else_block.label if else_block else merge_block.label))
        self._switch(then_block)
        self._push_scope()
        self._stmts(stmt.then_body)
        self._pop_scope()
        then_falls = self.current.terminator is None
        if then_falls:
            self._terminate(Jump(merge_block.label))
        if else_block is not None:
            self._switch(else_block)
            self._push_scope()
            self._stmts(stmt.else_body or [])
            self._pop_scope()
            else_falls = self.current.terminator is None
            if else_falls:
                self._terminate(Jump(merge_block.label))
        else:
            else_falls = True
        if then_falls or else_falls:
            self._switch(merge_block)
        else:
            # Both branches terminated; leave merge unreachable with a terminator
            # so verification can still be satisfied.
            merge_block.terminator = Unreachable()
            self.current = merge_block

    def _if_let_stmt(self, stmt: ast.IfLetStmt) -> None:
        source = self._expr(stmt.value)
        source_type = self._expr_type(source)
        inner = option_inner(source_type)
        if inner is None:
            raise MirError(f"if let requires Option<T>, found {source_type}")
        is_some = self._temp("Bool", "is_some")
        self.current.instructions.append(OptionIsSome(is_some, source, "Bool"))
        then_block = self._new_block("iflet.then")
        else_block = self._new_block("iflet.else") if stmt.else_body is not None else None
        merge_block = self._new_block("iflet.merge")
        self._terminate(Branch(is_some, then_block.label, else_block.label if else_block else merge_block.label))
        self._switch(then_block)
        self._push_scope()
        local = self._new_local(stmt.name, inner, mutable=False)
        self.current.instructions.append(OptionUnwrap(local, source, inner))
        self.scopes[-1][stmt.name] = local
        self._stmts(stmt.then_body)
        self._pop_scope()
        then_falls = self.current.terminator is None
        if then_falls:
            self._terminate(Jump(merge_block.label))
        if else_block is not None:
            self._switch(else_block)
            self._push_scope()
            self._stmts(stmt.else_body or [])
            self._pop_scope()
            else_falls = self.current.terminator is None
            if else_falls:
                self._terminate(Jump(merge_block.label))
        else:
            else_falls = True
        if then_falls or else_falls:
            self._switch(merge_block)
        else:
            merge_block.terminator = Unreachable()
            self.current = merge_block

    def _while_stmt(self, stmt: ast.WhileStmt) -> None:
        cond_block = self._new_block("while.cond")
        body_block = self._new_block("while.body")
        exit_block = self._new_block("while.exit")
        self._terminate(Jump(cond_block.label))
        self._switch(cond_block)
        cond = self._expr(stmt.condition)
        self._terminate(Branch(cond, body_block.label, exit_block.label))
        self._switch(body_block)
        self._push_scope()
        self._stmts(stmt.body)
        self._pop_scope()
        if self.current.terminator is None:
            self._terminate(Jump(cond_block.label))
        self._switch(exit_block)

    # -- places and expressions
    def _place_path(self, node: ast.Node) -> tuple[str, list[str]]:
        if isinstance(node, ast.Name):
            return self._lookup(node.value), []
        if isinstance(node, ast.FieldAccess):
            root, path = self._place_path(node.target)
            return root, path + [node.name]
        raise MirError(f"expression {type(node).__name__} is not assignable in MIR")

    def _place_type(self, root: str, path: list[str]) -> str:
        type_name = self.locals[root].type_name
        for field_name in path:
            shape = self.shapes.get(type_name)
            if shape is None:
                raise MirError(f"cannot access field '{field_name}' on non-shape type '{type_name}'")
            field = next((f for f in shape.fields if f.name == field_name), None)
            if field is None:
                raise MirError(f"shape '{type_name}' has no field '{field_name}'")
            type_name = field.type_name
        return type_name

    def _load_place(self, root: str, path: list[str]) -> str:
        if not path:
            dest = self._temp(self.locals[root].type_name, "load")
            self.current.instructions.append(LoadLocal(dest, root, self.locals[root].type_name))
            return dest
        base = self._load_place(root, path[:-1])
        field_type = self._place_type(root, path)
        dest = self._temp(field_type, "field")
        self.current.instructions.append(FieldLoad(dest, base, path[-1], field_type))
        return dest

    def _store_place(self, root: str, path: list[str], value: str) -> None:
        if not path:
            self.current.instructions.append(StoreLocal(root, value, self.locals[root].type_name))
            return
        # Rebuild aggregates innermost-first and store the updated root value.
        def update(prefix: list[str]) -> str:
            base = self._load_place(root, prefix)
            field = path[len(prefix)]
            child = update(prefix + [field]) if len(prefix) + 1 < len(path) else value
            dest = self._temp(self._place_type(root, prefix), "insert")
            self.current.instructions.append(InsertField(dest, base, field, child, self.locals[dest].type_name))
            return dest
        updated = update([])
        self.current.instructions.append(StoreLocal(root, updated, self.locals[root].type_name))

    def _expr_type(self, value: str) -> str:
        return self.locals[value].type_name

    def _expr(self, node: ast.Node, expected: str | None = None) -> str:
        if isinstance(node, ast.Literal):
            type_name = self._canonical_type(node.type_name)
            if type_name == "None":
                expected = self._canonical_type(expected) if expected else None
                if expected is None or option_inner(expected) is None:
                    raise MirError("cannot infer Option type for 'none'; add an explicit Option<T> annotation")
                dest = self._temp(expected, "none")
                self.current.instructions.append(OptionNone(dest, expected))
                return dest
            dest = self._temp(type_name, "const")
            if type_name == "Text":
                self.current.instructions.append(Const(dest, str(node.value), type_name))
            else:
                self.current.instructions.append(Const(dest, node.value, type_name))
            return dest
        if isinstance(node, ast.Name):
            local = self._lookup(node.value)
            dest = self._temp(self.locals[local].type_name, "load")
            self.current.instructions.append(LoadLocal(dest, local, self.locals[local].type_name))
            return dest
        if isinstance(node, ast.Unary):
            operand = self._expr(node.value)
            op = node.operator
            if op == "not":
                op = "!"
            if op == "try":
                raise MirError("MIR backend does not support error propagation yet")
            result_type = "Bool" if op == "!" else self._expr_type(operand)
            dest = self._temp(result_type, "unary")
            self.current.instructions.append(UnaryOp(dest, op, operand, result_type))
            return dest
        if isinstance(node, ast.Binary):
            # Short-circuit boolean operators must preserve evaluation order and
            # avoid evaluating the right operand unless needed.
            if node.operator in {"and", "or"}:
                return self._short_circuit(node)
            if node.operator in {"==", "!="}:
                if isinstance(node.right, ast.Literal) and node.right.type_name == "None":
                    return self._compare_none(node.left, node.operator, expected)
                if isinstance(node.left, ast.Literal) and node.left.type_name == "None":
                    return self._compare_none(node.right, node.operator, expected)
            left = self._expr(node.left, expected)
            right = self._expr(node.right, expected)
            left_type = self._expr_type(left)
            right_type = self._expr_type(right)
            if option_inner(left_type) is not None or option_inner(right_type) is not None:
                raise MirError(
                    "MIR backend supports Option comparison against none only "
                    f"(found {left_type} {node.operator} {right_type})"
                )
            result_type = self._binary_result_type(node.operator, left_type, right_type)
            dest = self._temp(result_type, "bin")
            self.current.instructions.append(BinaryOp(dest, node.operator, left, right, result_type))
            return dest
        if isinstance(node, ast.Between):
            value = self._expr(node.value)
            lower = self._expr(node.lower)
            upper = self._expr(node.upper)
            t = self._expr_type(value)
            a = self._temp("Bool", "cmp")
            self.current.instructions.append(BinaryOp(a, ">=", value, lower, "Bool"))
            b = self._temp("Bool", "cmp")
            self.current.instructions.append(BinaryOp(b, "<=", value, upper, "Bool"))
            dest = self._temp("Bool", "between")
            self.current.instructions.append(BinaryOp(dest, "and", a, b, "Bool"))
            return dest
        if isinstance(node, ast.FieldAccess):
            name = self._qualified_name(node)
            if name in self.functions:
                raise MirError(f"function reference '{name}' is not a first-class value in MIR")
            try:
                base = self._expr(node.target)
            except MirError as exc:
                raise MirError(f"MIR backend does not support qualified access '{name}' yet") from exc
            base_type = self._expr_type(base)
            shape = self.shapes.get(base_type)
            if shape is None:
                raise MirError(f"MIR backend cannot access field '{node.name}' on type '{base_type}'")
            field = next((f for f in shape.fields if f.name == node.name), None)
            if field is None:
                raise MirError(f"shape '{base_type}' has no field '{node.name}'")
            dest = self._temp(field.type_name, "field")
            self.current.instructions.append(FieldLoad(dest, base, node.name, field.type_name))
            return dest
        if isinstance(node, ast.Call):
            return self._call(node, expected)
        raise MirError(f"MIR lowering does not support expression {type(node).__name__}")

    def _compare_none(self, other: ast.Node, operator: str, expected: str | None) -> str:
        value = self._expr(other, expected)
        value_type = self._expr_type(value)
        if option_inner(value_type) is None:
            raise MirError(f"comparison with none requires Option<T>, found {value_type}")
        tag = self._temp("Bool", "is_some")
        self.current.instructions.append(OptionIsSome(tag, value, "Bool"))
        # `opt == none` is `!is_some(opt)`; `opt != none` is `is_some(opt)`.
        should_invert = operator == "=="
        if not should_invert:
            return tag
        dest = self._temp("Bool", "is_none")
        self.current.instructions.append(UnaryOp(dest, "!", tag, "Bool"))
        return dest

    def _short_circuit(self, node: ast.Binary) -> str:
        left = self._expr(node.left)
        result = self._temp("Bool", "short")
        # Store left into result local, then conditionally evaluate right.
        self.current.instructions.append(StoreLocal(result, left, "Bool"))
        is_and = node.operator == "and"
        right_block = self._new_block("sc.right")
        merge_block = self._new_block("sc.merge")
        if is_and:
            self._terminate(Branch(left, right_block.label, merge_block.label))
        else:
            self._terminate(Branch(left, merge_block.label, right_block.label))
        self._switch(right_block)
        right = self._expr(node.right)
        self.current.instructions.append(StoreLocal(result, right, "Bool"))
        self._terminate(Jump(merge_block.label))
        self._switch(merge_block)
        return result

    def _binary_result_type(self, op: str, left: str, right: str) -> str:
        if op in {"==", "!=", "<", "<=", ">", ">=", "and", "or"}:
            return "Bool"
        if op == "/":
            return "Float"
        if "Float" in {left, right}:
            return "Float"
        return left

    def _call(self, node: ast.Call, expected: str | None = None) -> str:
        name = self._qualified_name(node.callee)
        if name is None:
            raise MirError("MIR backend requires direct named calls")
        if name in self.shapes:
            return self._shape_construct(name, node)
        if name in self.functions:
            decl = self.functions[name]
            ordered = self._ordered_args(decl.params, node.arguments)
            args = [
                self._expr(arg.value, param.type_name)
                for param, arg in zip(decl.params, ordered)
            ]
            arg_types = [self._expr_type(a) for a in args]
            dest = None
            return_type = decl.return_type
            if return_type != "Unit":
                dest = self._temp(return_type, "call")
            self.current.instructions.append(Call(dest, name, args, arg_types, return_type))
            return dest if dest is not None else self._unit_temp()
        if name == "some":
            if len(node.arguments) != 1:
                raise MirError("some expects one argument")
            inner_expected = option_inner(self._canonical_type(expected)) if expected else None
            value = self._expr(node.arguments[0].value, inner_expected)
            inner_type = self._expr_type(value)
            option_type = f"Option<{inner_type}>"
            dest = self._temp(option_type, "some")
            self.current.instructions.append(OptionSome(dest, value, option_type))
            return dest
        # builtins
        arg_values = [self._expr(arg.value) for arg in node.arguments]
        arg_types = [self._expr_type(a) for a in arg_values]
        if name in {"min", "max", "abs", "len", "print", "assert"}:
            return_type = self._builtin_return_type(name, arg_types)
            dest = None if return_type == "Unit" else self._temp(return_type, "builtin")
            self.current.instructions.append(BuiltinCall(dest, name, arg_values, arg_types, return_type))
            return dest if dest is not None else self._unit_temp()
        raise MirError(f"MIR backend does not support call '{name}'")

    def _unit_temp(self) -> str:
        dest = self._temp("Unit", "unit")
        self.current.instructions.append(Const(dest, None, "Unit"))
        return dest

    def _builtin_return_type(self, name: str, arg_types: list[str]) -> str:
        if name in {"min", "max", "abs"}:
            return arg_types[0] if arg_types else "Error"
        if name == "len":
            return "Int"
        if name == "print":
            return "Unit"
        if name == "some":
            return f"Option<{arg_types[0]}>" if arg_types else "Error"
        if name == "assert":
            return "Unit"
        raise MirError(f"unknown builtin '{name}'")

    def _shape_construct(self, name: str, node: ast.Call) -> str:
        shape = self.shapes[name]
        by_name = {arg.name: arg for arg in node.arguments if arg.name is not None}
        field_values: list[tuple[str, str]] = []
        value_by_field: dict[str, str] = {}
        for field in shape.fields:
            arg = by_name.get(field.name)
            if arg is None:
                raise MirError(f"shape constructor '{name}' is missing field '{field.name}'")
            value = self._expr(arg.value, field.type_name)
            field_values.append((field.name, value))
            value_by_field[field.name] = value
        dest = self._temp(name, "shape")
        self.current.instructions.append(ShapeConstruct(dest, name, field_values, name))
        # Enforce declared field invariants at construction.
        for field in shape.fields:
            if field.lower is None or field.upper is None:
                continue
            value = value_by_field[field.name]
            lower = self._expr(field.lower)
            upper = self._expr(field.upper)
            ge = self._temp("Bool", "inv")
            self.current.instructions.append(BinaryOp(ge, ">=", value, lower, "Bool"))
            le = self._temp("Bool", "inv")
            self.current.instructions.append(BinaryOp(le, "<=", value, upper, "Bool"))
            ok = self._temp("Bool", "inv")
            self.current.instructions.append(BinaryOp(ok, "and", ge, le, "Bool"))
            self.current.instructions.append(Assert(ok, f"shape invariant failed: {name}.{field.name}"))
        return dest

    def _ordered_args(self, params: list[ast.Param], arguments: list[ast.Argument]) -> list[ast.Argument]:
        if not any(arg.name is not None for arg in arguments):
            if len(arguments) != len(params):
                raise MirError("call argument count mismatch")
            return list(arguments)
        by_name = {arg.name: arg for arg in arguments if arg.name is not None}
        ordered: list[ast.Argument] = []
        for param in params:
            if param.name not in by_name:
                raise MirError(f"missing named argument '{param.name}'")
            ordered.append(by_name[param.name])
        return ordered


def lower_program(program: ast.Program, file: str = "<memory>") -> MirModule:
    return MirLowerer(program, file).lower()


def format_mir(module: MirModule) -> str:
    """Deterministic human-readable MIR dump for debugging and tests."""
    lines: list[str] = []
    for fn in module.functions:
        params = ", ".join(f"{p.name}: {p.type_name}" for p in fn.params)
        lines.append(f"fn {fn.name}({params}) -> {fn.return_type} !{{{', '.join(sorted(fn.effects))}}} {{")
        for block in fn.blocks:
            lines.append(f"  {block.label}:")
            for inst in block.instructions:
                lines.append("    " + _format_inst(inst))
            lines.append("    " + _format_terminator(block.terminator))
        lines.append("}")
    return "\n".join(lines) + "\n"


def _format_inst(inst: Any) -> str:
    if isinstance(inst, Const):
        return f"{inst.dest}: {inst.type_name} = const {inst.value!r}"
    if isinstance(inst, LoadLocal):
        return f"{inst.dest}: {inst.type_name} = load {inst.local}"
    if isinstance(inst, StoreLocal):
        return f"store {inst.value} -> {inst.local}"
    if isinstance(inst, UnaryOp):
        return f"{inst.dest}: {inst.type_name} = {inst.operator} {inst.operand}"
    if isinstance(inst, BinaryOp):
        return f"{inst.dest}: {inst.type_name} = {inst.left} {inst.operator} {inst.right}"
    if isinstance(inst, Call):
        dest = f"{inst.dest} = " if inst.dest else ""
        return f"{dest}call {inst.callee}({', '.join(inst.args)}) -> {inst.return_type}"
    if isinstance(inst, BuiltinCall):
        dest = f"{inst.dest} = " if inst.dest else ""
        return f"{dest}builtin {inst.name}({', '.join(inst.args)}) -> {inst.return_type}"
    if isinstance(inst, Assert):
        return f"assert {inst.condition} ({inst.message!r})"
    if isinstance(inst, ShapeConstruct):
        fields = ", ".join(f"{n}: {v}" for n, v in inst.fields)
        return f"{inst.dest}: {inst.type_name} = shape {inst.shape_name}({fields})"
    if isinstance(inst, FieldLoad):
        return f"{inst.dest}: {inst.type_name} = field {inst.base}.{inst.field_name}"
    if isinstance(inst, InsertField):
        return f"{inst.dest}: {inst.type_name} = insert {inst.field_name}={inst.value} into {inst.base}"
    if isinstance(inst, OptionSome):
        return f"{inst.dest}: {inst.type_name} = some {inst.value}"
    if isinstance(inst, OptionNone):
        return f"{inst.dest}: {inst.type_name} = none"
    if isinstance(inst, OptionIsSome):
        return f"{inst.dest}: Bool = is_some {inst.value}"
    if isinstance(inst, OptionUnwrap):
        return f"{inst.dest}: {inst.type_name} = unwrap {inst.value}"
    return repr(inst)


def _format_terminator(term: Any) -> str:
    if isinstance(term, Jump):
        return f"jump {term.target}"
    if isinstance(term, Branch):
        return f"branch {term.condition} ? {term.true_label} : {term.false_label}"
    if isinstance(term, Return):
        return f"return {term.value}" if term.value is not None else "return"
    if isinstance(term, Unreachable):
        return "unreachable"
    return repr(term)
