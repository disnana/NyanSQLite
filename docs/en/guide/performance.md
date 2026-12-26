# Measuring NyanSQLite reads and writes

## Compare read methods

Using the [invoice example](read_options.md), compare totals for the same shop and exclude NULL amounts consistently. For an empty input SQLite returns `None` for `sum`, while Python returns 0 for `sum([])`. Choose a common rule before comparing results. A plain `select()`, a typed `select_as()` and a SQL `aggregate()` have different validation costs.

For `get_many()`, vary the fraction of repeated and missing keys. For `page_after()`, vary the number of tied timestamps and the starting position. Check the order and count before and after adding an index and record first-page and subsequent-page times separately.

For 1.3.0 [`stream_many()`](scale_options.md), use the same keys as for `get_many()`. Vary `page_size` and `chunk_size` independently. Measure time to first row, time to consume all rows and peak memory. Record whether the measurements include building input and output lists.

## Fetch only what you need

- Use `db.exists(Article, author="neko")` for a yes/no check or `db.count(Article, author="neko")` for the number of matches.
- For a title list, `db.select(Article, ["title"], order_by="id", limit=20)` skips large fields such as the article body. Use `query()` when the application needs full Pydantic model validation.
- Consider `Indexed[T]` for columns used in frequent filters. Measure the effect on reads alongside the cost of maintaining the index during writes and the extra storage it requires.

## Choose a page size and snapshot lifetime

[`stream_query()` and `stream_select()`](streaming.md) read a table with a single integer primary key from one snapshot. They suit exports and aggregations where the consumer releases processed rows. For an interactive list, independent page requests free the connection while the user decides what to view next.

The following example assumes a registered `Article` model with `id: int` as its primary key. Request the next page after processing the first.

```python
page = db.query(Article, order_by="id", limit=20)
if page:
    next_page = db.query(Article, id__gt=page[-1].id, order_by="id", limit=20)
```

Outside a shared transaction, changes from other connections can appear on the next page. For descending order, combine `desc=True` with `id__lt`.

## Keep comparisons meaningful

- Consider `insert_many()` for multiple inserts. Use [`atomic()`](transactions.md) for operations that need to commit together. Committing every row individually changes how much work a failure can undo.
- Record `db.backend`, Python and SQLite versions, row count and width, hit rate, indexes, WAL settings and concurrent writers. Keep in-memory trials separate from file-backed writes.
- Check that row counts and aggregates agree. Compare time to first row, total processing time, peak memory and WAL size. For a stream, time the consumer through the end of the context block. Timing only the entry into the block misses the row reads.
- Vary `page_size` to measure the balance between SQL calls and rows in memory. List reads can use less memory for small results or wide rows. Measure Python allocations reported by `tracemalloc` separately from process memory, which also includes SQLite.

[API reference](../api/nyansqlite.md) · [Best practices](best_practices.md)

## Example RC2 measurements

Install RC2 in an isolated environment and run `python scripts/benchmark_read_options.py` from the repository. The [script](../../../scripts/benchmark_read_options.py) checks equivalent outputs. One synchronous, warm WAL connection held 16,384 rows on Linux x86_64, CPython 3.12.14 with APSW 3.54.1 and standard sqlite3. We alternated 11 timed rounds after three warm-ups per method.

Median times for repeated `get` calls on 128 keys were about four times those for `get_many`. Selecting and reducing 8,192 rows in Python took about 2.4 times as long as `aggregate`. With a composite index and a known cursor, OFFSET 8,128 took about 1.8 times as long as `page_after`. The baseline was faster for the first page, a single key and eight-row aggregates. Choose `select_as` to centralize validation and aliases. At 256 rows, manual projection with a reused TypeAdapter was faster. Measure async, cold-cache and concurrent workloads separately.
