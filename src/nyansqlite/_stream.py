"""Shared, bounded iteration for model, projection and requested-key streams."""

from __future__ import annotations

import asyncio
import threading
from abc import abstractmethod
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable, Generator, Iterator, Mapping
from contextlib import asynccontextmanager, closing, contextmanager
from numbers import Integral
from typing import Any, Protocol, TypeVar

from ._connection import NyanConnection
from ._model_sql import check_rowid_fields, rowid_fields
from ._projection import decode_projection, projection_sql
from ._schema import quote_identifier
from ._types import resolve_type
from .exceptions import QueryValidationError, SchemaMismatchError

M = TypeVar("M")


class _StreamMeta(Protocol):
    table: str
    pk: str | None
    hints: dict[str, Any]
    select_columns: str
    decoders: dict[str, Callable[[Any], Any]]

    @abstractmethod
    def check_fields(self, fields: list[str], model_name: str) -> None:
        """Raise FieldNotFoundError if any selected field is absent from the model."""


def stream_filters(
    filters: tuple[str | Mapping[str, Any], ...], keywords: dict[str, Any],
) -> tuple[tuple[str, ...], dict[str, Any]]:
    """Separate equality/operator mappings from positional comparisons and paging controls."""
    comparisons: list[str] = []
    conditions = keywords.copy()
    for arg in filters:
        if isinstance(arg, str):
            comparisons.append(arg)
        elif isinstance(arg, Mapping):
            for key, value in arg.items():
                if not isinstance(key, str):
                    raise QueryValidationError("Stream filter keys must be strings")
                if key in conditions:
                    raise QueryValidationError(f"Duplicate stream filter: {key!r}")
                conditions[key] = value
        else:
            raise QueryValidationError("Stream filters must be comparisons or mappings")
    return tuple(comparisons), conditions


def _check_stream_schema(connection: NyanConnection, table: str, pk: str, hints: dict[str, Any]) -> None:
    # The table may have been replaced since register(). With a non-unique key,
    # a strict continuation would silently skip ties at a page boundary.
    fields = connection.execute(f"PRAGMA table_info({table})")
    check_rowid_fields(table, rowid_fields(hints), fields)
    keys = [(field["name"], field["type"].upper()) for field in fields if field["pk"]]
    if keys != [(pk, "INTEGER")]:
        raise SchemaMismatchError(f"Streaming requires {table}.{pk} to be the single INTEGER primary key")


def _freeze_binding(value: Any) -> Any:
    """Keep mutable SQLite BLOB parameters stable across repeated SELECTs."""
    if value is None or isinstance(value, (str, bytes, int, float)):
        return value
    try:
        return memoryview(value).tobytes()
    except TypeError:
        # Keep the driver's adapter and error handling for non-buffer values.
        return value


def checked_page_size(page_size: int) -> int:
    if isinstance(page_size, bool) or not isinstance(page_size, Integral) or not 1 <= int(page_size) <= 1024:
        raise QueryValidationError("page_size must be an integer in 1..1024")
    return int(page_size)


def page_reader(
    connection: NyanConnection,
    meta: _StreamMeta,
    predicate: tuple[str, list[Any]],
    page_size: int,
    decode: Callable[[list[str], list[tuple]], list[M]],
    *,
    desc: bool = False,
    limit: int | None = None,
    projection: str | None = None,
) -> Callable[[], list[M]]:
    """Prepare once. Each call returns a stack of decoded rows for immediate consumption."""
    size = checked_page_size(page_size)
    if not isinstance(desc, bool):
        raise QueryValidationError("desc must be a bool")
    if limit is not None and (isinstance(limit, bool) or not isinstance(limit, Integral) or int(limit) < 0):
        raise QueryValidationError("limit must be a non-negative integer or None")
    remaining = int(limit) if limit is not None else None
    pk = meta.pk
    if not isinstance(pk, str) or pk not in meta.hints or resolve_type(meta.hints[pk])[0] is not int:
        raise QueryValidationError("Streaming requires an integer primary key")

    where, values = predicate
    params = tuple(_freeze_binding(value) for value in values)
    table = quote_identifier(meta.table)
    key = f"{table}.{quote_identifier(pk)}"
    columns_sql = meta.select_columns if projection is None else projection
    select = f"SELECT {columns_sql} FROM {table} {where}"  # nosec B608
    direction, comparison = ("DESC", "<") if desc else ("ASC", ">")
    order = f" ORDER BY {key} {direction} LIMIT ?"
    first_sql = select + order
    conjunction = "AND" if where else "WHERE"
    next_sql = f"{select} {conjunction} {key} {comparison} ?{order}"
    after = None

    def read() -> list[M]:
        nonlocal after, remaining
        if remaining == 0:
            return []
        width = size if remaining is None else min(size, remaining)
        if after is None:
            # Run inside the owning worker. Reserve the continuation binding
            # before emitting any rows so a later page cannot exceed the limit.
            required = len(params) + 1 + int(remaining is None or remaining > size)
            budget = connection.variable_limit()
            if required > budget:
                raise QueryValidationError(f"Stream needs {required} SQL variables, connection limit is {budget}")
            _check_stream_schema(connection, table, pk, meta.hints)
            columns, rows = connection.execute_rows(first_sql, (*params, width))
        else:
            columns, rows = connection.execute_rows(next_sql, (*params, after, width))
        if len(rows) < width:
            # An inline INTEGER PRIMARY KEY DESC can contain NULLs. They sort
            # last in descending order but never satisfy "key < ?". Probe only
            # when a continuation runs out, preserving filters and total limit.
            if desc and after is not None:
                null_sql = f"SELECT 1 FROM {table} {where} {conjunction} {key} IS NULL LIMIT 1"  # nosec B608
                if connection.execute(null_sql, params):
                    raise SchemaMismatchError(f"Streaming expected integer values for {key}")
            remaining = 0
        elif remaining is not None:
            remaining -= len(rows)
        if not rows:
            return []
        # Validators can transform keys and callers can mutate returned models.
        # Only the stored key is a safe boundary for the following SELECT.
        key_index = columns.index(pk)
        # INTEGER affinity alone (e.g. WITHOUT ROWID) still allows non-integers.
        if any(type(row[key_index]) is not int for row in rows):
            raise SchemaMismatchError(f"Streaming expected integer values for {key}")
        after = rows[-1][key_index]
        page = decode(columns, rows)
        page.reverse()  # pop() releases each model as soon as it is yielded.
        return page

    return read


def projected_reader(
    connection: NyanConnection,
    meta: _StreamMeta,
    model_name: str,
    fields: list[str],
    predicate: tuple[str, list[Any]],
    *,
    page_size: int,
    desc: bool,
    limit: int | None,
) -> Callable[[], list[dict[str, Any]]]:
    """Keep the continuation key in SQL, returning only the requested fields."""
    if not isinstance(fields, list) or not fields or not all(type(name) is str for name in fields):
        raise QueryValidationError("fields must be a non-empty list of field names")
    selected = list(fields)
    if len(set(selected)) != len(selected):
        raise QueryValidationError("fields must not contain duplicates")
    meta.check_fields(selected, model_name)
    pk = meta.pk
    projected = [*selected, pk] if pk is not None and pk not in selected else selected
    return page_reader(
        connection, meta, predicate, page_size,
        lambda cols, rows: decode_projection(selected, meta.decoders, cols, rows),
        desc=desc, limit=limit, projection=projection_sql(meta.table, projected),
    )


@contextmanager
def stream_rows(read: Callable[[], list[M]]) -> Generator[Iterator[M], None, None]:
    """Keep the iterator within the scope of the caller's transaction lock."""
    owner = threading.get_ident()

    def iterate() -> Generator[M, None, None]:
        page: list[M] = []
        while True:
            if threading.get_ident() != owner:
                raise RuntimeError("Consume the stream in the thread that opened it")
            if not page:
                page = read()
                if not page:
                    return
            yield page.pop()

    with closing(iterate()) as rows:
        yield rows


@asynccontextmanager
async def stream_rows_aio(
    read: Callable[[], Awaitable[list[M]]],
) -> AsyncGenerator[AsyncIterator[M], None]:
    """Request a page from the owning task only, releasing it one item at a time."""
    owner = asyncio.current_task()

    async def iterate() -> AsyncGenerator[M, None]:
        page: list[M] = []
        while True:
            if asyncio.current_task() is not owner:
                raise RuntimeError("Consume the stream in the task that opened it")
            if not page:
                page = await read()
                if not page:
                    return
            yield page.pop()

    rows = iterate()
    try:
        yield rows
    finally:
        await rows.aclose()
