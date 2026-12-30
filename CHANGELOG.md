# Changelog

## 0.2.0-alpha — 2026-12-30

- Added typed CFG MIR (`tavik/mir.py`) with explicit basic blocks, locals,
  instructions, terminators and verifier; added `tavik emit mir`.
- Added direct MIR -> LLVM IR backend (`tavik/llvm_backend.py`, `llvmlite`)
  with LLVM verifier and Clang optimize/link. `build`/`emit-llvm` use it by
  default; `--backend c` keeps the legacy C bootstrap path.
- Added native scalar/string/struct lowering: value-semantics structs
  (`struct`/`shape`), field reads/writes, named constructors, field invariants,
  `assert`, `min`/`max`/`abs`/`len`, short-circuit booleans, contracts, and
  Tavik Float division semantics (`1 / 2 == 0.5`).
- Added CFG-based ownership/borrow checker (`tavik/_core/borrow_check.py`) with
  move/borrow/escape/partial-move/loop/branch analysis integrated into frontend
  diagnostics.
- Expanded CLI: `check` without file (project entry), `--format json`,
  `emit llvm|mir`, `test` (`fn test_*()` with `--format json`), `lint`,
  `explain CODE`, `clean`, `new` alias, `doctor` llvmlite report.
- Expanded standalone C runtime with allocator interface, UTF-8 validation,
  hashing, string-view/buffer append helpers and tests; documented API.
- Added `llvmlite` dependency pinned in `uv.lock`.
- Added MIR/LLVM, differential, shape, CLI, borrow-checker and runtime tests;
  updated architecture/status/spec/CLI documentation.

## 0.1.0-alpha — 2026-12-30

- Established Tavik as a separate `.tvk` language/toolchain project.
- Added the Tavik surface-syntax adapter, static checker entry points and CLI.
- Added native AOT compilation through Clang/LLVM using a documented C bootstrap bridge.
- Added LLVM IR emission and an optional scalar stack bytecode VM.
- Added project initialization, TOML manifest validation and local manifest inspection.
- Added C runtime primitives for allocation, panic, byte string views and buffers.
- Added Apache-2.0 licensing for new Tavik work and retained MIT notices for the vendored bootstrap core and tests.
- Added examples, API/specification docs, CI and 57 regression/integration tests.

This alpha does not claim a stable language ABI, complete borrow checker, complete
standard library, production LSP, package registry, or cross-platform runtime.
