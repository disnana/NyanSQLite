"""Select the Pydantic row validator for ordinary models."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel
from pydantic_core import SchemaValidator

from ._accelerator import NativeAPI
from ._types import identity_deserializer

_M = TypeVar("_M", bound=BaseModel)
# Avoid crossing the extension boundary to set up a column plan for tiny reads.
_NATIVE_ROW_MIN = 16


def direct_row_validator(model: type[BaseModel]) -> SchemaValidator | None:
    """Use Pydantic Core when it has the same construction semantics as ``model(**data)``.

    The model constructor supplies ``self_instance`` to the same validator.
    A model validator can return a different instance in the direct path, so
    models with custom construction or model validators use their constructor.
    """
    if model.__mro__[1] is not BaseModel or model.__init__ is not BaseModel.__init__:
        return None
    if model.__pydantic_post_init__ is not None or model.__pydantic_decorators__.model_validators:
        return None
    if any(field.default_factory is not None for field in model.model_fields.values()):
        return None
    if any(name in model.__dict__ for name in ("__new__", "__getattribute__", "__get_pydantic_core_schema__")):
        return None
    validator = model.__pydantic_validator__
    return validator if isinstance(validator, SchemaValidator) else None


def decode_models(
    model: type[_M],
    validator: SchemaValidator | None,
    decoders: dict[str, Callable[[Any], Any]],
    columns: list[str],
    rows: list[tuple],
    native: NativeAPI | None,
) -> list[_M]:
    """Apply the same decoding and validation rules to both clients."""
    plan = [(name, decoders.get(name)) for name in columns]
    if validator is not None and validator is model.__pydantic_validator__:
        validate = validator.validate_python
        if native is not None and len(rows) >= _NATIVE_ROW_MIN:
            return native.decode_rows(plan, rows, validate, identity_deserializer)
        return [validate({name: decode(value) for (name, decode), value in zip(plan, row)
                          if decode is not None}) for row in rows]
    return [model(**{name: decode(value) for (name, decode), value in zip(plan, row)
                     if decode is not None}) for row in rows]
