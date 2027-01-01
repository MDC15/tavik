"""Recursive-descent / Pratt parser for the executable Tavik subset."""
from __future__ import annotations
from .lexer import lex, Token, LexError
from . import ast


class ParseError(Exception):
    def __init__(self, message: str, token: Token):
        super().__init__(message)
        self.message = message
        self.token = token


_PRECEDENCE = {
    "or": 1, "and": 2,
    "==": 3, "!=": 3, "<": 3, "<=": 3, ">": 3, ">=": 3,
    "+": 4, "-": 4,
    "*": 5, "/": 5, "%": 5,
}


class Parser:
    def __init__(self, source: str):
        self.source = source
        self.tokens = lex(source)
        self.i = 0

    @property
    def current(self) -> Token:
        return self.tokens[self.i]

    def peek(self, offset: int = 1) -> Token:
        return self.tokens[min(self.i + offset, len(self.tokens) - 1)]

    def advance(self) -> Token:
        token = self.current
        if token.kind != "EOF":
            self.i += 1
        return token

    def at(self, kind: str, value: object | None = None) -> bool:
        t = self.current
        return t.kind == kind and (value is None or t.value == value)

    def at_word(self, value: str) -> bool:
        return self.at("IDENT", value)

    def expect(self, kind: str, value: object | None = None) -> Token:
        if not self.at(kind, value):
            expected = repr(value) if value is not None else kind
            raise ParseError(f"expected {expected}, found {self.current.value!r}", self.current)
        return self.advance()

    def expect_word(self, value: str) -> Token:
        return self.expect("IDENT", value)

    def skip_nl(self) -> None:
        while self.at("NL") or self.at(";"):
            self.advance()

    def end_statement(self) -> None:
        if self.at(";"):
            self.advance()
            self.skip_nl()
        elif self.at("NL"):
            self.skip_nl()
        elif not self.at("}") and not self.at("EOF"):
            raise ParseError("expected end of statement", self.current)

    def parse(self) -> ast.Program:
        declarations: list[ast.Node] = []
        self.skip_nl()
        start = self.current.start
        while not self.at("EOF"):
            is_public = False
            if self.at_word("pub"):
                self.advance()
                is_public = True
            if self.at_word("shape"):
                decl = self.parse_shape()
            elif self.at_word("enum"):
                decl = self.parse_enum()
            elif self.at_word("fn"):
                decl = self.parse_function()
            elif self.at_word("trait"):
                decl = self.parse_trait()
            elif self.at_word("impl"):
                decl = self.parse_impl()
            elif self.at_word("layout"):
                raise ParseError("layout declarations are reserved but not executable in Tavik 0.1", self.current)
            elif self.at_word("app") or self.at_word("foreign"):
                raise ParseError("app/foreign declarations are not implemented in Tavik 0.1", self.current)
            else:
                raise ParseError("expected a top-level shape or fn declaration", self.current)
            if is_public and hasattr(decl, "is_public"):
                decl.is_public = True
            declarations.append(decl)
            self.skip_nl()
        return ast.Program(start, self.current.end, declarations)

    def parse_qualified_name(self) -> str:
        name = str(self.expect("IDENT").value)
        while self.at("."):
            self.advance()
            name += "." + str(self.expect("IDENT").value)
        return name

    def parse_type(self) -> str:
        name = self.parse_qualified_name()
        if self.at("<"):
            self.advance()
            args = [self.parse_type()]
            while self.at(","):
                self.advance()
                args.append(self.parse_type())
            self.expect(">")
            return f"{name}<{', '.join(args)}>"
        return name

    def parse_type_params(self) -> tuple[list[str], dict[str, list[str]]]:
        if not self.at("<"):
            return [], {}
        self.advance()
        params: list[str] = []
        bounds: dict[str, list[str]] = {}
        while True:
            param = str(self.expect("IDENT").value)
            params.append(param)
            if self.at(":"):
                self.advance()
                names = [self.parse_qualified_name()]
                while self.at("+"):
                    self.advance()
                    names.append(self.parse_qualified_name())
                bounds[param] = names
            if not self.at(","):
                break
            self.advance()
        self.expect(">")
        return params, bounds

    def parse_shape(self) -> ast.ShapeDecl:
        start = self.expect_word("shape").start
        name = str(self.expect("IDENT").value)
        type_params, type_bounds = self.parse_type_params()
        self.skip_nl()
        self.expect("{")
        self.skip_nl()
        fields: list[ast.FieldDecl] = []
        while not self.at("}"):
            fstart = self.current.start
            field_name = str(self.expect("IDENT").value)
            self.expect(":")
            type_name = self.parse_type()
            lower = upper = None
            if self.at_word("between"):
                self.advance()
                lower = self.parse_expression(stop_words={"and"})
                self.expect_word("and")
                upper = self.parse_expression()
            fields.append(ast.FieldDecl(fstart, self.current.start, field_name, type_name, lower, upper))
            if self.at(","):
                self.advance()
                self.skip_nl()
            else:
                self.end_statement()
        end = self.expect("}").end
        return ast.ShapeDecl(start, end, name, fields, type_params, type_bounds)

    def parse_enum(self) -> ast.EnumDecl:
        start = self.expect_word("enum").start
        name = str(self.expect("IDENT").value)
        type_params, type_bounds = self.parse_type_params()
        self.skip_nl()
        self.expect("{")
        self.skip_nl()
        variants: list[ast.EnumVariant] = []
        while not self.at("}"):
            vstart = self.current.start
            vname = str(self.expect("IDENT").value)
            payload: list[str] = []
            if self.at("("):
                self.advance()
                if not self.at(")"):
                    while True:
                        payload.append(self.parse_type())
                        if not self.at(","):
                            break
                        self.advance()
                self.expect(")")
            variants.append(ast.EnumVariant(vstart, self.current.start, vname, payload))
            if self.at(","):
                self.advance()
                self.skip_nl()
            else:
                self.end_statement()
        end = self.expect("}").end
        return ast.EnumDecl(start, end, name, variants, type_params, type_bounds)

    def parse_trait(self) -> ast.TraitDecl:
        start = self.expect_word("trait").start
        name = str(self.expect("IDENT").value)
        self.skip_nl()
        self.expect("{")
        self.skip_nl()
        methods: list[ast.FunctionDecl] = []
        while not self.at("}"):
            mstart = self.expect_word("fn").start
            mname = str(self.expect("IDENT").value)
            type_params, type_bounds = self.parse_type_params()
            self.expect("(")
            params: list[ast.Param] = []
            if not self.at(")"):
                while True:
                    pstart = self.current.start
                    mode = "own"
                    if self.current.kind == "IDENT" and self.current.value in {"own", "view", "viewmut", "share", "inout"}:
                        mode = str(self.advance().value)
                    pname = str(self.expect("IDENT").value)
                    self.expect(":")
                    ptype = self.parse_type()
                    params.append(ast.Param(pstart, self.current.start, pname, ptype, mode))
                    if not self.at(","):
                        break
                    self.advance()
            self.expect(")")
            return_type = "Unit"
            if self.at_word("returns"):
                self.advance()
                return_type = self.parse_type()
            effects: set[str] = set()
            failures: set[str] = set()
            if self.at_word("uses"):
                self.advance()
                while True:
                    effects.add(str(self.expect("IDENT").value))
                    if not self.at(","):
                        break
                    self.advance()
            if self.at_word("fails"):
                self.advance()
                while True:
                    failures.add(str(self.expect("IDENT").value))
                    if not self.at("|"):
                        break
                    self.advance()
            mend = self.current.start
            methods.append(ast.FunctionDecl(
                mstart, mend, mname, params, return_type, effects, failures,
                None, [], [], [], mend, mend, type_params, type_bounds,
            ))
            if self.at(";"):
                self.advance()
            self.skip_nl()
        end = self.expect("}").end
        return ast.TraitDecl(start, end, name, methods)

    def parse_impl(self) -> ast.ImplDecl:
        start = self.expect_word("impl").start
        type_params, type_bounds = self.parse_type_params()
        first = self.parse_type()
        trait_name: str | None = None
        for_type = first
        if self.at_word("for"):
            self.advance()
            trait_name = first
            for_type = self.parse_type()
        elif type_params:
            raise ParseError("generic inherent impl blocks are not supported", self.current)
        self.skip_nl()
        self.expect("{")
        self.skip_nl()
        methods: list[ast.FunctionDecl] = []
        while not self.at("}"):
            methods.append(self.parse_function())
            self.skip_nl()
        end = self.expect("}").end
        return ast.ImplDecl(start, end, trait_name, for_type, methods, type_params, type_bounds)

    def parse_function(self) -> ast.FunctionDecl:
        start = self.expect_word("fn").start
        name = str(self.expect("IDENT").value)
        type_params, type_bounds = self.parse_type_params()
        self.expect("(")
        params: list[ast.Param] = []
        if not self.at(")"):
            while True:
                pstart = self.current.start
                mode = "own"
                if self.current.kind == "IDENT" and self.current.value in {"own", "view", "viewmut", "share", "inout"}:
                    mode = str(self.advance().value)
                pname = str(self.expect("IDENT").value)
                self.expect(":")
                ptype = self.parse_type()
                params.append(ast.Param(pstart, self.current.start, pname, ptype, mode))
                if not self.at(","):
                    break
                self.advance()
        self.expect(")")
        return_type = "Unit"
        if self.at_word("returns"):
            self.advance()
            return_type = self.parse_type()
        effects: set[str] = set()
        failures: set[str] = set()
        within_ns: int | None = None
        requires: list[ast.Node] = []
        ensures: list[ast.Node] = []
        self.skip_nl()
        while True:
            if self.at_word("uses"):
                self.advance()
                while True:
                    effects.add(str(self.expect("IDENT").value))
                    if not self.at(","):
                        break
                    self.advance()
                self.skip_nl()
            elif self.at_word("fails"):
                self.advance()
                while True:
                    failures.add(str(self.expect("IDENT").value))
                    if not self.at("|"):
                        break
                    self.advance()
                self.skip_nl()
            elif self.at_word("within"):
                self.advance()
                tok = self.expect("NUMBER")
                value, suffix = tok.value
                scale = {"ns": 1, "us": 1_000, "ms": 1_000_000, "s": 1_000_000_000}.get(suffix)
                if scale is None:
                    raise ParseError("within requires a duration literal (ns, us, ms, s)", tok)
                within_ns = int(float(value) * scale)
                self.skip_nl()
            elif self.at_word("requires"):
                self.advance()
                requires.append(self.parse_expression())
                self.skip_nl()
            elif self.at_word("ensures"):
                self.advance()
                ensures.append(self.parse_expression())
                self.skip_nl()
            else:
                break
        self.expect("{")
        body_start = self.current.start
        body, close = self.parse_block_contents()
        return ast.FunctionDecl(start, close.end, name, params, return_type, effects, failures,
                                 within_ns, requires, ensures, body, body_start, close.start, type_params,
                                 type_bounds)

    def parse_block_contents(self) -> tuple[list[ast.Node], Token]:
        body: list[ast.Node] = []
        self.skip_nl()
        while not self.at("}") and not self.at("EOF"):
            body.append(self.parse_statement())
            if self.at("NL") or self.at(";"):
                self.skip_nl()
            elif not self.at("}"):
                raise ParseError("expected newline, semicolon, or closing brace after statement", self.current)
        close = self.expect("}")
        return body, close

    def parse_block(self) -> list[ast.Node]:
        self.expect("{")
        body, _ = self.parse_block_contents()
        return body

    def parse_statement(self) -> ast.Node:
        if self.at_word("let") or self.at_word("var"):
            mutable = self.advance().value == "var"
            start = self.tokens[self.i - 1].start
            name = str(self.expect("IDENT").value)
            annotation = None
            if self.at(":"):
                self.advance()
                annotation = self.parse_type()
            self.expect("=")
            value = self.parse_expression()
            return ast.LetStmt(start, value.end, name, annotation, value, mutable)
        if self.at_word("return"):
            start = self.advance().start
            if self.at("NL") or self.at("}"):
                return ast.ReturnStmt(start, self.current.start, None)
            value = self.parse_expression()
            return ast.ReturnStmt(start, value.end, value)
        if self.at_word("if"):
            return self.parse_if()
        if self.at_word("match"):
            return self.parse_match()
        if self.at_word("while"):
            start = self.advance().start
            condition = self.parse_expression()
            self.skip_nl()
            self.expect("{")
            body, close = self.parse_block_contents()
            return ast.WhileStmt(start, close.end, condition, body)
        if self.at_word("arena"):
            start = self.advance().start
            name = str(self.expect("IDENT").value)
            self.skip_nl()
            self.expect("{")
            body, close = self.parse_block_contents()
            return ast.ArenaStmt(start, close.end, name, body)
        expr = self.parse_expression()
        if self.current.kind in {"=", "+=", "-=", "*=", "/="}:
            op = self.advance().kind
            value = self.parse_expression()
            return ast.AssignStmt(expr.start, value.end, expr, op, value)
        return ast.ExprStmt(expr.start, expr.end, expr)

    def parse_if(self) -> ast.Node:
        start = self.expect_word("if").start
        if self.at_word("let"):
            self.advance()
            name = str(self.expect("IDENT").value)
            self.expect("=")
            value = self.parse_expression()
            self.skip_nl()
            self.expect("{")
            then_body, _ = self.parse_block_contents()
            after_then = self.i
            self.skip_nl()
            else_body = None
            if self.at_word("else"):
                self.advance()
                self.skip_nl()
                if self.at("{"):
                    else_body = self.parse_block()
                else:
                    raise ParseError("only else blocks are supported", self.current)
            else:
                self.i = after_then
            end = (else_body[-1].end if else_body else (then_body[-1].end if then_body else self.current.start))
            return ast.IfLetStmt(start, end, name, value, then_body, else_body)
        condition = self.parse_expression()
        self.skip_nl()
        self.expect("{")
        then_body, _ = self.parse_block_contents()
        after_then = self.i
        self.skip_nl()
        else_body = None
        if self.at_word("else"):
            self.advance()
            self.skip_nl()
            if self.at("{"):
                else_body = self.parse_block()
            elif self.at_word("if"):
                nested = self.parse_if()
                else_body = [nested]
            else:
                raise ParseError("expected else block or else if", self.current)
        else:
            self.i = after_then
        end = (else_body[-1].end if else_body else (then_body[-1].end if then_body else self.current.start))
        return ast.IfStmt(start, end, condition, then_body, else_body)

    def parse_match(self) -> ast.MatchStmt:
        start = self.expect_word("match").start
        value = self.parse_expression()
        self.skip_nl()
        self.expect("{")
        self.skip_nl()
        arms: list[ast.MatchArm] = []
        while not self.at("}") and not self.at("EOF"):
            arm_start = self.current.start
            pattern = self.parse_pattern()
            guard = None
            if self.at_word("if"):
                self.advance()
                guard = self.parse_expression()
            self.expect("=>")
            self.skip_nl()
            self.expect("{")
            body, close = self.parse_block_contents()
            arms.append(ast.MatchArm(arm_start, close.end, pattern, body, guard))
            if self.at(","):
                self.advance()
            self.skip_nl()
            if self.at(";") or self.at("NL"):
                self.skip_nl()
        close = self.expect("}")
        return ast.MatchStmt(start, close.end, value, arms)

    def parse_pattern(self) -> ast.MatchPattern:
        start = self.current.start
        if self.at("IDENT", "_"):
            self.advance()
            return ast.MatchPattern(start, self.current.start, None, None, [], kind="wildcard")
        if self.at("("):
            self.advance()
            items = [self.parse_pattern()]
            while self.at(","):
                self.advance()
                if self.at(")"):
                    break
                items.append(self.parse_pattern())
            close = self.expect(")")
            if len(items) == 1:
                return items[0]
            return ast.MatchPattern(start, close.end, None, None, [], kind="tuple", items=items)
        if self.at("-") or self.at("NUMBER") or self.at("STRING"):
            negative = False
            if self.at("-"):
                negative = True
                self.advance()
            tok = self.current
            if tok.kind == "NUMBER":
                self.advance()
                value, suffix = tok.value
                if suffix:
                    raise ParseError("quantity suffixes are not supported in match patterns", tok)
                if negative:
                    value = -value
                typ = "Float" if isinstance(value, float) else "Int"
                return ast.MatchPattern(start, tok.end, None, None, [], kind="literal", literal=value, literal_type=typ)
            if not negative and tok.kind == "STRING":
                self.advance()
                return ast.MatchPattern(start, tok.end, None, None, [], kind="literal", literal=tok.value, literal_type="Text")
            raise ParseError("expected numeric or string literal pattern", tok)
        if self.at("IDENT") and self.current.value in {"true", "false"}:
            tok = self.advance()
            return ast.MatchPattern(start, tok.end, None, None, [], kind="literal",
                                    literal=tok.value == "true", literal_type="Bool")
        if self.at("IDENT") and self.current.value == "none":
            tok = self.advance()
            return ast.MatchPattern(start, tok.end, None, None, [], kind="literal", literal=None, literal_type="None")
        if self.at("IDENT"):
            name = str(self.advance().value)
            if name in {"some", "ok", "err"} and self.at("("):
                self.advance()
                items: list[ast.MatchPattern] = []
                if not self.at(")"):
                    while True:
                        items.append(self.parse_pattern())
                        if not self.at(","):
                            break
                        self.advance()
                close = self.expect(")")
                bindings = [item.name for item in items if item.kind == "binding" and item.name]
                return ast.MatchPattern(start, close.end, None, None, bindings,
                                        kind="constructor", items=items, name=name)
            if self.at("."):
                parts = [name]
                while self.at("."):
                    self.advance()
                    parts.append(str(self.expect("IDENT").value))
                variant = parts[-1]
                enum_name = ".".join(parts[:-1])
                items: list[ast.MatchPattern] = []
                if self.at("("):
                    self.advance()
                    if not self.at(")"):
                        while True:
                            items.append(self.parse_pattern())
                            if not self.at(","):
                                break
                            self.advance()
                    self.expect(")")
                bindings = [item.name for item in items if item.kind == "binding" and item.name]
                end = items[-1].end if items else self.current.start
                return ast.MatchPattern(start, end, enum_name, variant, bindings, kind="variant", items=items)
            return ast.MatchPattern(start, self.current.start, None, None, [], kind="binding", name=name)
        raise ParseError("expected match pattern", self.current)

    def parse_expression(self, min_prec: int = 0, stop_words: set[str] | None = None) -> ast.Node:
        stop_words = stop_words or set()
        left = self.parse_prefix(stop_words)
        while True:
            tok = self.current
            if tok.kind == "NL" or tok.kind in {"EOF", ")", "]", "}", ",", ":", ";", "=>"}:
                break
            if tok.kind == ".":
                if 6 < min_prec:
                    break
                self.advance()
                field = str(self.expect("IDENT").value)
                left = ast.FieldAccess(left.start, self.current.start, left, field)
                continue
            if tok.kind == "(":
                if 6 < min_prec:
                    break
                self.advance()
                args: list[ast.Argument] = []
                if not self.at(")"):
                    while True:
                        arg_start = self.current.start
                        arg_name = None
                        if self.at("IDENT") and self.peek().kind == ":":
                            arg_name = str(self.advance().value)
                            self.advance()
                        arg_value = self.parse_expression()
                        args.append(ast.Argument(arg_start, arg_value.end, arg_name, arg_value))
                        if not self.at(","):
                            break
                        self.advance()
                close = self.expect(")")
                left = ast.Call(left.start, close.end, left, args)
                continue
            if tok.kind == "IDENT" and tok.value == "between" and 3 >= min_prec and "between" not in stop_words:
                self.advance()
                lower = self.parse_expression(4, stop_words={"and"})
                self.expect_word("and")
                upper = self.parse_expression(4, stop_words=stop_words | {"and"})
                left = ast.Between(left.start, upper.end, left, lower, upper)
                continue
            op = str(tok.value) if tok.kind == "IDENT" and tok.value in {"and", "or"} else tok.kind
            if tok.kind == "IDENT" and tok.value in stop_words:
                break
            prec = _PRECEDENCE.get(op)
            if prec is None or prec < min_prec:
                break
            self.advance()
            right = self.parse_expression(prec + 1, stop_words)
            left = ast.Binary(left.start, right.end, left, op, right)
        return left

    def parse_prefix(self, stop_words: set[str]) -> ast.Node:
        tok = self.current
        if tok.kind in {"-", "!"} or (tok.kind == "IDENT" and tok.value in {"not", "try"}):
            self.advance()
            value = self.parse_expression(6, stop_words)
            return ast.Unary(tok.start, value.end, str(tok.value), value)
        if tok.kind == "NUMBER":
            self.advance()
            value, suffix = tok.value
            if suffix:
                from .values import quantity_from_literal
                q, type_name = quantity_from_literal(value, suffix)
                return ast.Literal(tok.start, tok.end, q, type_name)
            typ = "Float" if isinstance(value, float) else "Int"
            return ast.Literal(tok.start, tok.end, value, typ)
        if tok.kind == "STRING":
            self.advance()
            return ast.Literal(tok.start, tok.end, tok.value, "Text")
        if tok.kind == "IDENT":
            self.advance()
            if tok.value in {"true", "false"}:
                return ast.Literal(tok.start, tok.end, tok.value == "true", "Bool")
            if tok.value == "none":
                return ast.Literal(tok.start, tok.end, None, "None")
            return ast.Name(tok.start, tok.end, str(tok.value))
        if tok.kind == "(":
            self.advance()
            expr = self.parse_expression()
            if self.at(","):
                items = [expr]
                while self.at(","):
                    self.advance()
                    if self.at(")"):
                        break
                    items.append(self.parse_expression())
                close = self.expect(")")
                return ast.TupleExpr(tok.start, close.end, items)
            self.expect(")")
            return expr
        raise ParseError("expected expression", tok)


def parse(source: str) -> ast.Program:
    return Parser(source).parse()
