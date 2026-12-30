"""Versioned diagnostics shared by the checker and CLI."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any

@dataclass
class Diagnostic:
    code: str
    severity: str
    message: str
    file: str
    start: int
    end: int
    line: int
    column: int
    node_id: str | None = None
    suggestions: list[dict[str, str]] = field(default_factory=list)
    call_path: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        primary: dict[str, Any] = {"file": self.file, "start": self.start, "end": self.end,
                                   "line": self.line, "column": self.column}
        if self.node_id:
            primary["node_id"] = self.node_id
        result: dict[str, Any] = {
            "schema_version": 1,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "primary": primary,
        }
        if self.call_path:
            result["call_path"] = self.call_path
        if self.suggestions:
            result["suggestions"] = self.suggestions
        return result
