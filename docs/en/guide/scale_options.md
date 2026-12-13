# Large key lists, async admission and migration space

**New in 1.3.0rc3 (unreleased candidate).** Existing settings keep their RC2 defaults. Activate a separate virtual environment and run `python -m pip install .` from the RC3 source directory. Each example runs independently.

| Task | Choose | What to tune |
| --- | --- | --- |
| Process a long, externally ordered list of IDs | `stream_many()` | Keys held per page with `page_size` and keys per statement with `chunk_size` |
| Reject new requests when a service is busy | `max_pending_operations` and `admission_timeout` on `NyanSQLiteAIO` | Slots on one connection and **seconds** to wait for a slot |
| Wait for a brief write conflict with another connection | `busy_timeout_ms` | SQLite lock wait in **milliseconds** |
| Check space before migrating a large table | `get_storage_stats()` and `plan_migration()` | Room for rebuilds, WAL growth and backups |

## Read records in the order supplied by the caller

Use [`get_many()`](read_options.md) for a small list or tuple and [`stream_query()` or `stream_select()`](streaming.md) for scans in integer primary key order. When you can generate keys and process results incrementally, `stream_many()` avoids building complete input and output lists.

```python
from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Item(BaseModel):
    id: int


with NyanSQLite() as db:
    db.register(Item)
    db.insert_many([Item(id=1), Item(id=3)])
    keys = (key for key in (3, 1, 3, 9))
    with db.stream_many(Item, keys, page_size=2, chunk_size=1) as rows:
        for row in rows:
            print(row.id if row is not None else None)  # 3, 1, 3, None
```

- Supply a synchronous iterable of `int`, `str` or `bytes` keys matching the single primary key. Integers must fit in signed 64 bits. A Boolean or a key of the wrong type raises `QueryValidationError`. Wrap even one string or byte sequence in `[key]`. Empty input yields no rows. The async client consumes keys on the calling task, so keep the generator free of blocking work.
- `page_size=256` takes an integer from 1 to 1,024. Each page uses `get_many()`. `chunk_size=900` takes a positive integer and SQLite's variable limit also applies. Both reject `bool`. Row sizes and any results retained by the caller can still increase memory use.
- Duplicate keys retain their positions. They share one model within a page and may return separate instances on different pages. Missing keys yield `None` by default. With `require_all=True`, the first missing key raises `KeyError` before any row from that page is delivered. Output from earlier pages remains.
- All pages share the snapshot established by the first read. Iterate on the opening thread or task and leave the context promptly after `break`. A long read occupies the connection and can delay WAL reuse.

## Respond quickly under load

Here two tasks share a single slot. If it is occupied, the next request fails immediately. In a service, decide how to respond or retry and bound the number of tasks created upstream.

```python
import asyncio

from nyansqlite import AdmissionTimeoutError, NyanSQLiteAIO
from pydantic import BaseModel


class Item(BaseModel):
    id: int


async def main():
    async with NyanSQLiteAIO(max_pending_operations=1, admission_timeout=0) as db:
        await db.register(Item)
        await db.insert(Item(id=1))

        async def read(keys):
            try:
                async with db.stream_many(Item, keys) as rows:
                    async for row in rows:
                        print(row)
            except AdmissionTimeoutError:
                print("Busy", keys)

        await asyncio.gather(read([1, 2]), read([1]))
        print(db.get_admission_stats())
        print((await db.get_storage_stats())["logical_bytes"])


asyncio.run(main())
```

One task prints `Busy`. Once both finish, `timed_out` is `1` and both `waiting` and `active` are `0`.

`max_pending_operations=None` is unlimited. Set a positive integer to admit waiting operations in arrival order. With a limit in place, `admission_timeout` accepts `None` for an indefinite wait, `0` for immediate rejection when full or a finite positive number of seconds. An expired call raises `AdmissionTimeoutError` before it reaches SQLite.

- The queue of tasks waiting for admission has no size limit. Admitted operations include those waiting for the connection or writer lock. SQL remains serialized on one connection even with more slots. Model conversion after a standalone read runs outside the slot.
- An `atomic()` block or stream holds one slot until exit. Nested calls on the same task reuse it. Waiting for a child task that needs the same connection inside the block can deadlock.
- On cancellation, a running SQLite worker finishes before the slot is released. Check the stored outcome before repeating a write. For [shutdown](async.md), call `await db.close()` outside `atomic()` and streaming blocks.
- Call `db.get_admission_stats()` without `await`. It returns the configured settings, current `waiting` and `active` counts, and cumulative totals for `admitted`, `timed_out` (including immediate rejection), `cancelled_waiting` and `cancelled_active`.

## Wait for SQLite locks and check migration space

`busy_timeout_ms=None` preserves the driver default. Use `0` to disable waiting. The maximum is `2**31 - 1` and `bool` is invalid. The timeout takes effect before journal mode setup. Even `NyanSQLiteAIO` initializes its connection synchronously. Set a separate end-to-end deadline covering admission, SQL execution and decoding. Some conflicts can fail immediately. Review the [conditions for retrying a transaction](transactions.md).

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Item(BaseModel):
    id: int


with TemporaryDirectory() as directory:
    path = str(Path(directory) / "items.db")
    with NyanSQLite(path, busy_timeout_ms=250) as db:
        db.execute_raw("CREATE TABLE item (id INTEGER PRIMARY KEY, label TEXT)")
        plan = db.plan_migration(Item)
        stats = db.get_storage_stats()
        print(plan.blocked, plan.has_destructive, plan.requires_rebuild)  # () True True
        print(stats["logical_bytes"], stats["wal_bytes"], stats["filesystem_free_bytes"])
```

The example creates an old table in a temporary file and compares it with a model that omits `label`. Dropping the column would require a rebuild and permission for destructive changes. The example only inspects the plan, so `label` remains intact. For an actual migration, open a copy of the database and call `plan_migration()` with the proposed model before registering it. The async calls are `await db.plan_migration(Item)` and `await db.get_storage_stats()`. Both diagnostics are read-only. Storage figures cover `main` only and exclude databases added with `ATTACH`.

| `get_storage_stats()` key | Meaning |
| --- | --- |
| `journal_mode` | Current journal mode |
| `page_size`, `page_count`, `freelist_count` | Bytes per page, total pages and free pages available for reuse |
| `logical_bytes`, `reusable_bytes` | Page size multiplied by total pages and by free pages respectively. Free pages are reusable within the database. |
| `database_bytes`, `wal_bytes`, `shm_bytes` | Sizes of the main, WAL and shared memory files in bytes. Missing WAL and SHM files count as `0`. |
| `filesystem_free_bytes` | Bytes available on the filesystem containing the database |

The last four file-related values are `None` for an in-memory database. A failed file lookup also returns `None` for the affected value. Treat the readings as estimates during concurrent writes. Adding the logical size to the main file size would double count data.

`MigrationPlan.requires_rebuild` is `True` when the plan includes `rebuild_table` or `rebuild_fts`. Also review `blocked` for reasons to stop and `has_destructive` for changes requiring permission. Allow space for old and new tables and indexes to coexist, extra WAL growth and backups at their destination. Measure peak usage on a representative copy before migrating.
