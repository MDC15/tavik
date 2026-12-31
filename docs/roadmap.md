# Tavik roadmap

## 0.1 — compiler foundation (this release)
Runnable scalar frontend, checker subset, interpreter, Clang/LLVM AOT bridge,
project init and runtime C primitives.

## 0.2 — direct compiler IR
Independent lexer/parser, name resolution, typed HIR, CFG/MIR, stable diagnostic
source mapping, direct LLVM IR generation, control-flow borrow analysis.

## 0.3 — language completeness (in progress)
Structs, payload enums/`match`, and `Result`/`Option` with `try`/`if let` are
implemented in the native path. Generics, traits, full dataflow ownership
checks, proper module resolution and deterministic compiler tests/fuzzing
remain.
Task checklist: [`docs/tasks-0.3.md`](tasks-0.3.md).

## 0.4 — runtime and standard library
Allocator integration, strings/collections, IO/filesystem/time/networking,
async/task runtime, error and panic boundaries.

## 0.5 — platform ecosystem
Stable C ABI proposal, window/input/headless adapters, optional SDL2 and GLFW
packages, graphics/audio interfaces with at least one tested implementation.

## 0.6 — tooling and packaging
Bytecode VM as optional engine, LSP, debugger, formatter with trivia preservation,
package resolver/registry, lockfile, docs generator, editor integration.

## 1.0 gates
Language and ABI specs frozen; safe ownership subset independently reviewed;
conformance/regression/fuzz suite; reproducible builds; stable stdlib APIs;
package registry and security policy; Linux/Windows/macOS CI evidence for all
claimed targets; documented compiler bootstrap/reproducibility; release signing.
Until each gate passes, releases remain 0.x alpha/beta.
