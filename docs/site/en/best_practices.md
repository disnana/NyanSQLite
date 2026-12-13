# NyanSQLite Best Practices

A comprehensive guide for using NyanSQLite effectively in production environments.

## Performance Optimization

### Use `insert_many` for Bulk Inserts

Pass a list of one model type to `insert_many()` to save per-row commits. Split large lists in your application to limit memory. Wrap all batches in `atomic()` if they must roll back together.

```python
# ✅ Best Practice: Bulk Insert
users = [User(id=i, username=f"User{i}") for i in range(1000)]
db.insert_many(users)
```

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

For a consistent full scan, try [streaming reads](./streaming) in 1.3.0rc1 (release candidate). Choose `stream_query()` when you need whole-model validation or `stream_select()` when dictionaries let you skip large columns. For a small list view, `query()` or `select()` with a `limit` keeps the read short.

## Security

### Automatic Parameterization

Use keyword filters in `query()`, `get()` and `delete()`. With `execute_raw()`, use `?` placeholders for values and pass those values separately.

### Data Integrity

Define constraints with `Field` to validate input when creating Pydantic models. Consider `ConfigDict(validate_assignment=True)` if your application assigns new values after construction.

## Operations and Maintenance

### Regular `vacuum`

Frequent deletions can leave empty space (fragmentation) within the SQLite database file. Periodically run `db.vacuum()` to optimize the file and reduce its size.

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
5. ✅ Periodically optimize the database with `vacuum`.
