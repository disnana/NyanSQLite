# NyanSQLite Documentation

A Pydantic-native SQLite wrapper that allows you to use Pydantic models directly as database schemas, providing type safety and high performance.

[Changes in 1.3.0rc3](../../CHANGELOG.md) · [RC3 examples](guide/scale_options.md) · [Lists, aggregates and pagination](guide/read_options.md) · [Choosing between models and selected columns](guide/streaming.md)

## Table of Contents

- [Concept](#concept)
- [Installation](#installation)
- [Quick Start](#quick-start)
- [Guides](#guides)
  - [Tutorial](guide/tutorial.md)
  - [Validation](guide/validation.md)
  - [Async Support](guide/async.md)
  - [Lists, aggregates and pagination](guide/read_options.md)
  - [Streaming Reads](guide/streaming.md)
  - [RC3 key reads, admission and storage](guide/scale_options.md)
  - [Rust accelerator (preview)](guide/accelerator.md)
  - [Transactions](guide/transactions.md)
  - [Error Handling](guide/error_handling.md)
  - [Performance](guide/performance.md)
  - [Best Practices](guide/best_practices.md)
  - [Encryption](guide/encryption.md)
  - [Exceptions](guide/exceptions.md)
- [API Reference](api/nyansqlite.md)

---

## Concept

### The Problem

Traditional database solutions require learning SQL, managing connections, and handling serialization manually. Also, you often need to write separate validation logic to ensure data integrity.

### The Solution

**NyanSQLite** bridges this gap by mapping Pydantic models directly to SQLite tables:

1. **Type Safe**: Use Pydantic type hints directly as your database schema.
2. **Auto Serialization**: Transparently handle complex types like dict, list, and datetime.
3. **Django-like Queries**: Intuitive syntax for complex filtering without writing SQL.
4. **Fast Search**: Built-in support for SQLite's FTS5 full-text search.

### Design Principles

1. Writes inside `atomic()` commit with the outer transaction.
2. The sync client serializes connection access with `threading.RLock`. The async client uses async locks within one event loop.
3. **Zero Config**: Sensible defaults optimized for performance (WAL mode, etc.).

---

## Installation

**Unpublished development build `2.0.0a1`** includes the earlier 1.x prototype for further comparisons. See [how to install and test the optional Rust extension](guide/accelerator.md).

To install the stable version in a fresh virtual environment, run the following command.

```bash
python -m pip install nyansqlite
```

Use Python 3.9 or later. The standard install includes `apsw>=3.40.0.0` and `pydantic>2.0.0`.

To try the **unreleased 1.3.0rc3 candidate (2026-12-13)**, activate a separate virtual environment and run these commands from the RC3 source directory.

```bash
python -m pip install .
python -c "import nyansqlite; print(nyansqlite.__version__)"  # 1.3.0rc3
```

When upgrading from stable 1.2.1 or RC1, run the default `register()` on a copy of the database. Starting with RC2, NyanSQLite interprets types and indexes differently for annotations such as `Optional[UniqueIndexed[int]]`. Check column types, duplicate values and existing full-text tables before enabling automatic migrations. If your application imports `orjson`, declare it directly.

---

## Quick Start

### Basic Usage

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite, Indexed, Searchable

# 1. Define your schema
class Article(BaseModel):
    id: int                      # 'id' field becomes the primary key automatically
    author: Indexed[str]         # Indexed column
    title: Searchable[str]       # Full-text search enabled
    body: Searchable[str]        # Full-text search enabled
    views: int = 0

# 2. Initialize DB & Register model
db = NyanSQLite(":memory:")
db.register(Article)

# 3. Insert data
db.insert(Article(
    id=1,
    author="neko",
    title="Mastering SQLite",
    body="NyanSQLite makes data management easy."
))

# 4. Query (Django-like)
articles = db.query(Article, author="neko", views__gte=0)

# 5. Full-text search
results = db.search(Article, "SQLite")
for hit in results:
    print(f"Found: {hit.title}")

db.close()
```

---

## Guides

For more detailed information, please refer to the following guides:

- **[Tutorial](guide/tutorial.md)**: Extended examples including multiple tables and advanced features.
- **[Validation](guide/validation.md)**: Schema validation and data handling with Pydantic.
- **[Async Support](guide/async.md)**: Using NyanSQLite in asynchronous environments.
- **[Lists, aggregates and pagination](guide/read_options.md)** — Validate summaries, aggregate amounts, batch records and request a following page.
- **[Streaming Reads](guide/streaming.md)** — Iterate over models or selected fields in integer primary key order.
- **[RC3 key reads, admission and storage](guide/scale_options.md)** — Stream keys, tune waits under load and check free space before a migration.
- **[Transactions](guide/transactions.md)**: Ensuring data integrity and optimizing bulk writes.
- **[Error Handling](guide/error_handling.md)**: Handling exceptions and troubleshooting.
- **[Performance](guide/performance.md)**: Tuning NyanSQLite for maximum speed.
- **[Best Practices](guide/best_practices.md)**: Recommended patterns for production use.
- **[Encryption](guide/encryption.md)** — Encrypt individual fields in your application. The library has no built-in encryption layer.
- **[Exceptions](guide/exceptions.md)**: Complete exception class reference.

---

## API Reference

Complete documentation for all classes and methods.

- **[NyanSQLite](api/nyansqlite.md)**
