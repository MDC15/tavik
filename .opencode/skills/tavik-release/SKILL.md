---
name: Tavik Release
description: Prepare, verify, and publish a Tavik alpha release archive/wheel with checksums and clean-tree checks
---

# Tavik Release Workflow

Use this skill when asked to cut a Tavik release, build distribution artifacts,
or verify a clean-install archive.

## Hard constraints

- **Protected root `.md` files**: `README.md`, `README.vi.md`, `AGENTS.md`,
  `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`. Only
  edit them when the user explicitly requests that exact file/edit in the
  current task; change only the requested file/content and never bypass the
  `ask` permission via shell. Otherwise keep release notes/instructions under
  `.opencode/` or report them in chat. Do not bump versions unless the user
  asked for a release.
- Preserve Apache-2.0 licensing for new code and MIT notices for `tavik/_core/`.

## Release steps

1. Confirm working tree state and version consistency:
   `pyproject.toml`, `tavik/__init__.py`, `tavik.toml`, `uv.lock`.
2. Run verification:
   ```sh
   uv sync --locked
   PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s tests -v
   make examples
   make test-runtime
   PYTHONDONTWRITEBYTECODE=1 uv run python -m tavik test tests/language_test.tvk
   ```
3. Build artifacts:
   ```sh
   rm -rf dist
   uv build
   cd dist && sha256sum tavik_lang-*.tar.gz tavik_lang-*.whl > SHA256SUMS
   sha256sum -c SHA256SUMS
   ```
4. Verify the sdist in a clean directory:
   ```sh
   mkdir -p /tmp/tavik-clean
   tar xzf dist/tavik_lang-*.tar.gz -C /tmp/tavik-clean
   cd /tmp/tavik-clean/tavik_lang-*
   uv sync --locked
   PYTHONDONTWRITEBYTECODE=1 uv run python -m unittest discover -s tests
   make examples
   make test-runtime
   ```
5. Report exact artifact names, checksums, and real test counts. Do not invent
   performance claims; if benchmarks were run, link the raw results from
   `benchmarks/results.json` and note skipped toolchains.
6. Clean generated artifacts only if requested; do not commit `dist/`, `build/`,
   or `__pycache__/` (they are gitignored).
