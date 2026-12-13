"""Choose CPU helpers once, before opening the client's SQLite connection."""
from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from importlib import import_module
from typing import Any, Literal, Optional, Protocol, TypeVar

from pydantic import BaseModel

from .exceptions import AcceleratorUnavailableError

Accelerator = Literal["python", "rust", "auto"]
Active = Literal["python", "rust"]
_M = TypeVar("_M", bound=BaseModel)
_MODULE = "nyansqlite_native"
_API_VERSION = 1


@dataclass(frozen=True)
class AcceleratorInfo:
    """The requested and selected CPU implementation, independent of the SQL driver."""

    requested: Accelerator
    active: Active
    version: Optional[str]
    reason: Literal["explicit", "available", "not-installed"]


class NativeAPI(Protocol):
    @abstractmethod
    def prepare_keys(self, keys: tuple[Any, ...], base: type) -> list[Any] | None:
        raise NotImplementedError

    @abstractmethod
    def restore_order(self, keys: tuple[Any, ...], found: dict[Any, _M]) -> list[_M | None]:
        raise NotImplementedError

    @abstractmethod
    def decode_rows(
        self,
        decoders: list[tuple[str, Callable[[Any], Any] | None]],
        rows: list[tuple],
        validate: Callable[..., _M],
        identity: Callable[[Any], Any],
    ) -> list[_M]:
        raise NotImplementedError

    @abstractmethod
    def insert_rows(
        self, fields: tuple[str, ...], encoders: dict[str, Callable[[Any], Any]], objs: list[BaseModel],
    ) -> Iterator[tuple[Any, ...]]:
        raise NotImplementedError


def select_accelerator(requested: Accelerator) -> tuple[AcceleratorInfo, NativeAPI | None]:
    if not isinstance(requested, str) or requested not in ("python", "rust", "auto"):
        raise ValueError("accelerator must be 'python', 'rust' or 'auto'")
    if requested == "python":
        return AcceleratorInfo(requested, "python", None, "explicit"), None
    try:
        module = import_module(_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name == _MODULE:
            if requested == "auto":
                return AcceleratorInfo(requested, "python", None, "not-installed"), None
            raise AcceleratorUnavailableError(
                "The Rust accelerator requires the matching nyansqlite-native wheel. "
                "Install the companion or select accelerator='python'."
            ) from exc
        raise AcceleratorUnavailableError("A dependency of nyansqlite-native is missing") from exc
    except (ImportError, OSError, RuntimeError) as exc:
        raise AcceleratorUnavailableError("Could not load nyansqlite-native") from exc

    api = getattr(module, "API_VERSION", None)
    version = getattr(module, "__version__", None)
    if (
        type(api) is not int or api != _API_VERSION
        or not isinstance(version, str) or not version
        or not all(callable(getattr(module, name, None)) for name in ("prepare_keys", "restore_order", "insert_rows", "decode_rows"))
    ):
        raise AcceleratorUnavailableError(f"Incompatible nyansqlite-native. Expected API version {_API_VERSION}.")
    reason: Literal["explicit", "available"] = "available" if requested == "auto" else "explicit"
    return AcceleratorInfo(requested, "rust", version, reason), module
