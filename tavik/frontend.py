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

_ATOM_TYPE = r"[A-Za-z_][A-Za-z0-9_]*"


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
    generic = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s*<\s*(.*?)\s*>", value)
    if generic:
        name = TYPE_MAP.get(generic.group(1), generic.group(1))
        args = ", ".join(_map_type(part) for part in _split_type_args(generic.group(2)))
        return f"{name}<{args}>"
    return TYPE_MAP.get(value, value)

def _normalize_path_separators(text: str) -> str:
    """Replace `::` with `.` outside strings and line comments, preserving lines."""
    out: list[str] = []
    i = 0
    length = len(text)
    in_string = False
    escaped = False
    while i < length:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < length and text[i + 1] == "/":
            end = text.find("\n", i)
            if end < 0:
                out.append(text[i:])
                break
            out.append(text[i:end])
            i = end
            continue
        if ch == ":" and i + 1 < length and text[i + 1] == ":":
            out.append(".")
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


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
            if module not in {"std::io", "std.io"}:
                raise FrontendError(f"module '{module}' is not implemented in Tavik 0.1")
            stripped.append("\n" if line.endswith("\n") else "")
        else:
            stripped.append(line)
    text = "".join(stripped)
    text = text.replace("std::io::println", "print").replace("io::println", "print")
    text = text.replace("std::io::print", "print").replace("io::print", "print")
    text = text.replace("std::io::ok", "ok").replace("io::ok", "ok")
    # Surface `println(...)` shorthand (used in the language overview) maps to
    # the same scalar print intrinsic.
    text = re.sub(r"\bprintln\s*\(", "print(", text)
    # General path separator `::` maps to `.` in expressions/patterns so the
    # bootstrap parser can reuse field access for qualified names.
    text = _normalize_path_separators(text)
    # Surface syntax uses `struct`; the bootstrap core represents it as shape.
    text = re.sub(r"(?m)^(?P<indent>[ \t]*)(?:pub\s+)?struct\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
                  lambda m: f"{m.group('indent')}shape {m.group('name')}", text)

    header = re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:pub\s+)?(?:async\s+)?fn\s+"
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\((?P<params>[^)]*)\)\s*"
        r"(?:->\s*(?P<ret>" + _TYPE_TOKEN + r"))?\s*"
        r"(?:!\s*\{(?P<effects>[^}]*)\})?\s*\{"
    )
    def replace_header(match: re.Match[str]) -> str:
        params_out: list[str] = []
        params = match.group("params").strip()
        if params:
            for raw in _split_type_args(params):
                if not raw:
                    continue
                if ":" not in raw:
                    raise FrontendError(f"parameter must have an explicit type: {raw}")
                name, typ = (part.strip() for part in raw.split(":", 1))
                mode = "own"
                if typ.startswith("&mut "):
                    mode, typ = "inout", typ[5:].strip()
                elif typ.startswith("&"):
                    mode, typ = "view", typ[1:].strip()
                params_out.append(f"{mode} {name}: {_map_type(typ)}")
        ret = _map_type(match.group("ret") or "Unit")
        effects = [e.strip() for e in (match.group("effects") or "").split(",") if e.strip()]
        old = f"{match.group('indent')}fn {match.group('name')}({', '.join(params_out)})"
        if ret != "Unit":
            old += f" returns {ret}"
        if effects:
            old += " uses " + ", ".join(effects)
        return old + " {"
    text = header.sub(replace_header, text)
    text = re.sub(r"\blet\s+mut\s+", "var ", text)
    # Surface type names (including nested generic arguments) map to bootstrap
    # scalar type names in annotations and shape fields.
    def replace_let_annotation(match: re.Match[str]) -> str:
        return match.group(1) + _map_type(match.group(2)) + match.group(3)

    text = re.sub(
        r"(?m)^([ \t]*(?:let|var)[ \t]+[A-Za-z_][A-Za-z0-9_]*[ \t]*:[ \t]*)([^=\n]+?)([ \t]*=)",
        replace_let_annotation,
        text,
    )
    def replace_shape_fields(match: re.Match[str]) -> str:
        body = re.sub(
            r"([A-Za-z_][A-Za-z0-9_]*[ \t]*:[ \t]*)(" + _TYPE_TOKEN + r")",
            lambda field: field.group(1) + _map_type(field.group(2)),
            match.group(2),
        )
        return match.group(1) + body + match.group(3)

    text = re.sub(
        r"(shape\s+[A-Za-z_][A-Za-z0-9_]*\s*\{)([^}]*)(\})",
        replace_shape_fields,
        text,
        flags=re.S,
    )

    def replace_enum_payloads(match: re.Match[str]) -> str:
        def replace_variant(variant: re.Match[str]) -> str:
            args = ", ".join(_map_type(part) for part in _split_type_args(variant.group(2)))
            return f"{variant.group(1)}{args}{variant.group(3)}"

        body = re.sub(r"([A-Za-z_][A-Za-z0-9_]*\s*\()([^)]*)(\))", replace_variant, match.group(2))
        header = re.sub(r"^pub[ \t]+", "", match.group(1))
        return header + body + match.group(3)

    text = re.sub(
        r"((?:pub[ \t]+)?enum\s+[A-Za-z_][A-Za-z0-9_]*\s*\{)([^}]*)(\})",
        replace_enum_payloads,
        text,
        flags=re.S,
    )
    # C-family boolean operators are part of Tavik source syntax.
    text = text.replace("&&", " and ").replace("||", " or ")
    return text

def compile_source(source: str, file: str = "<memory>") -> FrontendResult:
    normalized = normalize(source)
    program = parse_core(normalized)
    diagnostics = check_program(program, normalized, file)
    seen = {(d.code, d.start, d.end) for d in diagnostics}
    for diag in check_borrows(program, normalized, file):
        key = (diag.code, diag.start, diag.end)
        if key not in seen:
            seen.add(key)
            diagnostics.append(diag)
    return FrontendResult(source, normalized, program, diagnostics)
