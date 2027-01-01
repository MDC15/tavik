# Tavik architecture overview

## Frontend

`tavik/frontend.py` accepts the documented executable source subset (including
`struct`/`shape`, `enum`, generic type parameters, `trait`/`impl`, extended
pattern matching, `Option<T>`/`Result<T, E>`, borrowed parameter modes,
scalar/string types, control flow, `match`, local module imports and
scalar/stdlib builtins) and adapts it to the bootstrap parser/semantic core.
Standard-library imports (`std::io`, `std::string`, `std::math`) are recognized
and stripped/normalized to builtin names; other `std::*` imports are rejected.
Local relative imports are resolved by `tavik/modules.py` from files next to
the importing source file, flattened with mangled declaration names, checked
for `pub` visibility and remapped back to original files/lines for diagnostics.
Line counts are preserved for diagnostics and code-only normalization leaves
string literals/comments intact; columns after transformed function headers may
be approximate.

## Semantic core, traits, generics and MIR

`tavik/_core/` contains the MIT-licensed bootstrap lexer, parser, AST, checker,
ownership primitives, interpreter and legacy C lowering. The checker handles
type/effect/contract checks, generic inference/substitution and trait
conformance/bounds. `tavik/_core/borrow_check.py` runs the CFG ownership/borrow
analysis over each function, including loop/branch dataflow, field-sensitive
places, call-argument parameter-mode boundaries and return-escape rules.

`tavik/traits.py` desugars `impl` methods into mangled top-level functions.
`tavik/monomorphize.py` clones generic functions/structs/enums for each
concrete instantiation and resolves static trait dispatch before MIR lowering.

`tavik/mir.py` lowers the checked AST to a typed CFG MIR with explicit basic
blocks, instructions, locals and terminators (jump, branch, return,
unreachable). MIR carries Option/Result/enum/tuple/pattern instructions and
borrow-place metadata for borrowed call arguments. `verify_module` checks block
targets, operand definitions, place metadata and terminator/return consistency
before a backend sees the module.

## Native AOT

The default driver performs:

`Tavik source -> normalized bootstrap AST -> modules/traits/checks -> monomorphize -> typed MIR -> LLVM IR -> LLVM verifier -> Clang optimize/link -> executable`.

`tavik/llvm_backend.py` uses `llvmlite.ir` to generate LLVM IR directly from
MIR and `llvmlite.binding` to run LLVM's verifier. Clang is invoked only as the
LLVM optimizer/linker driver; no C source is generated on this path. Current
LLVM lowering supports scalar values, strings, structs by value, monomorphized
generic functions/structs/enums, static trait dispatch, `Option<T>`/`if let`
including Option printing/equality, `Result<T, E>`/`ok`/`err`/`try` with
`if let`, enums/exhaustive extended `match`, control flow, contracts/asserts,
call-scoped borrowed parameters (passed as pointers to caller places), and
scalar/string/math builtins (including `Text` concatenation/comparison via libc
string helpers and scalar `libm` calls). Declared `fails` functions, deadlines,
async, recursive enum layouts, enum/Result printing/equality, generic impls and
trait objects are rejected explicitly. The legacy C path additionally rejects
enum declarations, `Result` types, generic declarations, borrowed parameter
modes and the new stdlib string/math builtins; it supports Option lowerings for
supported scalar/Text/nested payloads.

## Packages, project builds and LSP

`tavik/project.py` validates `tavik.toml`, resolves transitive local `path`
dependencies with semver constraints, detects cycles/name conflicts, and
writes deterministic `tavik.lock`. Project builds cache the package entry
binary fingerprint in `.tavik/build-state.json` and support debug/release
profiles and `--force`. Registry downloads, package publishing and workspace
builds are not implemented.

`tavik/lsp.py` is a dependency-free JSON-RPC 2.0 stdio language server with
full-document sync, diagnostics, hover, completion, document symbols and
same-document definition. It complements the CLI and does not replace the
debugger/doc generator, which are not implemented.

`--backend c` selects the legacy bootstrap path
(`MIR/legacy C lowering -> Clang/LLVM`) for compatibility and differential
testing.

## Optional stack VM

`tavik/vm.py` compiles the supported scalar AST subset to private stack
bytecode. It supports scalar constants, locals, arithmetic/comparisons,
short-circuit booleans, calls, branches, loops, return, print and scalar
string/math builtins. The bytecode format is not serialized or stable. The VM
does not support modules, traits, generics, structs/enums or borrowed
parameters, does not sandbox source, and does not provide async/concurrency.

## Runtime and platform

`runtime/` provides a standalone C11 helper library (panic, allocator interface,
aligned allocation, UTF-8 string views, hashing, growable buffers). It is not
automatically linked by current generated executables. Multimedia and OS
integrations must be separate packages implementing future platform interfaces.
The language/compiler core has no SDL/GLFW/GPU/audio dependency.
