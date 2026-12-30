# AGENTS.md

Tavik is a 0.1-alpha statically typed language toolchain (Python frontend/CLI + Clang/LLVM AOT backend). Native AOT is the default path; the AST interpreter and optional stack VM (`--engine vm`) are development/test aids. `docs/status.md` is the authoritative scope list; `docs/api/toolchain.md` is stale where it says the VM is unimplemented.

## Setup and verification

Requires Python 3.11+, `uv`, and Clang (15+; 17 tested). No PyPI dependencies; the PEP 517 backend is the local `tavik_build.py`.

```sh
uv sync --locked
uv run python -m unittest discover -s tests -v   # full Python suite (also `make test`)
uv run python -m unittest tests.test_vm -v       # single test module
uv run python -m unittest tests.test_vm.VMTests.test_name -v
make examples                                     # run/build all examples; needs clang
make test-runtime                                 # builds static runtime + runs tests/test_runtime.c
python -m compileall -q tavik tests
```

CI (`.github/workflows/ci.yml`, Linux only) runs: `uv sync --locked` -> unittest suite -> `make examples` -> `make test-runtime`. Run these before finishing semantic/backend changes. `tests/test_runtime.c` is not part of unittest discovery and needs a C compiler (`-Werror`).

## Architecture (real wiring)

- `tavik/cli.py` — CLI entrypoint (`tavik = tavik.cli:main`). Subcommands: check, run, build, emit-llvm, fmt, doctor, init, pkg tree, project-build. `tavik build` with no file builds `tavik.toml`'s `build.entry` (repo root manifest points at `examples/hello.tvk`).
- `tavik/frontend.py` — normalizes Tavik surface syntax to bootstrap core syntax, then parses/checks via `tavik/_core/`. Only `import std::io` is accepted (others raise `FrontendError`); `io::println`/`io::print` are rewritten to bootstrap `print`. Type aliases (`i32`/`i64`/`f64`/`f32`/etc.) collapse to 64-bit `Int`/`Float` equivalents.
- `tavik/compiler.py` — AOT: `Tavik -> normalized bootstrap AST -> checks -> generated C (_core/native.py) -> clang -> executable/LLVM IR`. There is no direct AST-to-LLVM backend. `emit-llvm` asks Clang to compile the generated C to IR. `--target` is an unverified pass-through.
- `tavik/vm.py` — private, unstable stack bytecode for the scalar subset (`run --engine vm`).
- `tavik/project.py` — `tavik.toml` validation and `tavik init`; manifest-only dependency tree (no package resolver/registry).
- `tavik/_core/` — vendored MIT-licensed Phach bootstrap: lexer, parser, AST, checker, ownership, interpreter, C lowering. It is a temporary implementation dependency, not Tavik's normative semantics. Do not drop its MIT notices/license file; new Tavik files are Apache-2.0.
- `runtime/` — standalone C runtime primitives (`Makefile` `runtime`/`test-runtime`); NOT linked into generated executables. `stdlib/` is a source boundary only.

## Project constraints

- Unsupported constructs must fail with diagnostics, never be silently miscompiled. Known hard boundaries: `&T`/`&mut T` native params rejected by C backend; fallible functions/deadlines rejected by native lowering; no modules, generics, structs layout, async, or full stdlib. Keep `docs/status.md` in sync with behavior.
- Add both positive and negative tests for semantic changes; tests are plain `unittest` (no pytest).
- Preserve line numbers in `frontend.normalize` (diagnostics map to original lines; columns may shift).
- License: preserve `NOTICE`, `LICENSES/MIT-phach-bootstrap.txt`, and MIT headers in `tavik/_core/`.
- No runtime dependencies; if you add one, update `pyproject.toml` and `uv.lock` (custom `tavik_build.py` builds wheels/sdists).
