---
outline: [2, 3]
---

# NyanSQLite API Reference

Complete documentation for the Pydantic-native NyanSQLite class.

## NyanSQLite

```python
class NyanSQLite(path: str = ':memory:', wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None, busy_timeout_ms: Optional[int] = None, *, accelerator: Literal['python', 'rust', 'auto'] = 'python')
```

- `path` (str): Path to the database file. Defaults to an in-memory database (`:memory:`).
- `wal` (bool): Whether to enable WAL (Write-Ahead Logging) mode. Defaults to `True`.
- `strict_deserialization` controls malformed JSON and date handling. Set `True` to raise `ValueError`. The default `False` warns and returns the raw value. Subsequent [model validation](./validation) can still fail.
- Set `statement_cache_size` to a nonnegative integer to choose the number of SQL statements to cache. Zero disables caching. `None` uses the backend default.
- **RC3.** `busy_timeout_ms=None` preserves the driver default on connection. Set an integer from `0` to `2**31 - 1` for SQLite lock waits in milliseconds. Zero disables waiting. Booleans are invalid.
- **Development build 2.0.0a1.** Both clients accept [`accelerator`](./accelerator) by keyword only. `"python"` (default) skips the extension import, `"auto"` uses Python only if the extension itself is absent, and `"rust"` requires the extension. Other values raise `ValueError`. An extension load failure or incompatibility raises `AcceleratorUnavailableError` before opening the database.

## NyanSQLiteAIO

```python
class NyanSQLiteAIO(path: str = ':memory:', wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None, busy_timeout_ms: Optional[int] = None, *, max_pending_operations: Optional[int] = None, admission_timeout: Optional[float] = None, accelerator: Literal['python', 'rust', 'auto'] = 'python')
```

In addition to the shared options, **RC3** accepts keyword-only `max_pending_operations=None` (a positive integer limits admissions) and `admission_timeout=None` (seconds to wait with a limit in place, `0` rejects immediately when full). Invalid values or a timeout without a slot limit raise `ValueError`. Both immediate rejection and expiry raise `AdmissionTimeoutError` before the call reaches SQLite. Connection setup is synchronous. [Async operations](./async) · [RC3 examples](./scale_options)

### `get_admission_stats`

**RC3, async client only.** Call `db.get_admission_stats()` without `await` for a dictionary of settings, current `waiting` and `active` counts and cumulative `admitted`, `timed_out`, `cancelled_waiting` and `cancelled_active` counts.

---

The signatures below show the synchronous client. With the async client, await reads, writes and `close()`. Use `async with` for `stream_many()`, `stream_query()`, `stream_select()` and `atomic()`. Access `registered_models()` and `db.backend` directly.

## Connection properties

### `backend`

The `db.backend` property returns the backend name (`"apsw"` or `"sqlite3"`). Manage transactions with [`atomic()`](./transactions).

### `accelerator`

In the development build, `db.accelerator` reports the active implementation (`"python"` or `"rust"`). `db.backend` still identifies the SQLite driver.

### `accelerator_info`

In the development build, `db.accelerator_info` is an immutable `AcceleratorInfo`. `requested` records the requested mode, `active` the selected implementation and `version` the extension version (`None` under Python). `reason` is `"explicit"` for a direct choice. In auto mode it is `"available"` when Rust is active or `"not-installed"` when the extension is missing. Read the properties without `await` on both clients.

---

## Core Methods

### `register`

```python
def register(model: type[BaseModel], *, on_mismatch: str = 'error', allow_destructive: bool = False, backup: bool | str | os.PathLike[str] | None = None, fill: Optional[Mapping[str, Any]] = None) -> None
```

Registers a model and creates its table, indexes and FTS5 virtual table. Table names are derived from class names. There is no `__tablename__` override. Starting with RC2, NyanSQLite commits automatic migration and index creation together. Unverified FTS ownership and conflicting index definitions block registration.

By default, schema mismatches raise `SchemaMismatchError`. If another connection changes columns after registration, generated SQL raises a backend error when referencing a missing ordinary column. See [registration and migration](./error_handling).

---

### `close`

```python
def close() -> None
```

Closes the database connection. In RC3, call `await db.close()` after leaving async `atomic()` and streaming blocks. A call from the owning task inside the block raises `RuntimeError`. See [async shutdown](./async).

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

Persists the validated values of the requested fields on matching records. If rows require different values, `QueryValidationError` stops the update. See [validation](./validation).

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

Open with `with` to iterate over validated models using the same filters as `query()`. With `NyanSQLiteAIO` use `async with` and `async for`. Iterate inside the block on the thread or task that opened it.

Filter on a field sharing an option name with a positional mapping, as in `db.stream_query(Item, {"page_size": 1}, page_size=128)`. Duplicate filter keys and a parameter count exceeding the SQL limit including continuation raise `QueryValidationError`.

- Register a model with a single integer primary key. The default order is ascending. Set `desc=True` for descending order. Custom `order_by` and `offset` are unsupported.
- `page_size` takes an integer from 1 to 1,024. `limit` caps the entire result and takes a nonnegative integer or `None`. Neither accepts `bool`. `desc` takes a `bool`.
- The first iteration checks the stored primary key definition. All pages share one snapshot. A zero `limit` skips the table read. Leave the block promptly, even on early exit. An enclosing `atomic()` transaction remains open.

[Examples, validation errors and WAL considerations](./streaming)

---

### `stream_many`

```python
db.stream_many(model, keys, *, page_size=256, chunk_size=900, require_all=False)
```

**RC3.** Use `with` or `async with` and iterate on the opening thread or task. Pass a synchronous iterable matching a single `int`, `str` or `bytes` primary key. Read 1 to 1,024 keys per page in input order on one snapshot. `chunk_size` is a positive integer limiting keys per statement. Duplicates share a model within a page. Missing keys yield `None`. With `require_all=True`, `KeyError` precedes the first result of a page containing a missing key. Earlier pages remain delivered. [Examples](./scale_options)

---

### `stream_select`

```python
db.stream_select(model, fields, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

Use the same filters, paging options and context managers as `stream_query()`. Each row is a dictionary decoded like `select()`, without full model validation. The stream reads the primary key internally and only returns requested fields.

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

### `select_as`

```python
db.select_as(model, result_model, *, fields=None, where=None, order_by=None, desc=False, limit=None, offset=None)
```

Decode selected fields from a registered model and validate the list against the result model. Only register the source. Inference uses string validation aliases or field names. Supply source names in `fields` for complex aliases. On validation failure, each `loc` in `ValidationError` starts with a result row index. [Examples and constraints](./read_options)

---

### `aggregate`

```python
db.aggregate(model, field, *, functions=("count", "sum", "min", "max"), where=None)
```

Compute statistics for one int or float field in SQL. Return a dictionary keyed by the requested function names. Nullable fields are supported. NULL is ignored. With no values, count is zero and the other results are `None`. This skips per-row validation. [Examples and constraints](./read_options)

---

### `get_many`

```python
db.get_many(model, keys, *, require_all=False, chunk_size=900)
```

Pass a list or tuple of keys matching the single int, str or bytes primary key. Read chunks in one transaction and return a list in input order. Duplicate positions share an instance. Missing keys produce `None` or, with `require_all=True`, a `KeyError` for the first missing key. Strings match exactly. [Examples and constraints](./read_options)

---

### `page_after`

```python
db.page_after(model, *, order_by, after=None, desc=False, limit=50, where=None, fields=None)
```

Order by a list or tuple of non-null int or str fields ending in the single integer primary key. Returns `(rows, next_after)` with a limit of 1–1,024 rows. Set `fields` for dictionaries or omit it for models. Stop at `None`, otherwise pass the tuple as `after` with the same filters and ordering. [Examples and constraints](./read_options)

---

### `select`

```python
def select(model: type[BaseModel], fields: list[str], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[dict[str, Any]]
```

Decode selected fields into a list of dictionaries. Empty lists raise `QueryValidationError`. Repeated fields produce one dictionary key each, while `stream_select()` rejects duplicates. The async coroutine copies the list before its first wait once it starts running.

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

### `get_storage_stats`

```python
def get_storage_stats() -> StorageStats
```

**RC3.** `db.get_storage_stats()` (async client, `await db.get_storage_stats()`) returns a dictionary for the `main` database containing `page_size`, `page_count`, `freelist_count`, `logical_bytes`, `reusable_bytes`, `journal_mode` and file observations `database_bytes`, `wal_bytes`, `shm_bytes`, `filesystem_free_bytes`. This read-only estimate reports `None` for file values in memory or on individual lookup failure. Missing WAL and SHM files count as `0`. [Migration space](./scale_options)

---

### `plan_migration`

```python
def plan_migration(model: type[BaseModel], *, fill: Optional[Mapping[str, Any]] = None) -> MigrationPlan
```

`db.plan_migration(Model, fill=None)` returns a plan without changing the database. Check `plan.blocked` for reasons to stop and `plan.has_destructive` for changes requiring permission. `plan.sql` omits Python copy operations and checks.

**RC3.** `MigrationPlan.requires_rebuild` is `True` if the steps include `rebuild_table` or `rebuild_fts`.

---

### `migrate`

```python
def migrate(model: type[BaseModel], *, allow_destructive: bool = False, dry_run: bool = False, backup: bool | str | os.PathLike[str] | None = None, fill: Optional[Mapping[str, Any]] = None) -> MigrationPlan
```

`db.migrate(Model, backup=True)` creates a backup before applying changes. Dropping columns and other destructive changes require `allow_destructive=True`. Existing indexes matching the model are restored during a rebuild. Register the model after migration to create any new indexes. See [migration constraints and steps](./error_handling).

---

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

### `atomic`

Group operations using `with db.atomic():` or `async with db.atomic():`. Nested blocks use savepoints. See [transactions](./transactions).

---
