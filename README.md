# Tavik

Tavik is a statically typed language with a native AOT toolchain. It compiles
`.tvk` source through typed CFG MIR to LLVM IR, verifies the module with the
LLVM verifier, then lets Clang optimize and link a native executable.

> **Status: 0.2.0-alpha.** A runnable compiler foundation, not a
> production-ready language. The currently supported subset, limits, and open
> gaps are documented in [`docs/status.md`](docs/status.md).

## Requirements

- Python 3.11+
- `uv`
- Clang 15+ (Clang 17+ tested)

`llvmlite` is pinned in `uv.lock` and installed by `uv sync --locked`.

## Quick start

```sh
uv sync --locked
uv run tavik --version
uv run tavik doctor

uv run tavik check examples/hello.tvk
uv run tavik run examples/hello.tvk
uv run tavik run examples/hello.tvk --engine vm
uv run tavik emit mir examples/hello.tvk
uv run tavik emit llvm examples/hello.tvk -o build/hello.ll
uv run tavik build examples/hello.tvk -o build/hello
./build/hello
```

Create and build a project:

```sh
uv tool install --from . tavik-lang   # optional: installs the `tavik` CLI

tavik new my-app --path my-app
cd my-app
tavik pkg tree
tavik build
./build/my-app
```

Run `fn test_*()` functions with the reference interpreter:

```sh
uv run tavik test tests/language_test.tvk --format json
```

## Language sample

```tavik
import std::io

struct Player {
    name: String,
    health: i32,
}

fn update(x: f64, velocity: f64, dt: f64) -> f64 !{} {
    return x + velocity * dt
}

fn main() -> Unit !{io} {
    var position: f64 = 0.0
    position = update(position, 12.0, 1.0 / 60.0)
    let player = Player(name: "hero", health: 100)
    io::println(player.health)
    io::println(position)
}
```

The executable subset includes scalar values (`i32`/`i64`/integer,
`f64`/float, `bool`, `Unit`), strings, structs (`struct`/`shape`) with value
semantics and field invariants, functions with explicit parameter/return types
and effect sets, local `let`/`var`, assignment, expressions, `if`/`else`,
`while`, `return`, `assert`, `requires`/`ensures` contracts, and builtins
`print`/`io::println`, `min`, `max`, `abs`, `len`.

The native LLVM path rejects borrowed parameters (`&T`/`&mut T`),
`Option`/`if let`, fallible functions, deadlines, and unsupported stdlib calls
with explicit diagnostics rather than miscompiling them.

## Project layout

- `tavik/` — CLI, frontend adapter, typed CFG MIR, LLVM backend, compiler
  driver, project manifest, optional stack VM.
- `tavik/_core/` — vendored MIT bootstrap parser, checker, interpreter,
  ownership primitives, and legacy C lowering.
- `runtime/` — standalone C11 runtime primitives and tests.
- `stdlib/` — standard-library source boundary.
- `docs/` — language, backend, API, platform, ABI, and status documentation.
- `examples/` — example programs exercised in CI.
- `rfcs/` — language evolution process and accepted design decisions.

## Backends and portability

Native AOT is the default path:

`Tavik source -> bootstrap AST/checks -> typed CFG MIR -> LLVM IR -> LLVM verifier -> Clang optimize/link -> executable`

`--backend c` selects the legacy C-lowering path for compatibility and
differential testing. LLVM is a build-time dependency; built executables do not
require LLVM libraries. `--target` is passed through to the installed
linker/toolchain and is not validated cross-platform support.

Graphics, windows, audio, and input are platform packages, never language
syntax; the compiler and core runtime have no multimedia dependency.

## Development

```sh
uv run python -m unittest discover -s tests -v
uv run python -m unittest tests.test_mir_llvm -v
uv run python -m tavik test tests/language_test.tvk
python -m compileall -q tavik tests
make test
make examples
make test-runtime
```

CI runs the `unittest` suite, `make examples`, and `make test-runtime` on
Linux.

## Versioning

Before 1.0, language and manifest changes may be breaking. Diagnostic codes
and the source format are versioned; the ABI is not stable in 0.2. Use semantic
versions for packages and commit `uv.lock`.

## License

New Tavik code is Apache-2.0. The vendored bootstrap implementation under
`tavik/_core/` is derived from Phach and remains MIT-licensed; see `NOTICE` and
`LICENSES/MIT-phach-bootstrap.txt`.
