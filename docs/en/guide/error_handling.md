# Error Handling

NyanSQLite-specific errors inherit from `NyanSQLiteError`. Pydantic input failures raise `pydantic.ValidationError`; SQLite failures retain the exception type of the active backend.

```python
from pydantic import BaseModel, ValidationError
from nyansqlite import NyanSQLite, QueryValidationError, SchemaMismatchError

class User(BaseModel):
    id: int
    age: int

with NyanSQLite("app.db") as db:
    try:
        db.register(User)
        db.update(User, where={"id": 1}, age="invalid")
    except SchemaMismatchError as exc:
        print(f"Existing table differs from the model: {exc}")
    except ValidationError as exc:
        print(f"Invalid update value: {exc}")
    except QueryValidationError as exc:
        print(f"Invalid filter: {exc}")
```

`register()` checks an existing table's columns, types, primary key, nullability, and FTS searchable columns against the model. By default, mismatches raise `SchemaMismatchError` and leave the schema unchanged. Preview the steps with `db.plan_migration(Model)`, apply them with `db.migrate(Model)`, then register the model (see Schema migration below).

For ordinary models, `update()` validates the types and constraints of changed fields. With custom field or model validators or model configuration, it validates affected rows inside the transaction before writing. A validation failure leaves the rows unchanged.

An exception that propagates out of `atomic()` rolls back the block. The async client also keeps the connection protected until an in-flight SQLite call completes after cancellation.

See the [exception reference](exceptions.md) for the available classes.

## When a column disappears after registration

**1.3.0rc2 (release candidate)** qualifies column references in generated SQL. Suppose another connection renames `title` to `subject` after registration. With SQLite’s double-quoted string compatibility (DQS), `SELECT "title" FROM "article"` could return the literal string `"title"` for every row. The qualified reference in `SELECT "article"."title" FROM "article"` fails if the column is missing.

- This covers full model reads with `query()`, `get()`, `search()` and `stream_query()`, requested columns in `select()` and `stream_select()`, filters and ordering. Update and delete predicates also resolve actual columns. SQL passed to `execute_raw()` and connection DQS settings remain unchanged.
- Missing references raise `apsw.SQLError` or `sqlite3.OperationalError`. A snapshot that still sees the old schema may defer the failure until the next read after the block exits. A mismatched primary key definition at the start of a stream raises `SchemaMismatchError`.
- Models with explicit `rowid`, `oid` or `_rowid_` fields (case insensitive) check those columns before reads and writes. If one disappears, `SchemaMismatchError` prevents a fallback to the hidden SQLite row ID.
- For other models, selecting unaffected fields can succeed even if other columns changed. The `strict_deserialization` option controls how stored values are decoded.

Close active [streaming reads](streaming.md) and confirm that any external migration has finished. Register the current model on a fresh connection. If `register()` raises `SchemaMismatchError`, check whether the model or the table needs updating. To preserve data during a rename, see `__nyan_renames__` below.

## Preflight checks for upgrades from 1.2.1 and RC1

1. Pause writers, restore a backup to a separate location and open it. Keep other processes from writing during migration. If you migrated on an older version, compare the original tables, primary keys, values and indexes. Row counts alone cannot reveal overwritten values.
2. On the restored copy, run `plan = db.plan_migration(Model, fill=...)` and review `plan.blocked`, `plan.has_destructive`, `plan.sql` and `plan.describe()`. The SQL list omits Python row conversions and checks. Registration may still create missing tables or indexes even when the migration plan is empty.
3. Older versions could store `Optional[UniqueIndexed[int]]` or `Optional[Annotated[int, ...]]` as TEXT. RC2 resolves these annotations to INTEGER. Check the original values and search for duplicates after conversion. For instance, `"01"` and `"1"` both become 1.
4. Rehearse migration and registration on the copy. Reopen the database and compare values, primary keys, unique constraints and search results. If anything differs unexpectedly, review the plan before touching the original.

This in-memory example stops after detecting a duplicate in an older schema. SQLite can cast nonnumeric strings to integers, so validate the original values separately for real data.

```python
from typing import Optional
from pydantic import BaseModel
from nyansqlite import NyanSQLite, UniqueIndexed


class Member(BaseModel):
    id: int
    code: Optional[UniqueIndexed[int]]


with NyanSQLite() as db:
    db.execute_raw('CREATE TABLE member (id INTEGER PRIMARY KEY, code TEXT)')
    db.execute_raw('INSERT INTO member VALUES (?, ?), (?, ?)', (1, "01", 2, "1"))
    plan = db.plan_migration(Member)
    print(plan.blocked, plan.has_destructive, plan.sql)
    duplicates = db.execute_raw(
        'SELECT CAST(code AS INTEGER) AS n, COUNT(*) AS copies FROM member '
        'WHERE code IS NOT NULL GROUP BY CAST(code AS INTEGER) HAVING COUNT(*) > 1'
    )
    assert duplicates == [{"n": 1, "copies": 2}]
```

### When automatic migration stops

| Finding | Next step |
| --- | --- |
| Index with the expected name but different table, column order, uniqueness, collation, direction or partial predicate | Inspect `PRAGMA index_list` and `PRAGMA index_xinfo`. When changing `Indexed` to or from `UniqueIndexed`, resolve duplicates, install the intended index manually and check again. |
| Ordinary table named like `audit_fts`, unverified FTS5 table or trigger ownership, or a working name already in use | Identify each object's purpose before renaming or migrating it manually. Avoid dropping objects solely because of their names. |
| Rebuilding a table with inbound or outbound foreign keys, generated columns, custom triggers, non-model indexes or table-level UNIQUE constraints | Plan a manual migration that preserves the related tables and foreign keys. Inventory and verify custom triggers and indexes outside the model as well. |

A rebuild with `fill` in RC2 includes the minimum integer primary key and rows with NULL in a user-defined `rowid` column. It checks counts and preserved keys before replacing the table.

The default `register()` raises `SchemaMismatchError` for conflicting index definitions or unverified FTS ownership. If `plan.blocked` contains reasons, `migrate()` and registration with automatic migration stop with `MigrationError`. Setting `allow_destructive=True` cannot override a blocked plan.

`register(Model, on_mismatch="migrate")` applies migration, index creation and FTS registration in one transaction. If a unique index fails to build, column additions roll back too. Separate calls to `migrate()` and `register()` commit separately unless you wrap them in `atomic()`. Take any backup before entering a transaction.

## Schema migration

On the **development branch**, use [`get_storage_stats()` and `plan.requires_rebuild`](scale_options.md) before rebuilding a table or FTS index. Budget separately for WAL growth and backups.

After changing a model, bring the existing table in line with `migrate()` before `register()`.

```python
plan = db.plan_migration(User)   # reads only; nothing is changed
print(plan)                      # readable summary
print(plan.sql)                  # the SQL that would run

db.migrate(User)                 # applies data-preserving changes directly
db.register(User)
```

| Change | Behavior |
| --- | --- |
| Add a column (`Optional` or has a default) | Runs directly (`ALTER TABLE ... ADD COLUMN`) |
| NOT NULL -> nullable | Runs directly (the table is rebuilt) |
| Drop a column, change a type, nullable -> NOT NULL | Needs `allow_destructive=True` |
| Add a required column with no default to a table that has rows | Supply `fill`, provide a default or use `Optional` to avoid `MigrationError` |
| Change `Searchable` fields | Rebuilds only the full-text table; source data is untouched |

Before dropping columns or changing types, review the affected fields and steps with `plan_migration()` and verify that the database can be restored from a backup. See the example below.

- Everything runs in one transaction and rolls back on failure. Inside `atomic()` it rolls back with the outer block.
- A table rebuild copies rows into a new table and checks that the values fit the new types before swapping. Moving `"abc"` into an integer column raises `MigrationError` and leaves the original table unchanged.
- Defaults come from the field's `default=`. `default_factory` produces a different value per call, so it cannot fill existing rows.
- Take a backup first with `VACUUM INTO` if you need one.
- Async: `await db.migrate(...)` and `await db.plan_migration(...)`.

### Stating what cannot be inferred

Changes that the types cannot express are written by the caller.

**Renaming a column**: put `__nyan_renames__ = {"new_name": "old_name"}` on the model. Without it, a rename is treated as dropping the old column and adding a new one, and the values are not carried over.

```python
class User(BaseModel):
    __nyan_renames__ = {"email": "email_address"}
    id: int
    name: str
    email: str
```

**Values for new or converted columns**: pass `fill=`. Each value is a constant or a function that receives an existing row (a dict of column name to stored value).

This example is independent of the rename above. Assume a file-backed `user` table with `id: int`, `age: int` and `day: str`, where dates look like `"2026/11/19"`. On a fresh connection, preview the addition of `tier` and the conversion of `day` to an integer.

```python
class User(BaseModel):
    id: int
    age: int
    day: int
    tier: str


fill = {
    "tier": lambda row: "pro" if row["age"] >= 20 else "free",
    "day": lambda row: int(row["day"].replace("/", "")),
}
plan = db.plan_migration(User, fill=fill)
print(plan)
print(plan.sql)
```

In production, review `plan` and `plan.sql`, verify that the existing dates can be converted, and confirm you have a restorable backup and space for another copy. `plan_migration()` does not execute the `fill` functions. Only after reviewing the changes should you allow the type conversion with `allow_destructive=True`. Run this outside `atomic()`. The `backup=True` option makes an additional copy next to the database just before migration.

```python
result = db.migrate(User, fill=fill, allow_destructive=True, backup=True)
print(result.backup_path)
db.register(User)
```

- `__nyan_renames__` and `fill=` are ignored for columns that have already migrated. RC2 skips unused fill callbacks. Earlier versions could overwrite existing values in a later migration, so supply only the columns you intend to change.
- Values returned by `fill=` are checked against the new column type. A mismatch raises `MigrationError` and rolls everything back.
- A migration that uses `fill=` still needs `allow_destructive=True` when it drops columns or changes types.

### Migrating during registration

Each of these lines is an independent option. Choose the one that matches your migration policy.

```python
db.register(User)                                   # default: SchemaMismatchError on a mismatch
db.register(User, on_mismatch="migrate")            # apply changes that need no destructive opt-in
db.register(User, on_mismatch="migrate", allow_destructive=True)   # also drops and type changes
```

Even with `on_mismatch="migrate"`, column drops and type changes require `allow_destructive=True`. `allow_destructive`, `backup`, and `fill` are passed to `migrate()`.

### Backup

Choose one of these two ways to specify the backup location.

```python
db.migrate(User, allow_destructive=True, backup=True)          # copies to app.db.bak-<timestamp>
db.migrate(User, allow_destructive=True, backup="before.db")   # choose the location
```

No backup is taken by default. SQLite's `VACUUM INTO` runs before any change.

- Nothing is copied when there are no changes, or when the migration is refused for lack of permission.
- An existing target file raises `MigrationError`.
- Automatic naming with `backup=True` requires a file-backed database. For `:memory:`, supply an explicit destination such as `backup="before.db"`.
- Run migrations that take backups outside `atomic()`.
- The path is available as `plan.backup_path` on the returned plan.
