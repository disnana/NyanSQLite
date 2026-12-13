"""Convert projected SQLite values without constructing a dict for every raw row."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from ._types import identity_deserializer


def projection_sql(table: str, fields: Iterable[str]) -> str:
    """Project validated model columns with stable names under either column-name PRAGMA."""
    # SQLite can treat a missing "field" as a string literal. A qualified
    # reference must resolve, even if a model default would mask a missing column.
    return ", ".join(f'"{table}"."{field}" AS "{field}"' for field in fields)


def decode_small_row(
    fields: list[str],
    decoders: dict[str, Callable[[Any], Any] | None],
    columns: list[str],
    row: tuple,
) -> list[dict[str, Any]] | None:
    """Try one small row without entering user-defined conversion or warning handlers."""
    if type(fields) is not list or type(row) is not tuple or len(fields) != len(columns) or len(fields) > 16:
        return None
    if len(columns) != len(row):
        return None
    result = {}
    remaining = 256  # maximum total characters passed to decoders in the event loop
    for field, column, value in zip(fields, columns, row):
        if type(field) is not str or len(field) > 128 or field != column or field in result:
            return None
        decode = decoders.get(field)
        if decode is None:
            return None
        if value is not None and decode is not identity_deserializer:
            if type(value) is str:
                remaining -= len(value)
                if remaining < 0:
                    return None
            elif type(value) is not int:
                return None
            try:
                value = decode(value)
            except (TypeError, ValueError, RecursionError):
                return None
        result[field] = value
    return [result]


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

    if len(rows) == 1:
        raw = dict(zip(columns, rows[0]))
        return [{field: decoders[field](raw.get(field)) for field in fields}]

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
