# Benchmark results (local, verbatim)

Workload: while loop 2000000 iterations, sum i, print sum; median of 5 runs where applicable.
Environment: Linux-6.18.58.1-microsoft-standard-WSL2-x86_64-with-glibc2.43 (x86_64), Python 3.11.18, CPUs 16.

| Toolchain | Compile (s) | Run median (s) | Binary bytes | Output | Status |
|---|---:|---:|---:|---|---|
| tavik-interpreter | - | 9.88266 | - | 1999999000000 | ok |
| tavik-vm | - | 5.57633 | - | 1999999000000 | ok |
| tavik-llvm-aot | 0.8498 | 0.000704 | 15912 | 1999999000000 | ok |
| tavik-c-bootstrap | 0.8408 | 0.001014 | 15944 | 1999999000000 | ok |
| c-clang-O2 | 0.1645 | 0.001075 | 15912 | 1999999000000 | ok |
| c++-g++-O2 | 0.6001 | 0.001327 | 16304 | 1999999000000 | ok |
| rustc-O | 0.5629 | 0.001341 | 4505680 | 1999999000000 | ok |
| zig-ReleaseFast | - | - | - | - | skipped: Command '['zig', 'build-exe', '/tmp/tavik-bench-kjjy0w5x/bench.zig', '-O', 'ReleaseFast', '-femit-bin=/tmp/tavik-bench-kjjy0w5x/bench_zig']' returned non-zero exit status 1. |
