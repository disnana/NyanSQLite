# NyanSQLite Best Practices

Choose the result shape, validation scope and snapshot lifetime before comparing performance.

## Match the read to the work required

| Task | First option | When to change |
| --- | --- | --- |
| Return a few columns to an API | Use `select()` for dictionaries. | Try RC2 `select_as()` for types and aliases. Use `query()` for whole-row constraints. |
| Report an amount | Request just the functions needed in RC2 `aggregate()`. | Use `count()` to include pending rows. If validators adjust values, aggregate after model validation. |
| Load related records | Use `query(..., id__in=ids)` for a filtered list. | RC2 `get_many()` preserves positions and misses. Duplicate keys share a model instance. |
| Process a long sequence of IDs | RC3 [`stream_many()`](./scale_options) reads keys in request order. | Duplicates share a model within a page. Choose `get_many(require_all=True)` to check every key before returning any result. |
| Show recent history | Use RC2 `page_after()` with timestamp and integer key together. | For a consistent export, keep the entire read in a short snapshot. |

See [sync and async examples and options](./read_options). Match production row counts, widths, indexes and duplicate rates. Measure end-to-end time and peak memory, including writes.

## Performance Optimization

### Use `insert_many` for Bulk Inserts

Use `insert()` for a single record. For a list of validated instances of one registered class, use `db.insert_many(users)` or `await db.insert_many(users)` on the async client. Each call groups the inserts in one transaction and returns the count. An empty list returns `0`. Mixing classes, even a parent and subclass, raises `TypeError`. Split large lists in your application to limit memory. Wrap all batches in `atomic()` if they must roll back together.

```python
# Run on a sync connection after registering User as defined below.
users = [User(id=i, username=f"User{i}") for i in range(1000)]
written = db.insert_many(users)
assert written == len(users)
```

**1.x prototype after RC3.** When all columns can be read directly from supported fields such as `int` and `str`, both clients pair columns with encoders once per call and pass one row at a time to SQLite in input order. The async client runs conversion and writes in a worker thread.

Models with custom serializers, field exclusions or `serialize_by_alias=True` still use `model_dump()`. Rows retain their order even when the emitted columns vary. A conversion error or constraint violation rolls back the batch. The client chooses the processing method automatically.

### Leveraging Indexes

For frequent filters that match a small share of rows, try a B-tree index with `Indexed[T]`. Measure read time alongside write time and file size.

```python
class User(BaseModel):
    id: int
    username: Indexed[str]
```

### Proper Use of Full-Text Search

Use `Searchable[str]` to create an FTS5 index for token or phrase searches. Results can differ from substring matches with `LIKE`. Test representative text and search terms in the target language.

```python
class Article(BaseModel):
    title: Searchable[str]
    body: Searchable[str]
```

### Read Only the Columns You Need

For list views that do not need full models, use `select()` to avoid decoding unused JSON fields and constructing Pydantic objects.

```python
summaries = db.select(Article, ["title"], limit=20)
```

### Batch Small Async Reads

When fetching many IDs, prefer one `__in` query over awaiting `get()` for every ID. Split very large ID lists to stay within SQLite's variable limit.

```python
async def load_users(db, user_ids):
    return await db.query(User, id__in=user_ids)
```

### Continue From the Last Row for Deep Pages

Large offsets scan past earlier rows. For a list ordered by a unique primary key, continue after the final ID of the previous page.

```python
first_page = db.query(User, order_by="id", limit=20)
next_page = (
    db.query(User, id__gt=first_page[-1].id, order_by="id", limit=20)
    if first_page else []
)
```

### Choose the validation scope and snapshot lifetime

For a consistent full scan, try [streaming reads](./streaming). Choose `stream_query()` when you need whole-model validation or `stream_select()` when dictionaries let you skip large columns. For a small list view, `query()` or `select()` with a `limit` keeps the read short.

## Security

### Automatic Parameterization

Use keyword filters in `query()`, `get()` and `delete()`. With `execute_raw()`, use `?` placeholders for values and pass those values separately.

### Data Integrity

Define constraints with `Field` to validate input when creating Pydantic models. Consider `ConfigDict(validate_assignment=True)` if your application assigns new values after construction.

## Operations and Maintenance

### Reclaiming disk space with `vacuum`

SQLite reuses freed space for subsequent writes. To shrink the file, check free pages and available temporary disk space, close transactions and schedule `db.vacuum()` during a maintenance window.

### Backups

SQLite's `VACUUM INTO` creates a consistent copy, including committed writes. The destination file must not already exist, and the command must run outside a transaction.

```python
db.execute_raw("VACUUM INTO ?", ("backup.db",))
```

## Design Patterns

### Shared Models

If multiple applications share the same database, consolidate model definitions into a separate module and import it into each application.

### Use Context Managers

Always initialize NyanSQLite using a `with` statement to ensure resources are properly released.

```python
with NyanSQLite("app.db") as db:
    db.register(MyModel)
    # ... operations
```

## Summary

1. ✅ Use `insert_many` for bulk data insertion.
2. ✅ Specify `Indexed` for fields that are searched frequently.
3. ✅ Use `Searchable` (FTS5) for text-heavy searches.
4. ✅ Always manage resources with a context manager.
5. ✅ Weigh disk savings against downtime before running `vacuum`.
