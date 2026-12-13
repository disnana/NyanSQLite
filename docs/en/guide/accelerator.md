# Optional Rust accelerator

**`2.0.0a1` is an unpublished development build for further comparisons.** It includes the [1.x bulk insert prototype](https://github.com/disnana/NyanSQLite/pull/27) and adds an optional Rust extension. Omit `accelerator` on `1.3.0rc3` and the 1.x prototype. Both predate this option.

## Try it from source

Activate a separate virtual environment (CPython 3.9 or later) in the root of the `2.0.0a1` checkout containing `native/`. The first command installs the Python package alone. To try the extension, install a current stable Rust toolchain with Cargo and a system linker, then run the second command in the same environment.

```bash
python -m pip install .
python -m pip install ./native
```

The second command builds and installs a separate wheel for `nyansqlite-native` (`0.1.0a1`) locally. This unpublished extension targets standard CPython builds with the GIL enabled.

## Choose a mode per connection

Pass `accelerator` by keyword to `NyanSQLite` or `NyanSQLiteAIO`. You can change modes when reopening a connection. Keep your existing model names and SQLite files. No conversion is required.

| `accelerator` | When to use it | What happens at startup |
| --- | --- | --- |
| `"python"` | Keep the default or establish a baseline | The client skips importing the extension. |
| `"auto"` | Run the same code with or without the extension | The client uses Rust if installed. It falls back to Python only if the extension itself is absent. |
| `"rust"` | Require Rust for a deployment check or benchmark | A missing extension raises `AcceleratorUnavailableError`. |

If the installed extension is broken, lacks a dependency or is incompatible with the Python package, both `"auto"` and `"rust"` raise `AcceleratorUnavailableError` before opening the database. Reinstall both packages from the same checkout in the same environment. To continue with Python, explicitly select `"python"`. After startup, a failed operation is never automatically retried with another implementation.

## Reopen the same file

This example saves one product in a temporary database, reopens it in `"auto"` mode and inserts 64 more. It checks repeated and missing IDs, then reopens the file with Python to verify the row count.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Product(BaseModel):
    id: int
    name: str


with TemporaryDirectory() as directory:
    path = str(Path(directory) / "catalog.db")
    with NyanSQLite(path) as db:
        db.register(Product)
        db.insert(Product(id=1, name="Tea"))

    with NyanSQLite(path, accelerator="auto") as db:
        db.register(Product)
        info = db.accelerator_info
        print(db.backend, info.requested, info.active, info.version, info.reason)
        assert db.accelerator == info.active
        db.insert_many([Product(id=i, name=f"Item {i}") for i in range(2, 66)])
        ids = list(range(65, 0, -1))
        rows = db.get_many(Product, ids + [65, 99], chunk_size=16)
        assert [row.id if row is not None else None for row in rows] == ids + [65, None]
        assert rows[0] is rows[-2]

    with NyanSQLite(path) as db:
        db.register(Product)
        assert db.count(Product) == 65
```

`db.backend` identifies the SQLite driver (`"apsw"` or `"sqlite3"`). `db.accelerator` is the active mode (`"python"` or `"rust"`). The immutable `AcceleratorInfo` object at `db.accelerator_info` records the requested mode (`requested`), selected mode (`active`), extension version (`version`) and selection reason (`reason`). These properties are available without `await` on both clients.

With `"auto"`, the last three values are `rust 0.1.0a1 available` when the extension is installed or `python None not-installed` when it is absent. Selecting `"python"` or `"rust"` directly gives the reason `"explicit"`.

## Require Rust on an async connection

Run this standalone example with the extension installed. It reads string keys two at a time and preserves request order, including duplicates across pages.

```python
import asyncio

from nyansqlite import NyanSQLiteAIO
from pydantic import BaseModel


class Label(BaseModel):
    __nyan_primary_key__ = "code"
    code: str


async def main():
    async with NyanSQLiteAIO(accelerator="rust") as db:
        assert db.accelerator == "rust"
        await db.register(Label)
        await db.insert_many([Label(code="A"), Label(code="B")])
        keys = iter(["B", "A", "B", "C"])
        async with db.stream_many(Label, keys, page_size=2) as rows:
            codes = [row.code if row is not None else None async for row in rows]
        assert codes == ["B", "A", "B", None]


asyncio.run(main())
```

## Which operations use Rust

- For [`get_many()`](read_options.md) and [`stream_many()`](scale_options.md), Rust can validate single-column primary keys (`int`, `str` or `bytes`), deduplicate keys for the lookup and restore request order. The handling of missing keys, including `None` and `require_all=True`, stays the same.
- For [`insert_many()`](best_practices.md), Rust can build rows from a built-in `list` of models whose fields can be bound directly. Models with custom serializers or field exclusions still use `model_dump()`.
- For eligible multi-row reads such as `query()` and `get_many()`, Rust maps values to model fields and invokes validation one row at a time.
- The extension links no separate copy of SQLite. SQL generation and execution, Pydantic validation, serialization and transaction handling follow the existing paths. Keep any application-level encryption in place.

## SQL handling shared by both modes

The synchronous `Product` example has 66 distinct lookup keys. The four full chunks of 16 keys reuse the same SQL string. `get_many()` builds a shorter statement for the last two keys and binds fresh values for every chunk. It converts all 65 fetched rows to models in one batch before restoring the input order, including duplicate and missing positions.

Both Python and Rust modes cache up to 64 strings of `IN` placeholders for `__in` and `get_many()`. Only strings with at most 1,024 placeholders qualify. This cache contains no column names, lookup values or results. SQLite's variable limit and the meaning of `chunk_size` stay the same.

## Pydantic Core and the GIL

Even with `accelerator="python"`, multi-row reads of eligible models already call `SchemaValidator.validate_python()` from the Rust-based Pydantic Core library directly. With Rust active, both clients check that the current validator is the same object registered for the model. For sufficiently large batches, Rust builds a dictionary for each row and calls that same validator in query order. Smaller batches follow the existing path. The cutoff may change during development.

- Rust skips a decoder call only when it recognizes the exact built-in function that returns its input unchanged. Custom decoders and field validators still run in order. Processing stops at the first failing row.
- Models with custom constructors, model validators, `model_post_init()` or `default_factory` still use their constructors. The same applies if `model_rebuild()` replaces the registered validator. `select_as()` retains its existing result-model validation.

The extension accesses Python dictionaries and model attributes and calls Python encoders and decoders. These operations require the global interpreter lock (GIL) on standard CPython builds. Selecting `"rust"` does not release the GIL for these steps. `NyanSQLiteAIO` continues to serialize SQL execution on a single connection.

Performance depends on batch size, duplicate frequency, model conversion and disk I/O. Compare `"python"` and `"rust"` explicitly on the same data and driver. Check that the outputs agree, then time the complete operation, including consumption of streamed results.

## Compare on your machine

Install both packages and run the command from the repository root.

```bash
python scripts/benchmark_accelerator.py
```

The script compares insertion and listing of 4,096 rows in separate in-memory databases. It also compares lookups of 4,096 keys at a 75% hit rate, with 32 distinct keys or all distinct keys. It checks stored values, order, misses and shared references for duplicate keys. Each mode runs eight timed rounds in alternating order. The JSON field `median_us` measures the synchronous call until it returns, in microseconds. A `python_over_rust` ratio above 1 means the Rust call had a lower median.

Repeated primary keys are a good first workload to try. For small reads, models with custom conversions or writes dominated by storage latency, measure your actual inputs and storage before choosing. The script excludes disk persistence and concurrency.
