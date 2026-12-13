"""Keep explicit model columns from falling back to SQLite's hidden rowid."""

from __future__ import annotations

from collections.abc import Generator, Iterable
from contextlib import contextmanager
from typing import Any

from ._connection import NyanConnection
from ._schema import quote_identifier
from .exceptions import SchemaMismatchError

_ROWID_NAMES = {"rowid", "oid", "_rowid_"}


def rowid_fields(names: Iterable[str]) -> frozenset[str]:
    return frozenset(name for name in names if name.lower() in _ROWID_NAMES)


def check_rowid_fields(table: str, expected: frozenset[str], columns: list[dict[str, Any]]) -> None:
    if expected:
        missing = expected.difference(column["name"] for column in columns)
        if missing:
            raise SchemaMismatchError(f"Missing explicit rowid columns in {table}: {sorted(missing)}")


def model_sql(connection: NyanConnection, table: str, fields: Iterable[str]) -> NyanConnection | _RowidSQL:
    """Use the unmodified connection for models with no rowid aliases."""
    expected = rowid_fields(fields)
    return _RowidSQL(connection, quote_identifier(table), expected) if expected else connection


class _RowidSQL:
    def __init__(self, connection: NyanConnection, table: str, expected: frozenset[str]):
        self.connection = connection
        self.table = table
        self.expected = expected

    @contextmanager
    def transaction(self) -> Generator[None, None, None]:
        # Even "table"."rowid" resolves after an explicit column disappears.
        # Pin the schema check and the statement to the same SQLite snapshot.
        with self.connection.transaction():
            columns = self.connection.execute(f"PRAGMA table_info({self.table})")
            check_rowid_fields(self.table, self.expected, columns)
            yield

    def execute(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self.transaction():
            return self.connection.execute(sql, params)

    def execute_rows(self, sql: str, params: tuple = ()) -> tuple[list[str], list[tuple]]:
        with self.transaction():
            return self.connection.execute_rows(sql, params)

    def execute_write(self, sql: str, params: tuple) -> None:
        with self.transaction():
            self.connection.execute_write(sql, params)
