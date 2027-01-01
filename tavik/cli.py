from __future__ import annotations
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

from . import __version__
from .frontend import compile_source, normalize, FrontendError
from ._core import ast
from ._core.parser import ParseError
from ._core.lexer import LexError
from ._core.runtime import Interpreter, TavikRuntimeError
from .compiler import emit_llvm, emit_mir, build_native, ToolchainError
from .project import (
    ManifestError,
    add_path_dependency,
    load_manifest,
    new_project,
    remove_dependency,
    resolve_project,
    write_lockfile,
)
from .vm import TavikVM, VMCompileError, VMRuntimeError


EXPLANATIONS = {
    "TYPE_MISMATCH_001": "A value of one type is being used where another type is required. Tavik does not implicitly coerce numeric widths.",
    "TYPE_UNKNOWN_001": "A type name is not a known primitive or declared shape type.",
    "NAME_UNDEFINED_001": "An identifier is used before any binding or function with that name is in scope.",
    "NAME_DUPLICATE_001": "Two bindings with the same name were declared in the same lexical scope.",
    "DECL_DUPLICATE_001": "Two top-level declarations share a name; shapes and functions live in one namespace.",
    "EFFECT_MISSING_001": "A function reaches an effectful call but does not declare that effect in its `!{...}` clause.",
    "EFFECT_DEADLINE_001": "A frame-critical function with a tight `within` deadline reaches a blocking effect.",
    "ERROR_MISSING_001": "A function propagates a fallible call via `try` without declaring the failure in `fails`.",
    "ERROR_TRY_REQUIRED_001": "A call to a fallible function must be prefixed with `try` and the enclosing function must declare the failure.",
    "OWNERSHIP_USE_AFTER_MOVE_001": "A non-copy value was moved (for example into an `own` parameter) and is used again on a reachable path.",
    "OWNERSHIP_MOVE_BORROWED_001": "A value is being moved while a reference/borrow of it is still live, or a borrowed parameter is being moved out.",
    "OWNERSHIP_BORROW_ESCAPE_001": "A borrowed parameter is returned from the function; the referenced owner may not outlive the call.",
    "OWNERSHIP_BORROW_ALIAS_001": "Two conflicting borrows of overlapping places exist at the same time; an exclusive borrow excludes every other access.",
    "OWNERSHIP_BORROW_TEMP_001": "A borrowed argument must be a named place, not a temporary expression.",
    "OWNERSHIP_BORROW_MUT_001": "An exclusive borrow (`&mut`/`inout`/`viewmut`) requires a mutable place.",
    "OWNERSHIP_MUTATION_001": "Assignment requires a mutable binding (`var`) or an exclusive mutable parameter (`inout`/`viewmut`).",
    "TYPE_RETURN_MISSING_001": "A non-Unit function has a path that finishes without returning a value.",
    "TYPE_RETURN_001": "A return expression's type does not match the function's declared return type.",
    "CONTRACT_TYPE_001": "A `requires`/`ensures` contract expression must have type Bool.",
    "CALL_ARITY_001": "A call supplies a different number of arguments than the callee declares.",
    "CALL_ARGUMENT_001": "A builtin received an argument of the wrong type or shape.",
    "CALL_ARGUMENT_MISSING_001": "A required named or positional argument was omitted from a call.",
    "CALL_ARGUMENT_STYLE_001": "A call mixes positional and named arguments; use one style consistently.",
    "FIELD_UNKNOWN_001": "A shape or constructor refers to a field that is not declared.",
    "ENUM_EMPTY_001": "An enum declaration must contain at least one variant.",
    "ENUM_VARIANT_DUPLICATE_001": "Two variants in the same enum declaration share a name.",
    "ENUM_VARIANT_ARITY_001": "An enum variant constructor or pattern supplies the wrong number of payload values or bindings.",
    "MATCH_TYPE_001": "The matched value must have an enum type.",
    "MATCH_ENUM_001": "A match pattern names a different enum than the matched value.",
    "MATCH_VARIANT_001": "A match pattern names a variant that the enum does not declare.",
    "MATCH_DUPLICATE_001": "A match statement contains a duplicate variant or wildcard arm.",
    "MATCH_UNREACHABLE_001": "A match arm follows a wildcard and can never run.",
    "MATCH_EMPTY_001": "A match statement must contain at least one arm.",
    "MATCH_BINDING_ARITY_001": "A match pattern binds a different number of payload values than the variant declares.",
    "MATCH_NON_EXHAUSTIVE_001": "A match statement does not cover every enum variant and has no wildcard arm.",
    "TYPE_OPTION_001": "`if let` requires an Option<T> or Result<T, E> value.",
    "ERROR_TRY_RESULT_001": "`try` on a Result requires the enclosing function to return Result<T, E>.",
    "ERROR_TRY_ERROR_001": "The error type propagated by `try` does not match the enclosing function's Result error type.",
    "TYPE_CONDITION_001": "An `if` or `while` condition must have type Bool.",
    "TYPE_BINARY_002": "The operand types are not supported by this binary operator.",
    "TYPE_COMPARE_001": "The two operands cannot be compared with this comparison operator.",
    "OWNERSHIP_LOOP_MOVE_001": "A non-copy value is moved inside a loop and would be unavailable on a later iteration.",
    "OWNERSHIP_PARTIAL_MOVE_001": "A value was partially moved (a field was moved) and is later used as a whole or via the moved field.",
}


def _read(path: str) -> str:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(path)
    return p.read_text(encoding="utf-8")


def _diagnostics(source: str, path: str, as_json: bool = False) -> tuple[int, object | None]:
    try:
        result = compile_source(source, path)
    except (FrontendError, ParseError, LexError) as exc:
        if as_json:
            payload = {"schema": "tavik.diagnostic.v1", "severity": "error", "code": "TVK-PARSE-001", "message": str(exc), "file": path}
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            token = getattr(exc, "token", None)
            suffix = f":{token.line}:{token.column}" if token else ""
            print(f"{path}{suffix}: error TVK-PARSE-001: {exc}", file=sys.stderr)
        return 1, None
    errors = [d for d in result.diagnostics if d.severity == "error"]
    if as_json:
        print(json.dumps({"schema": "tavik.diagnostic.v1", "diagnostics": [d.to_dict() for d in result.diagnostics]}, ensure_ascii=False, indent=2))
    else:
        if not result.diagnostics:
            print(f"OK: {path} passed Tavik 0.1 checks")
        for d in result.diagnostics:
            print(f"{path}:{d.line}:{d.column}: {d.severity} {d.code}: {d.message}")
            for item in d.suggestions:
                print(f"  help: {item.get('description', '')}")
    return (1 if errors else 0), result


def _json_flag(args) -> bool:
    fmt = getattr(args, "format", None)
    return bool(getattr(args, "json", False) or fmt == "json")


def _resolve_source(args) -> str:
    if getattr(args, "file", None):
        return args.file
    manifest = load_manifest(Path(getattr(args, "root", ".")) / "tavik.toml")
    entry = manifest.get("build", {}).get("entry", "src/main.tvk")
    return str(Path(getattr(args, "root", ".")) / entry)


def cmd_check(args):
    path = _resolve_source(args)
    return _diagnostics(_read(path), path, _json_flag(args))[0]


def cmd_run(args):
    source = _read(args.file)
    status, result = _diagnostics(source, args.file, False)
    if status or result is None:
        return status
    if args.engine == "vm":
        try:
            value = TavikVM(result.program).run(args.entry)
        except (VMCompileError, VMRuntimeError) as exc:
            print(f"tavik vm: {exc}", file=sys.stderr)
            return 1
    else:
        try:
            value = Interpreter(result.program).run(args.entry)
        except TavikRuntimeError as exc:
            print(f"tavik runtime: {exc}", file=sys.stderr)
            return 1
    if args.show_result and value is not None:
        print(value)
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def _optimization_for(profile: str | None, opt: str | None) -> str:
    if opt:
        return opt
    if profile == "debug":
        return "-O0"
    return "-O2"


def cmd_build(args):
    if args.file is None:
        return cmd_project_build(argparse.Namespace(
            root=".",
            clang=args.clang,
            target=args.target,
            opt=args.opt,
            backend=args.backend,
            profile=getattr(args, "profile", None),
            force=getattr(args, "force", False),
        ))
    source = _read(args.file)
    try:
        output = args.output or str(Path("build") / Path(args.file).stem)
        out = build_native(
            source,
            output,
            clang=args.clang,
            optimization=_optimization_for(getattr(args, "profile", None), args.opt),
            target=args.target,
            file=args.file,
            backend=args.backend,
        )
        print(f"built {out}")
        return 0
    except ToolchainError as exc:
        print(f"tavik build: {exc}", file=sys.stderr)
        return 1


def cmd_llvm(args):
    try:
        ir = emit_llvm(_read(args.file), clang=args.clang, optimization=args.opt, file=args.file, backend=args.backend)
    except ToolchainError as exc:
        print(f"tavik emit-llvm: {exc}", file=sys.stderr)
        return 1
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(ir, encoding="utf-8")
    else:
        print(ir, end="")
    return 0


def cmd_emit(args):
    try:
        source = _read(args.file)
        if args.kind == "mir":
            text = emit_mir(source, file=args.file)
        else:
            text = emit_llvm(source, clang=args.clang, optimization=args.opt, file=args.file, backend=args.backend)
    except ToolchainError as exc:
        print(f"tavik emit: {exc}", file=sys.stderr)
        return 1
    if args.output:
        Path(args.output).parent.mkdir(parents=True, exist_ok=True)
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


def cmd_fmt(args):
    path = Path(args.file)
    source = _read(args.file)
    status, _ = _diagnostics(source, args.file, False)
    if status:
        return status
    # Conservative formatter: normalize trailing whitespace and final newline.
    formatted = "\n".join(line.rstrip() for line in source.splitlines()).rstrip() + "\n"
    if args.check:
        if source != formatted:
            print(f"{args.file}: formatting differs", file=sys.stderr)
            return 1
        print(f"OK: {args.file} is formatted")
        return 0
    path.write_text(formatted, encoding="utf-8")
    return 0


def cmd_lint(args):
    source = _read(args.file)
    warnings: list[dict] = []
    for lineno, line in enumerate(source.splitlines(), 1):
        if line.rstrip(" \t") != line:
            warnings.append({"code": "STYLE_TRAILING_WHITESPACE", "severity": "warning", "line": lineno,
                             "column": len(line.rstrip(" \t")) + 1, "message": "trailing whitespace"})
    if not source.endswith("\n"):
        warnings.append({"code": "STYLE_FINAL_NEWLINE", "severity": "warning", "line": len(source.splitlines()) or 1,
                         "column": 1, "message": "file should end with a newline"})
    if _json_flag(args):
        diagnostics: list[dict] = []
        try:
            result = compile_source(source, args.file)
            diagnostics = [d.to_dict() for d in result.diagnostics]
        except (FrontendError, ParseError, LexError) as exc:
            diagnostics = [{"code": "TVK-PARSE-001", "severity": "error", "message": str(exc)}]
        print(json.dumps({"schema": "tavik.lint.v1", "diagnostics": diagnostics, "warnings": warnings},
                         ensure_ascii=False, indent=2))
        return 1 if any(d.get("severity") == "error" for d in diagnostics) else 0
    status, result = _diagnostics(source, args.file, False)
    if status or result is None:
        return status
    for w in warnings:
        print(f"{args.file}:{w['line']}:{w['column']}: warning {w['code']}: {w['message']}")
    return 0


def cmd_test(args):
    files = list(args.files)
    if not files:
        root = Path.cwd()
        files = [str(p) for p in sorted(root.glob("tests/**/*.tvk"))]
    if not files:
        print("tavik test: no .tvk test files found (pass FILE... or create tests/**/*.tvk)", file=sys.stderr)
        return 2
    results: list[dict] = []
    any_failed = False
    for file in files:
        try:
            source = _read(file)
            checked = compile_source(source, file)
        except (FileNotFoundError, UnicodeDecodeError, FrontendError, ParseError, LexError) as exc:
            any_failed = True
            results.append({"file": file, "test": "<parse>", "status": "fail", "output": "", "error": str(exc)})
            continue
        errors = [d for d in checked.diagnostics if d.severity == "error"]
        if errors:
            any_failed = True
            for d in errors:
                results.append({"file": file, "test": "<check>", "status": "fail", "output": "",
                                "error": f"{d.code}: {d.message}", "line": d.line, "column": d.column})
            continue
        tests = [d for d in checked.program.declarations
                 if isinstance(d, ast.FunctionDecl) and d.name.startswith("test_")]
        if not tests:
            results.append({"file": file, "test": "<none>", "status": "skip", "output": "", "error": ""})
            continue
        for decl in tests:
            if decl.params or decl.return_type not in {"Unit", "Bool"}:
                any_failed = True
                results.append({"file": file, "test": decl.name, "status": "fail", "output": "",
                                "error": "test function must take no parameters and return Unit or Bool"})
                continue
            output: list[str] = []
            try:
                value = Interpreter(checked.program, output=output.append).run(decl.name)
                if decl.return_type == "Bool" and value is False:
                    raise TavikRuntimeError("test returned false")
                results.append({"file": file, "test": decl.name, "status": "pass", "output": "\n".join(output), "error": ""})
            except Exception as exc:
                any_failed = True
                results.append({"file": file, "test": decl.name, "status": "fail", "output": "\n".join(output), "error": str(exc)})
    if getattr(args, "format", "text") == "json":
        print(json.dumps({"schema": "tavik.test.v1", "status": "fail" if any_failed else "pass", "results": results}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            if item["status"] == "pass":
                print(f"ok {item['file']}::{item['test']}")
            elif item["status"] == "skip":
                print(f"skip {item['file']} (no test_* functions)")
            else:
                print(f"FAIL {item['file']}::{item['test']}: {item['error']}")
                if item["output"]:
                    print(f"  output: {item['output']}")
        passed = sum(1 for r in results if r["status"] == "pass")
        failed = sum(1 for r in results if r["status"] == "fail")
        print(f"{passed} passed, {failed} failed")
    return 1 if any_failed else 0


def cmd_lsp(_args):
    from .lsp import serve
    return serve(sys.stdin.buffer, sys.stdout.buffer)


def cmd_doctor(_args):
    print(f"Tavik {__version__} | language {__import__('tavik').LANGUAGE_VERSION}")
    for tool in ("clang", "uv"):
        print(f"{tool}: {shutil.which(tool) or 'not found'}")
    if shutil.which("clang"):
        import subprocess
        p = subprocess.run(["clang", "--version"], text=True, capture_output=True)
        print((p.stdout or p.stderr).splitlines()[0])
    try:
        import llvmlite
        print(f"llvmlite: {llvmlite.__version__}")
    except Exception:
        print("llvmlite: not available")
    print("backend: direct MIR -> LLVM IR -> Clang/LLVM AOT")
    print("reference interpreter: available")
    print("bytecode VM: experimental scalar stack VM available (--engine vm)")
    return 0 if shutil.which("clang") else 3


def cmd_init(args):
    try:
        new_project(args.name, args.path)
        print(f"created Tavik project '{args.name}' at {args.path}")
        return 0
    except ManifestError as exc:
        print(f"tavik init: {exc}", file=sys.stderr)
        return 2


def _build_fingerprint(source: str, src: Path, packages: dict, options: dict) -> str:
    digest = hashlib.sha256()
    digest.update(source.encode("utf-8"))
    for name in sorted(packages):
        package = packages[name]
        digest.update(name.encode("utf-8"))
        digest.update(package.version.encode("utf-8"))
        digest.update((package.root / "tavik.toml").read_bytes())
        for source_file in sorted(package.root.rglob("*.tvk")):
            digest.update(str(source_file.relative_to(package.root)).encode("utf-8"))
            digest.update(source_file.read_bytes())
    digest.update(json.dumps(options, sort_keys=True).encode("utf-8"))
    digest.update(str(src.resolve()).encode("utf-8"))
    return digest.hexdigest()


def cmd_project_build(args):
    root = Path(getattr(args, "root", "."))
    try:
        packages, lock_path, _lock_changed = write_lockfile(root)
        manifest = load_manifest(root / "tavik.toml")
    except ManifestError as exc:
        print(f"tavik: {exc}", file=sys.stderr)
        return 2
    pkg = manifest["package"]
    build = manifest.get("build", {})
    src = root / build.get("entry", "src/main.tvk")
    output = root / "build" / pkg["name"]
    profile = getattr(args, "profile", None)
    optimization = profile or build.get("optimization", "debug")
    opt = _optimization_for(profile, args.opt) if profile or args.opt else ("-O0" if optimization == "debug" else "-O2")
    backend = getattr(args, "backend", "llvm")
    target = getattr(args, "target", None)
    try:
        source = _read(str(src))
    except FileNotFoundError as exc:
        print(f"tavik: file not found: {exc}", file=sys.stderr)
        return 2
    fingerprint = _build_fingerprint(
        source,
        src,
        packages,
        {
            "compiler": __version__,
            "optimization": opt,
            "backend": backend,
            "target": target or "host",
        },
    )
    state_path = root / ".tavik" / "build-state.json"
    state: dict = {"schema": 1, "builds": {}}
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("builds"), dict):
                state = loaded
        except (json.JSONDecodeError, OSError):
            pass
    build_key = f"{pkg['name']}:{backend}:{target or 'host'}:{opt}"
    if not getattr(args, "force", False) and output.is_file() and state["builds"].get(build_key) == fingerprint:
        print(f"built package {pkg['name']} {pkg['version']}: {output} (cached)")
        return 0
    try:
        built = build_native(
            source,
            output,
            clang=args.clang,
            optimization=opt,
            target=target,
            file=str(src),
            backend=backend,
        )
    except ToolchainError as exc:
        print(f"tavik build: {exc}", file=sys.stderr)
        return 1
    state["builds"][build_key] = fingerprint
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"built package {pkg['name']} {pkg['version']}: {built}")
    return 0


def cmd_pkg_tree(args):
    manifest_path = Path(args.manifest)
    root = manifest_path.parent if manifest_path.name == "tavik.toml" else Path(".")
    try:
        packages = resolve_project(root)
        manifest = load_manifest(root / "tavik.toml")
    except ManifestError as exc:
        print(f"tavik pkg: {exc}", file=sys.stderr)
        return 2
    root_name = manifest["package"]["name"]

    def render(package, prefix: str, connector: str) -> None:
        suffix = "" if package.name == root_name else f" ({package.source})"
        print(f"{prefix}{connector}{package.name} v{package.version}{suffix}")
        children = [packages[name] for name in package.dependencies]
        for index, child in enumerate(children):
            last = index == len(children) - 1
            render(child, prefix + ("    " if last else "│   "), "└── " if last else "├── ")

    render(packages[root_name], "", "")
    if not packages[root_name].dependencies:
        print("└── (no external dependencies)")
    return 0


def cmd_pkg_resolve(args):
    root = Path(args.root)
    try:
        packages, lock_path, changed = write_lockfile(root)
    except ManifestError as exc:
        print(f"tavik pkg: {exc}", file=sys.stderr)
        return 2
    status = "wrote" if changed else "up to date:"
    print(f"resolved {len(packages)} package(s); {status} {lock_path}")
    return 0


def cmd_pkg_add(args):
    root = Path(args.root)
    try:
        manifest_path = add_path_dependency(root, args.name, args.path, args.version)
        packages, lock_path, _changed = write_lockfile(root)
    except ManifestError as exc:
        print(f"tavik pkg: {exc}", file=sys.stderr)
        return 2
    print(f"added dependency '{args.name}' to {manifest_path} ({len(packages)} package(s), {lock_path})")
    return 0


def cmd_pkg_remove(args):
    root = Path(args.root)
    try:
        manifest_path = remove_dependency(root, args.name)
        packages, lock_path, _changed = write_lockfile(root)
    except ManifestError as exc:
        print(f"tavik pkg: {exc}", file=sys.stderr)
        return 2
    print(f"removed dependency '{args.name}' from {manifest_path} ({len(packages)} package(s), {lock_path})")
    return 0


def cmd_explain(args):
    code = args.code.upper()
    text = EXPLANATIONS.get(code)
    if text is None:
        print(f"tavik explain: no explanation for code '{args.code}'", file=sys.stderr)
        return 2
    print(f"{code}: {text}")
    return 0


def cmd_clean(args):
    root = Path(args.root)
    removed: list[str] = []
    for rel in ("build", ".tavik"):
        target = root / rel
        if target.exists() and target.is_dir():
            shutil.rmtree(target)
            removed.append(str(target))
    if removed:
        for item in removed:
            print(f"removed {item}")
    else:
        print("nothing to clean")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="tavik", description="Tavik native language toolchain")
    p.add_argument("--version", action="version", version=f"tavik {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    q = sub.add_parser("check", help="parse and type/effect check a .tvk file or project")
    q.add_argument("file", nargs="?")
    q.add_argument("--json", action="store_true")
    q.add_argument("--format", choices=["text", "json"], default="text")
    q.add_argument("--root", default=".")
    q.set_defaults(func=cmd_check)
    q = sub.add_parser("run", help="run a program in the reference interpreter or optional bytecode VM")
    q.add_argument("file"); q.add_argument("--entry", default="main"); q.add_argument("--engine", choices=["interpreter", "vm"], default="interpreter"); q.add_argument("--show-result", action="store_true"); q.set_defaults(func=cmd_run)
    q = sub.add_parser("build", help="compile a .tvk source file or project to a native executable")
    q.add_argument("file", nargs="?"); q.add_argument("-o", "--output"); q.add_argument("--clang", default="clang"); q.add_argument("--opt", choices=["-O0", "-O1", "-O2", "-O3"]); q.add_argument("--target"); q.add_argument("--backend", choices=["llvm", "c"], default="llvm"); q.add_argument("--profile", choices=["debug", "release"]); q.add_argument("--force", action="store_true"); q.set_defaults(func=cmd_build)
    q = sub.add_parser("emit-llvm", help="emit LLVM IR for the supported source subset")
    q.add_argument("file"); q.add_argument("-o", "--output"); q.add_argument("--clang", default="clang"); q.add_argument("--opt", choices=["-O0", "-O1", "-O2", "-O3"], default="-O2"); q.add_argument("--backend", choices=["llvm", "c"], default="llvm"); q.set_defaults(func=cmd_llvm)
    q = sub.add_parser("emit", help="emit intermediate output (llvm or mir)")
    q.add_argument("kind", choices=["llvm", "mir"])
    q.add_argument("file"); q.add_argument("-o", "--output"); q.add_argument("--clang", default="clang"); q.add_argument("--opt", choices=["-O0", "-O1", "-O2", "-O3"], default="-O2"); q.add_argument("--backend", choices=["llvm", "c"], default="llvm"); q.set_defaults(func=cmd_emit)
    q = sub.add_parser("fmt", help="conservative whitespace formatter")
    q.add_argument("file"); q.add_argument("--check", action="store_true"); q.set_defaults(func=cmd_fmt)
    q = sub.add_parser("lint", help="run checks plus conservative source hygiene lints")
    q.add_argument("file"); q.add_argument("--json", action="store_true"); q.add_argument("--format", choices=["text", "json"], default="text"); q.set_defaults(func=cmd_lint)
    q = sub.add_parser("test", help="run test_* functions with the reference interpreter")
    q.add_argument("files", nargs="*"); q.add_argument("--format", choices=["text", "json"], default="text"); q.set_defaults(func=cmd_test)
    q = sub.add_parser("lsp", help="run the Tavik language server over stdio")
    q.add_argument("--stdio", action="store_true", help="use stdio transport (default)")
    q.set_defaults(func=cmd_lsp)
    q = sub.add_parser("doctor", help="inspect local compiler toolchain")
    q.set_defaults(func=cmd_doctor)
    q = sub.add_parser("init", aliases=["new"], help="create a new Tavik project")
    q.add_argument("name"); q.add_argument("--path", default="."); q.set_defaults(func=cmd_init)
    q = sub.add_parser("pkg", help="package manifest and local dependency commands")
    pkgsub = q.add_subparsers(dest="pkg_command", required=True)
    t = pkgsub.add_parser("tree"); t.add_argument("--manifest", default="tavik.toml"); t.set_defaults(func=cmd_pkg_tree)
    r = pkgsub.add_parser("resolve"); r.add_argument("--root", default="."); r.set_defaults(func=cmd_pkg_resolve)
    a = pkgsub.add_parser("add"); a.add_argument("name"); a.add_argument("--path", required=True); a.add_argument("--version"); a.add_argument("--root", default="."); a.set_defaults(func=cmd_pkg_add)
    rm = pkgsub.add_parser("remove"); rm.add_argument("name"); rm.add_argument("--root", default="."); rm.set_defaults(func=cmd_pkg_remove)
    q = sub.add_parser("project-build", help="build the package in tavik.toml")
    q.add_argument("--root", default="."); q.add_argument("--clang", default="clang"); q.add_argument("--target"); q.add_argument("--opt", choices=["-O0", "-O1", "-O2", "-O3"]); q.add_argument("--backend", choices=["llvm", "c"], default="llvm"); q.add_argument("--profile", choices=["debug", "release"]); q.add_argument("--force", action="store_true"); q.set_defaults(func=cmd_project_build)
    q = sub.add_parser("explain", help="explain a diagnostic code")
    q.add_argument("code"); q.set_defaults(func=cmd_explain)
    q = sub.add_parser("clean", help="remove project build artifacts (build/, .tavik/)")
    q.add_argument("--root", default="."); q.set_defaults(func=cmd_clean)
    args = p.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"tavik: file not found: {exc}", file=sys.stderr); return 2
    except UnicodeDecodeError as exc:
        print(f"tavik: source must be UTF-8: {exc}", file=sys.stderr); return 2
    except (FrontendError, ParseError, LexError) as exc:
        print(f"tavik: {exc}", file=sys.stderr); return 1
    except ManifestError as exc:
        print(f"tavik: {exc}", file=sys.stderr); return 2
    except Exception as exc:
        print(f"tavik internal error: {exc}", file=sys.stderr); return 4
