# Tavik 0.2.0 implementation status

This document is authoritative for what the current implementation actually
does. Features not listed as working are not claimed as implemented.

## Working and tested in this release

- Python package/CLI installed through `uv` with pinned `llvmlite` and a
  committed lockfile.
- `.tvk` source files; `struct` and bootstrap `shape` declarations, scalar and
  string values, struct by-value parameters/returns, field read/write and field
  invariants (`between lower and upper`).
- `Option<T>` values (`some(value)`, contextual `none`, `if let` bindings, and
  `== none`/`!= none` comparisons) in the checker, reference interpreter, MIR
  and native LLVM backend. Unannotated `none`, Option-to-Option equality,
  printing `Option` values, and the legacy `--backend c` path reject `Option`
  with explicit diagnostics.
- `Result<T, E>` values (`ok(value)`, `err(error)`, `try` propagation in
  functions returning `Result<T, E>`, and `if let` on the `ok` payload) in the
  checker, reference interpreter, MIR and native LLVM backend. Result
  constructors require a contextual `Result<T, E>` type in the native/MIR
  path, and mismatch or uninferred error types fail with diagnostics.
- `enum` declarations with payload variants, `Enum.Variant`/`Enum.Variant(...)`
  construction, and exhaustive `match` statements over variants (including `_`
  wildcard, payload binding patterns, duplicate/unreachable/non-exhaustive
  diagnostics) in the checker, reference interpreter, MIR and native LLVM
  backend. Printing/equality for enum values, recursive enum layouts in native
  output, and the legacy `--backend c` path reject enums with explicit
  diagnostics.
- Function declarations with explicit scalar/struct parameter and return types
  and effect sets; named or positional arguments.
- `let`/`let mut`/`var`, assignment and compound assignment, arithmetic and
  comparison operators (`1 / 2` follows Tavik's Float division semantics),
  short-circuit `and`/`or` (`&&`/`||`), `if`/`else`, `while`, `return`.
- Builtins: `print`/`io::println` scalar printing, `assert`, `min`, `max`,
  `abs`, `len` on strings.
- Contract checks (`requires`/`ensures`) and shape invariants enforced at
  runtime in native output; `assert` aborts with a panic message.
- Typed CFG MIR with explicit basic blocks/terminators, verified before
  emission (`tavik emit mir`).
- Direct LLVM backend (`llvmlite`) with LLVM verifier and Clang optimization/
  linking (`tavik build`, `tavik emit llvm`). Legacy C lowering remains
  selectable with `--backend c` for compatibility/differential checks.
- Reference tree-walk interpreter and optional scalar stack VM
  (`tavik run --engine vm`), plus `tavik test` for `fn test_*()` functions.
- CLI diagnostics in human or JSON form (`check --format json`/`--json`),
  `explain CODE`, conservative `fmt`, source-hygiene `lint`, `clean`, `doctor`,
  `init`/`new`, `pkg tree`, and project builds from `tavik.toml`.
- Project manifest validation for local manifests (no remote package
  resolution).
- Standalone C runtime primitives library with allocator interface, aligned
  allocation, panic, UTF-8 byte-string views, hashing, and growable byte
  buffers (`make runtime`, `make test-runtime`).
- Ownership/borrow analysis over a CFG subset (see `docs/spec/ownership.md`);
  unsupported ownership constructs are rejected rather than accepted silently.

## Not implemented; do not rely on these yet

- Borrowed parameters (`&T`, `&mut T`, `view`, `viewmut`, `inout`) in the
  native LLVM/C backends; full lifetime inference, polonius-style loan analysis,
  closures capturing references, and async cancellation safety.
- `within` deadlines, declared `fails`/host-capability fallible calls in the
  native LLVM path, generators/async, user-defined generics, traits, pattern
  matching beyond variant/wildcard matches and `if let` (literals, tuples,
  nested constructors, guards), modules beyond `std::io` import stripping, or
  a complete host `Result` error model.
- JIT, async executor, task scheduler or concurrency runtime. The optional VM
  is a scalar bytecode interpreter, not a security sandbox.
- Complete `std::io`, filesystem, networking, crypto, GUI, audio or graphics
  APIs. Imports other than `std::io` are rejected by the frontend.
- Package registry, dependency resolver/downloader or offline package cache;
  `pkg tree` only prints manifest-declared dependencies.
- Production LSP, debugger, doc generator, incremental compilation,
  debug-info emission, and validated Windows/macOS targets. `--target` is an
  unverified pass-through to installed Clang/linker toolchains.

## Important semantic boundaries

- Imports are syntax-accepted for `std::io` only; they are not module-resolved
  or linked. `io::println`/`println` are normalized to the scalar print
  intrinsic; this is not a complete standard I/O library.
- Integer widths are currently lowered as signed 64-bit (`Int`); `f32` aliases
  lower to 64-bit double. Width-specific arithmetic is not implemented.
- `&T`/`&mut T` parameter syntax is parsed into bootstrap borrow modes, but
  the native backend rejects borrowed native function parameters.
- `Option<T>`, `Result<T, E>` and enums have private tagged/flattened
  representations in native output; they are not part of any stable ABI.
  Option/Result/enum printing and non-scalar equality are not implemented
  natively. `match` is a statement over enum variants/wildcards only, and
  pattern bindings are immutable. `try` propagates `Result` values between
  functions; declared `fails` clauses and host capability errors remain
  separate checker-only features rejected by native lowering.
- The default native path is direct LLVM IR from MIR; the C backend is a
  compatibility fallback. Neither claims a stable C ABI.
- The C runtime is built separately and is not implicitly linked into generated
  applications.

A 1.0 release requires a stable specification, proven safe ownership subset,
conformance/fuzz testing, stable ABI, real platform CI, a package ecosystem,
and implemented standard library modules.
