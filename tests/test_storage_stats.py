import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from nyansqlite import MigrationPlan, MigrationStep, NyanSQLite, NyanSQLiteAIO


class Note(BaseModel):
    id: int
    payload: str


@pytest.fixture(params=["default", "sqlite3"])
def driver(request, monkeypatch):
    if request.param == "sqlite3":
        monkeypatch.setitem(sys.modules, "apsw", None)


def test_memory_and_outer_transaction(driver):
    with NyanSQLite() as db:
        db.register(Note)
        with pytest.raises(KeyError) as missing:
            with db.atomic():
                db.insert(Note(id=1, payload="a" * 65536))
                stats = db.get_storage_stats()
                assert stats["journal_mode"] == "memory"
                for metric in ("database_bytes", "wal_bytes", "shm_bytes", "filesystem_free_bytes"):
                    assert stats[metric] is None
                assert stats["logical_bytes"] > 65536
                db.get_many(Note, [1, 2], require_all=True)
        assert missing.value.args == (2,)
        assert db.query(Note) == []


@pytest.mark.parametrize("wal", [True, False])
def test_main_file_and_reusable_pages(driver, wal, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "notes.db"
    with NyanSQLite("notes.db", wal=wal) as db:
        db.register(Note)
        db.insert_many([Note(id=i, payload="n" * 4096) for i in range(100)])
        db._conn.execute("ATTACH ':memory:' AS second")
        db._conn.execute('DELETE FROM "note"')
        monkeypatch.chdir(tmp_path.parent)
        size = path.stat().st_size
        wal_length = Path(str(path) + "-wal").stat().st_size if wal else 0
        stats = db.get_storage_stats()
        assert stats["database_bytes"] == size == path.stat().st_size
        assert stats["wal_bytes"] == wal_length
        assert stats["shm_bytes"] >= 0
        assert stats["journal_mode"] == ("wal" if wal else "delete")
        assert stats["filesystem_free_bytes"] >= 0
        assert 0 < stats["freelist_count"] < stats["page_count"]
        assert stats["logical_bytes"] == stats["page_size"] * stats["page_count"]
        assert stats["reusable_bytes"] == stats["page_size"] * stats["freelist_count"]
        assert not db._conn.in_transaction()
        assert not db.plan_migration(Note).requires_rebuild
        assert str(path) not in repr(stats)


def test_free_space_unknown_is_not_zero(tmp_path, monkeypatch):
    def unavailable(_):
        raise PermissionError

    with NyanSQLite(str(tmp_path / "test.db")) as db:
        monkeypatch.setattr("nyansqlite._storage.shutil.disk_usage", unavailable)
        assert db.get_storage_stats()["filesystem_free_bytes"] is None


@pytest.mark.parametrize("kind", ["rebuild_table", "rebuild_fts", "add_column", "rename_column"])
def test_plan_rebuild_is_independent_of_destructiveness(kind):
    plan = MigrationPlan("test", steps=(MigrationStep(kind, "test", ()),))
    assert plan.requires_rebuild is kind.startswith("rebuild_")
    assert not plan.has_destructive
    assert not MigrationPlan("test", blocked=("manual",)).requires_rebuild


@pytest.mark.asyncio
async def test_async_observation_inside_atomic_with_one_slot(driver, tmp_path):
    async with NyanSQLiteAIO(
        str(tmp_path / "test.db"), max_pending_operations=1, admission_timeout=0, busy_timeout_ms=20
    ) as db:
        await db.register(Note)
        async with db.atomic():
            before = db.get_admission_stats()["admitted"]
            assert (await db.get_storage_stats())["page_count"] > 0
            assert db.get_admission_stats()["admitted"] == before
        assert db.get_admission_stats()["active"] == 0
