import asyncio
import contextvars
import json
import sys
import threading
import warnings
from datetime import date
from typing import Optional

import pytest
from pydantic import BaseModel

from nyansqlite import NyanSQLite, NyanSQLiteAIO, core_aio


class ProjectedRecord(BaseModel):
    id: int
    active: bool
    occurred: Optional[date]
    data: dict[str, int]


@pytest.mark.parametrize("backend", ["apsw", "sqlite3"])
async def test_projection_keeps_decoding_and_column_name_semantics(backend, tmp_path, monkeypatch):
    if backend == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)

    path = str(tmp_path / "projection.db")
    fields = ["data", "active", "data", "occurred", "id"]
    expected = {"data": {"value": 7}, "active": True, "occurred": None, "id": 1}

    with NyanSQLite(path) as db:
        db.register(ProjectedRecord)
        db.insert(ProjectedRecord(**expected))
        rows = db.select(ProjectedRecord, fields, id=1)
        assert rows == [expected]
        assert list(rows[0]) == list(expected)
        assert db.select(ProjectedRecord, fields, id=2) == []

    async with NyanSQLiteAIO(path) as db:
        await db.register(ProjectedRecord)
        rows = await db.select(ProjectedRecord, fields, id=1)
        assert rows == [expected]
        assert list(rows[0]) == list(expected)
        assert await db.select(ProjectedRecord, fields, id=2) == []

        # The historical mapping uses exact cursor column names. Qualifying
        # those names makes the requested unqualified field names absent.
        await db.execute_raw("PRAGMA short_column_names = OFF")
        await db.execute_raw("PRAGMA full_column_names = ON")
        assert await db.select(ProjectedRecord, fields, id=1) == [dict.fromkeys(expected)]


@pytest.mark.parametrize("strict", [False, True])
async def test_async_projection_retains_malformed_data_handling(strict):
    async with NyanSQLiteAIO(strict_deserialization=strict) as db:
        await db.register(ProjectedRecord)
        await db.execute_raw(
            'INSERT INTO "projected_record" ("id", "active", "occurred", "data") VALUES (?, ?, ?, ?)',
            (1, 1, None, "malformed"),
        )

        if strict:
            with pytest.raises(ValueError, match="Malformed JSON"):
                await db.select(ProjectedRecord, ["data"])
        else:
            with pytest.warns(RuntimeWarning, match="Malformed JSON"):
                assert await db.select(ProjectedRecord, ["data"]) == [{"data": "malformed"}]


@pytest.mark.parametrize("backend", ["apsw", "sqlite3"])
async def test_one_row_projection_defers_large_or_unusual_values_and_warnings(backend, monkeypatch):
    if backend == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)

    class Pair(BaseModel):
        id: int
        left: dict
        right: dict
        active: bool
        occurred: Optional[date]

    caller_thread = threading.get_ident()
    context = contextvars.ContextVar("read_context", default="caller")
    context.set("select")
    conversions = []
    emitted = []
    convert = core_aio.decode_projection

    def track_conversion(*args):
        conversions.append((threading.get_ident(), context.get()))
        return convert(*args)

    original_show_warning = warnings.showwarning

    def show_warning(message, category, *args, **kwargs):
        text = str(message)
        if issubclass(category, RuntimeWarning) and text.startswith(("Malformed JSON", "Invalid date")):
            emitted.append((text, threading.get_ident(), context.get()))
            context.set("warning handler")
        else:
            original_show_warning(message, category, *args, **kwargs)

    monkeypatch.setattr(core_aio, "decode_projection", track_conversion)
    async with NyanSQLiteAIO() as db:
        await db.register(Pair)
        await db.execute_raw('INSERT INTO "pair" VALUES (?, ?, ?, ?, ?)', (1, '{"n":2}', '{}', 'legacy', 'bad-date'))
        assert await db.select(Pair, ["left", "right", "active"]) == [{"left": {"n": 2}, "right": {}, "active": True}]
        assert conversions == []

        value = {"s": "x" * 140}
        encoded = json.dumps(value)
        await db.execute_raw('UPDATE "pair" SET "left"=?, "right"=?, "active"=?', (encoded, encoded, b""))
        assert await db.select(Pair, ["left", "right"]) == [{"left": value, "right": value}]
        assert await db.select(Pair, ["active"]) == [{"active": False}]

        await db.execute_raw('UPDATE "pair" SET "left"=?', ("bad-json",))
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            monkeypatch.setattr(warnings, "showwarning", show_warning)
            assert await db.select(Pair, ["left", "occurred"]) == [{"left": "bad-json", "occurred": "bad-date"}]

    assert len(conversions) == 3
    assert all(thread != caller_thread and captured == "select" for thread, captured in conversions)
    assert len(emitted) == 2
    assert "Malformed JSON" in emitted[0][0] and "Invalid date" in emitted[1][0]
    assert all(thread != caller_thread for _, thread, _ in emitted)
    assert [captured for _, _, captured in emitted] == ["select", "warning handler"]
    assert context.get() == "select"


async def test_cancel_during_fetch_skips_small_projection(monkeypatch):
    async with NyanSQLiteAIO() as db:
        await db.register(ProjectedRecord)
        await db.insert(ProjectedRecord(id=1, active=True, occurred=None, data={"n": 1}))
        started = threading.Event()
        release = threading.Event()
        execute = db._conn.execute_rows
        converted = []

        def slow_fetch(sql, params):
            started.set()
            assert release.wait(3)
            return execute(sql, params)

        monkeypatch.setattr(db._conn, "execute_rows", slow_fetch)
        monkeypatch.setattr(core_aio, "decode_small_row", lambda *args: converted.append(True))
        selecting = asyncio.create_task(db.select(ProjectedRecord, ["data", "active"]))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            selecting.cancel()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await selecting
        assert not converted
        assert await db.count(ProjectedRecord) == 1
