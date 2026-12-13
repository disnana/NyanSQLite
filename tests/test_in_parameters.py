from unittest.mock import patch

import pytest
from pydantic import BaseModel

from nyansqlite import NyanSQLite
from nyansqlite._where_order import _small_parameters, in_parameters
from nyansqlite.core import _build_where as sync_where
from nyansqlite.core_aio import _build_where as async_where


@pytest.mark.parametrize("width", [0, 1, 2, 900, 1024, 1025, 32766])
def test_sql_and_bindings_match_previous_shape(width):
    assert in_parameters(width) == ", ".join("?" * width)
    assert in_parameters(width, compact=True) == ",".join("?" * width)
    values = list(range(width))
    expected = '"id" IN (' + ", ".join("?" * width) + ")" if width else "0"
    for build_where in (sync_where, async_where):
        assert build_where((), {"id__in": values}) == ("WHERE " + expected, values)


def test_cache_retains_only_short_reusable_shapes():
    _small_parameters.cache_clear()
    for count in range(1, 80):
        in_parameters(count)
    before = _small_parameters.cache_info()
    assert before.currsize == before.maxsize == 64
    in_parameters(32766)
    assert _small_parameters.cache_info() == before


def test_get_many_reuses_full_statement_and_binds_tail_separately():
    class Item(BaseModel):
        id: int

    with NyanSQLite() as db:
        db.register(Item)
        with (
            patch.object(db._conn, "variable_limit", return_value=3),
            patch.object(db._conn, "execute_rows", wraps=db._conn.execute_rows) as execute,
        ):
            assert db.get_many(Item, list(range(8)), chunk_size=10**15) == [None] * 8
        first, second, last = [call.args for call in execute.call_args_list]
        assert first[0] is second[0]
        assert first[0].endswith(" IN (?,?,?)") and last[0].endswith(" IN (?,?)")
        assert [first[1], second[1], last[1]] == [(0, 1, 2), (3, 4, 5), (6, 7)]
