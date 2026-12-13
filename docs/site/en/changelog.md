---
outline: [2, 3]
---

# CHANGELOG

## Unreleased

### 2.0.0a1 development build

This unpublished draft includes the 1.x prototype below for further comparisons. It adds the [optional Rust accelerator](./accelerator) to both clients. The new keyword-only `accelerator` defaults to `"python"`. Use `db.accelerator_info` to check the selected mode independently of `db.backend`. The extension is a separate local build.

On eligible multi-row reads, Rust maps each row to a dictionary and calls the same Pydantic Core validator in query order. Custom field decoders and validators still run.

Both modes reuse up to 64 common `IN` placeholder shapes. Within a `get_many()` call, equal-sized chunks reuse one SQL string with fresh bindings.

### 1.x prototype

- The 1.x prototype after `1.3.0rc3` pairs insert columns with their encoders once per eligible [`insert_many()` batch](./best_practices) in both clients. It specializes common scalar, date and JSON conversions while keeping the existing call signatures, serialization rules and transaction boundaries.

## [1.3.0rc3] - 2026-12-13

**Unreleased candidate.** In a separate virtual environment, run `python -m pip install .` from the RC3 source directory. The [examples and selection guide](./scale_options) cover the additions since `1.3.0rc2`. Existing calls keep their default settings.

- Both clients support `stream_many()` over a synchronous iterable. Set `page_size=256` and `chunk_size=900` independently. Results share a snapshot and preserve key order, duplicates and missing values. With `require_all=True`, a missing key raises `KeyError` before that page is delivered. Earlier output remains.
- Both clients apply `busy_timeout_ms` before setting the journal mode. `None` keeps the driver default, `0` disables SQLite lock waiting and the maximum is `2**31 - 1`. Async client construction is synchronous.
- `NyanSQLiteAIO` accepts a slot limit (`max_pending_operations`) and a wait in seconds (`admission_timeout`). Admission is unlimited by default. With a limit, `0` seconds rejects immediately when full. Handle `AdmissionTimeoutError` before SQLite execution and inspect `get_admission_stats()` without `await`. Cancellation keeps a slot until in-flight SQLite work ends.
- Inspect the main database with `get_storage_stats()` and check `MigrationPlan.requires_rebuild` for table or FTS rebuilds. File sizes and free space are estimates. Review blocked and destructive changes separately.
- Documented [writer contention and retry boundaries](./transactions), [async admission limits](./async) and [index selection for per-tenant exports](./streaming).

**Upgrading from RC2.** Call `await db.close()` after leaving `atomic()` and streaming blocks. Calling it inside a block owned by the same task raises `RuntimeError`. Shutdown stops new admissions and waits for existing database operations, including queued calls with their original deadlines.

---

## [1.3.0rc2] - 2026-12-13

**Release candidate.** Use a separate virtual environment. Run `python -m pip install .` from the RC2 source directory or, once published, `python -m pip install "nyansqlite==1.3.0rc2"`. A fresh `python -m pip install nyansqlite` selects the stable version, currently 1.2.1.

### New APIs in both clients

| Use case | Method | Options and result |
| --- | --- | --- |
| Validate a list of summaries | `select_as(Model, Result)` | Infer columns or set `fields`. Validate the result model with aliases and defaults. |
| Aggregate a numeric field | `aggregate(Model, field)` | `functions=("count", "sum", "min", "max")` ignores NULL. Empty input gives count 0 and other values `None`. |
| Fetch a batch by primary key | `get_many(Model, keys)` | Preserve order, duplicate positions and missing values. `chunk_size=900` and `require_all=False` by default. |
| Page through a sorted list | `page_after(Model, order_by=("at_us", "id"))` | Supply `after` on later calls. `limit=50` by default. Optional `fields` returns dictionaries. |

Use `where` for field conditions in `select_as`, `aggregate` and `page_after`. Individual page requests can see intervening updates. Use the [read options guide](./read_options) to choose a validation scope and snapshot lifetime.

### Fixes and compatibility

- Protect unrelated tables when their names overlap FTS5 objects. A name alone no longer authorizes a rebuild. Check existing index definitions including uniqueness, table and column order. Rebuilding a table with foreign key relationships, generated columns, custom triggers, non-model indexes or table-level UNIQUE constraints requires a manual migration. Review blocked plans even with `allow_destructive=True`.
- Rebuild tables with `fill` without skipping the minimum signed integer key or rows with a nullable user-defined `rowid`. Ignore `fill` entries for columns that are already compatible. Registration with `on_mismatch="migrate"` groups migration and index creation in one transaction.
- Resolve nested `Annotated` metadata inside `Optional`. Save validated update values, including converted booleans. A bulk update that would require different values for different rows raises `QueryValidationError`.
- Pass a positional mapping to either stream for fields that share option names. Check the SQL parameter budget before emitting the first page, including a continuation key if needed. Empty `select()` field lists raise `QueryValidationError`. Async selection keeps a stable copy of the requested columns.
- Keep async registration state aligned with completed database work when cancellation occurs. Separate writes from test assertions and clarify the internal stream metadata protocol.

**Upgrading from 1.2.1 or RC1**  On a copy, check primary keys, data, types and indexes, especially nested annotations that previously mapped to TEXT. Compare older migrations against backups to detect lost rows or overwritten fields. RC2 cannot restore missing data. Read the [migration checks](./error_handling), [validation rules](./validation) and [streaming limits](./streaming).

---

## [1.3.0rc1] - 2026-12-13

Install this [release candidate](https://pypi.org/project/nyansqlite/1.3.0rc1/) with `python -m pip install "nyansqlite==1.3.0rc1"` in a separate environment. Use `python -m pip install nyansqlite` in a fresh environment for the stable version.

This release candidate adds streaming reads to both clients. Existing `query()` and `select()` calls still return lists. Upgrading from 1.2.1 with the same models requires no data conversion.

### New features and options

| Use case | API or option | Behavior |
| --- | --- | --- |
| Validate complete records | `stream_query(Model, ...)` | Validates a page of Pydantic models before yielding its first row. |
| Export selected columns | `stream_select(Model, fields, ...)` | Yields decoded dictionaries. Pass a nonempty list of distinct field names. Include the key explicitly to return it. |
| Set page size and order | `page_size=128`, `desc=False` | Fetch 1–1,024 rows per page in integer primary key order. Set `desc=True` for descending order. |
| Cap the total output | `limit=None` | All matches by default. A nonnegative integer applies across pages. Zero skips the table read. |
| Catch library errors | `from nyansqlite import NyanSQLiteError` | The `nyansqlite.exceptions` import still works. Pydantic and SQLite errors remain separate. |

Both streams require a registered model with one integer primary key. Use `with` and `for`, or `async with` and `async for` in one task. The pages share one snapshot. Leave the block promptly, including after `break`. Long reads can delay WAL checkpoints. Use `query()` or `select()` for custom ordering or offsets.

### Fixes and upgrade notes

- Fixed a descending page boundary in the preview streams. SQLite permits NULL in some existing columns declared `INTEGER PRIMARY KEY DESC`. Both streams raise `SchemaMismatchError` if a matching NULL key falls within the requested result, even after a full page.
- Qualified model columns in generated SQL. After a column is renamed or dropped, SQLite’s double-quoted string compatibility (DQS) could return the column name as a literal or match the wrong rows, including on updates and deletes. Referencing a missing ordinary column now raises a backend error. The SQL passed to `execute_raw()` and the connection’s DQS settings are unchanged.
- Check explicit `rowid`, `oid` and `_rowid_` columns in the same transaction as the operation. A missing alias raises `SchemaMismatchError` to prevent access to the hidden SQLite row ID. Finish active reads before schema changes and use `register()` to check the whole model.
- Preserved the requested keys in `select()` dictionaries under different column naming PRAGMAs. Disambiguated `search()` when an ordinary column shares a name with an FTS5 hidden column.
- Fixed the async read benchmarks on Python 3.9. The client now opens inside the event loop that runs the benchmark.

### Optional dependencies

Removed the unused direct dependency on `orjson` from `[speed]`, `[dev]` and `[all]`. All three extras remain available. JSON storage and decoding are unchanged. If your application imports `orjson`, declare it directly and check its version against the advisories for 3.13.0.

[PYSEC-2026-4403](https://osv.dev/vulnerability/PYSEC-2026-4403) · [PYSEC-2026-4404](https://osv.dev/vulnerability/PYSEC-2026-4404) · [PYSEC-2026-4405](https://osv.dev/vulnerability/PYSEC-2026-4405) · [PYSEC-2026-4406](https://osv.dev/vulnerability/PYSEC-2026-4406)

[Streaming examples](./streaming) · [Handling schema changes](./error_handling) · [Exceptions](./exceptions)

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
