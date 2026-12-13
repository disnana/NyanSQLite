"""Connection-local SQLite lock waits in both clients and both drivers."""

import sqlite3
import sys

import pytest
from pydantic import BaseModel

from nyansqlite import NyanSQLite, NyanSQLiteAIO
from nyansqlite._connection import NyanConnection


class Job(BaseModel):
    id: int


@pytest.fixture(params=["apsw", "sqlite3"])
def driver(request, monkeypatch):
    if request.param == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


@pytest.mark.parametrize("client", [NyanSQLite, NyanSQLiteAIO])
@pytest.mark.parametrize("value", [True, False, -1, 2**31, 2**64, 0.0, "1"])
def test_invalid_timeout_does_not_open_database(client, value, tmp_path):
    path = tmp_path / "invalid.db"
    with pytest.raises(ValueError, match="busy_timeout_ms"):
        client(str(path), busy_timeout_ms=value)
    assert not path.exists()


@pytest.mark.parametrize("timeout", [None, 0, 1, 250, 2**31 - 1])
def test_timeout_precedes_journal_setup(driver, timeout, tmp_path, monkeypatch):
    seen = []
    raw = NyanConnection._raw

    def observe(conn, sql, params=()):
        if sql.startswith("PRAGMA journal_mode"):
            seen.append(raw(conn, "PRAGMA busy_timeout")[0]["timeout"])
        return raw(conn, sql, params)

    monkeypatch.setattr(NyanConnection, "_raw", observe)
    expected = (0 if driver == "apsw" else 5000) if timeout is None else timeout
    with NyanSQLite(str(tmp_path / "jobs.db"), statement_cache_size=16, busy_timeout_ms=timeout) as db:
        assert db.backend == driver
        assert seen == [expected]
        assert db.execute_raw("PRAGMA busy_timeout") == [{"timeout": expected}]


def test_failed_journal_setup_closes_connection(driver, monkeypatch):
    connections = []
    raw = NyanConnection._raw

    def fail(conn, sql, params=()):
        if sql.startswith("PRAGMA journal_mode"):
            connections.append(conn)
            raise RuntimeError("journal mode failed")
        return raw(conn, sql, params)

    monkeypatch.setattr(NyanConnection, "_raw", fail)
    with pytest.raises(RuntimeError, match="journal mode failed"):
        NyanSQLite(busy_timeout_ms=100)
    closed = pytest.importorskip("apsw").ConnectionClosedError if driver == "apsw" else sqlite3.ProgrammingError
    with pytest.raises(closed):
        connections[0].execute("SELECT 1")


@pytest.mark.parametrize("timeout", [0, 10])
def test_lock_wait_is_per_connection_and_busy_batch_rolls_back(driver, tmp_path, timeout):
    path = str(tmp_path / "jobs.db")
    jobs = [Job(id=1), Job(id=2)]
    busy = pytest.importorskip("apsw").BusyError if driver == "apsw" else sqlite3.OperationalError
    with NyanSQLite(path, busy_timeout_ms=100) as holder, NyanSQLite(path, busy_timeout_ms=timeout) as other:
        holder.register(Job)
        other.register(Job)
        assert holder.execute_raw("PRAGMA busy_timeout") == [{"timeout": 100}]
        with holder.atomic():
            holder.insert(Job(id=0))
            with pytest.raises(busy, match="locked"):
                other.insert_many(jobs)
        assert other.count(Job) == 1
        inserted = other.insert_many(jobs)
        assert inserted == 2
        assert holder.count(Job) == 3
        assert other.execute_raw("PRAGMA busy_timeout") == [{"timeout": timeout}]


@pytest.mark.asyncio
async def test_async_timeout_and_reuse_after_contention(driver, tmp_path):
    path = str(tmp_path / "jobs.db")
    busy = pytest.importorskip("apsw").BusyError if driver == "apsw" else sqlite3.OperationalError
    async with NyanSQLiteAIO(path, wal=False) as holder, NyanSQLiteAIO(path, wal=False, busy_timeout_ms=10) as other:
        assert other.backend == driver
        assert await other.execute_raw("PRAGMA busy_timeout") == [{"timeout": 10}]
        await holder.register(Job)
        await other.register(Job)
        async with holder.atomic():
            await holder.insert(Job(id=0))
            with pytest.raises(busy, match="locked"):
                await other.insert(Job(id=1))
        await other.insert(Job(id=1))
        assert await holder.count(Job) == 2
