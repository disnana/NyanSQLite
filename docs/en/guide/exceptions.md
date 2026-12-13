# Exceptions

NyanSQLite exports these exception classes:

| Exception | When it occurs |
| --- | --- |
| `NyanSQLiteError` | Base class for the library-specific exceptions below |
| `ModelNotRegisteredError` | A model is used before registration |
| `FieldNotFoundError` | A field is absent from the model |
| `QueryValidationError` | A filter or pagination value is invalid |
| `SearchNotEnabledError` | `search()` is called on a model without searchable fields |
| `TableNameCollisionError` | Different models map to the same table name |
| `SchemaMismatchError` | An existing table differs from the model being registered |
| `MigrationError` | A migration or backup cannot proceed |
| `AcceleratorUnavailableError` | The [preview Rust extension](accelerator.md) is missing in `"rust"` mode, or broken or incompatible in `"auto"` or `"rust"` mode. Raised before the database opens. |
| `AdmissionTimeoutError` | [Async admission in RC3](scale_options.md) timed out or rejected immediately when full. Also inherits `TimeoutError`. |

[Streaming reads](streaming.md) raise `QueryValidationError` for invalid paging, key types or field lists. Using a stream from another thread or task raises `RuntimeError`. A mismatched table key raises `SchemaMismatchError`. [Column changes after registration](error_handling.md) can surface as backend errors during a read.

Invalid model input or update values raise Pydantic's `ValidationError`. SQLite failures retain APSW or `sqlite3` exception types; they are not wrapped in `NyanSQLiteError`.

## Exceptions to distinguish in RC3

- Specifying `admission_timeout` without `max_pending_operations` or using an out-of-range `busy_timeout_ms` raises `ValueError` before the connection opens.
- `stream_many(require_all=True)` raises `KeyError` before delivering a page with a missing key. Output from earlier pages remains.

- Among [read operations](read_options.md), a missing key with `get_many(require_all=True)` raises `KeyError`. Invalid result records in `select_as()` raise `pydantic.ValidationError`.
- Unexpected storage types during `aggregate()` raise `SchemaMismatchError`. Integer sum overflow raises a SQLite backend exception.
- Empty field lists in `select()`, duplicate stream filter keys and bulk updates needing different stored values per row raise `QueryValidationError`. An unknown operator on a known field in the existing `query()` raises `ValueError`.
- If two classes such as `UserAuth` and `User_auth` map to the same table, choose names with distinct snake-case forms. There is no `__tablename__` override.

In 1.3.0rc3 (release candidate), import the base exception directly from the package as shown below. To support 1.2.1 as well, use `from nyansqlite.exceptions import NyanSQLiteError`.

```python
from pydantic import ValidationError
from nyansqlite import NyanSQLiteError, SchemaMismatchError

try:
    # Register a model or perform an operation.
    ...
except SchemaMismatchError:
    # Explicit schema migration is required.
    ...
except ValidationError:
    # A model value is invalid.
    ...
except NyanSQLiteError:
    # Another library-specific error occurred.
    ...
```
