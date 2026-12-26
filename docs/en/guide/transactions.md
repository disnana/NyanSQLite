# Transactions Guide

NyanSQLite provides a safe and easy-to-use API for utilizing SQLite's transaction features.

## Transactions in NyanSQLite

Bulk processing methods such as `insert_many` in NyanSQLite automatically use transactions internally. This allows you to process large amounts of data quickly and atomically (either all succeed or all fail).

### Internal Behavior

NyanSQLite performs the following steps during bulk operations:

1. Issues `BEGIN` at the outermost level or `SAVEPOINT` when nested.
2. Processes the rows.
3. On success, issues `COMMIT` at the outermost level or `RELEASE` when nested.
4. On failure, issues `ROLLBACK` at the outermost level or `ROLLBACK TO` followed by `RELEASE` when nested.

## Manual Transaction Management (`atomic`)

The `atomic()` context manager allows you to explicitly group multiple operations into a single transaction.

### Synchronous Version (NyanSQLite)

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite


class Item(BaseModel):
    id: int


with NyanSQLite(":memory:") as db:
    db.register(Item)
    with db.atomic():
        db.insert(Item(id=1))
        db.insert(Item(id=2))
    assert db.count(Item) == 2
```

### Asynchronous Version (NyanSQLiteAIO)

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import NyanSQLiteAIO


class Item(BaseModel):
    id: int


async def main():
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(Item)
        async with db.atomic():
            await db.insert(Item(id=1))
            await db.insert(Item(id=2))
        assert await db.count(Item) == 2


asyncio.run(main())
```

### Nested Transactions

Nested `atomic()` blocks and `insert_many()` calls use savepoints. A failure rolls back that operation, and the outer block can continue if it catches the exception. An exception that escapes the outermost block rolls back the entire transaction. The transaction commits when the outermost block completes successfully.

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite


class Item(BaseModel):
    id: int


with NyanSQLite(":memory:") as db:
    db.register(Item)
    with db.atomic():
        db.insert(Item(id=1))
        try:
            with db.atomic():
                db.insert(Item(id=2))
                raise ValueError("cancel this item")
        except ValueError:
            pass
        db.insert(Item(id=3))
    assert db.select(Item, ["id"], order_by="id") == [{"id": 1}, {"id": 3}]
```

## Keep operations on the owning task

Inside async `atomic()`, await operations directly from the task that acquired the connection. Passing a coroutine using that connection to `asyncio.gather()` or `create_task()` creates a child that waits for the parent to release the connection. The parent cannot make progress if it also waits for that child. Wait for other tasks outside the block.

Since RC2, [`get_many()` and `page_after()`](read_options.md) have different snapshot lifetimes. The former covers all chunks in one read transaction. The latter covers a single call. Use a short `atomic()` block if several pages or a page and a total must agree.

## Transactions during a scan

[`stream_query()` and `stream_select()`](streaming.md) and the 1.3.0 method [`stream_many()`](scale_options.md) hold an `atomic()` block across pages. Pages share a transaction. After `break`, leave the streaming block promptly before reusing the connection. If there is an enclosing `atomic()` block, its snapshot stays open until that transaction ends. Watch WAL growth during long reads.

## Choose a transaction size

Group changes that must commit together in `atomic()` to avoid per-row commits. A larger transaction can make other writers wait. WAL still allows only one writer at a time. Before splitting a transaction, decide whether earlier batches can remain committed and how retries will avoid duplicate changes.

## Writing to one file from multiple processes

Open a separate connection in each worker after the process starts. Complete migrations before starting workers. If writes frequently contend, consider routing them through a single writer.

### Choose a wait time per connection

In **1.3.0**, both clients accept [`busy_timeout_ms=250`](scale_options.md) at connection time, before journal mode setup. `None` preserves the driver default and `0` disables waiting. The async `admission_timeout` controls seconds spent waiting for a slot.

With the default settings, connections typically start with a 0 ms busy timeout for APSW and 5,000 ms for the standard sqlite3 driver. The following example also works in RC2. It checks the actual setting and sets a 250 ms timeout after the connection opens.

```python
from nyansqlite import NyanSQLite

with NyanSQLite("jobs.db") as db:
    before = db.execute_raw("PRAGMA busy_timeout")[0]["timeout"]
    db.execute_raw("PRAGMA busy_timeout = 250")
    after = db.execute_raw("PRAGMA busy_timeout")[0]["timeout"]
    print(db.backend, before, after)
```

With the async client, await each `db.execute_raw(...)` call before accessing its result. Setting [busy_timeout](https://www.sqlite.org/pragma.html#pragma_busy_timeout) replaces any existing busy handler on that connection. It takes effect after the connection has opened. Longer waits can increase response latency. Set a separate deadline for the entire operation.

### Handling a conflict after a read

In WAL mode, another connection may commit after your first read in `atomic()`. Your subsequent write can then raise [SQLITE_BUSY_SNAPSHOT](https://www.sqlite.org/rescode.html#busy_snapshot) (517). Waiting cannot refresh that snapshot.

1. Let the exception escape the outermost `atomic()` so the transaction rolls back. Check APSW’s `BusyError.extendedresult` or, on Python 3.11 and later, `sqlite3.OperationalError.sqlite_errorcode`.
2. If the operation is safe to repeat, bound the retry count and total time. Start a new transaction and repeat the read and calculation. For example, read current stock, recheck availability and recalculate the remaining quantity.
3. Send notifications or call external APIs after commit. Use idempotency keys where needed. If the commit outcome is unknown, check the stored state before retrying.

## Related References

- [NyanSQLite API Reference](../api/nyansqlite.md)
- [SQLite savepoints](https://www.sqlite.org/lang_savepoint.html)
