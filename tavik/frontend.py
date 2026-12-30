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

def _map_type(typ: str) -> str:
    value = typ.strip()
    if value.startswith("&mut "):
        value = value[5:].strip()
    elif value.startswith("&"):
        value = value[1:].strip()
    return TYPE_MAP.get(value, value)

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
    # Surface `println(...)` shorthand (used in the language overview) maps to
    # the same scalar print intrinsic.
    text = re.sub(r"\bprintln\s*\(", "print(", text)
    # Surface syntax uses `struct`; the bootstrap core represents it as shape.
    text = re.sub(r"(?m)^(?P<indent>[ \t]*)(?:pub\s+)?struct\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)",
                  lambda m: f"{m.group('indent')}shape {m.group('name')}", text)

    header = re.compile(
        r"(?m)^(?P<indent>[ \t]*)(?:pub\s+)?(?:async\s+)?fn\s+"
        r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\((?P<params>[^)]*)\)\s*"
        r"(?:->\s*(?P<ret>[A-Za-z_][A-Za-z0-9_]*(?:\s*<[^>]+>)?))?\s*"
        r"(?:!\s*\{(?P<effects>[^}]*)\})?\s*\{"
    )
    def replace_header(match: re.Match[str]) -> str:
        params_out: list[str] = []
        params = match.group("params").strip()
        if params:
            # The currently executable subset has scalar/simple parameter types;
            # nested generic parameter types are deliberately rejected.
            for raw in params.split(","):
                raw = raw.strip()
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
    # Surface shorthand `let x: i32` maps to the bootstrap's scalar type names.
    text = re.sub(r":\s*(i32|i64|int)\b", ": Int", text)
    text = re.sub(r":\s*(f64|float)\b", ": Float", text)
    text = re.sub(r":\s*(bool)\b", ": Bool", text)
    text = re.sub(r":\s*(String|str|string)\b", ": Text", text)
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
