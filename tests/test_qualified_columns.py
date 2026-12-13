"""A renamed column must never turn into a quoted string in generated SQL."""

import inspect
import sqlite3
import sys
from contextlib import AsyncExitStack
from typing import Optional

import pytest
from pydantic import BaseModel, ConfigDict

from nyansqlite import FieldNotFoundError, NyanSQLite, NyanSQLiteAIO, SchemaMismatchError, Searchable


class Group(BaseModel):
    id: int
    subject: Optional[str] = None
    order: int
    active: bool = False


class Article(BaseModel):
    model_config = ConfigDict(strict=True)
    id: int
    title: Searchable[str]
    subject: Optional[str] = None
    article_fts: str = "different from the hidden FTS5 column"


async def resolve(result):
    """Exercise the same contract against the synchronous and asynchronous APIs."""
    return await result if inspect.isawaitable(result) else result


@pytest.fixture(params=["apsw", "sqlite3"])
def sql_error(request, monkeypatch):
    if request.param == "apsw":
        return pytest.importorskip("apsw").SQLError
    monkeypatch.setitem(sys.modules, "apsw", None)
    return sqlite3.OperationalError


@pytest.fixture(params=[NyanSQLite, NyanSQLiteAIO])
async def db(request, tmp_path, sql_error):
    reader = request.param(str(tmp_path / "records.db"))
    try:
        yield reader
    finally:
        await resolve(reader.close())


@pytest.mark.parametrize("dqs", [True, False])
async def test_external_rename_rejects_stale_references(db, sql_error, dqs):
    conn = db._conn._conn
    if db.backend == "apsw":
        import apsw

        configured = conn.config(apsw.SQLITE_DBCONFIG_DQS_DML, int(dqs))
        assert configured == dqs
    elif hasattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML"):
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, dqs)
    elif not dqs:
        pytest.skip("This sqlite3 version exposes only its default DQS mode")
    else:
        # Python < 3.12 cannot switch modes. Detect the linked SQLite default.
        try:
            await resolve(db.execute_raw('SELECT "missing"'))
        except sql_error:
            dqs = False

    await resolve(db.register(Group))
    rows = [Group(id=1, order=2, subject="O'Brien", active=True), Group(id=2, order=1)]
    await resolve(db.insert_many(rows))
    fields = ["id", "subject", "active", "subject"]
    expected = [{"id": 1, "subject": "O'Brien", "active": True}]
    assert await resolve(db.query(Group, order_by="order", desc=True)) == rows
    assert await resolve(db.count(Group, "order > 0", subject=None)) == 1
    assert await resolve(db.select(Group, ["id"], subject__in=["O'Brien"], active=True)) == [{"id": 1}]
    with pytest.raises(FieldNotFoundError):
        await resolve(db.count(Group, subject__unknown__like="%"))

    # An existing WAL snapshot can still read the old schema. Reuse this
    # projection after leaving the transaction to exercise statement caching.
    async with AsyncExitStack() as stack:
        if isinstance(db, NyanSQLiteAIO):
            await stack.enter_async_context(db.atomic())
        else:
            stack.enter_context(db.atomic())
        first = await resolve(db.select(Group, fields, id=1))
        assert first == expected
        with NyanSQLite(db._conn.path) as writer:
            writer.execute_raw('ALTER TABLE "group" RENAME COLUMN subject TO renamed')
        assert await resolve(db.select(Group, fields, id=1)) == expected

    # The old registration is valid for columns that still exist. Raw SQL
    # retains the caller's own double-quoted string literal setting.
    assert await resolve(db.select(Group, ["id"], order_by="order")) == [{"id": 2}, {"id": 1}]
    raw = 'SELECT "subject" AS probe FROM "group" WHERE id=1'
    if dqs:
        assert await resolve(db.execute_raw(raw)) == [{"probe": "subject"}]
    else:
        with pytest.raises(sql_error):
            await resolve(db.execute_raw(raw))

    for method, args, kwargs in (
        (db.select, (fields,), {"id": 1}),
        (db.select, (["id"],), {"order_by": "subject"}),
        (db.select, (["id"],), {"subject": None}),
        (db.query, (), {}),
        (db.get, (), {"id": 999}),
        (db.count, ("order > 0",), {"subject": None}),
        (db.count, ("subject = 'subject'",), {}),
        (db.exists, (), {"subject__is_null": False}),
        (db.exists, (), {"subject__in": ["subject"]}),
        # An unqualified "subject" interpreted as a literal would match every row.
        (db.update, (), {"where": {"subject": "subject"}, "active": False}),
        (db.delete, (), {"subject__like": "%"}),
    ):
        with pytest.raises(sql_error, match=r"group\.subject"):
            await resolve(method(Group, *args, **kwargs))
    assert await resolve(db.execute_raw('SELECT renamed, active FROM "group" ORDER BY id')) == [
        {"renamed": "O'Brien", "active": 1}, {"renamed": None, "active": 0},
    ]
    with pytest.raises(SchemaMismatchError):
        await resolve(db.register(Group))


async def test_search_and_update_validation_require_all_registered_columns(db, sql_error):
    if not any(row["name"] == "fts5" for row in await resolve(db.execute_raw("PRAGMA module_list"))):
        pytest.skip("SQLite was built without FTS5")
    await resolve(db.register(Article))
    article = Article(id=1, title="SQLite queries", subject="search")
    await resolve(db.insert(article))
    await resolve(db.execute_raw("PRAGMA short_column_names = OFF"))
    await resolve(db.execute_raw("PRAGMA full_column_names = ON"))
    assert await resolve(db.search(Article, "queries")) == [article]
    assert await resolve(db.get(Article, id=1)) == article
    await resolve(db.execute_raw("ALTER TABLE article RENAME COLUMN subject TO renamed"))
    with pytest.raises(sql_error, match=r"article\.subject"):
        await resolve(db.search(Article, "queries"))
    with pytest.raises(sql_error, match=r"article\.subject"):
        await resolve(db.update(Article, where={"id": 1}, title="changed"))
    assert await resolve(db.select(Article, ["title"])) == [{"title": article.title}]


class AliasRecord(BaseModel):
    id: int
    rowid: int
    OiD: int
    _rowid_: Optional[int] = None
    title: str


def replace_without_alias(path, removed):
    # SQLite can reject ALTER COLUMN for these names. A migration can still
    # replace the table, exposing its implicit rowid under the old name.
    kept = [name for name in ("rowid", "OiD", "_rowid_") if name != removed]
    definitions = ", ".join(f'"{name}" INTEGER' for name in kept)
    columns = ", ".join(f'"{name}"' for name in kept)
    with NyanSQLite(path) as writer, writer.atomic():
        writer.execute_raw("ALTER TABLE alias_record RENAME TO previous")
        writer.execute_raw(f"CREATE TABLE alias_record (id INTEGER PRIMARY KEY, title TEXT, {definitions})")
        writer.execute_raw(f"INSERT INTO alias_record SELECT id, title, {columns} FROM previous")
        writer.execute_raw("DROP TABLE previous")


@pytest.mark.parametrize("alias", ["rowid", "OiD", "_rowid_"])
async def test_explicit_rowid_cannot_fall_back_to_hidden_key(db, alias):
    await resolve(db.register(AliasRecord))
    first = AliasRecord(id=1, rowid=2, OiD=2, title="one")
    second = AliasRecord(id=2, rowid=1, OiD=1, title="two")
    await resolve(db.insert_many([first, second]))
    # A leading underscore is private in Pydantic and omitted from model_dump.
    await resolve(db.execute_raw('UPDATE alias_record SET "_rowid_" = "rowid"'))
    condition = {alias: 1}
    assert await resolve(db.select(AliasRecord, ["id"], **condition)) == [{"id": 2}]
    replace_without_alias(db._conn.path, alias)
    assert await resolve(db.execute_raw(f'SELECT id FROM alias_record WHERE "alias_record"."{alias}" = 1')) == [{"id": 1}]

    third = AliasRecord(id=3, rowid=4, OiD=4, title="three")
    for method, args, kwargs in (
        (db.query, (AliasRecord,), {}),
        (db.select, (AliasRecord, [alias]), {}),
        (db.count, (AliasRecord,), condition),
        (db.exists, (AliasRecord,), condition),
        (db.insert, (third,), {}),
        (db.insert_many, ([third],), {}),
        (db.update, (AliasRecord,), {"where": condition, "title": "changed"}),
        (db.delete, (AliasRecord,), condition),
    ):
        with pytest.raises(SchemaMismatchError, match=alias):
            await resolve(method(*args, **kwargs))
    for stream in (db.stream_query(AliasRecord), db.stream_select(AliasRecord, [alias])):
        with pytest.raises(SchemaMismatchError, match=alias):
            if isinstance(db, NyanSQLiteAIO):
                async with stream as rows:
                    await rows.__anext__()
            else:
                with stream as rows:
                    next(rows)
    assert not db._conn.in_transaction()
    assert await resolve(db.execute_raw("SELECT title FROM alias_record ORDER BY id")) == [
        {"title": "one"}, {"title": "two"},
    ]


@pytest.mark.parametrize("write", [False, True])
async def test_alias_check_and_statement_share_one_wal_snapshot(db, monkeypatch, write):
    await resolve(db.register(AliasRecord))
    await resolve(db.insert(AliasRecord(id=1, rowid=42, OiD=99, title="one")))
    execute = db._conn.execute

    def replace_after_check(sql, params=()):
        results = execute(sql, params)
        if sql.startswith("PRAGMA table_info"):
            assert db._conn.in_transaction()
            replace_without_alias(db._conn.path, "rowid")
        return results

    with monkeypatch.context() as patch:
        patch.setattr(db._conn, "execute", replace_after_check)
        if write:
            # A stale WAL snapshot cannot be promoted to a writer.
            busy = pytest.importorskip("apsw").BusyError if db.backend == "apsw" else sqlite3.OperationalError
            with pytest.raises(busy, match="locked"):
                await resolve(db.delete(AliasRecord, rowid=1))
        else:
            assert await resolve(db.select(AliasRecord, ["rowid"])) == [{"rowid": 42}]
    with pytest.raises(SchemaMismatchError, match="rowid"):
        await resolve(db.select(AliasRecord, ["rowid"]))
    assert not db._conn.in_transaction()
    assert await resolve(db.execute_raw("SELECT id FROM alias_record")) == [{"id": 1}]


async def test_ordinary_columns_need_no_per_statement_schema_query(db, monkeypatch):
    await resolve(db.register(Group))
    execute = db._conn.execute

    def reject_schema_query(sql, params=()):
        assert "table_info" not in sql.lower()
        return execute(sql, params)

    monkeypatch.setattr(db._conn, "execute", reject_schema_query)
    row = Group(id=1, order=2)
    await resolve(db.insert(row))
    rows = await resolve(db.query(Group))
    assert rows == [row]
    selected = await resolve(db.select(Group, ["id"]))
    assert selected == [{"id": 1}]
    updated = await resolve(db.update(Group, where={"id": 1}, active=True))
    assert updated == 1
    deleted = await resolve(db.delete(Group, id=1))
    assert deleted == 1
