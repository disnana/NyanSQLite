"""The public read contract is shared by both drivers and both APIs."""

import asyncio
import inspect
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from datetime import date
from typing import Optional, get_type_hints

import pytest
from pydantic import AliasChoices, BaseModel, Field, ValidationError, field_validator

from nyansqlite import (
    CompositeIndex,
    FieldNotFoundError,
    NyanSQLite,
    NyanSQLiteAIO,
    QueryValidationError,
    SchemaMismatchError,
)


class Invoice(BaseModel):
    __nyan_indexes__ = [CompositeIndex("tenant", "at_us", "id")]
    id: int
    tenant: str
    at_us: int
    cents: Optional[int]
    rate: float = 1.5
    sent: bool = True
    limit: int = 4
    posted: date = date(2026, 1, 1)
    payload: dict[str, int] = Field(default_factory=dict)


class Summary(BaseModel):
    id: int
    total: Optional[int] = Field(alias="cents")
    day: date = Field(validation_alias="posted")
    note: str = "new"


class Label(BaseModel):
    __nyan_primary_key__ = "name"
    name: str


class BinaryKey(BaseModel):
    id: bytes


class Transformed(BaseModel):
    id: int

    @field_validator("id")
    @classmethod
    def increment(cls, value):
        return value + 1


def test_read_signatures_are_introspectable_on_supported_python_versions():
    for method in ("select_as", "aggregate", "get_many", "page_after"):
        sync, aio = getattr(NyanSQLite, method), getattr(NyanSQLiteAIO, method)
        assert inspect.signature(sync) == inspect.signature(aio)
        assert "return" in get_type_hints(sync) and "return" in get_type_hints(aio)


async def resolve(value):
    return await value if inspect.isawaitable(value) else value


@pytest.fixture(params=["apsw", "sqlite3"])
def backend(request, monkeypatch):
    if request.param == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


@pytest.fixture(params=[NyanSQLite, NyanSQLiteAIO])
async def db(request, backend, tmp_path):
    database = request.param(str(tmp_path / "reads.db"), strict_deserialization=True)
    try:
        assert database.backend == backend
        await resolve(database.register(Invoice))
        await resolve(database.insert_many([
            Invoice(id=i, tenant=tenant, at_us=at_us, cents=cents, payload={"i": i})
            for i, tenant, at_us, cents in (
                (3, "a", 42, 30), (2, "a", 42, None), (1, "a", 42, -10),
                (-5, "a", 45, 40), (8, "b", 41, 70), (7, "a", 45, 50),
            )
        ]))
        yield database
    finally:
        await resolve(database.close())


async def test_select_as_alias_default_decoding_and_unselected_invalid_field(db):
    await resolve(db.execute_raw("UPDATE invoice SET payload='broken'"))
    result = await resolve(db.select_as(
        Invoice, Summary, order_by="id", where={"limit": 4, "tenant": "a"}, limit=2, offset=1,
    ))
    assert [row.model_dump() for row in result] == [
        {"id": 1, "total": -10, "day": date(2026, 1, 1), "note": "new"},
        {"id": 2, "total": None, "day": date(2026, 1, 1), "note": "new"},
    ]
    assert await resolve(db.select_as(Invoice, Summary, where={"tenant": "a' or 1=1 --"})) == []

    class Defaults(BaseModel):
        missing: str = "default"

    assert await resolve(db.select_as(Invoice, Defaults, limit=1)) == [Defaults()]

    class AllowNames(BaseModel):
        model_config = {"populate_by_name": True}
        id: int = Field(alias="other_id")

    by_name = await resolve(db.select_as(Invoice, AllowNames, order_by="id", limit=1))
    assert by_name[0].id == -5

    class CustomAlias(BaseModel):
        result: int = Field(validation_alias=AliasChoices("missing", "id"))

    with pytest.raises(QueryValidationError):
        await resolve(db.select_as(Invoice, CustomAlias))
    one = await resolve(db.select_as(Invoice, CustomAlias, fields=["id"], order_by="id", desc=True, limit=1))
    assert one[0].result == 8


async def test_select_as_fails_the_whole_call_with_row_indices(db):
    class Positive(BaseModel):
        id: int = Field(gt=1)

    with pytest.raises(ValidationError) as caught:
        await resolve(db.select_as(Invoice, Positive, order_by="id"))
    assert [e["loc"] for e in caught.value.errors()] == [(0, "id"), (1, "id")]

    class Unknown(BaseModel):
        new_field: str

    with pytest.raises(FieldNotFoundError):
        await resolve(db.select_as(Invoice, Unknown))
    with pytest.raises(ValidationError):
        await resolve(db.select_as(Invoice, Summary, fields=["id"]))
    with pytest.raises(QueryValidationError):
        await resolve(db.select_as(Invoice, dict))


async def test_aggregate_nullable_filtered_single_statement_and_invalid_storage(db, monkeypatch):
    original = db._conn.execute_rows
    statements = []

    def capture(sql, params):
        statements.append((sql, params))
        return original(sql, params)

    monkeypatch.setattr(db._conn, "execute_rows", capture)
    result = await resolve(db.aggregate(Invoice, "cents", where={"tenant": "a", "limit": 4}))
    assert result == {"count": 4, "sum": 110, "min": -10, "max": 50}
    assert len(statements) == 1 and set(statements[0][1]) == {"a", 4}
    for where in ({"tenant": "missing"}, {"cents__is_null": True}):
        assert await resolve(db.aggregate(Invoice, "cents", where=where)) == {
            "count": 0, "sum": None, "min": None, "max": None,
        }
    floats = await resolve(db.aggregate(Invoice, "rate", functions=["sum", "count"]))
    assert list(floats.items()) == [("sum", 9.0), ("count", 6)]
    await resolve(db.execute_raw("UPDATE invoice SET cents='text' WHERE tenant='b'"))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.aggregate(Invoice, "cents"))
    assert await resolve(db.aggregate(Invoice, "cents", where={"tenant": "a"})) == result


async def test_aggregate_overflow_and_argument_guards(db):
    await resolve(db.execute_raw("UPDATE invoice SET cents=9223372036854775807"))
    error = sqlite3.OperationalError if db.backend == "sqlite3" else sys.modules["apsw"].SQLError
    with pytest.raises(error, match="overflow"):
        await resolve(db.aggregate(Invoice, "cents"))
    assert await resolve(db.aggregate(Invoice, "cents", functions=("count",))) == {"count": 6}
    for column in ("tenant", "posted", "payload", "sent"):
        with pytest.raises(QueryValidationError):
            await resolve(db.aggregate(Invoice, column))
    for functions in ([], ["avg"], ("min", "min"), "sum", [42], ["count(*)"]):
        with pytest.raises(QueryValidationError):
            await resolve(db.aggregate(Invoice, "cents", functions=functions))


async def test_get_many_order_gaps_duplicates_and_explicit_keys(db):
    keys = (2, 99, 2, -5, 4, 7)
    items = await resolve(db.get_many(Invoice, keys, chunk_size=2))
    assert [item.id if item else None for item in items] == [2, None, 2, -5, None, 7]
    assert items[0] is items[2]
    with pytest.raises(KeyError) as caught:
        await resolve(db.get_many(Invoice, keys, require_all=True, chunk_size=1))
    assert caught.value.args == (99,)
    await resolve(db.execute_raw("UPDATE invoice SET payload='invalid' WHERE id=2"))
    with pytest.raises(KeyError) as caught:
        await resolve(db.get_many(Invoice, keys, require_all=True))
    assert caught.value.args == (99,)
    assert await resolve(db.get_many(Invoice, [])) == []
    assert await resolve(db.get_many(Invoice, [91, 92])) == [None, None]
    for model, key, other in ((Label, "a'b", "A'B"), (BinaryKey, b"\x00", b"")):
        await resolve(db.register(model))
        item = Label(name=key) if model is Label else BinaryKey(id=key)
        await resolve(db.insert(item))
        assert await resolve(db.get_many(model, [other, key])) == [None, item]
        with pytest.raises(QueryValidationError):
            await resolve(db.get_many(model, [1]))


async def test_get_many_snapshot_and_budget(db, monkeypatch):
    driver = db._conn._conn
    if db.backend == "apsw":
        driver.limit(sys.modules["apsw"].SQLITE_LIMIT_VARIABLE_NUMBER, 2)
    elif hasattr(driver, "setlimit"):
        driver.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 2)
    else:
        monkeypatch.setattr(db._conn, "variable_limit", lambda: 2)
    execute = db._conn.execute_rows
    chunks = []

    def read(sql, params):
        result = execute(sql, params)
        chunks.append(params)
        if len(chunks) == 1:
            with NyanSQLite(db._conn.path) as writer:
                writer.execute_raw("UPDATE invoice SET cents = 777 WHERE id = 3")
        return result

    monkeypatch.setattr(db._conn, "execute_rows", read)
    batch = await resolve(db.get_many(Invoice, [1, 2, 1, 3, -5, 7], chunk_size=100))
    assert chunks == [(1, 2), (3, -5), (7,)]
    assert batch[3].cents == 30
    assert (await resolve(db.get_many(Invoice, [3])))[0].cents == 777
    with pytest.raises(QueryValidationError):
        await resolve(db.aggregate(Invoice, "cents", where={"id__in": [1, 2, 3]}))
    with pytest.raises(QueryValidationError):
        await resolve(db.select_as(Invoice, Summary, where={"id": 2}, limit=1, offset=1))
    with pytest.raises(QueryValidationError):
        await resolve(db.page_after(Invoice, order_by=["at_us", "id"], after=(42, 1)))
    assert not db._conn.in_transaction()


async def test_get_many_handles_invalid_keys_and_zero_budget(db, monkeypatch):
    for keys in ("1", [True], [None], [1.5], ["2"], [2**63], [-(2**63) - 1], [[]]):
        with pytest.raises(QueryValidationError):
            await resolve(db.get_many(Invoice, keys))
    for options in ({"require_all": 1}, {"chunk_size": 0}, {"chunk_size": True}, {"chunk_size": 0.5}):
        with pytest.raises(QueryValidationError):
            await resolve(db.get_many(Invoice, [], **options))
    monkeypatch.setattr(db._conn, "variable_limit", lambda: 0)
    with pytest.raises(QueryValidationError):
        await resolve(db.get_many(Invoice, [1]))


@pytest.mark.parametrize("desc", [False, True])
async def test_page_after_ties_hidden_columns_and_terminal_page(db, desc):
    await resolve(db.execute_raw("PRAGMA short_column_names = OFF"))
    await resolve(db.execute_raw("PRAGMA full_column_names = ON"))
    opts = {"where": {"tenant": "a", "limit": 4}, "order_by": ("at_us", "id"), "limit": 2, "desc": desc}
    expected = [(42, 1), (42, 2), (42, 3), (45, -5), (45, 7)]
    if desc:
        expected.reverse()
    seen = []
    cursor = None
    for step in range(3):
        fields = ["payload"] if step == 1 else None
        page, cursor = await resolve(db.page_after(Invoice, after=cursor, fields=fields, **opts))
        if fields:
            assert all(list(item) == ["payload"] for item in page)
            seen.extend(item["payload"]["i"] for item in page)
        else:
            seen.extend(item.id for item in page)
        assert cursor == (expected[len(seen) - 1] if step < 2 else None)
    assert seen == [i for _, i in expected]

    page, cursor = await resolve(db.page_after(Invoice, order_by=["tenant", "id"], after=("a", 7), limit=1))
    assert [item.id for item in page] == [8] and cursor is None
    assert await resolve(db.page_after(Invoice, order_by=["id"], after=(8,))) == ([], None)


async def test_key_handling_uses_stored_values_before_validation(db):
    await resolve(db.register(Transformed))
    await resolve(db.execute_raw("INSERT INTO transformed VALUES (-9223372036854775808), (0), (1)"))
    items = await resolve(db.get_many(Transformed, [1, 0, 1]))
    assert [item.id for item in items] == [2, 1, 2]
    first, cursor = await resolve(db.page_after(Transformed, order_by=("id",), limit=2))
    assert cursor == (0,) and [item.id for item in first] == [-(2**63) + 1, 1]
    last, cursor = await resolve(db.page_after(Transformed, order_by=("id",), after=cursor))
    assert last[0].id == 2 and cursor is None


async def test_page_after_no_overread_or_validation_of_unrequested_columns(db):
    await resolve(db.execute_raw("UPDATE invoice SET payload='broken' WHERE id=1"))
    first, cursor = await resolve(db.page_after(Invoice, order_by=["id"], limit=1))
    assert first[0].id == -5 and cursor == (-5,)
    page, _ = await resolve(db.page_after(Invoice, order_by=["id"], after=cursor, fields=["sent"], limit=1))
    assert page == [{"sent": True}]


async def test_page_after_validates_order_cursor_and_replaced_table(db):
    for order in ([], ("id", "id"), "id", ("at_us",), ("sent", "id"), ("cents", "id"), ("rate", "id")):
        with pytest.raises(QueryValidationError):
            await resolve(db.page_after(Invoice, order_by=order))
    for cursor in (1, [1, 2], (), (1,), ("1", 2), (1, False), (1, 2**63), (None, 1)):
        with pytest.raises(QueryValidationError):
            await resolve(db.page_after(Invoice, order_by=["at_us", "id"], after=cursor))
    for limit in (0, 1025, True, 1.5):
        with pytest.raises(QueryValidationError):
            await resolve(db.page_after(Invoice, order_by=["id"], limit=limit))
    await resolve(db.execute_raw("DROP TABLE invoice"))
    await resolve(db.execute_raw("CREATE TABLE invoice(id INTEGER)"))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.page_after(Invoice, order_by=["id"]))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.get_many(Invoice, [1]))
    assert not db._conn.in_transaction()


async def test_page_after_rejects_null_key_in_inline_desc_primary_key(db):
    await resolve(db.execute_raw("CREATE TABLE transformed(id INTEGER PRIMARY KEY DESC)"))
    await resolve(db.execute_raw("INSERT INTO transformed VALUES (NULL), (1), (2)"))
    await resolve(db.register(Transformed))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.page_after(Transformed, order_by=["id"], after=(1,), desc=True))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.page_after(Transformed, order_by=["id"], limit=1))


async def test_new_reads_validate_where_fields_and_flags(db):
    for where in ("id = 1", {3: "id"}, {"id__nonexistent": 1}, {"id__is_null": 1}):
        with pytest.raises(QueryValidationError):
            await resolve(db.aggregate(Invoice, "id", where=where))
    for opts in ({"fields": []}, {"fields": ("id",)}, {"fields": ["id", "id"]}, {"desc": 1}):
        with pytest.raises(QueryValidationError):
            await resolve(db.select_as(Invoice, Summary, **opts))
        with pytest.raises(QueryValidationError):
            await resolve(db.page_after(Invoice, order_by=["id"], **opts))
    with pytest.raises(FieldNotFoundError):
        await resolve(db.aggregate(Invoice, "unknown"))
    with pytest.raises(FieldNotFoundError):
        await resolve(db.select_as(Invoice, Summary, where={"unknown__in": [1]}))
    with pytest.raises(FieldNotFoundError):
        await resolve(db.page_after(Invoice, order_by=["unknown", "id"]))


async def test_cancelled_multi_chunk_read_releases_snapshot_and_lock(backend, tmp_path, monkeypatch):
    async with NyanSQLiteAIO(str(tmp_path / "cancel.db")) as database:
        await database.register(Label)
        await database.insert(Label(name="a"))
        entered, proceed = threading.Event(), threading.Event()
        execute = database._conn.execute_rows

        def pause(sql, params):
            entered.set()
            assert proceed.wait(5)
            return execute(sql, params)

        monkeypatch.setattr(database._conn, "execute_rows", pause)
        task = asyncio.create_task(database.get_many(Label, ["a", "b"], chunk_size=1))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
        finally:
            proceed.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not database._conn.in_transaction()
        assert await database.get_many(Label, ["a"]) == [Label(name="a")]


@asynccontextmanager
async def transaction(db):
    if isinstance(db, NyanSQLite):
        with db.atomic():
            yield
    else:
        async with db.atomic():
            yield


async def test_page_after_observes_outer_snapshot_or_fresh_read(db):
    opts = {"order_by": ("id",), "where": {"tenant": "a"}}
    async with transaction(db):
        first, after = await resolve(db.page_after(Invoice, limit=2, **opts))
        assert [row.id for row in first] == [-5, 1] and after == (1,)
        with NyanSQLite(db._conn.path) as writer:
            writer.execute_raw("DELETE FROM invoice WHERE id=2")
        next_page, _ = await resolve(db.page_after(Invoice, after=after, **opts))
        assert [row.id for row in next_page] == [2, 3, 7]
        assert (await resolve(db.get_many(Invoice, [2])))[0].id == 2
        assert await resolve(db.aggregate(Invoice, "id", functions=["count"])) == {"count": 6}
    fresh, _ = await resolve(db.page_after(Invoice, after=after, **opts))
    assert [row.id for row in fresh] == [3, 7]
    assert await resolve(db.get_many(Invoice, [2])) == [None]
