"""Guarded source patch operations for Tavik bootstrap implementation."""
from __future__ import annotations
import json
import re
from pathlib import Path
from .lexer import lex, LexError
from .parser import parse, ParseError
from .checker import check_program
from .node_index import build_index, revision

class PatchError(Exception): pass


def apply_patch(path: str, patch_path: str) -> dict:
    source_path = Path(path)
    source = source_path.read_text(encoding="utf-8")
    patch = json.loads(Path(patch_path).read_text(encoding="utf-8"))
    if patch.get("schema_version") != 1:
        raise PatchError("unsupported patch schema_version; expected 1")
    if patch.get("base_revision") != revision(source):
        raise PatchError("stale patch: base_revision does not match current source")
    program = parse(source)
    index = build_index(program, source, source_path.name)
    target_id = patch.get("target_node_id")
    op = patch.get("operation")
    target = next((n for n in index["nodes"] if n["node_id"] == target_id), None) if target_id else None
    if op in {"replace_body", "insert_before"} and target is None:
        raise PatchError(f"target node '{target_id}' was not found")
    payload = patch.get("payload") or {}
    if op == "replace_body":
        if target["kind"] != "function": raise PatchError("replace_body target must be a function node")
        fn = next((d for d in program.declarations if getattr(d, "name", None) == target.get("name")), None)
        if fn is None: raise PatchError("function target could not be resolved")
        replacement = payload.get("source")
        if not isinstance(replacement, str): raise PatchError("replace_body payload.source must be a string")
        updated = source[:fn.body_start] + "\n" + replacement.strip("\n") + "\n" + source[fn.body_end:]
    elif op == "insert_before":
        if target["kind"] not in {"let", "assign", "if", "iflet", "return", "expr", "arena"}:
            raise PatchError("insert_before target must be a statement node")
        snippet = payload.get("source")
        if not isinstance(snippet, str) or not snippet.strip(): raise PatchError("insert_before payload.source must be non-empty")
        line_start = source.rfind("\n", 0, target["start"]) + 1
        indent_match = re.match(r"[ \t]*", source[line_start:])
        indent = indent_match.group(0) if indent_match else ""
        inserted = "\n".join(indent + line for line in snippet.strip("\n").splitlines()) + "\n"
        updated = source[:line_start] + inserted + source[line_start:]
    elif op == "rename_symbol":
        old = payload.get("old_name")
        new = payload.get("new_name")
        if not isinstance(old, str) or not isinstance(new, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", old) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", new):
            raise PatchError("rename_symbol requires valid old_name and new_name identifiers")
        if old == new: raise PatchError("old_name and new_name are identical")
        tokens = lex(source)
        spans = [(t.start, t.end) for t in tokens if t.kind == "IDENT" and t.value == old]
        if not spans: raise PatchError(f"symbol '{old}' was not found")
        updated = source
        for start, end in reversed(spans): updated = updated[:start] + new + updated[end:]
    else:
        raise PatchError(f"unsupported patch operation '{op}'")

    try:
        new_program = parse(updated)
    except (ParseError, LexError) as exc:
        raise PatchError(f"patch rejected: source no longer parses: {exc}") from exc
    diagnostics = check_program(new_program, updated, str(source_path))
    errors = [d for d in diagnostics if d.severity == "error"]
    if errors:
        summary = "; ".join(f"{d.code}: {d.message}" for d in errors[:5])
        raise PatchError(f"patch rejected by static checks: {summary}")
    source_path.write_text(updated, encoding="utf-8")
    new_index = build_index(new_program, updated, source_path.name)
    return {"status": "applied", "operation": op, "revision": revision(updated),
            "changed_identifiers": len(spans) if op == "rename_symbol" else None,
            "node_count": len(new_index["nodes"])}
