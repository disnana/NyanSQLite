"""Primary-key streams should have bounded input, a stable snapshot, and prompt cleanup."""

import asyncio
import inspect
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import get_type_hints

import pytest
from pydantic import BaseModel

from nyansqlite import ModelNotRegisteredError, NyanSQLite, NyanSQLiteAIO, QueryValidationError


class Row(BaseModel):
    id: int


class Label(BaseModel):
    __nyan_primary_key__ = "name"
    name: str


class Blob(BaseModel):
    id: bytes


class NoKey(BaseModel):
    value: str


@pytest.fixture(params=["apsw", "sqlite3"])
def backend(request, monkeypatch):
    if request.param == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


def test_sync_async_parameters_are_introspectable():
    sync, aio = NyanSQLite.stream_many, NyanSQLiteAIO.stream_many
    assert inspect.signature(sync).parameters == inspect.signature(aio).parameters
    for method in (sync, aio):
        assert "return" in get_type_hints(method)


async def test_stream_order_gaps_aliases_and_supported_keys(backend, tmp_path):
    path = str(tmp_path / "requests.db")
    cases = [
        (Row, Row(id=-(2**63)), -(2**63), 2**63 - 1),
        (Label, Label(name="a"), "a", "A"),
        (Blob, Blob(id=b"\x00"), b"\x00", b""),
    ]
    with NyanSQLite(path) as db:
        assert db.backend == backend
        for model, item, key, absent in cases:
            db.register(model)
            db.insert(item)
            keys = (absent, key, key, absent, absent, absent, key)
            with db.stream_many(model, iter(keys), page_size=3, chunk_size=1) as rows:
                result = list(rows)
            assert result == db.get_many(model, keys) == [None, item, item, None, None, None, item]
            assert result[1] is result[2]
            assert result[1] is not result[-1]

    async with NyanSQLiteAIO(path) as db:
        assert db.backend == backend
        for model, item, key, absent in cases:
            await db.register(model)
            keys = (absent, key, key, absent, absent, absent, key)
            async with db.stream_many(model, iter(keys), page_size=3, chunk_size=1) as rows:
                result = [row async for row in rows]
            assert result == [None, item, item, None, None, None, item]
            assert result[1] is result[2]
            assert result[1] is not result[-1]


async def test_empty_and_invalid_inputs_validate_before_reading(backend, monkeypatch):
    invalid = [
        *[((), {"page_size": n}) for n in (True, 0, -1, 1025, 3.5)],
        *[((), {"chunk_size": n}) for n in (False, 0, -1, 1.5)],
        ((), {"require_all": 1}),
        *[(source, {}) for source in (None, 1, "key", b"raw", bytearray(b"k"), memoryview(b"k"))],
    ]

    def unexpected_select(*args):
        pytest.fail("empty or invalid stream issued a data query")

    with NyanSQLite() as db:
        with pytest.raises(ModelNotRegisteredError), db.stream_many(Row, []):
            pytest.fail("unregistered model")
        db.register(Row)
        db.register(NoKey)
        monkeypatch.setattr(db._conn, "execute_rows", unexpected_select)
        with pytest.raises(QueryValidationError, match="primary key"), db.stream_many(NoKey, ()):
            pytest.fail("missing primary key")
        with db.stream_many(Row, iter(()), page_size=1024, require_all=True) as rows:
            assert list(rows) == []
        for keys, kwargs in invalid:
            with pytest.raises(QueryValidationError), db.stream_many(Row, keys, **kwargs):
                pytest.fail("invalid arguments")
        assert not db._conn.in_transaction()

    async with NyanSQLiteAIO() as db:
        await db.register(Row)
        monkeypatch.setattr(db._conn, "execute_rows", unexpected_select)
        async with db.stream_many(Row, iter(()), require_all=True) as rows:
            assert [item async for item in rows] == []
        for keys, kwargs in invalid:
            with pytest.raises(QueryValidationError):
                async with db.stream_many(Row, keys, **kwargs):
                    pytest.fail("invalid arguments")
        assert not db._conn.in_transaction()


async def test_bounded_input_and_sql_batches_for_early_exit(backend, monkeypatch):
    requests, statements = [], []
    owner = threading.get_ident()

    def source():
        for i in range(7):
            assert threading.get_ident() == owner
            requests.append(i)
            yield i
        pytest.fail("read past requested input page")

    def track(connection):
        original = connection.execute_rows

        def execute(sql, params):
            statements.append(params)
            return original(sql, params)

        monkeypatch.setattr(connection, "execute_rows", execute)
        monkeypatch.setattr(connection, "variable_limit", lambda: 3)

    with NyanSQLite() as db:
        db.register(Row)
        track(db._conn)
        with db.stream_many(Row, source(), page_size=7, chunk_size=2) as rows:
            assert not requests and not statements
            next(rows)
        assert requests == list(range(7))
        assert statements == [(0, 1), (2, 3), (4, 5), (6,)]
        assert not db._conn.in_transaction()
        assert list(rows) == []

    requests.clear()
    statements.clear()
    async with NyanSQLiteAIO() as db:
        await db.register(Row)
        track(db._conn)
        async with db.stream_many(Row, source(), page_size=7) as rows:
            assert not requests and not statements
            await rows.__anext__()
        assert requests == list(range(7))
        assert statements == [(0, 1, 2), (3, 4, 5), (6,)]
        assert not db._conn.in_transaction()
        assert [row async for row in rows] == []


async def test_pages_share_snapshot_but_first_read_is_lazy(backend, tmp_path):
    path = str(tmp_path / "snapshot.db")
    with NyanSQLite(path) as writer, NyanSQLite(path) as db:
        writer.register(Row)
        db.register(Row)
        with db.stream_many(Row, [1, 2, 3, 2], page_size=1) as rows:
            writer.insert_many([Row(id=1), Row(id=2)])
            first = next(rows)
            assert first.id == 1
            writer.delete(Row, id=2)
            writer.insert(Row(id=3))
            assert list(rows) == [Row(id=2), None, Row(id=2)]
        assert db.get_many(Row, [2, 3]) == [None, Row(id=3)]

        async with NyanSQLiteAIO(path) as reader:
            await reader.register(Row)
            async with reader.stream_many(Row, [1, 2, 3, 2], page_size=1) as rows:
                writer.insert(Row(id=2))
                first = await rows.__anext__()
                assert first.id == 1
                writer.delete(Row, id=2)
                assert [row async for row in rows] == [Row(id=2), Row(id=3), Row(id=2)]
            assert await reader.get_many(Row, [2, 3]) == [None, Row(id=3)]


async def test_page_error_never_yields_partial_page_and_outer_atomic_remains_usable(backend):
    def broken():
        yield from (1, 2, 3)
        raise RuntimeError("input failure")

    cases = [
        (lambda: [1, 2, 3, 77], KeyError, (77,)),
        (lambda: [1, 2, 3, False], QueryValidationError, None),
        (broken, RuntimeError, ("input failure",)),
    ]
    data = [Row(id=i) for i in (1, 2, 3)]
    with NyanSQLite() as db:
        db.register(Row)
        with db.atomic():
            db.insert_many(data)
            for keys, error, args in cases:
                received = []
                with pytest.raises(error) as exc, db.stream_many(Row, keys(), page_size=2, require_all=True) as rows:
                    received.extend(rows)
                assert received == data[:2]
                if args is not None:
                    assert exc.value.args == args
                assert db._conn.in_transaction()
        assert db.count(Row) == 3

    async with NyanSQLiteAIO() as db:
        await db.register(Row)
        async with db.atomic():
            await db.insert_many(data)
            for keys, error, args in cases:
                received = []
                with pytest.raises(error) as exc:
                    async with db.stream_many(Row, keys(), page_size=2, require_all=True) as rows:
                        async for row in rows:
                            received.append(row)
                assert received == data[:2]
                if args is not None:
                    assert exc.value.args == args
                assert db._conn.in_transaction()
        assert await db.count(Row) == 3


async def test_consume_only_in_owner_thread_or_task():
    with NyanSQLite() as db, ThreadPoolExecutor(1) as pool:
        db.register(Row)
        with db.stream_many(Row, [1]) as rows, pytest.raises(RuntimeError, match="thread"):
            pool.submit(next, rows).result(timeout=3)
    async with NyanSQLiteAIO() as db:
        await db.register(Row)
        async with db.stream_many(Row, [1]) as rows:
            with pytest.raises(RuntimeError, match="task"):
                await asyncio.wait_for(asyncio.create_task(rows.__anext__()), timeout=3)


async def test_cancellation_drains_inflight_page_and_frees_connection(backend, monkeypatch):
    entered, release = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    async with NyanSQLiteAIO() as db:
        await db.register(Row)
        execute_rows = db._conn.execute_rows

        def slow_read(sql, params):
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise AssertionError("worker did not resume")
            return execute_rows(sql, params)

        async def consume():
            async with db.stream_many(Row, range(5000), page_size=1) as rows:
                await rows.__anext__()

        with monkeypatch.context() as patch:
            patch.setattr(db._conn, "execute_rows", slow_read)
            task = asyncio.create_task(consume())
            try:
                await asyncio.wait_for(entered.wait(), timeout=3)
                task.cancel()
                await asyncio.sleep(0)
                assert not task.done()
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert not db._conn.in_transaction()
        assert not db._conn_lock.locked() and not db._write_lock.locked()
        await asyncio.wait_for(db.insert(Row(id=1)), timeout=3)
        assert await db.get_many(Row, [1]) == [Row(id=1)]
