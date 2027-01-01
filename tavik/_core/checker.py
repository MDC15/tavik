"""Static checker for Tavik's first runnable subset."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any
from . import ast
from .diagnostics import Diagnostic
from ..traits import impl_function_name

BUILTINS: dict[str, dict[str, Any]] = {
    "min": {"params": ["T", "T"], "return": "T", "effects": set(), "fails": set()},
    "max": {"params": ["T", "T"], "return": "T", "effects": set(), "fails": set()},
    "abs": {"params": ["T"], "return": "T", "effects": set(), "fails": set()},
    "len": {"params": ["Text"], "return": "Int", "effects": set(), "fails": set()},
    "print": {"params": ["T"], "return": "Unit", "effects": {"io"}, "fails": set()},
    "assert": {"params": ["Bool"], "return": "Unit", "effects": set(), "fails": set()},
    "some": {"params": ["T"], "return": "Option<T>", "effects": set(), "fails": set()},
    "ok": {"params": ["T"], "return": "Result<T, Unknown>", "effects": set(), "fails": set()},
    "err": {"params": ["T"], "return": "Result<Unknown, T>", "effects": set(), "fails": set()},
    # std::string builtins (UTF-8 byte-oriented, consistent with len())
    "string.len": {"params": ["Text"], "return": "Int", "effects": set(), "fails": set()},
    "string.contains": {"params": ["Text", "Text"], "return": "Bool", "effects": set(), "fails": set()},
    "string.starts_with": {"params": ["Text", "Text"], "return": "Bool", "effects": set(), "fails": set()},
    "string.ends_with": {"params": ["Text", "Text"], "return": "Bool", "effects": set(), "fails": set()},
    "string.concat": {"params": ["Text", "Text"], "return": "Text", "effects": set(), "fails": set()},
    # std::math builtins
    "math.sqrt": {"params": ["Float"], "return": "Float", "effects": set(), "fails": set()},
    "math.pow": {"params": ["Float", "Float"], "return": "Float", "effects": set(), "fails": set()},
    "math.floor": {"params": ["Float"], "return": "Int", "effects": set(), "fails": set()},
    "math.ceil": {"params": ["Float"], "return": "Int", "effects": set(), "fails": set()},
    "math.sin": {"params": ["Float"], "return": "Float", "effects": set(), "fails": set()},
    "math.cos": {"params": ["Float"], "return": "Float", "effects": set(), "fails": set()},
    "math.log": {"params": ["Float"], "return": "Float", "effects": set(), "fails": set()},
    "math.exp": {"params": ["Float"], "return": "Float", "effects": set(), "fails": set()},
    "net.get": {"params": ["Text"], "return": "Text", "effects": {"net"}, "fails": {"NetworkError"}},
    "disk.read": {"params": ["Text"], "return": "Text", "effects": {"disk"}, "fails": {"IoError"}},
    "ui.submit": {"params": ["T"], "return": "Unit", "effects": {"ui"}, "fails": set()},
}

NUMERIC = {"Int", "Float", "Duration", "Bytes", "Length", "Frequency", "Percent"}
DIMENSION_TYPES = {"Duration", "Bytes", "Length", "Frequency", "Percent"}


def split_type_args(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(text):
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(text[start:index].strip())
            start = index + 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


def parse_generic_type(type_name: str) -> tuple[str, list[str]] | None:
    if "<" not in type_name or not type_name.endswith(">"):
        return None
    name, rest = type_name.split("<", 1)
    return name.strip(), split_type_args(rest[:-1])




@dataclass
class VarInfo:
    type_name: str
    mutable: bool = False
    mode: str = "own"

@dataclass
class FunctionInfo:
    decl: ast.FunctionDecl
    direct_effects: set[str] = field(default_factory=set)
    direct_failures: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)
    transitive_effects: set[str] = field(default_factory=set)
    transitive_failures: set[str] = field(default_factory=set)


class TypeChecker:
    def __init__(self, program: ast.Program, file: str = "<memory>"):
        self.program = program
        self.file = file
        self.diagnostics: list[Diagnostic] = []
        self.shapes: dict[str, ast.ShapeDecl] = {}
        self.enums: dict[str, ast.EnumDecl] = {}
        self.functions: dict[str, FunctionInfo] = {}
        self.scopes: list[dict[str, VarInfo]] = []
        self.current_fn: FunctionInfo | None = None
        self.current_return = "Unit"
        self.try_depth = 0
        self.node_ids: dict[int, str] = {}
        self.moved_variables: set[str] = set()
        self.current_type_params: set[str] = set()
        self.current_type_bounds: dict[str, list[str]] = {}
        self.traits: dict[str, ast.TraitDecl] = {}
        self.impls: list[ast.ImplDecl] = []

    def add_diag(self, code: str, message: str, node: ast.Node, severity: str = "error", suggestions=None, call_path=None):
        line = self.program_line(node.start)
        column = self.program_column(node.start)
        node_id = self.node_ids.get((node.start, node.end))
        self.diagnostics.append(Diagnostic(code, severity, message, self.file, node.start, node.end,
                                           line, column, node_id, suggestions or [], call_path or []))

    def program_line(self, offset: int) -> int:
        # Parser source is attached by check_source; fallback still points at line 1.
        source = getattr(self, "source", "")
        return source.count("\n", 0, offset) + 1

    def program_column(self, offset: int) -> int:
        source = getattr(self, "source", "")
        last = source.rfind("\n", 0, offset)
        return offset - last

    def push(self): self.scopes.append({})
    def pop(self): self.scopes.pop()
    def define(self, name: str, info: VarInfo, node: ast.Node):
        if not self.scopes:
            self.push()
        if name in self.scopes[-1]:
            self.add_diag("NAME_DUPLICATE_001", f"'{name}' is already declared in this scope", node)
        self.scopes[-1][name] = info
    def lookup(self, name: str) -> VarInfo | None:
        for scope in reversed(self.scopes):
            if name in scope: return scope[name]
        return None

    def check(self, source: str = "") -> list[Diagnostic]:
        self.source = source
        from .node_index import build_index
        try:
            idx = build_index(self.program, source, self.file)
            self.node_ids = {(n["start"], n["end"]): n["node_id"] for n in idx["nodes"]}
        except Exception:
            self.node_ids = {}
        for decl in self.program.declarations:
            if isinstance(decl, ast.ShapeDecl):
                if decl.name in self.shapes or decl.name in self.enums or decl.name in self.functions:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate declaration '{decl.name}'", decl)
                self.shapes[decl.name] = decl
            elif isinstance(decl, ast.EnumDecl):
                if decl.name in self.shapes or decl.name in self.enums or decl.name in self.functions:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate declaration '{decl.name}'", decl)
                self.enums[decl.name] = decl
            elif isinstance(decl, ast.FunctionDecl):
                if decl.name in self.shapes or decl.name in self.enums or decl.name in self.functions:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate declaration '{decl.name}'", decl)
                self.functions[decl.name] = FunctionInfo(decl)
            elif isinstance(decl, ast.TraitDecl):
                if decl.name in self.traits:
                    self.add_diag("DECL_DUPLICATE_001", f"duplicate trait declaration '{decl.name}'", decl)
                self.traits[decl.name] = decl
            elif isinstance(decl, ast.ImplDecl):
                self.impls.append(decl)
        self._validate_traits_and_impls()
        for shape in self.shapes.values():
            self._validate_type_bounds(shape.name, shape.type_params, shape.type_bounds, shape)
        for enum_decl in self.enums.values():
            self._validate_type_bounds(enum_decl.name, enum_decl.type_params, enum_decl.type_bounds, enum_decl)
        for info in self.functions.values():
            self._validate_type_bounds(info.decl.name, info.decl.type_params,
                                       info.decl.type_bounds, info.decl)
        for shape in self.shapes.values():
            if len(set(shape.type_params)) != len(shape.type_params):
                self.add_diag("TYPE_PARAM_DUPLICATE_001",
                              f"shape '{shape.name}' has duplicate type parameters", shape)
            self.current_type_params = set(shape.type_params)
            seen_fields = set()
            for field_decl in shape.fields:
                if field_decl.name in seen_fields:
                    self.add_diag("FIELD_DUPLICATE_001", f"duplicate field '{field_decl.name}' in shape {shape.name}", field_decl)
                seen_fields.add(field_decl.name)
                if not self.valid_type(field_decl.type_name):
                    self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{field_decl.type_name}'", field_decl)
            self.current_type_params = set()
        for enum_decl in self.enums.values():
            if len(set(enum_decl.type_params)) != len(enum_decl.type_params):
                self.add_diag("TYPE_PARAM_DUPLICATE_001",
                              f"enum '{enum_decl.name}' has duplicate type parameters", enum_decl)
            self.current_type_params = set(enum_decl.type_params)
            if not enum_decl.variants:
                self.add_diag("ENUM_EMPTY_001", f"enum '{enum_decl.name}' must declare at least one variant", enum_decl)
            seen_variants: set[str] = set()
            for variant in enum_decl.variants:
                if variant.name in seen_variants:
                    self.add_diag("ENUM_VARIANT_DUPLICATE_001", f"duplicate variant '{variant.name}' in enum {enum_decl.name}", variant)
                seen_variants.add(variant.name)
                for payload_type in variant.payload_types:
                    if not self.valid_type(payload_type):
                        self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{payload_type}'", variant)
            self.current_type_params = set()
        for info in self.functions.values():
            self.check_function(info)
        self._compute_transitive_effects()
        for name, info in self.functions.items():
            missing = info.transitive_effects - info.decl.effects
            if missing:
                self.add_diag("EFFECT_MISSING_001",
                              f"function '{name}' must declare effects: {', '.join(sorted(missing))}", info.decl,
                              suggestions=[{"kind": "add_uses", "description": f"Declare uses {', '.join(sorted(missing))}"}])
            if info.decl.within_ns is not None and info.decl.within_ns <= 8_000_000:
                blocked = info.transitive_effects & {"disk", "process"}
                if blocked:
                    self.add_diag("EFFECT_DEADLINE_001",
                                  f"function '{name}' has a tight deadline but reaches blocking effect(s): {', '.join(sorted(blocked))}",
                                  info.decl,
                                  suggestions=[{"kind": "move_io_outside_frame", "description": "Perform blocking I/O before entering the frame-critical function"}])
            missing_failures = info.transitive_failures - info.decl.failures
            if missing_failures:
                self.add_diag("ERROR_MISSING_001",
                              f"function '{name}' must declare failures: {', '.join(sorted(missing_failures))}", info.decl,
                              suggestions=[{"kind": "add_fails", "description": f"Declare fails {' | '.join(sorted(missing_failures))}"}])
        return self.diagnostics

    def _compute_transitive_effects(self):
        for info in self.functions.values():
            info.transitive_effects = set(info.direct_effects)
            info.transitive_failures = set(info.direct_failures)
        changed = True
        while changed:
            changed = False
            for info in self.functions.values():
                e, f = set(info.transitive_effects), set(info.transitive_failures)
                for target in info.calls:
                    if target in self.functions:
                        e |= self.functions[target].transitive_effects
                        f |= self.functions[target].transitive_failures
                if e != info.transitive_effects or f != info.transitive_failures:
                    info.transitive_effects, info.transitive_failures = e, f
                    changed = True

    def _validate_type_bounds(self, owner: str, type_params: list[str],
                              type_bounds: dict[str, list[str]], node: ast.Node) -> None:
        known = set(type_params)
        for param, traits in type_bounds.items():
            if param not in known:
                self.add_diag("TYPE_PARAM_UNKNOWN_001",
                              f"bound refers to unknown type parameter '{param}' in {owner}", node)
            seen: set[str] = set()
            for trait_name in traits:
                if trait_name in seen:
                    self.add_diag("TRAIT_BOUND_DUPLICATE_001",
                                  f"duplicate trait bound '{trait_name}' on '{param}'", node)
                seen.add(trait_name)
                if trait_name not in self.traits:
                    self.add_diag("TRAIT_UNKNOWN_001",
                                  f"unknown trait '{trait_name}' in bound for '{param}'", node)

    def _validate_traits_and_impls(self) -> None:
        for trait in self.traits.values():
            seen: set[str] = set()
            previous = set(self.current_type_params)
            self.current_type_params.add("Self")
            for method in trait.methods:
                if method.name in seen:
                    self.add_diag("TRAIT_METHOD_DUPLICATE_001",
                                  f"duplicate method '{method.name}' in trait '{trait.name}'", method)
                seen.add(method.name)
                if not method.params:
                    self.add_diag("TRAIT_METHOD_RECEIVER_001",
                                  f"trait method '{method.name}' must declare a receiver parameter", method)
                elif method.params[0].type_name != "Self":
                    self.add_diag("TRAIT_METHOD_RECEIVER_001",
                                  f"trait method '{method.name}' receiver must have type 'Self', found '{method.params[0].type_name}'",
                                  method.params[0])
                for param in method.params:
                    if not self.valid_type(param.type_name):
                        self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{param.type_name}'", param)
                if not self.valid_type(method.return_type):
                    self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{method.return_type}'", method)
            self.current_type_params = previous
        seen_trait_impls: set[tuple[str, str]] = set()
        for impl in self.impls:
            if impl.type_params:
                self.add_diag("TRAIT_IMPL_GENERIC_001",
                              "generic impl blocks are not supported yet", impl)
                continue
            previous_params = set(self.current_type_params)
            self.current_type_params = set()
            if not self.valid_type(impl.for_type):
                self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{impl.for_type}'", impl)
            self.current_type_params = previous_params
            seen_methods: set[str] = set()
            for method in impl.methods:
                if method.name in seen_methods:
                    self.add_diag("TRAIT_METHOD_DUPLICATE_001",
                                  f"duplicate method '{method.name}' in impl block", method)
                seen_methods.add(method.name)
                if not method.params:
                    self.add_diag("TRAIT_METHOD_RECEIVER_001",
                                  f"impl method '{method.name}' must declare a receiver parameter", method)
                elif method.params[0].type_name != impl.for_type:
                    self.add_diag("TRAIT_IMPL_RECEIVER_001",
                                  f"impl method '{method.name}' receiver must have type '{impl.for_type}', found '{method.params[0].type_name}'",
                                  method.params[0])
            if impl.trait_name is None:
                continue
            trait = self.traits.get(impl.trait_name)
            if trait is None:
                self.add_diag("TRAIT_UNKNOWN_001",
                              f"unknown trait '{impl.trait_name}' in impl block", impl)
                continue
            key = (impl.trait_name, impl.for_type)
            if key in seen_trait_impls:
                self.add_diag("TRAIT_IMPL_DUPLICATE_001",
                              f"duplicate impl of trait '{impl.trait_name}' for '{impl.for_type}'", impl)
            seen_trait_impls.add(key)
            trait_methods = {method.name: method for method in trait.methods}
            impl_methods = {method.name: method for method in impl.methods}
            for method_name, trait_method in trait_methods.items():
                impl_method = impl_methods.get(method_name)
                if impl_method is None:
                    self.add_diag("TRAIT_IMPL_MISSING_001",
                                  f"impl of trait '{trait.name}' for '{impl.for_type}' is missing method '{method_name}'",
                                  impl)
                    continue
                expected_params = [
                    (param.mode, "Self" if param.type_name == "Self" else param.type_name)
                    for param in trait_method.params
                ]
                actual_params = [(param.mode, param.type_name) for param in impl_method.params]
                expected_return = trait_method.return_type
                if len(expected_params) != len(actual_params):
                    self.add_diag("TRAIT_IMPL_SIGNATURE_001",
                                  f"method '{method_name}' in impl of '{trait.name}' has wrong parameter count",
                                  impl_method)
                else:
                    for index, ((emode, etype), (amode, atype)) in enumerate(zip(expected_params, actual_params)):
                        expected_type = impl.for_type if etype == "Self" else etype
                        if expected_type != atype or emode != amode:
                            self.add_diag("TRAIT_IMPL_SIGNATURE_001",
                                          f"method '{method_name}' parameter {index + 1} mismatch: expected {emode} {expected_type}, found {amode} {atype}",
                                          impl_method.params[index])
                expected_return = impl.for_type if expected_return == "Self" else expected_return
                if expected_return != impl_method.return_type:
                    self.add_diag("TRAIT_IMPL_SIGNATURE_001",
                                  f"method '{method_name}' return type mismatch: expected {expected_return}, found {impl_method.return_type}",
                                  impl_method)
                missing_effects = trait_method.effects - impl_method.effects
                if missing_effects:
                    self.add_diag("TRAIT_IMPL_SIGNATURE_001",
                                  f"method '{method_name}' must declare trait effects: {', '.join(sorted(missing_effects))}",
                                  impl_method)
            for method_name in impl_methods:
                if method_name not in trait_methods:
                    self.add_diag("TRAIT_METHOD_UNKNOWN_001",
                                  f"method '{method_name}' is not part of trait '{trait.name}'", impl_methods[method_name])

    def _find_trait_method(self, trait_name: str, method_name: str) -> tuple[ast.TraitDecl, ast.FunctionDecl] | None:
        trait = self.traits.get(trait_name)
        if trait is None:
            return None
        for method in trait.methods:
            if method.name == method_name:
                return trait, method
        return None

    def _impls_for_method(self, type_name: str, method_name: str) -> list[tuple[ast.ImplDecl, ast.FunctionDecl]]:
        found: list[tuple[ast.ImplDecl, ast.FunctionDecl]] = []
        for impl in self.impls:
            if impl.for_type != type_name:
                continue
            for method in impl.methods:
                if method.name == method_name:
                    found.append((impl, method))
        return found

    def _type_implements_trait(self, type_name: str, trait_name: str) -> bool:
        for impl in self.impls:
            if impl.trait_name == trait_name and impl.for_type == type_name:
                return True
        return False

    def _check_method_call(self, node: ast.Call) -> str | None:
        if not isinstance(node.callee, ast.FieldAccess):
            return None
        receiver_node = node.callee.target
        receiver_type = self.infer(receiver_node)
        method_name = node.callee.name
        if receiver_type in self.current_type_params:
            bounds = self.current_type_bounds.get(receiver_type, [])
            candidates: list[tuple[ast.TraitDecl, ast.FunctionDecl, str]] = []
            for trait_name in bounds:
                found = self._find_trait_method(trait_name, method_name)
                if found is not None:
                    candidates.append((found[0], found[1], trait_name))
            if not candidates:
                self.add_diag("TRAIT_BOUND_001",
                              f"type parameter '{receiver_type}' has no trait bound providing method '{method_name}'",
                              node.callee)
                for arg in node.arguments:
                    self.infer(arg.value)
                return "Error"
            if len(candidates) > 1:
                self.add_diag("TRAIT_METHOD_AMBIGUOUS_001",
                              f"method '{method_name}' is provided by multiple bounds on '{receiver_type}'",
                              node.callee)
                for arg in node.arguments:
                    self.infer(arg.value)
                return "Error"
            trait, method, _trait_name = candidates[0]
            args = list(node.arguments)
            mapping = self.check_call_args(method.params[1:], args, node, method.type_params,
                                           method.type_bounds)
            return_type = self._substitute_type(method.return_type, mapping)
            return_type = self._substitute_type(return_type, {"Self": receiver_type})
            return return_type
        matches = self._impls_for_method(receiver_type, method_name)
        if not matches:
            self.add_diag("TRAIT_METHOD_UNKNOWN_001",
                          f"no impl provides method '{method_name}' for type '{receiver_type}'",
                          node.callee)
            for arg in node.arguments:
                self.infer(arg.value)
            return "Error"
        if len(matches) > 1:
            self.add_diag("TRAIT_METHOD_AMBIGUOUS_001",
                          f"method '{method_name}' for type '{receiver_type}' is provided by multiple impls",
                          node.callee)
            for arg in node.arguments:
                self.infer(arg.value)
            return "Error"
        impl, method = matches[0]
        args = list(node.arguments)
        mapping = self.check_call_args(method.params[1:], args, node, method.type_params,
                                       method.type_bounds)
        if self.current_fn:
            self.current_fn.calls.add(impl_function_name(impl.trait_name, impl.for_type, method.name))
        return self._substitute_type(method.return_type, mapping)

    def check_function(self, info: FunctionInfo):
        self.current_fn = info
        self.moved_variables = set()
        self.current_type_params = set(info.decl.type_params)
        self.current_type_bounds = {key: list(value) for key, value in info.decl.type_bounds.items()}
        if len(set(info.decl.type_params)) != len(info.decl.type_params):
            self.add_diag("TYPE_PARAM_DUPLICATE_001",
                          f"function '{info.decl.name}' has duplicate type parameters", info.decl)
        self.current_return = info.decl.return_type
        self.push()
        for param in info.decl.params:
            if not self.valid_type(param.type_name):
                self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{param.type_name}'", param)
            self.define(param.name, VarInfo(param.type_name, mutable=(param.mode in {"inout", "viewmut"}), mode=param.mode), param)
        for contract in info.decl.requires + info.decl.ensures:
            typ = self.infer(contract)
            if typ != "Bool":
                self.add_diag("CONTRACT_TYPE_001", f"contract must have type Bool, found {typ}", contract)
        self.check_block(info.decl.body, new_scope=False)
        if info.decl.return_type != "Unit" and not self.block_always_returns(info.decl.body):
            self.add_diag("TYPE_RETURN_MISSING_001", f"function '{info.decl.name}' may finish without returning {info.decl.return_type}", info.decl)
        self.pop()
        self.current_type_params = set()
        self.current_type_bounds = {}

    def block_always_returns(self, statements: list[ast.Node]) -> bool:
        for stmt in statements:
            if isinstance(stmt, ast.ReturnStmt):
                return True
            if isinstance(stmt, ast.IfStmt) and stmt.else_body is not None:
                if self.block_always_returns(stmt.then_body) and self.block_always_returns(stmt.else_body):
                    return True
            if isinstance(stmt, ast.IfLetStmt) and stmt.else_body is not None:
                if self.block_always_returns(stmt.then_body) and self.block_always_returns(stmt.else_body):
                    return True
            if isinstance(stmt, ast.MatchStmt) and stmt.arms:
                value_type = self.infer_for_analysis(stmt.value)
                patterns = [arm.pattern for arm in stmt.arms if arm.guard is None]
                exhaustive = self._patterns_exhaustive(patterns, value_type)
                if exhaustive and all(self.block_always_returns(arm.body) for arm in stmt.arms):
                    return True
        return False

    def infer_with_expected(self, node: ast.Node, expected: str | None) -> str:
        if expected:
            if isinstance(node, ast.FieldAccess):
                qname = self.qualified_name(node)
                if qname and "." in qname:
                    enum_name, variant_name = qname.rsplit(".", 1)
                    enum_decl = self.enums.get(enum_name)
                    if enum_decl is not None and enum_decl.type_params:
                        variant = next((v for v in enum_decl.variants if v.name == variant_name), None)
                        if variant is not None and not variant.payload_types:
                            generic = parse_generic_type(expected)
                            if generic is not None and generic[0] == enum_name and len(generic[1]) == len(enum_decl.type_params):
                                return expected
        return self.infer(node)

    def infer_for_analysis(self, node: ast.Node) -> str:
        # Non-mutating type probe for control-flow analysis; suppress diagnostics.
        saved = list(self.diagnostics)
        try:
            return self.infer(node)
        finally:
            self.diagnostics = saved

    def check_block(self, statements: list[ast.Node], new_scope: bool = True):
        if new_scope: self.push()
        for stmt in statements:
            if isinstance(stmt, ast.LetStmt):
                if stmt.annotation and not self.valid_type(stmt.annotation):
                    self.add_diag("TYPE_UNKNOWN_001", f"unknown type '{stmt.annotation}'", stmt)
                value_type = self.infer_with_expected(stmt.value, stmt.annotation)
                if isinstance(stmt.value, ast.Name) and not self.is_copy_type(value_type):
                    source_info = self.lookup(stmt.value.value)
                    if source_info and source_info.mode in {"view", "viewmut", "share", "inout"}:
                        self.add_diag("OWNERSHIP_MOVE_BORROWED_001", f"cannot move borrowed value '{stmt.value.value}'", stmt.value)
                    else:
                        self.moved_variables.add(stmt.value.value)
                target_type = stmt.annotation or value_type
                if stmt.annotation and not self.assignable(value_type, stmt.annotation):
                    self.add_diag("TYPE_MISMATCH_001", f"cannot assign {value_type} to {stmt.annotation}", stmt.value)
                self.define(stmt.name, VarInfo(target_type, stmt.mutable), stmt)
            elif isinstance(stmt, ast.AssignStmt):
                if stmt.operator == "=" and isinstance(stmt.target, ast.Name):
                    info = self.lookup(stmt.target.value)
                    target_type = info.type_name if info is not None else self.infer(stmt.target)
                else:
                    target_type = self.infer(stmt.target)
                if not self.is_mutable_target(stmt.target):
                    self.add_diag("OWNERSHIP_MUTATION_001", "assignment requires a mutable binding or inout parameter", stmt.target,
                                  suggestions=[{"kind": "use_var_or_inout", "description": "Use var for a local binding or inout for a mutable parameter"}])
                value_type = self.infer_with_expected(stmt.value, target_type)
                if stmt.operator == "=":
                    if not self.assignable(value_type, target_type):
                        self.add_diag("TYPE_MISMATCH_001", f"cannot assign {value_type} to {target_type}", stmt.value)
                    place = self.place_path(stmt.target)
                    if place:
                        self.moved_variables.discard(place.split(".", 1)[0])
                else:
                    op = stmt.operator[0]
                    result = self.binary_type(target_type, op, value_type, stmt)
                    if not self.assignable(result, target_type):
                        self.add_diag("TYPE_MISMATCH_002", f"compound assignment produces {result}, expected {target_type}", stmt)
            elif isinstance(stmt, ast.WhileStmt):
                cond = self.infer(stmt.condition)
                if cond != "Bool": self.add_diag("TYPE_CONDITION_001", f"while condition must be Bool, found {cond}", stmt.condition)
                self.check_block(stmt.body)
            elif isinstance(stmt, ast.IfStmt):
                cond = self.infer(stmt.condition)
                if cond != "Bool": self.add_diag("TYPE_CONDITION_001", f"if condition must be Bool, found {cond}", stmt.condition)
                before_moves = set(self.moved_variables)
                self.check_block(stmt.then_body)
                then_moves = set(self.moved_variables)
                self.moved_variables = set(before_moves)
                if stmt.else_body is not None:
                    self.check_block(stmt.else_body)
                    else_moves = set(self.moved_variables)
                    self.moved_variables = then_moves | else_moves
                else:
                    self.moved_variables = before_moves | then_moves
            elif isinstance(stmt, ast.IfLetStmt):
                source_type = self.infer(stmt.value)
                inner = self.bind_inner(source_type)
                if inner is None:
                    self.add_diag("TYPE_OPTION_001", f"if let requires Option<T> or Result<T, E>, found {source_type}", stmt.value)
                    inner = "Error"
                before_moves = set(self.moved_variables)
                self.push(); self.define(stmt.name, VarInfo(inner, mutable=False, mode="view"), stmt)
                self.check_block(stmt.then_body, new_scope=False); self.pop()
                then_moves = set(self.moved_variables)
                self.moved_variables = set(before_moves)
                if stmt.else_body is not None:
                    self.check_block(stmt.else_body)
                    self.moved_variables |= then_moves
                else:
                    self.moved_variables = before_moves | then_moves
            elif isinstance(stmt, ast.MatchStmt):
                self.check_match(stmt)
            elif isinstance(stmt, ast.ReturnStmt):
                if stmt.value is not None:
                    place = self.place_path(stmt.value)
                    if place:
                        root = place.split(".", 1)[0]
                        source_info = self.lookup(root)
                        if source_info and source_info.mode in {"view", "viewmut", "share", "inout"} and not self.is_copy_type(self.lookup(root).type_name if "." not in place else self.infer(stmt.value)):
                            self.add_diag("OWNERSHIP_BORROW_ESCAPE_001", f"borrowed value '{root}' cannot escape through a return", stmt.value)
                actual = "Unit" if stmt.value is None else self.infer_with_expected(stmt.value, self.current_return)
                if not self.assignable(actual, self.current_return):
                    self.add_diag("TYPE_RETURN_001", f"function returns {self.current_return}, but this return has type {actual}", stmt)
            elif isinstance(stmt, ast.ExprStmt):
                self.infer(stmt.expression)
            elif isinstance(stmt, ast.ArenaStmt):
                self.push(); self.check_block(stmt.body, new_scope=False); self.pop()

        if new_scope: self.pop()

    def valid_type(self, t: str) -> bool:
        if t in {"Bool", "Int", "Float", "Text", "Unit", "Duration", "Bytes", "Length", "Frequency", "Percent", "Vec2", "Error"}:
            return True
        if t in self.current_type_params:
            return True
        generic = parse_generic_type(t)
        if generic is not None:
            name, args = generic
            if name == "Option":
                return len(args) == 1 and self.valid_type(args[0])
            if name == "Result":
                return len(args) == 2 and all(self.valid_type(arg) for arg in args)
            if name == "Tuple":
                return len(args) >= 2 and all(self.valid_type(arg) for arg in args)
            if name in self.shapes:
                decl = self.shapes[name]
                return len(args) == len(decl.type_params) and all(self.valid_type(arg) for arg in args)
            if name in self.enums:
                decl = self.enums[name]
                return len(args) == len(decl.type_params) and all(self.valid_type(arg) for arg in args)
            return False
        if t in self.shapes:
            return not self.shapes[t].type_params
        if t in self.enums:
            return not self.enums[t].type_params
        return False

    def _substitute_type(self, type_name: str, mapping: dict[str, str]) -> str:
        if type_name in mapping:
            return mapping[type_name]
        generic = parse_generic_type(type_name)
        if generic is not None:
            name, args = generic
            return name + "<" + ", ".join(self._substitute_type(arg, mapping) for arg in args) + ">"
        return type_name

    def _type_mapping_for(self, type_name: str) -> tuple[str, dict[str, str]]:
        generic = parse_generic_type(type_name)
        if generic is None:
            return type_name, {}
        name, args = generic
        decl = self.shapes.get(name) or self.enums.get(name)
        if decl is None:
            return type_name, {}
        mapping = {param: arg for param, arg in zip(decl.type_params, args)}
        return name, mapping

    def _shape_for_type(self, type_name: str) -> tuple[ast.ShapeDecl | None, dict[str, str]]:
        base, mapping = self._type_mapping_for(type_name)
        return self.shapes.get(base), mapping

    def _enum_for_type(self, type_name: str) -> tuple[ast.EnumDecl | None, dict[str, str]]:
        base, mapping = self._type_mapping_for(type_name)
        return self.enums.get(base), mapping

    def _fields_for_type(self, type_name: str) -> list[ast.FieldDecl]:
        shape, mapping = self._shape_for_type(type_name)
        if shape is None:
            return []
        return [
            ast.FieldDecl(field.start, field.end, field.name,
                          self._substitute_type(field.type_name, mapping), field.lower, field.upper)
            for field in shape.fields
        ]

    def _variant_types(self, enum_decl: ast.EnumDecl, variant: ast.EnumVariant,
                       mapping: dict[str, str]) -> list[str]:
        return [self._substitute_type(payload, mapping) for payload in variant.payload_types]

    def _match_type_pattern(self, pattern: str, actual: str, mapping: dict[str, str]) -> bool:
        if pattern in self.current_type_params or pattern in mapping:
            if pattern in mapping:
                return mapping[pattern] == actual or actual in {"Unknown", "Error"}
            mapping[pattern] = actual
            return True
        pattern_generic = parse_generic_type(pattern)
        actual_generic = parse_generic_type(actual)
        if pattern_generic is not None:
            if actual_generic is None or pattern_generic[0] != actual_generic[0]:
                return actual in {"Unknown", "Error"}
            if len(pattern_generic[1]) != len(actual_generic[1]):
                return False
            return all(self._match_type_pattern(p, a, mapping)
                       for p, a in zip(pattern_generic[1], actual_generic[1]))
        return self.assignable(actual, pattern)

    def option_inner(self, t: str) -> str | None:
        generic = parse_generic_type(t)
        if generic and generic[0] == "Option" and len(generic[1]) == 1:
            return generic[1][0]
        return None

    def result_types(self, t: str) -> tuple[str, str] | None:
        generic = parse_generic_type(t)
        if generic and generic[0] == "Result" and len(generic[1]) == 2:
            return generic[1][0], generic[1][1]
        return None

    def bind_inner(self, t: str) -> str | None:
        inner = self.option_inner(t)
        if inner is not None:
            return inner
        result = self.result_types(t)
        return result[0] if result is not None else None

    def _type_arg_assignable(self, actual: str, expected: str) -> bool:
        if actual == "Unknown" or expected == "Unknown":
            return True
        return self.assignable(actual, expected)

    def assignable(self, actual: str, expected: str) -> bool:
        if actual == "Error" or expected == "Error": return True
        if actual == expected: return True
        if actual == "None" and self.option_inner(expected) is not None: return True
        actual_generic = parse_generic_type(actual)
        expected_generic = parse_generic_type(expected)
        if actual_generic and expected_generic and actual_generic[0] == expected_generic[0]:
            name, actual_args = actual_generic
            _, expected_args = expected_generic
            if len(actual_args) == len(expected_args) and name in {"Option", "Result", "Tuple"}:
                return all(self._type_arg_assignable(a, e) for a, e in zip(actual_args, expected_args))
        return False

    def _pattern_irrefutable(self, pattern: ast.MatchPattern) -> bool:
        if pattern.kind in {"wildcard", "binding"}:
            return True
        if pattern.kind == "tuple":
            return all(self._pattern_irrefutable(item) for item in pattern.items)
        if pattern.kind == "variant":
            enum_decl = self.enums.get(pattern.enum_name or "")
            if enum_decl is None or len(enum_decl.variants) != 1:
                return False
            return all(self._pattern_irrefutable(item) for item in pattern.items)
        if pattern.kind == "constructor":
            return False
        return False

    def _patterns_exhaustive(self, patterns: list[ast.MatchPattern], value_type: str) -> bool:
        if any(self._pattern_irrefutable(pattern) for pattern in patterns):
            return True
        if not patterns:
            return False
        option = self.option_inner(value_type)
        if option is not None:
            none_covered = any(
                p.kind == "literal" and p.literal_type == "None" for p in patterns
            )
            some_patterns = [
                p.items[0]
                for p in patterns
                if p.kind == "constructor" and p.name == "some" and len(p.items) == 1
            ]
            return none_covered and self._patterns_exhaustive(some_patterns, option)
        result = self.result_types(value_type)
        if result is not None:
            ok_patterns = [
                p.items[0] for p in patterns
                if p.kind == "constructor" and p.name == "ok" and len(p.items) == 1
            ]
            err_patterns = [
                p.items[0] for p in patterns
                if p.kind == "constructor" and p.name == "err" and len(p.items) == 1
            ]
            return (
                self._patterns_exhaustive(ok_patterns, result[0])
                and self._patterns_exhaustive(err_patterns, result[1])
            )
        generic = parse_generic_type(value_type)
        if generic is not None and generic[0] == "Tuple":
            args = generic[1]
            tuples = [
                p for p in patterns if p.kind == "tuple" and len(p.items) == len(args)
            ]
            if len(tuples) != len(patterns):
                return False
            for index, arg_type in enumerate(args):
                column = [p.items[index] for p in tuples]
                if not self._patterns_exhaustive(column, arg_type):
                    return False
            return True
        enum_decl, enum_mapping = self._enum_for_type(value_type)
        if enum_decl is not None:
            enum_name = enum_decl.name
            for variant in enum_decl.variants:
                payload_types = self._variant_types(enum_decl, variant, enum_mapping)
                if not payload_types:
                    if not any(
                        p.kind == "variant" and p.enum_name == enum_name and p.variant == variant.name
                        for p in patterns
                    ):
                        return False
                    continue
                variant_patterns = [
                    p for p in patterns
                    if p.kind == "variant" and p.enum_name == enum_name and p.variant == variant.name
                ]
                if not variant_patterns:
                    return False
                if len(payload_types) == 1:
                    sub = []
                    for p in variant_patterns:
                        items = p.items or [
                            ast.MatchPattern(p.start, p.end, None, None, [], kind="binding", name=name)
                            for name in p.bindings
                        ]
                        if len(items) != 1:
                            return False
                        sub.append(items[0])
                    if not self._patterns_exhaustive(sub, payload_types[0]):
                        return False
                else:
                    tuple_type = "Tuple<" + ", ".join(payload_types) + ">"
                    sub = []
                    for p in variant_patterns:
                        items = p.items or [
                            ast.MatchPattern(p.start, p.end, None, None, [], kind="binding", name=name)
                            for name in p.bindings
                        ]
                        sub.append(ast.MatchPattern(p.start, p.end, None, None, [], kind="tuple", items=items))
                    if not self._patterns_exhaustive(sub, tuple_type):
                        return False
            return True
        if value_type == "Bool":
            seen: set[bool] = set()
            for p in patterns:
                if p.kind == "literal" and p.literal_type == "Bool":
                    seen.add(bool(p.literal))
            return seen == {True, False}
        return False

    def _pattern_literal_key(self, pattern: ast.MatchPattern):
        return pattern.literal_type, pattern.literal

    def _validate_pattern(self, pattern: ast.MatchPattern, value_type: str,
                          bindings: dict[str, str], node: ast.Node) -> None:
        if pattern.kind == "wildcard":
            return
        if pattern.kind == "binding":
            name = pattern.name or ""
            if not name:
                self.add_diag("MATCH_PATTERN_001", "binding pattern requires a name", pattern)
                return
            if name in bindings:
                self.add_diag("NAME_DUPLICATE_001", f"'{name}' is already bound in this pattern", pattern)
            bindings[name] = value_type
            return
        if pattern.kind == "literal":
            if pattern.literal_type == "None":
                if self.option_inner(value_type) is None:
                    self.add_diag("MATCH_PATTERN_TYPE_001",
                                  f"pattern 'none' requires Option<T>, found {value_type}", pattern)
            elif pattern.literal_type and not self.assignable(pattern.literal_type, value_type):
                self.add_diag("MATCH_PATTERN_TYPE_001",
                              f"pattern literal of type {pattern.literal_type} does not match {value_type}", pattern)
            return
        if pattern.kind == "tuple":
            generic = parse_generic_type(value_type)
            if generic is None or generic[0] != "Tuple":
                self.add_diag("MATCH_PATTERN_TYPE_001",
                              f"tuple pattern requires a Tuple value, found {value_type}", pattern)
                return
            if len(pattern.items) != len(generic[1]):
                self.add_diag("MATCH_PATTERN_ARITY_001",
                              f"tuple pattern expects {len(generic[1])} elements, found {len(pattern.items)}", pattern)
            for index, item in enumerate(pattern.items):
                item_type = generic[1][index] if index < len(generic[1]) else "Error"
                self._validate_pattern(item, item_type, bindings, node)
            return
        if pattern.kind == "constructor":
            name = pattern.name or ""
            if name == "some":
                inner = self.option_inner(value_type)
                if inner is None:
                    self.add_diag("MATCH_PATTERN_TYPE_001",
                                  f"pattern 'some(...)' requires Option<T>, found {value_type}", pattern)
                    return
                if len(pattern.items) != 1:
                    self.add_diag("MATCH_PATTERN_ARITY_001",
                                  f"pattern 'some' expects 1 subpattern, found {len(pattern.items)}", pattern)
                for item in pattern.items:
                    self._validate_pattern(item, inner, bindings, node)
                return
            if name in {"ok", "err"}:
                result = self.result_types(value_type)
                if result is None:
                    self.add_diag("MATCH_PATTERN_TYPE_001",
                                  f"pattern '{name}(...)' requires Result<T, E>, found {value_type}", pattern)
                    return
                inner = result[0] if name == "ok" else result[1]
                if len(pattern.items) != 1:
                    self.add_diag("MATCH_PATTERN_ARITY_001",
                                  f"pattern '{name}' expects 1 subpattern, found {len(pattern.items)}", pattern)
                for item in pattern.items:
                    self._validate_pattern(item, inner, bindings, node)
                return
            self.add_diag("MATCH_PATTERN_001", f"unknown constructor pattern '{name}'", pattern)
            return
        if pattern.kind == "variant":
            enum_decl, enum_mapping = self._enum_for_type(value_type)
            if enum_decl is None:
                self.add_diag("MATCH_TYPE_001", f"variant pattern requires an enum value, found {value_type}", pattern)
                return
            if pattern.enum_name != enum_decl.name:
                self.add_diag("MATCH_ENUM_001",
                              f"pattern enum '{pattern.enum_name}' does not match value enum '{enum_decl.name}'",
                              pattern)
            variant = next((v for v in enum_decl.variants if v.name == pattern.variant), None)
            if variant is None:
                self.add_diag("MATCH_VARIANT_001",
                              f"enum '{enum_decl.name}' has no variant '{pattern.variant}'", pattern)
                return
            payload_types = self._variant_types(enum_decl, variant, enum_mapping)
            items = pattern.items
            if not items and pattern.bindings:
                items = [ast.MatchPattern(pattern.start, pattern.end, None, None, [], kind="binding", name=name)
                         for name in pattern.bindings]
            if len(items) != len(payload_types):
                self.add_diag("MATCH_BINDING_ARITY_001",
                              f"variant '{variant.name}' expects {len(payload_types)} binding(s), found {len(items)}",
                              pattern)
            for index, item in enumerate(items):
                payload_type = payload_types[index] if index < len(payload_types) else "Error"
                self._validate_pattern(item, payload_type, bindings, node)
            return
        self.add_diag("MATCH_PATTERN_001", f"unsupported pattern kind '{pattern.kind}'", pattern)

    def _define_pattern_bindings(self, bindings: dict[str, str], node: ast.Node) -> None:
        for name, type_name in bindings.items():
            self.define(name, VarInfo(type_name, mutable=False, mode="view"), node)

    def check_match(self, stmt: ast.MatchStmt):
        value_type = self.infer(stmt.value)
        enum_decl, _enum_mapping = self._enum_for_type(value_type)
        seen_variants: set[str] = set()
        seen_literals: set[tuple] = set()
        seen_bools: set[bool] = set()
        option_inner = self.option_inner(value_type)
        seen_option: set[str] = set()
        result_inner = self.result_types(value_type)
        seen_result: set[str] = set()
        wildcard_seen = False
        before_moves = set(self.moved_variables)
        merged_moves: set[str] = set()
        for arm in stmt.arms:
            pattern = arm.pattern
            self.moved_variables = set(before_moves)
            self.push()
            bindings: dict[str, str] = {}
            self._validate_pattern(pattern, value_type, bindings, stmt.value)
            self._define_pattern_bindings(bindings, pattern)
            if arm.guard is not None:
                guard_type = self.infer(arm.guard)
                if guard_type != "Bool":
                    self.add_diag("MATCH_GUARD_001",
                                  f"match guard must have type Bool, found {guard_type}", arm.guard)
                # A guarded arm cannot make the match exhaustive or duplicate coverage.
            else:
                if pattern.kind in {"wildcard", "binding"}:
                    if wildcard_seen:
                        self.add_diag("MATCH_DUPLICATE_001", "duplicate wildcard match arm", pattern)
                    wildcard_seen = True
                elif pattern.kind == "variant":
                    if enum_decl is not None and pattern.enum_name == enum_decl.name:
                        if pattern.variant in seen_variants:
                            self.add_diag("MATCH_DUPLICATE_001",
                                          f"duplicate match arm for variant '{pattern.variant}'", pattern)
                        seen_variants.add(pattern.variant or "")
                        if wildcard_seen:
                            self.add_diag("MATCH_UNREACHABLE_001",
                                          f"match arm for '{pattern.variant}' is unreachable after wildcard", pattern)
                elif pattern.kind == "literal" and pattern.literal_type != "None":
                    key = self._pattern_literal_key(pattern)
                    if key in seen_literals:
                        self.add_diag("MATCH_DUPLICATE_001", "duplicate literal match arm", pattern)
                    seen_literals.add(key)
                    if pattern.literal_type == "Bool":
                        seen_bools.add(bool(pattern.literal))
                elif pattern.kind == "literal":
                    if option_inner is not None and pattern.literal_type == "None":
                        if "none" in seen_option:
                            self.add_diag("MATCH_DUPLICATE_001", "duplicate 'none' match arm", pattern)
                        seen_option.add("none")
                elif pattern.kind == "constructor":
                    if option_inner is not None and pattern.name == "some" and all(
                        self._pattern_irrefutable(item) for item in pattern.items
                    ):
                        if "some" in seen_option:
                            self.add_diag("MATCH_DUPLICATE_001", "duplicate 'some' match arm", pattern)
                        seen_option.add("some")
                    elif result_inner is not None and pattern.name in {"ok", "err"} and all(
                        self._pattern_irrefutable(item) for item in pattern.items
                    ):
                        if pattern.name in seen_result:
                            self.add_diag("MATCH_DUPLICATE_001",
                                          f"duplicate '{pattern.name}' match arm", pattern)
                        seen_result.add(pattern.name)
            self.check_block(arm.body, new_scope=False)
            self.pop()
            merged_moves |= self.moved_variables
        self.moved_variables = before_moves | merged_moves
        if not stmt.arms:
            self.add_diag("MATCH_EMPTY_001", "match statement requires at least one arm", stmt)
            return
        guardless = [arm.pattern for arm in stmt.arms if arm.guard is None]
        exhaustive = wildcard_seen or self._patterns_exhaustive(guardless, value_type)
        if not exhaustive and enum_decl is not None:
            full_variants = set()
            for arm in stmt.arms:
                pattern = arm.pattern
                if arm.guard is None and pattern.kind == "variant" and pattern.enum_name == enum_decl.name:
                    items = pattern.items or [
                        ast.MatchPattern(pattern.start, pattern.end, None, None, [], kind="binding", name=name)
                        for name in pattern.bindings
                    ]
                    if all(self._pattern_irrefutable(item) for item in items):
                        full_variants.add(pattern.variant)
            missing = sorted({v.name for v in enum_decl.variants} - full_variants)
            if missing:
                self.add_diag("MATCH_NON_EXHAUSTIVE_001",
                              f"match on '{enum_decl.name}' is not exhaustive; missing: {', '.join(missing)}", stmt)
        elif not exhaustive and option_inner is not None:
            self.add_diag("MATCH_NON_EXHAUSTIVE_001",
                          f"match on '{value_type}' is not exhaustive; missing: none or some", stmt)
        elif not exhaustive and result_inner is not None:
            self.add_diag("MATCH_NON_EXHAUSTIVE_001",
                          f"match on '{value_type}' is not exhaustive; missing: ok or err", stmt)
        elif not exhaustive and value_type == "Bool":
            self.add_diag("MATCH_NON_EXHAUSTIVE_001",
                          "match on 'Bool' must cover true and false or include a wildcard arm", stmt)
        elif not exhaustive and enum_decl is None and option_inner is None and result_inner is None and value_type != "Bool":
            self.add_diag("MATCH_NON_EXHAUSTIVE_001",
                          f"match on '{value_type}' requires a wildcard '_' or binding arm", stmt)

    def is_mutable_target(self, node: ast.Node) -> bool:
        if isinstance(node, ast.Name):
            info = self.lookup(node.value)
            return bool(info and info.mutable)
        if isinstance(node, ast.FieldAccess):
            return self.is_mutable_target(node.target)
        return False

    def infer(self, node: ast.Node) -> str:
        if isinstance(node, ast.Literal): return node.type_name
        if isinstance(node, ast.Name):
            info = self.lookup(node.value)
            if info:
                if node.value in self.moved_variables:
                    self.add_diag("OWNERSHIP_USE_AFTER_MOVE_001", f"use of '{node.value}' after it was moved", node)
                return info.type_name
            if node.value in self.shapes: return f"ShapeType:{node.value}"
            self.add_diag("NAME_UNDEFINED_001", f"unknown name '{node.value}'", node)
            return "Error"
        if isinstance(node, ast.Unary):
            if node.operator == "try":
                self.try_depth += 1
                t = self.infer(node.value)
                self.try_depth -= 1
                result = self.result_types(t)
                if result is not None:
                    ok_type, error_type = result
                    enclosing = self.result_types(self.current_return)
                    if enclosing is None:
                        self.add_diag("ERROR_TRY_RESULT_001",
                                      f"try on Result requires the enclosing function to return Result<T, E>, found {self.current_return}",
                                      node)
                    elif not self.assignable(error_type, enclosing[1]):
                        self.add_diag("ERROR_TRY_ERROR_001",
                                      f"try error type {error_type} is not compatible with function error type {enclosing[1]}",
                                      node)
                    return ok_type
                return t
            t = self.infer(node.value)
            if node.operator in {"!", "not"}:
                if t != "Bool": self.add_diag("TYPE_UNARY_001", f"operator {node.operator} requires Bool, found {t}", node)
                return "Bool"
            if node.operator == "-":
                if t not in NUMERIC and t != "Error": self.add_diag("TYPE_UNARY_002", f"unary - requires numeric type, found {t}", node)
                return t
        if isinstance(node, ast.Binary):
            left = self.infer(node.left); right = self.infer(node.right)
            return self.binary_type(left, node.operator, right, node)
        if isinstance(node, ast.Between):
            value_t = self.infer(node.value); lower_t = self.infer(node.lower); upper_t = self.infer(node.upper)
            if value_t != lower_t or value_t != upper_t or value_t not in NUMERIC | {"Text"}:
                self.add_diag("TYPE_BETWEEN_001", f"between requires three values of the same ordered type, found {value_t}, {lower_t}, {upper_t}", node)
            return "Bool"
        if isinstance(node, ast.TupleExpr):
            types = [self.infer(item) for item in node.items]
            return "Tuple<" + ", ".join(types) + ">"
        if isinstance(node, ast.FieldAccess):
            qname = self.qualified_name(node)
            if qname in BUILTINS: return f"Builtin:{qname}"
            enum_variant = self.enum_constructor(qname)
            if enum_variant is not None:
                enum_decl, variant = enum_variant
                if variant.payload_types:
                    self.add_diag("ENUM_VARIANT_ARITY_001",
                                  f"variant '{variant.name}' of enum '{enum_decl.name}' requires {len(variant.payload_types)} payload argument(s)",
                                  node)
                    return "Error"
                if enum_decl.type_params:
                    return enum_decl.name + "<" + ", ".join("Unknown" for _ in enum_decl.type_params) + ">"
                return enum_decl.name
            base = self.infer(node.target)
            if base.startswith("ShapeType:"):
                base = base.split(":", 1)[1]
            fields = self._fields_for_type(base)
            if fields or self._shape_for_type(base)[0] is not None:
                for f in fields:
                    if f.name == node.name: return f.type_name
                self.add_diag("FIELD_UNKNOWN_001", f"type {base} has no field '{node.name}'", node)
                return "Error"
            self.add_diag("FIELD_ACCESS_001", f"cannot access field '{node.name}' on {base}", node)
            return "Error"
        if isinstance(node, ast.Call):
            qname = self.qualified_name(node.callee)
            if qname in self.shapes:
                return self.infer_shape_constructor(qname, node)
            enum_variant = self.enum_constructor(qname)
            if enum_variant is not None:
                return self.infer_enum_constructor(enum_variant[0], enum_variant[1], node)
            if qname in BUILTINS:
                return self.infer_builtin(qname, node)
            if qname in self.functions:
                info = self.functions[qname]
                if self.current_fn:
                    self.current_fn.calls.add(qname)
                mapping = self.check_call_args(info.decl.params, node.arguments, node,
                                               info.decl.type_params, info.decl.type_bounds)
                if self.try_depth == 0 and info.decl.failures:
                    self.add_diag("ERROR_TRY_REQUIRED_001", f"call to '{qname}' can fail; prefix it with try", node,
                                  suggestions=[{"kind": "add_try", "description": f"Use try {qname}(...)"}])
                elif self.try_depth > 0 and self.current_fn:
                    self.current_fn.direct_failures |= info.decl.failures
                return self._substitute_type(info.decl.return_type, mapping)
            if isinstance(node.callee, ast.FieldAccess):
                method_result = self._check_method_call(node)
                if method_result is not None:
                    return method_result
            if isinstance(node.callee, ast.Name):
                self.add_diag("CALL_UNKNOWN_001", f"unknown function '{qname}'", node.callee)
            else:
                self.infer(node.callee)
            for arg in node.arguments: self.infer(arg.value)
            return "Error"
        self.add_diag("TYPE_INTERNAL_001", f"unsupported expression node {type(node).__name__}", node)
        return "Error"

    def qualified_name(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name): return node.value
        if isinstance(node, ast.FieldAccess):
            base = self.qualified_name(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def enum_constructor(self, qname: str | None) -> tuple[ast.EnumDecl, ast.EnumVariant] | None:
        if not qname or "." not in qname:
            return None
        enum_name, variant_name = qname.rsplit(".", 1)
        enum_decl = self.enums.get(enum_name)
        if enum_decl is None:
            return None
        for variant in enum_decl.variants:
            if variant.name == variant_name:
                return enum_decl, variant
        return None

    def infer_enum_constructor(self, enum_decl: ast.EnumDecl, variant: ast.EnumVariant, node: ast.Call) -> str:
        if any(arg.name is not None for arg in node.arguments):
            self.add_diag("CALL_NAMED_ARGS_001", f"enum variant {enum_decl.name}.{variant.name} uses positional payloads", node)
        if len(node.arguments) != len(variant.payload_types):
            self.add_diag("ENUM_VARIANT_ARITY_001",
                          f"variant '{variant.name}' expects {len(variant.payload_types)} argument(s), found {len(node.arguments)}",
                          node)
        mapping: dict[str, str] = {}
        previous_params = set(self.current_type_params)
        self.current_type_params = set(enum_decl.type_params)
        for index, arg in enumerate(node.arguments):
            actual = self.infer(arg.value)
            if index < len(variant.payload_types):
                expected = variant.payload_types[index]
                if not self._match_type_pattern(expected, actual, mapping):
                    self.add_diag("TYPE_ARGUMENT_001",
                                  f"variant payload {index + 1} expects {self._substitute_type(expected, mapping)}, found {actual}", arg.value)
        self.current_type_params = previous_params
        if enum_decl.type_params:
            args = [mapping.get(param, "Unknown") for param in enum_decl.type_params]
            return enum_decl.name + "<" + ", ".join(args) + ">"
        return enum_decl.name

    def infer_shape_constructor(self, name: str, node: ast.Call) -> str:
        shape = self.shapes[name]
        fields = {f.name: f for f in shape.fields}
        seen: set[str] = set()
        mapping: dict[str, str] = {}
        previous_params = set(self.current_type_params)
        self.current_type_params = set(shape.type_params)
        positional = [a for a in node.arguments if a.name is None]
        if positional:
            self.add_diag("CALL_NAMED_ARGS_001", f"shape constructor {name} requires named arguments", node)
        for arg in node.arguments:
            if arg.name is None: continue
            field = fields.get(arg.name)
            if not field:
                self.add_diag("FIELD_UNKNOWN_001", f"{name} has no field '{arg.name}'", arg)
                self.infer(arg.value)
                continue
            if arg.name in seen: self.add_diag("CALL_ARGUMENT_DUPLICATE_001", f"field '{arg.name}' provided more than once", arg)
            seen.add(arg.name)
            at = self.infer(arg.value)
            if not self._match_type_pattern(field.type_name, at, mapping):
                self.add_diag("TYPE_MISMATCH_001", f"field '{arg.name}' expects {self._substitute_type(field.type_name, mapping)}, found {at}", arg.value)
        self.current_type_params = previous_params
        missing = set(fields) - seen
        if missing: self.add_diag("CALL_ARGUMENT_MISSING_001", f"missing fields for {name}: {', '.join(sorted(missing))}", node)
        if shape.type_params:
            args = [mapping.get(param, "Unknown") for param in shape.type_params]
            return name + "<" + ", ".join(args) + ">"
        return name

    def infer_builtin(self, name: str, node: ast.Call) -> str:
        spec = BUILTINS[name]
        if self.current_fn:
            self.current_fn.direct_effects |= spec["effects"]
            if self.try_depth > 0: self.current_fn.direct_failures |= spec["fails"]
        if spec["fails"] and self.try_depth == 0:
            self.add_diag("ERROR_TRY_REQUIRED_001", f"call to '{name}' can fail; prefix it with try", node,
                          suggestions=[{"kind": "add_try", "description": f"Use try {name}(...)"}])
        types = [self.infer(a.value) for a in node.arguments]
        expected = spec["params"]
        if name in {"min", "max"}:
            if len(types) != 2: self.add_diag("CALL_ARITY_001", f"{name} expects 2 arguments, found {len(types)}", node)
            elif types[0] != types[1]: self.add_diag("TYPE_ARGUMENT_001", f"{name} arguments must have same type, found {types[0]} and {types[1]}", node)
            elif types[0] not in NUMERIC and types[0] != "Error": self.add_diag("TYPE_ARGUMENT_001", f"{name} requires numeric values", node)
            return types[0] if types else "Error"
        if name == "abs":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"abs expects 1 argument, found {len(types)}", node)
            elif types[0] not in NUMERIC and types[0] != "Error": self.add_diag("TYPE_ARGUMENT_001", f"abs requires numeric value, found {types[0]}", node)
            return types[0] if types else "Error"
        if name == "some":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"some expects 1 argument, found {len(types)}", node)
            return f"Option<{types[0]}>" if types else "Error"
        if name == "ok":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"ok expects 1 argument, found {len(types)}", node)
            return f"Result<{types[0]}, Unknown>" if types else "Error"
        if name == "err":
            if len(types) != 1: self.add_diag("CALL_ARITY_001", f"err expects 1 argument, found {len(types)}", node)
            return f"Result<Unknown, {types[0]}>" if types else "Error"
        if name == "net.get":
            if len(types) not in {1, 2} or not types or types[0] != "Text":
                self.add_diag("CALL_ARGUMENT_001", "net.get expects url: Text and optional timeout: Duration", node)
            if len(types) == 2 and types[1] != "Duration":
                self.add_diag("CALL_ARGUMENT_001", "net.get timeout must have type Duration", node.arguments[1])
            return "Text"
        if len(types) != len(expected):
            self.add_diag("CALL_ARITY_001", f"{name} expects {len(expected)} argument(s), found {len(types)}", node)
        for i, (actual, want) in enumerate(zip(types, expected)):
            if want != "T" and not self.assignable(actual, want):
                self.add_diag("TYPE_ARGUMENT_001", f"argument {i+1} to {name} expects {want}, found {actual}", node.arguments[i])
        return spec["return"]

    def check_call_args(self, params: list[ast.Param], args: list[ast.Argument], call: ast.Call,
                        type_params: list[str] | None = None,
                        type_bounds: dict[str, list[str]] | None = None) -> dict[str, str]:
        mapping: dict[str, str] = {}
        previous_params = set(self.current_type_params)
        self.current_type_params = set(type_params or [])
        if len(params) != len(args):
            self.add_diag("CALL_ARITY_001", f"function expects {len(params)} argument(s), found {len(args)}", call)
        by_name = {p.name: p for p in params}
        ordered_params = params
        named = any(a.name is not None for a in args)
        if named and not all(a.name is not None for a in args):
            self.add_diag("CALL_ARGUMENT_STYLE_001", "do not mix named and positional arguments", call)
        used: set[str] = set()
        for i, arg in enumerate(args):
            param = by_name.get(arg.name) if arg.name else (ordered_params[i] if i < len(ordered_params) else None)
            actual = self.infer(arg.value)
            if not param: continue
            if param.name in used: self.add_diag("CALL_ARGUMENT_DUPLICATE_001", f"argument '{param.name}' provided more than once", arg)
            used.add(param.name)
            if not self._match_type_pattern(param.type_name, actual, mapping):
                self.add_diag("TYPE_ARGUMENT_001",
                              f"parameter '{param.name}' expects {self._substitute_type(param.type_name, mapping)}, found {actual}",
                              arg.value)
            if param.mode in {"inout", "viewmut"} and not self.is_mutable_target(arg.value):
                self.add_diag("OWNERSHIP_BORROW_MUT_001", f"argument for {param.mode} parameter '{param.name}' must be a mutable place", arg.value)
            if param.mode in {"view", "viewmut"} and self.place_path(arg.value) is None:
                self.add_diag("OWNERSHIP_BORROW_TEMP_001", f"argument for {param.mode} parameter '{param.name}' must be a named place", arg.value)
            if param.mode == "own" and not self.is_copy_type(actual):
                place = self.place_path(arg.value)
                if place:
                    root = place.split(".", 1)[0]
                    source_info = self.lookup(root)
                    if source_info and source_info.mode in {"view", "viewmut", "share", "inout"}:
                        self.add_diag("OWNERSHIP_MOVE_BORROWED_001", f"cannot move borrowed value '{root}' into own parameter '{param.name}'", arg.value)
                    else:
                        self.moved_variables.add(root)
        # Borrow aliases are checked per call. view/share are shared read borrows;
        # viewmut/inout are exclusive borrows. A named place may not be passed twice
        # when either use is exclusive.
        borrowed: list[tuple[str, str, ast.Argument, str]] = []
        for i, arg in enumerate(args):
            param = by_name.get(arg.name) if arg.name else (ordered_params[i] if i < len(ordered_params) else None)
            if not param or param.mode == "own":
                continue
            place = self.place_path(arg.value)
            if place is None:
                continue
            mode = "exclusive" if param.mode in {"viewmut", "inout"} else "shared"
            for previous_place, previous_mode, previous_arg, previous_name in borrowed:
                overlaps = place == previous_place or place.startswith(previous_place + ".") or previous_place.startswith(place + ".")
                if overlaps and (mode == "exclusive" or previous_mode == "exclusive"):
                    self.add_diag("OWNERSHIP_BORROW_ALIAS_001",
                                  f"conflicting borrows of '{place}' for parameters '{previous_name}' and '{param.name}'",
                                  arg.value, suggestions=[{"kind": "split_borrow", "description": "Pass non-overlapping places or perform the mutable operation in a separate call"}])
            borrowed.append((place, mode, arg, param.name))
        call_places: list[tuple[str, str, str, ast.Argument]] = []
        for i, arg in enumerate(args):
            param = by_name.get(arg.name) if arg.name else (ordered_params[i] if i < len(ordered_params) else None)
            if not param:
                continue
            place = self.place_path(arg.value)
            if place is not None:
                call_places.append((place, param.mode, param.name, arg))
        for place, mode, param_name, arg in call_places:
            if mode != "own":
                continue
            for other_place, other_mode, other_name, _other_arg in call_places:
                overlaps = place == other_place or place.startswith(other_place + ".") or other_place.startswith(place + ".")
                if other_name != param_name and overlaps and other_mode in {"view", "viewmut", "share", "inout"}:
                    self.add_diag("OWNERSHIP_MOVE_BORROWED_001",
                                  f"cannot move '{place}' into own parameter '{param_name}' while it is also borrowed by '{other_name}'", arg.value)
                    break
        missing = [p.name for p in params if p.name not in used]
        if missing: self.add_diag("CALL_ARGUMENT_MISSING_001", f"missing argument(s): {', '.join(missing)}", call)
        for param_name, bounds in (type_bounds or {}).items():
            actual = mapping.get(param_name)
            if actual is None or actual in {"Unknown", "Error", "None"}:
                continue
            for trait_name in bounds:
                if actual in previous_params:
                    if trait_name not in getattr(self, "current_type_bounds", {}).get(actual, []):
                        self.add_diag("TRAIT_BOUND_001",
                                      f"type parameter '{actual}' does not satisfy bound '{trait_name}' required by '{param_name}'",
                                      call)
                elif not self._type_implements_trait(actual, trait_name):
                    self.add_diag("TRAIT_BOUND_001",
                                  f"type '{actual}' does not implement trait '{trait_name}' required by type parameter '{param_name}'",
                                  call)
        self.current_type_params = previous_params
        return mapping

    def is_copy_type(self, type_name: str, _seen: set[str] | None = None) -> bool:
        if type_name in {"Bool", "Int", "Float", "Text", "Unit", "Duration", "Bytes", "Length", "Frequency", "Percent"}:
            return True
        if type_name in self.current_type_params:
            return True
        generic = parse_generic_type(type_name)
        if generic is not None:
            name, args = generic
            if name in {"Option", "Result", "Tuple"}:
                return all(self.is_copy_type(arg, _seen) for arg in args)
            if name in self.enums:
                enum_decl = self.enums[name]
                mapping = {param: arg for param, arg in zip(enum_decl.type_params, args)}
                seen = set(_seen or ())
                if type_name in seen:
                    return False
                seen.add(type_name)
                return all(
                    self.is_copy_type(self._substitute_type(payload, mapping), seen)
                    for variant in enum_decl.variants
                    for payload in variant.payload_types
                )
            return False
        enum_decl = self.enums.get(type_name)
        if enum_decl is not None:
            seen = set(_seen or ())
            if type_name in seen:
                return False
            seen.add(type_name)
            return all(self.is_copy_type(payload_type, seen)
                       for variant in enum_decl.variants
                       for payload_type in variant.payload_types)
        return False

    def place_path(self, node: ast.Node) -> str | None:
        if isinstance(node, ast.Name):
            return node.value if self.lookup(node.value) is not None else None
        if isinstance(node, ast.FieldAccess):
            base = self.place_path(node.target)
            return f"{base}.{node.name}" if base else None
        return None

    def binary_type(self, left: str, op: str, right: str, node: ast.Node) -> str:
        if "Error" in {left, right}: return "Error"
        if op in {"and", "or"}:
            if left != "Bool" or right != "Bool": self.add_diag("TYPE_BINARY_001", f"{op} requires Bool operands, found {left} and {right}", node)
            return "Bool"
        if op in {"==", "!="}:
            if left != right and not (left == "None" and right.startswith("Option<")) and not (right == "None" and left.startswith("Option<")):
                self.add_diag("TYPE_COMPARE_001", f"cannot compare {left} with {right}", node)
            return "Bool"
        if op in {"<", "<=", ">", ">="}:
            if left != right or (left not in NUMERIC and left != "Text"):
                self.add_diag("TYPE_COMPARE_001", f"cannot order-compare {left} and {right}", node)
            return "Bool"
        if op in {"+", "-"}:
            allowed = NUMERIC | ({"Text"} if op == "+" else set())
            if left == right and left in self.current_type_params:
                return left
            if left != right or left not in allowed:
                self.add_diag("TYPE_BINARY_002", f"operator {op} does not support {left} and {right}", node)
                return "Error"
            return left
        if op in {"*", "/", "%"}:
            if left == right and left in self.current_type_params:
                return left if op != "/" else "Float"
            if op == "*" and left == "Length" and right == "Float": return "Length"
            if op == "/" and left == right and left in DIMENSION_TYPES: return "Float"
            if left == right and left in {"Int", "Float"}: return left if op != "/" else "Float"
            if left in {"Int", "Float"} and right in {"Int", "Float"}: return "Float" if "Float" in {left, right} else "Int"
            self.add_diag("TYPE_BINARY_002", f"operator {op} does not support {left} and {right}", node)
            return "Error"
        return "Error"


def check_program(program: ast.Program, source: str = "", file: str = "<memory>") -> list[Diagnostic]:
    return TypeChecker(program, file).check(source)
