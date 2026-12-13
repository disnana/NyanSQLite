from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel

try:
    from typing import get_type_hints
except ImportError:  # pragma: no cover
    from typing_extensions import get_type_hints

from ._markers import CompositeIndex
from ._types import is_indexed, is_searchable, python_type_to_sqlite, resolve_type
from .exceptions import SchemaMismatchError

# ── helpers ────────────────────────────────────────────────────────────── #

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def quote_identifier(identifier: str) -> str:
    """Validate and quote an internally generated SQLite identifier."""
    if not _IDENTIFIER_PATTERN.fullmatch(identifier):
        raise ValueError(f"Invalid SQLite identifier: {identifier!r}")
    return f'"{identifier}"'


def model_to_table_name(model: type[BaseModel]) -> str:
    """``CamelCase`` → ``snake_case``."""
    table = re.sub(r"(?<!^)(?=[A-Z])", "_", model.__name__).lower()
    quote_identifier(table)
    return table


def get_primary_key(model: type[BaseModel]) -> Optional[str]:
    """Return the primary-key field name, or ``None`` (rowid implicit)."""
    # Explicit override
    pk = getattr(model, "__nyan_primary_key__", None)
    if pk:
        return pk
    hints = get_type_hints(model, include_extras=True)
    return "id" if "id" in hints else None


def model_hints(model: type[BaseModel]) -> dict[str, Any]:
    return get_type_hints(model, include_extras=True)


# ── DDL ────────────────────────────────────────────────────────────────── #

def model_to_ddl(model: type[BaseModel], table: Optional[str] = None) -> str:
    """Generate ``CREATE TABLE IF NOT EXISTS …`` DDL.

    ``table`` overrides the table name; ``migrate()`` uses it to build a replacement table.
    """
    table = table or model_to_table_name(model)
    quote_identifier(table)
    pk    = get_primary_key(model)
    hints = model_hints(model)
    for field_name in hints:
        quote_identifier(field_name)

    columns: list[str] = []
    for field_name, annotation in hints.items():
        base_type, is_optional = resolve_type(annotation)
        sql_type = python_type_to_sqlite(annotation)

        col = f'"{field_name}" {sql_type}'
        if field_name == pk:
            col += " PRIMARY KEY"
        elif not is_optional:
            col += " NOT NULL"
        columns.append(col)

    col_defs = ",\n  ".join(columns)
    return f'CREATE TABLE IF NOT EXISTS "{table}" (\n  {col_defs}\n)'


def diff_table(
    model: type[BaseModel], columns: list[dict[str, Any]]
) -> tuple[list[str], list[str], list[str]]:
    """Compare an existing table with the model: ``(missing, extra, incompatible)``."""
    hints = model_hints(model)
    pk = get_primary_key(model)
    actual = {column["name"]: column for column in columns}
    missing = sorted(set(hints) - set(actual))
    extra = sorted(set(actual) - set(hints))
    incompatible = []
    for name, annotation in hints.items():
        column = actual.get(name)
        if column is None:
            continue
        _, optional = resolve_type(annotation)
        expected_type = python_type_to_sqlite(annotation)
        expected_pk = name == pk
        expected_not_null = not optional and not expected_pk
        if (
            column["type"].upper() != expected_type
            or bool(column["pk"]) != expected_pk
            or bool(column["notnull"]) != expected_not_null
        ):
            incompatible.append(name)
    return missing, extra, incompatible


def check_table_schema(model: type[BaseModel], columns: list[dict[str, Any]]) -> None:
    """Fail early when an existing table cannot represent the model."""
    missing, extra, incompatible = diff_table(model, columns)
    if missing or extra or incompatible:
        raise SchemaMismatchError(
            f"Existing table '{model_to_table_name(model)}' differs from model {model.__name__}: "
            f"missing columns={missing}, extra columns={extra}, "
            f"incompatible columns={incompatible}. Migrate the table before register()."
            " Use db.plan_migration(Model) to preview the steps and db.migrate(Model) to apply them,"
            " or pass on_mismatch='migrate' to register()."
        )


def fts_mismatch(
    model: type[BaseModel], existing_sql: str | None, columns: list[dict[str, Any]]
) -> bool:
    """Whether an existing FTS table disagrees with the model's ``Searchable`` fields."""
    expected = [name for name, ann in model_hints(model).items() if is_searchable(ann)]
    if existing_sql is None:
        return False  # register() will create FTS5 when the model needs it.
    actual = [column["name"] for column in columns]
    return not expected or "using fts5" not in existing_sql.lower() or actual != expected


def check_fts_schema(
    model: type[BaseModel], existing_sql: str | None, columns: list[dict[str, Any]]
) -> None:
    """Reject an FTS definition left behind by a changed Searchable annotation."""
    if fts_mismatch(model, existing_sql, columns):
        expected = [name for name, ann in model_hints(model).items() if is_searchable(ann)]
        actual = [column["name"] for column in columns]
        raise SchemaMismatchError(
            f"Existing FTS table '{model_to_table_name(model)}_fts' differs from "
            f"model {model.__name__}: searchable columns={actual}, expected={expected}. "
            "Migrate the FTS table and triggers before register()."
            " Use db.plan_migration(Model) to preview the steps and db.migrate(Model) to apply them,"
            " or pass on_mismatch='migrate' to register()."
        )


# ── indexes ─────────────────────────────────────────────────────────────── #

def _indexes(model: type[BaseModel]) -> dict[str, tuple[tuple[str, ...], bool]]:
    table = model_to_table_name(model)
    pk = get_primary_key(model)
    hints = model_hints(model)
    specs: dict[str, tuple[tuple[str, ...], bool]] = {}

    def add(fields: tuple[str, ...], unique: bool) -> None:
        for name in fields:
            quote_identifier(name)
        index = f'idx_{table}_{"_".join(fields)}'
        if specs.setdefault(index, (fields, unique)) != (fields, unique):
            raise SchemaMismatchError(f"Conflicting declarations for index {index}")

    for name, hint in hints.items():
        indexed, unique = is_indexed(hint)
        if indexed and name != pk:
            add((name,), unique)
    for ci in getattr(model, "__nyan_indexes__", []):
        if not isinstance(ci, CompositeIndex):
            continue
        missing = [name for name in ci.fields if name not in hints]
        if missing:
            raise ValueError(
                f"Composite index contains unknown fields {missing}; "
                f"available fields: {list(hints)}"
            )
        add(ci.fields, ci.unique)
    return specs


def model_to_indexes(model: type[BaseModel], *, only: set[str] | None = None) -> list[str]:
    """Generate indexes from the same definitions used for validation."""
    table = model_to_table_name(model)
    statements = []
    for name, (fields, unique) in _indexes(model).items():
        if only is not None and name.lower() not in only:
            continue
        cols = ", ".join(quote_identifier(field) for field in fields)
        modifier = "UNIQUE " if unique else ""
        statements.append(f'CREATE {modifier}INDEX IF NOT EXISTS "{name}" ON "{table}"({cols})')
    return statements


def check_indexes(conn: Any, model: type[BaseModel]) -> set[str]:
    """Return names of existing indexes whose full definitions match the model."""
    expected = _indexes(model)
    if not expected:
        return set()
    table = model_to_table_name(model)
    indexes = {row["name"].lower(): row for row in conn.execute(f'PRAGMA main.index_list("{table}")')}
    for name, (fields, unique) in expected.items():
        actual = indexes.get(name.lower())
        if actual is None:
            occupied = conn.execute(
                "SELECT 1 FROM main.sqlite_master WHERE type IN ('index','table','view') AND name=? COLLATE NOCASE",
                (name,),
            )
            if not occupied:
                continue
        else:
            keys = [col for col in conn.execute(f'PRAGMA main.index_xinfo("{name}")') if col["key"]]
            if (
                tuple(col["name"] for col in keys) == fields
                and all(not col["desc"] and (col["coll"] or "").upper() == "BINARY" for col in keys)
                and bool(actual["unique"]) == unique
                and not actual["partial"]
            ):
                continue
        raise SchemaMismatchError(
            f"Index {name} differs from expected {table}{fields}, unique={unique}. "
            "Review the existing definition and duplicates before replacing the index."
        )
    return {name.lower() for name in expected if name.lower() in indexes}


# ── FTS5 virtual table + sync triggers ────────────────────────────────── #

def model_to_fts5(model: type[BaseModel]) -> tuple[Optional[str], list[str]]:
    """Return ``(CREATE VIRTUAL TABLE stmt | None, [trigger stmts])``."""
    table  = model_to_table_name(model)
    hints  = model_hints(model)

    s_fields = [f for f, ann in hints.items() if is_searchable(ann)]
    if not s_fields:
        return None, []

    return _fts_ddl(table, s_fields)


def _fts_ddl(table: str, s_fields: list[str]) -> tuple[str, list[str]]:
    fts = f"{table}_fts"
    cols = ", ".join(quote_identifier(f) for f in s_fields)

    create_fts = (  # nosec B608 -- all identifiers are validated model metadata
        f'CREATE VIRTUAL TABLE IF NOT EXISTS "{fts}" USING fts5(\n'
        f"  {cols},\n"
        f'  content="{table}",\n'
        f'  content_rowid="rowid"\n'
        f")"
    )

    new_vals = ", ".join(f'new."{f}"' for f in s_fields)
    old_vals = ", ".join(f'old."{f}"' for f in s_fields)

    triggers = [
        # INSERT
        (
            f'CREATE TRIGGER IF NOT EXISTS "{table}_fts_ai"\n'  # nosec B608
            f'  AFTER INSERT ON "{table}" BEGIN\n'
            f'    INSERT INTO "{fts}"(rowid, {cols})\n'
            f"    VALUES(new.rowid, {new_vals});\n"
            f"END"
        ),
        # DELETE
        (
            f'CREATE TRIGGER IF NOT EXISTS "{table}_fts_ad"\n'  # nosec B608
            f'  AFTER DELETE ON "{table}" BEGIN\n'
            f'    INSERT INTO "{fts}"("{fts}", rowid, {cols})\n'
            f"    VALUES('delete', old.rowid, {old_vals});\n"
            f"END"
        ),
        # UPDATE
        (
            f'CREATE TRIGGER IF NOT EXISTS "{table}_fts_au"\n'  # nosec B608
            f'  AFTER UPDATE ON "{table}" BEGIN\n'
            f'    INSERT INTO "{fts}"("{fts}", rowid, {cols})\n'
            f"    VALUES('delete', old.rowid, {old_vals});\n"
            f'    INSERT INTO "{fts}"(rowid, {cols})\n'
            f"    VALUES(new.rowid, {new_vals});\n"
            f"END"
        ),
    ]

    return create_fts, triggers


def inspect_fts(conn: Any, table: str) -> tuple[str | None, list[dict[str, Any]]]:
    """Only accept the previously generated external-content FTS table and trigger set."""
    fts = f"{table}_fts"
    names = (fts, *(f"{fts}_{suffix}" for suffix in ("ai", "ad", "au")))
    # Unqualified DDL would resolve a TEMP object before the persistent table.
    if conn.execute(
        "SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE IN (?,?,?,?,?)",
        (table, *names),
    ):
        raise SchemaMismatchError(f"A temporary object shadows {table} or its FTS objects")
    # A model named after somebody else's FTS table must not rebuild it as
    # an ordinary table. SQLite versions before 3.37 lack PRAGMA table_list.
    info = conn.execute(f'PRAGMA main.table_list("{table}")')
    if info:
        ordinary = info[0]["type"] == "table"
    else:
        ordinary = not conn.execute(
            "SELECT 1 FROM main.sqlite_master WHERE name=? COLLATE NOCASE "
            "AND (type='view' OR sql LIKE 'CREATE VIRTUAL TABLE %')", (table,),
        )
    if not ordinary:
        raise SchemaMismatchError(f"{table} is not an ordinary table")
    rows = conn.execute(
        "SELECT name AS name, sql AS sql, tbl_name AS owner, type AS kind FROM main.sqlite_master "
        "WHERE name COLLATE NOCASE IN (?,?,?,?)", names,
    )
    if not rows:
        return None, []

    def normalized(sql: str) -> str:
        return " ".join(sql.replace(" IF NOT EXISTS ", " ", 1).split())

    error = SchemaMismatchError(f"Cannot confirm ownership of {fts} and its triggers for {table}")
    objects = {row["name"]: row for row in rows}
    if len(rows) != len(names) or set(objects) != set(names) or objects[fts]["kind"] != "table":
        raise error
    columns = conn.execute(f'PRAGMA main.table_info("{fts}")')
    fields = [col["name"] for col in columns]
    if not fields or not all(_IDENTIFIER_PATTERN.fullmatch(name) for name in fields):
        raise error
    ddl, triggers = _fts_ddl(table, fields)
    for name, statement in zip(names, (ddl, *triggers)):
        obj = objects[name]
        if normalized(obj["sql"] or "") != normalized(statement):
            raise error
        if name != fts and (obj["kind"] != "trigger" or obj["owner"] != table):
            raise error
    return objects[fts]["sql"], columns
