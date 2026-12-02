"""Independent material snapshots with fast paths for ordinary ledger containers."""

from copy import deepcopy
from typing import Any


ATOMIC_SNAPSHOT_TYPES = frozenset((type(None), bool, int, float, complex, str, bytes))


def copy_material_snapshot(value: Any, memo: dict[int, Any] | None = None) -> Any:
    """Preserve deepcopy isolation, aliases and cycles without visiting each scalar.

    Only exact built-in types use the fast path. Extension objects and container
    subclasses retain their own deepcopy behavior and share the same memo.
    """
    kind = type(value)
    if kind in ATOMIC_SNAPSHOT_TYPES:
        return value
    if memo is None:
        memo = {}
    identity = id(value)
    if identity in memo:
        return memo[identity]
    if kind is dict:
        copied = {}
        memo[identity] = copied
        memo.setdefault(id(memo), []).append(value)
        for key, item in value.items():
            copied_key = key if type(key) in ATOMIC_SNAPSHOT_TYPES else copy_material_snapshot(key, memo)
            copied[copied_key] = item if type(item) in ATOMIC_SNAPSHOT_TYPES else copy_material_snapshot(item, memo)
        return copied
    if kind is list:
        copied = []
        memo[identity] = copied
        memo.setdefault(id(memo), []).append(value)
        copied.extend(item if type(item) in ATOMIC_SNAPSHOT_TYPES else copy_material_snapshot(item, memo)
                      for item in value)
        return copied
    return deepcopy(value, memo)
