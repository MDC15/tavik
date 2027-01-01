# Compiler and backend architecture

The compiler driver is Python, installed as a normal `uv` package. It
normalizes Tavik syntax into a bootstrap AST, resolves local modules and
desugars traits, runs parser/type/effect/ownership checks, monomorphizes
concrete generic instantiations, lowers the checked AST to a typed CFG MIR
(`tavik/mir.py`), and then lowers MIR to LLVM IR directly with `llvmlite`
(`tavik/llvm_backend.py`). The LLVM module is verified by LLVM's verifier
before Clang optimizes and links it into a native executable (`tavik build`) or
emits LLVM IR (`tavik emit llvm`).

The legacy C bootstrap lowering (`tavik/_core/native.py`) remains available via
`--backend c` for compatibility and differential testing. It is not the primary
architecture and is not required for LLVM output.

AOT is the supported native execution path. The tree interpreter exists for
quick feedback and tests. An optional stack bytecode VM can execute the scalar
subset; its bytecode is private, unstable, and not a security sandbox.
LLVM version, target triple, linker, SDK and sysroot are toolchain dependencies;
only the generated application is expected to be free of LLVM runtime linkage.

Front-end passes:

- `tavik/modules.py` resolves local relative module imports, flattens them into
  one program with mangled names, checks `pub` visibility and maps diagnostics
  back to original files/lines. `tavik/frontend.py` handles standard-library
  import recognition/normalization and surface syntax.
- `tavik/traits.py` desugars `impl` methods into mangled top-level functions.
- `tavik/monomorphize.py` clones generic functions/structs/enums for concrete
  instantiations and resolves static trait dispatch for MIR/LLVM.
- `tavik/_core/borrow_check.py` runs the CFG ownership/borrow analysis,
  including call-boundary and return-escape rules.

Current MIR has explicit basic blocks, typed locals, branches/jumps/returns,
arithmetic/comparison operations, direct calls (including borrowed-call place
metadata), builtins, struct construction and field access, tuples, extended
pattern matching (literals, tuple extraction, nested constructors, enum tags
and guards), `Option<T>` (`some`/`none`/`is_some`/`unwrap`/equality plus
`if let` control flow), `Result<T, E>` (`ok`/`err`/`is_ok`/`unwrap_ok`/
`unwrap_err` plus `try` error-return CFG and `if let` control flow), enums
(construct/tag/payload extraction for exhaustive `match`), asserts, and
contract checks. MIR verification checks block targets, operand definitions and
terminator/return consistency before a backend sees the module.

Direct LLVM lowering implements these scalar/aggregate operations with private
tagged/flattened layouts, monomorphized concrete generic functions/types,
static trait dispatch, borrowed parameters as pointers to caller places,
Option printing/equality helpers, and scalar/string/math builtins
(`string::*`, `math::*`, `Text +`/comparison) via libc/`libm` calls. Declared
`fails`/host-capability fallible calls, deadlines, async, recursive enum
layouts, enum/Result printing or equality, generic impls/trait objects, and
borrowed parameters in the legacy C backend are rejected with explicit
diagnostics until implemented. The legacy `--backend c` path supports Option
lowerings for supported scalar/Text/nested payloads but rejects enums, Result,
generics, borrowed modes and the new stdlib string/math builtins.
