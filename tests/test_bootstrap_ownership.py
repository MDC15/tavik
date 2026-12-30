import unittest
from tavik._core.ownership import BorrowChecker, BorrowKind, EntityStore, EntityId, OwnershipError, Shared, Own
from tavik._core.parser import parse
from tavik._core.checker import check_program


def error_codes(source: str) -> set[str]:
    return {d.code for d in check_program(parse(source), source, "ownership.tvk") if d.severity == "error"}


class OwnershipPrimitiveTests(unittest.TestCase):
    def test_shared_borrows_can_coexist(self):
        checker = BorrowChecker()
        first = checker.borrow("world.player", BorrowKind.VIEW)
        second = checker.borrow("world.player", BorrowKind.VIEW)
        checker.access("world.player")
        with self.assertRaises(OwnershipError): checker.access("world.player", write=True)
        first.release(); second.release()
        checker.access("world.player", write=True)

    def test_parent_and_child_places_overlap(self):
        checker = BorrowChecker()
        token = checker.borrow("world.player.health", "viewmut")
        with self.assertRaises(OwnershipError): checker.borrow("world.player", "view")
        with self.assertRaises(OwnershipError): checker.access("world.player")
        # Sibling fields are disjoint places in the 0.1 place-path model.
        checker.access("world.player.name")
        token.release()

    def test_exclusive_borrow_blocks_all_aliases(self):
        checker = BorrowChecker()
        token = checker.borrow("world.player", BorrowKind.VIEW_MUT)
        with self.assertRaises(OwnershipError): checker.borrow("world.player", BorrowKind.VIEW)
        with self.assertRaises(OwnershipError): checker.access("world.player")
        token.release()
        checker.access("world.player")

    def test_borrow_scope_releases_tokens(self):
        checker = BorrowChecker()
        checker.push_scope()
        checker.borrow("actor", "viewmut")
        checker.pop_scope()
        token = checker.borrow("actor", "view")
        token.release()

    def test_move_rejected_while_borrowed_and_after_move(self):
        checker = BorrowChecker()
        token = checker.borrow("actor", "view")
        with self.assertRaises(OwnershipError): checker.move("actor")
        token.release(); checker.move("actor")
        with self.assertRaises(OwnershipError): checker.access("actor")

    def test_generation_id_invalidates_deleted_entity(self):
        store = EntityStore[dict]()
        old = store.add({"health": 100})
        self.assertEqual(store.get(old)["health"], 100)
        store.remove(old)
        new = store.add({"health": 50})
        self.assertEqual(old.index, new.index)
        self.assertNotEqual(old.generation, new.generation)
        self.assertIsNone(store.get(old))
        self.assertEqual(store.get(new)["health"], 50)

    def test_own_is_linear(self):
        owner = Own({"value": 7})
        moved = owner.take()
        self.assertEqual(moved.value["value"], 7)
        with self.assertRaises(OwnershipError): _ = owner.value

    def test_shared_refcount(self):
        value = Shared({"n": 1})
        alias = value.clone()
        self.assertEqual(value.ref_count, 2)
        alias.release()
        self.assertEqual(value.ref_count, 1)


class StaticBorrowTests(unittest.TestCase):
    def test_viewmut_mutates_and_view_is_read_only(self):
        ok = '''shape Actor { health: Int }\nfn damage(viewmut actor: Actor) { actor.health = 1 }\nfn inspect(view actor: Actor) returns Int { return actor.health }\n'''
        self.assertEqual(error_codes(ok), set())
        bad = '''shape Actor { health: Int }\nfn damage(view actor: Actor) { actor.health = 1 }\n'''
        self.assertIn("OWNERSHIP_MUTATION_001", error_codes(bad))

    def test_move_dataflow_merges_if_else_without_false_positive_inside_else(self):
        source = '''shape Actor { health: Int }\nfn consume(own actor: Actor) { }\nfn main(flag: Bool) {\n  let actor = Actor(health: 10)\n  if flag { consume(actor) } else { print(actor.health) }\n}\n'''
        codes = error_codes(source)
        self.assertNotIn("OWNERSHIP_USE_AFTER_MOVE_001", codes)

    def test_possible_move_in_one_branch_invalidates_after_if(self):
        source = '''shape Actor { health: Int }\nfn consume(own actor: Actor) { }\nfn main(flag: Bool) {\n  let actor = Actor(health: 10)\n  if flag { consume(actor) }\n  print(actor.health)\n}\n'''
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", error_codes(source))

    def test_own_and_view_same_place_conflict(self):
        source = '''shape Actor { health: Int }\nfn f(own a: Actor, view b: Actor) { }\nfn main() { let actor = Actor(health: 10)\n f(actor, actor)\n}\n'''
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", error_codes(source))

    def test_mutable_and_shared_alias_conflict(self):
        source = '''shape Actor { health: Int }\nfn f(view a: Actor, viewmut b: Actor) { }\nfn main() { var actor = Actor(health: 10)\n f(actor, actor)\n}\n'''
        self.assertIn("OWNERSHIP_BORROW_ALIAS_001", error_codes(source))

    def test_owned_shape_cannot_be_used_after_move(self):
        source = '''shape Actor { health: Int }\nfn consume(own actor: Actor) { }\nfn main() { let actor = Actor(health: 10)\n consume(actor)\n print(actor.health)\n}\n'''
        codes = error_codes(source)
        self.assertIn("OWNERSHIP_USE_AFTER_MOVE_001", codes)

    def test_borrowed_value_cannot_escape_in_return(self):
        source = '''shape Actor { health: Int }\nfn invalid(view actor: Actor) returns Actor { return actor }\n'''
        self.assertIn("OWNERSHIP_BORROW_ESCAPE_001", error_codes(source))

    def test_borrowed_value_cannot_be_moved_into_own(self):
        source = '''shape Actor { health: Int }\nfn consume(own actor: Actor) { }\nfn relay(view actor: Actor) { consume(actor) }\n'''
        self.assertIn("OWNERSHIP_MOVE_BORROWED_001", error_codes(source))


if __name__ == "__main__": unittest.main()
