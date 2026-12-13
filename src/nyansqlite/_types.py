from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from datetime import date, datetime
from functools import lru_cache
from typing import Any, Callable, Union, get_args, get_origin

try:
    from typing import Annotated  # 3.9+
except ImportError:  # pragma: no cover
    from typing import Annotated

from ._markers import _NyanIndexedMarker, _NyanSearchableMarker

try:
    from pydantic_core import from_json as _pydantic_from_json
except ImportError:  # pragma: no cover - Pydantic v2 normally provides this
    _pydantic_from_json = None


def _json_loads(value: str) -> Any:
    """Use Pydantic Core's fast parser, preserving stdlib edge-case behavior."""
    if _pydantic_from_json is not None:
        try:
            return _pydantic_from_json(value)
        except ValueError:
            # The stdlib accepts a few inputs (for example lone surrogate
            # escapes) that the faster parser rejects. Keep that behavior.
            pass
    return json.loads(value)

# ── annotation inspection ──────────────────────────────────────────────── #

def _markers(annotation: Any) -> Iterator[Any]:
    """Inspect metadata on either side of Optional without entering containers."""
    while True:
        origin = get_origin(annotation)
        args = get_args(annotation)
        if origin is Annotated:
            yield from args[1:]
            annotation = args[0]
        elif origin is Union or _is_union_type(annotation):
            members = [arg for arg in args if arg is not type(None)]
            if len(members) != 1:
                return
            annotation = members[0]
        else:
            return


def is_indexed(annotation: Any) -> tuple[bool, bool]:
    """Return ``(is_indexed, is_unique)``."""
    indexed = False
    for marker in _markers(annotation):
        if isinstance(marker, _NyanIndexedMarker):
            if marker.unique:
                return True, True
            indexed = True
    return indexed, False


def is_searchable(annotation: Any) -> bool:
    return any(isinstance(marker, _NyanSearchableMarker) for marker in _markers(annotation))


def unwrap_annotated(annotation: Any, _depth: int = 0, _max_depth: int = 10) -> Any:
    """Strip the ``Annotated[T, ...]`` wrapper and return ``T``.

    Args:
        annotation: Type annotation to unwrap
        _depth: Internal recursion depth counter
        _max_depth: Maximum recursion depth (default 10)

    Returns:
        Unwrapped base type

    Raises:
        RecursionError: If nesting exceeds max_depth (guards against pathological types)
    """
    if _depth > _max_depth:
        raise RecursionError(
            f"Type annotation nesting exceeds maximum depth of {_max_depth}. "
            f"This may indicate a malformed or recursive type definition. "
            f"Annotation: {annotation!r}"
        )
    if get_origin(annotation) is Annotated:
        return unwrap_annotated(get_args(annotation)[0], _depth + 1, _max_depth)
    return annotation


def resolve_type(annotation: Any, _depth: int = 0, _max_depth: int = 10) -> tuple[Any, bool]:
    """Return ``(base_type, is_optional)`` after stripping Annotated and Optional.

    Args:
        annotation: Type annotation to resolve
        _depth: Internal recursion depth counter
        _max_depth: Maximum recursion depth (default 10)

    Returns:
        Tuple of (resolved_type, is_optional)

    Raises:
        RecursionError: If nesting exceeds max_depth
    """
    if _depth > _max_depth:
        raise RecursionError(
            f"Type annotation nesting exceeds maximum depth of {_max_depth}. "
            f"This may indicate a malformed or recursive type definition. "
            f"Annotation: {annotation!r}"
        )

    inner = unwrap_annotated(annotation, _depth=_depth, _max_depth=_max_depth)

    origin = get_origin(inner)

    # typing.Union / Optional[T] / Python 3.10+ T | None
    if origin is Union or (sys.version_info >= (3, 10) and _is_union_type(inner)):
        args = get_args(inner)
        non_none = [a for a in args if a is not type(None)]
        is_opt = type(None) in args
        if len(non_none) == 1:
            base, nested_optional = resolve_type(non_none[0], _depth + 1, _max_depth)
            return base, is_opt or nested_optional
        return inner, is_opt

    return inner, False


@lru_cache(maxsize=512)
def _deserialization_base(annotation: Any) -> Any:
    """Resolve stable model annotations once for repeated row decoding."""
    return resolve_type(annotation)[0]


def _is_union_type(tp: Any) -> bool:
    import types
    return isinstance(tp, getattr(types, "UnionType", type(None)))


# ── Python → SQLite type map ───────────────────────────────────────────── #

_PY_TO_SQL: dict[Any, str] = {
    int:      "INTEGER",
    float:    "REAL",
    str:      "TEXT",
    bytes:    "BLOB",
    bool:     "INTEGER",
    datetime: "TEXT",
    date:     "TEXT",
    dict:     "TEXT",   # JSON
    list:     "TEXT",   # JSON
}


def python_type_to_sqlite(annotation: Any) -> str:
    base, _ = resolve_type(annotation)
    origin = get_origin(base)
    if origin in (list, dict):
        return "TEXT"
    return _PY_TO_SQL.get(base, "TEXT")


# ── value serialization ────────────────────────────────────────────────── #

# Each call creates its own encoding state. Share the stdlib options and
# preserve json.dumps' spacing, Unicode handling and default=str conversion.
_encode_json = json.JSONEncoder(ensure_ascii=False, default=str).encode


def serialize_value(value: Any, annotation: Any = None) -> Any:
    """Convert a Python value to a SQLite-storable scalar."""
    if value is None:
        return None

    # 頻出する基本型を型チェックで先に処理し、resolve_type を回避する
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        # bool は int のサブクラスなので here で処理される可能性があるが、
        # SQLite では bool も int(0/1) として扱うので問題ない。
        # ただし明示的に bool を 0/1 にしたい場合は先にチェックが必要。
        if isinstance(value, bool):
            return int(value)
        return value
    if isinstance(value, float):
        return value

    json_field = annotation is not None and get_origin(resolve_type(annotation)[0]) in (dict, list)
    if isinstance(value, (dict, list)) or json_field:
        return _encode_json(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def compile_serializer(annotation: Any) -> Callable[[Any], Any]:
    """Specialize ordinary values while preserving serialize_value for other inputs.

    Assignment, model_construct and custom serializers can supply a value of a
    different type. In particular, an int field can contain a bool or a date.
    """
    base, _ = resolve_type(annotation)
    origin = get_origin(base)

    if base is int or base is str or base is float or base is bytes:
        def encode_scalar(value: Any) -> Any:
            if type(value) is base or value is None:
                return value
            return serialize_value(value)
        return encode_scalar

    if base is bool:
        return lambda value: int(value) if type(value) is bool else serialize_value(value)
    if base is datetime or base is date:
        return lambda value: value.isoformat() if type(value) is base else serialize_value(value)
    if origin is dict or origin is list:
        return lambda value: _encode_json(value) if type(value) is origin else serialize_value(value, annotation)
    # Other annotations (including Any and mixed unions) never force JSON.
    # Their encoder only needs the runtime value, without resolving the hint again.
    return serialize_value


def deserialize_value(value: Any, annotation: Any, strict: bool = False) -> Any:
    """Convert a SQLite scalar back to the correct Python type.

    Args:
        value: SQLite scalar value
        annotation: Target type annotation
        strict: If True, raise ValueError on malformed data.
               If False, emit warning and return raw/None value (default).

    Returns:
        Deserialized Python value

    Raises:
        ValueError: If strict=True and deserialization fails
    """
    if value is None:
        return None
    if annotation is str or annotation is int or annotation is float or annotation is bytes:
        return value
    try:
        base = _deserialization_base(annotation)
    except TypeError:
        # Annotated metadata can be unhashable; keep those annotations usable.
        base = resolve_type(annotation)[0]
    if base is str or base is int or base is float or base is bytes:
        return value
    origin = get_origin(base)

    if base is bool:
        return bool(value)
    if origin in (dict, list) or base in (dict, list):
        if isinstance(value, str):
            try:
                return _json_loads(value)
            except (json.JSONDecodeError, ValueError) as e:
                if strict:
                    raise ValueError(
                        f"Malformed JSON data: {value!r}. Cannot deserialize as {base}. "
                        f"Error: {e}"
                    ) from e
                import warnings
                warnings.warn(
                    f"Malformed JSON data: {value!r}. Returning as raw string. "
                    f"Error: {e}",
                    category=RuntimeWarning,
                    stacklevel=2
                )
                return value
        return value
    if base is datetime:
        try:
            return datetime.fromisoformat(value)
        except (ValueError, TypeError, AttributeError) as e:
            if strict:
                raise ValueError(
                    f"Invalid datetime format: {value!r}. Expected ISO8601 format (YYYY-MM-DDTHH:MM:SS). "
                    f"Error: {e}"
                ) from e
            import warnings
            warnings.warn(
                f"Invalid datetime format: {value!r}. Expected ISO8601 format. "
                f"Returning as raw value. Error: {e}",
                category=RuntimeWarning,
                stacklevel=2
            )
            return value
    if base is date:
        try:
            return date.fromisoformat(value)
        except (ValueError, TypeError, AttributeError) as e:
            if strict:
                raise ValueError(
                    f"Invalid date format: {value!r}. Expected ISO8601 format (YYYY-MM-DD). "
                    f"Error: {e}"
                ) from e
            import warnings
            warnings.warn(
                f"Invalid date format: {value!r}. Expected ISO8601 format (YYYY-MM-DD). "
                f"Returning as raw value. Error: {e}",
                category=RuntimeWarning,
                stacklevel=2
            )
            return value
    return value


def identity_deserializer(value: Any) -> Any:
    return value


def _nullable_bool(value: Any) -> Any:
    return None if value is None else bool(value)


def _simple_decoder(base: Any) -> Callable[[Any], Any] | None:
    if base in (str, int, float, bytes):
        return identity_deserializer
    if base is bool:
        return _nullable_bool
    if get_origin(base) in (dict, list) or base in (dict, list):
        return _json_loads
    return None


def small_projection_decoder(annotation: Any) -> Callable[[Any], Any] | None:
    """Return the builtin conversion when a small SQLite value can be decoded without callbacks."""
    return _simple_decoder(resolve_type(annotation)[0])


def compile_deserializer(annotation: Any, strict: bool = False) -> Callable[[Any], Any]:
    """Prepare the common SQLite-to-Python conversion once per model field."""
    base = resolve_type(annotation)[0]

    simple = _simple_decoder(base)
    if simple is not None and simple is not _json_loads:
        return simple
    if simple is _json_loads:
        def decode_json(value: Any) -> Any:
            if not isinstance(value, str):
                return value
            try:
                return _json_loads(value)
            except (json.JSONDecodeError, ValueError):
                return deserialize_value(value, annotation, strict)
        return decode_json
    if base is datetime:
        def decode_datetime(value: Any) -> Any:
            if value is None:
                return None
            try:
                return datetime.fromisoformat(value)
            except (ValueError, TypeError, AttributeError):
                return deserialize_value(value, annotation, strict)
        return decode_datetime
    if base is date:
        def decode_date(value: Any) -> Any:
            if value is None:
                return None
            try:
                return date.fromisoformat(value)
            except (ValueError, TypeError, AttributeError):
                return deserialize_value(value, annotation, strict)
        return decode_date
    return lambda value: deserialize_value(value, annotation, strict)
