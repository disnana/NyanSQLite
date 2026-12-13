"""Build validated reads once, then decode outside the connection lock."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from itertools import islice
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, TypeAdapter

from ._accelerator import NativeAPI
from ._connection import NyanConnection
from ._model_sql import _RowidSQL, check_rowid_fields, rowid_fields
from ._projection import decode_projection, projection_sql
from ._schema import quote_identifier
from ._stream import _freeze_binding, checked_page_size
from ._types import python_type_to_sqlite, resolve_type
from ._where_order import in_parameters
from .exceptions import FieldNotFoundError, QueryValidationError, SchemaMismatchError

M = TypeVar("M", bound=BaseModel)
Rows = tuple[list[str], list[tuple]]
Fetch = Callable[[], Rows]
Predicate = tuple[str, list[Any]]
Decoder = Callable[[list[str], list[tuple]], list[M]]


class _Meta(Protocol):
    table: str
    pk: str | None
    hints: dict[str, Any]
    select_columns: str
    decoders: dict[str, Callable[[Any], Any]]
    sql: NyanConnection | _RowidSQL


def filters(where: Mapping[str, Any] | None) -> dict[str, Any]:
    """Keep option names out of the existing keyword predicate builder."""
    if where is None:
        return {}
    if not isinstance(where, Mapping):
        raise QueryValidationError("where must be a mapping of keyword filters")
    values = dict(where)
    for name, value in values.items():
        if type(name) is not str:
            raise QueryValidationError("where keys must be strings")
        _, separator, op = name.rpartition("__")
        if separator and op not in ("ne", "gt", "gte", "lt", "lte", "like", "in", "is_null"):
            raise QueryValidationError(f"Unknown filter operator: __{op}")
        if op == "is_null" and separator and not isinstance(value, bool):
            raise QueryValidationError("__is_null requires a boolean")
    return values


def _column(meta: _Meta, name: str) -> str:
    if type(name) is not str or not name:
        raise QueryValidationError("Expected a non-empty column name")
    if name not in meta.hints:
        raise FieldNotFoundError(f"Unknown column {meta.table}.{name}")
    return f"{quote_identifier(meta.table)}.{quote_identifier(name)}"


def _names(names: list[str] | tuple[str, ...], option: str) -> list[str]:
    if not isinstance(names, (tuple, list)) or not names or any(type(n) is not str or not n for n in names):
        raise QueryValidationError(f"{option} requires a non-empty sequence of names")
    if len(set(names)) != len(names):
        raise QueryValidationError(f"Duplicate names in {option}")
    return list(names)


def _fields(meta: _Meta, fields: list[str]) -> list[str]:
    if not isinstance(fields, list):
        raise QueryValidationError("fields must be a list")
    result = _names(fields, "fields")
    for name in result:
        _column(meta, name)
    return result


def _params(values: list[Any]) -> tuple:
    if any(isinstance(value, int) and not -(1 << 63) <= value < (1 << 63) for value in values):
        raise QueryValidationError("SQLite integers must fit in signed 64 bits")
    return tuple(_freeze_binding(value) for value in values)


def _budget(connection: NyanConnection, params: tuple) -> None:
    if params and len(params) > connection.variable_limit():
        raise QueryValidationError("Query exceeds SQLite's variable limit")


@lru_cache(maxsize=64)
def _list_adapter(model: type[BaseModel], validator_id: int) -> TypeAdapter:
    # model_rebuild() can replace a validator on a class already in this cache.
    return TypeAdapter(list[model])  # type: ignore[valid-type]


def select_as(
    connection: NyanConnection,
    meta: _Meta,
    result_model: type[M],
    fields: list[str] | None,
    predicate: Predicate,
    order_by: str | None,
    desc: bool,
    pagination: Predicate,
) -> tuple[Fetch, Decoder[M]]:
    if not isinstance(result_model, type) or not issubclass(result_model, BaseModel) or result_model is BaseModel:
        raise QueryValidationError("result_model must be a Pydantic model class")
    if fields is None:
        selected = []
        config = result_model.model_config
        by_name = config.get("validate_by_name", config.get("populate_by_name", False))
        by_alias = config.get("validate_by_alias", True)
        for name, field in result_model.model_fields.items():
            alias = field.validation_alias if by_alias else None
            if alias is not None and not isinstance(alias, str):
                raise QueryValidationError("Specify fields explicitly for AliasPath or AliasChoices")
            source = name if alias is None else alias
            if source not in meta.hints:
                if by_name and name in meta.hints:
                    source = name
                elif not field.is_required():
                    continue
            _column(meta, source)
            if source not in selected:
                selected.append(source)
    else:
        selected = _fields(meta, fields)

    if not isinstance(desc, bool):
        raise QueryValidationError("desc must be a bool")
    order = "" if order_by is None else f" ORDER BY {_column(meta, order_by)} {'DESC' if desc else 'ASC'}"
    where, values = predicate
    page, bounds = pagination
    params = _params(values + bounds)
    # Even a defaults-only result model needs one validation per matching row.
    projection = projection_sql(meta.table, selected) if selected else "1"
    sql = f"SELECT {projection} FROM {quote_identifier(meta.table)} {where}{order}{page}"  # nosec B608

    def read() -> Rows:
        _budget(connection, params)
        return meta.sql.execute_rows(sql, params)

    def decode(columns: list[str], rows: list[tuple]) -> list[M]:
        data = decode_projection(selected, meta.decoders, columns, rows)
        return _list_adapter(result_model, id(result_model.__pydantic_validator__)).validate_python(data)

    return read, decode


def aggregate(
    connection: NyanConnection,
    meta: _Meta,
    field: str,
    functions: tuple[str, ...] | list[str],
    predicate: Predicate,
) -> Callable[[], dict[str, int | float | None]]:
    column = _column(meta, field)
    base, _ = resolve_type(meta.hints[field])
    if base not in (int, float):
        raise QueryValidationError("aggregate requires an int or float column")
    names = _names(functions, "functions")
    if any(name not in ("count", "sum", "min", "max") for name in names):
        raise QueryValidationError("Expected count, sum, min or max")
    where, values = predicate
    params = _params(values)
    terms = [f"{name}({column})" for name in names]
    # SQLite affinity permits text or BLOBs even on numeric columns. Detect
    # mixed storage in this scan rather than silently treating text as zero.
    allowed = "('integer')" if base is int else "('integer', 'real')"
    terms.append(f"count(CASE WHEN {column} IS NOT NULL AND typeof({column}) NOT IN {allowed} THEN 1 END)")
    sql = f"SELECT {', '.join(terms)} FROM {quote_identifier(meta.table)} {where}"  # nosec B608

    def read() -> dict[str, int | float | None]:
        _budget(connection, params)
        _, rows = meta.sql.execute_rows(sql, params)
        if rows[0][-1]:
            raise SchemaMismatchError(f"Unexpected storage type in {column}")
        return dict(zip(names, rows[0][:-1]))

    return read


def _check_key(value: Any, base: type) -> None:
    if type(value) is not base or (isinstance(value, int) and not -(1 << 63) <= value < (1 << 63)):
        raise QueryValidationError(f"Expected {base.__name__} key (integers must fit in signed 64 bits)")


def _check_schema(connection: NyanConnection, meta: _Meta, table: str, pk: str, order: list[str]) -> None:
    # Recheck uniqueness and explicit rowid columns on the same snapshot as
    # the read. A replaced table can otherwise silently lose rows at ties.
    info = connection.execute(f"PRAGMA table_info({table})")
    check_rowid_fields(table, rowid_fields(meta.hints), info)
    if [col["name"] for col in info if col["pk"]] != [pk]:
        raise SchemaMismatchError(f"Expected {table}.{pk} as the single primary key")
    columns = {col["name"]: col for col in info}
    for name in order:
        column = columns.get(name)
        if not column or column["type"].upper() != python_type_to_sqlite(meta.hints[name]):
            raise SchemaMismatchError(f"Unexpected key column {table}.{name}")
        if name != pk and not column["notnull"]:
            raise SchemaMismatchError(f"Expected a non-null column {table}.{name}")


def _many_options(meta: _Meta, require_all: bool, chunk_size: int) -> tuple[str, type]:
    pk = meta.pk
    if not pk or pk not in meta.hints:
        raise QueryValidationError("A primary key is required for key lookups")
    base, _ = resolve_type(meta.hints[pk])
    if base not in (int, str, bytes):
        raise QueryValidationError("Expected an int, str or bytes primary key")
    if not isinstance(require_all, bool):
        raise QueryValidationError("require_all must be a boolean")
    if type(chunk_size) is not int or chunk_size < 1:
        raise QueryValidationError("chunk_size must be a positive integer")
    return pk, base


def key_pages(
    meta: _Meta, keys: Iterable[Any], page_size: int, chunk_size: int, require_all: bool,
) -> Callable[[], tuple[Any, ...]]:
    """Validate even an empty stream. Only the consuming thread/task advances the source."""
    _many_options(meta, require_all, chunk_size)
    size = checked_page_size(page_size)
    if isinstance(keys, (str, bytes, bytearray, memoryview)):
        raise QueryValidationError("Wrap an individual text or binary key in a list")
    try:
        source = iter(keys)
    except TypeError as error:
        raise QueryValidationError("keys must be a synchronous iterable") from error
    return lambda: tuple(islice(source, size))


def get_many(
    connection: NyanConnection,
    meta: _Meta,
    keys: list[Any] | tuple[Any, ...],
    require_all: bool,
    chunk_size: int,
    decode: Decoder[M],
    *,
    native: NativeAPI | None = None,
) -> tuple[Fetch, Callable[[list[str], list[tuple]], list[M | None]]]:
    pk, base = _many_options(meta, require_all, chunk_size)
    if not isinstance(keys, (list, tuple)):
        raise QueryValidationError("Expected a list or tuple of keys")
    requested = tuple(keys)
    if native is None:
        for key in requested:
            _check_key(key, base)
        unique = list(dict.fromkeys(requested))
    else:
        prepared = native.prepare_keys(requested, base)
        if prepared is None:
            raise QueryValidationError(f"Expected {base.__name__} key (integers must fit in signed 64 bits)")
        unique = prepared
    table = quote_identifier(meta.table)
    column = _column(meta, pk)
    # A custom TEXT collation must not map one spelling to a different key.
    if base is str:
        column += " COLLATE BINARY"
    prefix = f"SELECT {meta.select_columns} FROM {table} WHERE {column} IN "  # nosec B608

    def read() -> Rows:
        if not unique:
            return [], []
        width = min(chunk_size, connection.variable_limit())
        if width < 1:
            raise QueryValidationError("SQLite variable limit must be positive for get_many")
        columns: list[str] = []
        rows: list[tuple] = []
        with connection.transaction():
            _check_schema(connection, meta, table, pk, [pk])
            # Reuse the same statement for all full chunks, and build at most
            # one more for a shorter last chunk. Never allocate to a caller's
            # requested width before checking SQLite's limit and the row count.
            size = min(len(unique), width)
            full = prefix + "(" + in_parameters(size, compact=True) + ")"
            for start in range(0, len(unique), width):
                chunk = tuple(unique[start:start + width])
                sql = full if len(chunk) == size else prefix + "(" + in_parameters(len(chunk), compact=True) + ")"
                names, batch = connection.execute_rows(sql, chunk)
                if batch:
                    columns = names
                    rows.extend(batch)
        return columns, rows

    def finish(columns: list[str], rows: list[tuple]) -> list[M | None]:
        # Capture database keys before a Pydantic validator can change them.
        index = columns.index(pk) if rows else 0
        stored = [row[index] for row in rows]
        if any(type(value) is not base for value in stored):
            raise SchemaMismatchError(f"Unexpected key storage type in {column}")
        if require_all and len(stored) != len(unique):
            present = set(stored)
            for key in unique:
                if key not in present:
                    raise KeyError(key)
        found = dict(zip(stored, decode(columns, rows)))
        if native is not None:
            return native.restore_order(requested, found)
        return [found.get(key) for key in requested]

    return read, finish


def page_after(
    connection: NyanConnection,
    meta: _Meta,
    order_by: tuple[str, ...] | list[str],
    after: tuple[Any, ...] | None,
    desc: bool,
    limit: int,
    predicate: Predicate,
    fields: list[str] | None,
    decode: Decoder[M],
) -> tuple[Fetch, Callable[[list[str], list[tuple]], tuple[list[M] | list[dict[str, Any]], tuple | None]]]:
    order = _names(order_by, "order_by")
    terms = [_column(meta, name) for name in order]
    types = [resolve_type(meta.hints[name]) for name in order]
    if any(optional or base not in (int, str) for base, optional in types):
        raise QueryValidationError("Order columns must be non-null int or str")
    pk = order[-1]
    if pk != meta.pk or types[-1][0] is not int:
        raise QueryValidationError("order_by must end in the integer primary key")
    if not isinstance(desc, bool) or type(limit) is not int or not 1 <= limit <= 1024:
        raise QueryValidationError("Expected a boolean desc and an integer limit in 1..1024")
    selected = None if fields is None else _fields(meta, fields)
    projection = meta.select_columns
    if selected is not None:
        projection = projection_sql(meta.table, selected + [name for name in order if name not in selected])

    table = quote_identifier(meta.table)
    where, values = predicate
    bindings = _params(values)
    conjunction = "AND" if where else "WHERE"
    direction, op = ("DESC", "<") if desc else ("ASC", ">")
    sql = f"SELECT {projection} FROM {table} {where}"  # nosec B608
    if after is not None:
        if type(after) is not tuple or len(after) != len(order):
            raise QueryValidationError("after must be a tuple matching order_by")
        for value, (base, _) in zip(after, types):
            _check_key(value, base)
        sql += f" {conjunction} ({', '.join(terms)}) {op} ({', '.join('?' * len(order))})"
    sql += " ORDER BY " + ", ".join(f"{term} {direction}" for term in terms) + " LIMIT ?"
    params = (*bindings, *(after or ()), limit + 1)

    def read() -> Rows:
        _budget(connection, params)
        with connection.transaction():
            _check_schema(connection, meta, table, pk, order)
            if after is not None:
                # INTEGER PRIMARY KEY DESC can contain NULLs, which SQLite
                # would skip for comparisons against a continuation key.
                probe = f"SELECT 1 FROM {table} {where} {conjunction} {terms[-1]} IS NULL LIMIT 1"  # nosec B608
                if connection.execute(probe, bindings):
                    raise SchemaMismatchError(f"Unexpected NULL key in {table}.{pk}")
            return connection.execute_rows(sql, params)

    def finish(columns: list[str], rows: list[tuple]) -> tuple[list[M] | list[dict[str, Any]], tuple | None]:
        if not rows:
            return [], None
        indexes = [columns.index(name) for name in order]
        for row in rows:
            if any(type(row[i]) is not base for i, (base, _) in zip(indexes, types)):
                raise SchemaMismatchError(f"Unexpected key storage type in {table}")
        cursor = None
        if len(rows) > limit:
            rows.pop()
            cursor = tuple(rows[-1][i] for i in indexes)
        if selected is not None:
            return decode_projection(selected, meta.decoders, columns, rows), cursor
        return decode(columns, rows), cursor

    return read, finish
