# Lists, aggregates, key lookups and pagination

Both clients in the **1.3.0rc3** release candidate support these reads. The examples use invoices to show how column selection, validation and snapshot lifetime affect the result. On stable 1.2.1, use the existing `select()`, `query()` and `count()` methods.

| Task | API | What to check |
| --- | --- | --- |
| Skip large fields and validate a summary | `select_as()` | Validates the result model. Use `query()` for full source model validation. |
| Count, sum, minimum and maximum of a numeric field | `aggregate()` | Ignores NULL. Use `count()` to count all matching rows. |
| Look up records in the order of an external list | `get_many()` | Retains input order and duplicates. Uses only the primary key. |
| Process many IDs in request order | [`stream_many()`](scale_options.md) (RC3) | Read a synchronous iterable in pages. Missing keys yield `None` by default. |
| Show the next page, including tied timestamps | `page_after()` | End the ordering with an integer primary key to break ties. |
| Validate or export every row from one snapshot | `stream_query()` or `stream_select()` | Holds the connection. Wait for user input outside the block. |

For `select_as()`, `aggregate()` and `page_after()`, pass a mapping such as `where={"shop": "a", "at_us__gte": 40}`. For a field called `limit`, write `where={"limit": 3}`. These methods reject string comparisons passed as filters. `get_many()` only uses primary keys.

## Try an invoice list

Shop a has three invoices. Two have a known amount. Two share the same timestamp, so the example uses the unique ID to order them.

```python
from typing import Optional

from nyansqlite import CompositeIndex, NyanSQLite
from pydantic import BaseModel, Field


class Invoice(BaseModel):
    __nyan_indexes__ = [CompositeIndex("shop", "at_us", "id")]
    id: int
    shop: str
    at_us: int
    cents: Optional[int]
    detail: str


class Summary(BaseModel):
    id: int
    total: Optional[int] = Field(alias="cents")


with NyanSQLite() as db:
    db.register(Invoice)
    db.insert_many([
        Invoice(id=1, shop="a", at_us=40, cents=100, detail="item A"),
        Invoice(id=2, shop="a", at_us=42, cents=None, detail="pending"),
        Invoice(id=3, shop="a", at_us=42, cents=200, detail="item B"),
        Invoice(id=4, shop="b", at_us=43, cents=400, detail="item C"),
    ])

    selected = {"shop": "a"}
    cards = db.select_as(Invoice, Summary, where=selected, order_by="id")
    assert [card.total for card in cards] == [100, None, 200]

    stats = db.aggregate(Invoice, "cents", where=selected)
    assert stats == {"count": 2, "sum": 300, "min": 100, "max": 200}
    count = db.count(Invoice, shop="a")
    assert count == 3

    details = db.get_many(Invoice, [3, 9, 3, 1], chunk_size=2)
    assert [item.id if item else None for item in details] == [3, None, 3, 1]
    assert details[0] is details[2]

    options = dict(order_by=("at_us", "id"), where=selected,
                   desc=True, limit=2, fields=["id"])
    first, cursor = db.page_after(Invoice, **options)
    assert first == [{"id": 3}, {"id": 2}] and cursor == (42, 2)
    if cursor is not None:
        last, cursor = db.page_after(Invoice, after=cursor, **options)
        assert last == [{"id": 1}] and cursor is None
```

## Validate selected columns

`select_as(Invoice, Summary)` reads the columns needed by the Pydantic result model `Summary` from the registered model `Invoice`. Only register `Invoice`. The example skips `detail` and maps `cents` to `total`. If decoded dictionaries are enough, use `select(Invoice, ["id", "cents"])`.

- With `fields=None`, column selection uses string validation aliases or field names. If the result model allows input by name, a missing alias column falls back to the field name. Defaults on the result model can supply optional fields missing from the source. For `AliasPath` or `AliasChoices`, name the source fields explicitly with a list such as `fields=["id", "cents"]`.
- Pass a nonempty list of distinct names for `fields`. The result model controls aliases, defaults and extra fields. A validation failure raises `pydantic.ValidationError` for the entire call. Each `loc` in `exc.errors()` starts with a zero-based result row index.
- `order_by` takes one field name. Set `desc`, `limit` and `offset` to choose the direction and range.

## Compute totals in SQL

`aggregate(Invoice, "cents", functions=("sum", "max"), where={"shop": "a"})` returns the requested statistics in a single statement. The default `functions` is `("count", "sum", "min", "max")`. Pick one or more of these lowercase names in a tuple or list without duplicates. Empty or all-NULL input returns 0 for `count` and `None` for the other functions.

Use an `int` or `float` column, including nullable columns. Booleans, dates, strings and JSON are unsupported. An integer sum outside SQLite's signed 64-bit range raises a backend error. Floating-point sums are approximate. Unexpected storage types raise `SchemaMismatchError`. The operation skips per-row model validation. If a model validator adjusts the amount, use `stream_query()` and add the validated values in Python.

## Preserve key order and missing positions

In **RC3**, [`stream_many()`](scale_options.md) can consume a key generator without building complete input and output lists.

Pass a list or tuple of keys matching the model's single primary key to `get_many()`. Supported types are `int`, `str` and `bytes`. Booleans are rejected. Integers must fit in signed 64 bits. String keys use exact `COLLATE BINARY` matching. Empty input returns `[]`. A missing position holds `None` by default. Set `require_all=True` to raise `KeyError` for the first missing key in input order. Duplicate positions share one model instance. Use `model_copy(deep=True)` if you need independent edits.

The client deduplicates keys and reads chunks in one transaction. `chunk_size` is a positive integer, defaults to 900 and is capped by the connection's parameter limit. The complete result stays in memory. If you also need a shop filter, use `query(Invoice, shop="a", id__in=[1, 3])` and specify the ordering separately.

## Request the next page

`page_after()` returns a pair containing the list of rows and the next position. Start with `after=None`. Stop when the next position is `None`.

- Pass a list or tuple of distinct fields as `order_by`. Use non-nullable `int` or `str` fields and end with the single integer primary key. Set `desc=True` to reverse all fields together.
- `limit` ranges from 1 to 1,024 and defaults to 50. The client fetches up to one extra row to detect a following page. By default it returns validated models. Pass `fields` to receive dictionaries of decoded columns. You can omit sort fields from the output.
- The next position is a tuple of stored values from the last returned row. Pass it unchanged as `after` with the same model, filters, ordering and direction. Model validators may have changed the values you see. Restart at the beginning if the filters change.
- Inserts, deletions and changes to the sort keys can affect later pages. To avoid skips or duplicates, group short reads inside `atomic()` or stream in integer primary key order. Try a composite index with equality filters first, followed by the order fields, and measure write costs too.

## Async client

Run this after defining `Invoice` and `Summary` above. All four methods use `await`. The example keeps the page and aggregate calls on the same task inside `atomic()` to share a snapshot.

```python
import asyncio

from nyansqlite import NyanSQLiteAIO


async def main():
    async with NyanSQLiteAIO() as db:
        await db.register(Invoice)
        await db.insert(Invoice(id=1, shop="a", at_us=40, cents=100, detail="item A"))
        async with db.atomic():
            page, cursor = await db.page_after(Invoice, order_by=("at_us", "id"))
            stats = await db.aggregate(Invoice, "cents", functions=("sum",))
        cards = await db.select_as(Invoice, Summary)
        items = await db.get_many(Invoice, [1, 2])
        assert page[0].id == 1 and cursor is None
        assert cards[0].total == stats["sum"] == 100
        assert items[1] is None


asyncio.run(main())
```

[Streaming reads](streaming.md) · [Transactions](transactions.md)
