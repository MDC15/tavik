"""Minimal Language Server Protocol (LSP) server for Tavik.

Implements JSON-RPC 2.0 over stdio with full-document synchronization,
diagnostics, hover, completion, document symbols and go-to-definition.
No third-party dependencies are required.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Any, BinaryIO

from . import __version__, LANGUAGE_VERSION
from .frontend import FrontendError, compile_source, normalize
from ._core import ast
from ._core.lexer import LexError
from ._core.parser import ParseError, parse as parse_core


JSONRPC_VERSION = "2.0"
SYNC_FULL = 1
SEVERITY = {"error": 1, "warning": 2, "info": 3, "hint": 4}

KEYWORDS = {
    "fn": "Declare a function.",
    "struct": "Declare a value type (alias: `shape`).",
    "shape": "Declare a value type with fields and optional invariants.",
    "enum": "Declare an enum with payload variants.",
    "let": "Declare an immutable binding (`let mut` / `var` for mutable).",
    "var": "Declare a mutable binding.",
    "if": "Conditional branch. Use `if let` to unwrap Option/Result.",
    "else": "Alternative branch for `if` / `if let`.",
    "while": "Loop while a Bool condition holds.",
    "match": "Exhaustively match an enum value against its variants.",
    "return": "Return a value (or Unit) from the current function.",
    "import": "Import a standard library module (`std::io`, `std::string`, `std::math`).",
    "true": "Boolean true literal.",
    "false": "Boolean false literal.",
    "none": "Absent `Option<T>` value (requires a contextual type).",
    "and": "Short-circuit logical and.",
    "or": "Short-circuit logical or.",
    "not": "Logical negation.",
    "try": "Propagate the error payload of a `Result<T, E>` value.",
    "between": "Inclusive range predicate or shape field invariant.",
    "arena": "Lexical allocation scope.",
}

BUILTIN_DOCS: dict[str, str] = {
    "print": "`print(value)` — print a scalar value to stdout. Requires `!{io}`.",
    "io::println": "`io::println(value)` — print a scalar value followed by a newline. Requires `!{io}`.",
    "io::print": "`io::print(value)` — print a scalar value. Requires `!{io}`.",
    "println": "`println(value)` — shorthand for `io::println`.",
    "min": "`min(a, b)` — smaller of two numeric values of the same type.",
    "max": "`max(a, b)` — larger of two numeric values of the same type.",
    "abs": "`abs(x)` — absolute value of a numeric value.",
    "len": "`len(text)` — UTF-8 byte length of a string.",
    "assert": "`assert(condition)` — abort when `condition` is false.",
    "some": "`some(value)` — construct an `Option<T>`.",
    "ok": "`ok(value)` — construct an `Result<T, E>` success value (needs contextual type in native builds).",
    "err": "`err(error)` — construct an `Result<T, E>` error value.",
    "string::len": "`string::len(text) -> i32` — UTF-8 byte length.",
    "string::contains": "`string::contains(text, needle) -> bool` — substring test.",
    "string::starts_with": "`string::starts_with(text, prefix) -> bool` — prefix test.",
    "string::ends_with": "`string::ends_with(text, suffix) -> bool` — suffix test.",
    "string::concat": "`string::concat(a, b) -> String` — concatenate two strings.",
    "math::sqrt": "`math::sqrt(x: f64) -> f64` — square root.",
    "math::pow": "`math::pow(base: f64, exponent: f64) -> f64` — power.",
    "math::floor": "`math::floor(x: f64) -> i32` — floor to integer.",
    "math::ceil": "`math::ceil(x: f64) -> i32` — ceiling to integer.",
    "math::sin": "`math::sin(x: f64) -> f64` — sine (radians).",
    "math::cos": "`math::cos(x: f64) -> f64` — cosine (radians).",
    "math::log": "`math::log(x: f64) -> f64` — natural logarithm.",
    "math::exp": "`math::exp(x: f64) -> f64` — exponential.",
}

COMPLETION_BUILTINS = [
    ("print", "io"),
    ("io::println", "io"),
    ("io::print", "io"),
    ("min", "core"),
    ("max", "core"),
    ("abs", "core"),
    ("len", "core"),
    ("assert", "core"),
    ("some", "core"),
    ("ok", "core"),
    ("err", "core"),
    ("string::len", "std::string"),
    ("string::contains", "std::string"),
    ("string::starts_with", "std::string"),
    ("string::ends_with", "std::string"),
    ("string::concat", "std::string"),
    ("math::sqrt", "std::math"),
    ("math::pow", "std::math"),
    ("math::floor", "std::math"),
    ("math::ceil", "std::math"),
    ("math::sin", "std::math"),
    ("math::cos", "std::math"),
    ("math::log", "std::math"),
    ("math::exp", "std::math"),
]

MODULES = ["std::io", "std::string", "std::math"]

_WORD_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_:")


def offset_to_position(text: str, offset: int) -> dict[str, int]:
    offset = max(0, min(len(text), offset))
    line = text.count("\n", 0, offset)
    last_newline = text.rfind("\n", 0, offset)
    return {"line": line, "character": offset - last_newline - 1}


def position_to_offset(text: str, line: int, character: int) -> int:
    lines = text.split("\n")
    line = max(0, min(line, len(lines) - 1))
    base = sum(len(item) + 1 for item in lines[:line])
    return base + max(0, min(character, len(lines[line])))


def _line_range(text: str, line: int) -> dict[str, dict[str, int]]:
    lines = text.split("\n")
    line = max(0, min(line, max(0, len(lines) - 1)))
    length = len(lines[line]) if lines else 0
    return {
        "start": {"line": line, "character": 0},
        "end": {"line": line, "character": max(length, 1)},
    }


@dataclass
class Document:
    uri: str
    text: str
    version: int | None = None


class TavikLanguageServer:
    """Protocol handler independent from stdio for direct unit testing."""

    def __init__(self, reader: BinaryIO | None = None, writer: BinaryIO | None = None):
        self.reader = reader
        self.writer = writer
        self.documents: dict[str, Document] = {}
        self.shutdown_requested = False
        self.exit_code = 0

    # -- transport ---------------------------------------------------------
    def read_message(self) -> dict[str, Any] | None:
        if self.reader is None:
            return None
        headers: dict[str, str] = {}
        while True:
            raw = self.reader.readline()
            if not raw:
                return None
            line = raw.decode("ascii", errors="replace").strip()
            if not line:
                break
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        try:
            length = int(headers.get("content-length", "0"))
        except ValueError:
            return None
        if length <= 0:
            return None
        body = self.reader.read(length)
        if not body:
            return None
        return json.loads(body.decode("utf-8"))

    def send(self, payload: dict[str, Any]) -> None:
        if self.writer is None:
            return
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.writer.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)
        self.writer.flush()

    def respond(self, request_id: Any, result: Any = None) -> None:
        self.send({"jsonrpc": JSONRPC_VERSION, "id": request_id, "result": result})

    def error(self, request_id: Any, code: int, message: str) -> None:
        self.send({
            "jsonrpc": JSONRPC_VERSION,
            "id": request_id,
            "error": {"code": code, "message": message},
        })

    def notify(self, method: str, params: Any) -> None:
        self.send({"jsonrpc": JSONRPC_VERSION, "method": method, "params": params})

    # -- protocol dispatch -------------------------------------------------
    def handle(self, message: dict[str, Any]) -> bool:
        method = message.get("method")
        request_id = message.get("id")
        is_request = "id" in message
        if method == "exit":
            self.exit_code = 0 if self.shutdown_requested else 1
            return False
        try:
            handler = getattr(self, f"handle_{method.replace('/', '_').replace('$', 'dollar')}", None) if method else None
            if handler is None:
                if is_request:
                    self.error(request_id, -32601, f"method not found: {method}")
                return True
            result = handler(message.get("params") or {})
            if is_request:
                self.respond(request_id, result)
        except Exception as exc:  # keep the server alive on handler failures
            if is_request:
                self.error(request_id, -32603, f"internal error: {exc}")
        return True

    def serve(self) -> int:
        while True:
            message = self.read_message()
            if message is None:
                return self.exit_code
            if not isinstance(message, dict):
                continue
            try:
                if not self.handle(message):
                    return self.exit_code
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue

    # -- lifecycle ---------------------------------------------------------
    def handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        return {
            "capabilities": {
                "textDocumentSync": {"openClose": True, "change": SYNC_FULL},
                "hoverProvider": True,
                "completionProvider": {"triggerCharacters": [".", ":"]},
                "documentSymbolProvider": True,
                "definitionProvider": True,
            },
            "serverInfo": {"name": "tavik-lsp", "version": __version__},
            "languageVersion": LANGUAGE_VERSION,
        }

    def handle_initialized(self, params: dict[str, Any]) -> None:
        return None

    def handle_shutdown(self, params: dict[str, Any]) -> None:
        self.shutdown_requested = True
        return None

    # -- document sync -----------------------------------------------------
    def handle_textDocument_didOpen(self, params: dict[str, Any]) -> None:
        item = params.get("textDocument") or {}
        uri = item.get("uri")
        if not uri:
            return
        self.documents[uri] = Document(uri, str(item.get("text", "")), item.get("version"))
        self.publish_diagnostics(uri)

    def handle_textDocument_didChange(self, params: dict[str, Any]) -> None:
        item = params.get("textDocument") or {}
        uri = item.get("uri")
        if not uri:
            return
        document = self.documents.get(uri)
        if document is None:
            return
        for change in params.get("contentChanges") or []:
            if "range" in change or "text" not in change:
                continue
            document.text = str(change["text"])
        document.version = item.get("version", document.version)
        self.publish_diagnostics(uri)

    def handle_textDocument_didSave(self, params: dict[str, Any]) -> None:
        item = params.get("textDocument") or {}
        uri = item.get("uri")
        if not uri:
            return
        if "text" in params and uri in self.documents:
            self.documents[uri].text = str(params["text"])
        self.publish_diagnostics(uri)

    def handle_textDocument_didClose(self, params: dict[str, Any]) -> None:
        item = params.get("textDocument") or {}
        uri = item.get("uri")
        if uri:
            self.documents.pop(uri, None)
            self.notify("textDocument/publishDiagnostics", {"uri": uri, "diagnostics": []})

    def handle_dollar_cancelRequest(self, params: dict[str, Any]) -> None:
        return None

    # -- diagnostics -------------------------------------------------------
    def diagnostics_for(self, text: str, uri: str) -> list[dict[str, Any]]:
        try:
            result = compile_source(text, uri)
            diagnostics = []
            for diag in result.diagnostics:
                line = max(0, diag.line - 1)
                lines = text.split("\n")
                line_text = lines[line] if line < len(lines) else ""
                start = max(0, min(diag.column - 1, len(line_text)))
                span = max(1, diag.end - diag.start)
                end = min(len(line_text), start + span)
                if end <= start:
                    end = start + 1
                diagnostics.append({
                    "range": {
                        "start": {"line": line, "character": start},
                        "end": {"line": line, "character": end},
                    },
                    "severity": SEVERITY.get(diag.severity, 1),
                    "code": diag.code,
                    "source": "tavik",
                    "message": diag.message,
                })
            return diagnostics
        except (FrontendError, ParseError, LexError) as exc:
            token = getattr(exc, "token", None)
            if token is not None:
                line = max(0, token.line - 1)
                column = max(0, token.column - 1)
                end = column + max(1, token.end - token.start)
                code = "TVK-PARSE-001"
            else:
                line = 0
                column = 0
                end = 1
                code = "TVK-FRONTEND-001"
            return [{
                "range": {
                    "start": {"line": line, "character": column},
                    "end": {"line": line, "character": end},
                },
                "severity": 1,
                "code": code,
                "source": "tavik",
                "message": str(exc),
            }]

    def publish_diagnostics(self, uri: str) -> None:
        document = self.documents.get(uri)
        if document is None:
            return
        self.notify("textDocument/publishDiagnostics", {
            "uri": uri,
            "version": document.version,
            "diagnostics": self.diagnostics_for(document.text, uri),
        })

    # -- navigation and completion ----------------------------------------
    def _token_at(self, text: str, position: dict[str, Any]) -> str:
        offset = position_to_offset(text, int(position.get("line", 0)), int(position.get("character", 0)))
        if offset > len(text):
            return ""
        start = offset
        while start > 0 and text[start - 1] in _WORD_CHARS:
            start -= 1
        end = offset
        while end < len(text) and text[end] in _WORD_CHARS:
            end += 1
        return text[start:end].strip(":")

    def _document_declarations(self, text: str) -> list[tuple[str, str, int, str]]:
        """Return (name, kind, line, detail) tuples from a best-effort parse."""
        try:
            normalized = normalize(text)
            program = parse_core(normalized)
        except (FrontendError, ParseError, LexError):
            return []
        declarations: list[tuple[str, str, int, str]] = []
        for decl in program.declarations:
            # normalize preserves line numbers, so mapping offsets through the
            # normalized text gives the original line even when tokens expand.
            line = normalized.count("\n", 0, min(decl.start, len(normalized)))
            if isinstance(decl, ast.FunctionDecl):
                params = ", ".join(f"{p.name}: {p.type_name}" for p in decl.params)
                detail = f"fn {decl.name}({params}) -> {decl.return_type}"
                declarations.append((decl.name, "function", line, detail))
            elif isinstance(decl, ast.ShapeDecl):
                declarations.append((decl.name, "struct", line, f"struct {decl.name}"))
            elif isinstance(decl, ast.EnumDecl):
                declarations.append((decl.name, "enum", line, f"enum {decl.name}"))
        return declarations

    def _declaration_location(self, uri: str, text: str, name: str) -> dict[str, Any] | None:
        if not name:
            return None
        declarations = self._document_declarations(text)
        for candidate, _kind, line, _detail in declarations:
            if candidate == name:
                return {"uri": uri, "range": _line_range(text, line)}
        for candidate, _kind, line, _detail in declarations:
            if candidate.endswith("::" + name) or candidate == name.rsplit("::", 1)[-1]:
                return {"uri": uri, "range": _line_range(text, line)}
        return None

    def handle_textDocument_hover(self, params: dict[str, Any]) -> dict[str, Any] | None:
        item = params.get("textDocument") or {}
        uri = item.get("uri")
        document = self.documents.get(uri or "")
        if document is None:
            return None
        token = self._token_at(document.text, params.get("position") or {})
        if not token:
            return None
        doc = BUILTIN_DOCS.get(token) or KEYWORDS.get(token)
        if doc is None:
            for candidate, _kind, _line, detail in self._document_declarations(document.text):
                if candidate == token:
                    doc = f"`{detail}`"
                    break
        if doc is None:
            return None
        return {"contents": {"kind": "markdown", "value": doc}}

    def handle_textDocument_completion(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        item = params.get("textDocument") or {}
        document = self.documents.get(item.get("uri") or "")
        items: list[dict[str, Any]] = []
        for label, detail in COMPLETION_BUILTINS:
            entry: dict[str, Any] = {"label": label, "kind": 3, "detail": detail}
            doc = BUILTIN_DOCS.get(label)
            if doc:
                entry["documentation"] = {"kind": "markdown", "value": doc}
            items.append(entry)
        for keyword in sorted(KEYWORDS):
            items.append({
                "label": keyword,
                "kind": 14,
                "detail": "keyword",
                "documentation": {"kind": "markdown", "value": KEYWORDS[keyword]},
            })
        for module in MODULES:
            items.append({"label": module, "kind": 9, "detail": "standard library module"})
        if document is not None:
            for name, kind, _line, detail in self._document_declarations(document.text):
                items.append({"label": name, "kind": {"function": 3, "struct": 22, "enum": 13}.get(kind, 3),
                              "detail": detail})
        return items

    def handle_textDocument_documentSymbol(self, params: dict[str, Any]) -> list[dict[str, Any]]:
        item = params.get("textDocument") or {}
        document = self.documents.get(item.get("uri") or "")
        if document is None:
            return []
        symbols: list[dict[str, Any]] = []
        for name, kind, line, detail in self._document_declarations(document.text):
            symbol_range = _line_range(document.text, line)
            symbols.append({
                "name": name,
                "detail": detail,
                "kind": {"function": 12, "struct": 23, "enum": 10}.get(kind, 12),
                "range": symbol_range,
                "selectionRange": symbol_range,
            })
        return symbols

    def handle_textDocument_definition(self, params: dict[str, Any]) -> dict[str, Any] | None:
        item = params.get("textDocument") or {}
        uri = item.get("uri")
        document = self.documents.get(uri or "")
        if document is None:
            return None
        token = self._token_at(document.text, params.get("position") or {})
        if not token:
            return None
        name = token.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
        return self._declaration_location(document.uri, document.text, name)


def serve(reader: BinaryIO | None = None, writer: BinaryIO | None = None) -> int:
    server = TavikLanguageServer(reader, writer)
    return server.serve()
