# Tavik Language Specification — executable core

Status: 0.2/0.3 alpha; this document defines the executable subset. Wider
language features are roadmap/targets, not claims of implementation.

## Source

UTF-8 text, `.tvk` extension, case-sensitive ASCII identifiers in the current
lexer. `//` line comments are accepted. Semicolons/newlines separate statements.
`struct` is accepted as surface syntax for the bootstrap `shape` declaration.

## Grammar sketch

```ebnf
module       = { import | struct_decl | enum_decl | trait_decl | impl_decl
               | function } ;
import       = "import" ("std::io" | "std::string" | "std::math"
               | module_path) ;
module_path  = ident { "::" ident } ;
struct_decl  = ["pub"] ("struct" | "shape") ident [generic_params] "{"
               { field [","] } "}" ;
enum_decl    = ["pub"] "enum" ident [generic_params] "{"
               { variant [","] } "}" ;
variant      = ident ["(" [type { "," type }] ")"] ;
field        = ident ":" type ["between" expr "and" expr] ;
trait_decl   = ["pub"] "trait" ident "{"
               { trait_method_sig } "}" ;
trait_method_sig = "fn" ident "(" [parameters] ")" ["->" type]
               ["!" "{" [effects] "}"] ;
impl_decl    = "impl" [generic_params]
               (type "for" type | type) "{"
               { ["pub"] function } "}" ;
function     = ["pub"] "fn" ident [generic_params] "(" [parameters] ")"
               ["->" type] ["!" "{" [effects] "}"] block ;
generic_params = "<" type_param { "," type_param } ">" ;
type_param   = ident [":" trait_bound { "+" trait_bound }] ;
parameters   = parameter { "," parameter } ;
parameter    = ident ":" ["&" | "&mut"] type
             | ("own" | "view" | "viewmut" | "share" | "inout") ident ":" type ;
type         = "i32" | "i64" | "f64" | "bool" | "String" | "str" | "Unit"
             | "Option" "<" type ">" | "Result" "<" type "," type ">"
             | "Tuple" "<" type { "," type } ">"
             | generic_type | module_path "." ident | ident ;
generic_type = ident "<" type { "," type } ">" ;
block        = "{" { statement } "}" ;
statement    = ("let" | "let mut" | "var") ident [":" type] "=" expr
             | lvalue ("=" | "+=" | "-=" | "*=" | "/=") expr
             | "return" [expr]
             | "if" expr block ["else" (block | if_stmt)]
             | "if" "let" ident "=" expr block ["else" block]
             | "match" expr "{" { match_arm [","] } "}"
             | "while" expr block
             | "arena" ident block
             | expr ;
match_arm    = pattern ["if" expr] "=>" block ;
pattern      = "_" | literal | ident
             | "(" [pattern { "," pattern }] ")"
             | name_path ["(" [pattern { "," pattern }] ")"] ;
name_path    = ident "." ident { "." ident } ;
```

The grammar above is intentionally smaller than the roadmap grammar. The
compiler normalizes `let mut` to mutable `var`, `struct` to `shape`, `::`
qualified paths to `.`, and `println(...)`/`io::println(...)` to the scalar
print intrinsic. `let` is immutable; `var` is mutable. Supported operators:
unary `-`/`!`/`not` and prefix `try`, `* / %`, `+ -`, comparisons, `between`,
`and`/`or` (also `&&`/`||` surface aliases). Integer division `/` produces a
Float in the current checker; native LLVM lowering converts operands to
floating-point for `/`. Pattern matching is a statement form; `if` guards are
part of a match arm.

## Builtins

Implemented builtins: `print` (via `std::io::println`/`println`), `assert(Bool)`,
`min`, `max`, `abs`, `len(Text)`, `some(T)`, `ok(T)`, and `err(E)`. `print`
requires the `io` effect. `assert` aborts execution with a panic message when
false. `min`/`max`/`abs` support integer and float operands; `len` returns an
integer UTF-8 byte length for strings.

The imported `std::string` module provides `string::len(Text) -> i32`,
`string::contains(Text, Text) -> bool`, `string::starts_with(Text, Text) -> bool`,
`string::ends_with(Text, Text) -> bool`, and `string::concat(Text, Text) -> String`.
`Text + Text` concatenates and Text values can be compared lexicographically;
`Text - Text` is rejected as a type error. The imported `std::math` module
provides scalar `math::sqrt(Float) -> Float`, `math::pow(Float, Float) -> Float`,
`math::floor(Float) -> i32`, `math::ceil(Float) -> i32`,
`math::sin(Float) -> Float`, `math::cos(Float) -> Float`,
`math::log(Float) -> Float`, and `math::exp(Float) -> Float`. Floor/ceil require
finite inputs; domain edges follow C `libm` NaN/Inf semantics.

## Option

`Option<T>` supports `some(value)`, `none` (when the expected `Option<T>` type
is known from an annotation, return type, parameter or field), and
`if let name = value { ... } else { ... }`. The bound value is immutable inside
the `then` branch. `== none`/`!= none` compare the tag; `==`/`!=` between two
`Option<T>` values of the same type compares both the tag and some payload.
Printing `Option<T>` renders `none` or `some(...)`. Native LLVM equality
supports scalar, `Text`, nested `Option`, tuple and struct payloads where its
equality helper supports them, and native printing supports scalar, `Text` and
nested `Option` payloads; unsupported aggregate payloads fail explicitly. The
legacy `--backend c` path lowers Option values for supported scalar/Text/nested
Option payloads.

## Result and try

`Result<T, E>` supports `ok(value)` and `err(error)`. The native/MIR path needs
a contextual `Result<T, E>` type (annotation, return type, parameter or field)
to infer the payload and error types; ambiguous constructors fail explicitly.
Prefix `try expr` unwraps the `ok` payload or returns the `err` value early
from a function whose return type is `Result<T, E>` with a compatible error
type. `try` on a non-Result operand or in a non-Result function is a diagnostic.
`if let name = result { ... } else { ... }` binds the `ok` payload when present
and runs the `else` branch for `err`. Result-to-Result equality and printing
`Result` values are not implemented natively.

## Enums and pattern matching

`enum Name { Variant, Variant(Type, ...) }` declares variants with zero or more
positional payload fields (and optional generic type parameters). Values are
constructed as `Name.Variant` or `Name.Variant(args...)` (`Name::Variant` is
accepted on the surface and normalized).

`match` is a statement with exhaustive arm checking. Supported patterns:

- enum variant patterns with positional bindings (`Shape.Rect(w, h)`),
- `_` wildcard and identifier bindings,
- literal patterns (integers, strings, booleans),
- tuple patterns (`(x, label)`) including nested tuples,
- nested constructor patterns (`some(none)`, `some(some(v))`, `ok(v)`,
  `err(e)`) and nested enum-variant patterns,
- `if` guards on arms; a guarded arm is treated as non-covering for
  exhaustiveness.

Missing/unknown/duplicate variants, duplicate wildcards, unreachable arms,
wrong binding arity, non-exhaustive matches, non-enum matched values, wrong
enum names and non-boolean guards produce diagnostics. Pattern bindings are
immutable views. Payload bindings and enum construction follow the copy/move
rules: enums whose payload types are all copy types are copy values, otherwise
moving a non-copy payload moves its source place. Enum printing, enum equality,
recursive enum layout in native output and `match` as an expression are not
implemented and fail explicitly (the legacy C backend rejects enum
declarations).

## Structs and generics

`struct`/`shape` declarations define fields; constructors use named arguments
(`Player(name: "hero", health: 100)`). Fields can declare inclusive invariants
with `between lower and upper`, checked at construction in the interpreter and
native backends. Structs have value semantics in the current native LLVM path:
they are passed/returned by value and assignment copies fields.

User-defined generics are supported on functions, structs and enums with type
parameters (`fn id<T>(x: T) -> T`, `struct Box<T> { value: T }`, `enum Maybe<T>
{ Nothing, Just(T) }`), including nested generic arguments and recursive calls
inside generic functions. The checker infers type arguments at call/constructor
sites; native MIR/LLVM monomorphizes concrete instantiations into mangled
functions/types. Uninferable instantiations and generic type mismatches are
diagnostics. Generic `impl<T>` blocks are rejected (`TRAIT_IMPL_GENERIC_001`)
and the legacy C backend rejects generic declarations explicitly.

## Traits and impls

A trait declares method signatures with a `self` receiver (`self: Self`,
`self: &Self` or `self: &mut Self`). `impl Trait for Type { ... }` implements
the trait; `impl Type { ... }` declares inherent methods. Function and type
parameters can carry trait bounds (`fn render<T: Show + Score>(value: T)`).
Method calls are resolved statically using the receiver type; traits are
desugared to mangled top-level functions and dispatched by the monomorphizer
and interpreter. There are no trait objects, runtime vtables, blanket impls,
associated types/constants or generic impl blocks. The checker diagnoses
missing trait bounds (`TRAIT_BOUND_001`), unknown traits, missing impl
methods, duplicate impls, wrong receiver signatures and ambiguous method
resolution; borrowed trait receivers work in interpreter and native LLVM.

## Modules and visibility

`import std::io`, `import std::string` and `import std::math` are recognized as
standard-library imports, stripped, and normalized to flat builtin names; other
`std::*` imports are rejected by the frontend. Local modules are resolved from
files relative to the importing source file: `import name` loads `name.tvk` and
`import a::b` loads `a/b.tvk`. Imports are recursive with cycle detection;
missing modules, duplicate import aliases and unknown members fail explicitly.

Imported declarations are referenced through the module alias (`geometry::Point`,
`pkg::util::twice` normalized to dot paths). Only top-level `pub` declarations
(struct/enum/function/trait) are exported; accessing a private member yields
`MODULE_PRIVATE_001`. Modules are flattened into one checked program with
mangled declaration names, and diagnostics from imported source files map back
to the original file and line. There are no re-exports, import aliases,
wildcard imports or package-dependency source linking yet.

## Effects

A function may declare `!{io, state, alloc, fail}`. In the current subset the
checker supports the inherited bootstrap effect subset; the only executable
standard intrinsic is scalar `io::println`/`io::print` and `assert`/string/math
builtins. Standard-library imports are stripped/normalized and not linked module
files; local relative module imports are resolved separately as described above.

## Types and ownership

Executable primitive types are integer, float, bool, Text/String and Unit.
`Duration`/`Bytes`/`Length`/`Frequency`/`Percent` literals are handled by the
interpreter/checker for dimensional arithmetic but are not lowered by the
current LLVM backend. Structs, enums with copy payloads, and Results/Option
over copy types are copy values; aggregates with non-copy payloads move.

Borrowed parameters (`&T`/`&mut T`, `view`/`viewmut`/`share`/`inout`) are
checked by the CFG ownership/borrow pass and lowered by the native LLVM
backend as pointers to the caller's place for call-scoped uses. Borrowed
values cannot be moved into `own` parameters, returned, or mutated through a
shared borrow; conflicting overlapping loans are rejected. The legacy C
backend still rejects borrowed parameter modes explicitly. See
`docs/spec/ownership.md`.

Unsupported constructs (declared `fails`/host-capability fallible calls in the
native LLVM path, `within` deadlines, async, generic `impl<T>` blocks/trait
objects, `match` expressions, enum/Result printing and equality, recursive enum
layout in native output, and borrowed parameters in the legacy C backend) must
fail with diagnostics rather than being silently miscompiled.

## Diagnostics

The CLI emits human diagnostics or JSON with schema `tavik.diagnostic.v1`.
Diagnostic identifiers are provisional during 0.x. The parser/checker currently
operates on normalized source, so columns can be approximate after a
transformed function header; line counts are preserved by the frontend, and
module diagnostics are remapped to their original file/line.
