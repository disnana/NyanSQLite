"""Reuse common SQL shapes and the field order of equivalent predicates."""

from functools import lru_cache


@lru_cache(maxsize=1024)
def keyword_order(keys: tuple[str, ...]) -> tuple[int, ...]:
    """Return sorted positions, or an empty tuple when already ordered."""
    order = tuple(sorted(range(len(keys)), key=keys.__getitem__))
    if order == tuple(range(len(keys))):
        return ()
    return order


@lru_cache(maxsize=64)
def _small_parameters(count: int, compact: bool) -> str:
    return ("?," if compact else "?, ") * (count - 1) + "?"


def in_parameters(count: int, *, compact: bool = False) -> str:
    """Reuse common IN shapes without retaining SQL identifiers or parameter values."""
    if not count:
        return ""
    if count <= 1024:
        return _small_parameters(count, compact)
    # Large, rarely repeated widths should not evict the common shapes.
    return ("?," if compact else "?, ") * (count - 1) + "?"
