"""Warm microbenchmark. Run python scripts/benchmark_read_options.py with the candidate installed."""

from __future__ import annotations

import gc
import json
import os
import platform
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional
from unittest.mock import patch

import apsw
import pydantic
from pydantic import BaseModel, Field, TypeAdapter

import nyansqlite
from nyansqlite import CompositeIndex, NyanSQLite

ROWS, PAGE, ROUNDS, WARMUP, SEED = 16384, 32, 11, 3, 1302


class Invoice(BaseModel):
    __nyan_indexes__ = [CompositeIndex("tenant", "at_us", "id"), CompositeIndex("tenant", "id")]
    id: int
    tenant: int
    at_us: int
    cents: Optional[int]
    payload: dict[str, str]


class Summary(BaseModel):
    id: int
    total: Optional[int] = Field(alias="cents")


def timed(fn, loops):
    start = time.perf_counter_ns()
    for _ in range(loops):
        fn()
    return (time.perf_counter_ns() - start) / loops / 1000


def stats(values):
    q1, _, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return {"median_us": round(statistics.median(values), 3), "q1_us": round(q1, 3), "q3_us": round(q3, 3)}


def compare(api, condition, baseline, new, expected, **notes):
    methods = (baseline, new)
    for fn in methods:
        actual = fn()
        if actual != expected:
            raise AssertionError((api, condition, "value/order mismatch"))
        if api == "get_many" and len(expected) > 1:
            by_id = {item.id: item for item in actual if item is not None}
            if not all(item is by_id[item.id] for item in actual if item is not None):
                raise AssertionError("duplicate keys did not share the same instance")
        for _ in range(WARMUP):
            fn()
    loops = max(1, min(200, int(3500 / max(timed(fn, 1) for fn in methods))))
    samples = ([], [])
    for r in range(ROUNDS):
        for i in (r % 2, 1 - r % 2):
            samples[i].append(timed(methods[i], loops))
    before, after = map(stats, samples)
    return {
        "api": api,
        "condition": condition,
        "equal": True,
        "loops": loops,
        "baseline": before,
        "new": after,
        "baseline_over_new": round(before["median_us"] / after["median_us"], 3),
        **notes,
    }


def select_case(db, data, limit):
    adapter = TypeAdapter(list[Summary])
    fields = ["id", "cents"]
    expected = [Summary(id=row.id, cents=row.cents) for row in data[:limit]]

    def baseline():
        return adapter.validate_python(db.select(Invoice, fields, tenant=1, order_by="id", limit=limit))

    def candidate():
        return db.select_as(Invoice, Summary, where={"tenant": 1}, order_by="id", limit=limit)

    return compare("select_as", {"rows": limit}, baseline, candidate, expected)


def aggregate_case(db, data, count):
    where = {"tenant": 1, "id__lte": count * 2}

    def calculate(values):
        return {
            "count": len(values),
            "sum": sum(values) if values else None,
            "min": min(values, default=None),
            "max": max(values, default=None),
        }

    def baseline():
        rows = db.select(Invoice, ["cents"], **where)
        return calculate([row["cents"] for row in rows if row["cents"] is not None])

    expected = calculate([row.cents for row in data[:count] if row.cents is not None])
    return compare(
        "aggregate",
        {"rows": count, "nonnull": expected["count"]},
        baseline,
        lambda: db.aggregate(Invoice, "cents", where=where),
        expected,
    )


def keys_case(db, data, size):
    rng = random.Random(SEED)
    if size == 1:
        keys = [11]
    else:
        hits = rng.sample(range(1, ROWS + 1), size * 3 // 4)
        keys = hits + hits[: size // 8] + list(range(ROWS + 1, ROWS + 1 + size // 8))
        rng.shuffle(keys)
    expected = [data[i - 1] if i <= ROWS else None for i in keys]

    def baseline():
        with db.atomic():
            found = {k: db.get(Invoice, id=k) for k in dict.fromkeys(keys)}
        return [found[k] for k in keys]

    return compare(
        "get_many",
        {"keys": size, "distinct": len(set(keys)), "missing": expected.count(None)},
        baseline,
        lambda: db.get_many(Invoice, keys),
        expected,
    )


def page_case(db, data, offset):
    fields = ["at_us", "id"]
    # Both cursor and ordinal are known before timing. Rows with the same
    # timestamp straddle page boundaries. The PK determines their final order.
    after = (data[offset - 1].at_us, data[offset - 1].id) if offset else None
    sql = "SELECT at_us, id FROM invoice WHERE tenant=? ORDER BY at_us, id LIMIT ? OFFSET ?"

    def baseline():
        rows = db.execute_raw(sql, (1, PAGE + 1, offset))
        if len(rows) <= PAGE:
            return rows, None
        rows.pop()
        return rows, (rows[-1]["at_us"], rows[-1]["id"])

    def candidate():
        return db.page_after(
            Invoice, order_by=("at_us", "id"), after=after, where={"tenant": 1}, fields=fields, limit=PAGE
        )

    records = [{"at_us": row.at_us, "id": row.id} for row in data[offset : offset + PAGE]]
    expected = records, (records[-1]["at_us"], records[-1]["id"]) if offset + PAGE < len(data) else None
    # Record the SQL planner's choice for the actual main SELECT, outside timing.
    with patch.object(db._conn, "execute_rows", wraps=db._conn.execute_rows) as recorder:
        candidate()
        candidate_sql, args = recorder.call_args.args

    def plan(statement, bindings):
        return [row["detail"] for row in db.execute_raw("EXPLAIN QUERY PLAN " + statement, bindings)]

    return compare(
        "page_after",
        {"offset": offset, "limit": PAGE, "after": after},
        baseline,
        candidate,
        expected,
        offset_plan=plan(sql, (1, PAGE + 1, offset)),
        cursor_plan=plan(candidate_sql, args),
    )


def benchmark(backend, directory, data):
    path = str(Path(directory) / (backend + ".db"))
    if backend == "sqlite3":
        # Exercise the library's normal SQLite fallback even with APSW installed.
        with patch.dict(sys.modules, {"apsw": None}):
            db = NyanSQLite(path)
    else:
        db = NyanSQLite(path)
    with db:
        if backend != db.backend:
            raise RuntimeError(f"Expected {backend}, got {db.backend}")
        db.register(Invoice)
        db.insert_many(data)
        db.execute_raw("PRAGMA wal_checkpoint(TRUNCATE)")
        tenant = [row for row in data if row.tenant == 1]
        return {
            "backend": db.backend,
            "sqlite": db.execute_raw("SELECT sqlite_version() AS v")[0]["v"],
            "journal_mode": db.execute_raw("PRAGMA journal_mode")[0]["journal_mode"],
            "main_file_bytes": Path(path).stat().st_size,
            "cases": [
                *(select_case(db, tenant, n) for n in (1, 256)),
                *(aggregate_case(db, tenant, n) for n in (8, len(tenant))),
                *(keys_case(db, data, n) for n in (1, 128, 1152)),
                *(page_case(db, tenant, n) for n in (0, len(tenant) - 64)),
            ],
        }


def main():
    data = [
        Invoice(
            id=i,
            tenant=i % 2,
            at_us=(i - 1) // 26,
            cents=None if i % 7 == 0 else (i * 31) % 10001 - 5000,
            payload={"text": "x" * 48},
        )
        for i in range(1, ROWS + 1)
    ]
    metadata = {
        "environment": {
            "python": platform.python_version(),
            "implementation": platform.python_implementation(),
            "os": platform.system(),
            "arch": platform.machine(),
            "nyansqlite": nyansqlite.__version__,
            "pydantic": pydantic.__version__,
            "apsw": apsw.apswversion(),
            "git_head": os.environ.get("NYAN_COMMIT"),
        },
        "conditions": {
            "rows": ROWS,
            "tenant_count": 2,
            "selected_tenant": 1,
            "rows_per_timestamp_per_tenant": 13,
            "indexes": [["tenant", "at_us", "id"], ["tenant", "id"]],
            "payload": "JSON object with a 48-character string",
            "warmups_per_method": WARMUP,
            "rounds": ROUNDS,
            "seed": SEED,
            "gc_enabled": gc.isenabled(),
            "timing": "Alternating order, common calibrated loop count per pair, perf_counter_ns, microseconds per call. Ratio above 1 favors the new API.",
            "scope": "Synchronous calls, warm file and SQLite caches, one connection, no competing writer. Preparation, verification and EXPLAIN excluded.",
        },
        "baselines": {
            "select_as": "select(id,cents) then reused TypeAdapter(list[Summary]) with a cents alias. Both validate Summary.",
            "aggregate": "select(cents) then Python count/sum/min/max ignoring NULL. Input fits signed 64-bit. SQLite integer SUM can overflow.",
            "get_many": "One atomic() with one get per distinct key, then restore duplicates and missing keys in input order. Default chunk size 900.",
            "page_after": "Bound raw SQL OFFSET with the same indexed order and 32+1 projected rows, including next cursor. Both starting positions known in advance.",
        },
        "limits": [
            "Warm read results are not cold-cache, async, concurrent or durability benchmarks.",
            "Fixed costs may dominate single-key reads, small aggregates, or the first page. Deep keysets need an existing cursor.",
            "select_as provides typed results without manual column mapping. It may cost more than a prebuilt adapter and an explicit projection.",
            "The comparisons cover these values and output shapes. Different distributions, validators and indexes may reverse rankings.",
        ],
    }
    with tempfile.TemporaryDirectory(prefix="nyan-reads-") as directory:
        metadata["drivers"] = [benchmark(driver, directory, data) for driver in ("apsw", "sqlite3")]
    print(json.dumps(metadata, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
