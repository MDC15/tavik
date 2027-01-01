"""Canonical formatter for the executable Tavik subset."""
from __future__ import annotations
import json
from . import ast
from .values import Quantity

PREC = {"or": 1, "and": 2, "==": 3, "!=": 3, "<": 3, "<=": 3, ">": 3, ">=": 3,
        "+": 4, "-": 4, "*": 5, "/": 5, "%": 5}

class Formatter:
    def __init__(self): self.indent_width = 2

    def format(self, program: ast.Program) -> str:
        rendered = []
        for decl in program.declarations:
            if isinstance(decl, ast.ShapeDecl): rendered.append(self.shape_decl(decl))
            elif isinstance(decl, ast.EnumDecl): rendered.append(self.enum_decl(decl))
            elif isinstance(decl, ast.FunctionDecl): rendered.append(self.function_decl(decl))
        return "\n\n".join(rendered).rstrip() + "\n"

    def enum_decl(self, decl: ast.EnumDecl) -> str:
        lines = [f"enum {decl.name} {{"]
        for variant in decl.variants:
            if variant.payload_types:
                lines.append(f"  {variant.name}({', '.join(variant.payload_types)})")
            else:
                lines.append(f"  {variant.name}")
        lines.append("}")
        return "\n".join(lines)

    def shape_decl(self, decl: ast.ShapeDecl) -> str:
        lines = [f"shape {decl.name} {{"]
        for field in decl.fields:
            text = f"  {field.name}: {field.type_name}"
            if field.lower is not None and field.upper is not None:
                text += f" between {self.expr(field.lower)} and {self.expr(field.upper)}"
            lines.append(text)
        lines.append("}")
        return "\n".join(lines)

    def function_decl(self, decl: ast.FunctionDecl) -> str:
        params = []
        for p in decl.params:
            mode = "" if p.mode == "own" else p.mode + " "
            params.append(f"{mode}{p.name}: {p.type_name}")
        head = f"fn {decl.name}({', '.join(params)})"
        if decl.return_type != "Unit": head += f" returns {decl.return_type}"
        clauses = []
        if decl.effects: clauses.append("uses " + ", ".join(sorted(decl.effects)))
        if decl.failures: clauses.append("fails " + " | ".join(sorted(decl.failures)))
        if decl.within_ns is not None: clauses.append("within " + self.duration(decl.within_ns))
        clauses.extend("requires " + self.expr(x) for x in decl.requires)
        clauses.extend("ensures " + self.expr(x) for x in decl.ensures)
        lines = [head]
        lines.extend("  " + c for c in clauses)
        lines.append("{")
        for stmt in decl.body: lines.extend(self.stmt(stmt, 1))
        lines.append("}")
        return "\n".join(lines)

    def duration(self, ns: int) -> str:
        for unit, scale in (("s", 1_000_000_000), ("ms", 1_000_000), ("us", 1_000), ("ns", 1)):
            if ns % scale == 0: return f"{ns // scale}{unit}"
        return f"{ns}ns"

    def indent(self, depth: int) -> str: return " " * (depth * self.indent_width)

    def stmt(self, node: ast.Node, depth: int) -> list[str]:
        pad = self.indent(depth)
        if isinstance(node, ast.LetStmt):
            keyword = "var" if node.mutable else "let"
            annotation = f": {node.annotation}" if node.annotation else ""
            return [f"{pad}{keyword} {node.name}{annotation} = {self.expr(node.value)}"]
        if isinstance(node, ast.AssignStmt):
            return [f"{pad}{self.expr(node.target)} {node.operator} {self.expr(node.value)}"]
        if isinstance(node, ast.ReturnStmt):
            return [f"{pad}return" if node.value is None else f"{pad}return {self.expr(node.value)}"]
        if isinstance(node, ast.ExprStmt): return [f"{pad}{self.expr(node.expression)}"]
        if isinstance(node, ast.WhileStmt):
            lines = [f"{pad}while {self.expr(node.condition)} {{"]
            for child in node.body: lines.extend(self.stmt(child, depth + 1))
            lines.append(f"{pad}}}")
            return lines
        if isinstance(node, ast.IfStmt):
            lines = [f"{pad}if {self.expr(node.condition)} {{"]
            for child in node.then_body: lines.extend(self.stmt(child, depth + 1))
            lines.append(f"{pad}}}")
            if node.else_body is not None:
                lines[-1] += " else {"
                for child in node.else_body: lines.extend(self.stmt(child, depth + 1))
                lines.append(f"{pad}}}")
            return lines
        if isinstance(node, ast.IfLetStmt):
            lines = [f"{pad}if let {node.name} = {self.expr(node.value)} {{"]
            for child in node.then_body: lines.extend(self.stmt(child, depth + 1))
            lines.append(f"{pad}}}")
            if node.else_body is not None:
                lines[-1] += " else {"
                for child in node.else_body: lines.extend(self.stmt(child, depth + 1))
                lines.append(f"{pad}}}")
            return lines
        if isinstance(node, ast.MatchStmt):
            lines = [f"{pad}match {self.expr(node.value)} {{"]
            for arm in node.arms:
                text = self.pattern(arm.pattern)
                if arm.guard is not None:
                    text += f" if {self.expr(arm.guard)}"
                lines.append(f"{pad}  {text} => {{")
                for child in arm.body: lines.extend(self.stmt(child, depth + 2))
                lines.append(f"{pad}  }}")
            lines.append(f"{pad}}}")
            return lines
        if isinstance(node, ast.ArenaStmt):
            lines = [f"{pad}arena {node.name} {{"]
            for child in node.body: lines.extend(self.stmt(child, depth + 1))
            lines.append(f"{pad}}}")
            return lines
        raise ValueError(f"formatter does not support {type(node).__name__}")

    def pattern(self, pattern: ast.MatchPattern) -> str:
        if pattern.kind == "wildcard" or (pattern.variant is None and pattern.kind == "variant"):
            return "_"
        if pattern.kind == "binding":
            return pattern.name or "_"
        if pattern.kind == "literal":
            if pattern.literal_type == "Text":
                return json.dumps(pattern.literal, ensure_ascii=False)
            if pattern.literal_type == "Bool":
                return "true" if pattern.literal else "false"
            if pattern.literal_type == "None":
                return "none"
            return str(pattern.literal)
        if pattern.kind == "tuple":
            return "(" + ", ".join(self.pattern(item) for item in pattern.items) + ")"
        if pattern.kind == "constructor":
            return f"{pattern.name}(" + ", ".join(self.pattern(item) for item in pattern.items) + ")"
        if pattern.kind == "variant":
            text = f"{pattern.enum_name}.{pattern.variant}"
            if pattern.items:
                text += "(" + ", ".join(self.pattern(item) for item in pattern.items) + ")"
            elif pattern.bindings:
                text += "(" + ", ".join(pattern.bindings) + ")"
            return text
        return "_"

    def expr(self, node: ast.Node, parent_prec: int = 0) -> str:
        if isinstance(node, ast.Literal):
            if node.type_name == "Text": return json.dumps(node.value, ensure_ascii=False)
            if node.type_name == "Bool": return "true" if node.value else "false"
            if node.type_name == "None": return "none"
            if isinstance(node.value, Quantity): return str(node.value)
            return str(node.value)
        if isinstance(node, ast.Name): return node.value
        if isinstance(node, ast.TupleExpr):
            return "(" + ", ".join(self.expr(item) for item in node.items) + ")"
        if isinstance(node, ast.FieldAccess): return f"{self.expr(node.target, 6)}.{node.name}"
        if isinstance(node, ast.Call):
            args = []
            for arg in node.arguments:
                value = self.expr(arg.value)
                args.append(f"{arg.name}: {value}" if arg.name else value)
            return f"{self.expr(node.callee, 6)}({', '.join(args)})"
        if isinstance(node, ast.Unary):
            value = self.expr(node.value, 6)
            text = f"{node.operator} {value}" if node.operator in {"try", "not"} else f"{node.operator}{value}"
            return f"({text})" if 6 < parent_prec else text
        if isinstance(node, ast.Between):
            text = f"{self.expr(node.value, 3)} between {self.expr(node.lower)} and {self.expr(node.upper)}"
            return f"({text})" if 3 < parent_prec else text
        if isinstance(node, ast.Binary):
            prec = PREC[node.operator]
            text = f"{self.expr(node.left, prec)} {node.operator} {self.expr(node.right, prec + 1)}"
            return f"({text})" if prec < parent_prec else text
        raise ValueError(f"formatter does not support expression {type(node).__name__}")


def format_program(program: ast.Program) -> str:
    return Formatter().format(program)


def source_has_line_comments(source: str) -> bool:
    """Return True for // comments outside quoted strings."""
    in_string = False
    escaped = False
    i = 0
    while i < len(source):
        ch = source[i]
        if in_string:
            if ch == '"' and not escaped:
                in_string = False
            if ch == "\\" and not escaped:
                escaped = True
            else:
                escaped = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            i += 1
            continue
        if source.startswith("//", i):
            return True
        i += 1
    return False
