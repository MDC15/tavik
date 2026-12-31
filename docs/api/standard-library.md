# Standard library API map and implementation status

| Module | Intended APIs | Current status |
|---|---|---|
| `std::core` | primitive types, traits, errors | partial scalar primitives; `Option<T>` (`some`/`none`/`if let`), `Result<T, E>` (`ok`/`err`/`try`), and payload `enum`/`match` in checker, interpreter, MIR and native LLVM |
| `std::io` | print, streams, Read, Write | only scalar print/println intrinsic (`io::println`, `io::print`, `println`) |
| `std::string` | UTF-8 String/str, parsing | string literals and `len` intrinsic only |
| `std::collections` | Vec, HashMap, HashSet | not implemented |
| `std::fs` / `std::path` | files and paths | not implemented |
| `std::time` | Duration, Instant | dimension literals in interpreter only |
| `std::math` | scalar math, vectors, matrices | scalar operators plus `min`/`max`/`abs` builtins |
| `std::sync` | Mutex, atomics, channels | not implemented |
| `std::task` | async task runtime | not implemented |
| `std::net` | TCP/UDP and addressing | not implemented (manifest/checker placeholder only) |
| `std::alloc` | allocator/arena interfaces | standalone C runtime only (`tvk_allocator`) |
| `std::platform` | window/input/audio | not implemented |
| `std::gpu` | GPU device/resources | not implemented |

Implemented compiler intrinsics/builtins: `print`/`io::println`, `assert`,
`min`, `max`, `abs`, `len`, `some`/`none` for `Option<T>`, `ok`/`err` for
`Result<T, E>`, and prefix `try` for Result propagation. Imports other than
`std::io` are rejected by the frontend.

Planned host APIs (filesystem, networking, etc.) may return `Result<T, E>`, and
planned optional lookup APIs may return `Option<T>`, but those modules are not
connected yet. No module should be documented as stable until backed by
implementation, conformance tests, generated API docs and target support
evidence.
