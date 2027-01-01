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
    OptionEqual,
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
    TupleConstruct,
    TupleExtract,
    UnaryOp,
    Unreachable,
    option_inner,
    result_types,
    split_type_args,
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
        self._mir_functions: dict[str, MirFunction] = {
            fn.name: fn for fn in module.functions
        }
        self.shapes = module.shapes
        self.enums = module.enums
        self._shape_types: dict[str, ir.Type] = {}
        self._shape_visiting: set[str] = set()
        self._enum_types: dict[str, ir.Type] = {}
        self._enum_visiting: set[str] = set()
        self._print_helpers: dict[str, ir.Function] = {}
        self._eq_helpers: dict[str, ir.Function] = {}
        self._helper_counter = 0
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
        self.strcmp = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i32, [self.ptr, self.ptr]),
            "strcmp",
        )
        self.strncmp = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i32, [self.ptr, self.ptr, self.i64]),
            "strncmp",
        )
        self.strstr = ir.Function(
            self.ir_module,
            ir.FunctionType(self.ptr, [self.ptr, self.ptr]),
            "strstr",
        )
        self.memcmp = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i32, [self.ptr, self.ptr, self.i64]),
            "memcmp",
        )
        self.malloc = ir.Function(
            self.ir_module,
            ir.FunctionType(self.ptr, [self.i64]),
            "malloc",
        )
        self.strcpy = ir.Function(
            self.ir_module,
            ir.FunctionType(self.ptr, [self.ptr, self.ptr]),
            "strcpy",
        )
        self.strcat = ir.Function(
            self.ir_module,
            ir.FunctionType(self.ptr, [self.ptr, self.ptr]),
            "strcat",
        )
        self.abort = ir.Function(self.ir_module, ir.FunctionType(ir.VoidType(), []), "abort")
        self._math_fns: dict[str, ir.Function] = {
            f"math.{name}": ir.Function(
                self.ir_module,
                ir.FunctionType(self.f64, [self.f64]),
                name,
            )
            for name in ("sqrt", "floor", "ceil", "sin", "cos", "log", "exp")
        }
        self._math_fns["math.pow"] = ir.Function(
            self.ir_module,
            ir.FunctionType(self.f64, [self.f64, self.f64]),
            "pow",
        )
        self._ends_with_fn = self._declare_ends_with()

    def _declare_ends_with(self) -> ir.Function:
        fn = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i1, [self.ptr, self.ptr]),
            "tvk_str_ends_with",
        )
        entry = fn.append_basic_block("entry")
        check = fn.append_basic_block("check")
        fail = fn.append_basic_block("fail")
        builder = ir.IRBuilder(entry)
        len_a = builder.call(self.strlen, [fn.args[0]])
        len_b = builder.call(self.strlen, [fn.args[1]])
        fits = builder.icmp_signed(">=", len_a, len_b)
        builder.cbranch(fits, check, fail)
        builder = ir.IRBuilder(check)
        offset = builder.sub(len_a, len_b)
        suffix = builder.gep(fn.args[0], [offset])
        comparison = builder.call(self.memcmp, [suffix, fn.args[1], len_b])
        builder.ret(builder.icmp_signed("==", comparison, ir.Constant(self.i32, 0)))
        builder = ir.IRBuilder(fail)
        builder.ret(ir.Constant(self.i1, 0))
        return fn

    def _llvm_type(self, type_name: str) -> ir.Type:
        inner = option_inner(type_name)
        if inner is not None:
            return ir.LiteralStructType([self.i1, self._llvm_type(inner)])
        result = result_types(type_name)
        if result is not None:
            return ir.LiteralStructType([self.i1, self._llvm_type(result[0]), self._llvm_type(result[1])])
        generic = split_type_args(type_name)
        if generic is not None and generic[0] == "Tuple":
            return ir.LiteralStructType([self._llvm_type(arg) for arg in generic[1]])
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
            params = [
                self._llvm_type(p.type_name)
                if p.mode == "own"
                else self._llvm_type(p.type_name).as_pointer()
                for p in fn.params
            ]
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
        # All owned locals are stack slots; LLVM's mem2reg/SROA promotes them
        # in optimized builds.  Borrowed parameters arrive as pointers and
        # reads/writes through the parameter operate on the caller's place.
        slots: dict[str, ir.AllocaInstr] = {}
        borrow_ptrs: dict[str, ir.Value] = {}
        entry = ir_fn.append_basic_block("alloca_entry")
        builder = ir.IRBuilder(entry)
        for local_name, local in fn.locals.items():
            if local.is_param and local.mode != "own":
                continue
            slot = builder.alloca(self._llvm_type(local.type_name), name=f"slot_{len(slots)}")
            slots[local_name] = slot
        for param, arg in zip(fn.params, ir_fn.args):
            if param.mode != "own":
                borrow_ptrs[param.name] = arg
            else:
                builder.store(arg, slots[param.name])

        blocks: dict[str, ir.Block] = {}
        for block in fn.blocks:
            blocks[block.label] = ir_fn.append_basic_block(self._safe_label(block.label))
        builder.branch(blocks[fn.entry])

        state = _FunctionState(self, ir_fn, fn, slots, blocks, borrow_ptrs)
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
        if name in state.borrow_ptrs:
            return builder.load(state.borrow_ptrs[name])
        return builder.load(state.slots[name])

    def _store(self, builder: ir.IRBuilder, state: "_FunctionState", name: str, value: ir.Value) -> None:
        if name in state.borrow_ptrs:
            builder.store(value, state.borrow_ptrs[name])
            return
        builder.store(value, state.slots[name])

    def _place_pointer(
        self,
        builder: ir.IRBuilder,
        state: "_FunctionState",
        root: str,
        path: list[str],
    ) -> ir.Value:
        """Return the LLVM pointer for a MIR place (root local + field path)."""
        local = state.fn.locals[root]
        if local.is_param and local.mode != "own":
            ptr = state.borrow_ptrs[root]
        else:
            ptr = state.slots[root]
        current_type = local.type_name
        for field_name in path:
            field_index = self._field_index(current_type, field_name)
            shape = self.shapes.get(current_type)
            if shape is None:
                raise LLVMBackendError(
                    f"cannot take field pointer '{field_name}' on non-shape type '{current_type}'"
                )
            field = shape.fields[field_index]
            ptr = builder.gep(
                ptr,
                [ir.Constant(self.i32, 0), ir.Constant(self.i32, field_index)],
            )
            current_type = field.type_name
        return ptr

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
                if inst.type_name == "Float":
                    result = builder.fneg(operand)
                else:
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
            callee_fn = self._mir_functions[inst.callee]
            places = inst.arg_places or [None] * len(inst.args)
            if len(places) != len(inst.args):
                raise LLVMBackendError(
                    f"call to '{inst.callee}' has mismatched borrow place metadata"
                )
            args: list[ir.Value] = []
            for index, (arg, param) in enumerate(zip(inst.args, callee_fn.params)):
                if param.mode == "own":
                    args.append(self._load(builder, state, arg))
                    continue
                place = places[index]
                if place is None:
                    raise LLVMBackendError(
                        f"call to '{inst.callee}' is missing borrowed place for parameter '{param.name}'"
                    )
                root, path = place
                args.append(self._place_pointer(builder, state, root, path))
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
        if isinstance(inst, TupleConstruct):
            struct_type = self._llvm_type(inst.type_name)
            aggregate = ir.Constant(struct_type, ir.Undefined)
            for index, item in enumerate(inst.items):
                aggregate = builder.insert_value(aggregate, self._load(builder, state, item), index)
            self._store(builder, state, inst.dest, aggregate)
            return
        if isinstance(inst, TupleExtract):
            aggregate = self._load(builder, state, inst.value)
            value = builder.extract_value(aggregate, inst.index)
            self._store(builder, state, inst.dest, value)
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
        if isinstance(inst, OptionEqual):
            left = self._load(builder, state, inst.left)
            right = self._load(builder, state, inst.right)
            helper = self._get_option_eq_helper(inst.type_name)
            result = builder.call(helper, [left, right])
            if inst.operator == "!=":
                result = builder.icmp_unsigned("==", result, ir.Constant(self.i1, 0))
            self._store(builder, state, inst.dest, result)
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
                if op == "!=":
                    # IEEE `!=` is true for NaN operands (unordered).
                    result = builder.fcmp_unordered(pred, left, right)
                else:
                    result = builder.fcmp_ordered(pred, left, right)
            elif left_type == "Bool":
                if op not in {"==", "!="}:
                    raise LLVMBackendError(f"ordered comparison on Bool is invalid: {op}")
                result = builder.icmp_unsigned("==" if op == "==" else "!=", left, right)
            elif left_type == "Text":
                pred = {"==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}[op]
                comparison = builder.call(self.strcmp, [left, right])
                result = builder.icmp_signed(pred, comparison, ir.Constant(self.i32, 0))
            else:
                pred = {"==": "==", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}[op]
                result = builder.icmp_signed(pred, left, right)
            self._store(builder, state, inst.dest, result)
            return

        if op in {"and", "or"}:
            result = builder.and_(left, right) if op == "and" else builder.or_(left, right)
            self._store(builder, state, inst.dest, result)
            return

        if left_type == "Text" and op == "+":
            result = self._emit_string_concat(builder, left, right)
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
        elif name in {"len", "string.len"}:
            result = builder.call(self.strlen, [args[0]])
        elif name == "string.contains":
            found = builder.call(self.strstr, [args[0], args[1]])
            result = builder.icmp_signed("!=", found, ir.Constant(self.ptr, None))
        elif name == "string.starts_with":
            length = builder.call(self.strlen, [args[1]])
            comparison = builder.call(self.strncmp, [args[0], args[1], length])
            result = builder.icmp_signed("==", comparison, ir.Constant(self.i32, 0))
        elif name == "string.ends_with":
            result = builder.call(self._ends_with_fn, [args[0], args[1]])
        elif name == "string.concat":
            result = self._emit_string_concat(builder, args[0], args[1])
        elif name in self._math_fns:
            result = builder.call(self._math_fns[name], args)
            if name in {"math.floor", "math.ceil"}:
                result = builder.fptosi(result, self.i64)
        elif name == "assert":
            self._emit_assert(builder, state, Assert(inst.args[0], "assertion failed"))
            return
        else:
            raise LLVMBackendError(f"unsupported builtin '{name}'")
        if inst.dest is not None:
            self._store(builder, state, inst.dest, result)

    def _emit_string_concat(self, builder: ir.IRBuilder, left: ir.Value, right: ir.Value) -> ir.Value:
        len_left = builder.call(self.strlen, [left])
        len_right = builder.call(self.strlen, [right])
        total = builder.add(builder.add(len_left, len_right), ir.Constant(self.i64, 1))
        buffer = builder.call(self.malloc, [total])
        builder.call(self.strcpy, [buffer, left])
        builder.call(self.strcat, [buffer, right])
        return buffer

    def _emit_print(self, builder: ir.IRBuilder, type_name: str, value: ir.Value) -> None:
        if type_name == "Unit":
            fmt = self._string_ptr(builder, "\n")
            builder.call(self.printf, [fmt])
            return
        self._emit_print_value(builder, type_name, value)
        fmt = self._string_ptr(builder, "\n")
        builder.call(self.printf, [fmt])

    def _emit_print_value(self, builder: ir.IRBuilder, type_name: str, value: ir.Value) -> None:
        if type_name == "Int":
            self._emit_format_call(builder, "%lld", value)
        elif type_name == "Float":
            self._emit_format_call(builder, "%.9g", value)
        elif type_name == "Bool":
            text = builder.select(
                value,
                self._string_ptr(builder, "true"),
                self._string_ptr(builder, "false"),
            )
            builder.call(self.printf, [self._string_ptr(builder, "%s"), text])
        elif type_name == "Text":
            builder.call(self.printf, [self._string_ptr(builder, "%s"), value])
        elif option_inner(type_name) is not None:
            helper = self._get_option_print_helper(type_name)
            builder.call(helper, [value])
        else:
            raise LLVMBackendError(f"LLVM print does not support type '{type_name}'")

    def _emit_format_call(self, builder: ir.IRBuilder, fmt: str, value: ir.Value) -> None:
        builder.call(self.printf, [self._string_ptr(builder, fmt), value])

    def _new_helper_name(self, prefix: str) -> str:
        self._helper_counter += 1
        return f"tvk_{prefix}_{self._helper_counter}"

    def _get_option_print_helper(self, type_name: str) -> ir.Function:
        existing = self._print_helpers.get(type_name)
        if existing is not None:
            return existing
        inner = option_inner(type_name)
        if inner is None:
            raise LLVMBackendError(f"print helper requires Option type, got '{type_name}'")
        fn = ir.Function(
            self.ir_module,
            ir.FunctionType(ir.VoidType(), [self._llvm_type(type_name)]),
            self._new_helper_name("print_option"),
        )
        self._print_helpers[type_name] = fn
        entry = fn.append_basic_block("entry")
        some_block = fn.append_basic_block("some")
        none_block = fn.append_basic_block("none")
        builder = ir.IRBuilder(entry)
        tag = builder.extract_value(fn.args[0], 0)
        builder.cbranch(tag, some_block, none_block)
        none_builder = ir.IRBuilder(none_block)
        none_builder.call(self.printf, [self._string_ptr(none_builder, "%s"), self._string_ptr(none_builder, "none")])
        none_builder.ret_void()
        some_builder = ir.IRBuilder(some_block)
        some_builder.call(self.printf, [self._string_ptr(some_builder, "%s"), self._string_ptr(some_builder, "some(")])
        payload = some_builder.extract_value(fn.args[0], 1)
        self._emit_print_value(some_builder, inner, payload)
        some_builder.call(self.printf, [self._string_ptr(some_builder, "%s"), self._string_ptr(some_builder, ")")])
        some_builder.ret_void()
        return fn

    def _value_eq(self, builder: ir.IRBuilder, type_name: str, a: ir.Value, b: ir.Value) -> ir.Value:
        inner = option_inner(type_name)
        if inner is not None:
            return builder.call(self._get_option_eq_helper(type_name), [a, b])
        generic = split_type_args(type_name)
        if generic is not None and generic[0] == "Tuple":
            result = ir.Constant(self.i1, 1)
            for index, arg_type in enumerate(generic[1]):
                left = builder.extract_value(a, index)
                right = builder.extract_value(b, index)
                result = builder.and_(result, self._value_eq(builder, arg_type, left, right))
            return result
        if type_name == "Int" or type_name == "Bool":
            return builder.icmp_unsigned("==", a, b)
        if type_name == "Float":
            return builder.fcmp_ordered("==", a, b)
        if type_name == "Text":
            comparison = builder.call(self.strcmp, [a, b])
            return builder.icmp_signed("==", comparison, ir.Constant(self.i32, 0))
        if type_name in self.shapes:
            shape = self.shapes[type_name]
            result = ir.Constant(self.i1, 1)
            for index, field_decl in enumerate(shape.fields):
                left_field = builder.extract_value(a, index)
                right_field = builder.extract_value(b, index)
                field_eq = self._value_eq(builder, field_decl.type_name, left_field, right_field)
                result = builder.and_(result, field_eq)
            return result
        raise LLVMBackendError(f"LLVM equality does not support payload type '{type_name}'")

    def _get_option_eq_helper(self, type_name: str) -> ir.Function:
        existing = self._eq_helpers.get(type_name)
        if existing is not None:
            return existing
        inner = option_inner(type_name)
        if inner is None:
            raise LLVMBackendError(f"equality helper requires Option type, got '{type_name}'")
        option_type = self._llvm_type(type_name)
        fn = ir.Function(
            self.ir_module,
            ir.FunctionType(self.i1, [option_type, option_type]),
            self._new_helper_name("eq_option"),
        )
        self._eq_helpers[type_name] = fn
        entry = fn.append_basic_block("entry")
        same_tags = fn.append_basic_block("same_tags")
        differ = fn.append_basic_block("differ")
        both_some = fn.append_basic_block("both_some")
        both_none = fn.append_basic_block("both_none")
        builder = ir.IRBuilder(entry)
        left_tag = builder.extract_value(fn.args[0], 0)
        right_tag = builder.extract_value(fn.args[1], 0)
        tags_equal = builder.icmp_unsigned("==", left_tag, right_tag)
        builder.cbranch(tags_equal, same_tags, differ)
        builder = ir.IRBuilder(differ)
        builder.ret(ir.Constant(self.i1, 0))
        builder = ir.IRBuilder(same_tags)
        builder.cbranch(left_tag, both_some, both_none)
        builder = ir.IRBuilder(both_none)
        builder.ret(ir.Constant(self.i1, 1))
        builder = ir.IRBuilder(both_some)
        left_payload = builder.extract_value(fn.args[0], 1)
        right_payload = builder.extract_value(fn.args[1], 1)
        equal = self._value_eq(builder, inner, left_payload, right_payload)
        builder.ret(equal)
        return fn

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
            cond = self._load(builder, state, term.condition)
            builder.cbranch(cond, state.blocks[term.true_label], state.blocks[term.false_label])
        elif isinstance(term, Return):
            if state.fn.return_type == "Unit":
                builder.ret_void()
            else:
                value = self._load(builder, state, term.value)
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
    def __init__(self, emitter, ir_fn, fn, slots, blocks, borrow_ptrs=None):
        self.emitter = emitter
        self.ir_fn = ir_fn
        self.fn = fn
        self.slots = slots
        self.blocks = blocks
        self.borrow_ptrs = borrow_ptrs or {}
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
