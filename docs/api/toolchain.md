# Toolchain CLI (0.2)

- `tavik check [FILE] [--format text|json] [--json]`: parse/type/effect check a
  source file, or the `tavik.toml` project entry when FILE is omitted.
- `tavik run FILE [--entry main] [--engine interpreter|vm] [--show-result]`:
  run the AST interpreter or scalar stack VM.
- `tavik build [FILE] [-o OUTPUT] [--clang clang] [--opt -O2] [--target TRIPLE] [--backend llvm|c]`:
  native AOT build. With no FILE, builds the `tavik.toml` project entry.
  `llvm` is the default direct MIR -> LLVM IR backend; `c` is the legacy
  bootstrap fallback.
- `tavik emit llvm FILE [-o OUTPUT] [--backend llvm|c]`: emit LLVM IR.
- `tavik emit-llvm FILE [-o OUTPUT]` (legacy alias): emit LLVM IR.
- `tavik emit mir FILE [-o OUTPUT]`: emit deterministic typed CFG MIR.
- `tavik fmt FILE [--check]`: conservative trailing-whitespace/final-newline
  formatter.
- `tavik lint FILE [--format text|json] [--json]`: run checks plus source
  hygiene warnings (`STYLE_TRAILING_WHITESPACE`, `STYLE_FINAL_NEWLINE`).
- `tavik test [FILE...] [--format text|json]`: run `fn test_*()` functions with
  the reference interpreter; defaults to `tests/**/*.tvk` when no files are
  passed. Test functions take no parameters and return Unit or Bool.
- `tavik explain CODE`: print the explanation for a diagnostic code.
- `tavik init NAME [--path DIR]` (alias `tavik new`): create a package skeleton.
- `tavik clean [--root DIR]`: remove `build/` and `.tavik/` under the root.
- `tavik pkg tree [--manifest tavik.toml]`: inspect declared local dependencies
  (manifest viewer only; no resolver/downloader yet).
- `tavik project-build [--root DIR] [--backend llvm|c]`: build the package in
  `tavik.toml`.
- `tavik doctor`: inspect `uv`, Clang and `llvmlite` availability.

`run --engine vm` executes the private scalar stack bytecode VM. The bytecode
format is not serialized or stable. Not yet implemented: `pkg add`/`pkg update`,
dependency resolution/lockfiles for external packages, `doc`, and LSP support.
