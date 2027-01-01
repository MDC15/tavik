# Ownership and borrowing: status of the current subset

The design target for stable Tavik is value ownership with explicit `&T` shared
borrows and `&mut T` exclusive borrows. `Own<T>` is an owning handle for selected
runtime/FFI boundaries; `Share<T>` and `Weak<T>` are intended to make shared
ownership explicit. A safe mutable borrow must be exclusive with all other
accesses, and no reference may outlive its owner.

## Implemented in 0.2

`tavik/_core/borrow_check.py` runs a CFG-based forward dataflow analysis over
each bootstrap AST function (integrated into `frontend.compile_source`):

- Statement CFG generation for `if`/`else`, `while` back-edges, returns,
  `match`, `if let`, `arena` blocks, branches and lexical scopes.
- Ownership state tracks moved places and active shared/exclusive loans across
  control-flow joins, loop back-edges and nested calls.
- Diagnostics: `OWNERSHIP_USE_AFTER_MOVE_001`,
  `OWNERSHIP_MOVE_BORROWED_001`, `OWNERSHIP_BORROW_ALIAS_001`,
  `OWNERSHIP_BORROW_ESCAPE_001`, `OWNERSHIP_BORROW_TEMP_001`,
  `OWNERSHIP_BORROW_MUT_001`, `OWNERSHIP_MUTATION_001`.
- Field-sensitive places: moving `a.x` does not move `a.y`; sibling field
  borrows such as `f(&mut a.x, &mut a.y)` are allowed; accessing a moved field
  or moving/escaping a partially moved aggregate is rejected.
- Move/copy distinction: scalar and `Text`/unit/dimension types,
  `Option<copy>`, `Result<copy, copy>`, and enums whose payloads are all copy
  are copy values; structs and aggregates with non-copy payloads move into
  `own` parameters or constructor payloads. `if let` and `match` pattern
  bindings are immutable views of extracted payloads.
- Branch merge: a value possibly moved on one branch is unavailable after the
  join; loop-carried moves are rejected on the back-edge.
- Interprocedural call boundaries: call arguments are checked against callee
  parameter signatures (`own`, `view`, `viewmut`, `share`, `inout`). Shared
  and exclusive loans conflict when overlapping, moved values cannot be passed
  while borrowed, borrowed parameters cannot be moved into `own` parameters or
  returned, and mutation through a shared `view` is rejected. Borrowed trait
  receivers and forwarded borrowed parameters use the same call-boundary rules.
- Generic parameters are conservatively treated as potentially owning when
  copied out of a borrowed parameter: returning or moving a borrowed `T` is
  rejected, while forwarding a borrowed `T` to another `view` parameter is
  allowed. Pattern bindings derived from a borrowed parameter inherit strict
  borrow tracking.
- Lifetime/borrow behavior is call-scoped: every borrowed argument loan ends at
  the call boundary; there are no first-class reference values to store, return
  or capture, so escape safety is enforced by the signature-aware analysis and
  return checks.
- Reassignment of a moved mutable local reinitializes it.

## Native lowering of call-scoped borrows

LLVM lowering (`tavik/llvm_backend.py`) accepts borrowed parameters proven safe
by the analysis: borrowed parameters arrive as pointers to the caller's place,
MIR calls carry the caller place `(root, field-path)` for every borrowed
argument, and loads/stores through the parameter operate on the caller's
storage. This covers scalars, structs, nested field places, forwarding a
borrowed parameter to another borrowed parameter, and borrowed trait receivers
(`self: &Self`, `self: &mut Self`). The interpreter mirrors mutation with
`Cell`/`FieldCell` bindings, and tests compare interpreter and native output.
The legacy C backend still rejects borrowed parameter modes explicitly.

The utility layer `tavik/_core/ownership.py` additionally provides
scope-bound borrow tokens, overlap checks for parent/child place paths, linear
`Own` handling, reference-counted `Share`, and generation-checked entity IDs.

## Limitations

`OWNERSHIP_*` analysis is a statement-level CFG pass with signature-aware call
boundary checks and return-escape validation. It does not implement Rust-style
region/lifetime annotations, inferred lifetimes on returned references,
interprocedural loan summaries for stored references, closures capturing
references, self-referential types, pinning, Send/Sync, async cancellation
safety, or safe FFI pointer contracts. Borrowed parameters are limited to
call-scoped uses; references cannot be returned, stored in aggregates, or
outlive the call. Native LLVM lowers owned scalar/struct/`Option<T>`/`Result<T,
E>`/enum values (excluding recursive enum layouts) and call-scoped borrowed
parameters; the legacy C backend accepts scalars and Option lowerings only and
rejects borrowed parameters explicitly.

No project should claim memory safety guarantees stronger than those explicitly
validated by the current subset. Full region/lifetime inference and a proven
borrow checker remain a release gate for 1.0.
