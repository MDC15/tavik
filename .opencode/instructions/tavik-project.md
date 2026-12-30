# Tavik project instructions

## Protected root Markdown files

Do not create, edit, append to, overwrite, or delete `README.md`, `README.vi.md`,
or any other `.md` file at the project root (`AGENTS.md`, `CHANGELOG.md`,
`CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`) unless the user
explicitly requests that exact file/edit in the current task.

When the user does request an edit, modify only the requested file and only the
requested content; do not make unrelated changes or touch other root `.md`
files. This applies to every tool, including shell commands. Do not try to
bypass the permission rules; protected root `.md` edits are configured with
`effect: ask` so the user must approve them.

Project-specific knowledge, reusable workflows, and agent guidance belong under
`.opencode/`. Existing documentation under `docs/` may only be updated when a
task requires it.

## Project facts

- Tavik 0.2.0-alpha is a statically typed `.tvk` language toolchain.
- Default native path:
  `Tavik source -> normalize -> bootstrap parse/checks -> typed CFG MIR -> LLVM IR (llvmlite) -> LLVM verifier -> Clang optimize/link -> executable`.
- `tavik/_core/` is vendored MIT-licensed bootstrap code. Preserve its MIT
  notices and `LICENSES/MIT-phach-bootstrap.txt`; new Tavik files are Apache-2.0.
- `docs/status.md` is authoritative for what is implemented; do not claim
  unimplemented features work.
- Legacy C backend is selected with `--backend c`; it is not the primary path.
- `runtime/` is a standalone C11 runtime and is not yet implicitly linked into
  generated executables.

## Verification commands

```sh
uv sync --locked
PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s tests -v
make examples
make test-runtime
uv run python -m tavik test tests/language_test.tvk
uv run python -m tavik doctor
```

Use `PYTHONDONTWRITEBYTECODE=1` to avoid regenerating `__pycache__` when cleaning
is desired. Never delete `.venv/` unless the user explicitly asks.

## Engineering constraints

- Unsupported constructs must fail with explicit diagnostics, never be silently
  miscompiled.
- Add both positive and negative tests for semantic changes.
- Preserve source line numbers in `frontend.normalize`.
- Keep CLI JSON schemas deterministic and documented.
- Do not weaken or delete existing tests to get green.
- Report Implemented / Partially implemented / Designed / Blocked honestly with
  actual command output, never invented metrics.
