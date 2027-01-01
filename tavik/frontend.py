"""Tavik 0.1 surface-syntax adapter to the bootstrap semantic core.

This module intentionally accepts a documented executable subset. It preserves
line counts while normalizing syntax; diagnostics point to the original line
numbers, though columns after a transformed function signature may differ.
"""
from __future__ import annotations
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ._core import ast
from ._core.parser import parse as parse_core, ParseError
from ._core.lexer import LexError
from ._core.checker import check_program
from ._core.borrow_check import check_borrows

TYPE_MAP = {
    "i32": "Int", "i64": "Int", "int": "Int",
    "f64": "Float", "float": "Float",
    "String": "Text", "str": "Text", "string": "Text",
    "bool": "Bool", "void": "Unit",
}

@dataclass
class FrontendResult:
    source: str
    normalized: str
    program: ast.Program
    diagnostics: list[Any]

class FrontendError(Exception):
    pass

def _split_type_args(text: str) -> list[str]:
    """Split a comma-separated type argument list at top-level commas."""
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]

_ATOM_TYPE = r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?"


def _type_pattern(depth: int) -> str:
    if depth <= 0:
        return _ATOM_TYPE
    inner = _type_pattern(depth - 1)
    return _ATOM_TYPE + r"(?:\s*<\s*" + inner + r"(?:\s*,\s*" + inner + r")*\s*>)?"


_TYPE_TOKEN = _type_pattern(4)


def _map_type(typ: str) -> str:
    value = typ.strip()
    if value.startswith("&mut "):
        value = value[5:].strip()
    elif value.startswith("&"):
        value = value[1:].strip()
    generic = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*<\s*(.*?)\s*>", value)
    if generic:
        name = TYPE_MAP.get(generic.group(1), generic.group(1))
        args = ", ".join(_map_type(part) for part in _split_type_args(generic.group(2)))
        return f"{name}<{args}>"
    return TYPE_MAP.get(value, value)

def _map_code_segments(text: str, transform) -> str:
    """Apply a rewrite only to code segments outside strings and comments."""
    out: list[str] = []
    start = 0
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch == '"':
            if start < i:
                out.append(transform(text[start:i]))
            j = i + 1
            escaped = False
            while j < length:
                current = text[j]
                if escaped:
                    escaped = False
                elif current == "\\":
                    escaped = True
                elif current == '"':
                    j += 1
                    break
                j += 1
            out.append(text[i:j])
            i = j
            start = i
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "/":
            if start < i:
                out.append(transform(text[start:i]))
            end = text.find("\n", i)
            if end < 0:
                out.append(text[i:])
                i = length
                start = i
                break
            out.append(text[i:end])
            i = end
            start = i
            continue
        i += 1
    if start < length:
        out.append(transform(text[start:]))
    return "".join(out)


def _normalize_path_separators(text: str) -> str:
    """Replace `::` with `.` outside strings and line comments, preserving lines."""
    return _map_code_segments(text, lambda code: code.replace("::", "."))


def normalize(source: str) -> str:
    """Translate the Tavik core syntax into bootstrap-parser syntax."""
    if re.search(r"(?m)^\s*async\s+fn\b", source):
        raise FrontendError("async functions are not implemented in Tavik 0.1")
    lines = source.splitlines(keepends=True)
    # std::io is the only implemented import in 0.1; reject planned modules
    # rather than pretending they are linked or available.
    stripped = []
    for line in lines:
        import_match = re.match(r"^\s*import\s+([^\s;]+)", line)
        if import_match:
            module = import_match.group(1)
            if module not in {"std::io", "std.io", "std::string", "std.string", "std::math", "std.math"}:
                raise FrontendError(f"module '{module}' is not implemented in Tavik 0.1")
            stripped.append("\n" if line.endswith("\n") else "")
        else:
            stripped.append(line)
    text = "".join(stripped)

    def rewrite_io(code: str) -> str:
        code = code.replace("std::io::println", "print").replace("io::println", "print")
        code = code.replace("std::io::print", "print").replace("io::print", "print")
        code = code.replace("std::io::ok", "ok").replace("io::ok", "ok")
        # Surface `println(...)` shorthand (used in the language overview) maps
        # to the same scalar print intrinsic.
        return re.sub(r"\bprintln\s*\(", "print(", code)

    text = _map_code_segments(text, rewrite_io)
    # General path separator `::` maps to `.` in expressions/patterns so the
    # bootstrap parser can reuse field access for qualified names.
    text = _normalize_path_separators(text)
    # Fully qualified stdlib paths share one flat namespace in the bootstrap
    # checker (`std.string.len` -> `string.len`, `std.math.sqrt` -> ...).
    text = _map_code_segments(
        text,
        lambda code: code.replace("std.string.", "string.").replace("std.math.", "math."),
    )
    # Surface syntax uses `struct`; the bootstrap core represents it as shape.
    text = re.sub(r"(?m)^(?P<indent>[ \t]*)(?P<vis>pub\s+)?struct\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
                  lambda m: f"{m.group('indent')}{m.group('vis') or ''}shape {m.group('name')}", text)

    _TPARAM = r"[A-Za-z_][A-Za-z0-9_]*(?:\s*:\s*[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*(?:\s*\+\s*[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)*)?"
    _TPARAMS = rf"<\s*{_TPARAM}(?:\s*,\s*{_TPARAM})*\s*>"
    header = re.compile(
        r"(?P<indent>[ \t]*)(?P<vis>pub\s+)?(?:async\s+)?fn\s+"
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*"
        r"(?P<tparams>" + _TPARAMS + r")?\s*"
        r"\((?P<params>[^)]*)\)\s*"
        r"(?:->\s*(?P<ret>" + _TYPE_TOKEN + r"))?\s*"
        r"(?:!\s*\{(?P<effects>[^}]*)\})?\s*\{"
    )
    def translate_params(raw_params: str) -> list[str]:
        params_out: list[str] = []
        params = raw_params.strip()
        if params:
            for raw in _split_type_args(params):
                if not raw:
                    continue
                if ":" not in raw:
                    raise FrontendError(f"parameter must have an explicit type: {raw}")
                left, typ = (part.strip() for part in raw.split(":", 1))
                mode = "own"
                for keyword in ("own", "view", "viewmut", "share", "inout"):
                    if left.startswith(keyword + " "):
                        mode, left = keyword, left[len(keyword):].strip()
                        break
                name = left
                if not name:
                    raise FrontendError(f"parameter is missing a name: {raw}")
                if typ.startswith("&mut "):
                    explicit = "inout"
                    typ = typ[5:].strip()
                    if mode not in {"own", explicit}:
                        raise FrontendError(f"conflicting parameter modes for '{name}'")
                    mode = explicit
                elif typ.startswith("&"):
                    explicit = "view"
                    typ = typ[1:].strip()
                    if mode not in {"own", explicit}:
                        raise FrontendError(f"conflicting parameter modes for '{name}'")
                    mode = explicit
                params_out.append(f"{mode} {name}: {_map_type(typ)}")
        return params_out
    def translate_tparams(raw: str | None) -> str:
        tparams = raw or ""
        tparams = re.sub(r"\s+", " ", tparams).replace("< ", "<").replace(" >", ">")
        return tparams
    def replace_header(match: re.Match[str]) -> str:
        params_out = translate_params(match.group("params"))
        ret = _map_type(match.group("ret") or "Unit")
        effects = [e.strip() for e in (match.group("effects") or "").split(",") if e.strip()]
        tparams = translate_tparams(match.group("tparams"))
        old = f"{match.group('indent')}{match.group('vis') or ''}fn {match.group('name')}{tparams}({', '.join(params_out)})"
        if ret != "Unit":
            old += f" returns {ret}"
        if effects:
            old += " uses " + ", ".join(effects)
        return old + " {"
    # Trait method signatures have no body; normalize them before regular
    # function headers so surface types/modes collapse consistently.
    trait_sig = re.compile(
        r"(?P<indent>[ \t]*)fn\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*"
        r"(?P<tparams>" + _TPARAMS + r")?\s*"
        r"\((?P<params>[^)]*)\)\s*"
        r"(?:->\s*(?P<ret>" + _TYPE_TOKEN + r"))?\s*"
        r"(?:!\s*\{(?P<effects>[^}]*)\})?"
        r"(?=[ \t]*(?:\n|;|\}|$))"
    )
    def replace_trait_sig(match: re.Match[str]) -> str:
        params_out = translate_params(match.group("params"))
        ret = _map_type(match.group("ret") or "Unit")
        effects = [e.strip() for e in (match.group("effects") or "").split(",") if e.strip()]
        tparams = translate_tparams(match.group("tparams"))
        old = f"{match.group('indent')}fn {match.group('name')}{tparams}({', '.join(params_out)})"
        if ret != "Unit":
            old += f" returns {ret}"
        if effects:
            old += " uses " + ", ".join(effects)
        return old
    # Normalize surface type names in impl headers (`impl Trait for Box<i32>`).
    impl_header = re.compile(
        r"(?m)^(?P<indent>[ \t]*)impl(?P<tparams>\s*<[^>{}]*>)?\s+"
        r"(?P<first>[A-Za-z_][A-Za-z0-9_]*(?:\s*<[^>{}]*>)?)"
        r"(?P<rest>\s+for\s+(?P<second>[A-Za-z_][A-Za-z0-9_]*(?:\s*<[^>{}]*>)?))?\s*\{"
    )
    def replace_impl_header(match: re.Match[str]) -> str:
        first = match.group("first")
        second = match.group("second")
        if second is not None:
            return (f"{match.group('indent')}impl{match.group('tparams') or ''} "
                    f"{_map_type(first)} for {_map_type(second)} {{")
        return f"{match.group('indent')}impl{match.group('tparams') or ''} {_map_type(first)} {{"
    def normalize_decl_headers(code: str) -> str:
        code = trait_sig.sub(replace_trait_sig, code)
        code = header.sub(replace_header, code)
        code = impl_header.sub(replace_impl_header, code)
        return code
    text = _map_code_segments(text, normalize_decl_headers)
    text = _map_code_segments(text, lambda code: re.sub(r"\blet\s+mut\s+", "var ", code))
    # Surface type names (including nested generic arguments) map to bootstrap
    # scalar type names in annotations and shape fields.
    def replace_let_annotation(match: re.Match[str]) -> str:
        return match.group(1) + _map_type(match.group(2)) + match.group(3)

    text = _map_code_segments(
        text,
        lambda code: re.sub(
            r"((?:let|var)[ \t]+[A-Za-z_][A-Za-z0-9_]*[ \t]*:[ \t]*)([^=\n;{}]+?)([ \t]*=)",
            replace_let_annotation,
            code,
        ),
    )
    def replace_shape_fields(match: re.Match[str]) -> str:
        body = re.sub(
            r"([A-Za-z_][A-Za-z0-9_]*[ \t]*:[ \t]*)(" + _TYPE_TOKEN + r")",
            lambda field: field.group(1) + _map_type(field.group(2)),
            match.group(2),
        )
        return match.group(1) + body + match.group(3)

    text = re.sub(
        r"(shape\s+[A-Za-z_][A-Za-z0-9_]*(?:\s*<[^>{}]*>)?\s*\{)([^}]*)(\})",
        replace_shape_fields,
        text,
        flags=re.S,
    )

    def replace_enum_payloads(match: re.Match[str]) -> str:
        def replace_variant(variant: re.Match[str]) -> str:
            args = ", ".join(_map_type(part) for part in _split_type_args(variant.group(2)))
            return f"{variant.group(1)}{args}{variant.group(3)}"

        body = re.sub(r"([A-Za-z_][A-Za-z0-9_]*\s*\()([^)]*)(\))", replace_variant, match.group(2))
        return match.group(1) + body + match.group(3)

    text = re.sub(
        r"((?:pub[ \t]+)?enum\s+[A-Za-z_][A-Za-z0-9_]*(?:\s*<[^>{}]*>)?\s*\{)([^}]*)(\})",
        replace_enum_payloads,
        text,
        flags=re.S,
    )
    # C-family boolean operators are part of Tavik source syntax.
    text = _map_code_segments(
        text,
        lambda code: code.replace("&&", " and ").replace("||", " or "),
    )
    return text

def compile_source(source: str, file: str = "<memory>") -> FrontendResult:
    from .modules import ModuleLoadError, compile_with_modules
    module_compilation = None
    try:
        module_compilation = compile_with_modules(source, file, normalize)
    except ModuleLoadError as exc:
        raise FrontendError(str(exc)) from exc
    if module_compilation is None:
        normalized = normalize(source)
        program = parse_core(normalized)
    else:
        normalized = module_compilation.normalized
        program = module_compilation.program
    from .traits import desugar_traits
    program = desugar_traits(program)
    diagnostics = check_program(program, normalized, file)
    seen = {(d.code, d.start, d.end) for d in diagnostics}
    for diag in check_borrows(program, normalized, file):
        key = (diag.code, diag.start, diag.end)
        if key not in seen:
            seen.add(key)
            diagnostics.append(diag)
    if module_compilation is not None:
        known = {(d.code, d.start, d.end) for d in diagnostics}
        for diag in module_compilation.resolution_diagnostics:
            key = (diag.code, diag.start, diag.end)
            if key not in known:
                diagnostics.append(diag)
                known.add(key)
        diagnostics = module_compilation.map_diagnostics(diagnostics)
    return FrontendResult(source, normalized, program, diagnostics)
