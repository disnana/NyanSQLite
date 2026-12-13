# Validation Guide

NyanSQLite leverages the powerful validation features of Pydantic v2.

## When to Use Validation

Validation is useful when you want to:

- Reject malformed records before saving them.
- Maintain consistent data types within your database.
- Automatically convert data passed as strings into appropriate types (e.g., int, datetime).

## Automatic Validation via Pydantic

Pydantic validates inputs when you construct a model with `User(...)`. Pass validated models to `insert()` and `insert_many()`. Enable `ConfigDict(validate_assignment=True)` if you also need to validate later assignments.

```python
from pydantic import BaseModel, Field, ValidationError
from nyansqlite import NyanSQLite

class User(BaseModel):
    id: int
    name: str = Field(min_length=2)
    email: str # Requires pydantic[email] to use EmailStr
    age: int = Field(ge=0, le=150)

db = NyanSQLite(":memory:")
db.register(User)

# OK
db.insert(User(id=1, name="Alice", email="alice@example.com", age=30))

# Validation fails (raises Pydantic's ValidationError)
try:
    db.insert(User(id=2, name="A", email="invalid", age=-1))
except ValidationError as e:
    print(f"Validation failed: {e}")
```

## Validation During `update()`

When using the `update()` method, the field values are also checked against the Pydantic model definition.

```python
# Attempt to update age to an invalid value
try:
    db.update(User, where={"id": 1}, age=200) # Violates Field(le=150)
except ValidationError as e:
    print(f"Update failed: {e}")
```

### Which value is stored

When an update requires whole-row validation, RC2 saves the converted values of the requested fields. The example converts a string to a boolean. Pass a boolean directly when your model rejects strings, for example under strict validation.

```python
from nyansqlite import NyanSQLite
from pydantic import BaseModel, ConfigDict


class Flag(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    active: bool


with NyanSQLite() as flags:
    flags.register(Flag)
    flags.insert(Flag(id=1, active=True))
    changed = flags.update(Flag, where={"id": 1}, active="false")
    assert changed == 1
    assert flags.get(Flag, id=1).active is False
    assert flags.count(Flag, active=False) == 1
```

If validation would produce different stored values for different rows, a single update raises `QueryValidationError`. Update each row by primary key and group those calls in `atomic()` if they must commit together.

### Nullable values and indexes

RC2 recognizes markers inside `Optional[Indexed[int]]`, `Optional[UniqueIndexed[int]]` and `Optional[Searchable[str]]`. Accepting NULL with `Optional` does not make a Pydantic argument optional at construction. Supply a default such as `= None` to allow omission. Check column types and uniqueness when upgrading.

Use [`select_as()`](read_options.md) to validate just a result model.

## Validating Complex Types

Lists and dictionaries use JSON storage. For a list of string enum values, inherit from `str` as shown below so the JSON array contains strings.

```python
from typing import List, Dict
from enum import Enum

class Role(str, Enum):
    ADMIN = "admin"
    USER = "user"

class Profile(BaseModel):
    id: int
    roles: List[Role]
    metadata: Dict[str, str]

db.register(Profile)

# Automatically JSON serialized and deserialized back to original types
db.insert(Profile(
    id=1,
    roles=[Role.ADMIN],
    metadata={"login": "2024-01-01"}
))
assert db.get(Profile, id=1).roles[0] is Role.ADMIN
assert db.select(Profile, ["roles"]) == [{"roles": ["admin"]}]
db.close()
```

## Strict Deserialization (`strict_deserialization`)

When loading data from the database, you can control the behavior for corrupted data (e.g., malformed JSON) via the `NyanSQLite` constructor:

- `strict_deserialization=False` (default): Emits a warning and returns raw data.
- `strict_deserialization=True`: Raises a `ValueError`.

```python
with NyanSQLite(":memory:", strict_deserialization=True) as db:
    db.register(Profile)
```

## Validation on reads

When [streaming](streaming.md), `stream_query()` applies the same model validation as `query()` to each page. `stream_select()` and `select()` return dictionaries of decoded fields without full model validation. Choose models when you rely on cross-field constraints or custom validators. Even with `strict_deserialization=False`, subsequent model validation may raise `ValidationError` for a raw value.

## Related References

- [NyanSQLite API Reference](../api/nyansqlite.md)
- [Pydantic Documentation](https://docs.pydantic.dev/)
