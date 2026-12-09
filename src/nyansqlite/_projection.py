"""Convert projected SQLite values without constructing a dict for every raw row."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ._types import identity_deserializer


def is_identity_projection(
    fields: list[str],
    decoders: dict[str, Callable[[Any], Any]],
    columns: list[str],
) -> bool:
    return (
        type(fields) is list
        and len(fields) == len(columns)
        and all(type(field) is str and decoders.get(field) is identity_deserializer for field in fields)
        and columns == fields
    )


def decode_projection(
    fields: list[str],
    decoders: dict[str, Callable[[Any], Any]],
    columns: list[str],
    rows: list[tuple],
) -> list[dict[str, Any]]:
    if not rows:
        return []

    if is_identity_projection(fields, decoders, columns):
        return [dict(zip(fields, row)) for row in rows]

    if type(fields) is list and columns == fields and len(set(columns)) == len(columns):
        plan = [(field, decoders[field]) for field in fields]
        return [{field: decode(value) for (field, decode), value in zip(plan, row)} for row in rows]

    # Match dict(zip(columns, row)).get(field) when SQLite names the result
    # differently (e.g. PRAGMA full_column_names). The last duplicate wins.
    positions = {column: i for i, column in enumerate(columns)}
    named_plan = [(field, decoders[field], positions.get(field)) for field in fields]
    return [
        {field: decode(None if index is None else row[index]) for field, decode, index in named_plan}
        for row in rows
    ]
