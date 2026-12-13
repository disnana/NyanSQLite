---
outline: [2, 3]
---

# CHANGELOG

## [1.3.0.dev0] - Unreleased

### Added

- Added `stream_query()` and `stream_select()` to both clients. The former yields validated Pydantic models. The latter yields dictionaries of decoded fields and only includes the primary key when requested.
- Read a registered model with one integer primary key from a single snapshot. Set `page_size` to 1–1,024 rows (default 128), `desc=True` for descending order and `limit` for a total cap. Existing `query()` and `select()` calls still return lists.
- Exported the base exception as `from nyansqlite import NyanSQLiteError`. The existing `nyansqlite.exceptions` import remains available.

### Fixes and upgrade notes

- Qualified model columns in generated SQL. If a column is renamed or dropped after registration, SQLite’s double-quoted string compatibility (DQS) can no longer turn the missing column name into a literal and silently return incorrect values or matches. Column naming PRAGMAs preserve the requested dictionary keys in `select()`.
- Explicit `rowid`, `oid` and `_rowid_` model columns are checked before access. If one disappears, `SchemaMismatchError` prevents reading the hidden SQLite row ID.
- Disambiguated `search()` when an ordinary column shares a name with an FTS5 hidden column.
- Finish reading before changing the schema. A reference to a missing ordinary column now surfaces a backend error. Call `register()` to check the entire table against the model. `execute_raw()` and the connection’s DQS settings are unchanged.

### Security and optional dependencies

- Removed `orjson` from the direct dependencies of `[speed]`, `[dev]` and `[all]` after OSV reported security advisories for `orjson` 3.13.0 (`PYSEC-2026-4403` through `PYSEC-2026-4406`). All three extras remain available. NyanSQLite does not use `orjson` internally.
- If your application imports `orjson`, declare it directly in your project. Check the advisories for fixes and manage the version and updates in your application’s dependency files.

[Streaming guide](./streaming) · [Handling schema changes](./error_handling)

---

## [1.2.1] - 2026-12-09

### 🚀 Performance
- Sped up small asynchronous reads.

### Security
- Separated the `tox` runner from the development extra to remove vulnerable `filelock` versions from the project lockfile. CI installs `tox` with a patched `filelock`.

---

## [1.2.0] - 2026-11-19

### ✨ Added
- `migrate()` and `plan_migration()` (sync and async; `plan_migration()` also takes `fill=`) bring an existing table in line with a changed model. Added columns run directly; dropping columns, changing types, or adding NOT NULL need `allow_destructive=True`. Each migration runs in one transaction and rolls back on failure.
- Table rebuilds check that copied values fit the new column types before swapping tables, and keep `rowid` values for tables without an integer primary key.
- `__nyan_renames__ = {"new": "old"}` on a model renames columns without losing values. `fill={"column": value_or_function(row)}` supplies values for new or converted columns. Both are ignored once the column is migrated, so they can stay in start-up code.
- `register(model, on_mismatch="migrate")` runs `migrate()` before registering. The default `"error"` keeps the strict behavior.
- `backup=True` (or a path) copies the database file with `VACUUM INTO` before a migration changes anything. Off by default.
- `MigrationError`, `MigrationPlan`, and `MigrationStep` are exported.

### 🔧 Changed
- `SchemaMismatchError` messages now point to `plan_migration()` and `migrate()`. `register()` itself still never edits an existing table.

---

## [1.1.7] - 2026-11-17

### 🚀 Performance
- Reused INSERT statements and field encoders for single-row inserts. Sync inserts use SQLite's implicit transaction unless a transaction is already open.
- In five local Python 3.12 benchmark sets, the median time reduction for 10,000 sync inserts into a WAL database was 30.4% on APSW and 24.2% on sqlite3.

### 🐞 Fixed
- Finished async transaction rollback under repeated cancellation and kept committed registrations when cancellation arrived during a successful commit.
- Updated model registration only when the containing transaction commits and rejected concurrent table-name collisions.
- Preserved the original exception when SQLite had already rolled back the transaction.
- Applied Pydantic serializers and field exclusions consistently to single and bulk inserts.

### 🧪 Tests and CI
- Added transaction, registration, and bulk serialization regression tests.
- Ran Python 3.9 CI on Ubuntu 24.04, which provides supported Python 3.9 builds.

---

## [1.1.6] - 2026-09-27

### 🚀 Performance
- Streamed `insert_many()` rows to SQLite within the existing transaction, and prepared field serializers and INSERT SQL when registering a model. SQLite's parameter limit applies to each execution of the single-row INSERT.
- Decoded SQLite tuples directly into the dictionary validated by Pydantic. Normal JSON values use Pydantic Core's parser, with a fallback for values it rejects. Sync and async bulk conversion retain Pydantic validation; the async path runs bulk CPU work off the event loop.
- Reused prepared statements when callers supply the same keyword filters in different orders. Added optional `statement_cache_size` to both constructors; the backend default is unchanged when omitted.
- For ordinary models, used Pydantic Core's validator to reduce per-row construction overhead. Models with custom construction, model validators, or other incompatible features keep the constructor path.

### 🧪 Benchmarks and tests
- Restored sync and async benchmark suites and the result parser; benchmark workflow failures are no longer masked.
- Added regression tests for large inserts and rollback, column order, Pydantic validators, asynchronous conversion, JSON edge cases, SQL parameter binding, and cache configuration.
- In local Python 3.12 in-memory runs, the later model-read improvement changed the median for 1,000 rows from 1.974 to 1.671 ms (sync) and 3.044 to 2.626 ms (async). Reordering six keyword filters across 480 sync queries changed 8.964 to 4.955 ms. Async timings vary; fixed-order six-filter queries have a small overhead.

---

## [1.1.5] - 2026-09-26

### 🚀 Performance
- Prepared field-specific SQLite decoders and the update validation route when a model is registered. In a paired local Python 3.11 benchmark converting 20,000 rows with scalar, datetime, and list fields, median conversion time fell from 0.194 to 0.166 seconds; scalar-only rows were effectively unchanged.
- Reduced repeated type inspection while converting SQLite rows to Pydantic models. In a local Python 3.11 benchmark reading 10,000 rows with scalar, datetime, and list fields, median query time fell from 0.098 to 0.068 seconds (sync) and from 0.108 to 0.074 seconds (async).
- Bound `LIMIT` and `OFFSET` as SQL parameters so paginated queries can reuse the same statement shape. In a local 1,000-query pagination benchmark, median time fell from 0.0341 to 0.0315 seconds.
- Removed an unused whole-collection JSON conversion from `__in` filters. Building 500 filters with 1,000 integer values each fell from 0.138 to 0.091 seconds in a local benchmark.

### 🐞 Fixed
- Refreshed the documentation build dependencies to remove high-severity audit findings. The optional `cryptography` dependency now requires Python 3.10+ and a security-fixed release; the core package continues to support Python 3.9.
- Kept the async connection locked until an in-flight SQLite call finishes after cancellation, and rolled back open `atomic()` transactions when cancelled.
- Rolled back synchronous `atomic()` transactions on interruptions as well as ordinary exceptions.
- `update()` now validates changed fields before writing. Models with custom validators or configuration validate each affected row inside the transaction, so a failed multi-row update leaves every row unchanged.
- `register()` now reports incompatible existing columns, types, primary keys, nullability, or FTS searchable columns immediately with `SchemaMismatchError` instead of failing on a later write or silently reusing stale FTS definitions.
- Adding full-text search to an existing table now indexes its existing rows, so they appear in search results immediately.

### 🧪 Tests
- Added parity tests for prepared decoders, including strict and warning behavior on malformed data.
- Added regression coverage for cancellation, transaction isolation, pagination parameters, and unhashable `Annotated` metadata.
- Added sync and async regression coverage for invalid updates, multi-row rollback, table schema drift, and FTS column drift.

### 📚 Docs
- Replaced the published error and exception guides that described a different library, corrected the backup example, and documented projection, batched async reads, and continuation-based pagination.

### ⚠️ Compatibility
- On Python 3.9, the `encryption`, `all`, and `dev` extras no longer install `cryptography`. Use Python 3.10+ for the documented application-side encryption example.
- Invalid partial updates now raise Pydantic `ValidationError`. Registering an incompatible existing table now raises `SchemaMismatchError`; migrate the table explicitly before registering the changed model.

---

## [1.1.4] - 2026-06-22

### 🐞 Fixed
- Validated all generated SQLite identifiers and rejected unknown composite-index fields before constructing schema SQL.
- Hardened string filters so unsupported raw SQL fragments now raise `QueryValidationError` instead of being passed through to SQL.
- Aligned async query validation with the sync implementation, including unknown-field checks and model-aware filter value serialization.
- Fixed async filtering for `date`, `datetime`, `list`, and `dict` values.
- Fixed `__in` handling so normal lists/tuples/sets work consistently and empty collections return no rows.
- Fixed offset-only pagination by emitting SQLite's required unlimited `LIMIT` clause.
- Tightened `limit` / `offset` validation to reject negative values, floats, booleans, and strings.
- Added a clear `TypeError` when `insert_many()` receives mixed model types.
- Serialized reads and connection shutdown with the existing locks so `close()` cannot race active queries.
- Protected `vacuum()` and async `execute_raw()` with the existing connection locks.

### 🧪 Tests
- Added regression tests for unsafe string filters, async field validation, serialized filter values, `__in`, offset-only pagination, strict pagination types, and mixed-model bulk inserts.

### 📚 Docs
- Added an APSW full-access implementation plan.

### ⚠️ Compatibility
- String filters now support only simple comparisons such as `"age > 10"` or `"name = 'Alice'"`. Use keyword filters such as `age__gte=10` for advanced filtering.
- Python 3.9 remains supported for the core package. Some optional and development dependencies cannot provide their latest security-fixed wheels on Python 3.9; use Python 3.10+ for the `speed`, `encryption`, and `dev` extras when processing untrusted input.

---

## [1.1.1] - 2026-05-16

### 🚀 Added
- **Explicit Transactions**: Added `atomic()` context manager to `NyanSQLite` and `async with atomic()` to `NyanSQLiteAIO` for manual transaction control.
- **Nested Transactions**: Added support for nested `atomic()` blocks.

### 🔄 Changed
- **Thread Safety**: Improved thread safety by switching to `threading.RLock` in `NyanSQLite`.
- **Async Safety**: Implemented re-entrant async lock in `NyanSQLiteAIO` to prevent deadlocks when using `atomic()`.

---

## [1.1.0] - 2026-05-16

### 🚀 Added
- **Asynchronous Support**: Full support for `asyncio` via `NyanSQLiteAIO` class.
- **Improved Performance**: Optimized read operations by minimizing thread context switching and processing rows efficiently in `asyncio.to_thread`.
- **Documentation Updates**: Added English and Japanese documentation for asynchronous usage.

### 🔄 Changed
- Internal optimization for `query`, `select`, and `search` methods in `NyanSQLiteAIO`.
- Optimized read operations in synchronous `NyanSQLite` class by minimizing lock duration.

---

## [1.0.1] - 2026-05-15

### 🐞 Fixed
- Minor bug fixes and performance improvements.

---

## [1.0.0] - 2026-05-15

### 🚀 Added
- **Pydantic v2 support**: Models can be used directly as database schemas.
- **Django-like Query Syntax**: Support for intuitive filtering such as `__gte`, `__in`, `__like`, etc.
- **FTS5 Full-Text Search**: Fast full-text search capabilities using SQLite's FTS5 extension.
- **Automatic Index Management**: B-tree indexes are automatically created using `Indexed[T]` and `UniqueIndexed[T]` annotations.
- **Composite Indexes**: Support for `CompositeIndex` via Pydantic's `Field` extra metadata.
- **Transparent Type Handling**: Automatically handles complex types like `dict` and `list` by serializing them to JSON.
- **WAL Mode Support**: Write-Ahead Logging is enabled by default for better performance and concurrency.
- **Context Manager Support**: `NyanSQLite` can be used as a context manager for automatic connection closing.

### 🔄 Changed
- Initial public release of NyanSQLite.

---
