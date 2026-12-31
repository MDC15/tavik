# Tavik Language Specification — executable core

Status: 0.2 alpha; this document defines the executable subset. Wider language
features are roadmap/targets, not claims of implementation.

## Source

UTF-8 text, `.tvk` extension, case-sensitive ASCII identifiers in the current
lexer. `//` line comments are accepted. Semicolons/newlines separate statements.
`struct` is accepted as surface syntax for the bootstrap `shape` declaration.

## Grammar sketch

```ebnf
module       = { import | struct_decl | enum_decl | function } ;
import       = "import" "std::io" ;
struct_decl  = ("struct" | "shape") ident "{" { field [","] } "}" ;
enum_decl    = ["pub"] "enum" ident "{"
               { variant [","] } "}" ;
variant      = ident ["(" [type { "," type }] ")"] ;
field        = ident ":" type ["between" expr "and" expr] ;
function     = ["pub"] "fn" ident "(" [parameters] ")"
               ["->" type] ["!" "{" [effects] "}"] block ;
parameters   = parameter { "," parameter } ;
parameter    = ident ":" ["&" | "&mut"] type
             | ("own" | "view" | "viewmut" | "share" | "inout") ident ":" type ;
type         = "i32" | "i64" | "f64" | "bool" | "String" | "str" | "Unit"
             | "Option" "<" type ">" | "Result" "<" type "," type ">"
             | ident ;
block        = "{" { statement } "}" ;
statement    = ("let" | "let mut" | "var") ident [":" type] "=" expr
             | lvalue ("=" | "+=" | "-=" | "*=" | "/=") expr
             | "return" [expr]
             | "if" expr block ["else" (block | if_stmt)]
             | "if" "let" ident "=" expr block ["else" block]
             | "match" expr "{" { pattern "=>" block [","] } "}"
             | "while" expr block
             | "arena" ident block
             | expr ;
pattern      = "_" | ident "." ident ["(" [ident { "," ident }] ")"]
```

The grammar above is intentionally smaller than the roadmap grammar. The
compiler normalizes `let mut` to mutable `var`, `struct` to `shape`, `::`
qualified paths to `.`, and `println(...)`/`io::println(...)` to the scalar
print intrinsic. `let` is immutable; `var` is mutable. Supported operators:
unary `-`/`!`/`not` and prefix `try`, `* / %`, `+ -`, comparisons, `here`-style
`between`, `and`/`or` (also `&&`/`||` surface aliases). Integer division `/`
produces a Float in the current checker; native LLVM lowering converts operands
to floating-point for `/`.

## Builtins

Implemented builtins: `print` (via `std::io::println`/`println`), `assert(Bool)`,
`min`, `max`, `abs`, `len(Text)`, `some(T)`, `ok(T)`, and `err(E)`. `print`
requires the `io` effect. `assert` aborts execution with a panic message when
false. `min`/`max`/`abs` support integer and float operands; `len` returns an
integer byte length for strings.

## Option

`Option<T>` supports `some(value)`, `none` (when the expected `Option<T>` type
is known from an annotation, return type, parameter or field), and
`if let name = value { ... } else { ... }`. The bound value is immutable inside
the `then` branch. `== none` and `!= none` compare the tag; general
Option-to-Option equality and printing `Option` values are not implemented
natively and fail with diagnostics.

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

## Enums and match

`enum Name { Variant, Variant(Type, ...) }` declares variants with zero or more
positional payload fields. Values are constructed as `Name.Variant` or
`Name.Variant(args...)` (`Name::Variant` is accepted on the surface and
normalized). `match value { Name.Variant(bindings...) => { ... } _ => { ... } }`
matches enum values; arms must be exhaustive over variants or include a single
wildcard. Missing/unknown/duplicate variants, duplicate wildcards, unreachable
arms after a wildcard, wrong binding arity, non-enum matched values, and wrong
enum names produce diagnostics. Pattern bindings are immutable views. Payload
bindings and enum construction follow the copy/move rules: enums whose payload
types are all copy types are copy values, otherwise moving a non-copy payload
moves its source place. Enums are matched as statements; enum printing,
enum equality, recursive enum layout in native output, and pattern matching
beyond variant/wildcard/`if let` forms are not implemented and fail explicitly.

## Structs

`struct`/`shape` declarations define fields; constructors use named arguments
(`Player(name: "hero", health: 100)`). Fields can declare inclusive invariants
with `between lower and upper`, checked at construction in the interpreter and
native backends. Structs have value semantics in the current native LLVM path:
they are passed/returned by value and assignment copies fields.

## Effects

A function may declare `!{io, state, alloc, fail}`. In 0.2 the checker supports
the inherited bootstrap effect subset; the only executable standard intrinsic
is scalar `io::println`/`io::print` and `assert`/math builtins. Imports are
accepted for `std::io` but not module-resolved or linked.

## Types and ownership

Executable primitive types are integer, float, bool, Text/String and Unit.
`Duration`/`Bytes`/`Length`/`Frequency`/`Percent` literals are handled by the
interpreter/checker for dimensional arithmetic but are not lowered by the
current LLVM backend. Structs, enums with copy payloads, and Results/Option
over copy types are copy values; aggregates with non-copy payloads move.
Borrowed native parameters (`&T`/`&mut T`) are parsed and checked but rejected
by native lowering until pointer/lifetime lowering exists. See
`docs/spec/ownership.md`.

Unsupported constructs (declared `fails`/host-capability fallible calls in the
native LLVM path, `within` deadlines, async, user-defined generics, traits,
pattern matching beyond enum variant/wildcard matches and `if let`, modules
other than `std::io`, printed/compared enum/Option/Result values, and recursive
enum layout in native output) must fail with diagnostics rather than being
silently miscompiled.

## Diagnostics

The CLI emits human diagnostics or JSON with schema `tavik.diagnostic.v1`.
Diagnostic identifiers are provisional during 0.x. The parser/checker currently
operates on normalized source, so columns can be approximate after a
transformed function header; line counts are preserved by the frontend.
