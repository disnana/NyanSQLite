import asyncio
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Optional

import pytest
from pydantic import BaseModel, Field, ValidationError, field_validator

from nyansqlite import (
    FieldNotFoundError,
    ModelNotRegisteredError,
    NyanSQLite,
    NyanSQLiteAIO,
    QueryValidationError,
    SchemaMismatchError,
)


class Entry(BaseModel):
    title: str = Field(min_length=1)
    id: int
    data: list[int]


class CustomKey(BaseModel):
    __nyan_primary_key__ = "seq"
    seq: Annotated[Optional[int], Field(default=None)]

    @field_validator("seq")
    @classmethod
    def shift_key(cls, value):
        return value + 100


@pytest.fixture(params=["apsw", "sqlite3"])
def backend(request, monkeypatch):
    if request.param == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


def entries(*ids):
    return [Entry(id=i, title="a" if i % 2 else "b", data=[i]) for i in ids]


async def test_filtered_pages_and_raw_custom_key_match_query(backend, tmp_path):
    path = str(tmp_path / "pages.db")
    filters = {"id__gte": -(2**63), "title__in": ["a", "b"]}
    with NyanSQLite(path) as db:
        assert db.backend == backend
        db.register(Entry)
        db.register(CustomKey)
        db.insert_many(entries(2**63 - 1, 0, -1, 3, -(2**63), 9))
        db.execute_raw("INSERT INTO custom_key (seq) VALUES (2), (1), (3)")
        expected = db.query(Entry, "id != 3", order_by="id", **filters)
        assert [row.id for row in expected] == [-(2**63), -1, 0, 9, 2**63 - 1]
        with db.stream_query(Entry, "id != 3", page_size=2, **filters) as rows:
            assert list(rows) == expected
        with db.stream_query(Entry, id__in=[], page_size=1024) as rows:
            assert list(rows) == []
        with db.stream_query(CustomKey, page_size=1) as rows:
            assert [row.seq for row in rows] == [101, 102, 103]

    async with NyanSQLiteAIO(path) as db:
        assert db.backend == backend
        await db.register(Entry)
        await db.register(CustomKey)
        async with db.stream_query(Entry, "id != 3", page_size=2, **filters) as rows:
            assert [row async for row in rows] == expected
        async with db.stream_query(Entry, id__in=[]) as rows:
            assert [row async for row in rows] == []
        async with db.stream_query(CustomKey, page_size=1) as rows:
            assert [row.seq async for row in rows] == [101, 102, 103]


def test_invalid_stream_arguments_release_transaction():
    class NoKey(BaseModel):
        name: str

    class TextKey(BaseModel):
        id: str

    with NyanSQLite() as db:
        with pytest.raises(ModelNotRegisteredError), db.stream_query(Entry):
            pytest.fail("unregistered model")
        db.register(Entry)
        for width in (False, True, 0, -3, 1025, 2.5, "2", None):
            with pytest.raises(QueryValidationError, match="page_size"), db.stream_query(Entry, page_size=width):
                pytest.fail("invalid page_size")
        for limit in (False, True, -1, 2.0, "2"):
            with pytest.raises(QueryValidationError, match="limit"), db.stream_query(Entry, limit=limit):
                pytest.fail("invalid limit")
        for desc in (None, 0, 1, "false"):
            with pytest.raises(QueryValidationError, match="desc"), db.stream_query(Entry, desc=desc):
                pytest.fail("invalid desc")
        for model in (NoKey, TextKey):
            db.register(model)
            with pytest.raises(QueryValidationError, match="primary key"), db.stream_query(model):
                pytest.fail("unsupported key")
        with pytest.raises(FieldNotFoundError), db.stream_query(Entry, missing=1):
            pytest.fail("unknown filter")
        assert not db._conn.in_transaction()


@pytest.mark.parametrize("desc", [False, True])
async def test_total_limit_caps_last_page_and_zero_avoids_reads(backend, desc, tmp_path, monkeypatch):
    path = str(tmp_path / "limit.db")
    widths = []

    def track_pages(db):
        execute_rows = db._conn.execute_rows

        def track_reads(sql, params):
            widths.append(params[-1])
            return execute_rows(sql, params)

        monkeypatch.setattr(db._conn, "execute_rows", track_reads)

    with NyanSQLite(path) as db:
        db.register(Entry)
        db.insert_many(entries(*range(-10, 11)))
        expected = db.query(Entry, "id != 0", order_by="id", desc=desc, limit=5, id__gt=-5, id__lt=5)
        track_pages(db)
        with db.stream_query(Entry, desc=desc, limit=0) as rows:
            assert list(rows) == []
        assert not widths
        with db.stream_query(Entry, "id != 0", page_size=2, desc=desc, limit=5, id__gt=-5, id__lt=5) as rows:
            assert list(rows) == expected
        assert widths == [2, 2, 1]

    widths.clear()
    async with NyanSQLiteAIO(path) as db:
        await db.register(Entry)
        track_pages(db)
        async with db.stream_query(Entry, desc=desc, limit=0) as rows:
            assert [row async for row in rows] == []
        assert not widths
        async with db.stream_query(Entry, "id != 0", page_size=2, desc=desc, limit=5, id__gt=-5, id__lt=5) as rows:
            assert [row async for row in rows] == expected
        assert widths == [2, 2, 1]


@pytest.mark.parametrize("ddl", ["id INTEGER", "id INTEGER PRIMARY KEY DESC"])
def test_stream_rejects_changed_or_non_integer_key(backend, ddl):
    with NyanSQLite() as db:
        db.register(Entry)
        db.execute_raw("DROP TABLE entry")
        db.execute_raw(f"CREATE TABLE entry ({ddl}, title TEXT, data TEXT)")
        db.execute_raw("INSERT INTO entry VALUES (NULL, 'x', '[]')")
        with pytest.raises(SchemaMismatchError), db.stream_query(Entry, page_size=1) as rows:
            next(rows)
        assert not db._conn.in_transaction()


async def test_descending_page_boundary_does_not_hide_null_keys(backend, tmp_path):
    path = str(tmp_path / "nullable-key.db")
    with NyanSQLite(path) as db:
        # SQLite's inline PRIMARY KEY DESC is a unique index, not a rowid alias.
        db.execute_raw("CREATE TABLE entry (title TEXT NOT NULL, id INTEGER PRIMARY KEY DESC, data TEXT NOT NULL)")
        db.execute_raw("INSERT INTO entry VALUES ('a', 1, '[1]'), ('b', NULL, '[]')")
        db.register(Entry)
        with pytest.raises(SchemaMismatchError), db.stream_query(Entry, desc=True, page_size=1) as rows:
            assert next(rows).id == 1
            next(rows)
        assert not db._conn.in_transaction()
        for options in ({"limit": 1}, {"id__is_null": False}, {"title": "a"}):
            with db.stream_query(Entry, desc=True, page_size=1, **options) as rows:
                assert list(rows) == entries(1)

    async with NyanSQLiteAIO(path) as db:
        await db.register(Entry)
        with pytest.raises(SchemaMismatchError):
            async with db.stream_select(Entry, ["title"], desc=True, page_size=1) as rows:
                assert await rows.__anext__() == {"title": "a"}
                await rows.__anext__()
        assert not db._conn.in_transaction()
        assert await db.count(Entry) == 2


def test_stream_is_lazy_bounded_and_closed_on_break(backend, monkeypatch):
    with NyanSQLite() as db:
        db.register(Entry)
        db.insert_many(entries(*range(300)))
        widths = []
        execute_rows = db._conn.execute_rows

        def track_reads(sql, params):
            assert "LIMIT ?" in sql and "OFFSET" not in sql
            columns, rows = execute_rows(sql, params)
            widths.append(len(rows))
            return columns, rows

        with monkeypatch.context() as patch:
            patch.setattr(db._conn, "execute_rows", track_reads)
            with db.stream_query(Entry) as rows:
                assert not widths
                for row in rows:
                    if row.id == 128:
                        break
            assert widths == [128, 128]
        assert list(rows) == []
        assert not db._conn.in_transaction()
        assert db.count(Entry) == 300


async def test_snapshot_survives_concurrent_wal_changes(backend, tmp_path):
    path = str(tmp_path / "snapshot.db")
    with NyanSQLite(path) as writer, NyanSQLite(path) as db:
        writer.register(Entry)
        db.register(Entry)
        writer.insert_many(entries(1, 2))
        with db.stream_query(Entry, page_size=1) as rows:
            assert next(rows).id == 1
            writer.delete(Entry, id=2)
            writer.insert_many(entries(3, 4))
            assert list(rows) == entries(2)
        assert db.query(Entry, order_by="id") == entries(1, 3, 4)

        async with NyanSQLiteAIO(path) as reader:
            await reader.register(Entry)
            async with reader.stream_query(Entry, page_size=1) as rows:
                assert (await rows.__anext__()).id == 1
                writer.delete(Entry, id=3)
                writer.insert_many(entries(5))
                assert [row async for row in rows] == entries(3, 4)
            assert await reader.query(Entry, order_by="id") == entries(1, 4, 5)


async def test_page_validation_and_nested_scope_cleanup(backend):
    with NyanSQLite(strict_deserialization=True) as db:
        db.register(Entry)
        with db.atomic():
            db.insert_many(entries(1, 2))
            db.execute_raw("INSERT INTO entry VALUES ('', 3, '[]')")
            with pytest.raises(ValidationError), db.stream_query(Entry, page_size=2) as rows:
                assert next(rows).id == 1
                assert next(rows).id == 2
                next(rows)
            assert db._conn.in_transaction()
            db.delete(Entry, id=3)
        assert db.count(Entry) == 2

    async with NyanSQLiteAIO(strict_deserialization=True) as db:
        await db.register(Entry)
        async with db.atomic():
            await db.insert_many(entries(1))
            await db.execute_raw("INSERT INTO entry VALUES ('bad', 2, 'invalid JSON')")
            with pytest.raises(ValueError, match="Malformed JSON"):
                async with db.stream_query(Entry, page_size=2) as rows:
                    await rows.__anext__()  # validate the whole page before its first yield
            assert db._conn.in_transaction()
            await db.delete(Entry, id=2)
        async with db.stream_query(Entry, page_size=1) as rows:
            async for row in rows:
                assert row.id == 1
                break
        assert [row async for row in rows] == []
        assert not db._conn.in_transaction()


async def test_stream_rejects_cross_thread_or_cross_task_consumption():
    with NyanSQLite() as db, ThreadPoolExecutor(1) as pool:
        db.register(Entry)
        with db.stream_query(Entry) as rows, pytest.raises(RuntimeError, match="thread"):
            pool.submit(next, rows).result(timeout=3)

    async with NyanSQLiteAIO() as db:
        await db.register(Entry)
        async with db.stream_query(Entry) as rows:
            with pytest.raises(RuntimeError, match="task"):
                await asyncio.wait_for(asyncio.create_task(rows.__anext__()), timeout=3)


async def test_cancel_during_page_read_drains_worker_and_releases_locks(backend, monkeypatch):
    async with NyanSQLiteAIO() as db:
        await db.register(Entry)
        await db.insert_many(entries(1, 2))
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        execute_rows = db._conn.execute_rows

        def pause_read(sql, params):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(5)
            return execute_rows(sql, params)

        async def consume():
            async with db.stream_query(Entry, page_size=1) as rows:
                await rows.__anext__()

        with monkeypatch.context() as patch:
            patch.setattr(db._conn, "execute_rows", pause_read)
            task = asyncio.create_task(consume())
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done()
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not db._conn.in_transaction()
        assert not db._write_lock.locked()
        assert not db._conn_lock.locked()
        await db.insert_many(entries(3))
        assert await db.count(Entry) == 3


class PagingOptions(BaseModel):
    id: int
    page_size: int
    desc: bool
    limit: int


async def test_stream_mappings_keep_control_names_available_as_fields(backend, tmp_path):
    path = str(tmp_path / "controls.db")
    conditions = {"page_size": 1, "desc": True, "limit": 8}
    with NyanSQLite(path) as db:
        db.register(PagingOptions)
        db.insert_many([PagingOptions(id=i, page_size=i % 2, desc=i < 4, limit=8) for i in range(6)])
        with db.stream_query(PagingOptions, "id >= 1", conditions, page_size=1, desc=True) as rows:
            assert [row.id for row in rows] == [3, 1]
        for invalid in ({"id": 3}, {1: "id"}, 1):
            with pytest.raises(QueryValidationError), db.stream_query(PagingOptions, invalid, id=1):
                pass
        with pytest.raises(QueryValidationError):
            db.select(PagingOptions, [])
    async with NyanSQLiteAIO(path) as adb:
        await adb.register(PagingOptions)
        async with adb.stream_select(PagingOptions, ["id"], conditions, page_size=1, limit=1) as rows:
            assert [row async for row in rows] == [{"id": 1}]
        async with adb.atomic():
            fields = ["page_size"]
            task = asyncio.create_task(adb.select(PagingOptions, fields, id=3))
            await asyncio.sleep(0)
            assert not task.done()
            fields[:] = ["id"]
        result = await task
        assert result == [{"page_size": 1}]


def _limit_variables(conn, monkeypatch):
    if conn.backend == "apsw":
        import apsw
        conn._conn.limit(apsw.SQLITE_LIMIT_VARIABLE_NUMBER, 4)
    elif hasattr(conn._conn, "setlimit"):
        import sqlite3
        conn._conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 4)
    else:
        assert conn.variable_limit() >= 999
        monkeypatch.setattr(conn, "variable_limit", lambda: 4)


async def test_variable_budget_checked_before_first_row(backend, tmp_path, monkeypatch):
    path = str(tmp_path / "budget.db")
    with NyanSQLite(path) as db:
        db.register(Entry)
        db.insert_many(entries(1, 2, 3))
        _limit_variables(db._conn, monkeypatch)
        with db.stream_query(Entry, id__in=[1, 2, 3], page_size=1) as rows:
            with pytest.raises(QueryValidationError, match="5 SQL variables"):
                next(rows)
        with db.stream_select(Entry, ["id"], id__in=[1, 2, 3], page_size=1, limit=1) as rows:
            assert list(rows) == [{"id": 1}]
        with db.stream_query(Entry, id__in=[1, 2], page_size=1) as rows:
            assert [item.id for item in rows] == [1, 2]
    async with NyanSQLiteAIO(path) as adb:
        await adb.register(Entry)
        _limit_variables(adb._conn, monkeypatch)
        async with adb.stream_select(Entry, ["id"], id__in=[1, 2, 3], page_size=1) as rows:
            with pytest.raises(QueryValidationError, match="5 SQL variables"):
                await rows.__anext__()
        async with adb.stream_query(Entry, id__in=[1, 2, 3], page_size=1, limit=1) as rows:
            assert [row.id async for row in rows] == [1]
