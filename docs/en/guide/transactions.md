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

In RC2, [`get_many()` and `page_after()`](read_options.md) have different snapshot lifetimes. The former covers all chunks in one read transaction. The latter covers a single call. Use a short `atomic()` block if several pages or a page and a total must agree.

## Transactions during a scan

In 1.3.0rc2 (release candidate), [`stream_query()` and `stream_select()`](streaming.md) hold an `atomic()` block across pages. Pages share a transaction. After `break`, leave the streaming block promptly before reusing the connection. If there is an enclosing `atomic()` block, its snapshot stays open until that transaction ends. Watch WAL growth during long reads.

## Choose a transaction size

Group changes that must commit together in `atomic()` to avoid per-row commits. A larger transaction can make other writers wait. WAL still allows only one writer at a time. Before splitting a transaction, decide whether earlier batches can remain committed and how retries will avoid duplicate changes.

## Related References

- [NyanSQLite API Reference](../api/nyansqlite.md)
- [SQLite savepoints](https://www.sqlite.org/lang_savepoint.html)
