"""Compare the installed native row decoder with Python model construction."""

from datetime import date
from importlib.util import find_spec
from inspect import isawaitable
from typing import Optional
from unittest.mock import patch

import pytest
from pydantic import BaseModel, ValidationError, field_validator, model_validator

from nyansqlite import NyanSQLite, NyanSQLiteAIO

pytestmark = pytest.mark.skipif(find_spec("nyansqlite_native") is None, reason="native extension not installed")


async def resolve(value):
    return await value if isawaitable(value) else value


@pytest.fixture(params=[NyanSQLite, NyanSQLiteAIO])
async def clients(request):
    import nyansqlite_native

    python = request.param(strict_deserialization=True)
    rust = request.param(accelerator="rust", strict_deserialization=True)
    try:
        with patch.object(nyansqlite_native, "decode_rows", wraps=nyansqlite_native.decode_rows) as decode:
            yield python, rust, decode
    finally:
        await resolve(rust.close())
        await resolve(python.close())


class Reading(BaseModel):
    id: int
    label: str
    day: date
    values: list[int]
    enabled: Optional[bool]


async def test_query_and_get_many_use_fetched_row_count(clients):
    python, rust, decode = clients
    records = [
        Reading(id=i, label=f"雪{i}", day=date(2026, 1, i + 1), values=[i, -i], enabled=None if i == 0 else bool(i % 2))
        for i in range(16)
    ]
    for db in (python, rust):
        await resolve(db.register(Reading))
        await resolve(db.insert_many(records))
        assert await resolve(db.query(Reading, order_by="id", limit=15)) == records[:15]
        short = await resolve(db.get_many(Reading, [*range(15), 0, 99]))
        assert short == [*records[:15], records[0], None]
        decode.assert_not_called()

        assert await resolve(db.query(Reading, order_by="id")) == records
        if db is rust:
            decode.assert_called_once()
            assert decode.call_args.args[2].__self__ is Reading.__pydantic_validator__
        found = await resolve(db.get_many(Reading, [*reversed(range(16)), 0, 99], chunk_size=3))
        assert found == [*reversed(records), records[0], None]
        assert found[-3] is found[-2]
        if db is python:
            decode.assert_not_called()
    assert [len(call.args[1]) for call in decode.call_args_list] == [16, 16]


@pytest.mark.parametrize("failure", ["decode", "validate"])
async def test_rows_stop_at_the_first_failure_without_replay(clients, failure):
    python, rust, decode = clients
    events = []
    error = RuntimeError("decoder failed")

    def read_id(value):
        events.append(("decode", value))
        if failure == "decode" and value == 5:
            raise error
        return value

    class Checked(BaseModel):
        id: int
        scores: list[int]

        @field_validator("id")
        @classmethod
        def check_id(cls, value):
            events.append(("validate", value))
            return value

    records = [Checked(id=i, scores=[i]) for i in range(16)]
    details = []
    for db in (python, rust):
        await resolve(db.register(Checked))
        await resolve(db.insert_many(records))
        await resolve(db.execute_raw('UPDATE "checked" SET "scores"=? WHERE "id"=5', ('[0,"bad"]',)))
        db._registry[Checked].decoders["id"] = read_id
        events.clear()
        with pytest.raises(RuntimeError if failure == "decode" else ValidationError) as caught:
            await resolve(db.query(Checked, order_by="id"))
        expected = [(phase, i) for i in range(6) for phase in ("decode", "validate")]
        if failure == "decode":
            assert caught.value is error
            expected.pop()
        else:
            errors = caught.value.errors(include_url=False)
            assert errors[0]["loc"] == ("scores", 1)
            assert errors[0]["input"] == "bad"
            details.append(errors)
        assert events == expected
    decode.assert_called_once()
    if details:
        assert details[0] == details[1]


async def test_unknown_columns_and_short_rows_preserve_defaults_and_missing_errors(clients):
    python, rust, decode = clients

    class Sparse(BaseModel, extra="forbid"):
        id: int
        label: str
        note: str = "default"

    class ShortRow(tuple):
        def __iter__(self):
            return iter(self[:2])

    # SQLite normally returns rectangular tuples. Exercise the same zip semantics
    # for a row iterator that ends before the required field.
    columns = ["id", "unknown", "label", "note"]
    rows = [(i, "ignored", str(i)) for i in range(16)]
    errors = []
    for db in (python, rust):
        await resolve(db.register(Sparse))
        meta = db._registry[Sparse]
        assert db._from_rows(Sparse, meta, columns, rows) == [Sparse(id=i, label=str(i)) for i in range(16)]
        with pytest.raises(ValidationError) as caught:
            db._from_rows(Sparse, meta, columns, [*rows[:-1], ShortRow(rows[-1])])
        errors.append(caught.value.errors(include_url=False))
    assert errors[0] == errors[1]
    assert errors[0][0]["type"] == "missing"
    assert errors[0][0]["loc"] == ("label",)
    assert decode.call_count == 2


async def test_custom_construction_and_rebuilt_validator_stay_in_python(clients):
    _, rust, decode = clients

    class CustomInit(BaseModel):
        id: int

        def __init__(self, **data):
            super().__init__(**data)
            self.id += 1

    class CustomValidator(BaseModel):
        id: int

        @model_validator(mode="after")
        def increment(self):
            self.id += 2
            return self

    class Rebuilt(BaseModel):
        id: int

    for model, increment in ((CustomInit, 1), (CustomValidator, 2), (Rebuilt, 0)):
        await resolve(rust.register(model))
        await resolve(rust.insert_many([model.model_construct(id=i) for i in range(16)]))
        if model is Rebuilt:
            registered = rust._registry[model].row_validator
            model.model_rebuild(force=True)
            assert registered is not None and registered is not model.__pydantic_validator__
        result = await resolve(rust.query(model, order_by="id"))
        assert [row.id for row in result] == [i + increment for i in range(16)]
    decode.assert_not_called()
