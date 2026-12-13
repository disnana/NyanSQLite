"""Admission, transaction ownership and worker lifetime on the shared connection."""

import asyncio
import sys
import threading

import pytest
from pydantic import BaseModel

from nyansqlite import AdmissionTimeoutError, NyanSQLiteAIO, NyanSQLiteError


class Entry(BaseModel):
    id: int


@pytest.fixture(params=["apsw", "sqlite3"])
def backend(request, monkeypatch):
    if request.param == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


@pytest.mark.parametrize("limit", [True, False, 0, -1, 1.5, "2"])
def test_invalid_max_pending_operations(limit, tmp_path):
    path = tmp_path / "invalid.db"
    with pytest.raises(ValueError, match="max_pending_operations"):
        NyanSQLiteAIO(str(path), max_pending_operations=limit)
    assert not path.exists()


@pytest.mark.parametrize("seconds", [True, False, -0.1, "2", float("inf"), float("nan"), 10**400])
def test_invalid_admission_timeout(seconds):
    with pytest.raises(ValueError, match="admission_timeout"):
        NyanSQLiteAIO(max_pending_operations=1, admission_timeout=seconds)


def test_admission_timeout_requires_a_bound():
    with pytest.raises(ValueError, match="requires max_pending_operations"):
        NyanSQLiteAIO(admission_timeout=1)


async def test_default_is_unbounded_and_stats_are_detached():
    async with NyanSQLiteAIO() as db:
        stats = db.get_admission_stats()
        assert stats == {
            "max_pending_operations": None, "admission_timeout": None,
            "waiting": 0, "active": 0, "admitted": 0, "timed_out": 0,
            "cancelled_waiting": 0, "cancelled_active": 0,
        }
        stats["active"] = -1
        async with db.atomic():
            reader = asyncio.create_task(db.execute_raw("SELECT 1 AS n"))
            await asyncio.sleep(0)
            assert db.get_admission_stats()["active"] == 2
            assert db.get_admission_stats()["waiting"] == 0
        assert await asyncio.wait_for(reader, 2) == [{"n": 1}]
    assert db.get_admission_stats()["active"] == 0
    assert db.get_admission_stats()["admitted"] == 2


@pytest.mark.parametrize("seconds", [0, 0.01])
async def test_timeout_precedes_submission_and_slot_reentry(backend, seconds):
    assert issubclass(AdmissionTimeoutError, TimeoutError)
    assert issubclass(AdmissionTimeoutError, NyanSQLiteError)
    async with NyanSQLiteAIO(max_pending_operations=1, admission_timeout=seconds) as db:
        assert db.backend == backend
        async with db.atomic():
            await db.register(Entry)
            async with db.atomic():
                await db.insert_many([Entry(id=1), Entry(id=2)])
            async with db.stream_query(Entry, page_size=1) as rows:
                assert [row.id async for row in rows] == [1, 2]
            async with db.stream_select(Entry, ["id"], page_size=1) as rows:
                first = await rows.__anext__()
                assert first == {"id": 1}
            assert await db.count(Entry) == 2
            # The parent owns the connection. A new task may not borrow that admission.
            with pytest.raises(AdmissionTimeoutError):
                await asyncio.create_task(db.execute_raw("SELECT 1"))
            assert db.get_admission_stats()["active"] == 1
            assert db.get_admission_stats()["admitted"] == 1
        async with db.atomic():
            with pytest.raises(AdmissionTimeoutError):
                await asyncio.create_task(db.insert(Entry(id=99)))
        stats = db.get_admission_stats()
        assert stats["waiting"] == stats["active"] == 0
        assert stats["timed_out"] == 2
        assert await db.count(Entry) == 2
        await db.insert(Entry(id=99))


async def test_cancel_before_and_at_handoff_keeps_next_request_live(backend):
    async with NyanSQLiteAIO(max_pending_operations=1, admission_timeout=5) as db:
        await db.register(Entry)
        async with db.atomic():
            queued = [asyncio.create_task(db.insert(Entry(id=i))) for i in range(4)]
            await asyncio.sleep(0)
            assert db.get_admission_stats()["waiting"] == 4
            queued[1].cancel()
            with pytest.raises(asyncio.CancelledError):
                await queued[1]
            assert db.get_admission_stats()["waiting"] == 3
        # The first slot was granted during __aexit__, before that task ran again.
        queued[0].cancel()
        outcomes = await asyncio.wait_for(asyncio.gather(*queued, return_exceptions=True), 3)
        assert all(isinstance(error, asyncio.CancelledError) for error in outcomes[:2])
        assert outcomes[2:] == [Entry(id=2), Entry(id=3)]
        stats = db.get_admission_stats()
        assert stats["waiting"] == stats["active"] == stats["timed_out"] == 0
        assert stats["cancelled_waiting"] == 2
        assert stats["admitted"] == 4
        assert await db.count(Entry) == 2


async def test_cancel_while_waiting_for_connection_releases_only_its_own_slot(backend):
    async with NyanSQLiteAIO(max_pending_operations=2, admission_timeout=0) as db:
        await db.register(Entry)
        async with db.atomic():
            first = asyncio.create_task(db.count(Entry))
            await asyncio.sleep(0)
            assert db.get_admission_stats()["active"] == 2
            with pytest.raises(AdmissionTimeoutError):
                await asyncio.create_task(db.insert(Entry(id=1)))
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            assert db.get_admission_stats()["active"] == 1
            second = asyncio.create_task(db.count(Entry))
            await asyncio.sleep(0)
            assert db.get_admission_stats()["active"] == 2
        assert await asyncio.wait_for(second, 2) == 0
        assert db.get_admission_stats()["cancelled_active"] == 1


async def test_cancelled_sql_keeps_slot_until_worker_returns(backend, monkeypatch):
    async with NyanSQLiteAIO(max_pending_operations=1, admission_timeout=0) as db:
        await db.register(Entry)
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        execute = db._conn.execute

        def pause(sql, params):
            loop.call_soon_threadsafe(started.set)
            if not release.wait(5):
                raise RuntimeError("gate expired")
            return execute(sql, params)

        with monkeypatch.context() as patch:
            patch.setattr(db._conn, "execute", pause)
            first = asyncio.create_task(db.execute_raw("INSERT INTO entry VALUES (?)", (1,)))
            try:
                await asyncio.wait_for(started.wait(), 3)
                for _ in range(2):
                    first.cancel()
                    await asyncio.sleep(0)
                assert not first.done()
                assert db.get_admission_stats()["active"] == 1
                with pytest.raises(AdmissionTimeoutError):
                    await db.insert(Entry(id=2))
            finally:
                release.set()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(first, 3)
        stats = db.get_admission_stats()
        assert stats["cancelled_active"] == 1
        assert stats["active"] == stats["waiting"] == 0
        assert await db.query(Entry) == [Entry(id=1)]
        await db.insert(Entry(id=2))


async def test_cancelled_atomic_rolls_back_before_reopening_admission(backend):
    async with NyanSQLiteAIO(max_pending_operations=1, admission_timeout=0) as db:
        await db.register(Entry)
        ready = asyncio.Event()

        async def transaction():
            async with db.atomic():
                await db.insert(Entry(id=7))
                ready.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(transaction())
        await asyncio.wait_for(ready.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 3)
        assert db.get_admission_stats()["cancelled_active"] == 1
        assert await db.count(Entry) == 0
        assert not db._conn.in_transaction()


async def test_close_ignores_admission_deadline_and_survives_cancellation(backend):
    db = NyanSQLiteAIO(max_pending_operations=1, admission_timeout=0)
    async with db.atomic():
        with pytest.raises(RuntimeError, match="Exit"):
            await db.close()
        close = asyncio.create_task(db.close())
        await asyncio.sleep(0)
        close.cancel()
        # The cancelled caller can unwind the transaction. The actual close task
        # remains blocked on the owner until it finishes.
        done, _ = await asyncio.wait([close], timeout=1)
        assert close in done and close.cancelled()
        assert not db._close_task.done()
        with pytest.raises(RuntimeError, match="closing"):
            await asyncio.create_task(db.execute_raw("SELECT 1"))
        # The owner still has access, including COMMIT, while shutdown waits.
        assert await db.execute_raw("SELECT 1 AS n") == [{"n": 1}]
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(close, 3)
    assert db.get_admission_stats()["timed_out"] == 0
    await db.close()
    with pytest.raises(RuntimeError, match="closed"):
        await db.execute_raw("SELECT 1")


async def test_close_does_not_overtake_pending_operations(backend):
    db = NyanSQLiteAIO(max_pending_operations=1)
    async with db.atomic():
        reader = asyncio.create_task(db.execute_raw("SELECT 42 AS answer"))
        close = asyncio.create_task(db.close())
        await asyncio.sleep(0)
        assert db.get_admission_stats()["waiting"] == 1
    assert await asyncio.wait_for(reader, 3) == [{"answer": 42}]
    await asyncio.wait_for(close, 3)
    assert db.get_admission_stats()["waiting"] == db.get_admission_stats()["active"] == 0


async def test_delayed_timer_does_not_grant_an_expired_request(monkeypatch):
    from nyansqlite._admission import Admission

    gate = Admission(1, 60)
    loop = asyncio.get_running_loop()
    async with gate.slot():
        task = asyncio.create_task(gate.slot().__aenter__())
        await asyncio.sleep(0)
        assert gate.stats()["waiting"] == 1
        # Advance the clock without allowing the timer callback to run yet.
        advanced = loop.time() + 61
        monkeypatch.setattr(loop, "time", lambda: advanced)
    with pytest.raises(AdmissionTimeoutError):
        await task
    assert gate.stats()["timed_out"] == 1
    assert gate.stats()["active"] == 0
