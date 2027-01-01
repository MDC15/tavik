# Standard library API map and implementation status

| Module | Intended APIs | Current status |
|---|---|---|
| `std::core` | primitive types, traits, errors | partial scalar primitives; `Option<T>` (`some`/`none`/`if let`, printing/equality), `Result<T, E>` (`ok`/`err`/`try`), user generics, traits/impls and payload `enum`/extended `match` in checker, interpreter, MIR and native LLVM |
| `std::io` | print, streams, Read, Write | only scalar print/println intrinsic (`io::println`, `io::print`, `println`) |
| `std::string` | UTF-8 String/str, parsing | partial: string literals, byte-length `len`/`string::len`, `string::contains`, `string::starts_with`, `string::ends_with`, `string::concat`, `+` concatenation and lexicographic comparisons; no parsing/formatting/Rich Unicode APIs |
| `std::collections` | Vec, HashMap, HashSet | not implemented |
| `std::fs` / `std::path` | files and paths | not implemented |
| `std::time` | Duration, Instant | dimension literals in interpreter only |
| `std::math` | scalar math, vectors, matrices | partial scalar builtins `math::sqrt`, `math::pow`, `math::floor`, `math::ceil`, `math::sin`, `math::cos`, `math::log`, `math::exp` plus `min`/`max`/`abs`; no vectors/matrices |
| `std::sync` | Mutex, atomics, channels | not implemented |
| `std::task` | async task runtime | not implemented |
| `std::net` | TCP/UDP and addressing | not implemented (manifest/checker placeholder only) |
| `std::alloc` | allocator/arena interfaces | standalone C runtime only (`tvk_allocator`) |
| `std::platform` | window/input/audio | not implemented |
| `std::gpu` | GPU device/resources | not implemented |

Implemented compiler intrinsics/builtins: `print`/`io::println`, `assert`,
`min`, `max`, `abs`, `len`, `some`/`none` for `Option<T>`, `ok`/`err` for
`Result<T, E>`, prefix `try` for Result propagation, and the imported stdlib
builtins `string::len`, `string::contains`, `string::starts_with`,
`string::ends_with`, `string::concat`, `math::sqrt`, `math::pow`,
`math::floor`, `math::ceil`, `math::sin`, `math::cos`, `math::log`, and
`math::exp`. Imports accepted by the frontend are `std::io`, `std::string`,
and `std::math`; they are stripped/normalized and not linked module files.
Other `std::*` imports are rejected with an explicit diagnostic. Local
relative module imports (`import name` -> `name.tvk`, `import a::b` ->
`a/b.tvk`) are resolved separately by `tavik/modules.py` with `pub` visibility
and are flattened before checks.

Semantics notes: `len`/`string::len` return UTF-8 byte length in all engines.
`string::contains`/`starts_with`/`ends_with` use substring semantics and empty
needles are true for all three predicates; `string::concat` and `Text +`
concatenate. `math::floor`/`math::ceil` require finite `Float` inputs and
return `i32`/Int-range values; `math::sqrt`/`pow`/`log`/`sin`/`cos`/`exp`
mirror C `libm` NaN/Inf behavior on the interpreter and VM as well as native
LLVM. Native strings are NUL-terminated C strings and concatenation allocates
with `malloc` (no GC/free yet). The legacy `--backend c` path rejects the new
string/math builtins explicitly.

Planned host APIs (filesystem, networking, etc.) may return `Result<T, E>`, and
planned optional lookup APIs may return `Option<T>`, but those modules are not
connected yet. No module should be documented as stable until backed by
implementation, conformance tests, generated API docs and target support
evidence.
