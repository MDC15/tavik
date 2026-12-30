# Tavik Language Specification — executable core

Status: 0.2 alpha; this document defines the executable subset. Wider language
features are roadmap/targets, not claims of implementation.

## Source

UTF-8 text, `.tvk` extension, case-sensitive ASCII identifiers in the current
lexer. `//` line comments are accepted. Semicolons/newlines separate statements.
`struct` is accepted as surface syntax for the bootstrap `shape` declaration.

## Grammar sketch

```ebnf
module       = { import | struct_decl | function } ;
import       = "import" "std::io" ;
struct_decl  = ("struct" | "shape") ident "{" { field [","] } "}" ;
field        = ident ":" type ["between" expr "and" expr] ;
function     = ["pub"] "fn" ident "(" [parameters] ")"
               ["->" type] ["!" "{" [effects] "}"] block ;
parameters   = parameter { "," parameter } ;
parameter    = ident ":" ["&" | "&mut"] type
             | ("own" | "view" | "viewmut" | "share" | "inout") ident ":" type ;
type         = "i32" | "i64" | "f64" | "bool" | "String" | "str" | "Unit"
             | ident ;
block        = "{" { statement } "}" ;
statement    = ("let" | "let mut" | "var") ident [":" type] "=" expr
             | lvalue ("=" | "+=" | "-=" | "*=" | "/=") expr
             | "return" [expr]
             | "if" expr block ["else" (block | if_stmt)]
             | "if" "let" ident "=" expr block ["else" block]
             | "while" expr block
             | "arena" ident block
             | expr ;
```

The grammar above is intentionally smaller than the roadmap grammar. The
compiler normalizes `let mut` to mutable `var`, `struct` to `shape`, and
`println(...)`/`io::println(...)` to the scalar print intrinsic. `let` is
immutable; `var` is mutable. Supported operators: unary `-`/`!`/`not`, `* / %`,
`+ -`, comparisons, `here`-style `between`, `and`/`or` (also `&&`/`||` surface
aliases). Integer division `/` produces a Float in the current checker; native
LLVM lowering converts operands to floating-point for `/`.

## Builtins

Implemented builtins: `print` (via `std::io::println`/`println`), `assert(Bool)`,
`min`, `max`, `abs`, `len(Text)`, and `some(T)`. `print` requires the `io`
effect. `assert` aborts execution with a panic message when false.
`min`/`max`/`abs` support integer and float operands; `len` returns an integer
byte length for strings.

## Option

`Option<T>` supports `some(value)`, `none` (when the expected `Option<T>` type
is known from an annotation, return type, parameter or field), and
`if let name = value { ... } else { ... }`. The bound value is immutable inside
the `then` branch. `== none` and `!= none` compare the tag; general
Option-to-Option equality and printing `Option` values are not implemented
natively and fail with diagnostics.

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
current LLVM backend. Structs are supported as owned values; borrowed native
parameters (`&T`/`&mut T`) are parsed and checked but rejected by native
lowering until pointer/lifetime lowering exists. See `docs/spec/ownership.md`.

Unsupported constructs (`Result<T, E>`/`try`, fallible functions, `within`
deadlines, async, user-defined generics, traits, enums, pattern matching
beyond `if let`, modules other than `std::io`) must fail with diagnostics rather
than being silently miscompiled.

## Diagnostics

The CLI emits human diagnostics or JSON with schema `tavik.diagnostic.v1`.
Diagnostic identifiers are provisional during 0.x. The parser/checker currently
operates on normalized source, so columns can be approximate after a
transformed function header; line counts are preserved by the frontend.
