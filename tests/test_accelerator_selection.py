"""Exercise the optional extension contract even in a pure Python installation."""

from contextlib import asynccontextmanager
from dataclasses import FrozenInstanceError
from inspect import isawaitable
from types import SimpleNamespace
from typing import get_type_hints
from unittest.mock import Mock

import pytest
from pydantic import BaseModel, field_serializer

from nyansqlite import AcceleratorInfo, AcceleratorUnavailableError, NyanSQLite, NyanSQLiteAIO, _accelerator
from nyansqlite._insert import _python_rows


class Item(BaseModel):
    id: int
    name: str


class Custom(BaseModel):
    id: int
    name: str

    @field_serializer("name")
    def upper(self, value):
        return value.upper()


@pytest.fixture(params=[NyanSQLite, NyanSQLiteAIO])
def client(request):
    return request.param


@pytest.fixture
def extension(monkeypatch):
    api = SimpleNamespace(
        API_VERSION=1,
        __version__="0.1.0a1",
        prepare_keys=Mock(side_effect=lambda keys, base: list(dict.fromkeys(keys))),
        restore_order=Mock(side_effect=lambda keys, found: [found.get(k) for k in keys]),
        decode_rows=Mock(side_effect=AssertionError("unexpected batch decoding")),
        insert_rows=Mock(side_effect=_python_rows),
    )
    loader = Mock(return_value=api)
    monkeypatch.setattr(_accelerator, "import_module", loader)
    return loader


async def resolve(value):
    if isawaitable(value):
        return await value
    return value


@asynccontextmanager
async def opened(client, **options):
    db = client(**options)
    try:
        yield db
    finally:
        await resolve(db.close())


async def test_default_does_not_import_or_use_native(client, extension):
    assert get_type_hints(client.__init__)["accelerator"] == _accelerator.Accelerator
    async with opened(client) as db:
        assert db.accelerator_info == AcceleratorInfo("python", "python", None, "explicit")
        assert db.accelerator == "python"
        with pytest.raises(FrozenInstanceError):
            db.accelerator_info.active = "rust"
        await resolve(db.register(Item))
        obj = Item(id=1, name="a")
        await resolve(db.insert_many([obj]))
        assert await resolve(db.get_many(Item, [1])) == [obj]
    extension.assert_not_called()


async def test_missing_module_is_the_only_automatic_fallback(client, extension, tmp_path):
    extension.side_effect = ModuleNotFoundError(name="nyansqlite_native")
    async with opened(client, accelerator="auto") as db:
        assert db.accelerator_info == AcceleratorInfo("auto", "python", None, "not-installed")
    path = tmp_path / "unopened.db"
    with pytest.raises(AcceleratorUnavailableError, match="nyansqlite-native") as caught:
        client(str(path), accelerator="rust")
    assert caught.value.__cause__ is extension.side_effect
    assert not path.exists()


@pytest.mark.parametrize("bad", ["apsw", "Rust", True, None, []])
async def test_invalid_option_before_open(client, extension, tmp_path, bad):
    path = tmp_path / "unopened.db"
    with pytest.raises(ValueError, match="accelerator"):
        client(str(path), accelerator=bad)
    extension.assert_not_called()
    assert not path.exists()


@pytest.mark.parametrize("mode", ["auto", "rust"])
@pytest.mark.parametrize("failure", [ImportError("ABI"), OSError("load"), ModuleNotFoundError(name="other")])
async def test_broken_module_before_open(client, extension, tmp_path, mode, failure):
    extension.side_effect = failure
    path = tmp_path / "unopened.db"
    with pytest.raises(AcceleratorUnavailableError) as caught:
        client(str(path), accelerator=mode)
    assert caught.value.__cause__ is failure
    assert not path.exists()


@pytest.mark.parametrize(
    "key,value",
    [
        ("API_VERSION", 0),
        ("API_VERSION", True),
        ("__version__", ""),
        ("__version__", None),
        ("prepare_keys", None),
        ("restore_order", 1),
        ("insert_rows", False),
        ("decode_rows", None),
    ],
)
async def test_incompatible_module_before_open(client, extension, tmp_path, key, value):
    setattr(extension.return_value, key, value)
    path = tmp_path / "unopened.db"
    with pytest.raises(AcceleratorUnavailableError, match="Incompatible"):
        client(str(path), accelerator="auto")
    assert not path.exists()


@pytest.mark.parametrize(("mode", "reason"), [("auto", "available"), ("rust", "explicit")])
async def test_dispatch_once_and_keep_custom_serializers(client, extension, mode, reason):
    api = extension.return_value
    async with opened(client, accelerator=mode) as db:
        assert db.accelerator == "rust"
        assert db.accelerator_info == AcceleratorInfo(mode, "rust", api.__version__, reason)
        await resolve(db.register(Item))
        obj = Item(id=1, name="a")
        await resolve(db.insert_many([obj]))
        assert await resolve(db.get_many(Item, [1, 2, 1])) == [obj, None, obj]
        api.prepare_keys.assert_called_once_with((1, 2, 1), int)
        api.restore_order.assert_called_once_with((1, 2, 1), {1: obj})
        await resolve(db.insert_many((Item(id=2, name="b"),)))
        await resolve(db.register(Custom))
        await resolve(db.insert_many([Custom(id=1, name="lower")]))
        assert await resolve(db.get_many(Custom, [1])) == [Custom(id=1, name="LOWER")]
        api.insert_rows.assert_called_once()
    extension.assert_called_once_with("nyansqlite_native")


async def test_native_failure_rolls_back_and_never_replays(client, extension):
    def broken(fields, encoders, objects):
        yield next(_python_rows(fields, encoders, objects))
        raise RuntimeError("binding failed")

    api = extension.return_value
    api.insert_rows.side_effect = broken
    async with opened(client, accelerator="auto") as db:
        await resolve(db.register(Item))
        with pytest.raises(RuntimeError, match="binding failed"):
            await resolve(db.insert_many([Item(id=1, name="a"), Item(id=2, name="b")]))
        api.insert_rows.assert_called_once()
        assert await resolve(db.get_many(Item, [1, 2])) == [None, None]
        for operation in (api.restore_order, api.prepare_keys):
            operation.reset_mock()
            operation.side_effect = RuntimeError("read failed")
            with pytest.raises(RuntimeError, match="read failed"):
                await resolve(db.get_many(Item, [1]))
            operation.assert_called_once()
        assert db.accelerator == "rust"
    extension.assert_called_once()
