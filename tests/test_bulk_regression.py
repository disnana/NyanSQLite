"""Bulk writes remain atomic and serialization stays off the async loop."""

import threading
from datetime import date, datetime
from typing import Any, Optional, Union

import pytest
from pydantic import BaseModel, Field, field_serializer, field_validator, model_serializer

from nyansqlite import NyanSQLite, NyanSQLiteAIO
from nyansqlite._types import compile_serializer, serialize_value


class BulkRecord(BaseModel):
    id: int
    data: dict[str, int]


class ValidatedRecord(BaseModel):
    id: int
    name: str

    @field_validator("name")
    @classmethod
    def normalize(cls, value: str) -> str:
        return value.upper()


def test_large_executemany_and_rollback():
    with NyanSQLite() as db:
        db.register(BulkRecord)
        records = [BulkRecord(id=i, data={"i": i}) for i in range(17000)]
        assert db.insert_many(records) == len(records)
        assert db.get(BulkRecord, id=16999) == records[-1]
        with pytest.raises(Exception):
            db.insert_many([BulkRecord(id=17000, data={"i": 1}), BulkRecord(id=0, data={"i": 2})])
        assert db.get(BulkRecord, id=17000) is None


def test_tuple_rows_respect_column_order_and_pydantic_validation():
    with NyanSQLite() as db:
        # Existing tables can have a different column order from the model.
        db.execute_raw('CREATE TABLE "validated_record" ("name" TEXT NOT NULL, "id" INTEGER PRIMARY KEY)')
        db.register(ValidatedRecord)
        db.execute_raw('INSERT INTO "validated_record" ("name", "id") VALUES (?, ?)', ("mixed", 1))
        assert db.query(ValidatedRecord) == [ValidatedRecord(id=1, name="MIXED")]


@pytest.mark.asyncio
async def test_async_bulk_serialization_on_worker_and_rollback():
    async with NyanSQLiteAIO() as db:
        await db.register(BulkRecord)
        loop_thread = threading.get_ident()
        observed = []
        meta = db._meta(BulkRecord)
        original = meta.encoders["data"]

        def track(value):
            observed.append(threading.get_ident())
            return original(value)

        meta.encoders["data"] = track
        assert await db.insert_many([BulkRecord(id=i, data={"i": i}) for i in range(100)]) == 100
        assert observed and all(t != loop_thread for t in observed)
        with pytest.raises(Exception):
            await db.insert_many([BulkRecord(id=100, data={"i": 100}), BulkRecord(id=0, data={"i": 0})])
        assert await db.get(BulkRecord, id=100) is None


class SerializedRecord(BaseModel):
    id: int
    name: str
    hidden: Optional[str] = Field(default=None, exclude=True)

    @field_serializer("name")
    def normalize_name(self, value: str) -> str:
        return value.upper()


def test_sync_bulk_respects_pydantic_serialization():
    with NyanSQLite() as db:
        db.register(SerializedRecord)
        db.insert(SerializedRecord(id=1, name="single", hidden="omit"))
        db.insert_many([SerializedRecord(id=2, name="bulk", hidden="omit")])
        assert db.execute_raw("SELECT name, hidden FROM serialized_record ORDER BY id") == [
            {"name": "SINGLE", "hidden": None},
            {"name": "BULK", "hidden": None},
        ]


async def test_async_bulk_respects_pydantic_serialization():
    async with NyanSQLiteAIO() as db:
        await db.register(SerializedRecord)
        await db.insert(SerializedRecord(id=1, name="single", hidden="omit"))
        await db.insert_many([SerializedRecord(id=2, name="bulk", hidden="omit")])
        assert await db.execute_raw("SELECT name, hidden FROM serialized_record ORDER BY id") == [
            {"name": "SINGLE", "hidden": None},
            {"name": "BULK", "hidden": None},
        ]


class VariableColumns(BaseModel):
    id: int
    data: Optional[str] = None

    @model_serializer(mode="wrap")
    def dump_record(self, serialize):
        record = serialize(self)
        if self.data is None:
            del record["data"]
        return record


def test_bulk_preserves_column_groups_and_rolls_back_across_groups():
    with NyanSQLite() as db:
        db.execute_raw("CREATE TABLE variable_columns (id INTEGER PRIMARY KEY, data TEXT DEFAULT 'default')")
        db.register(VariableColumns)
        db.insert_many([VariableColumns(id=1), VariableColumns(id=2, data="custom"), VariableColumns(id=3)])
        assert db.query(VariableColumns, order_by="id") == [
            VariableColumns(id=1, data="default"),
            VariableColumns(id=2, data="custom"),
            VariableColumns(id=3, data="default"),
        ]
        with pytest.raises(Exception, match="variable_columns.id"):
            db.insert_many([VariableColumns(id=4), VariableColumns(id=1, data="duplicate")])
        assert not db.exists(VariableColumns, id=4)


class CustomDate(date):
    def isoformat(self):
        return "custom date"


@pytest.mark.parametrize(("annotation", "value"), [
    (int, True), (int, 5), (str, date(2026, 1, 2)), (bytes, b"\x00\xff"), (float, 1.5),
    (bool, False), (bool, 42), (Optional[bool], None), (date, CustomDate(2026, 1, 2)),
    (datetime, datetime(2026, 1, 2, 12, 30)), (datetime, "already encoded"),
    (Optional[dict[str, date]], {"誕生日": date(2026, 1, 2)}),
    (list[str], ["猫", "a\nb"]), (list[str], '["already encoded"]'), (list[str], b"data"),
])
def test_compiled_serializer_preserves_runtime_value_rules(annotation, value):
    expected = serialize_value(value, annotation)
    actual = compile_serializer(annotation)(value)
    assert type(actual) is type(expected)
    assert actual == expected


def test_mixed_encoders_do_not_resolve_the_hint_for_each_value(monkeypatch):
    encode_union = compile_serializer(Union[bytes, str])
    encode_any = compile_serializer(Any)

    def unexpected_lookup(*args):
        pytest.fail("compiled encoder resolved the field annotation again")

    monkeypatch.setattr("nyansqlite._types.resolve_type", unexpected_lookup)
    assert encode_union(b"payload") == b"payload"
    assert encode_union("text") == "text"
    assert encode_any({"日付": date(2026, 1, 2), "values": [1, 2]}) == '{"日付": "2026-01-02", "values": [1, 2]}'


def test_bulk_rechecks_serialization_options_after_model_rebuild():
    class AliasRecord(BaseModel):
        id: int
        label: Optional[str] = Field(default=None, serialization_alias="external")

    with NyanSQLite() as db:
        db.register(AliasRecord)
        assert db.insert_many([AliasRecord(id=1, label="before")]) == 1
        AliasRecord.model_config["serialize_by_alias"] = True
        AliasRecord.model_rebuild(force=True)
        record = AliasRecord(id=2, label="after")
        # Pydantic versions before 2.11 ignore serialize_by_alias.
        assert db.insert_many([record]) == 1
        assert db.execute_raw("SELECT label FROM alias_record ORDER BY id") == [
            {"label": "before"}, {"label": record.model_dump().get("label")},
        ]


def test_bulk_preserves_validated_fields_and_does_not_mix_model_subclasses():
    class ChildRecord(ValidatedRecord):
        created: date

    with NyanSQLite() as db:
        db.register(ValidatedRecord)
        db.register(ChildRecord)
        parent = ValidatedRecord(id=1, name="parent")
        child = ChildRecord(id=2, name="child", created=date(2026, 1, 1))
        with pytest.raises(TypeError):
            db.insert_many([parent, child])
        assert db.count(ValidatedRecord) == 0
        assert db.insert_many([child]) == 1
        # Assignment without validate_assignment can change the runtime type.
        child.id = 3
        child.name = date(2026, 1, 2)
        assert db.insert_many([child]) == 1
        assert db.execute_raw("SELECT name, created FROM child_record ORDER BY id") == [
            {"name": "CHILD", "created": "2026-01-01"},
            {"name": "2026-01-02", "created": "2026-01-01"},
        ]


async def test_async_encoding_error_rolls_back_and_encoder_can_be_reused():
    async with NyanSQLiteAIO() as db:
        await db.register(BulkRecord)
        good = BulkRecord(id=1, data={"i": 1})
        invalid = BulkRecord(id=2, data={})
        invalid.data["cycle"] = invalid.data
        with pytest.raises(ValueError, match="Circular reference"):
            await db.insert_many([good, invalid])
        assert await db.count(BulkRecord) == 0
        assert await db.insert_many([good]) == 1
        assert await db.query(BulkRecord) == [good]
