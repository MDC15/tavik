---
name: Tavik Development
description: Develop, debug, and verify changes in the Tavik language toolchain (frontend, typed CFG MIR, direct LLVM backend, ownership checker, CLI, C runtime)
---

# Tavik Development Workflow

Use this skill for any feature, bug fix, refactor, or test change in the Tavik
repository.

## Hard constraints

- **Protected root `.md` files**: `README.md`, `README.vi.md`, `AGENTS.md`,
  `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`. Do not
  create, edit, append to, or delete them unless the user explicitly requests
  that exact file/edit in the current task. When permitted, change only the
  requested file/content; do not make unrelated edits. Never bypass the `ask`
  permission through shell commands. Put project knowledge under `.opencode/`;
  update `docs/` only when the task requires it.
- Read `docs/status.md` before claiming any feature works.
- Preserve MIT headers/notices in `tavik/_core/` and
  `LICENSES/MIT-phach-bootstrap.txt`.
- Never silently compile unsupported constructs: raise a diagnostic/toolchain
  error instead.
- Do not delete or weaken tests to make the suite pass.

## 1. Understand the path

Map the change to the real pipeline:

| Area | Files |
|---|---|
| Surface syntax / normalization | `tavik/frontend.py` |
| Lexer/parser/AST | `tavik/_core/lexer.py`, `parser.py`, `ast.py` |
| Type/effect/contract checks | `tavik/_core/checker.py` |
| Ownership/borrow analysis | `tavik/_core/borrow_check.py`, `ownership.py` |
| Typed CFG MIR + verifier | `tavik/mir.py` |
| Direct LLVM IR backend | `tavik/llvm_backend.py` |
| Compiler driver / C fallback | `tavik/compiler.py`, `_core/native.py` |
| Reference interpreter / optional VM | `_core/runtime.py`, `tavik/vm.py` |
| CLI / project manifest | `tavik/cli.py`, `tavik/project.py` |
| Standalone C runtime | `runtime/tavik_runtime.[ch]` |

## 2. Implement a thin, verifiable slice

1. Add the smallest semantic/backend change that satisfies the request.
2. Keep frontend line counts stable for diagnostics.
3. For MIR changes: emit explicit basic blocks/terminators, update
   `verify_module` and `format_mir`, and keep output deterministic.
4. For LLVM changes: generate IR through `llvmlite.ir`, verify with
   `llvmlite.binding.parse_assembly(...).verify()`, and keep `@main` plus
   `tvk_fn_<name>` conventions.
5. For CLI changes: support deterministic text and JSON output where relevant.
6. Add positive and negative tests under `tests/`; language-level tests can use
   `fn test_*()` in `tests/language_test.tvk` or a temporary `.tvk` file.

## 3. Verify before reporting

Run the affected module first, then the full matrix:

```sh
uv sync --locked
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest tests.test_mir_llvm -v
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s tests -v
make examples
make test-runtime
PYTHONDONTWRITEBYTECODE=1 uv run python -m tavik test tests/language_test.tvk
PYTHONDONTWRITEBYTECODE=1 uv run python -m tavik doctor
```

If the C runtime changed, also compile with strict flags:

```sh
clang -std=c11 -Wall -Wextra -Werror -O2 -Iruntime -c runtime/tavik_runtime.c -o /tmp/tvk_runtime.o
```

## 4. Report honestly

- Lead with what changed and exact verification commands/results.
- If a requested feature cannot be implemented without breaking constraints,
  explain the boundary and add a failing diagnostic/test rather than faking it.
- Clean generated `__pycache__`, `build/`, and `dist/` only when asked; keep
  `.venv/` unless the user explicitly asks to remove it.
