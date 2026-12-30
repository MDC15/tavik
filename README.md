# Tavik

**Tavik** is an independent, statically typed language project targeting native
applications and systems software. The 0.2 toolchain lowers the Tavik
surface-syntax frontend to a typed CFG MIR and generates LLVM IR directly via
`llvmlite`, then uses LLVM's verifier and Clang/LLVM for optimization and
linking. Native AOT is the default delivery path. The tree-walk interpreter is a
development and test aid; an optional stack bytecode VM is included for the
scalar subset, but its bytecode format is private and unstable.

> **Release status: 0.2.0 alpha.** This is a runnable open-source compiler
> foundation, not a production-ready 1.0 language. The executable subset,
> backend restrictions, ownership limitations, and missing libraries are
> documented in [`docs/status.md`](docs/status.md).

## Quick start

Requirements: Python 3.11+, `uv`, and Clang 15+ (Clang 17+ tested). `llvmlite`
is pinned in `uv.lock`; `uv sync --locked` installs it.

```sh
uv venv
uv sync --locked
uv run tavik --version
uv run tavik doctor
uv run tavik check examples/hello.tvk
uv run tavik run examples/hello.tvk
uv run tavik run examples/hello.tvk --engine vm
uv run tavik emit mir examples/hello.tvk
uv run tavik emit-llvm examples/hello.tvk -o build/hello.ll
uv run tavik build examples/hello.tvk -o build/hello
./build/hello
```

Create and test a project:

```sh
uv run tavik new my-app --path my-app
cd my-app
# Install the Tavik CLI once from your local Tavik checkout:
uv tool install --from /path/to/tavik tavik-lang
tavik pkg tree
tavik build
./build/my-app
```

Run language test functions (`fn test_*()`) with the reference interpreter:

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

The currently executable subset supports scalar values (`i32`/`i64`/integer,
`f64`/float, `bool`, `Unit`), strings, structs (`struct`/`shape`) with value
semantics and field invariants, functions, local `let`/`var`, assignment,
expressions, `if`/`else`, `while`, return, `assert`, and the `print`/`println`
intrinsic (via `std::io`). Native LLVM lowering currently accepts owned scalar
and struct values; borrowed parameters (`&T`/`&mut T`), Option/if-let,
fallible functions, deadlines, and unsupported stdlib calls fail with explicit
diagnostics rather than being silently miscompiled.

## Toolchain layout

- `tavik/` — CLI, frontend adapter, typed MIR, LLVM backend, compiler driver,
  project manifest, optional stack VM.
- `tavik/_core/` — bootstrap parser, checker, interpreter, ownership
  primitives, and legacy C lowering.
- `runtime/` — standalone C runtime primitives and tests.
- `stdlib/` — standard-library source boundary (only `print`/`assert` builtins
  are wired into the compiler today).
- `docs/` — language, backend, API, platform, ABI and status documentation.
- `examples/` — source examples compiled and tested in CI.
- `rfcs/` — language evolution process and accepted design decisions.

## Backends and portability

`emit-llvm` and `build` use the direct MIR-to-LLVM backend by default:
`Tavik source -> bootstrap AST/checks -> typed CFG MIR -> llvmlite LLVM IR ->
LLVM verifier -> Clang optimize/link -> executable`. `--backend c` selects the
legacy bootstrap C-lowering path for differential/compatibility testing; it is
not the primary architecture. LLVM is a build-time dependency; deployed
executables do not require LLVM libraries. Target triples can be supplied with
`--target`, but a target linker/sysroot must already be installed and
cross-platform support is not claimed without CI evidence.

Graphics, windows, audio and input are platform packages, never language
syntax. No multimedia dependency is required by the compiler or core runtime.

## Development

```sh
uv run python -m unittest discover -s tests -v
uv run python -m unittest tests.test_mir_llvm -v      # single module
uv run python -m unittest tests.test_vm.VMTests.test_vm_hello -v
uv run python -m tavik test tests/language_test.tvk
python -m compileall -q tavik tests
make test
make examples
make runtime
make test-runtime
```

## Versioning and compatibility

Before 1.0, language and manifest changes may be breaking. Diagnostic identifiers
and the source format are versioned; the ABI is not declared stable in 0.2.
Use semantic versions for packages, commit `uv.lock`, and avoid relying on
unimplemented RFC features.

## Licensing

The new Tavik work is Apache-2.0. The vendored bootstrap implementation under
`tavik/_core/` is derived from Phach and remains MIT-licensed; see `NOTICE` and
`LICENSES/MIT-phach-bootstrap.txt`. Contributions to new Tavik files are under
Apache-2.0 unless expressly noted otherwise.
