"""Stable-ish node index for AI patch operations (experimental 0.1 quality)."""
from __future__ import annotations
import hashlib
import re
from . import ast


def revision(source: str) -> str:
    return "sha256:" + hashlib.sha256(source.encode("utf-8")).hexdigest()


def _normalise(text: str) -> str:
    # Preserve token spelling while ignoring whitespace/comments for formatter stability.
    text = re.sub(r"//[^\n]*", "", text)
    return re.sub(r"\s+", "", text)


def build_index(program: ast.Program, source: str, file: str = "main.tavik") -> dict:
    nodes: list[dict] = []
    occurrences: dict[tuple[str, str, str], int] = {}

    def add(node, kind: str, parent: str | None = None, name: str | None = None):
        raw = source[node.start:node.end]
        norm = _normalise(raw)
        key = (parent or "module", kind, norm)
        occurrence = occurrences.get(key, 0)
        occurrences[key] = occurrence + 1
        seed = f"{file}|{parent or 'module'}|{kind}|{norm}|{occurrence}"
        node_id = "node_" + hashlib.sha1(seed.encode()).hexdigest()[:12]
        item = {"node_id": node_id, "kind": kind, "start": node.start, "end": node.end}
        if parent: item["parent_node_id"] = parent
        if name: item["name"] = name
        nodes.append(item)
        return node_id

    def visit_stmt(stmt, parent):
        kind = type(stmt).__name__.replace("Stmt", "").lower()
        nid = add(stmt, kind, parent)
        if isinstance(stmt, (ast.IfStmt, ast.IfLetStmt)):
            for child in stmt.then_body: visit_stmt(child, nid)
            for child in stmt.else_body or []: visit_stmt(child, nid)
        elif isinstance(stmt, (ast.ArenaStmt, ast.WhileStmt)):
            for child in stmt.body: visit_stmt(child, nid)

    for decl in program.declarations:
        if isinstance(decl, ast.FunctionDecl):
            fnid = add(decl, "function", name=decl.name)
            for stmt in decl.body: visit_stmt(stmt, fnid)
        elif isinstance(decl, ast.ShapeDecl):
            add(decl, "shape", name=decl.name)
    return {"schema_version": 1, "revision": revision(source), "file": file, "nodes": nodes}
