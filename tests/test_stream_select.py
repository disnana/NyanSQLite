"""Projected streams page on the stored key, even when the caller omits it."""

import sqlite3
import sys
from datetime import date
from typing import Optional

import pytest
from pydantic import BaseModel

from nyansqlite import FieldNotFoundError, NyanSQLite, NyanSQLiteAIO, QueryValidationError


class Ledger(BaseModel):
    __nyan_primary_key__ = "seq"
    label: str
    seq: int
    sent: bool
    posted: Optional[date]
    payload: dict[str, int]


class Partition(BaseModel):
    id: int
    owner: bytes


async def test_binary_filters_are_fixed_before_reading_the_first_page(ledger):
    path, _ = ledger
    with NyanSQLite(path) as db:
        db.register(Partition)
        db.insert_many([Partition(id=i, owner=owner) for i, owner in enumerate((b"A", b"A", b"B"))])
        key = bytearray(b"A")
        with db.stream_query(Partition, owner=key, page_size=1) as rows:
            assert next(rows).id == 0
            key[:] = b"B"
            assert [row.id for row in rows] == [1]
    async with NyanSQLiteAIO(path) as db:
        await db.register(Partition)
        key = bytearray(b"A")
        async with db.stream_select(Partition, ["id"], owner__in=[memoryview(key)], page_size=1) as rows:
            assert await rows.__anext__() == {"id": 0}
            key[:] = b"B"
            assert [row async for row in rows] == [{"id": 1}]


@pytest.fixture(params=["apsw", "sqlite3"])
def ledger(request, tmp_path, monkeypatch):
    if request.param == "apsw":
        error = pytest.importorskip("apsw").SQLError
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
        error = sqlite3.OperationalError
    path = str(tmp_path / "ledger.db")
    with NyanSQLite(path) as db:
        assert db.backend == request.param
        db.register(Ledger)
        db.insert_many([
            Ledger(label=f"row-{i}", seq=i, sent=i != 0, posted=date(2025, 1, 1) if i > 0 else None, payload={"k": i})
            for i in (2, -8, 0, 9, 15, -4)
        ])
    return path, error


async def test_stream_select_hides_key_and_avoids_unselected_columns(ledger, monkeypatch):
    path, _ = ledger
    fields = ["sent", "label", "posted"]
    options = {"page_size": 2, "desc": True, "limit": 3, "sent": True}
    with NyanSQLite(path) as db:
        db.register(Ledger)
        db.execute_raw("PRAGMA short_column_names = OFF")
        db.execute_raw("PRAGMA full_column_names = ON")
        expected = db.select(Ledger, fields, "seq < 15", sent=True, order_by="seq", desc=True, limit=3)
        assert [row["label"] for row in expected] == ["row-9", "row-2", "row--4"]
        assert expected[-1]["posted"] is None
        calls = []
        execute = db._conn.execute_rows

        def trace(sql, params=()):
            calls.append((sql, params))
            return execute(sql, params)

        monkeypatch.setattr(db._conn, "execute_rows", trace)
        requested = fields.copy()
        with db.stream_select(Ledger, requested, "seq < 15", **options) as rows:
            requested.append("payload")
            actual = list(rows)
        assert actual == expected
        assert all(list(row) == fields and row["sent"] is True for row in actual)
        pages = [(sql, args) for sql, args in calls if sql.startswith("SELECT")]
        assert [args[-1] for _, args in pages] == [2, 1]
        assert all('"payload"' not in sql and "*" not in sql for sql, _ in pages)

    async with NyanSQLiteAIO(path) as db:
        await db.register(Ledger)
        async with db.stream_select(Ledger, fields, "seq < 15", **options) as rows:
            assert [row async for row in rows] == expected
        async with db.stream_select(Ledger, fields, limit=0) as rows:
            assert [row async for row in rows] == []
        async with db.stream_select(Ledger, ["payload", "seq"], page_size=1, seq__in=[0, -8]) as rows:
            assert [row async for row in rows] == [
                {"payload": {"k": -8}, "seq": -8}, {"payload": {"k": 0}, "seq": 0},
            ]


async def test_projection_validation_and_early_exit(ledger):
    path, _ = ledger
    with NyanSQLite(path, strict_deserialization=True) as db:
        db.register(Ledger)
        for invalid in ([], ["label", "label"], [1], [None], "label", ("seq",), None):
            with pytest.raises(QueryValidationError), db.stream_select(Ledger, invalid):
                pytest.fail("invalid projection")
        with pytest.raises(FieldNotFoundError), db.stream_select(Ledger, ["missing"]):
            pytest.fail("unknown field")
        db.execute_raw("UPDATE ledger SET payload = ? WHERE seq = -4", ("{",))
        with db.stream_select(Ledger, ["label"], page_size=1) as rows:
            assert len(list(rows)) == 6
        with pytest.raises(ValueError), db.stream_select(Ledger, ["payload"], page_size=1) as rows:
            assert next(rows) == {"payload": {"k": -8}}
            next(rows)
        assert not db._conn.in_transaction()

    async with NyanSQLiteAIO(path, strict_deserialization=True) as db:
        await db.register(Ledger)
        with pytest.raises(QueryValidationError):
            async with db.stream_select(Ledger, []):
                pytest.fail("empty projection")
        async with db.stream_select(Ledger, ["label"]) as rows:
            assert await rows.__anext__() == {"label": "row--8"}
        with pytest.raises(StopAsyncIteration):
            await rows.__anext__()
        with pytest.raises(ValueError):
            async with db.stream_select(Ledger, ["payload"], page_size=1) as rows:
                _ = [row async for row in rows]
        assert not db._conn.in_transaction()
        assert await db.count(Ledger) == 6


async def test_projection_rejects_renamed_field_even_when_filter_is_empty(ledger):
    path, sql_error = ledger
    with NyanSQLite(path) as reader, NyanSQLite(path) as writer:
        reader.register(Ledger)
        async with NyanSQLiteAIO(path) as aio:
            await aio.register(Ledger)
            writer.execute_raw("ALTER TABLE ledger RENAME COLUMN label TO heading")
            with pytest.raises(sql_error), reader.stream_select(Ledger, ["label"], seq=100) as rows:
                list(rows)
            with pytest.raises(sql_error):
                async with aio.stream_select(Ledger, ["label"], seq=100) as rows:
                    _ = [row async for row in rows]
            with reader.stream_select(Ledger, ["seq"], limit=1) as rows:
                assert list(rows) == [{"seq": -8}]
