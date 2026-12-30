# Compiler and backend architecture

The compiler driver is Python, installed as a normal `uv` package. It
normalizes Tavik syntax into a bootstrap AST, runs parser/type/effect checks,
lowers the checked AST to a typed CFG MIR (`tavik/mir.py`), and then lowers MIR
to LLVM IR directly with `llvmlite` (`tavik/llvm_backend.py`). The LLVM module
is verified by LLVM's verifier before Clang optimizes and links it into a native
executable (`tavik build`) or emits LLVM IR (`tavik emit llvm`).

The legacy C bootstrap lowering (`tavik/_core/native.py`) remains available via
`--backend c` for compatibility and differential testing. It is not the primary
architecture and is not required for LLVM output.

AOT is the supported native execution path. The tree interpreter exists for
quick feedback and tests. An optional stack bytecode VM can execute the scalar
subset; its bytecode is private, unstable, and not a security sandbox.
LLVM version, target triple, linker, SDK and sysroot are toolchain dependencies;
only the generated application is expected to be free of LLVM runtime linkage.

Current MIR has explicit basic blocks, typed locals, branches/jumps/returns,
arithmetic/comparison operations, direct calls, builtins, struct construction
and field access, `Option<T>` (`some`/`none`/`is_some`/`unwrap` plus `if let`
control flow), asserts, and contract checks. `Result`/fallible calls,
borrowed-parameter lowering, deadlines and async are rejected with explicit
diagnostics until their semantics and backends are implemented.
