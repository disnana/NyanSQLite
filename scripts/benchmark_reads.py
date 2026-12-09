"""Measure public read APIs on a fresh temporary database.

Run this same script in separate processes with PYTHONPATH pointing at the
baseline and candidate source trees. Alternate their order and use the same
arguments. Each process warms every case before timing it. Memory tracing is
opt-in and runs separately from CPU and latency measurement.
"""

from __future__ import annotations

import argparse
import asyncio
import gc
import json
import os
import platform
import sqlite3
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from tempfile import TemporaryDirectory

import pydantic
from pydantic import BaseModel

from nyansqlite import NyanSQLite, NyanSQLiteAIO, Searchable

try:
    import apsw
except ImportError:
    apsw = None


class Article(BaseModel):
    id: int
    title: Searchable[str]
    views: int
    active: bool
    payload: dict[str, int]


def snapshot(samples, cpu_ns):
    return {
        "calls": len(samples),
        "latency_p50_us": statistics.median(samples) / 1000,
        "latency_p99_us": sorted(samples)[int(0.99 * (len(samples) - 1))] / 1000,
        "cpu_per_call_us": cpu_ns / len(samples) / 1000,
    }


def measure_sync(call, repeats):
    samples = []
    for _ in range(min(repeats, 15)):
        call()
    started_cpu = time.process_time_ns()
    for _ in range(repeats):
        started = time.perf_counter_ns()
        call()
        samples.append(time.perf_counter_ns() - started)
    return snapshot(samples, time.process_time_ns() - started_cpu)


async def measure_async(call, repeats):
    samples = []
    for _ in range(min(repeats, 15)):
        await call()
    started_cpu = time.process_time_ns()
    for _ in range(repeats):
        started = time.perf_counter_ns()
        await call()
        samples.append(time.perf_counter_ns() - started)
    return snapshot(samples, time.process_time_ns() - started_cpu)


def begin_peak():
    gc.collect()
    tracemalloc.start()


def peak():
    value = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return value


def check_projection(label, outcome):
    size = int(label.rsplit("_", 1)[1])
    assert len(outcome) == size
    if "_scalar_" in label:
        for i, row in enumerate(outcome, 1):
            assert row == {"title": f"benchmark article token{i}", "id": i, "views": i}
    else:
        for i, row in enumerate(outcome, 1):
            assert row == {"payload": {"n": i}, "id": i, "active": i % 2 == 0}


def projection_calls(db, sizes):
    for size in sizes:
        for label, fields in (
            ("scalar", ["title", "id", "views"]),
            ("decode", ["payload", "id", "active"]),
        ):
            yield f"select_{label}_{size}", lambda fields=fields, size=size: db.select(
                Article, fields, order_by="id", limit=size
            ), max(16, 80000 // max(100, size))


async def run(path, sizes, use_memory):
    with NyanSQLite(path) as db:
        db.register(Article)
        db.insert_many([
            Article(id=i, title=f"benchmark article token{i}", views=i, active=i % 2 == 0, payload={"n": i})
            for i in range(1, max(sizes) + 1)
        ])
        result = {"environment": {
            "python": sys.version,
            "pydantic": pydantic.__version__,
            "backend": db.backend,
            "sqlite": apsw.sqlitelibversion() if db.backend == "apsw" else sqlite3.sqlite_version,
            "platform": platform.platform(),
            "cpu_affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
        }}
        for label, call, repeats in projection_calls(db, sizes):
            check_projection(label, call())
            result[f"sync_{label}"] = measure_sync(call, repeats)
            if use_memory:
                begin_peak()
                call()
                result[f"sync_{label}"]["traced_python_peak_bytes"] = peak()

    async with NyanSQLiteAIO(path) as db:
        await db.register(Article)
        cases = [
            ("get_miss", lambda: db.get(Article, id=0), 3000),
            ("get_hit", lambda: db.get(Article, id=1), 3000),
            ("search_miss", lambda: db.search(Article, "absent"), 3000),
            ("search_hit", lambda: db.search(Article, "token1", limit=1), 3000),
            ("select_miss", lambda: db.select(Article, ["id"], id=0), 3000),
        ]
        for label, call, repeats in cases:
            result[f"async_{label}"] = await measure_async(call, repeats)
            if use_memory:
                begin_peak()
                await call()
                result[f"async_{label}"]["traced_python_peak_bytes"] = peak()
        for label, call, repeats in projection_calls(db, sizes):
            check_projection(label, await call())
            result[f"async_{label}"] = await measure_async(call, repeats)
            if use_memory:
                begin_peak()
                await call()
                result[f"async_{label}"]["traced_python_peak_bytes"] = peak()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--memory", action="store_true", help="also measure peak Python allocation in a separate run")
    parser.add_argument("--sqlite3", action="store_true", help="force the sqlite3 fallback")
    parser.add_argument("--sizes", type=int, nargs="+", default=[1, 10, 100, 1000, 10000])
    args = parser.parse_args()
    if min(args.sizes) < 1:
        parser.error("--sizes must contain positive integers")
    if args.sqlite3:
        sys.modules["apsw"] = None
    with TemporaryDirectory() as dirname:
        result = asyncio.run(run(str(Path(dirname) / "bench.sqlite"), args.sizes, args.memory))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
