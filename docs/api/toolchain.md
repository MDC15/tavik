# Toolchain CLI (0.2)

- `tavik check [FILE] [--format text|json] [--json]`: parse/type/effect check a
  source file, or the `tavik.toml` project entry when FILE is omitted.
- `tavik run FILE [--entry main] [--engine interpreter|vm] [--show-result]`:
  run the AST interpreter or scalar stack VM.
- `tavik build [FILE] [-o OUTPUT] [--clang clang] [--opt -O2] [--target TRIPLE] [--backend llvm|c] [--profile debug|release] [--force]`:
  native AOT build. With no FILE, builds the `tavik.toml` project entry using
  the resolved lockfile and fingerprint cache. `llvm` is the default direct
  MIR -> LLVM IR backend; `c` is the legacy bootstrap fallback. `--profile`
  selects `-O0` (debug) or `-O2` (release) unless `--opt` overrides it; for
  project builds `--force` bypasses the cache.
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
- `tavik pkg tree [--manifest tavik.toml]`: resolve local path dependencies
  and print the package tree, or fail with an explicit diagnostic for missing
  paths, name/version mismatches, cycles, or registry-only dependencies.
- `tavik pkg resolve [--root DIR]`: resolve local path dependencies and write a
  deterministic `tavik.lock`.
- `tavik pkg add NAME --path DIR [--version CONSTRAINT] [--root DIR]`: add a
  local path dependency (default constraint `^<package version>`) and update
  `tavik.lock`.
- `tavik pkg remove NAME [--root DIR]`: remove a dependency from
  `[dependencies]` and update `tavik.lock`.
- `tavik project-build [--root DIR] [--backend llvm|c] [--profile debug|release] [--force]`:
  build the package in `tavik.toml`, writing/updating `tavik.lock` and the
  `.tavik/build-state.json` fingerprint cache.
- `tavik lsp [--stdio]`: run the minimal JSON-RPC 2.0 language server over
  stdin/stdout with Content-Length framing. Capabilities: full-document text
  sync, publishDiagnostics, hover, completion, documentSymbol, and
  single-document definition. `shutdown`/`exit` follow LSP lifecycle rules.
- `tavik doctor`: inspect `uv`, Clang and `llvmlite` availability.

`run --engine vm` executes the private scalar stack bytecode VM. The bytecode
format is not serialized or stable. `check`/`run`/`build` on a source file with
local module imports resolve sibling files relative to that source path; local
modules are flattened and `pub` visibility is enforced.

Package/build limitations: manifests support local `path` dependencies with
semver constraints (`^`, `~`, `>=`, exact, `*`/`latest`); registry version
dependencies, downloads, publish/update flows, workspace builds and offline
caches are not implemented. The lockfile records resolved local packages and
manifest hashes; it is not a registry lockfile. The incremental cache is a
whole-package fingerprint cache, not per-function compilation.

LSP limitations: synchronization is full-text only (`change: 1`), navigation
is same-document plus builtin docs, and there is no project/dependency indexing,
incremental edits, rename, code actions, semantic tokens, formatting, or
workspace symbol support. Not yet implemented: debugger, doc generator,
validated Windows/macOS targets, and debug-info emission.
