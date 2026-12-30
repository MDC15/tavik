#!/usr/bin/env python3
"""Run an actual local benchmark and write raw results as JSON/Markdown.

This is a small, reproducible sanity benchmark (not a claim of general
performance superiority). It only records toolchains actually present in the
environment; missing compilers are reported as skipped.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N = 2_000_000
RUNS = 5

TAVIK_SRC = f"""import std::io

fn main() -> i32 !{{io}} {{
    var i: i32 = 0
    var sum: i32 = 0
    while i < {N} {{
        sum += i
        i += 1
    }}
    io::println(sum)
    return 0
}}
"""

C_SRC = f"""#include <stdio.h>
#include <stdint.h>
int main(void) {{
    int64_t i = 0, sum = 0;
    while (i < {N}) {{ sum += i; i += 1; }}
    printf("%lld\\n", (long long)sum);
    return 0;
}}
"""

CPP_SRC = f"""#include <iostream>
#include <cstdint>
int main() {{
    std::int64_t i = 0, sum = 0;
    while (i < {N}) {{ sum += i; i += 1; }}
    std::cout << sum << '\\n';
    return 0;
}}
"""

RUST_SRC = f"""fn main() {{
    let mut i: i64 = 0;
    let mut sum: i64 = 0;
    while i < {N} {{ sum += i; i += 1; }}
    println!("{{}}", sum);
}}
"""

ZIG_SRC = f"""const std = @import("std");
pub fn main() !void {{
    var i: i64 = 0;
    var sum: i64 = 0;
    while (i < {N}) : (i += 1) {{ sum += i; }}
    const stdout = std.fs.File.stdout().deprecatedWriter();
    try stdout.print("{{}}\\n", .{{sum}});
}}
"""


def timed_run(cmd: list[str], cwd: Path, input_text: str | None = None, runs: int = 1) -> tuple[float, str]:
    times = []
    output = ""
    for _ in range(runs):
        start = time.perf_counter()
        proc = subprocess.run(cmd, cwd=cwd, input=input_text, text=True, capture_output=True, check=True)
        elapsed = time.perf_counter() - start
        times.append(elapsed)
        output = proc.stdout.strip()
    return statistics.median(times), output


def measure(label: str, compile_cmd: list[str], exe: Path, cwd: Path, input_text: str | None = None) -> dict:
    try:
        compile_time, _ = timed_run(compile_cmd, cwd, input_text=input_text, runs=1)
    except Exception as exc:
        return {"toolchain": label, "status": "skipped", "reason": str(exc)}
    runtime, output = timed_run([str(exe)], cwd, runs=RUNS)
    size = exe.stat().st_size
    return {
        "toolchain": label,
        "status": "ok",
        "compile_seconds": round(compile_time, 4),
        "run_seconds_median": round(runtime, 6),
        "binary_bytes": size,
        "output": output,
    }


def main() -> int:
    results = {
        "workload": f"while loop {N} iterations, sum i, print sum",
        "runs": RUNS,
        "environment": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
        },
        "results": [],
    }
    with tempfile.TemporaryDirectory(prefix="tavik-bench-") as td:
        tmp = Path(td)
        tfile = tmp / "bench.tvk"
        tfile.write_text(TAVIK_SRC, encoding="utf-8")
        # Interpreter and VM timing (no compile time).
        interp_out: list[str] = []
        try:
            from tavik.frontend import compile_source
            from tavik._core.runtime import Interpreter
            from tavik.vm import TavikVM

            checked = compile_source(TAVIK_SRC, "bench.tvk")
            source_program = checked.program
            start = time.perf_counter()
            Interpreter(source_program, output=interp_out.append).run()
            interp_time = time.perf_counter() - start
            results["results"].append({
                "toolchain": "tavik-interpreter",
                "status": "ok",
                "compile_seconds": None,
                "run_seconds_median": round(interp_time, 6),
                "binary_bytes": None,
                "output": "\\n".join(interp_out),
            })
            vm_out: list[object] = []
            start = time.perf_counter()
            TavikVM(source_program, output=vm_out.append).run()
            vm_time = time.perf_counter() - start
            results["results"].append({
                "toolchain": "tavik-vm",
                "status": "ok",
                "compile_seconds": None,
                "run_seconds_median": round(vm_time, 6),
                "binary_bytes": None,
                "output": "\\n".join(str(v) for v in vm_out),
            })
        except Exception as exc:
            results["results"].append({"toolchain": "tavik-interpreter/vm", "status": "skipped", "reason": str(exc)})

        # Tavik native LLVM and legacy C backend.
        for backend, label in (("llvm", "tavik-llvm-aot"), ("c", "tavik-c-bootstrap")):
            exe = tmp / f"tavik_{backend}"
            results["results"].append(measure(
                label,
                [sys.executable, "-m", "tavik", "build", str(tfile), "-o", str(exe), "--backend", backend],
                exe, ROOT,
            ))

        if shutil.which("clang"):
            cfile = tmp / "bench.c"
            cfile.write_text(C_SRC)
            exe = tmp / "bench_c"
            results["results"].append(measure("c-clang-O2", ["clang", "-O2", str(cfile), "-o", str(exe)], exe, tmp))
        if shutil.which("g++"):
            cpp = tmp / "bench.cpp"
            cpp.write_text(CPP_SRC)
            exe = tmp / "bench_cpp"
            results["results"].append(measure("c++-g++-O2", ["g++", "-O2", str(cpp), "-o", str(exe)], exe, tmp))
        if shutil.which("rustc"):
            rs = tmp / "bench.rs"
            rs.write_text(RUST_SRC)
            exe = tmp / "bench_rs"
            results["results"].append(measure("rustc-O", ["rustc", "-O", str(rs), "-o", str(exe)], exe, tmp))
        if shutil.which("zig"):
            z = tmp / "bench.zig"
            z.write_text(ZIG_SRC)
            exe = tmp / "bench_zig"
            results["results"].append(measure("zig-ReleaseFast", ["zig", "build-exe", str(z), "-O", "ReleaseFast", f"-femit-bin={exe}"], exe, tmp))

    out_dir = ROOT / "benchmarks"
    (out_dir / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    lines = ["# Benchmark results (local, verbatim)", "",
             f"Workload: {results['workload']}; median of {RUNS} runs where applicable.",
             f"Environment: {results['environment']['platform']} ({results['environment']['machine']}), "
             f"Python {results['environment']['python']}, CPUs {results['environment']['cpu_count']}.", "",
             "| Toolchain | Compile (s) | Run median (s) | Binary bytes | Output | Status |",
             "|---|---:|---:|---:|---|---|"]
    for item in results["results"]:
        if item["status"] != "ok":
            lines.append(f"| {item['toolchain']} | - | - | - | - | skipped: {item.get('reason')} |")
            continue
        lines.append(
            f"| {item['toolchain']} | {item.get('compile_seconds') if item.get('compile_seconds') is not None else '-'} | "
            f"{item['run_seconds_median']} | {item.get('binary_bytes') if item.get('binary_bytes') is not None else '-'} | "
            f"{item.get('output')} | ok |"
        )
    (out_dir / "RESULTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
