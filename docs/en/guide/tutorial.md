# Tutorial

A step-by-step guide to learning NyanSQLite, from basics to advanced usage.

## Prerequisites

- Python 3.9+
- Basic understanding of Pydantic
- Knowledge of SQLite is helpful but not required

## Installation

To install the stable version in a fresh virtual environment, run the following command.

```bash
python -m pip install nyansqlite
```

Run the examples in order. They use in-memory databases so you can repeat the tutorial. For the optional streaming example, install the release candidate in a separate environment. Before publication, run `python -m pip install .` from the RC2 source directory. After publication, use `python -m pip install "nyansqlite==1.3.0rc2"`.

## Lesson 1: Your First Database

NyanSQLite uses Pydantic models as schemas.

### Defining and Registering a Model

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite

# 1. Define your model (schema)
class User(BaseModel):
    id: int
    name: str
    email: str
    age: int = 0

# 2. Initialize the database
db = NyanSQLite(":memory:")

# 3. Register the model (table is created automatically)
db.register(User)

# 4. Insert data
user = User(id=1, name="Alice", email="alice@example.com", age=35)
db.insert(user)

# 5. Retrieve data
retrieved = db.get(User, id=1)
print(retrieved.name)  # Alice

# Close when done
db.close()
```

### Using Context Manager

```python
with NyanSQLite(":memory:") as db:
    db.register(User)
    assert db.count(User) == 0
# Automatically closed here
```

## Lesson 2: Indexes and Full-Text Search

Leverage NyanSQLite's powerful indexing and FTS5 full-text search capabilities.

```python
from nyansqlite import NyanSQLite, Indexed, Searchable

class Article(BaseModel):
    id: int
    author: Indexed[str]         # B-tree index created
    title: Searchable[str]       # Full-text search target
    body: Searchable[str]        # Full-text search target
    category: str = "general"

db = NyanSQLite(":memory:")
db.register(Article)
db.register(User)
db.insert(user)

# Insert data
db.insert(Article(id=1, author="neko", title="SQLite Basics", body="NyanSQLite is handy."))

# Fast query using index
articles = db.query(Article, author="neko")

# Full-text search
results = db.search(Article, "SQLite")
for hit in results:
    print(hit.title)
```

## Lesson 3: Django-like Queries

Perform complex searches without writing raw SQL.

```python
# Comparison operators
# __gt (>), __gte (>=), __lt (<), __lte (<=), __ne (!=)
old_users = db.query(User, age__gt=30)

# IN clause
selected = db.query(User, id__in=[1, 2, 3])

# LIKE search
search = db.query(User, name__like="Ali%")

# NULL check
null_emails = db.query(User, email__is_null=True)

# Ordering and limits
recent = db.query(User, order_by="id", desc=True, limit=5)
```

## Lesson 4: Bulk Operations (Performance)

Use `insert_many` for handling large datasets.

```python
users = [User(id=i, name=f"User{i}", email=f"user{i}@example.com") for i in range(2, 1002)]

# Insert in one transaction
db.insert_many(users)
assert db.count(User) == 1001
```

**Optional for 1.3.0rc2**. Read only email addresses and check the count. `page_size` caps rows per fetch and `limit` caps the total.

```python
with db.stream_select(User, ["email"], page_size=64, limit=100) as rows:
    assert sum(1 for row in rows if row["email"]) == 100
```

## Lesson 5: Maintenance

```python
# Optimize database (reduce file size)
db.vacuum()

# Rebuild full-text search index
db.rebuild_fts(Article)

# Check existence
if db.exists(User, id=1):
    print("User exists")
db.close()
```

## Next Steps

- [Stream large results](streaming.md) — `stream_query()` / `stream_select()`
- See [validation.md](validation.md) for detailed validation.
- See [performance.md](performance.md) for performance tuning.
- See [API Reference](../api/nyansqlite.md) for full method documentation.
