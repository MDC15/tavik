"""AOT backends for Tavik.

Default path: Tavik source -> bootstrap AST/checks -> typed CFG MIR -> LLVM IR
(llvmlite) -> LLVM verifier -> Clang optimization/linking -> native executable.

The legacy C bootstrap lowering remains available as ``backend="c"`` for
compatibility and differential testing; it is not the primary architecture.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from .frontend import compile_source
from .mir import MirError, MirModule, format_mir, lower_program, verify_module
from .llvm_backend import LLVMBackendError, compile_llvm, emit_llvm_ir
from ._core.native import emit_c, NativeCompileError


class ToolchainError(RuntimeError):
    pass


def _checked_program(source: str, file: str):
    result = compile_source(source, file)
    errors = [d for d in result.diagnostics if d.severity == "error"]
    if errors:
        raise ToolchainError("; ".join(f"{d.code}: {d.message}" for d in errors))
    return result


def _validated_c(source: str, file: str) -> str:
    result = _checked_program(source, file)
    try:
        return emit_c(result.normalized, file=file)
    except Exception as exc:
        raise ToolchainError(str(exc)) from exc


def lower_to_mir(source: str, *, file: str = "<memory>") -> MirModule:
    result = _checked_program(source, file)
    try:
        return lower_program(result.program, file=file)
    except MirError as exc:
        raise ToolchainError(str(exc)) from exc


def emit_mir(source: str, *, file: str = "<memory>") -> str:
    module = lower_to_mir(source, file=file)
    verify_module(module)
    return format_mir(module)


def emit_llvm(
    source: str,
    *,
    clang: str = "clang",
    optimization: str = "-O2",
    file: str = "<memory>",
    backend: str = "llvm",
) -> str:
    if backend == "c":
        compiler = shutil.which(clang)
        if not compiler:
            raise ToolchainError(f"Clang not found: {clang}. Install LLVM/Clang and retry.")
        c_source = _validated_c(source, file)
        cmd = [compiler, "-x", "c", "-std=c11", optimization, "-S", "-emit-llvm", "-o", "-", "-"]
        proc = subprocess.run(cmd, input=c_source, text=True, capture_output=True)
        if proc.returncode:
            raise ToolchainError(proc.stderr.strip() or "Clang LLVM IR emission failed")
        return proc.stdout
    if backend != "llvm":
        raise ToolchainError(f"unknown backend '{backend}'")
    module = lower_to_mir(source, file=file)
    try:
        return emit_llvm_ir(module)
    except (LLVMBackendError, MirError) as exc:
        raise ToolchainError(str(exc)) from exc


def build_native(
    source: str,
    output: str | Path,
    *,
    clang: str = "clang",
    optimization: str = "-O2",
    target: str | None = None,
    file: str = "<memory>",
    backend: str = "llvm",
) -> Path:
    if backend == "c":
        compiler = shutil.which(clang)
        if not compiler:
            raise ToolchainError(f"Clang not found: {clang}. Install LLVM/Clang and retry.")
        c_source = _validated_c(source, file)
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="tavik-build-") as tmp:
            c_file = Path(tmp) / "module.c"
            c_file.write_text(c_source, encoding="utf-8")
            cmd = [compiler, "-std=c11", optimization, str(c_file), "-lm", "-o", str(output)]
            if target:
                cmd[1:1] = [f"--target={target}"]
            proc = subprocess.run(cmd, text=True, capture_output=True)
            if proc.returncode:
                raise ToolchainError(proc.stderr.strip() or f"Clang exited with status {proc.returncode}")
        return output
    if backend != "llvm":
        raise ToolchainError(f"unknown backend '{backend}'")
    module = lower_to_mir(source, file=file)
    try:
        return compile_llvm(module, output, clang=clang, optimization=optimization, target=target)
    except LLVMBackendError as exc:
        raise ToolchainError(str(exc)) from exc
