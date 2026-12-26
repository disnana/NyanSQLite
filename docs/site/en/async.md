# Asynchronous Support (`NyanSQLiteAIO`)

Starting from NyanSQLite v1.1.0, the `NyanSQLiteAIO` class has been introduced to natively support asynchronous programming using `asyncio`.

## Features

`NyanSQLiteAIO` offers the following features:

1. The constructor opens the connection synchronously. Subsequent SQLite operations run in worker threads.
2. Async locks coordinate access within one event loop.
3. **Short read critical sections**: SQLite connection access stays protected, while Pydantic row parsing happens outside that lock whenever possible.

## Basic Usage

`NyanSQLiteAIO` supports asynchronous context managers, allowing for safe connection and disconnection using the `async with` syntax.

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import NyanSQLiteAIO, Indexed

class User(BaseModel):
    id: int
    name: Indexed[str]

async def main():
    # Use asynchronous context manager
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(User)
        
        # Async Insert
        await db.insert(User(id=1, name="alice"))
        
        # Async Query
        users = await db.query(User, name="alice")
        if users:
            print(f"Found: {users[0].name}")

        # Bulk Insert
        await db.insert_many([
            User(id=i, name=f"user_{i}") for i in range(2, 6)
        ])
        
        # Count Operation
        count = await db.count(User)
        print(f"Total users: {count}")

if __name__ == "__main__":
    asyncio.run(main())
```

## Reads and cancellation

Await [`select_as()`, `aggregate()`, `get_many()` and `page_after()`](./read_options) directly. Inside `atomic()`, keep these awaits on the owning task. A child task created by `gather()` that needs the same connection can end up waiting for its parent while the parent waits for the child.

`select()` copies the field list before its first wait once the coroutine starts executing. Creating a coroutine alone does not copy the list. A cancelled `register()` may already have finished in the worker. Since RC2, the registry reflects that result. Check the enclosing transaction outcome, `db.registered_models()` and the table before retrying.

## Concurrency for a mixed read and write API

**1.3.0** adds [`max_pending_operations` and `admission_timeout`](./scale_options) to control slots per connection and wait time in seconds. With a limit, zero seconds raises `AdmissionTimeoutError` immediately when full. The deadline covers only the wait for admission. A call can still wait for the connection and SQL execution after admission. Use the application semaphore below with RC2 or to include result conversion in the limit.

When many tasks share a connection, try a common admission limit for both reads and writes. Share the following object within one event loop. A limit of one is a starting point for measurement. Queuing work on a single connection can increase read latency even with available CPU.

```python
import asyncio


class OrderAccess:
    def __init__(self, db, model, limit=1):
        self.db = db
        self.model = model
        self.slots = asyncio.Semaphore(limit)

    async def details(self, keys):
        async with self.slots:
            return await self.db.get_many(self.model, keys)

    async def add(self, order):
        async with self.slots:
            return await self.db.insert(order)
```

A lower limit can reduce long read waits while making writes wait longer. Measure end-to-end p95 and p99 for each operation, including admission. A semaphore leaves waiting tasks unbounded. Also bound the input queue and decide how to handle a full queue. For multiple operations in `atomic()`, acquire one slot around the entire transaction. Check the stored result before retrying a cancelled write.

## Close an async connection

In 1.3.0, `await db.close()` stops new admissions and waits for in-flight and queued database operations. Queued calls keep their place and deadline. Shutdown itself has no `admission_timeout`. Cancelling the task waiting for shutdown leaves the close operation running. Await `db.close()` again to wait for completion.

The task that opened an `atomic()` or streaming block must leave the block before calling `await db.close()`. Calling it inside the block raises `RuntimeError`.

## Reading large results

Use `async with` for `stream_query()`, `stream_select()` and the new 1.3.0 method [`stream_many()`](./scale_options). Existing `await db.query(...)` calls still return lists. Run this inside the `async with NyanSQLiteAIO(...) as db:` block above.

```python
async with db.stream_query(User, page_size=128) as rows:
    async for row in rows:
        print(row.id)
```

Consume rows in the task that opened the block. Leave the block even on early exit. Allow `CancelledError` to propagate and let in-flight SQLite work and cleanup finish before reusing the connection. See [reading dictionaries and snapshot behavior](./streaming).

## Method Overview

It provides almost the same API as `NyanSQLite` (synchronous version) but as asynchronous (awaitable) methods:

- `await db.insert(obj)`
- `await db.insert_many(objs)`
- `await db.query(model, ...)`
- `await db.get(model, ...)`
- `await db.select(model, fields, ...)`
- `await db.select_as(model, result_model, ...)` (RC2)
- `await db.aggregate(model, field, ...)` (RC2)
- `await db.get_many(model, keys, ...)` (RC2)
- `async with db.stream_many(model, keys) as rows:` (1.3.0)
- `await db.get_storage_stats()` (1.3.0)
- `db.get_admission_stats()` (1.3.0)
- `await db.page_after(model, order_by=...)` (RC2)
- `await db.search(model, query, ...)`
- `await db.update(model, where, ...)`
- `await db.delete(model, ...)`
- `await db.count(model, ...)`
- `await db.exists(model, ...)`

## Performance Optimization

Since v1.1.0, read operations (`query`, `select`, `search`) have been tuned to keep SQLite connection access short.
After rows are fetched, Python-side deserialization is moved outside the connection lock whenever possible.
