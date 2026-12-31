"""AST node definitions. Source spans are byte-independent Python string offsets."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

@dataclass
class Node:
    start: int
    end: int

@dataclass
class Program(Node):
    declarations: list[Node]

@dataclass
class FieldDecl(Node):
    name: str
    type_name: str
    lower: Node | None = None
    upper: Node | None = None

@dataclass
class ShapeDecl(Node):
    name: str
    fields: list[FieldDecl]

@dataclass
class EnumVariant(Node):
    name: str
    payload_types: list[str] = field(default_factory=list)

@dataclass
class EnumDecl(Node):
    name: str
    variants: list[EnumVariant] = field(default_factory=list)

@dataclass
class MatchPattern(Node):
    enum_name: str | None
    variant: str | None
    bindings: list[str] = field(default_factory=list)

@dataclass
class MatchArm(Node):
    pattern: MatchPattern
    body: list[Node]

@dataclass
class MatchStmt(Node):
    value: Node
    arms: list[MatchArm]

@dataclass
class Param(Node):
    name: str
    type_name: str
    mode: str = "own"

@dataclass
class FunctionDecl(Node):
    name: str
    params: list[Param]
    return_type: str
    effects: set[str] = field(default_factory=set)
    failures: set[str] = field(default_factory=set)
    within_ns: int | None = None
    requires: list[Node] = field(default_factory=list)
    ensures: list[Node] = field(default_factory=list)
    body: list[Node] = field(default_factory=list)
    body_start: int = 0
    body_end: int = 0

@dataclass
class LetStmt(Node):
    name: str
    annotation: str | None
    value: Node
    mutable: bool = False

@dataclass
class AssignStmt(Node):
    target: Node
    operator: str
    value: Node

@dataclass
class IfStmt(Node):
    condition: Node
    then_body: list[Node]
    else_body: list[Node] | None = None

@dataclass
class IfLetStmt(Node):
    name: str
    value: Node
    then_body: list[Node]
    else_body: list[Node] | None = None

@dataclass
class ReturnStmt(Node):
    value: Node | None

@dataclass
class ExprStmt(Node):
    expression: Node

@dataclass
class ArenaStmt(Node):
    name: str
    body: list[Node]

@dataclass
class Literal(Node):
    value: Any
    type_name: str

@dataclass
class Name(Node):
    value: str

@dataclass
class Unary(Node):
    operator: str
    value: Node

@dataclass
class Binary(Node):
    left: Node
    operator: str
    right: Node

@dataclass
class FieldAccess(Node):
    target: Node
    name: str

@dataclass
class Argument(Node):
    name: str | None
    value: Node

@dataclass
class Call(Node):
    callee: Node
    arguments: list[Argument]

@dataclass
class SomeExpr(Node):
    value: Node


@dataclass
class Between(Node):
    value: Node
    lower: Node
    upper: Node


@dataclass
class WhileStmt(Node):
    condition: Node
    body: list[Node]
