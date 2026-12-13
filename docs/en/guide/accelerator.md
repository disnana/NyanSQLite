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

This example saves one product in a temporary database, reopens it in `"auto"` mode and inserts two more. It checks repeated and missing IDs, then reopens the file with Python to verify the row count.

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
        db.insert_many([Product(id=2, name="Milk"), Product(id=3, name="Coffee")])
        rows = db.get_many(Product, [3, 1, 3, 9])
        assert [row.name if row is not None else None for row in rows] == [
            "Coffee", "Tea", "Coffee", None
        ]

    with NyanSQLite(path) as db:
        db.register(Product)
        assert db.count(Product) == 3
```

`db.backend` identifies the SQLite driver (`"apsw"` or `"sqlite3"`). `db.accelerator` is the active mode (`"python"` or `"rust"`). The immutable `AcceleratorInfo` object at `db.accelerator_info` records the requested mode (`requested`), selected mode (`active`), extension version (`version`) and selection reason (`reason`). These properties are available without `await` on both clients.

With `"auto"`, the last three values are `rust 0.1.0a1 available` when the extension is installed or `python None not-installed` when it is absent. Selecting `"python"` or `"rust"` directly gives the reason `"explicit"`.

## Require Rust on an async connection

Run this independent example with the extension installed. It reads string keys two at a time and preserves request order, including duplicates across pages.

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
- The extension links no separate copy of SQLite. SQL generation and execution, Pydantic validation, serialization and transaction handling follow the existing paths. Keep any application-level encryption in place.

## Pydantic Core and the GIL

Even with `accelerator="python"`, multi-row reads of eligible models already call `SchemaValidator.validate_python()` from the Rust-based Pydantic Core library directly. Models with custom initialization or model validators still go through their constructors. Both paths validate the data.

The extension accesses Python dictionaries and model attributes and calls Python encoders. These operations require the global interpreter lock (GIL) on standard CPython builds. Selecting `"rust"` does not release the GIL for these steps. `NyanSQLiteAIO` continues to serialize SQL execution on a single connection.

Performance depends on batch size, duplicate frequency, model conversion and disk I/O. Compare `"python"` and `"rust"` explicitly on the same data and driver. Check that the outputs agree, then time the complete operation, including consumption of streamed results.
