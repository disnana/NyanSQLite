# Read large result sets from one snapshot

**1.3.0rc1 (unreleased)** adds `stream_query()` for validated models and `stream_select()` for dictionaries of selected fields. Both yield one row at a time in integer primary key order without keeping a list of every match. To try this release candidate, check out its source and run `python -m pip install -e .` from the repository root in a virtual environment.

| Task | Method | What to expect |
| --- | --- | --- |
| Display 20 rows in a list | `query(..., order_by="id", limit=20)` | A list of models with explicit ordering and a row limit. |
| Skip a large JSON column | `select(Model, ["id", "title"], limit=20)` | A list of dictionaries containing the requested fields, without full model validation. |
| Check for matches or count them | `exists()` or `count()` | SQLite answers without sending every row to the application. |
| Validate each row during aggregation or export | `stream_query()` | One snapshot with model conversion in pages. |
| Export every row without large JSON fields | `stream_select(Model, ["title"])` | Decode only the requested fields and iterate over dictionaries. |

## Synchronous example

Each example runs independently. Gaps in the keys are fine. The first example returns three matching rows in ascending order, fetching at most two at a time.

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite


class Item(BaseModel):
    id: int
    price: int


with NyanSQLite(":memory:") as db:
    db.register(Item)
    db.insert_many([
        Item(id=8, price=400),
        Item(id=1, price=100),
        Item(id=4, price=200),
        Item(id=6, price=300),
    ])
    total = 0
    with db.stream_query(Item, price__gte=200, page_size=2) as rows:
        for item in rows:
            print(item.id)  # 4, 6, 8
            total += item.price
    assert total == 900

    with db.stream_select(Item, ["price"], desc=True, page_size=1, limit=2) as rows:
        for row in rows:
            print(row)  # {"price": 400}, {"price": 300}
```

## Asynchronous example

Open `stream_query()` with `async with` and consume it with `async for` in the same task. Do not `await` the method call itself.

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import NyanSQLiteAIO


class Item(BaseModel):
    id: int
    price: int


async def main():
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(Item)
        await db.insert_many([Item(id=1, price=100), Item(id=2, price=200)])
        async with db.stream_query(Item, "price > 0", page_size=1) as rows:
            async for item in rows:
                print(item.id)  # 1
                break
        assert await db.count(Item) == 2

        async with db.stream_select(Item, ["price"], desc=True, limit=1) as rows:
            async for row in rows:
                print(row)  # {"price": 200}


asyncio.run(main())
```

## Filters and validation

- Supply a single integer primary key. Use `id: int` or name an integer field in `__nyan_primary_key__`. Annotations such as `Annotated[int, ...]` and `Optional[int]` also work.
- Use the same simple comparisons and keyword operators as `query()`, including `__gte` and `__in`. Primary keys are ascending by default. Pass `desc=True` for descending order. This option takes a boolean. For `bytearray` and `memoryview` filter values, all pages use the contents captured on entry. Use `query()` or `select()` for `order_by` or `offset`.
- `limit` caps the total rows across all pages. The default `None` returns all matches. Zero checks the arguments and declared model, then yields no rows without reading the table. Supply a nonnegative integer, excluding `bool`.
- `page_size` defaults to 128 and accepts integers from 1 to 1,024, excluding `bool`. Invalid `page_size`, `limit` or `desc` values and unsupported keys raise `QueryValidationError`. Unregistered models raise `ModelNotRegisteredError`. Unknown fields raise `FieldNotFoundError`.
- `stream_query()` uses the same decoding and model validation as `query()` on each page. If validation fails, iteration raises the error before yielding any row from that page. Files already written remain changed. To publish only complete exports, write to a temporary file and replace the destination on success.
- `stream_select()` applies the same per-field decoders as `select()` and skips full model validation. Pass a nonempty `list[str]` of distinct field names in `fields`. Malformed lists raise `QueryValidationError`. Unknown fields raise `FieldNotFoundError`. The stream fetches the key internally for paging and only includes it in the dictionary if requested in `fields`.
- Unless `limit=0`, the first iteration checks that the table still has a single `INTEGER PRIMARY KEY`. A mismatched key definition or a non-integer stored key raises `SchemaMismatchError`. SQLite can allow NULL in an existing column declared `INTEGER PRIMARY KEY DESC`. A NULL key in the filtered, limited result triggers this error even at a descending page boundary.

## Snapshot and cleanup

1. The primary key check on first iteration establishes the snapshot. Each subsequent page continues from the previous page’s last key in the same transaction (`>` ascending, `<` descending). Commits from other connections made after that first read stay out of the results. Inside `atomic()`, the stream shares the outer transaction’s snapshot.
2. Consume rows on the thread or task that opened the block. Iterating from a different thread or task raises `RuntimeError`. Avoid modifying data or the schema through the same connection during a scan. Waiting for another task that needs this connection can deadlock.
3. `break` exits the loop. Leave the enclosing `with` or `async with` block to run cleanup, including on early exit, exceptions or cancellation. Keep the iterator inside its block. An outer `atomic()` transaction stays open.

## Memory and concurrent writes

Smaller pages reduce the number of wide rows in memory and increase the number of SQL calls. Using `list(rows)` or retaining every result in the consumer grows memory usage with the total row count. The page size places no bound on bytes or transaction duration. For a result that fits in one page or contains wide rows, peak memory can match or exceed that of a list query.

In WAL mode, other connections can write while you read. A long read may delay checkpoints and let the WAL file grow. Other journal modes may cause writers to wait at commit. Keep slow network transfers outside the block. If changes between pages are acceptable, use independent calls such as `query(Item, id__gt=last_id, order_by="id", limit=128)` and save the last processed ID. Separate calls can see different snapshots.

## Compare read times locally

Install the release candidate and `pytest-benchmark`, then run this command from the repository root.

```bash
python -m pytest tests/test_benchmark.py -k read_ids --benchmark-only
```

The benchmark loads 1,024 rows, each containing a 1,024-character string and a JSON value, into an in-memory database. It checks the sum of IDs read in primary key order. `query()` and `stream_query()` validate full models. `select()` and `stream_select()` read only the ID column. Each pair compares a single list with pages of 128 rows. This benchmark measures processing time. Measure memory use and disk I/O separately.
