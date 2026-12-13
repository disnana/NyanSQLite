# CHANGELOG

## Unreleased

### 2.0.0a1 development build

This unpublished draft includes the 1.x prototype below for further comparisons. It adds the [optional Rust accelerator](docs/en/guide/accelerator.md) to both clients. The new keyword-only `accelerator` defaults to `"python"`. Use `db.accelerator_info` to check the selected mode independently of `db.backend`. The extension is a separate local build.

On eligible multi-row reads, Rust maps each row to a dictionary and calls the same Pydantic Core validator in query order. Custom field decoders and validators still run.

Both modes reuse up to 64 common `IN` placeholder shapes. Within a `get_many()` call, equal-sized chunks reuse one SQL string with fresh bindings.

### 1.x prototype

- The 1.x prototype after `1.3.0rc3` pairs insert columns with their encoders once per eligible [`insert_many()` batch](docs/en/guide/best_practices.md) in both clients. It specializes common scalar, date and JSON conversions while keeping the existing call signatures, serialization rules and transaction boundaries.

## [1.3.0rc3] - 2026-12-13

**Unreleased candidate.** In a separate virtual environment, run `python -m pip install .` from the RC3 source directory. The [examples and selection guide](docs/en/guide/scale_options.md) cover the additions since `1.3.0rc2`. Existing calls keep their default settings.

- Both clients support `stream_many()` over a synchronous iterable. Set `page_size=256` and `chunk_size=900` independently. Results share a snapshot and preserve key order, duplicates and missing values. With `require_all=True`, a missing key raises `KeyError` before that page is delivered. Earlier output remains.
- Both clients apply `busy_timeout_ms` before setting the journal mode. `None` keeps the driver default, `0` disables SQLite lock waiting and the maximum is `2**31 - 1`. Async client construction is synchronous.
- `NyanSQLiteAIO` accepts a slot limit (`max_pending_operations`) and a wait in seconds (`admission_timeout`). Admission is unlimited by default. With a limit, `0` seconds rejects immediately when full. Handle `AdmissionTimeoutError` before SQLite execution and inspect `get_admission_stats()` without `await`. Cancellation keeps a slot until in-flight SQLite work ends.
- Inspect the main database with `get_storage_stats()` and check `MigrationPlan.requires_rebuild` for table or FTS rebuilds. File sizes and free space are estimates. Review blocked and destructive changes separately.
- Documented [writer contention and retry boundaries](docs/en/guide/transactions.md), [async admission limits](docs/en/guide/async.md) and [index selection for per-tenant exports](docs/en/guide/streaming.md).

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

Use `where` for field conditions in `select_as`, `aggregate` and `page_after`. Individual page requests can see intervening updates. Use the [read options guide](docs/en/guide/read_options.md) to choose a validation scope and snapshot lifetime.

### Fixes and compatibility

- Protect unrelated tables when their names overlap FTS5 objects. A name alone no longer authorizes a rebuild. Check existing index definitions including uniqueness, table and column order. Rebuilding a table with foreign key relationships, generated columns, custom triggers, non-model indexes or table-level UNIQUE constraints requires a manual migration. Review blocked plans even with `allow_destructive=True`.
- Rebuild tables with `fill` without skipping the minimum signed integer key or rows with a nullable user-defined `rowid`. Ignore `fill` entries for columns that are already compatible. Registration with `on_mismatch="migrate"` groups migration and index creation in one transaction.
- Resolve nested `Annotated` metadata inside `Optional`. Save validated update values, including converted booleans. A bulk update that would require different values for different rows raises `QueryValidationError`.
- Pass a positional mapping to either stream for fields that share option names. Check the SQL parameter budget before emitting the first page, including a continuation key if needed. Empty `select()` field lists raise `QueryValidationError`. Async selection keeps a stable copy of the requested columns.
- Keep async registration state aligned with completed database work when cancellation occurs. Separate writes from test assertions and clarify the internal stream metadata protocol.

**Upgrading from 1.2.1 or RC1**  On a copy, check primary keys, data, types and indexes, especially nested annotations that previously mapped to TEXT. Compare older migrations against backups to detect lost rows or overwritten fields. RC2 cannot restore missing data. Read the [migration checks](docs/en/guide/error_handling.md), [validation rules](docs/en/guide/validation.md) and [streaming limits](docs/en/guide/streaming.md).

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

[Streaming examples](docs/en/guide/streaming.md) · [Handling schema changes](docs/en/guide/error_handling.md) · [Exceptions](docs/en/guide/exceptions.md)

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

# 更新履歴

## 未リリース

### 2.0.0a1 開発ビルド

追加の比較試験に使う未公開のドラフトです。下記の 1.x 向け試作を含み、同期版と非同期版に[任意の Rust アクセラレーター](docs/ja/guide/accelerator.md)を追加しました。キーワード専用の `accelerator` の既定値は `"python"` です。`db.backend` とは別に `db.accelerator_info` で選択結果を確認できます。拡張は本体と別にローカルでビルドします。

条件を満たす複数行の読み取りでは、Rust 側で行ごとに列名と値の辞書を作り、取得順に従来の Pydantic Core の検証を呼び出します。独自の列変換やフィールド検証も実行します。

Python と Rust の両モードで、`IN` 句のプレースホルダーを最大 64 パターンまで再利用します。`get_many()` の 1 回の呼び出しでは、同じ件数のチャンクに同じ SQL を使い、値を毎回バインドします。

### 1.x 向け試作

- `1.3.0rc3` より後の 1.x 向け試作です。同期版・非同期版の [`insert_many()`](docs/ja/guide/best_practices.md) で、対象のモデルでは列と変換関数の対応を一括挿入ごとに一度だけ準備します。基本型・日付・JSON の変換を型ごとに最適化し、呼び出し方、保存形式、トランザクションの範囲は維持します。

## [1.3.0rc3] - 2026-12-13

**リリース候補（未公開）**。専用の仮想環境で RC3 のソース直下から `python -m pip install .` を実行します。`1.3.0rc2` からの追加機能は[実行例と使い分け](docs/ja/guide/scale_options.md)で確認できます。既存の呼び出しの既定値は変わりません。

- 同期・非同期の `stream_many()` で同期イテラブルを受け取り、`page_size=256` と `chunk_size=900` を個別に調整できます。同じスナップショットから入力順・重複・欠損を保って読みます。`require_all=True` は欠損ページの先頭を返す前に `KeyError` になります。前のページの出力は残ります。
- 両クライアントでジャーナル方式の設定前に `busy_timeout_ms` を適用します。`None` はドライバー既定、`0` はロック待ちなし、最大 `2**31 - 1` です。非同期版も接続の初期化は同期処理です。
- `NyanSQLiteAIO` に `max_pending_operations` と `admission_timeout`（秒）を追加しました。受付数は既定で無制限です。上限設定時に `0` 秒を指定すると満杯時に即時拒否します。SQLite 実行前の `AdmissionTimeoutError` を処理し、`get_admission_stats()` を `await` なしで参照できます。キャンセル時も実行中の SQLite 処理が終わるまで枠を保持します。
- `get_storage_stats()` で主データベースの容量を概算し、`MigrationPlan.requires_rebuild` でテーブル・全文検索索引の再構築の有無を確認できます。停止理由と破壊的変更の有無も別に確認します。
- [複数プロセスの書き込み](docs/ja/guide/transactions.md)で待機時間と再試行条件を説明し、[非同期の受付制限](docs/ja/guide/async.md)と[店舗別の索引選択](docs/ja/guide/streaming.md)に実装例を追加しました。

**RC2 からの更新**　非同期版の `await db.close()` は `atomic()` やストリームのブロックを抜けてから呼びます。ブロックを開いたタスクが中で呼ぶと `RuntimeError` になります。終了処理は新規受付を止め、実行中の処理と既に受付待ちの処理が終わるまで待ちます。待機中の処理には元の受付期限が適用されます。

---

## [1.3.0rc2] - 2026-12-13

**リリース候補**。別の仮想環境で、公開前は RC2 のソース直下から `python -m pip install .`、PyPI 公開後は `python -m pip install "nyansqlite==1.3.0rc2"` を実行します。新しい環境での `python -m pip install nyansqlite` は安定版（現在 1.2.1）を選びます。

### 同期版・非同期版の新機能

| 用途 | メソッド | オプションと結果 |
| --- | --- | --- |
| 一覧用の型を検証 | `select_as(Model, Result)` | 列を推定するか `fields` で指定。別名と既定値を含めて返却モデルを検証。 |
| 数値列を集計 | `aggregate(Model, field)` | `functions=("count", "sum", "min", "max")`。NULL を除外し、空集合では count が 0、ほかは `None`。 |
| 複数の主キーで取得 | `get_many(Model, keys)` | 入力順、重複、欠損位置を保持。`chunk_size=900`、`require_all=False` が既定。 |
| 一覧の次のページを取得 | `page_after(Model, order_by=("at_us", "id"))` | 次の位置を `after` に渡す。既定は `limit=50`。`fields` 指定時は辞書で返す。 |

`select_as`、`aggregate`、`page_after` の絞り込みには `where` を使います。ページの間に別の更新が見える場合があります。[検証範囲と読み取り時点の選び方](docs/ja/guide/read_options.md)

### 修正と互換性

- FTS5 用の名前と重なった無関係な表を保護し、名前だけで再構築しないようにしました。既存の索引について一意性、対象表、列順などの定義を照合します。外部キーで関連する表、生成列・独自トリガー・モデル外の索引・SQL の UNIQUE 制約を持つ表の再構築は手動移行が必要です。停止理由がある計画は `allow_destructive=True` でも手動で確認してください。
- `fill` を使う表の再構築で、符号付き整数の最小主キーや、独自の `rowid` 列が NULL の行を取りこぼす問題を修正しました。変更済みの列には `fill` を再適用しません。`register(on_mismatch="migrate")` では移行と索引作成を同一トランザクションにまとめます。
- `Optional` 内の `Annotated` の情報を解釈します。更新時は真偽値などの検証後の値を保存します。行によって異なる書き込み値を要する一括更新は `QueryValidationError` になります。
- ストリームでオプション名と同名の列に条件を付けるため、位置引数に辞書を渡せます。継続位置を含む SQL 変数の上限を最初のページを返す前に確認します。`select()` の空の列リストは `QueryValidationError` になります。非同期版は待機前に列リストをコピーします。
- 非同期登録のキャンセル時に、完了した DB 操作と登録状態を揃えます。テストの更新・削除を検証式から分離し、ストリームの内部インターフェースを明示しました。

**1.2.1 や RC1 からの更新**　コピーで主キー、値、型、索引を照合してください。特に、入れ子の型注釈で旧版が TEXT と認識した列を確認します。旧版で移行した DB は、行の欠損や既存列の上書きがないかバックアップと比較してください。更新のみでは欠損したデータは復元されません。[移行前の点検](docs/ja/guide/error_handling.md) · [検証の規則](docs/ja/guide/validation.md) · [ストリームの上限](docs/ja/guide/streaming.md)

---

## [1.3.0rc1] - 2026-12-13

[リリース候補](https://pypi.org/project/nyansqlite/1.3.0rc1/) は専用の仮想環境で `python -m pip install "nyansqlite==1.3.0rc1"` と指定します。安定版は新しい環境で `python -m pip install nyansqlite` を実行してください。

同期・非同期で大量の行を順に処理できるようになりました。既存の `query()` と `select()` は引き続きリストを返します。1.2.1 と同じモデルを使う場合、更新に伴うデータ変換は不要です。

### 新機能とオプション

| 用途 | API・オプション | 動作 |
| --- | --- | --- |
| レコード全体の検証 | `stream_query(Model, ...)` | ページごとに全行を Pydantic で検証してからモデルを1件ずつ返します。 |
| 指定列の出力 | `stream_select(Model, fields, ...)` | 指定列を復号した辞書を返します。列名は重複のない空でないリストで渡し、主キーが必要なら明示します。 |
| ページ幅と順序の指定 | `page_size=128`、`desc=False` | 整数主キー順に1〜1,024行ずつ取得します。`desc=True` で降順になります。 |
| 総件数の制限 | `limit=None` | 既定は全件です。0以上の整数で全ページの合計を制限し、0なら表の読み取りを省きます。 |
| ライブラリ固有例外の捕捉 | `from nyansqlite import NyanSQLiteError` | 従来の `nyansqlite.exceptions` からの読み込みも利用できます。Pydantic と SQLite の例外は別に扱います。 |

両ストリームとも単一の整数主キーを持つ登録済みモデルが対象です。同期版は `with` と `for`、非同期版は同じタスクで `async with` と `async for` を使います。全ページで同じスナップショットを保持するため、長時間の走査は WAL のチェックポイントを遅らせる場合があります。`break` 後も速やかにブロックを抜けてください。任意の並べ替えや `offset` には `query()` または `select()` を使います。

### 修正と移行時の注意

- 開発版の降順ストリームで、既存の `INTEGER PRIMARY KEY DESC` 列に格納された NULL をページ境界で読み飛ばす問題を修正しました。絞り込みと件数制限の対象に NULL キーがあれば、どちらのストリームも `SchemaMismatchError` になります。
- モデルから生成する SQL で列をテーブル名付きで参照します。登録後に列を削除・改名すると SQLite の二重引用符付き文字列互換機能（DQS）が列名を文字列として扱い、誤った値を返したり更新・削除の対象を取り違えたりする問題を修正しました。欠落した通常列の参照はバックエンドの例外になります。`execute_raw()` の SQL と接続の DQS 設定は変えません。
- `rowid`、`oid`、`_rowid_` という実列の存在を操作と同じトランザクションで確認します。消えていれば暗黙の行 ID との取り違えを防ぐため `SchemaMismatchError` になります。スキーマを変更する前に読み取りを終え、モデル全体を `register()` で再確認してください。
- 列名表示の PRAGMA を変更しても `select()` の辞書のキーを指定どおりに保ちます。`search()` で通常列と FTS5 の隠し列が同名の場合にも検索対象を区別します。
- Python 3.9 で非同期読み取りのベンチマークが失敗する問題を修正しました。計測に使うイベントループ内でクライアントを作成します。

### オプションの依存関係

本体が使っていない `orjson` を `[speed]`、`[dev]`、`[all]` の直接依存から外しました。3つの追加オプションと JSON の保存・読み取り方法は従来どおりです。アプリケーションで `orjson` を使う場合は直接依存に追加し、利用する版を 3.13.0 に関するセキュリティ情報と照合してください。

[PYSEC-2026-4403](https://osv.dev/vulnerability/PYSEC-2026-4403) · [PYSEC-2026-4404](https://osv.dev/vulnerability/PYSEC-2026-4404) · [PYSEC-2026-4405](https://osv.dev/vulnerability/PYSEC-2026-4405) · [PYSEC-2026-4406](https://osv.dev/vulnerability/PYSEC-2026-4406)

[ストリーミングの実行例](docs/ja/guide/streaming.md) · [スキーマ変更時の対処](docs/ja/guide/error_handling.md) · [例外一覧](docs/ja/guide/exceptions.md)

---

## [1.2.1] - 2026-12-09

### 🚀 パフォーマンス
- 小さい非同期読み取りを高速化しました。

### セキュリティ
- 開発用の追加依存から `tox` を分離し、ロックファイルから脆弱な `filelock` を除きました。CI の `tox` は修正版の `filelock` を使います。

---

## [1.2.0] - 2026-11-19

### ✨ 追加
- `migrate()` と `plan_migration()`(同期・非同期)を追加しました。モデルを変更したあと、既存のテーブルをモデルに合わせます。カラムの追加は、そのまま実行します。カラムの削除、型の変更、NOT NULL の追加には `allow_destructive=True` が必要です。1回の移行は1つのトランザクションで実行し、失敗すると元に戻ります。`plan_migration()` にも `fill=` を渡せます。
- テーブルを作り直すときは、入れ替える前に、コピーした値が新しいカラムの型に収まっているかを確認します。整数の主キーを持たないテーブルでは、`rowid` を引き継ぎます。
- モデルに `__nyan_renames__ = {"新しい名前": "古い名前"}` を書くと、値を引き継いでカラム名を変更できます。`fill={"カラム名": 値 または 関数(row)}` で、新しいカラムや型を変えるカラムの値を指定できます。どちらも、移行済みのカラムには何もしないので、起動時のコードに残したままでも再実行できます。
- `register(model, on_mismatch="migrate")` で、登録の前に `migrate()` を実行します。既定の `"error"` は、これまでどおり止まります。
- `backup=True`(またはパス)で、移行が何かを変更する前に、`VACUUM INTO` でデータベースファイルをコピーします。既定ではバックアップを取りません。
- `MigrationError`、`MigrationPlan`、`MigrationStep` を公開しました。

### 🔧 変更
- `SchemaMismatchError` のメッセージに、`plan_migration()` と `migrate()` を案内する文を加えました。`register()` は、既定では既存のテーブルを変更しません。

---

## [1.1.7] - 2026-11-17

### 🚀 高速化
- 単件挿入で INSERT 文とフィールド変換器を再利用します。同期版は既存トランザクションがない場合に SQLite の暗黙トランザクションを利用します。
- Python 3.12 のローカル測定5セットで、WAL データベースへの同期単件挿入1万件の所要時間は、短縮率の中央値で APSW が30.4%、sqlite3 が24.2%改善しました。

### 🐞 修正
- 非同期トランザクションの後処理中に再キャンセルされてもロールバックを完了し、コミットが成功した場合は登録情報を保持するようにしました。
- トランザクションのコミット結果とモデル登録情報を一致させ、同時登録時のテーブル名衝突を検出するようにしました。
- SQLite が自動ロールバックした場合に元の例外を保持するようにしました。
- 単件・一括挿入で Pydantic のシリアライザーとフィールド除外を統一しました。

### 🧪 テストと CI
- トランザクション、モデル登録、一括挿入の回帰テストを追加しました。
- Python 3.9 の CI ジョブを対応する Ubuntu 24.04 で実行します。

---

## [1.1.6] - 2026-09-27

### 🚀 高速化
- `insert_many()` の行を既存トランザクション内でSQLiteに順次渡し、モデル登録時にフィールド変換器とINSERT文を準備するようにしました。SQLiteのパラメータ上限は1行分のINSERTごとに適用されます。
- SQLiteの行をPydanticへ渡す辞書に直接変換し、通常のJSON値にはPydantic Coreのパーサーを利用します。処理できない値は従来のパーサーに戻します。同期・非同期の一括処理ともPydantic検証を維持し、非同期の大量行変換はイベントループの外で実行します。
- キーワード条件の指定順が変わってもSQL文キャッシュを再利用できるようにしました。両コンストラクタに任意の `statement_cache_size` を追加し、省略時は従来の既定値を維持します。
- 通常のモデルではPydantic Coreの検証器を直接使い、行ごとの生成コストを減らしました。独自の初期化やモデル全体のバリデータなどがある場合は従来のコンストラクタを使います。

### 🧪 ベンチマークとテスト
- 同期・非同期のベンチマークと結果集計スクリプトを復旧し、ベンチマークの失敗をワークフローが隠さないようにしました。
- 大量挿入とロールバック、列順、Pydanticバリデータ、非同期変換、JSONの特殊値、SQLパラメータの対応、キャッシュ設定の回帰テストを追加しました。
- Python 3.12のメモリ内ローカル測定で、後段のモデル読み出し改善により1,000行の中央値は同期1.974→1.671 ms、非同期3.044→2.626 ms。6条件の順番を入れ替える同期480検索は8.964→4.955 msでした。非同期測定にはばらつきがあり、固定順の6条件検索には小さな処理増加があります。

---

## [1.1.5] - 2026-09-26

### 🚀 高速化
- モデル登録時にフィールド別のSQLite値変換器と更新時の検証経路を準備するようにしました。基本型・日時・リストを含む2万行の変換を比較したPython 3.11のローカル測定では、中央値が0.194秒から0.166秒になりました。基本型だけの行ではほぼ同等でした。
- SQLiteの行をPydanticモデルへ変換する際、型情報の解析を繰り返さないようにしました。Python 3.11で基本型・日時・リストを含む1万行を取得したローカル測定では、中央値が同期版で0.098秒から0.068秒、非同期版で0.108秒から0.074秒になりました。
- `LIMIT` と `OFFSET` をSQLパラメータに変更し、ページ位置が変わっても同じ形のSQLを再利用できるようにしました。1,000回のページング検索を行うローカル測定では、中央値が0.0341秒から0.0315秒になりました。
- `__in` フィルタで使われないコレクション全体のJSON変換を削除しました。整数1,000件の条件を500回生成するローカル測定では、0.138秒から0.091秒になりました。

### 🐞 修正
- ドキュメント構築用の依存関係を更新し、高重大度の監査結果を解消しました。任意依存の `cryptography` はセキュリティ修正版を提供できるPython 3.10以上に限定し、コアパッケージのPython 3.9対応は維持します。
- 非同期処理をキャンセルしても実行中のSQLite呼び出しが終わるまで接続を保護し、開いた `atomic()` トランザクションをロールバックするようにしました。
- 同期版の `atomic()` でも通常の例外に加え、割り込み時にロールバックするようにしました。
- `update()` が更新値を検証するようにしました。独自バリデータやモデル設定がある場合はトランザクション内で対象行を検証し、複数行のうち1件でも失敗すれば全件の更新を取り消します。
- 既存テーブルの列、型、主キー、NULL制約、全文検索対象列がモデルと異なる場合、`register()` で `SchemaMismatchError` を送出するようにしました。古いFTS定義の再利用も防ぎます。
- 既存テーブルへ全文検索を追加したとき、登録済みの行も検索インデックスへ取り込むようにしました。

### 🧪 テスト
- 準備済み変換器と従来の変換処理が、不正値での厳格モードや警告を含めて同じ結果になることを検証しました。
- キャンセル、トランザクションの分離、ページング用パラメータ、ハッシュ化できない `Annotated` メタデータの回帰テストを追加しました。
- 同期・非同期の無効な更新、複数行更新の取り消し、テーブルとFTSのスキーマ不一致を検証する回帰テストを追加しました。

### 📚 ドキュメント
- 別ライブラリのAPIが残っていた公開エラー／例外ガイドを修正し、バックアップ例と必要列だけの取得・非同期の一括取得・続き位置ページングの例を更新しました。

### ⚠️ 互換性
- Python 3.9では `encryption`・`all`・`dev` extrasから `cryptography` をインストールしなくなります。アプリ側の暗号化例にはPython 3.10以上を利用してください。
- 無効な部分更新はPydanticの `ValidationError`、互換性のない既存テーブルの登録は `SchemaMismatchError` を送出します。モデル変更時はテーブルを明示的に移行してください。

---

## [1.1.4] - 2026-06-22

### 🐞 修正
- SQLite識別子をSQL生成前に検証し、複合インデックスに未知のフィールドが含まれる場合は拒否するようにしました。
- 未対応の生SQL断片を文字列フィルタとして渡した場合、SQLへ素通しせず `QueryValidationError` を送出するようにしました。
- 非同期版のクエリ検証を同期版と揃え、未知フィールド検証とモデル定義に基づくフィルタ値シリアライズを追加しました。
- 非同期版で `date` / `datetime` / `list` / `dict` のフィルタが正しく動くようにしました。
- `__in` の通常ケースを修正し、空コレクションは0件一致として扱うようにしました。
- `offset` のみを指定した場合もSQLiteで有効な無制限 `LIMIT` 句を生成するようにしました。
- `limit` / `offset` で負数、小数、真偽値、文字列を拒否するよう検証を厳格化しました。
- `insert_many()` に異なるモデル型が混在した場合、明確に `TypeError` を送出するようにしました。
- 読み取り処理と接続終了を既存ロックで直列化し、実行中のクエリと `close()` が競合しないようにしました。
- `vacuum()` と非同期版の `execute_raw()` を既存ロックで保護しました。

### 🧪 テスト
- 危険な文字列フィルタ、非同期版のフィールド検証、シリアライズ対象フィルタ値、`__in`、offset単独指定、ページネーション型検証、混在モデル一括挿入の回帰テストを追加しました。

### 📚 ドキュメント
- APSW 全機能アクセスに向けた段階的な実装計画を追加しました。

### ⚠️ 互換性
- 文字列フィルタは `"age > 10"` や `"name = 'Alice'"` のような単純比較のみサポートします。複雑な条件は `age__gte=10` のようなキーワードフィルタ、または明示的な raw SQL を使ってください。
- コアパッケージのPython 3.9対応は維持します。ただし、一部の開発・オプション依存関係はPython 3.9向けに最新のセキュリティ修正版ホイールを提供していません。信頼できない入力を扱う場合、`speed`・`encryption`・`dev` extrasはPython 3.10以上で利用してください。

---

## [1.1.3] - 2026-05-16

### 🐞 修正
- insert_manyの処理が1.2秒以上かかっていたのを0.6秒程度まで高速化。

---

## [1.1.2] - 2026-05-16

### 🐞 修正
- 無駄な改行の削除とCIの改良。

---

## [1.1.1] - 2026-05-16

### 🚀 追加
- **明示的トランザクション**: 手動でトランザクションを制御するための `atomic()` コンテキストマネージャを `NyanSQLite` に、`async with atomic()` を `NyanSQLiteAIO` に追加しました。
- **入れ子構造のトランザクション**: ネスト（入れ子）された `atomic()` ブロックのサポートを追加しました。

### 🔄 変更
- **スレッドセーフ**: `NyanSQLite` で `threading.RLock` を使用するように変更し、スレッド安全性を向上させました。
- **非同期安全性**: `NyanSQLiteAIO` において、`atomic()` 使用時のデッドロックを防ぐためにリエントラントな非同期ロックを実装しました。

---

## [1.1.0] - 2026-05-16

### 🚀 追加
- **非同期サポート**: `NyanSQLiteAIO` クラスによる `asyncio` の完全サポート。
- **パフォーマンス向上**: `asyncio.to_thread` 内での効率的な行処理により、読み取り操作を最適化。
- **ドキュメント更新**: 非同期利用に関する日英のドキュメントを追加。

### 🔄 変更
- `NyanSQLiteAIO` の `query`, `select`, `search` メソッドの内部最適化。
- 同期版 `NyanSQLite` クラスにおいて、読み取り操作のロック保持時間を最小化。

---

## [1.0.1] - 2026-05-15

### 🐞 修正
- 軽微なバグ修正とパフォーマンスの改善。

---

## [1.0.0] - 2026-05-15

### 🚀 追加
- **Pydantic v2 対応**: Pydanticモデルをそのままデータベーススキーマとして利用可能。
- **Djangoライクなクエリ構文**: `__gte`, `__in`, `__like` などの直感的なフィルタリングをサポート。
- **FTS5 全文検索**: SQLiteのFTS5拡張を利用した高速な全文検索機能。
- **自動インデックス管理**: `Indexed[T]` や `UniqueIndexed[T]` アノテーションによるB-treeインデックスの自動生成。
- **複合インデックス**: Pydanticの `Field` メタデータを介した `CompositeIndex` のサポート。
- **透過的な型処理**: `dict` や `list` などの複雑な型を自動的にJSONとしてシリアライズ/デシリアライズ。
- **WALモードのサポート**: パフォーマンスと並行性の向上のため、デフォルトでWAL（Write-Ahead Logging）モードを有効化。
- **コンテキストマネージャ対応**: `with` 構文による自動的なコネクション終了処理。

### 🔄 変更
- NyanSQLite の初期公開リリース。
