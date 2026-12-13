"""Run python scripts/benchmark_accelerator.py with both NyanSQLite wheels installed."""

from __future__ import annotations

import gc
import json
import platform
import random
import statistics
import time

import pydantic
from pydantic import BaseModel

import nyansqlite
from nyansqlite import AcceleratorUnavailableError, NyanSQLite

ROWS, WARMUPS, ROUNDS, SEED = 4096, 2, 8, 2001


class Note(BaseModel):
    id: int
    title: str


def verify(api, db, result, expected):
    if api == "insert_many":
        if result != len(expected):
            raise AssertionError("insert_many count mismatch")
        result = db.query(Note, order_by="id")
    if result != expected:
        raise AssertionError(f"{api} value or order mismatch")
    if api == "get_many":
        seen = {}
        for item in result:
            if item is not None and seen.setdefault(item.id, item) is not item:
                raise AssertionError("duplicate keys did not share an instance")


def compare(clients, api, call, expected, **condition):
    samples = {"python": [], "rust": []}
    for trial in range(-WARMUPS, ROUNDS):
        for db in clients if trial % 2 == 0 else reversed(clients):
            if api == "insert_many":
                db.execute_raw("DELETE FROM note")
            start = time.perf_counter_ns()
            result = call(db)
            elapsed = time.perf_counter_ns() - start
            verify(api, db, result, expected)
            del result
            if trial >= 0:
                samples[db.accelerator_info.active].append(elapsed)

    medians = {name: statistics.median(values) for name, values in samples.items()}
    return {
        "api": api,
        "condition": condition,
        "equal": True,
        "median_us": {name: round(ns / 1000, 3) for name, ns in medians.items()},
        "python_over_rust": round(medians["python"] / medians["rust"], 3),
    }


def lookup(clients, notes, distinct):
    rng = random.Random(SEED)
    hits = distinct * 3 // 4
    # Repeat the same proportion of hits and negative (missing) IDs in both cases.
    keys = (rng.sample(range(ROWS), hits) + list(range(hits - distinct, 0))) * (ROWS // distinct)
    rng.shuffle(keys)
    expected = [notes[key] if key >= 0 else None for key in keys]
    condition = {"keys": len(keys), "distinct": len(set(keys)), "hits": len(keys) - expected.count(None)}
    return compare(clients, "get_many", lambda db: db.get_many(Note, keys), expected, **condition)


def main():
    with NyanSQLite(":memory:", accelerator="python") as py, NyanSQLite(":memory:", accelerator="rust") as rust:
        clients = (py, rust)
        if py.backend != rust.backend or [db.accelerator_info.active for db in clients] != ["python", "rust"]:
            raise RuntimeError("Expected the same SQLite driver with Python and Rust acceleration")
        for db in clients:
            db.register(Note)
        notes = [Note(id=i, title=f"Note {i:04d}") for i in range(ROWS)]
        report = {
            "environment": {
                "python": platform.python_version(),
                "implementation": platform.python_implementation(),
                "os": platform.system(),
                "arch": platform.machine(),
                "nyansqlite": nyansqlite.__version__,
                "nyansqlite_native": rust.accelerator_info.version,
                "pydantic": pydantic.__version__,
                "driver": py.backend,
                "sqlite": py.execute_raw("SELECT sqlite_version() AS version")[0]["version"],
            },
            "conditions": {
                "scope": "Full synchronous API calls on separate in-memory databases. Setup, reset and checks excluded.",
                "timing": "Alternating order, one call per round per accelerator. Ratios above 1 favor Rust.",
                "warmups": WARMUPS,
                "rounds": ROUNDS,
                "seed": SEED,
                "gc_enabled": gc.isenabled(),
            },
            "cases": [
                compare(clients, "insert_many", lambda db: db.insert_many(notes), notes, rows=ROWS),
                compare(clients, "query", lambda db: db.query(Note, order_by="id"), notes, rows=ROWS),
                lookup(clients, notes, 32),
                lookup(clients, notes, ROWS),
            ],
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        main()
    except AcceleratorUnavailableError as exc:
        hint = "Install the matching native wheel or run python -m pip install ./native from the repository root."
        raise SystemExit(f"{exc}\n{hint}") from exc
