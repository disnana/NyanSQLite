# NyanSQLite API Reference

Complete documentation for the Pydantic-native `NyanSQLite` class.

## Class: `NyanSQLite`

```python
class NyanSQLite:
    def __init__(self, path: str = ":memory:", wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None) -> None: ...
```

### Constructor

- `path` (str): Path to the database file. Defaults to an in-memory database (`:memory:`).
- `wal` (bool): Whether to enable WAL (Write-Ahead Logging) mode. Defaults to `True`.
- `strict_deserialization` controls malformed JSON and date handling. Set `True` to raise `ValueError`. The default `False` warns and returns the raw value. Subsequent [model validation](../guide/validation.md) can still fail.
- Set `statement_cache_size` to a nonnegative integer to choose the number of SQL statements to cache. Zero disables caching. `None` uses the backend default.

### `NyanSQLiteAIO`

`NyanSQLiteAIO` accepts the same options. See [async operations](../guide/async.md) and [streaming reads](../guide/streaming.md).

---

## Core Methods

### `register`
```python
def register(self, model: type[BaseModel], *, on_mismatch="error", allow_destructive=False, backup=None, fill=None) -> None
```
Registers a Pydantic model and automatically creates the corresponding table, indexes, and FTS5 virtual table.

By default, schema mismatches raise `SchemaMismatchError`. In 1.3.0rc1, if another connection changes columns after registration, generated SQL raises a backend error when referencing a missing ordinary column. See [registration and migration](../guide/error_handling.md).

### `insert`
```python
def insert(self, obj: M) -> M
```
Inserts a model instance into the database.

### `insert_many`
```python
def insert_many(self, objs: list[M]) -> int
```
Inserts a list of one model type in a single transaction and returns the count. An empty list returns zero. Mixing model types raises `TypeError`.

### `query`
```python
def query(self, model: type[M], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[M]
```
Searches for data using Django-like filtering and returns a list of model instances.

- `filters`: String-based filters like `"age > 20"`. Since v1.1.4dev1, only explicit simple comparisons are supported for safety.
- `kwargs`: Keyword-based filters like `name="Alice"`, `views__gte=100`.
- `limit` / `offset`: Constraints for the number of results and starting position.
- `order_by`: Field name to sort by.
- `desc`: If `True`, sorts in descending order.

### `stream_query`

```python
db.stream_query(model, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1 (release candidate)**. Open with `with` to iterate over validated models using the same filters as `query()`. With `NyanSQLiteAIO` use `async with` and `async for`. Iterate inside the block on the thread or task that opened it.

- Register a model with a single integer primary key. The default order is ascending. Set `desc=True` for descending order. Custom `order_by` and `offset` are unsupported.
- `page_size` takes an integer from 1 to 1,024. `limit` caps the entire result and takes a nonnegative integer or `None`. Neither accepts `bool`. `desc` takes a `bool`.
- The first iteration checks the stored primary key definition. All pages share one snapshot. A zero `limit` skips the table read. Leave the block promptly, even on early exit. An enclosing `atomic()` transaction remains open.

[Examples, validation errors and WAL considerations](../guide/streaming.md)

### `stream_select`

```python
db.stream_select(model, fields, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1 (release candidate)**. Use the same filters, paging options and context managers as `stream_query()`. Each row is a dictionary decoded like `select()`, without full model validation. The stream reads the primary key internally and only returns requested fields.

`fields` must be a nonempty `list[str]` of distinct names. Malformed lists raise `QueryValidationError` and unknown fields raise `FieldNotFoundError`. [Sync and async examples](../guide/streaming.md)

### `get`
```python
def get(self, model: type[M], *filters: str, **kwargs: Any) -> Optional[M]
```
Retrieves the first record matching the criteria. Returns `None` if not found.

### `update`
```python
def update(self, model: type[BaseModel], where: dict[str, Any], **fields: Any) -> int
```
Updates records matching the `where` criteria with the specified `fields`.

### `delete`
```python
def delete(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```
Deletes records matching the criteria.

---

## Search and Aggregation

### `search`
```python
def search(self, model: type[M], query: str, *, limit: Optional[int] = None) -> list[M]
```
Executes a full-text search using FTS5. Targets fields annotated with `Searchable`.

### `count`
```python
def count(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```
Returns the count of records matching the criteria.

### `exists`
```python
def exists(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> bool
```
Checks if any record matches the criteria.

### `select`
```python
def select(self, model: type[BaseModel], fields: list[str], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[dict[str, Any]]
```
Retrieves only specific fields and returns them as a list of dictionaries.

---

## Maintenance and Management

### `rebuild_fts`
```python
def rebuild_fts(self, model: type[BaseModel]) -> None
```
Rebuilds the full-text search (FTS5) index.

### `vacuum`
```python
def vacuum(self) -> None
```
Runs the SQLite `VACUUM` command to optimize the database file size.

### `plan_migration`

`db.plan_migration(Model, fill=None)` returns a plan without changing the database. Inspect the SQL with `plan.sql`.

### `migrate`

`db.migrate(Model, backup=True)` creates a backup before applying changes. Dropping columns and other destructive changes require `allow_destructive=True`. Register the model after migration. See [migration constraints and steps](../guide/error_handling.md).

### `atomic`

Group operations using `with db.atomic():` or `async with db.atomic():`. Nested blocks use savepoints. See [transactions](../guide/transactions.md).

### `execute_raw`

`db.execute_raw(sql, params)` runs the supplied SQL. Bind values using placeholders. It skips model column qualification and decoding.

### `close`
```python
def close(self) -> None
```
Closes the database connection.

### `backend`

The `db.backend` property returns the backend name (`"apsw"` or `"sqlite3"`). Manage transactions with [`atomic()`](../guide/transactions.md).

### `registered_models`

`db.registered_models()` returns a `list[str]` of registered model names.
