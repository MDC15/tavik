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
  `arena` blocks, branches and lexical scopes.
- Ownership state tracks moved places and active shared/exclusive loans across
  control-flow joins and loops.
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
- Borrowed parameter boundaries: `view`/`share` are shared loans,
  `viewmut`/`inout` exclusive mutable places; borrowed parameters cannot be
  moved into `own` parameters or returned; mutation through `view` is rejected.
- Reassignment of a moved mutable local reinitializes it.

The utility layer `tavik/_core/ownership.py` additionally provides
scope-bound borrow tokens, overlap checks for parent/child place paths, linear
`Own` handling, reference-counted `Share`, and generation-checked entity IDs.

## Limitations

`OWNERSHIP_*` analysis is a single-function, statement-level CFG pass; it does
not implement Rust-style region/lifetime inference, interprocedural loan
propagation, closures, self-referential types, pinning, Send/Sync, async
cancellation safety, or safe FFI pointer contracts. Native LLVM lowering
currently accepts owned scalar, struct, `Option<T>`, `Result<T, E>` and enum
values (excluding recursive enum layouts); the legacy C backend accepts scalars
only. Both reject borrowed function parameters with an explicit backend
diagnostic rather than pretending to preserve borrow semantics.

No project should claim memory safety guarantees stronger than those explicitly
validated by the 0.2 subset. Full borrow checking and lifetime inference remain
a release gate for 1.0.
