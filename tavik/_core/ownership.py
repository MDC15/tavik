"""Ownership primitives and a small borrow-state engine used by Tavik 0.1.

The static checker enforces borrow modes at function boundaries. This module is
also usable by compiler/runtime components to validate scope-based borrows.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Generic, TypeVar

T = TypeVar("T")


class OwnershipError(RuntimeError):
    pass


class BorrowKind(str, Enum):
    VIEW = "view"
    VIEW_MUT = "viewmut"


@dataclass(frozen=True, order=True)
class EntityId:
    index: int
    generation: int

    def __str__(self) -> str:
        return f"{self.index}:{self.generation}"


@dataclass
class _Slot(Generic[T]):
    generation: int = 1
    value: T | None = None
    alive: bool = False


@dataclass
class _BorrowState:
    shared: set[int] = field(default_factory=set)
    exclusive: int | None = None


class BorrowToken:
    def __init__(self, checker: "BorrowChecker", place: str, token_id: int, kind: BorrowKind, scope: int):
        self._checker = checker
        self.place = place
        self.token_id = token_id
        self.kind = kind
        self.scope = scope
        self._active = True

    def release(self) -> None:
        if self._active:
            self._checker.release(self)
            self._active = False

    def __enter__(self) -> "BorrowToken":
        return self

    def __exit__(self, *_exc) -> None:
        self.release()


class BorrowChecker:
    """Scope-aware alias checker for compiler passes and runtime assertions."""
    def __init__(self) -> None:
        self._states: dict[str, _BorrowState] = {}
        self._active: dict[int, BorrowToken] = {}
        self._next_id = 1
        self._scope = 0
        self._scope_stack: list[int] = [0]
        self._moved: set[str] = set()

    @property
    def scope(self) -> int:
        return self._scope_stack[-1]

    def push_scope(self) -> int:
        self._scope += 1
        self._scope_stack.append(self._scope)
        return self._scope

    def pop_scope(self) -> None:
        if len(self._scope_stack) == 1:
            raise OwnershipError("cannot pop the root ownership scope")
        scope = self._scope_stack.pop()
        for token in list(self._active.values()):
            if token.scope == scope:
                token.release()

    @staticmethod
    def _overlaps(left: str, right: str) -> bool:
        return left == right or left.startswith(right + ".") or right.startswith(left + ".")

    def _overlapping_active(self, place: str) -> list[tuple[str, _BorrowState]]:
        return [(other, state) for other, state in self._states.items()
                if self._overlaps(place, other) and (state.exclusive is not None or state.shared)]

    def borrow(self, place: str, kind: BorrowKind | str) -> BorrowToken:
        kind = BorrowKind(kind)
        if place in self._moved:
            raise OwnershipError(f"use of moved value '{place}'")
        active = self._overlapping_active(place)
        if kind is BorrowKind.VIEW:
            if any(state.exclusive is not None for _, state in active):
                raise OwnershipError(f"cannot create view of '{place}' while an overlapping place is mutably borrowed")
        else:
            if active:
                raise OwnershipError(f"cannot mutably borrow '{place}' while an overlapping borrow is active")
        state = self._states.setdefault(place, _BorrowState())
        token_id = self._next_id
        self._next_id += 1
        token = BorrowToken(self, place, token_id, kind, self.scope)
        if kind is BorrowKind.VIEW:
            state.shared.add(token_id)
        else:
            state.exclusive = token_id
        self._active[token_id] = token
        return token

    def release(self, token: BorrowToken) -> None:
        current = self._active.pop(token.token_id, None)
        if current is None:
            return
        state = self._states[token.place]
        if token.kind is BorrowKind.VIEW:
            state.shared.discard(token.token_id)
        elif state.exclusive == token.token_id:
            state.exclusive = None

    def move(self, place: str) -> None:
        if self._overlapping_active(place):
            raise OwnershipError(f"cannot move '{place}' while borrowed")
        if place in self._moved:
            raise OwnershipError(f"value '{place}' was already moved")
        self._moved.add(place)

    def access(self, place: str, *, write: bool = False) -> None:
        if place in self._moved:
            raise OwnershipError(f"use of moved value '{place}'")
        active = self._overlapping_active(place)
        if not write and any(state.exclusive is not None for _, state in active):
            raise OwnershipError(f"cannot read '{place}' while an overlapping place is mutably borrowed")
        if write and active:
            raise OwnershipError(f"cannot write '{place}' while an overlapping place is borrowed")


class EntityStore(Generic[T]):
    """Generation-checked sparse entity store. Stale IDs always resolve to None."""
    def __init__(self) -> None:
        self._slots: list[_Slot[T]] = []
        self._free: list[int] = []
        self._length = 0

    def add(self, value: T) -> EntityId:
        if self._free:
            index = self._free.pop()
            slot = self._slots[index]
            slot.value = value
            slot.alive = True
        else:
            index = len(self._slots)
            slot = _Slot(generation=1, value=value, alive=True)
            self._slots.append(slot)
        self._length += 1
        return EntityId(index, slot.generation)

    def _slot(self, entity_id: EntityId) -> _Slot[T] | None:
        if not isinstance(entity_id, EntityId) or entity_id.index < 0 or entity_id.index >= len(self._slots):
            return None
        slot = self._slots[entity_id.index]
        if not slot.alive or slot.generation != entity_id.generation:
            return None
        return slot

    def get(self, entity_id: EntityId) -> T | None:
        slot = self._slot(entity_id)
        return slot.value if slot else None

    def get_mut(self, entity_id: EntityId) -> T | None:
        return self.get(entity_id)

    def remove(self, entity_id: EntityId) -> T | None:
        slot = self._slot(entity_id)
        if slot is None:
            return None
        value = slot.value
        slot.value = None
        slot.alive = False
        slot.generation += 1
        self._free.append(entity_id.index)
        self._length -= 1
        return value

    def __len__(self) -> int:
        return self._length


class Own(Generic[T]):
    """Linear host-side owner. `take` invalidates the previous wrapper."""
    def __init__(self, value: T):
        self._value = value
        self._live = True

    @property
    def value(self) -> T:
        if not self._live:
            raise OwnershipError("use of moved Own value")
        return self._value

    def take(self) -> "Own[T]":
        value = self.value
        self._live = False
        return Own(value)


class View(Generic[T]):
    """Readonly borrow handle; mutation through this handle is not exposed."""
    def __init__(self, value: T, token: BorrowToken | None = None):
        self._value = value
        self._token = token

    @property
    def value(self) -> T:
        return self._value

    def release(self) -> None:
        if self._token: self._token.release()


class ViewMut(Generic[T]):
    """Exclusive mutable borrow handle."""
    def __init__(self, value: T, token: BorrowToken | None = None):
        self._value = value
        self._token = token

    @property
    def value(self) -> T:
        return self._value

    def release(self) -> None:
        if self._token: self._token.release()


class Share(Generic[T]):
    """Explicit reference-counted shared value for the Tavik runtime API subset."""
    def __init__(self, value: T, _state: list | None = None):
        self._state = _state if _state is not None else [value, 1]

    @property
    def value(self) -> T:
        if self._state[1] <= 0:
            raise OwnershipError("use of released Share value")
        return self._state[0]

    @property
    def ref_count(self) -> int:
        return int(self._state[1])

    def clone(self) -> "Share[T]":
        if self._state[1] <= 0:
            raise OwnershipError("cannot clone a released Share value")
        self._state[1] += 1
        return Shared(self._state[0], self._state)

    def release(self) -> None:
        if self._state[1] > 0:
            self._state[1] -= 1


# Backwards-compatible descriptive alias.
Shared = Share
