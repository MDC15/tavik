"""Direct LLVM backend lowered from Tavik typed MIR via llvmlite.

The generated LLVM module is verified by LLVM's verifier before it is handed to
Clang for optimization/linking. Clang is used only as the LLVM driver and system
linker here; no C source is produced on this path.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import llvmlite.ir as ir
from llvmlite import binding as llvm

from .mir import (
    Assert,
    BasicBlock,
    BinaryOp,
    Branch,
    BuiltinCall,
    Call,
    Const,
    EnumConstruct,
    EnumPayload,
    EnumTag,
    FieldLoad,
    InsertField,
    Jump,
    LoadLocal,
    MirFunction,
    MirModule,
    OptionIsSome,
    OptionNone,
    OptionSome,
    OptionUnwrap,
    ResultErr,
    ResultIsOk,
    ResultOk,
    ResultUnwrap,
    ResultUnwrapErr,
    Return,
    ShapeConstruct,
    StoreLocal,
    UnaryOp,
    Unreachable,
    option_inner,
    result_types,
    verify_module,
)


class LLVMBackendError(RuntimeError):
    pass


_LLVM_TYPES = {"Int", "Float", "Bool", "Text", "Unit"}
_SAFE_GLOBAL = re.compile(r'@\"([A-Za-z_.$][A-Za-z0-9_.$-]*)\"')


def _unquote_globals(text: str) -> str:
    """Emit conventional unquoted LLVM global symbols when the name is safe."""
    return _SAFE_GLOBAL.sub(lambda m: "@" + m.group(1), text)


class LLVMEmitter:
    def __init__(self, module: MirModule):
        self.mir = module
        self.ir_module = ir.Module(name=f"tavik_{Path(module.source_file).stem}")
        try:
            self.ir_module.triple = llvm.get_default_triple()
        except Exception:
            pass
        self.i8 = ir.IntType(8)
        self.i32 = ir.IntType(32)
        self.i64 = ir.IntType(64)
        self.i1 = ir.IntType(1)
        self.f64 = ir.DoubleType()
        self.ptr = self.i8.as_pointer()
        self._string_counter = 0
        self._strings: dict[str, ir.GlobalVariable] = {}
        self._fn_map: dict[str, ir.Function] = {}
        self.shapes = module.shapes
        self.enums = module.enums
        self._shape_types: dict[str, ir.Type] = {}
        self._shape_visiting: set[str] = set()
        self._enum_types: dict[str, ir.Type] = {}
        self._enum_visiting: set[str] = set()
        self._declare_runtime()
        self._declare_functions()

    # -- setup
    def _declare_runtime(self) -> None:
        self.printf = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i32, [self.ptr], var_arg=True),
            "printf",
        )
        self.strlen = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i64, [self.ptr]),
            "strlen",
        )
        self.abort = ir.Function(self.ir_module, ir.FunctionType(ir.VoidType(), []), "abort")

    def _llvm_type(self, type_name: str) -> ir.Type:
        inner = option_inner(type_name)
        if inner is not None:
            return ir.LiteralStructType([self.i1, self._llvm_type(inner)])
        result = result_types(type_name)
        if result is not None:
            return ir.LiteralStructType([self.i1, self._llvm_type(result[0]), self._llvm_type(result[1])])
        if type_name in self.shapes:
            return self._shape_type(type_name)
        if type_name in self.enums:
            return self._enum_type(type_name)
        if type_name not in _LLVM_TYPES:
            raise LLVMBackendError(f"LLVM backend does not support type '{type_name}' yet")
        return {
            "Int": self.i64,
            "Float": self.f64,
            "Bool": self.i1,
            "Text": self.ptr,
            # Unit values only exist as placeholders; Unit returns are void.
            "Unit": self.i8,
        }[type_name]

    def _shape_type(self, name: str) -> ir.Type:
        if name in self._shape_types:
            return self._shape_types[name]
        shape = self.shapes.get(name)
        if shape is None:
            raise LLVMBackendError(f"unknown shape '{name}'")
        if name in self._shape_visiting:
            raise LLVMBackendError(f"recursive shape '{name}' is not supported by the LLVM backend yet")
        self._shape_visiting.add(name)
        fields = [self._llvm_type(field.type_name) for field in shape.fields]
        self._shape_visiting.remove(name)
        struct_type = ir.LiteralStructType(fields)
        self._shape_types[name] = struct_type
        return struct_type

    def _enum_type(self, name: str) -> ir.Type:
        if name in self._enum_types:
            return self._enum_types[name]
        enum_decl = self.enums.get(name)
        if enum_decl is None:
            raise LLVMBackendError(f"unknown enum '{name}'")
        if name in self._enum_visiting:
            raise LLVMBackendError(f"recursive enum '{name}' is not supported by the LLVM backend yet")
        self._enum_visiting.add(name)
        fields: list[ir.Type] = [self.i64]
        for variant in enum_decl.variants:
            for payload_type in variant.payload_types:
                fields.append(self._llvm_type(payload_type))
        self._enum_visiting.remove(name)
        struct_type = ir.LiteralStructType(fields)
        self._enum_types[name] = struct_type
        return struct_type

    def _enum_variant_index(self, enum_name: str, variant_name: str) -> int:
        enum_decl = self.enums.get(enum_name)
        if enum_decl is None:
            raise LLVMBackendError(f"unknown enum '{enum_name}'")
        for index, variant in enumerate(enum_decl.variants):
            if variant.name == variant_name:
                return index
        raise LLVMBackendError(f"enum '{enum_name}' has no variant '{variant_name}'")

    def _enum_payload_field_index(self, enum_name: str, variant_name: str, payload_index: int) -> int:
        enum_decl = self.enums.get(enum_name)
        if enum_decl is None:
            raise LLVMBackendError(f"unknown enum '{enum_name}'")
        field_index = 1
        for variant in enum_decl.variants:
            if variant.name == variant_name:
                if not (0 <= payload_index < len(variant.payload_types)):
                    raise LLVMBackendError(
                        f"enum '{enum_name}.{variant_name}' payload index {payload_index} out of range"
                    )
                return field_index + payload_index
            field_index += len(variant.payload_types)
        raise LLVMBackendError(f"enum '{enum_name}' has no variant '{variant_name}'")

    def _field_index(self, shape_name: str, field_name: str) -> int:
        shape = self.shapes.get(shape_name)
        if shape is None:
            raise LLVMBackendError(f"unknown shape '{shape_name}'")
        for index, field in enumerate(shape.fields):
            if field.name == field_name:
                return index
        raise LLVMBackendError(f"shape '{shape_name}' has no field '{field_name}'")

    def _c_symbol(self, name: str) -> str:
        return f"tvk_fn_{name}"

    def _declare_functions(self) -> None:
        for fn in self.mir.functions:
            self._validate_function(fn)
            params = [self._llvm_type(p.type_name) for p in fn.params]
            ret = ir.VoidType() if fn.return_type == "Unit" else self._llvm_type(fn.return_type)
            self._fn_map[fn.name] = ir.Function(
                self.ir_module,
                ir.FunctionType(ret, params),
                self._c_symbol(fn.name),
            )

    def _validate_function(self, fn: MirFunction) -> None:
        if fn.failures:
            raise LLVMBackendError(f"LLVM backend does not yet lower fallible function '{fn.name}'")
        if fn.within_ns is not None:
            raise LLVMBackendError(f"LLVM backend does not yet enforce within-deadlines in function '{fn.name}'")
        unsupported_effects = fn.effects - {"io"}
        if unsupported_effects:
            raise LLVMBackendError(
                f"LLVM backend does not support effects in '{fn.name}': {', '.join(sorted(unsupported_effects))}"
            )
        borrowed = sorted({p.mode for p in fn.params if p.mode != "own"})
        if borrowed:
            raise LLVMBackendError(
                f"LLVM backend does not yet lower borrowed parameter modes in function '{fn.name}': {', '.join(borrowed)}"
            )
        for local in fn.locals.values():
            self._llvm_type(local.type_name)
        if fn.return_type not in _LLVM_TYPES:
            self._llvm_type(fn.return_type)

    def _string_constant(self, text: str) -> ir.Value:
        if text in self._strings:
            return self._strings[text]
        data = text.encode("utf-8") + b"\x00"
        arr = ir.ArrayType(self.i8, len(data))
        name = f".str.{self._string_counter}"
        self._string_counter += 1
        glob = ir.GlobalVariable(self.ir_module, arr, name=name)
        glob.linkage = "private"
        glob.global_constant = True
        glob.initializer = ir.Constant(arr, bytearray(data))
        self._strings[text] = glob
        return glob

    def _string_ptr(self, builder: ir.IRBuilder, text: str) -> ir.Value:
        glob = self._string_constant(text)
        zero = ir.Constant(self.i32, 0)
        return builder.gep(glob, [zero, zero])

    # -- module emit
    def emit(self) -> str:
        if not self._fn_map:
            raise LLVMBackendError("module has no functions")
        for fn in self.mir.functions:
            self._emit_function(fn)
        self._emit_c_main()
        text = _unquote_globals(str(self.ir_module))
        self._verify(text)
        return text

    def _verify(self, text: str) -> None:
        try:
            parsed = llvm.parse_assembly(text)
            parsed.verify()
        except RuntimeError as exc:
            raise LLVMBackendError(f"LLVM verifier rejected generated module: {exc}") from exc

    def _emit_function(self, fn: MirFunction) -> None:
        ir_fn = self._fn_map[fn.name]
        # All locals are stack slots; LLVM's mem2reg/SROA promotes them in optimized builds.
        slots: dict[str, ir.AllocaInstr] = {}
        entry = ir_fn.append_basic_block("alloca_entry")
        builder = ir.IRBuilder(entry)
        for local_name, local in fn.locals.items():
            slot = builder.alloca(self._llvm_type(local.type_name), name=f"slot_{len(slots)}")
            slots[local_name] = slot
        for param, arg in zip(fn.params, ir_fn.args):
            builder.store(arg, slots[param.name])

        blocks: dict[str, ir.Block] = {}
        for block in fn.blocks:
            blocks[block.label] = ir_fn.append_basic_block(self._safe_label(block.label))
        builder.branch(blocks[fn.entry])

        state = _FunctionState(self, ir_fn, fn, slots, blocks)
        for block in fn.blocks:
            builder = ir.IRBuilder(blocks[block.label])
            for inst in block.instructions:
                if state.active_builder is not None:
                    builder = state.active_builder
                    state.active_builder = None
                self._emit_inst(builder, state, inst)
            if state.active_builder is not None:
                builder = state.active_builder
                state.active_builder = None
            self._emit_terminator(builder, state, block)

    @staticmethod
    def _safe_label(label: str) -> str:
        return "".join(ch if (ch.isalnum() or ch in "._-") else "_" for ch in label)

    def _load(self, builder: ir.IRBuilder, state: "_FunctionState", name: str) -> ir.Value:
        return builder.load(state.slots[name])

    def _store(self, builder: ir.IRBuilder, state: "_FunctionState", name: str, value: ir.Value) -> None:
        builder.store(value, state.slots[name])

    def _emit_inst(self, builder: ir.IRBuilder, state: "_FunctionState", inst: Any) -> None:
        fn = state.fn
        if isinstance(inst, Const):
            if inst.type_name == "Text":
                value = self._string_ptr(builder, str(inst.value))
            elif inst.type_name == "Bool":
                value = ir.Constant(self.i1, 1 if inst.value else 0)
            elif inst.type_name == "Int":
                value = ir.Constant(self.i64, int(inst.value))
            elif inst.type_name == "Float":
                value = ir.Constant(self.f64, float(inst.value))
            elif inst.type_name == "Unit":
                value = ir.Constant(self.i8, 0)
            else:
                raise LLVMBackendError(f"LLVM backend cannot lower const of type {inst.type_name}")
            self._store(builder, state, inst.dest, value)
            return
        if isinstance(inst, LoadLocal):
            self._store(builder, state, inst.dest, self._load(builder, state, inst.local))
            return
        if isinstance(inst, StoreLocal):
            self._store(builder, state, inst.local, self._load(builder, state, inst.value))
            return
        if isinstance(inst, UnaryOp):
            operand = self._load(builder, state, inst.operand)
            if inst.operator == "!":
                result = builder.icmp_unsigned("==", operand, ir.Constant(self.i1, 0))
            elif inst.operator == "-":
                result = builder.neg(operand)
            else:
                raise LLVMBackendError(f"unsupported unary operator '{inst.operator}'")
            self._store(builder, state, inst.dest, result)
            return
        if isinstance(inst, BinaryOp):
            self._emit_binary(builder, state, inst)
            return
        if isinstance(inst, Call):
            target = self._fn_map.get(inst.callee)
            if target is None:
                raise LLVMBackendError(f"unknown callee '{inst.callee}'")
            args = [self._load(builder, state, a) for a in inst.args]
            result = builder.call(target, args)
            if inst.dest is not None:
                self._store(builder, state, inst.dest, result)
            return
        if isinstance(inst, BuiltinCall):
            self._emit_builtin(builder, state, inst)
            return
        if isinstance(inst, Assert):
            self._emit_assert(builder, state, inst)
            return
        if isinstance(inst, ShapeConstruct):
            struct_type = self._llvm_type(inst.shape_name)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            for field_name, value_local in inst.fields:
                index = self._field_index(inst.shape_name, field_name)
                value = self._load(builder, state, value_local)
                aggregate = builder.insert_value(aggregate, value, index)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, FieldLoad):
            base_type = state.fn.locals[inst.base].type_name
            index = self._field_index(base_type, inst.field_name)
            aggregate = self._load(builder, state, inst.base)
            value = builder.extract_value(aggregate, index)
            self._store(builder, state, inst.dest, value)
            return
        if isinstance(inst, InsertField):
            base_type = state.fn.locals[inst.base].type_name
            index = self._field_index(base_type, inst.field_name)
            aggregate = self._load(builder, state, inst.base)
            value = self._load(builder, state, inst.value)
            updated = builder.insert_value(aggregate, value, index)
            self._store(builder, state, inst.dest, updated)
            return
        if isinstance(inst, OptionSome):
            struct_type = self._llvm_type(inst.type_name)
            value = self._load(builder, state, inst.value)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            aggregate = builder.insert_value(aggregate, ir.Constant(self.i1, 1), 0)
            aggregate = builder.insert_value(aggregate, value, 1)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, OptionNone):
            struct_type = self._llvm_type(inst.type_name)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            aggregate = builder.insert_value(aggregate, ir.Constant(self.i1, 0), 0)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, OptionIsSome):
            aggregate = self._load(builder, state, inst.value)
            tag = builder.extract_value(aggregate, 0)
            self._store(builder, state, inst.dest, tag)
            return
        if isinstance(inst, OptionUnwrap):
            aggregate = self._load(builder, state, inst.value)
            payload = builder.extract_value(aggregate, 1)
            self._store(builder, state, inst.dest, payload)
            return
        if isinstance(inst, EnumConstruct):
            struct_type = self._enum_type(inst.enum_name)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            tag = ir.Constant(self.i64, self._enum_variant_index(inst.enum_name, inst.variant_name))
            aggregate = builder.insert_value(aggregate, tag, 0)
            for index, arg in enumerate(inst.args):
                field_index = self._enum_payload_field_index(inst.enum_name, inst.variant_name, index)
                value = self._load(builder, state, arg)
                aggregate = builder.insert_value(aggregate, value, field_index)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, EnumTag):
            aggregate = self._load(builder, state, inst.value)
            tag = builder.extract_value(aggregate, 0)
            self._store(builder, state, inst.dest, tag)
            return
        if isinstance(inst, EnumPayload):
            aggregate = self._load(builder, state, inst.value)
            field_index = self._enum_payload_field_index(inst.enum_name, inst.variant_name, inst.index)
            payload = builder.extract_value(aggregate, field_index)
            self._store(builder, state, inst.dest, payload)
            return
        if isinstance(inst, ResultOk):
            struct_type = self._llvm_type(inst.type_name)
            value = self._load(builder, state, inst.value)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            aggregate = builder.insert_value(aggregate, ir.Constant(self.i1, 1), 0)
            aggregate = builder.insert_value(aggregate, value, 1)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, ResultErr):
            struct_type = self._llvm_type(inst.type_name)
            value = self._load(builder, state, inst.value)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            aggregate = builder.insert_value(aggregate, ir.Constant(self.i1, 0), 0)
            aggregate = builder.insert_value(aggregate, value, 2)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, ResultIsOk):
            aggregate = self._load(builder, state, inst.value)
            tag = builder.extract_value(aggregate, 0)
            self._store(builder, state, inst.dest, tag)
            return
        if isinstance(inst, ResultUnwrap):
            aggregate = self._load(builder, state, inst.value)
            payload = builder.extract_value(aggregate, 1)
            self._store(builder, state, inst.dest, payload)
            return
        if isinstance(inst, ResultUnwrapErr):
            aggregate = self._load(builder, state, inst.value)
            payload = builder.extract_value(aggregate, 2)
            self._store(builder, state, inst.dest, payload)
            return
        raise LLVMBackendError(f"unsupported MIR instruction {type(inst).__name__}")

    def _emit_binary(self, builder: ir.IRBuilder, state: "_FunctionState", inst: BinaryOp) -> None:
        left = self._load(builder, state, inst.left)
        right = self._load(builder, state, inst.right)
        left_type = state.fn.locals[inst.left].type_name
        right_type = state.fn.locals[inst.right].type_name
        op = inst.operator
        result_type = inst.type_name

        if op in {"==", "!=", "<", "<=", ">", ">="}:
            if left_type == "Float":
                pred = {"==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}[op]
                result = builder.fcmp_ordered(pred, left, right)
            elif left_type == "Bool":
                if op not in {"==", "!="}:
                    raise LLVMBackendError(f"ordered comparison on Bool is invalid: {op}")
                result = builder.icmp_unsigned("==" if op == "==" else "!=", left, right)
            else:
                pred = {"==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}[op]
                result = builder.icmp_signed(pred, left, right)
            self._store(builder, state, inst.dest, result)
            return

        if op in {"and", "or"}:
            result = builder.and_(left, right) if op == "and" else builder.or_(left, right)
            self._store(builder, state, inst.dest, result)
            return

        if right_type == "Float" or left_type == "Float" or result_type == "Float":
            if left_type != "Float":
                left = builder.sitofp(left, self.f64)
            if right_type != "Float":
                right = builder.sitofp(right, self.f64)
            if op == "+":
                result = builder.fadd(left, right)
            elif op == "-":
                result = builder.fsub(left, right)
            elif op == "*":
                result = builder.fmul(left, right)
            elif op == "/":
                result = builder.fdiv(left, right)
            elif op == "%":
                result = builder.frem(left, right)
            else:
                raise LLVMBackendError(f"unsupported float binary operator '{op}'")
            self._store(builder, state, inst.dest, result)
            return

        if op == "+":
            result = builder.add(left, right)
        elif op == "-":
            result = builder.sub(left, right)
        elif op == "*":
            result = builder.mul(left, right)
        elif op == "/":
            result = builder.sdiv(left, right)
        elif op == "%":
            result = builder.srem(left, right)
        else:
            raise LLVMBackendError(f"unsupported integer binary operator '{op}'")
        self._store(builder, state, inst.dest, result)

    def _emit_builtin(self, builder: ir.IRBuilder, state: "_FunctionState", inst: BuiltinCall) -> None:
        name = inst.name
        args = [self._load(builder, state, a) for a in inst.args]
        if name == "print":
            self._emit_print(builder, inst.arg_types[0], args[0])
            return
        if name in {"min", "max"}:
            a, b = args
            if inst.arg_types[0] == "Float":
                cmp = builder.fcmp_ordered("<" if name == "min" else ">", a, b)
            else:
                cmp = builder.icmp_signed("<" if name == "min" else ">", a, b)
            result = builder.select(cmp, a, b)
        elif name == "abs":
            a = args[0]
            if inst.arg_types[0] == "Float":
                cmp = builder.fcmp_ordered(">=", a, ir.Constant(self.f64, 0.0))
                result = builder.select(cmp, a, builder.fsub(ir.Constant(self.f64, 0.0), a))
            else:
                cmp = builder.icmp_signed(">=", a, ir.Constant(self.i64, 0))
                result = builder.select(cmp, a, builder.sub(ir.Constant(self.i64, 0), a))
        elif name == "len":
            result = builder.call(self.strlen, [args[0]])
        elif name == "assert":
            self._emit_assert(builder, state, Assert(inst.args[0], "assertion failed"))
            return
        else:
            raise LLVMBackendError(f"unsupported builtin '{name}'")
        if inst.dest is not None:
            self._store(builder, state, inst.dest, result)

    def _emit_print(self, builder: ir.IRBuilder, type_name: str, value: ir.Value) -> None:
        if type_name == "Int":
            fmt = self._string_ptr(builder, "%lld\n")
            builder.call(self.printf, [fmt, value])
        elif type_name == "Float":
            fmt = self._string_ptr(builder, "%.9g\n")
            builder.call(self.printf, [fmt, value])
        elif type_name == "Bool":
            fmt = self._string_ptr(builder, "%s\n")
            text = builder.select(
                value,
                self._string_ptr(builder, "true"),
                self._string_ptr(builder, "false"),
            )
            builder.call(self.printf, [fmt, text])
        elif type_name == "Text":
            fmt = self._string_ptr(builder, "%s\n")
            builder.call(self.printf, [fmt, value])
        elif type_name == "Unit":
            fmt = self._string_ptr(builder, "\n")
            builder.call(self.printf, [fmt])
        else:
            raise LLVMBackendError(f"LLVM print does not support type '{type_name}'")

    def _emit_assert(self, builder: ir.IRBuilder, state: "_FunctionState", inst: Assert) -> None:
        cond = self._load(builder, state, inst.condition)
        ok_block = state.ir_fn.append_basic_block("assert.ok")
        fail_block = state.ir_fn.append_basic_block("assert.fail")
        builder.cbranch(cond, ok_block, fail_block)
        fail_builder = ir.IRBuilder(fail_block)
        fmt = self._string_ptr(fail_builder, "Tavik panic: %s\n")
        fail_builder.call(self.printf, [fmt, self._string_ptr(fail_builder, inst.message)])
        fail_builder.call(self.abort, [])
        fail_builder.unreachable()
        # Continue emitting subsequent instructions in the ok block.
        # The caller's builder is replaced via state.active_builder.
        state.active_builder = ir.IRBuilder(ok_block)

    def _emit_terminator(self, builder: ir.IRBuilder, state: "_FunctionState", block: BasicBlock) -> None:
        # If an Assert split the block, redirect to the active continuation block.
        if state.active_builder is not None:
            builder = state.active_builder
            state.active_builder = None
        term = block.terminator
        if isinstance(term, Jump):
            builder.branch(state.blocks[term.target])
        elif isinstance(term, Branch):
            cond = builder.load(state.slots[term.condition])
            builder.cbranch(cond, state.blocks[term.true_label], state.blocks[term.false_label])
        elif isinstance(term, Return):
            if state.fn.return_type == "Unit":
                builder.ret_void()
            else:
                value = builder.load(state.slots[term.value])
                builder.ret(value)
        elif isinstance(term, Unreachable):
            builder.unreachable()
        else:
            raise LLVMBackendError(f"unsupported terminator {type(term).__name__}")

    def _emit_c_main(self) -> None:
        main_fn = next((fn for fn in self.mir.functions if fn.name == "main"), None)
        if main_fn is None:
            return
        if main_fn.params:
            raise LLVMBackendError("native entry function main must have no parameters")
        if main_fn.return_type not in {"Unit", "Int"}:
            raise LLVMBackendError("native entry function main must return Unit or i32")
        c_main = ir.Function(self.ir_module, ir.FunctionType(self.i32, []), "main")
        builder = ir.IRBuilder(c_main.append_basic_block("entry"))
        result = builder.call(self._fn_map["main"], [])
        if main_fn.return_type == "Int":
            builder.ret(builder.trunc(result, self.i32))
        else:
            builder.ret(ir.Constant(self.i32, 0))


class _FunctionState:
    def __init__(self, emitter, ir_fn, fn, slots, blocks):
        self.emitter = emitter
        self.ir_fn = ir_fn
        self.fn = fn
        self.slots = slots
        self.blocks = blocks
        self.active_builder = None


def emit_llvm_ir(module: MirModule) -> str:
    verify_module(module)
    return LLVMEmitter(module).emit()


def compile_llvm(
    module: MirModule,
    output: str | Path,
    *,
    clang: str = "clang",
    optimization: str = "-O2",
    target: str | None = None,
) -> Path:
    compiler = shutil.which(clang)
    if not compiler:
        raise LLVMBackendError(f"Clang not found: {clang}. Install LLVM/Clang and retry.")
    ir_text = emit_llvm_ir(module)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tavik-llvm-") as tmp:
        ll_path = Path(tmp) / "module.ll"
        ll_path.write_text(ir_text, encoding="utf-8")
        cmd = [compiler, optimization, str(ll_path), "-lm", "-o", str(output)]
        if target:
            cmd[1:1] = [f"--target={target}"]
        proc = subprocess.run(cmd, text=True, capture_output=True)
        if proc.returncode:
            raise LLVMBackendError(proc.stderr.strip() or f"Clang exited with status {proc.returncode}")
    return output
