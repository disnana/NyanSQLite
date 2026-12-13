"""Public registration and migration invariants for both drivers and clients."""
import asyncio
import inspect
import sqlite3
import sys
import threading
from typing import Annotated, Optional

import pytest
from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from nyansqlite import (
    CompositeIndex,
    Indexed,
    MigrationError,
    NyanSQLite,
    NyanSQLiteAIO,
    QueryValidationError,
    SchemaMismatchError,
    Searchable,
    UniqueIndexed,
)


@pytest.fixture(params=["apsw", "sqlite3"])
def backend(request, monkeypatch):
    if request.param == "apsw":
        pytest.importorskip("apsw")
    else:
        monkeypatch.setitem(sys.modules, "apsw", None)
    return request.param


@pytest.fixture(params=[NyanSQLite, NyanSQLiteAIO])
async def db(request, tmp_path, backend):
    client = request.param(str(tmp_path / "data.db"))
    try:
        assert client.backend == backend
        yield client
    finally:
        await resolve(client.close())


async def resolve(result):
    return await result if inspect.isawaitable(result) else result


@pytest.mark.parametrize("existing", [False, True])
async def test_ordinary_fts_names_are_protected(db, existing):
    sibling = create_model("AuditFts", id=(int, ...), note=(str, ...))
    main = create_model("Audit", id=(int, ...))
    if existing:
        await resolve(db.register(main))
    await resolve(db.register(sibling))
    await resolve(db.insert(sibling(id=1, note="keep")))
    plan = await resolve(db.plan_migration(main))
    assert plan.blocked
    with pytest.raises(MigrationError):
        await resolve(db.register(main, on_mismatch="migrate", allow_destructive=True))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.register(main))
    assert await resolve(db.get(sibling, id=1)) == sibling(id=1, note="keep")


@pytest.mark.parametrize("change", ["foreign_table", "foreign_trigger", "missing_trigger"])
async def test_only_owned_fts_tables_and_triggers_can_be_removed(db, change):
    if not any(x["name"] == "fts5" for x in await resolve(db.execute_raw("PRAGMA module_list"))):
        pytest.skip("SQLite lacks FTS5")
    original = create_model("Page", id=(int, ...), title=(Searchable[str], ...))
    plain = create_model("Page", id=(int, ...), title=(str, ...))
    await resolve(db.register(original))
    if change == "foreign_table":
        await resolve(db.execute_raw("DROP TABLE page_fts"))
        await resolve(db.execute_raw("CREATE VIRTUAL TABLE page_fts USING fts5(title, content='other')"))
    else:
        await resolve(db.execute_raw("DROP TRIGGER page_fts_ai"))
        if change == "foreign_trigger":
            await resolve(db.execute_raw("CREATE TRIGGER page_fts_ai AFTER INSERT ON page BEGIN SELECT 1; END"))
    objects = "SELECT name,sql FROM sqlite_master ORDER BY name"
    before = await resolve(db.execute_raw(objects))
    with pytest.raises(MigrationError):
        await resolve(db.migrate(plain, allow_destructive=True))
    assert await resolve(db.execute_raw(objects)) == before


@pytest.mark.parametrize("schema", ["", "TEMP"])
async def test_existing_rebuild_table_is_never_dropped(db, schema):
    await resolve(db.execute_raw("CREATE TABLE record(id INTEGER PRIMARY KEY)"))
    await resolve(db.execute_raw(f"CREATE {schema} TABLE record__nyan_new(x)"))
    await resolve(db.execute_raw("INSERT INTO record__nyan_new VALUES (42)"))
    model = create_model("Record", id=(int, ...), extra=(int, ...))
    with pytest.raises(MigrationError):
        await resolve(db.migrate(model))
    assert await resolve(db.execute_raw("SELECT x FROM record__nyan_new")) == [{"x": 42}]


async def test_rebuild_preserves_keys_and_ignores_inactive_fill(db):
    before = create_model("Bill", id=(int, ...), rowid=(Optional[int], ...))
    middle = create_model("Bill", id=(int, ...), rowid=(Optional[int], ...), tier=(str, ...))
    after = create_model("Bill", id=(int, ...), rowid=(Optional[int], ...), tier=(str, ...), score=(int, ...))
    keys = [-(2**63), *range(1001), 2**63 - 1]
    items = [before(id=n, rowid=None if n < 0 else 1) for n in keys]
    with NyanSQLite(db._conn.path) as writer:
        writer.register(before)
        writer.insert_many(items)
    await resolve(db.migrate(middle, fill={"tier": "free"}))
    await resolve(db.execute_raw("UPDATE bill SET tier='pro' WHERE id=1"))
    await resolve(db.migrate(after, fill={"tier": lambda _: pytest.fail("inactive fill"), "score": 10}))
    await resolve(db.register(after))
    result = await resolve(db.query(after, order_by="id"))
    assert [x.id for x in result] == keys
    assert [x.rowid for x in result] == [x.rowid for x in items]
    assert [x.id for x in result if x.tier == "pro"] == [1]
    assert all(x.score == 10 for x in result)


@pytest.mark.parametrize("fill", [True, False])
async def test_no_integer_pk_preserves_hidden_and_explicit_rowid(db, fill):
    await resolve(db.execute_raw("CREATE TABLE note(rowid INTEGER, txt TEXT NOT NULL)"))
    await resolve(db.execute_raw("INSERT INTO note(oid,rowid,txt) VALUES (-10,NULL,'a'),(20,1,'b')"))
    model = create_model("Note", rowid=(Optional[int], ...), txt=(Optional[str], ...), score=(int, 10))
    await resolve(db.migrate(model, fill={"score": 10} if fill else None))
    assert await resolve(db.execute_raw("SELECT oid AS physical, rowid FROM note ORDER BY oid")) == [
        {"physical": -10, "rowid": None}, {"physical": 20, "rowid": 1},
    ]


@pytest.mark.parametrize("composite", [False, True])
@pytest.mark.parametrize("unique", [False, True])
async def test_index_change_requires_review(db, composite, unique):
    def model(flag):
        annotation = str if composite else (UniqueIndexed[str] if flag else Indexed[str])
        cls = create_model("Member", id=(int, ...), name=(annotation, ...), team=(str, ...))
        if composite:
            cls.__nyan_indexes__ = [CompositeIndex("name", "team", unique=flag)]
        return cls

    old = model(unique)
    new = model(not unique)
    with NyanSQLite(db._conn.path) as writer:
        writer.register(old)
        writer.insert(old(id=1, name="x", team="red"))
    plan = await resolve(db.plan_migration(new))
    assert plan.blocked and "idx_member" in plan.blocked[0]
    with pytest.raises(MigrationError):
        await resolve(db.register(new, on_mismatch="migrate", allow_destructive=True))
    with pytest.raises(SchemaMismatchError):
        await resolve(db.register(new))
    await resolve(db.register(old))
    assert await resolve(db.count(old)) == 1


@pytest.mark.parametrize("definition", [
    "ON member(team, name)", "ON member(name, team) WHERE id>1", "ON member(name DESC, team)",
    "ON member(name COLLATE NOCASE, team)", "ON other(name, team)",
])
async def test_index_identity_includes_table_and_order(db, definition):
    await resolve(db.execute_raw("CREATE TABLE member(id INTEGER PRIMARY KEY,name TEXT NOT NULL,team TEXT NOT NULL)"))
    await resolve(db.execute_raw("CREATE TABLE other(name,team)"))
    await resolve(db.execute_raw(f"CREATE INDEX idx_member_name_team {definition}"))
    member = create_model("Member", id=(int, ...), name=(str, ...), team=(str, ...))
    member.__nyan_indexes__ = [CompositeIndex("name", "team")]
    with pytest.raises(SchemaMismatchError):
        await resolve(db.register(member))
    assert (await resolve(db.plan_migration(member))).blocked


async def test_failed_registration_reverts_migration_and_preserves_backup(db, tmp_path):
    await resolve(db.execute_raw("CREATE TABLE member(id INTEGER PRIMARY KEY)"))
    await resolve(db.execute_raw("INSERT INTO member VALUES (1),(2)"))
    model = create_model("Member", id=(int, ...), code=(UniqueIndexed[int], 0))
    error = pytest.importorskip("apsw").ConstraintError if db.backend == "apsw" else sqlite3.IntegrityError
    target = tmp_path / "backup.db"
    with pytest.raises(error):
        await resolve(db.register(model, on_mismatch="migrate", backup=target))
    assert not db.registered_models()
    assert target.is_file()
    for path in (target, db._conn.path):
        with sqlite3.connect(path) as raw:
            assert raw.execute("SELECT * FROM member ORDER BY id").fetchall() == [(1,), (2,)]


async def test_nested_annotations_preserve_affinity_and_markers(db):
    class Price(BaseModel):
        id: int
        amount: Optional[Annotated[int, Field(ge=0)]]
        code: Optional[UniqueIndexed[int]]

    await resolve(db.register(Price))
    await resolve(db.insert_many([Price(id=1, amount=2, code=None), Price(id=2, amount=12, code=1)]))
    assert await resolve(db.select(Price, ["amount"], amount__gt=3)) == [{"amount": 12}]
    error = pytest.importorskip("apsw").ConstraintError if db.backend == "apsw" else sqlite3.IntegrityError
    with pytest.raises(error):
        await resolve(db.insert(Price(id=3, amount=2, code=1)))


async def test_updates_store_normalized_values_or_reject_different_results(db):
    class Flag(BaseModel):
        model_config = ConfigDict(extra="forbid")
        id: int
        active: bool
        score: int

        @model_validator(mode="after")
        def per_row(self):
            if self.score < 0:
                self.score = self.id
            return self

    await resolve(db.register(Flag))
    await resolve(db.insert_many([Flag(id=i, active=True, score=0) for i in (1, 2)]))
    n = await resolve(db.update(Flag, where={}, active="false"))
    assert n == 2 and await resolve(db.count(Flag, active=False)) == 2
    assert await resolve(db.select(Flag, ["active"])) == [{"active": False}, {"active": False}]
    with pytest.raises(QueryValidationError):
        await resolve(db.update(Flag, where={}, score=-1))
    assert await resolve(db.count(Flag, score=0)) == 2


async def test_cancelled_registration_publishes_only_committed_metadata(backend, monkeypatch):
    model = create_model("Record", id=(int, ...))
    async with NyanSQLiteAIO() as client:
        loop = asyncio.get_running_loop()
        ready = asyncio.Event()
        finish = threading.Event()
        raw = client._conn._raw

        def pause(sql, params=()):
            if sql == "COMMIT":
                loop.call_soon_threadsafe(ready.set)
                if not finish.wait(5):
                    raise TimeoutError
            return raw(sql, params)

        monkeypatch.setattr(client._conn, "_raw", pause)
        task = asyncio.create_task(client.register(model))
        try:
            await asyncio.wait_for(ready.wait(), timeout=3)
            task.cancel()
            await asyncio.sleep(0)
        finally:
            finish.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert client.registered_models() == ["Record"]
        assert await client.count(model) == 0


@pytest.mark.parametrize("failure", ["count", "keys"])
async def test_rebuild_checks_identity_before_swapping(db, monkeypatch, failure):
    await resolve(db.execute_raw("CREATE TABLE entry(id INTEGER PRIMARY KEY)"))
    await resolve(db.execute_raw("INSERT INTO entry VALUES (-1), (1)"))
    model = create_model("Entry", id=(int, ...), score=(int, ...))
    executemany = db._conn.executemany

    def incorrect_copy(sql, records):
        rows = list(records)
        if failure == "keys":
            rows[0] = (42, 10)
        else:
            rows.pop()
        executemany(sql, rows)

    monkeypatch.setattr(db._conn, "executemany", incorrect_copy)
    with pytest.raises(MigrationError, match=f"{failure} changed"):
        await resolve(db.migrate(model, fill={"score": 10}))
    assert await resolve(db.execute_raw("SELECT * FROM entry ORDER BY id")) == [{"id": -1}, {"id": 1}]


@pytest.mark.parametrize("target", ["Parent", "Child"])
async def test_foreign_key_rebuild_requires_manual_migration(db, target):
    await resolve(db.execute_raw("CREATE TABLE parent(id INTEGER PRIMARY KEY)"))
    await resolve(db.execute_raw(
        "CREATE TABLE child(id INTEGER PRIMARY KEY, ref INTEGER NOT NULL REFERENCES parent(id) ON DELETE CASCADE)"
    ))
    await resolve(db.execute_raw("INSERT INTO parent VALUES(1)"))
    await resolve(db.execute_raw("INSERT INTO child VALUES(2,1)"))
    fields = {"ref": (int, ...)} if target == "Child" else {}
    model = create_model(target, id=(int, ...), score=(int, ...), **fields)
    plan = await resolve(db.plan_migration(model, fill={"score": 10}))
    assert plan.blocked
    with pytest.raises(MigrationError, match="foreign key"):
        await resolve(db.register(model, on_mismatch="migrate", fill={"score": 10}))
    assert await resolve(db.execute_raw("SELECT * FROM child")) == [{"id": 2, "ref": 1}]
    assert await resolve(db.execute_raw("SELECT * FROM parent")) == [{"id": 1}]


async def test_virtual_table_is_not_an_ordinary_model_migration_target(db):
    if not any(x["name"] == "fts5" for x in await resolve(db.execute_raw("PRAGMA module_list"))):
        pytest.skip("SQLite lacks FTS5")
    await resolve(db.execute_raw("CREATE VIRTUAL TABLE note_fts USING fts5(txt)"))
    await resolve(db.execute_raw("INSERT INTO note_fts(txt) VALUES('keep')"))
    sibling = create_model("NoteFts", txt=(str, ...))
    with pytest.raises(MigrationError):
        await resolve(db.migrate(sibling, allow_destructive=True))
    assert await resolve(db.execute_raw("SELECT txt FROM note_fts")) == [{"txt": "keep"}]


async def test_optional_searchable_annotation_and_reopen(db):
    if not any(x["name"] == "fts5" for x in await resolve(db.execute_raw("PRAGMA module_list"))):
        pytest.skip("SQLite lacks FTS5")
    model = create_model("Document", id=(int, ...), name=(Optional[Searchable[str]], None))
    await resolve(db.register(model))
    await resolve(db.insert_many([model(id=1), model(id=2, name="search phrase")]))
    with NyanSQLite(db._conn.path) as reader:
        reader.register(model)
        assert reader.search(model, "phrase") == [model(id=2, name="search phrase")]


@pytest.mark.parametrize("feature", ["generated", "trigger", "temporary_trigger"])
async def test_rebuild_keeps_external_generated_columns_and_triggers(db, feature):
    if feature == "generated":
        await resolve(db.execute_raw("CREATE TABLE bill(id INTEGER PRIMARY KEY, doubled INTEGER AS (id*2))"))
    else:
        await resolve(db.execute_raw("CREATE TABLE bill(id INTEGER PRIMARY KEY)"))
        kind = "TEMP" if feature == "temporary_trigger" else ""
        await resolve(db.execute_raw(f"CREATE {kind} TRIGGER log AFTER INSERT ON bill BEGIN SELECT 1; END"))
    await resolve(db.execute_raw("INSERT INTO bill(id) VALUES (1)"))
    before = await resolve(db.execute_raw("SELECT * FROM bill"))
    model = create_model("Bill", id=(int, ...), score=(int, ...))
    with pytest.raises(MigrationError, match="generated|trigger"):
        await resolve(db.migrate(model, fill={"score": 10}))
    assert await resolve(db.execute_raw("SELECT * FROM bill")) == before
    if feature != "generated":
        triggers = "SELECT name FROM sqlite_master UNION ALL SELECT name FROM sqlite_temp_master"
        assert {"name": "log"} in await resolve(db.execute_raw(triggers))


@pytest.mark.parametrize("constraint", [True, False], ids=["sql-unique", "custom-index"])
async def test_rebuild_blocks_indexes_outside_the_model(db, constraint):
    suffix = " UNIQUE" if constraint else ""
    await resolve(db.execute_raw(f"CREATE TABLE member(id INTEGER PRIMARY KEY, name TEXT NOT NULL{suffix})"))
    if not constraint:
        await resolve(db.execute_raw("CREATE INDEX custom_member ON member(name) WHERE id > 0"))
    await resolve(db.execute_raw("INSERT INTO member VALUES(1,'keep')"))
    model = create_model("Member", id=(int, ...), name=(str, ...), score=(int, ...))
    before = await resolve(db.execute_raw("PRAGMA index_list(member)"))
    assert (await resolve(db.plan_migration(model, fill={"score": 10}))).blocked
    for method, options in [(db.migrate, {}), (db.register, {"on_mismatch": "migrate"})]:
        with pytest.raises(MigrationError, match="index|UNIQUE"):
            await resolve(method(model, fill={"score": 10}, allow_destructive=True, **options))
    assert await resolve(db.execute_raw("PRAGMA index_list(member)")) == before
    assert await resolve(db.execute_raw("SELECT * FROM member")) == [{"id": 1, "name": "keep"}]


async def test_standalone_rebuild_restores_model_indexes_before_registration(db):
    old = create_model("Member", id=(int, ...), name=(UniqueIndexed[str], ...))
    model = create_model("Member", id=(int, ...), name=(UniqueIndexed[str], ...), score=(int, ...))
    with NyanSQLite(db._conn.path) as writer:
        writer.register(old)
        writer.insert(old(id=1, name="keep"))
    await resolve(db.migrate(model, fill={"score": 10}))
    error = pytest.importorskip("apsw").ConstraintError if db.backend == "apsw" else sqlite3.IntegrityError
    with pytest.raises(error):
        await resolve(db.execute_raw("INSERT INTO member VALUES(2, 'keep', 20)"))
    await resolve(db.register(model))
    assert await resolve(db.count(model)) == 1
