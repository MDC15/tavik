"""Lexer for the Tavik v0.1 executable subset."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
from typing import Iterator


@dataclass(frozen=True)
class Token:
    kind: str
    value: object
    start: int
    end: int
    line: int
    column: int


class LexError(Exception):
    def __init__(self, message: str, start: int, end: int, line: int, column: int):
        super().__init__(message)
        self.message = message
        self.start = start
        self.end = end
        self.line = line
        self.column = column


_NUMBER_RE = re.compile(r"(?:\d+\.\d+|\d+)(?:[eE][+-]?\d+)?(?:ns|us|ms|s|kb|mb|gb|b|px|hz|fps|%)?")
_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_TWO_CHAR = {"==", "!=", "<=", ">=", "+=", "-=", "*=", "/=", "=>", "->"}
_ONE_CHAR = set("{}()[],:.;+-*/%<>=!|")


class Lexer:
    def __init__(self, source: str):
        self.source = source
        self.i = 0
        self.line = 1
        self.column = 1

    def _advance(self, text: str) -> None:
        self.i += len(text)
        newlines = text.count("\n")
        if newlines:
            self.line += newlines
            self.column = len(text.rsplit("\n", 1)[-1]) + 1
        else:
            self.column += len(text)

    def tokens(self) -> list[Token]:
        out: list[Token] = []
        src = self.source
        while self.i < len(src):
            ch = src[self.i]
            if ch in " \t\r":
                self._advance(ch)
                continue
            if ch == "\n":
                start, line, col = self.i, self.line, self.column
                self._advance(ch)
                out.append(Token("NL", "\n", start, self.i, line, col))
                continue
            if src.startswith("//", self.i):
                end = src.find("\n", self.i)
                if end < 0:
                    self._advance(src[self.i:])
                else:
                    self._advance(src[self.i:end])
                continue
            start, line, col = self.i, self.line, self.column
            if ch == '"':
                j = self.i + 1
                escaped = False
                while j < len(src):
                    c = src[j]
                    if c == '"' and not escaped:
                        j += 1
                        break
                    if c == "\n" and not escaped:
                        raise LexError("newline in string literal", start, j, line, col)
                    if c == "\\" and not escaped:
                        escaped = True
                    else:
                        escaped = False
                    j += 1
                else:
                    raise LexError("unterminated string literal", start, len(src), line, col)
                raw = src[self.i:j]
                try:
                    value = json.loads(raw)
                except Exception as exc:
                    raise LexError(f"invalid string escape: {exc}", start, j, line, col) from exc
                self._advance(raw)
                out.append(Token("STRING", value, start, self.i, line, col))
                continue
            number_match = _NUMBER_RE.match(src, self.i)
            if number_match:
                raw = number_match.group(0)
                self._advance(raw)
                suffix_match = re.search(r"(ns|us|ms|s|kb|mb|gb|b|px|hz|fps|%)$", raw)
                suffix = suffix_match.group(1) if suffix_match else ""
                number_text = raw[:-len(suffix)] if suffix else raw
                number: int | float = float(number_text) if "." in number_text or "e" in number_text.lower() else int(number_text)
                out.append(Token("NUMBER", (number, suffix), start, self.i, line, col))
                continue
            ident_match = _IDENT_RE.match(src, self.i)
            if ident_match:
                raw = ident_match.group(0)
                self._advance(raw)
                out.append(Token("IDENT", raw, start, self.i, line, col))
                continue
            two = src[self.i:self.i + 2]
            if two in _TWO_CHAR:
                self._advance(two)
                out.append(Token(two, two, start, self.i, line, col))
                continue
            if ch in _ONE_CHAR:
                self._advance(ch)
                out.append(Token(ch, ch, start, self.i, line, col))
                continue
            raise LexError(f"unexpected character {ch!r}", start, start + 1, line, col)
        out.append(Token("EOF", None, self.i, self.i, self.line, self.column))
        return out


def lex(source: str) -> list[Token]:
    return Lexer(source).tokens()
