"""Exercise both accelerators against the same file and SQLite driver."""

import inspect
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from importlib.util import find_spec
from typing import Optional
from unittest.mock import patch

import pytest
from pydantic import BaseModel, Field, ValidationError, field_serializer, field_validator

from nyansqlite import NyanSQLite, NyanSQLiteAIO, QueryValidationError

pytestmark = pytest.mark.skipif(find_spec("nyansqlite_native") is None, reason="native extension not installed")


async def resolve(value):
    return await value if inspect.isawaitable(value) else value


@asynccontextmanager
async def enter(context):
    if hasattr(context, "__aenter__"):
        async with context as value:
            yield value
    else:
        with context as value:
            yield value


async def consume(rows, output):
    if hasattr(rows, "__aiter__"):
        async for row in rows:
            output.append(row)
    else:
        output.extend(rows)


@pytest.fixture(params=["apsw", "sqlite3"])
def backend(request, monkeypatch):
    if request.param == "sqlite3":
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


@pytest.fixture(params=[NyanSQLite, NyanSQLiteAIO])
def connect(request, backend, tmp_path):
    path = str(tmp_path / "shared.db")

    @asynccontextmanager
    async def open_db(accelerator):
        async with enter(request.param(path, accelerator=accelerator, strict_deserialization=True)) as db:
            assert (db.backend, db.accelerator) == (backend, accelerator)
            yield db

    return open_db


class Record(BaseModel):
    id: int
    day: date = date(2026, 2, 1)
    stamp: datetime = datetime(2026, 2, 1, 12, 30, 0, 1234, tzinfo=timezone.utc)
    flag: bool = True
    binary: bytes = b"\x00\xff"
    detail: Optional[dict[str, list[int]]] = None


class Serialized(BaseModel):
    id: int
    label: str
    omitted: Optional[str] = Field(default=None, exclude=True)

    @field_serializer("label")
    def format_label(self, value):
        return value.upper()


async def test_file_round_trip_and_custom_serialization(connect):
    records = []
    for accelerator in ("python", "rust", "python"):
        async with connect(accelerator) as db:
            await resolve(db.register(Record))
            await resolve(db.register(Serialized))
            assert await resolve(db.query(Record, order_by="id")) == records
            start = len(records)
            batch = [Record(id=start, detail={"雪": [1, 2]}), Record(id=start + 1, flag=False)]
            assert await resolve(db.insert_many(batch)) == 2
            records.extend(batch)
            assert await resolve(db.get_many(Record, list(range(start + 2)))) == records
            assert await resolve(db.insert_many([Serialized(id=start, label="abc", omitted="private")])) == 1
            assert await resolve(db.get_many(Serialized, [start])) == [Serialized(id=start, label="ABC")]
            values = await resolve(db.execute_raw("SELECT * FROM record WHERE id=?", (start,)))
            assert values == [
                {
                    "id": start,
                    "day": "2026-02-01",
                    "stamp": "2026-02-01T12:30:00.001234+00:00",
                    "flag": 1,
                    "binary": b"\x00\xff",
                    "detail": '{"雪": [1, 2]}',
                }
            ]


class TextKey(BaseModel):
    __nyan_primary_key__ = "code"
    code: str


class BlobKey(BaseModel):
    id: bytes


class IntSubclass(int):
    pass


@pytest.mark.parametrize(
    ("model", "first", "second", "absent", "bad"),
    [
        (Record, -(2**63), 2**63 - 1, 0, (False, IntSubclass(1), 2**63, -(2**63) - 1, 1.0, None, [], "1")),
        (TextKey, "a'\0雪", "🌸", "A'\0雪", (1, b"text")),
        (BlobKey, b"", b"\x00\xff", b"\x00", ("", bytearray(b""), memoryview(b""))),
    ],
)
async def test_key_order_chunking_and_stream_pages(connect, model, first, second, absent, bad):
    field = "code" if model is TextKey else "id"
    a, b = (model(**{field: key}) for key in (first, second))
    keys = (second, first, second, absent, first, absent, second)
    statements = []
    for accelerator in ("python", "rust"):
        async with connect(accelerator) as db:
            await resolve(db.register(model))
            if accelerator == "python":
                await resolve(db.insert_many([a, b]))
            with (
                patch.object(db._conn, "variable_limit", return_value=2),
                patch.object(db._conn, "execute_rows", wraps=db._conn.execute_rows) as execute,
            ):
                items = await resolve(db.get_many(model, keys, chunk_size=9))
                statements.append([call.args for call in execute.call_args_list])
            assert items == [b, a, b, None, a, None, b]
            assert items[0] is items[2] is items[-1]
            assert await resolve(db.get_many(model, [])) == []
            assert await resolve(db.get_many(model, [absent, absent])) == [None, None]
            for key in bad:
                with pytest.raises(QueryValidationError):
                    await resolve(db.get_many(model, [first, key]))
            streamed = []
            async with enter(db.stream_many(model, iter(keys), page_size=3, chunk_size=1)) as rows:
                await consume(rows, streamed)
            assert streamed == items
            assert streamed[0] is streamed[2] and streamed[0] is not streamed[-1]
            for error, last in ((KeyError, absent), (QueryValidationError, bad[0])):
                delivered = []
                source = [second, first, second, first, last]
                with pytest.raises(error) as caught:
                    async with enter(db.stream_many(model, source, page_size=3, require_all=True)) as rows:
                        await consume(rows, delivered)
                if error is KeyError:
                    assert caught.value.args == (absent,)
                assert delivered == [b, a, b]  # No partial output from the failing page.
    assert statements[0] == statements[1]
    assert [params for _, params in statements[0]] == [(second, first), (absent,)]


class Validated(BaseModel):
    id: int

    @field_validator("id")
    @classmethod
    def shift(cls, value):
        if value < 0:
            raise ValueError("negative key")
        return value + 1


async def test_stored_keys_and_missing_before_model_validation(connect):
    for accelerator in ("python", "rust"):
        async with connect(accelerator) as db:
            await resolve(db.register(Validated))
            if accelerator == "python":
                await resolve(db.execute_raw("INSERT INTO validated (id) VALUES (-1), (1), (2)"))
            items = await resolve(db.get_many(Validated, [2, 1, 2]))
            assert [item.id for item in items] == [3, 2, 3]
            with pytest.raises(KeyError) as missing:
                await resolve(db.get_many(Validated, [-1, 9, 8, 9], chunk_size=1, require_all=True))
            assert missing.value.args == (9,)
            with pytest.raises(ValidationError, match="negative key"):
                await resolve(db.get_many(Validated, [-1]))


class InterruptedDate(date):
    def isoformat(self):
        raise StopIteration("encoder stopped")


async def abort_after_recovering_from_failed_batches(db, duplicate, invalid, interrupted):
    async with enter(db.atomic()):
        await resolve(db.insert_many([Record(id=1)]))
        for error, last in (
            (duplicate, Record(id=1)),
            (ValueError, invalid),
            (OverflowError, Record(id=2**65)),
            (RuntimeError, interrupted),  # A callback cannot silently end executemany.
        ):
            with pytest.raises(error):
                await resolve(db.insert_many([Record(id=2), last]))
            assert await resolve(db.get_many(Record, [1, 2])) == [Record(id=1), None]
        assert await resolve(db.insert_many([Record(id=2)])) == 1
        raise RuntimeError("abort outer")


async def test_failed_batches_preserve_outer_transaction(connect, backend):
    duplicate = sqlite3.IntegrityError if backend == "sqlite3" else sys.modules["apsw"].ConstraintError
    invalid = Record(id=3, detail={})
    invalid.detail["cycle"] = invalid.detail
    interrupted = Record(id=4)
    interrupted.day = InterruptedDate(2026, 1, 1)
    for accelerator in ("python", "rust"):
        async with connect(accelerator) as db:
            await resolve(db.register(Record))
            with pytest.raises(RuntimeError, match="abort outer"):
                await abort_after_recovering_from_failed_batches(db, duplicate, invalid, interrupted)
            assert await resolve(db.count(Record)) == 0
