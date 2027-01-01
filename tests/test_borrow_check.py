import unittest

from tavik._core.borrow_check import check_borrows
from tavik._core.parser import parse


def diagnostics(source: str):
    program = parse(source)
    return check_borrows(program, source, "borrow.tvk")


def codes(source: str) -> set[str]:
    return {diag.code for diag in diagnostics(source) if diag.severity == "error"}


class BorrowCheckTests(unittest.TestCase):
    def test_use_after_move(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main() {\n"
            "  let a = Actor(health: 1)\n"
            "  consume(a)\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(source))

    def test_diagnostic_line_and_column(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main() {\n"
            "  let a = Actor(health: 1)\n"
            "  consume(a)\n"
            "  print(a.health)\n"
            "}\n"
        )
        diag = next(d for d in diagnostics(source) if d.code == "OWNERSHIP_USE_AFTER_MOVE_001")
        self.assertEqual(diag.line, 6)
        self.assertEqual(diag.column, 9)
        self.assertEqual(diag.file, "borrow.tvk")

    def test_two_mutable_borrows_conflict(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn both(viewmut a: Actor, viewmut b: Actor) { }\n"
            "fn main() {\n"
            "  var a = Actor(health: 1)\n"
            "  both(a, a)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_BORROW_ALIAS_001", codes(source))

    def test_shared_and_mutable_borrows_conflict(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn mixed(view a: Actor, viewmut b: Actor) { }\n"
            "fn reversed(viewmut a: Actor, view b: Actor) { }\n"
            "fn main() {\n"
            "  var a = Actor(health: 1)\n"
            "  mixed(a, a)\n"
            "  reversed(a, a)\n"
            "}\n"
        )
        diags = diagnostics(source)
        alias = [d for d in diags if d.code == "OWNERSHIP_BORROW_ALIAS_001"]
        self.assertEqual(len(alias), 2)

    def test_valid_shared_borrows_and_sequential_mutable_borrows(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn read(view a: Actor, view b: Actor) { }\n"
            "fn take(viewmut a: Actor) { a.health = 1 }\n"
            "fn relay(viewmut a: Actor) { take(a) }\n"
            "fn main() {\n"
            "  var a = Actor(health: 1)\n"
            "  read(a, a)\n"
            "  take(a)\n"
            "  take(a)\n"
            "  relay(a)\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

    def test_borrow_escape_in_return(self):
        bad = (
            "shape Actor { health: Int }\n"
            "fn invalid(view a: Actor) returns Actor { return a }\n"
            "fn invalid_mut(viewmut a: Actor) returns Actor { return a }\n"
        )
        self.assertIn("OWNERSHIP_BORROW_ESCAPE_001", codes(bad))
        good = (
            "shape Actor { health: Int }\n"
            "fn inspect(view a: Actor) returns Int { return a.health }\n"
        )
        self.assertEqual(codes(good), set())

    def test_branch_move_state_merging(self):
        one_path = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main(flag: Bool) {\n"
            "  let a = Actor(health: 1)\n"
            "  if flag { consume(a) }\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(one_path))

        both_paths = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main(flag: Bool) {\n"
            "  let a = Actor(health: 1)\n"
            "  if flag { consume(a) } else { consume(a) }\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(both_paths))

        only_else = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main(flag: Bool) {\n"
            "  let a = Actor(health: 1)\n"
            "  if flag { consume(a) } else { print(a.health) }\n"
            "}\n"
        )
        self.assertEqual(codes(only_else), set())

        returned_branch = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main(flag: Bool) {\n"
            "  let a = Actor(health: 1)\n"
            "  if flag { consume(a); return }\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertEqual(codes(returned_branch), set())

    def test_loop_carried_move_is_rejected(self):
        moved_each_iteration = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main() {\n"
            "  let a = Actor(health: 1)\n"
            "  while true {\n"
            "    consume(a)\n"
            "  }\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(moved_each_iteration))

        moved_then_used_next_iteration = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main() {\n"
            "  let a = Actor(health: 1)\n"
            "  while false {\n"
            "    print(a.health)\n"
            "    consume(a)\n"
            "  }\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(moved_then_used_next_iteration))

    def test_field_sensitive_partial_move_and_sibling_access(self):
        source = (
            "shape Inner { n: Int }\n"
            "shape Pair { left: Inner, right: Inner }\n"
            "fn consume(own x: Inner) { }\n"
            "fn main() {\n"
            "  let p = Pair(left: Inner(n: 1), right: Inner(n: 2))\n"
            "  consume(p.left)\n"
            "  print(p.right.n)\n"
            "  print(p.left.n)\n"
            "}\n"
        )
        diags = [d for d in diagnostics(source) if d.code == "OWNERSHIP_USE_AFTER_MOVE_001"]
        self.assertEqual(len(diags), 1)

    def test_field_sensitive_sibling_borrows_allowed(self):
        source = (
            "shape Inner { n: Int }\n"
            "shape Pair { left: Inner, right: Inner }\n"
            "fn both(viewmut a: Inner, viewmut b: Inner) { a.n = 1; b.n = 2 }\n"
            "fn main() {\n"
            "  var p = Pair(left: Inner(n: 1), right: Inner(n: 2))\n"
            "  both(p.left, p.right)\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

    def test_overlapping_parent_child_borrows_conflict(self):
        source = (
            "shape Inner { n: Int }\n"
            "shape Pair { left: Inner, right: Inner }\n"
            "fn both(viewmut a: Pair, viewmut b: Inner) { }\n"
            "fn main() {\n"
            "  var p = Pair(left: Inner(n: 1), right: Inner(n: 2))\n"
            "  both(p, p.left)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_BORROW_ALIAS_001", codes(source))

    def test_moving_whole_after_partial_move_is_rejected(self):
        source = (
            "shape Inner { n: Int }\n"
            "shape Pair { left: Inner, right: Inner }\n"
            "fn consume_inner(own x: Inner) { }\n"
            "fn consume_pair(own p: Pair) { }\n"
            "fn main() {\n"
            "  let p = Pair(left: Inner(n: 1), right: Inner(n: 2))\n"
            "  consume_inner(p.left)\n"
            "  consume_pair(p)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(source))

    def test_borrowed_parameter_cannot_move_into_own(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn relay_view(view a: Actor) { consume(a) }\n"
            "fn relay_viewmut(viewmut a: Actor) { consume(a) }\n"
            "fn relay_share(share a: Actor) { consume(a) }\n"
        )
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", codes(source))
        self.assertEqual(
            codes(source),
            {"OWNERSHIP_MOVE_BORROWED_001"},
        )

    def test_mutation_of_immutable_and_shared_borrow(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn by_view(view a: Actor) { a.health = 1 }\n"
            "fn by_own(a: Actor) { a.health = 1 }\n"
            "fn by_viewmut(viewmut a: Actor) { a.health = 1 }\n"
            "fn by_inout(inout a: Actor) { a.health = 1 }\n"
            "fn main() {\n"
            "  let local = Actor(health: 1)\n"
            "  local.health = 2\n"
            "  var mutable = Actor(health: 1)\n"
            "  mutable.health = 3\n"
            "}\n"
        )
        mutation = [d for d in diagnostics(source) if d.code == "OWNERSHIP_MUTATION_001"]
        self.assertEqual(len(mutation), 3)

    def test_reassignment_after_move_reinitializes(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main() {\n"
            "  var a = Actor(health: 1)\n"
            "  consume(a)\n"
            "  a = Actor(health: 2)\n"
            "  print(a.health)\n"
            "  consume(a)\n"
            "  let a = Actor(health: 3)\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

    def test_borrow_of_temporary_is_rejected(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn inspect(view a: Actor) { }\n"
            "fn make() returns Actor { return Actor(health: 1) }\n"
            "fn main() {\n"
            "  inspect(Actor(health: 1))\n"
            "  inspect(make())\n"
            "}\n"
        )
        diags = [d for d in diagnostics(source) if d.code == "OWNERSHIP_BORROW_TEMP_001"]
        self.assertEqual(len(diags), 2)

    def test_borrow_inside_if_and_arena_does_not_leak(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn take(viewmut a: Actor) { a.health = 1 }\n"
            "fn main() {\n"
            "  var a = Actor(health: 1)\n"
            "  if true {\n"
            "    take(a)\n"
            "  }\n"
            "  take(a)\n"
            "  arena frame {\n"
            "    take(a)\n"
            "  }\n"
            "  take(a)\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

    def test_copy_types_never_move(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn consume_int(own n: Int) { }\n"
            "fn consume_bool(own b: Bool) { }\n"
            "fn main() {\n"
            "  let x = 1\n"
            "  consume_int(x)\n"
            "  print(x)\n"
            "  var y = x\n"
            "  y = x\n"
            "  consume_int(y)\n"
            "  let flag = true\n"
            "  consume_bool(flag)\n"
            "  if flag { print(flag) }\n"
            "  let text = \"hello\"\n"
            "  let copied_text = text\n"
            "  print(copied_text)\n"
            "  let opt: Option<Int> = some(x)\n"
            "  let copied_opt = opt\n"
            "  let a = Actor(health: x)\n"
            "  consume_int(a.health)\n"
            "  let z = a.health\n"
            "  consume_int(z)\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

    def test_own_borrow_same_call_conflict(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn f(own a: Actor, view b: Actor) { }\n"
            "fn main() {\n"
            "  let actor = Actor(health: 10)\n"
            "  f(actor, actor)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", codes(source))

    def test_if_let_and_if_let_borrow_escape(self):
        good = (
            "shape Actor { health: Int }\n"
            "fn main() {\n"
            "  let opt = some(Actor(health: 1))\n"
            "  if let x = opt {\n"
            "    print(x.health)\n"
            "  } else {\n"
            "    print(0)\n"
            "  }\n"
            "}\n"
        )
        self.assertEqual(codes(good), set())

        bad = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn main() {\n"
            "  let opt = some(Actor(health: 1))\n"
            "  if let x = opt {\n"
            "    consume(x)\n"
            "  }\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", codes(bad))

    def test_option_result_and_enum_payload_moves(self):
        source = (
            "shape Item { n: Int }\n"
            "enum Boxed { Pack(Item) }\n"
            "fn main() {\n"
            "  let a = Item(n: 1)\n"
            "  let opt = some(a)\n"
            "  print(a.n)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(source))

        source = (
            "shape Item { n: Int }\n"
            "fn main() {\n"
            "  let a = Item(n: 1)\n"
            "  let result: Result<Item, Int> = ok(a)\n"
            "  print(a.n)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(source))

        source = (
            "shape Item { n: Int }\n"
            "fn main() {\n"
            "  let a = Item(n: 1)\n"
            "  let result: Result<Int, Item> = err(a)\n"
            "  print(a.n)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(source))

        source = (
            "shape Item { n: Int }\n"
            "enum Boxed { Pack(Item) }\n"
            "fn main() {\n"
            "  let a = Item(n: 1)\n"
            "  let boxed = Boxed.Pack(a)\n"
            "  print(a.n)\n"
            "}\n"
        )
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes(source))

    def test_generic_borrowed_parameters_cannot_move_or_escape(self):
        escape = (
            "fn leak<T>(view p: T) returns T { return p }\n"
            "fn main() { }\n"
        )
        self.assertIn("OWNERSHIP_BORROW_ESCAPE_001", codes(escape))
        move = (
            "fn consume<T>(own p: T) returns T { return p }\n"
            "fn relay<T>(view p: T) returns T { return consume(p) }\n"
            "fn main() { }\n"
        )
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", codes(move))
        ok = (
            "fn inspect<T>(view p: T) returns Int { return 1 }\n"
            "fn relay<T>(view p: T) returns Int { return inspect(p) }\n"
            "fn main() { }\n"
        )
        self.assertEqual(codes(ok), set())

    def test_loop_reinitialization_and_branch_reinitialization(self):
        source = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) returns Int { return a.health }\n"
            "fn main(flag: Bool) {\n"
            "  var a = Actor(health: 1)\n"
            "  var i = 0\n"
            "  while i < 3 {\n"
            "    let value = consume(a)\n"
            "    a = Actor(health: value + 1)\n"
            "    i = i + 1\n"
            "  }\n"
            "  if flag { consume(a) } else { print(a.health) }\n"
            "  a = Actor(health: 9)\n"
            "  print(a.health)\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

    def test_interprocedural_borrow_boundaries(self):
        source = (
            "shape Inner { n: Int }\n"
            "shape Pair { left: Inner, right: Inner }\n"
            "fn read(view p: Pair) returns Int { return p.left.n }\n"
            "fn relay(view p: Pair) returns Int { return read(p) }\n"
            "fn bump(viewmut p: Pair) { p.left.n = p.left.n + 1 }\n"
            "fn bump_twice(viewmut p: Pair) { bump(p); bump(p) }\n"
            "fn main() {\n"
            "  var p = Pair(left: Inner(n: 1), right: Inner(n: 2))\n"
            "  bump_twice(p)\n"
            "  print(relay(p))\n"
            "}\n"
        )
        self.assertEqual(codes(source), set())

        nested_escape = (
            "shape Inner { n: Int }\n"
            "shape Pair { left: Inner, right: Inner }\n"
            "fn pick(view p: Pair) returns Inner { return p.left }\n"
            "fn main() { }\n"
        )
        self.assertIn("OWNERSHIP_BORROW_ESCAPE_001", codes(nested_escape))

        forward_to_own = (
            "shape Actor { health: Int }\n"
            "fn consume(own a: Actor) { }\n"
            "fn forward(view a: Actor) { consume(a) }\n"
            "fn outer(view a: Actor) { forward(a) }\n"
            "fn main() { }\n"
        )
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", codes(forward_to_own))

    def test_valid_whole_program_has_no_diagnostics(self):
        source = (
            "shape Actor { health: Int, name: Text }\n"
            "fn damage(viewmut actor: Actor, amount: Int) {\n"
            "  actor.health = actor.health - amount\n"
            "}\n"
            "fn describe(view actor: Actor) returns Text {\n"
            "  return actor.name\n"
            "}\n"
            "fn make_actor() returns Actor {\n"
            "  return Actor(health: 10, name: \"hero\")\n"
            "}\n"
            "fn main(flag: Bool) {\n"
            "  var actor = make_actor()\n"
            "  let label = describe(actor)\n"
            "  if flag {\n"
            "    damage(actor, 2)\n"
            "  } else {\n"
            "    damage(actor, 1)\n"
            "  }\n"
            "  print(label)\n"
            "  print(actor.health)\n"
            "}\n"
        )
        self.assertEqual(diagnostics(source), [])


if __name__ == "__main__":
    unittest.main()
