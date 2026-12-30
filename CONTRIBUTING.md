# Contributing

1. Open an issue for language semantics or ABI changes; submit an RFC for
   breaking syntax, ownership, runtime, package or ABI changes.
2. Keep the executable-subset status synchronized with tests and docs
   (`docs/status.md`, `docs/spec/language.md`).
3. Add positive and negative tests for every semantic change. For language
   behavior, prefer adding both `unittest` coverage in `tests/` and, where
   relevant, `tavik test`-compatible `fn test_*()` checks.
4. Run `uv sync --locked`, `uv run python -m unittest discover -s tests -v`,
   `make examples`, `make test-runtime`, and
   `uv run python -m tavik test tests/language_test.tvk` before a pull request.
5. Do not claim a target/backend is supported without CI evidence.
6. Preserve the license notice for any code under `tavik/_core/`.

New Tavik contributions are Apache-2.0. Changes to vendored MIT bootstrap
files must retain the MIT terms and notices.
