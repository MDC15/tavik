# Tavik 0.2.0 implementation status

This document is authoritative for what the current implementation actually
does. Features not listed as working are not claimed as implemented.

## Working and tested in this release

- Python package/CLI installed through `uv` with pinned `llvmlite` and a
  committed lockfile.
- `.tvk` source files; `struct` and bootstrap `shape` declarations (including
  generic type parameters), scalar and string values, struct by-value
  parameters/returns, field read/write and field invariants (`between lower and
  upper`).
- `Option<T>` values (`some(value)`, contextual `none`, `if let` bindings,
  `== none`/`!= none`, Option-to-Option `==`/`!=`, and printing `Option` values)
  in the checker, reference interpreter, MIR and native LLVM backend. Native
  equality supports scalar, `Text`, nested `Option`, tuple and struct payload
  types where the LLVM equality helper supports them; native printing supports
  scalar, `Text` and nested `Option` payloads. The legacy `--backend c` path
  lowers `Option<T>` (`some`/`none`, `if let`, printing and equality) for
  supported scalar/Text/nested Option payloads. Unannotated `none` and
  unsupported aggregate payloads still fail explicitly.
- `Result<T, E>` values (`ok(value)`, `err(error)`, `try` propagation in
  functions returning `Result<T, E>`, and `if let` on the `ok` payload) in the
  checker, reference interpreter, MIR and native LLVM backend. Result
  constructors require a contextual `Result<T, E>` type in the native/MIR
  path, and mismatch or uninferred error types fail with diagnostics.
- `enum` declarations with payload variants, `Enum.Variant`/`Enum.Variant(...)`
  construction, and exhaustive `match` statements with:
  - variant patterns and positional payload bindings, `_` wildcard,
  - literal patterns (integers, strings, bools), boolean patterns,
  - tuple patterns such as `(x, label)` and nested tuple patterns,
  - nested constructor patterns (`some(none)`, `some(some(v))`, `ok(v)`,
    `err(e)`), and nested enum-variant patterns,
  - `if` guards on arms and exhaustiveness checking with guards treated as
    non-covering.
  Duplicate/unreachable/non-exhaustive diagnostics, wrong arity and guard type
  diagnostics are implemented in the checker, interpreter, MIR and native LLVM
  backend. Enum printing/equality and recursive enum layouts in native output
  are still rejected; the legacy `--backend c` path rejects enum declarations.
- User-defined generics on functions, structs and enums (`fn id<T>`, `struct
  Box<T>`, `enum Maybe<T>` with nested arguments). Generic declarations are
  monomorphized for concrete instantiations before MIR/LLVM lowering; the
  interpreter runs the checked AST dynamically. Uninferable instantiations and
  generic type mismatches produce diagnostics. The legacy `--backend c` path
  rejects generic declarations explicitly.
- `trait` declarations, `impl Trait for Type` blocks, inherent `impl Type`
  blocks, trait bounds (`<T: Show + Score>`) and static dispatch. Trait methods
  are desugared to mangled top-level functions and resolved by the
  monomorphizer/interpreter using the concrete receiver type. Borrowed trait
  receivers (`self: &Self`, `self: &mut Self`) work in interpreter and native
  LLVM. Trait objects/vtables, generic `impl<T>` blocks and associated
  types/constants are not implemented and are rejected or absent.
- Pattern matching covers the forms listed under enums/matching above; `match`
  is a statement, and pattern bindings are immutable views.
- Local file-based module resolution: `import name` resolves `name.tvk` next to
  the importing file and nested `import a::b` resolves `a/b.tvk`; imports are
  recursive with cycle detection, missing-module diagnostics and duplicate
  import-alias diagnostics. Modules are flattened into one program with
  mangled declaration names, so same-named declarations in different modules do
  not collide. Only `pub` declarations are exported, and accessing a private
  or unknown member yields `MODULE_PRIVATE_001`/`MODULE_MEMBER_UNKNOWN_001`.
  Diagnostics from imported files map back to the original file and line.
- Borrowed parameters in interpreter and native LLVM: `view`/`share` are
  read-only borrows and `viewmut`/`inout` mutate the caller's place (scalars,
  structs, nested fields, forwarded borrowed parameters and borrowed trait
  receivers). `&T`/`&mut T` surface syntax maps to `view`/`inout`. LLVM passes
  borrowed arguments as pointers to the caller's place using MIR borrow-place
  metadata; the checker rejects moves, escapes in returns, conflicting aliases
  and mutation through shared borrows. The legacy `--backend c` path still
  rejects borrowed parameter modes explicitly.
- Function declarations with explicit scalar/struct/generic parameter and
  return types and effect sets; named or positional arguments.
- `let`/`let mut`/`var`, assignment and compound assignment, arithmetic and
  comparison operators (`1 / 2` follows Tavik's Float division semantics),
  short-circuit `and`/`or` (`&&`/`||`), `if`/`else`, `while`, `return`.
- Builtins: `print`/`io::println` scalar printing, `assert`, `min`, `max`,
  `abs`, `len` on strings. `std::string` adds `string::len`,
  `string::contains`, `string::starts_with`, `string::ends_with`, and
  `string::concat`; `Text` supports `+` concatenation and lexicographic
  comparisons in checker, interpreter, VM and native LLVM. `std::math` adds
  scalar `math::sqrt`, `math::pow`, `math::floor`, `math::ceil`, `math::sin`,
  `math::cos`, `math::log`, and `math::exp`. String length is UTF-8 byte
  length in all engines; interpreter/VM mirror C `libm` NaN/Inf results for
  domain edges while `floor`/`ceil` require finite inputs.
- Standard-library imports `std::io`, `std::string`, and `std::math` are
  recognized, stripped and normalized to flat builtin names; they are not
  linked module files. Other `std::*` imports are rejected by the frontend.
  Local relative module imports (see above) are resolved separately; package
  dependency sources are not yet automatically linked into a package binary.
- Contract checks (`requires`/`ensures`) and shape invariants enforced at
  runtime in native output; `assert` aborts with a panic message.
- Typed CFG MIR with explicit basic blocks/terminators, verified before
  emission (`tavik emit mir`). MIR includes pattern operations, tuple
  operations, Option/Result/enum lowering, generic monomorphization and
  borrowed-call place metadata.
- Direct LLVM backend (`llvmlite`) with LLVM verifier and Clang optimization/
  linking (`tavik build`, `tavik emit llvm`). Legacy C lowering remains
  selectable with `--backend c` for compatibility/differential checks; it
  supports Option lowerings but rejects enums, Result, generics, borrowed
  parameter modes and the new `std::string`/`std::math` builtins with explicit
  diagnostics.
- Reference tree-walk interpreter and optional scalar stack VM
  (`tavik run --engine vm`), plus `tavik test` for `fn test_*()` functions.
  The VM covers the scalar/stdlib subset, not modules, traits, generics,
  structs/enums or borrowed parameters.
- Local package management: manifest validation, semver constraints (`^`, `~`,
  `>=`, exact, `*`/`latest`), transitive local `path` dependencies, cycle and
  duplicate-path detection, deterministic `tavik.lock`, `pkg resolve`,
  resolved `pkg tree`, `pkg add`, and `pkg remove`. Registry-style version
  dependencies fail with an explicit diagnostic; there is no downloader.
- Project builds from `tavik.toml` (and `tavik build` with no FILE) resolve the
  lockfile, support `--profile debug|release` and `--force`, and keep a
  whole-package fingerprint cache in `.tavik/build-state.json` that
  invalidates on source, manifest, dependency source, profile, backend,
  target, or compiler-version changes.
- Minimal LSP server (`tavik lsp`, alias `--stdio`) over JSON-RPC 2.0 stdio
  with Content-Length framing: initialize/shutdown/exit lifecycle, full
  document sync, publishDiagnostics, hover, completion, document symbols, and
  single-document go-to-definition. Parser/type diagnostics are mapped to LSP
  ranges; unknown request methods return JSON-RPC `-32601`.
- CLI diagnostics in human or JSON form (`check --format json`/`--json`),
  `explain CODE`, conservative `fmt`, source-hygiene `lint`, `clean`, `doctor`,
  `init`/`new`, `pkg ...`, and project builds from `tavik.toml`.
- Test suite includes deterministic diagnostic/MIR/LLVM snapshots, an
  interpreter/VM/native differential matrix, a seeded lexer/parser/checker
  fuzz smoke harness with a crash regression corpus, negative diagnostics for
  unsupported/unsafe constructs, and stdlib/package/LSP/module/trait/generic/
  pattern/borrow tests plus a 0.3 language test file.
- Standalone C runtime primitives library with allocator interface, aligned
  allocation, panic, UTF-8 byte-string views, hashing, and growable byte
  buffers (`make runtime`, `make test-runtime`).
- Ownership/borrow analysis over a CFG subset with loop/branch dataflow,
  field-sensitive places, reassignment, interprocedural call-argument
  boundaries and return-escape checks (including conservative generic borrowed
  parameters); see `docs/spec/ownership.md`. Unsafe constructs are rejected
  rather than accepted silently.

## Partially implemented

- Standard library: scalar `std::io`, string predicates/concatenation, and
  scalar math are usable; there are no collections, filesystem, time, net,
  sync, task, allocator bindings, platform, or GPU modules. There are no
  rich string parsing/formatting APIs and no vectors/matrices.
- Package/build system: local path dependencies, lockfile, resolver tree and
  fingerprint build cache work; there is no registry client, package
  publishing/update command, offline cache, workspace/multi-entry build, or
  linking/importing dependency source into a package binary.
- LSP: diagnostics/navigation are best-effort over the current single document
  and builtin catalogue; there is no incremental text sync, workspace index,
  cross-file definition, rename/code action, semantic tokens, formatting, or
  project/dependency awareness.
- Native math/string details: native strings are NUL-terminated (`strlen`,
  `strcmp`, `strstr`); embedded NUL and allocation failure are not hardened.
  `math::floor`/`math::ceil` native lowering assumes finite values in the
  signed 64-bit range.
- Incremental builds cache the whole package entry binary by fingerprint; they
  are not per-function incremental compilation and do not emit debug info.
- Borrowed parameters/lifetimes: call-scoped borrowed parameters and nested
  field/forwarding/trait-receiver lowering work in native LLVM, but there are no
  first-class reference values, returned/stored references, closures capturing
  references, region/lifetime annotations, cyclic reference graphs, or a
  polonius-style loan solver. Analysis and lowering cover the call-scoped
  subset validated by the checker.
- Generics/traits: monomorphized generic functions/structs/enums and static
  trait dispatch work; there are no trait objects/vtables, generic `impl<T>`
  blocks, blanket impls, associated types/constants, or separate compilation of
  generic libraries.

## Not implemented; do not rely on these yet

- `within` deadlines, declared `fails`/host-capability fallible calls in the
  native LLVM path, generators/async, and a complete host `Result` error model.
  Dynamic trait objects, generic impls and pattern-matching forms not listed
  above (including `match` as an expression and destructuring `let`) are not
  implemented.
- Recursive enum layouts in native output, enum/Result printing and equality
  (Option printing/equality is implemented), and enum/Result/generic/borrowed
  lowering in the legacy `--backend c` path.
- JIT, async executor, task scheduler or concurrency runtime. The optional VM
  is a scalar bytecode interpreter, not a security sandbox.
- Complete `std::io`, filesystem, networking, crypto, GUI, audio or graphics
  APIs. Standard-library imports other than `std::io`, `std::string`, and
  `std::math` are rejected by the frontend.
- Package registry, registry dependency downloader, package publishing, or an
  offline package cache; `pkg tree` resolves local path dependencies only.
- Production LSP, debugger, doc generator, per-function incremental compilation,
  debug-info emission, and validated Windows/macOS targets. `--target` is an
  unverified pass-through to installed Clang/linker toolchains.

## Important semantic boundaries

- Standard-library imports (`std::io`, `std::string`, `std::math`) are stripped
  and normalized to builtin names, not linked module files. Local relative
  module imports are resolved from source files next to the importer (or nested
  `a/b.tvk`), flattened with mangled names and checked for `pub` visibility;
  there are no re-exports, import aliases, wildcard imports or package
  dependency source linking. `io::println`/`println` are normalized to the
  scalar print intrinsic.
- Integer widths are currently lowered as signed 64-bit (`Int`); `f32` aliases
  lower to 64-bit double. Width-specific arithmetic is not implemented.
- `&T`/`&mut T` surface syntax maps to bootstrap borrow modes (`view`/`inout`);
  the native LLVM backend lowers borrowed parameters as pointers to caller
  places when the borrow analysis proves the call-scoped usage safe. The legacy
  C backend rejects borrowed parameters with an explicit diagnostic.
- `Option<T>`, `Result<T, E>` and enums have private tagged/flattened
  representations in native output; they are not part of any stable ABI.
  Option values support native printing and equal-payload comparison for
  supported payload types; Result/enum printing and non-scalar equality remain
  unimplemented. `match` is a statement with literal/tuple/nested/constructor/
  enum/guard patterns; pattern bindings are immutable views. `try` propagates
  `Result` values between functions; declared `fails` clauses and host
  capability errors remain separate checker-only features rejected by native
  lowering.
- Text concatenation in native code allocates with `malloc` and relies on
  NUL-terminated C strings; there is no garbage collector or explicit free in
  the current scalar backend.
- The default native path is direct LLVM IR from MIR; the C backend is a
  compatibility fallback. Neither claims a stable C ABI.
- The C runtime is built separately and is not implicitly linked into generated
  applications.

A 1.0 release requires a stable specification, proven safe ownership subset,
conformance/fuzz testing, stable ABI, real platform CI, a package ecosystem,
and implemented standard library modules.
