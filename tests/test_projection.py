import sys
from datetime import date
from typing import Optional

import pytest
from pydantic import BaseModel

from nyansqlite import NyanSQLite, NyanSQLiteAIO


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
