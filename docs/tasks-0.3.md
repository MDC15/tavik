# Tavik 0.3 task checklist

Status of the `0.3 — language completeness` roadmap milestone. This checklist
tracks work items only; `docs/status.md` remains the source of truth for what
is implemented and tested.

## Language surface

- [x] `struct`/`shape` declarations with value semantics, field invariants and
      named constructors (MIR + LLVM + interpreter).
- [x] `Option<T>` with `some(value)`, `none`, `if let` bindings, and
      `== none`/`!= none` comparisons in checker, interpreter, MIR and native
      LLVM backend.
- [x] Generic type arguments in surface syntax normalize recursively
      (`Option<i32>` -> `Option<Int>`).
- [ ] `Option<T>` printing and full Option-to-Option equality in native output.
- [ ] `Option<T>` lowering in the legacy `--backend c` path (currently rejected
      explicitly).
- [x] `Result<T, E>` type, `ok`/`err` constructors, `try` error propagation and
      `if let` over the `ok` payload in checker, interpreter, MIR and native
      LLVM.
- [x] `enum` declarations with payload variants, construction, exhaustive
      `match`, wildcard arms and payload binding diagnostics in checker,
      interpreter, MIR and native LLVM.
- [ ] Pattern matching beyond variant/wildcard `match` statements and `if let`
      (literals, tuples, nested constructors, guards).
- [ ] User-defined generics on functions, structs and enums.
- [ ] `trait` declarations, `impl` blocks, bounds and static dispatch.

## Modules and ownership

- [ ] Module resolution beyond `import std::io` stripping.
- [ ] Visibility rules (`pub`) across modules.
- [ ] Full dataflow ownership checks across loops/branches and interprocedural
      boundaries.
- [ ] Lifetime/borrow inference beyond the single-function CFG pass.
- [ ] Native lowering for borrowed parameters (`&T`/`&mut T`, `view`,
      `viewmut`, `inout`) where the analysis proves safety.

## Compiler quality and tests

- [x] Deterministic MIR dump tests (`tavik emit mir`).
- [x] Positive and negative native Option/if-let/Result/enum/match tests.
- [ ] Deterministic snapshot tests for diagnostics, MIR and LLVM IR.
- [ ] Differential interpreter/VM/native matrix over shared language programs.
- [ ] Fuzzing harness for lexer/parser/type checker with crash regression
      corpus.
- [ ] Negative diagnostics for every unsupported construct in `docs/status.md`.

## Release hygiene for 0.3

- [x] Update `docs/status.md` and language/compiler specs for every feature.
- [x] Add examples and language tests for new constructs.
- [ ] Full verification matrix: unittest suite, `make examples`,
      `make test-runtime`, `tavik test tests/language_test.tvk`, `tavik doctor`.
- [ ] Confirm no unsupported syntax is silently accepted or miscompiled.
