# Tavik architecture overview

## Frontend

`tavik/frontend.py` accepts the documented executable source subset (including
`struct` and `shape` declarations, scalar/string types, structs, control flow,
and `print`/`assert` builtins) and adapts it to the bootstrap parser/semantic
core. Only `std::io` imports are accepted. Line counts are preserved for
diagnostics; columns after transformed function headers may be approximate.

## Semantic core and MIR

`tavik/_core/` contains the MIT-licensed bootstrap lexer, parser, AST, checker,
ownership primitives, interpreter and legacy C lowering. The checker handles
type/effect/contract checks and a subset of move/borrow errors.

`tavik/mir.py` lowers the checked AST to a typed CFG MIR with explicit basic
blocks, instructions, locals and terminators (jump, branch, return,
unreachable). `verify_module` checks block targets, operand definitions and
terminator/return consistency before a backend sees the module.

## Native AOT

The default driver performs:

`Tavik source -> normalized bootstrap AST -> checks -> typed MIR -> LLVM IR -> LLVM verifier -> Clang optimize/link -> executable`.

`tavik/llvm_backend.py` uses `llvmlite.ir` to generate LLVM IR directly from
MIR and `llvmlite.binding` to run LLVM's verifier. Clang is invoked only as the
LLVM optimizer/linker driver; no C source is generated on this path. Current
LLVM lowering supports scalar values, strings, structs by value,
`Option<T>`/`if let`, control flow, contracts/asserts and builtins; borrowed
parameters, fallible functions, `Result` and deadlines are rejected explicitly.

`--backend c` selects the legacy bootstrap path
(`MIR/legacy C lowering -> Clang/LLVM`) for compatibility and differential
testing.

## Optional stack VM

`tavik/vm.py` compiles the supported scalar AST subset to private stack
bytecode. It supports scalar constants, locals, arithmetic/comparisons,
short-circuit booleans, calls, branches, loops, return and print. The bytecode
format is not serialized or stable. The VM does not sandbox source, enforce
runtime borrow invariants, or provide async/concurrency.

## Runtime and platform

`runtime/` provides a standalone C11 helper library (panic, allocator interface,
aligned allocation, UTF-8 string views, hashing, growable buffers). It is not
automatically linked by current generated executables. Multimedia and OS
integrations must be separate packages implementing future platform interfaces.
The language/compiler core has no SDL/GLFW/GPU/audio dependency.
