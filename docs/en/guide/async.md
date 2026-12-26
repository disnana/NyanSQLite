# Async Support (`NyanSQLiteAIO`)

NyanSQLite currently provides async support through `NyanSQLiteAIO`.

## Current Behavior

The constructor opens the connection synchronously. Subsequent SQLite operations run in worker threads.

1. **Safe connection access**: Access to the SQLite connection itself is serialized to keep the connection consistent.
2. **Exclusive writes**: Write operations such as `insert`, `update`, `delete`, and `atomic()` are protected by an async lock.
3. **Shorter read critical sections**: Pydantic row parsing happens outside the connection lock whenever possible.

## Basic Usage

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import Indexed, NyanSQLiteAIO


class Article(BaseModel):
    id: int
    title: str
    author: Indexed[str]


async def main():
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(Article)
        await db.insert(Article(id=1, title="Hello", author="neko"))

        article = await db.get(Article, id=1)
        print(article.title)

        rows = await db.query(Article, author="neko", order_by="id")
        print(len(rows))


if __name__ == "__main__":
    asyncio.run(main())
```

## Reads and cancellation

Await [`select_as()`, `aggregate()`, `get_many()` and `page_after()`](read_options.md) directly. Inside `atomic()`, keep these awaits on the owning task. A child task created by `gather()` that needs the same connection can end up waiting for its parent while the parent waits for the child.

`select()` copies the field list before its first wait once the coroutine starts executing. Creating a coroutine alone does not copy the list. A cancelled `register()` may already have finished in the worker. Since RC2, the registry reflects that result. Check the enclosing transaction outcome, `db.registered_models()` and the table before retrying.

## Concurrency for a mixed read and write API

**1.3.0** adds [`max_pending_operations` and `admission_timeout`](scale_options.md) to control slots per connection and wait time in seconds. With a limit, zero seconds raises `AdmissionTimeoutError` immediately when full. The deadline covers only the wait for admission. A call can still wait for the connection and SQL execution after admission. Use the application semaphore below with RC2 or to include result conversion in the limit.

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

Use `async with` for `stream_query()`, `stream_select()` and the new 1.3.0 method [`stream_many()`](scale_options.md). Existing `await db.query(...)` calls still return lists. Run this inside the `async with NyanSQLiteAIO(...) as db:` block above.

```python
async with db.stream_query(Article, page_size=128) as rows:
    async for row in rows:
        print(row.id)
```

Consume rows in the task that opened the block. Leave the block even on early exit. Allow `CancelledError` to propagate and let in-flight SQLite work and cleanup finish before reusing the connection. See [reading dictionaries and snapshot behavior](streaming.md).

## Notes

- Most operations, including `register()`, must be awaited.
- Use `async with db.atomic():` to group multiple writes into one transaction.
- Prefer `NyanSQLiteAIO` over wrapping the synchronous client in `run_in_executor()` for new async code.
