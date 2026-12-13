---
outline: [2, 3]
---

# NyanSQLite API Reference

Complete documentation for the Pydantic-native NyanSQLite class.

## NyanSQLite

```python
class NyanSQLite(path: str = ':memory:', wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None)
```

- `path` (str): Path to the database file. Defaults to an in-memory database (`:memory:`).
- `wal` (bool): Whether to enable WAL (Write-Ahead Logging) mode. Defaults to `True`.
- `strict_deserialization` controls malformed JSON and date handling. Set `True` to raise `ValueError`. The default `False` warns and returns the raw value. Subsequent [model validation](./validation) can still fail.
- Set `statement_cache_size` to a nonnegative integer to choose the number of SQL statements to cache. Zero disables caching. `None` uses the backend default.

## NyanSQLiteAIO

```python
class NyanSQLiteAIO(path: str = ':memory:', wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None)
```

`NyanSQLiteAIO` accepts the same options. See [async operations](./async) and [streaming reads](./streaming).

The signatures below show the synchronous client. With the async client, await reads, writes and `close()`. Use `async with` for `stream_query()`, `stream_select()` and `atomic()`. Access `registered_models()` and `db.backend` directly.

The `db.backend` property returns the backend name (`"apsw"` or `"sqlite3"`). Manage transactions with [`atomic()`](./transactions).

---

## Core Methods

### `register`

```python
def register(model: type[BaseModel], *, on_mismatch: str = 'error', allow_destructive: bool = False, backup: bool | str | os.PathLike[str] | None = None, fill: Optional[Mapping[str, Any]] = None) -> None
```

Registers a Pydantic model and automatically creates the corresponding table, indexes, and FTS5 virtual table.

By default, schema mismatches raise `SchemaMismatchError`. In 1.3.0rc1, if another connection changes columns after registration, generated SQL raises a backend error when referencing a missing ordinary column. See [registration and migration](./error_handling).

---

### `close`

```python
def close() -> None
```

Closes the database connection.

---

### `registered_models`

```python
def registered_models() -> list[str]
```

`db.registered_models()` returns a `list[str]` of registered model names.

---

## CRUD Operations

### `insert`

```python
def insert(obj: M) -> M
```

Inserts a model instance into the database.

---

### `insert_many`

```python
def insert_many(objs: list[M]) -> int
```

Inserts a list of one model type in a single transaction and returns the count. An empty list returns zero. Mixing model types raises `TypeError`.

---

### `update`

```python
def update(model: type[BaseModel], where: dict[str, Any], **fields: Any) -> int
```

Updates records matching the `where` criteria with the specified `fields`.

::: tip Example
```python
db.update(User, where={"id": 1}, age=26, bio="updated")
```
:::

---

### `delete`

```python
def delete(model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```

Deletes records matching the criteria.

::: tip Example
```python
db.delete(User, id=42)
db.delete(User, "age > 50")
db.delete(Session, user_id=1, active=True)
```
:::

---

## Query & Search

### `get`

```python
def get(model: type[M], *filters: str, **kwargs: Any) -> Optional[M]
```

Retrieves the first record matching the criteria. Returns `None` if not found.

::: tip Example
```python
user = db.get(User, id=1)
user = db.get(User, "age > 30", name="Alice")
user = db.get(User, email="taro@example.com")
```
:::

---

### `stream_query`

```python
db.stream_query(model, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1 (release candidate)**. Open with `with` to iterate over validated models using the same filters as `query()`. With `NyanSQLiteAIO` use `async with` and `async for`. Iterate inside the block on the thread or task that opened it.

- Register a model with a single integer primary key. The default order is ascending. Set `desc=True` for descending order. Custom `order_by` and `offset` are unsupported.
- `page_size` takes an integer from 1 to 1,024. `limit` caps the entire result and takes a nonnegative integer or `None`. Neither accepts `bool`. `desc` takes a `bool`.
- The first iteration checks the stored primary key definition. All pages share one snapshot. A zero `limit` skips the table read. Leave the block promptly, even on early exit. An enclosing `atomic()` transaction remains open.

[Examples, validation errors and WAL considerations](./streaming)

---

### `stream_select`

```python
db.stream_select(model, fields, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1 (release candidate)**. Use the same filters, paging options and context managers as `stream_query()`. Each row is a dictionary decoded like `select()`, without full model validation. The stream reads the primary key internally and only returns requested fields.

`fields` must be a nonempty `list[str]` of distinct names. Malformed lists raise `QueryValidationError` and unknown fields raise `FieldNotFoundError`. [Sync and async examples](./streaming)

---

### `query`

```python
def query(model: type[M], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[M]
```

Searches for data using Django-like filtering and returns a list of model instances.

- `filters`: String-based filters like `"age > 20"`. Since v1.1.4dev1, only explicit simple comparisons are supported for safety.
- `kwargs`: Keyword-based filters like `name="Alice"`, `views__gte=100`.
- `limit` / `offset`: Constraints for the number of results and starting position.
- `order_by`: Field name to sort by.
- `desc`: If `True`, sorts in descending order.

::: tip Example
```python
db.query(User)
db.query(User, age=25)
db.query(User, "age > 20", limit=10)
db.query(User, age__gte=20, limit=10)
db.query(User, order_by="name", desc=True)
db.query(User, order_by="id", limit=20, offset=40)
```
:::

---

### `select`

```python
def select(model: type[BaseModel], fields: list[str], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[dict[str, Any]]
```

Retrieves only specific fields and returns them as a list of dictionaries.

::: tip Example
```python
db.select(Article, ["title", "views"], author="neko", order_by="views", desc=True)
db.select(Article, ["title"], "views > 100")
```
:::

---

### `search`

```python
def search(model: type[M], query: str, *, limit: Optional[int] = None) -> list[M]
```

Executes a full-text search using FTS5. Targets fields annotated with `Searchable`.

::: tip Example
```python
db.search(Article, "python sqlite")
db.search(Article, "python sqlite", limit=5)
```

```python
db.search(Article, "title:python")
```
:::

---

### `count`

```python
def count(model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```

Returns the count of records matching the criteria.

::: tip Example
```python
total  = db.count(User)
adults = db.count(User, "age >= 18")
adults = db.count(User, age__gte=18)
```
:::

---

### `exists`

```python
def exists(model: type[BaseModel], *filters: str, **kwargs: Any) -> bool
```

Checks if any record matches the criteria.

::: tip Example
```python
if db.exists(User, email="taro@example.com"):
    ...
```
:::

---

## Maintenance

### `rebuild_fts`

```python
def rebuild_fts(model: type[BaseModel]) -> None
```

Rebuilds the full-text search (FTS5) index.

---

### `vacuum`

```python
def vacuum() -> None
```

Runs the SQLite `VACUUM` command to optimize the database file size.

---

## Raw SQL Execution

### `execute_raw`

```python
def execute_raw(sql: str, params: tuple = ()) -> list[dict[str, Any]]
```

`db.execute_raw(sql, params)` runs the supplied SQL. Bind values using placeholders. It skips model column qualification and decoding.

::: tip Example
```python
db.execute_raw("SELECT count(*) AS n FROM user WHERE age > ?", (18,))
```
:::

---

## Other Methods

### `plan_migration`

```python
def plan_migration(model: type[BaseModel], *, fill: Optional[Mapping[str, Any]] = None) -> MigrationPlan
```

Return the steps needed to bring an existing table in line with ``model`` without
changing the database. Print the result or read ``plan.sql`` to review it.
``fill`` is the same mapping you would pass to ``migrate()``.

---

### `migrate`

```python
def migrate(model: type[BaseModel], *, allow_destructive: bool = False, dry_run: bool = False, backup: bool | str | os.PathLike[str] | None = None, fill: Optional[Mapping[str, Any]] = None) -> MigrationPlan
```

`db.migrate(Model, backup=True)` creates a backup before applying changes. Dropping columns and other destructive changes require `allow_destructive=True`. Register the model after migration. See [migration constraints and steps](./error_handling).

---

### `atomic`

Group operations using `with db.atomic():` or `async with db.atomic():`. Nested blocks use savepoints. See [transactions](./transactions).

---
