"""Repeatable in-memory throughput benchmarks; run with pytest-benchmark."""

from itertools import islice, permutations

import pytest
from pydantic import BaseModel

from nyansqlite import NyanSQLite


class BenchRecord(BaseModel):
    id: int
    name: str
    payload: dict[str, int]


class FilterBenchRecord(BaseModel):
    id: int
    a: int
    b: int
    c: int
    d: int
    e: int
    f: int


def test_bulk_insert(benchmark):
    records = [BenchRecord(id=i, name=f"name-{i}", payload={"value": i}) for i in range(1000)]

    def run():
        with NyanSQLite() as db:
            db.register(BenchRecord)
            db.insert_many(records)

    benchmark(run)


def test_query_models(benchmark):
    with NyanSQLite() as db:
        db.register(BenchRecord)
        db.insert_many([BenchRecord(id=i, name=f"name-{i}", payload={"value": i}) for i in range(1000)])
        benchmark(lambda: db.query(BenchRecord))


@pytest.mark.parametrize("method", ["query", "select", "stream_query", "stream_select"])
def test_read_ids(benchmark, method):
    """Consume the same ordered IDs. Full-model reads also validate the payload."""
    with NyanSQLite() as db:
        db.register(BenchRecord)
        db.insert_many([BenchRecord(id=i, name="x" * 1024, payload={"k": i}) for i in range(1024)])

        def run():
            if method == "query":
                return sum(r.id for r in db.query(BenchRecord, order_by="id"))
            if method == "select":
                return sum(r["id"] for r in db.select(BenchRecord, ["id"], order_by="id"))
            if method == "stream_query":
                with db.stream_query(BenchRecord, page_size=128) as models:
                    return sum(r.id for r in models)
            with db.stream_select(BenchRecord, ["id"], page_size=128) as rows:
                return sum(r["id"] for r in rows)

        expected = sum(range(1024))
        assert run() == expected
        assert benchmark.pedantic(run, rounds=20, iterations=1) == expected


def test_query_permuted_filters(benchmark):
    """Exercise prepared statement reuse when keyword order changes."""
    fields = ("a", "b", "c", "d", "e", "f")
    filters = [{key: fields.index(key) for key in order} for order in islice(permutations(fields), 240)] * 2

    with NyanSQLite() as db:
        db.register(FilterBenchRecord)
        db.insert(FilterBenchRecord(id=1, a=0, b=1, c=2, d=3, e=4, f=5))

        def run():
            for where in filters:
                db.query(FilterBenchRecord, **where)

        benchmark.pedantic(run, rounds=20, iterations=1)
