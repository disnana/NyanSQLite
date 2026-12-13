from __future__ import annotations

import asyncio
import contextvars
import os
import re
from collections.abc import AsyncGenerator, AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from numbers import Integral
from typing import Any, Optional, TypeVar, Union, overload

from pydantic import BaseModel

from . import _reads
from ._accelerator import Accelerator, AcceleratorInfo, Active, select_accelerator
from ._admission import Admission, drain
from ._connection import NyanConnection
from ._insert import (
    can_bind_fields_directly,
    direct_insert_rows,
    insert_dumped_rows,
    insert_statement,
    model_insert_row,
)
from ._migrate import MigrationPlan, register_model, run_migration
from ._model_sql import model_sql
from ._projection import decode_projection, decode_small_row, is_identity_projection, projection_sql
from ._row_validation import direct_row_validator
from ._schema import (
    get_primary_key,
    model_hints,
    model_to_fts5,
    model_to_table_name,
)
from ._storage import StorageStats, storage_stats
from ._stream import page_reader, projected_reader, stream_filters, stream_rows_aio
from ._types import compile_deserializer, compile_serializer, is_searchable, serialize_value, small_projection_decoder
from ._update_validation import needs_row_validation, prepare_update, validated_values
from ._where_order import in_parameters, keyword_order
from .exceptions import (
    FieldNotFoundError,
    ModelNotRegisteredError,
    QueryValidationError,
    SearchNotEnabledError,
    TableNameCollisionError,
)

M = TypeVar("M", bound=BaseModel)
R = TypeVar("R", bound=BaseModel)


# ── WHERE clause builder ──────────────────────────────────────────────── #

_OP_PATTERN = re.compile(r"^\s*(\w+)\s*(>=|<=|!=|>|<|=)\s*(.*)$")

def _build_where(args: tuple[str, ...], kwargs: dict[str, Any], model_meta: Optional[_Meta] = None) -> tuple[str, list[Any]]:
    """Build a parameterised WHERE clause from string filters and keyword arguments.

    String filters (args):
        "views > 10", "status = 'active'"

    Keyword filters (kwargs):
        ==  ``field=value``           → ``field = ?``
        ==  ``field__ne=value``       → ``field != ?``
        ==  ``field__gt=value``       → ``field > ?``
        ==  ``field__gte=value``      → ``field >= ?``
        ==  ``field__lt=value``       → ``field < ?``
        ==  ``field__lte=value``      → ``field <= ?``
        ==  ``field__like=value``     → ``field LIKE ?``
        ==  ``field__in=[…]``         → ``field IN (?,?,?)``
        ==  ``field__is_null=True``   → ``field IS NULL``
        ==  ``field__is_null=False``  → ``field IS NOT NULL``

    Raises:
        QueryValidationError: If type conversion of filter values fails
    """
    if not args and not kwargs:
        return "", []

    clauses: list[str] = []
    values:  list[Any] = []

    # Process positional string filters: "age > 10"
    for filt in args:
        match = _OP_PATTERN.match(filt)
        if match:
            field, op, val_str = match.groups()
            if model_meta and field not in model_meta.hints:
                raise FieldNotFoundError(
                    f"Fields not found on model: ['{field}']. "
                    f"Available: {list(model_meta.hints)}"
                )
            q = f'"{model_meta.table}"."{field}"' if model_meta else f'"{field}"'
            clauses.append(f"{q} {op} ?")
            # Try to convert val_str to a Python literal (int, float, etc.)
            # If it's a quoted string, strip quotes.
            val_str = val_str.strip()
            if (val_str.startswith("'") and val_str.endswith("'")) or \
               (val_str.startswith('"') and val_str.endswith('"')):
                values.append(val_str[1:-1])
            elif val_str.isdigit() or (val_str.startswith("-") and val_str[1:].isdigit()):
                values.append(int(val_str))
            else:
                try:
                    values.append(float(val_str))
                except ValueError:
                    raise QueryValidationError(
                        f"Unsafe or unsupported string filter: {filt!r}. "
                        "Supported forms include `field = value`, `field > 10`, and `field = 'text'`."
                    )
        else:
            # If it doesn't match our simple operator pattern,
            # we might just pass it through, but it's risky for SQL injection.
            # For now, let's only support the explicit operators.
            raise QueryValidationError(
                f"Unsafe or unsupported string filter: {filt!r}. "
                "Use keyword filters or an explicit comparison operator."
            )

    # Keep validation in the caller's order, then give equivalent predicates
    # a stable SQL shape so APSW can reuse its prepared statement.
    order = keyword_order(tuple(kwargs)) if len(kwargs) > 1 else ()
    normalize_keywords = bool(order)
    keyword_clause_start = len(clauses)
    keyword_value_start = len(values)
    keyword_positions: list[tuple[int, int, int]] = []

    # Process keyword filters: age__gt=10
    for key, value in kwargs.items():
        value_start = len(values)
        field_name, separator, op = key.rpartition("__")
        if not separator:
            field_name = key
        if model_meta and field_name not in model_meta.hints:
            raise FieldNotFoundError(
                f"Fields not found on model: ['{field_name}']. "
                f"Available: {list(model_meta.hints)}"
            )

        serialized_value = value
        # IN serializes each element below; serializing the whole collection
        # first creates an unused JSON string for every query.
        if model_meta and field_name in model_meta.hints and not key.endswith(("__in", "__is_null")):
            serialized_value = serialize_value(value, model_meta.hints[field_name])

        q = f'"{model_meta.table}"."{field_name}"' if model_meta else f'"{field_name}"'
        if separator:
            if op == "ne":
                clauses.append(f"{q} != ?")
                values.append(serialized_value)
            elif op == "gt":
                clauses.append(f"{q} > ?")
                # Validate that value is a scalar that supports ordering.
                try:
                    _ref = serialized_value
                    _ = serialized_value > _ref
                except TypeError as e:
                    raise QueryValidationError(
                        f"Type mismatch in filter {key}={value!r}. "
                        f"Cannot apply '>' operator to {type(value).__name__}. "
                        f"Error: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "gte":
                clauses.append(f"{q} >= ?")
                try:
                    _ref = serialized_value
                    _ = serialized_value >= _ref
                except TypeError as e:
                    raise QueryValidationError(
                        f"Type mismatch in filter {key}={value!r}. "
                        f"Cannot apply '>=' operator to {type(value).__name__}. "
                        f"Error: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "lt":
                clauses.append(f"{q} < ?")
                try:
                    _ref = serialized_value
                    _ = serialized_value < _ref
                except TypeError as e:
                    raise QueryValidationError(
                        f"Type mismatch in filter {key}={value!r}. "
                        f"Cannot apply '<' operator to {type(value).__name__}. "
                        f"Error: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "lte":
                clauses.append(f"{q} <= ?")
                try:
                    _ref = serialized_value
                    _ = serialized_value <= _ref
                except TypeError as e:
                    raise QueryValidationError(
                        f"Type mismatch in filter {key}={value!r}. "
                        f"Cannot apply '<=' operator to {type(value).__name__}. "
                        f"Error: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "like":
                clauses.append(f"{q} LIKE ?")
                values.append(serialized_value)
            elif op == "in":
                try:
                    if not isinstance(value, (list, tuple, set)):
                        raise TypeError("'in' filter value must be iterable.")
                    if not value:
                        clauses.append("0")
                        if normalize_keywords:
                            keyword_positions.append((len(clauses) - 1, value_start, len(values)))
                        continue
                    ph = in_parameters(len(value))
                except TypeError as e:
                    raise QueryValidationError(
                        f"Filter {key} expects iterable, got {type(value).__name__}. "
                        f"Error: {e}"
                    ) from e
                clauses.append(f"{q} IN ({ph})")
                if model_meta and field_name in model_meta.hints:
                    values.extend(serialize_value(v, model_meta.hints[field_name]) for v in value)
                else:
                    values.extend(value)
            elif op == "is_null":
                clauses.append(f"{q} IS {'NULL' if value else 'NOT NULL'}")
            else:
                raise ValueError(f"Unknown filter operator: __{op}")
        elif value is None:
            clauses.append(f"{q} IS NULL")
        else:
            clauses.append(f"{q} = ?")
            values.append(serialized_value)

        if normalize_keywords:
            keyword_positions.append((len(clauses) - 1, value_start, len(values)))

    if normalize_keywords:
        ordered = [keyword_positions[index] for index in order]
        clauses[keyword_clause_start:] = [clauses[index] for index, _, _ in ordered]
        values[keyword_value_start:] = [
            value for _, start, end in ordered for value in values[start:end]
        ]

    return "WHERE " + " AND ".join(clauses), values


def _order_sql(table: str, order_by: Optional[str], desc: bool) -> str:
    if not order_by:
        return ""
    return f' ORDER BY "{table}"."{order_by}" {"DESC" if desc else "ASC"}'


def _limit_sql(limit: Optional[int], offset: Optional[int]) -> tuple[str, list[int]]:
    sql = ""
    values: list[int] = []
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, Integral):
            raise QueryValidationError(f"limit must be a non-negative integer: {limit!r}")
        limit_value = int(limit)
        if limit_value < 0:
            raise QueryValidationError(f"limit must be a non-negative integer: {limit!r}")
        sql += " LIMIT ?"
        values.append(limit_value)
    if offset is not None:
        if isinstance(offset, bool) or not isinstance(offset, Integral):
            raise QueryValidationError(f"offset must be a non-negative integer: {offset!r}")
        offset_value = int(offset)
        if offset_value < 0:
            raise QueryValidationError(f"offset must be a non-negative integer: {offset!r}")
        if limit is None:
            sql += " LIMIT -1"
        sql += " OFFSET ?"
        values.append(offset_value)
    return sql, values


# ── internal model metadata ───────────────────────────────────────────── #

class _Meta:
    __slots__ = ("sql", "table", "pk", "hints", "decoders", "small_decoders", "encoders", "insert_fields", "insert_sql", "select_columns", "needs_row_validation", "row_validator", "fts_table", "fts_fields")

    def __init__(
        self,
        connection: NyanConnection,
        table:      str,
        pk:         Optional[str],
        hints:      dict[str, Any],
        model:      type[BaseModel],
        strict_deserialization: bool,
        fts_table:  Optional[str],
        fts_fields: list[str],
    ):
        self.sql = model_sql(connection, table, hints)
        self.table      = table
        self.pk         = pk
        self.hints      = hints
        self.decoders   = {name: compile_deserializer(annotation, strict_deserialization)
                           for name, annotation in hints.items()}
        self.small_decoders = {name: small_projection_decoder(annotation) for name, annotation in hints.items()}
        self.encoders = {name: compile_serializer(annotation) for name, annotation in hints.items()}
        self.insert_fields = tuple(hints)
        self.insert_sql = insert_statement(table, self.insert_fields)
        self.select_columns = projection_sql(table, hints)
        self.needs_row_validation = needs_row_validation(model)
        self.row_validator = direct_row_validator(model)
        self.fts_table  = fts_table
        self.fts_fields = fts_fields

    def check_fields(self, fields: list[str], model_name: str) -> None:
        bad = [f for f in fields if f not in self.hints]
        if bad:
            raise FieldNotFoundError(
                f"Fields not found on {model_name}: {bad}. "
                f"Available: {list(self.hints)}"
            )


# ── main async class ──────────────────────────────────────────────────── #

class NyanSQLiteAIO:
    """非同期版PydanticネイティブなSQLiteラッパー。

    Async Pydantic-native SQLite wrapper.
    Supports automatic schema creation, B-tree indexes, FTS5 full-text search,
    partial reads/writes, and advanced query operators.
    """

    def __init__(
        self,
        path: str = ":memory:",
        wal: bool = True,
        strict_deserialization: bool = False,
        statement_cache_size: Optional[int] = None,
        busy_timeout_ms: Optional[int] = None,
        *,
        max_pending_operations: Optional[int] = None,
        admission_timeout: Optional[float] = None,
        accelerator: Accelerator = "python",
    ):
        """NyanSQLiteAIOを初期化します。
        Initialize NyanSQLiteAIO.

        Args:
            path (str): データベースファイルのパス。デフォルトはメモリ内データベース (":memory:")。
                        Database file path. Defaults to in-memory (":memory:").
            wal (bool): WAL (Write-Ahead Logging) モードを有効にするかどうか。デフォルトは True。
                        Whether to enable WAL (Write-Ahead Logging) mode. Defaults to True.
            strict_deserialization (bool): デシリアライズ時に厳密なチェックを行うかどうか。
                                          Whether to perform strict checks during deserialization.
            statement_cache_size (Optional[int]): SQL文のキャッシュ件数。Noneならバックエンドの既定値。
                                                  Prepared statement cache size; None uses the backend default.
            busy_timeout_ms (Optional[int]): SQLiteのロック待ち時間（0～2,147,483,647ミリ秒）。
                                             Noneならドライバーの既定値を保ち、0なら待機しません。
                                             SQLite lock wait in milliseconds. None keeps the driver default.
                                             Zero disables waiting. This does not set a query deadline.
            accelerator: "python" (既定)、"rust" (拡張必須)、"auto" (拡張未導入時のみ Python)。
                Choose CPU helpers independently of the SQLite driver. Defaults to Python.
            max_pending_operations: 同時に受け付ける処理数。None は無制限。
                Limit admitted database operations, including those waiting for a lock.
            admission_timeout: 受付待ちの上限秒数。上限設定時のみ。0 は満杯なら即時拒否。
                Seconds to wait for a slot. None waits indefinitely. Zero rejects immediately when full.
        """
        self._admission = Admission(max_pending_operations, admission_timeout)
        self._close_task: Optional[asyncio.Task[None]] = None
        self._accelerator_info, self._native = select_accelerator(accelerator)
        self._conn = NyanConnection(
            path, wal=wal, statement_cache_size=statement_cache_size, busy_timeout_ms=busy_timeout_ms
        )
        self._registry: dict[type[BaseModel], _Meta] = {}
        self._conn_lock = asyncio.Lock()   # SQLite接続への実アクセスを短く保護
        self._write_lock = asyncio.Lock()  # 書き込みとトランザクション境界を保護
        self._lock_owner = None            # ロックを保持しているタスク
        self._transaction_registry: Optional[dict[type[BaseModel], _Meta]] = None
        self._strict_deserialization = strict_deserialization

    def get_admission_stats(self) -> dict[str, Optional[Union[int, float]]]:  # noqa: UP007 - typing.get_type_hints on Python 3.9
        """受付待ちと受付済みの件数、累計の受付・期限切れ・キャンセル件数を返します。

        Return a payload-free snapshot. waiting counts callers awaiting admission,
        active includes lock waits and workers. admitted, timed_out, cancelled_waiting
        and cancelled_active are cumulative. atomic and stream contexts use one
        slot until exit. Row decoding after a standalone read is outside the slot.
        """
        return self._admission.stats()

    @asynccontextmanager
    async def _write_context(self):
        """リエントラントな書き込みロック。

        書き込み系操作と明示的トランザクションの境界を保護します。
        """
        current_task = asyncio.current_task()
        if self._lock_owner == current_task:
            yield
            return

        # Acquire before the writer lock to avoid a lock/slot inversion with a reader.
        async with self._admission.slot(), self._write_lock:
            self._lock_owner = current_task
            try:
                yield
            finally:
                self._lock_owner = None

    async def _run_db_call(self, fn: Any) -> Any:
        """Run a SQLite call under the connection lock.

        SQLite access itself stays serialized for safety. Callers can run
        model deserialization in a worker after releasing this lock.
        """
        current_task = asyncio.current_task()
        if self._lock_owner == current_task:
            return await self._serialized_call(fn, current_task)
        async with self._admission.slot():
            return await self._serialized_call(fn, current_task)

    async def _serialized_call(self, fn: Any, current_task: Optional[asyncio.Task[Any]]) -> Any:
        while self._write_lock.locked() and self._lock_owner != current_task:
            async with self._write_lock:
                pass

        while True:
            await self._conn_lock.acquire()
            # Recheck after taking the connection lock. A transaction may
            # have started between the first check and this acquisition.
            if not self._write_lock.locked() or self._lock_owner == current_task:
                break
            self._conn_lock.release()
            async with self._write_lock:
                pass

        try:
            context = contextvars.copy_context()
            worker = asyncio.get_running_loop().run_in_executor(None, context.run, fn)
            # A cancelled coroutine must not free the lock or its slot before the worker stops.
            return await drain(worker)
        finally:
            self._conn_lock.release()

    # ── registration ─────────────────────────────────────────────────── #

    async def register(
        self,
        model: type[BaseModel],
        *,
        on_mismatch: str = "error",
        allow_destructive: bool = False,
        backup: bool | str | os.PathLike[str] | None = None,
        fill: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Pydanticモデルを登録し、対応するテーブル、インデックス、FTS5仮想テーブルを作成します。
        Register a Pydantic model and create the corresponding table, indexes, and FTS5 virtual table.

        Args:
            model (type[BaseModel]): 登録するPydanticモデルクラス。
                                    The Pydantic model class to register.
            on_mismatch (str): ``"error"`` (default) raises ``SchemaMismatchError`` when the table differs;
                               ``"migrate"`` runs ``migrate()`` first.
            allow_destructive, backup, fill: passed to ``migrate()`` when ``on_mismatch="migrate"``.

        Raises:
            TableNameCollisionError: 同じテーブル名を持つ別のモデルが既に登録されている場合に発生します。
                                     Raised if another model with the same table name is already registered.
        """
        if on_mismatch not in ("error", "migrate"):
            raise ValueError("on_mismatch must be 'error' or 'migrate'")
        table  = model_to_table_name(model)
        pk     = get_primary_key(model)
        hints  = model_hints(model)

        async with self._write_context():
            registry = self._current_registry()
            # Check for table name collisions with different models
            for existing_model, meta in registry.items():
                if meta.table == table and existing_model is not model:
                    raise TableNameCollisionError(
                        f"Table name collision detected: "
                        f"{existing_model.__name__} → '{table}' but also "
                        f"{model.__name__} → '{table}'. "
                        f"Use distinct names that map to different snake_case table names."
                    )

            fts = model_to_fts5(model)
            metadata = _Meta(
                connection=self._conn, table=table, pk=pk, hints=hints, model=model,
                strict_deserialization=self._strict_deserialization,
                fts_table=f"{table}_fts" if fts[0] else None,
                fts_fields=[name for name, hint in hints.items() if is_searchable(hint)],
            )
            committed = False

            def register_all() -> None:
                nonlocal committed
                register_model(
                    self._conn, model, fts, migrate=on_mismatch == "migrate",
                    allow_destructive=allow_destructive, backup=backup, fill=fill,
                )
                committed = True

            try:
                await self._run_db_call(register_all)
            finally:
                # _run_db_call drains a submitted worker before propagating
                # cancellation. A surrounding atomic() owns its own registry.
                if committed:
                    registry[model] = metadata

    async def get_storage_stats(self) -> StorageStats:
        """Inspect main database pages and file sizes without a checkpoint.

        main の利用ページ・再利用可能なページとファイル長を確認します。
        Memory databases have no file metrics. File sizes and free bytes are
        observations only. Use plan_migration() to check for rebuilds.
        """
        return await self._run_db_call(lambda: storage_stats(self._conn))

    async def plan_migration(
        self, model: type[BaseModel], *, fill: Optional[Mapping[str, Any]] = None
    ) -> MigrationPlan:
        """Return the migration steps for ``model`` without changing the database."""
        return await self.migrate(model, dry_run=True, fill=fill)

    async def migrate(
        self,
        model: type[BaseModel],
        *,
        allow_destructive: bool = False,
        dry_run: bool = False,
        backup: bool | str | os.PathLike[str] | None = None,
        fill: Optional[Mapping[str, Any]] = None,
    ) -> MigrationPlan:
        """Bring an existing table in line with ``model``; call ``register()`` afterwards.

        Additive changes and column renames run directly. Dropping columns, changing types, or
        adding NOT NULL need ``allow_destructive=True``. Everything runs in one transaction and
        rolls back on failure.

        What types cannot tell is stated by the caller: ``__nyan_renames__ = {"new": "old"}`` on
        the model, and ``fill={"column": value_or_function(row)}`` for new or converted columns.
        ``backup=True`` (or a path) copies the database file with ``VACUUM INTO`` first.
        """
        async with self._write_context():
            return await self._run_db_call(
                lambda: run_migration(
                    self._conn, model, allow_destructive=allow_destructive,
                    dry_run=dry_run, backup=backup, fill=fill,
                )
            )

    def _current_registry(self) -> dict[type[BaseModel], _Meta]:
        if self._transaction_registry is not None and self._lock_owner is asyncio.current_task():
            return self._transaction_registry
        return self._registry

    def _meta(self, model: type[BaseModel]) -> _Meta:
        meta = self._current_registry().get(model)
        if meta is None:
            raise ModelNotRegisteredError(
                f"{model.__name__} is not registered. "
                f"Call db.register({model.__name__}) first."
            )
        return meta

    # ── helpers ───────────────────────────────────────────────────────── #

    def _from_row(self, model: type[M], meta: _Meta, row: dict[str, Any]) -> M:
        """SQLite row dict → Pydantic model.

        Args:
            model: Pydantic model class
            meta: Model metadata
            row: Row dict from database

        Returns:
            Instantiated Pydantic model

        Raises:
            ValueError: If strict_deserialization=True and data is malformed
        """
        data = {}
        for k, v in row.items():
            decoder = meta.decoders.get(k)
            if decoder is not None:
                data[k] = decoder(v)
        return model(**data)

    def _from_rows(self, model: type[M], meta: _Meta, cols: list[str], rows: list[tuple]) -> list[M]:
        decoders = [(name, meta.decoders.get(name)) for name in cols]
        if meta.row_validator is not None and meta.row_validator is model.__pydantic_validator__:
            validate = meta.row_validator.validate_python
            return [validate({name: decode(value) for (name, decode), value in zip(decoders, row)
                              if decode is not None}) for row in rows]
        return [model(**{name: decode(value) for (name, decode), value in zip(decoders, row)
                         if decode is not None}) for row in rows]

    # ── INSERT ───────────────────────────────────────────────────────── #

    async def insert(self, obj: M) -> M:
        """Pydanticモデルのインスタンスをデータベースに挿入します。
        Validate via Pydantic then INSERT. Returns the object unchanged.

        Args:
            obj (M): 挿入するモデルのインスタンス。
                    The model instance to insert.

        Returns:
            M: 挿入されたオブジェクト（変更なし）。
               The inserted object (unchanged).

        Raises:
            ModelNotRegisteredError: モデルが登録されていない場合に発生します。
                                     Raised if the model is not registered.
        """
        meta = self._meta(type(obj))
        row = model_insert_row(obj, meta.encoders)
        fields = tuple(row)
        sql = meta.insert_sql if fields == meta.insert_fields else insert_statement(meta.table, fields)
        async with self._write_context():
            await self._run_db_call(lambda: meta.sql.execute_write(sql, tuple(row.values())))
        return obj

    async def insert_many(self, objs: list[M]) -> int:
        """複数のモデルインスタンスを1つのトランザクションで一括挿入します。
        Bulk-insert multiple model instances in a single transaction.

        Args:
            objs (list[M]): 挿入するモデルインスタンスのリスト。
                           List of model instances to insert.

        Returns:
            int: 挿入された行数。
                 Total number of rows inserted.

        Raises:
            ModelNotRegisteredError: モデルが登録されていない場合に発生します。
                                     Raised if the model is not registered.
        """
        if not objs:
            return 0
        model_type = type(objs[0])
        if any(type(o) is not model_type for o in objs):
            raise TypeError("insert_many() only accepts instances of the same model type.")
        meta = self._meta(model_type)

        def bulk_insert():
            with meta.sql.transaction():
                if can_bind_fields_directly(model_type, meta.hints):
                    rows = direct_insert_rows(meta.insert_fields, meta.encoders, objs, self._native)
                    self._conn.executemany(meta.insert_sql, rows)
                else:
                    insert_dumped_rows(self._conn, meta.table, meta.encoders, objs)

        async with self._write_context():
            await self._run_db_call(bulk_insert)
        return len(objs)

    # ── UPDATE ───────────────────────────────────────────────────────── #

    async def update(self, model: type[BaseModel], where: dict[str, Any], **fields: Any) -> int:
        """指定されたフィールドのみを更新する部分更新を行います。
        Partial update — only the specified *fields* are written.

        Args:
            model (type[BaseModel]): 更新対象のモデルクラス。
                                    The model class to update.
            where (dict[str, Any]): 更新対象の行を特定する一致条件。
                                   Exact-match conditions that identify the row(s).
            **fields (Any): 更新する `フィールド名=新しい値` のペア。
                           `field=new_value` pairs to update.

        Returns:
            int: 更新された行数。
                 Number of rows updated.

        Raises:
            ModelNotRegisteredError: モデルが登録されていない場合に発生します。
                                     Raised if the model is not registered.
            FieldNotFoundError: 指定されたフィールドがモデルに存在しない場合に発生します。
                                Raised if any specified field is not found in the model.
        """
        if not fields:
            return 0
        meta = self._meta(model)
        meta.check_fields(list(fields), model.__name__)
        fields, needs_rows = prepare_update(model, fields, meta.needs_row_validation)

        set_parts = [f'"{name}" = ?' for name in fields]
        set_vals = () if needs_rows else tuple(serialize_value(value, meta.hints[name]) for name, value in fields.items())

        where_clause, where_vals = _build_where((), where, model_meta=meta)
        sql = f'UPDATE "{meta.table}" SET {", ".join(set_parts)} {where_clause}'  # nosec B608

        async with self._write_context():
            def _update_validated() -> int:
                with meta.sql.transaction():
                    values = set_vals
                    if needs_rows:
                        rows = self._conn.execute(f'SELECT {meta.select_columns} FROM "{meta.table}" {where_clause}', tuple(where_vals))
                        normalized = validated_values(model, fields, rows, meta.hints, meta.decoders)
                        if normalized is None:
                            return 0
                        values = normalized
                    return self._execute_and_return_changes(sql, values + tuple(where_vals))

            return await self._run_db_call(_update_validated)

    # ── DELETE ───────────────────────────────────────────────────────── #

    async def delete(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int:
        """フィルタ条件に一致するすべての行を削除します。
        Delete all rows matching *filters* and *kwargs*.

        Args:
            model (type[BaseModel]): 削除対象のモデルクラス。
                                    The model class to delete from.
            *filters (str): 文字列形式のフィルタ条件。
                           String filters (e.g., "age > 50").
            **kwargs (Any): キーワード形式のフィルタ条件。
                           Keyword filters (e.g., id=42).

        Returns:
            int: 削除された行数。
                 Number of rows deleted.
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        sql = f'DELETE FROM "{meta.table}" {where_clause}'  # nosec B608

        def delete_rows() -> int:
            meta.sql.execute(sql, tuple(values))
            return self._conn.changes()

        async with self._write_context():
            return await self._run_db_call(delete_rows)

    # ── GET / QUERY ───────────────────────────────────────────────────── #

    async def get(self, model: type[M], *filters: str, **kwargs: Any) -> Optional[M]:
        """条件に一致する最初の行をPydanticモデルとして取得します。一致しない場合は `None` を返します。
        Fetch the first matching row as a Pydantic model, or ``None``.

        Args:
            model (type[M]): 取得対象のモデルクラス。
                            The Pydantic model class.
            *filters (str): 文字列形式のフィルタ条件。
                           String filters.
            **kwargs (Any): キーワード形式のフィルタ条件。
                           Keyword filters.

        Returns:
            Optional[M]: 取得されたモデルインスタンス、または None。
                         The retrieved model instance, or None.
        """
        results = await self.query(model, *filters, limit=1, **kwargs)
        return results[0] if results else None

    @asynccontextmanager
    async def stream_query(
        self,
        model: type[M],
        *filters: str | Mapping[str, Any],
        page_size: int = 128,
        desc: bool = False,
        limit: Optional[int] = None,
        **kwargs: Any,
    ) -> AsyncGenerator[AsyncIterator[M], None]:
        """整数主キー順で、検証済みモデルをページ単位で読み取ります。

        ``async with db.stream_query(User, active=True) as rows:`` 内の同一タスクで
        ``async for`` を使ってください。``query`` と同じフィルタを使えます。page_size は 1〜1024 です。
        ``desc=True`` なら降順です。``limit`` は全ページを通じた最大件数です。
        制御引数と同名の列は位置引数の辞書で絞れます。例 ``stream_query(User, {"page_size": 1})``
        反復開始からブロック終了まで読み取りトランザクションを維持します。
        その間は同じ接続から書き込まないでください。
        """
        async with self.atomic():
            meta = self._meta(model)
            read = page_reader(
                self._conn, meta, _build_where(*stream_filters(filters, kwargs), model_meta=meta), page_size,
                lambda cols, rows: self._from_rows(model, meta, cols, rows),
                desc=desc, limit=limit,
            )
            async with stream_rows_aio(lambda: self._run_db_call(read)) as rows:
                yield rows

    @asynccontextmanager
    async def stream_many(
        self,
        model: type[M],
        keys: Iterable[Any],
        *,
        page_size: int = 256,
        chunk_size: int = 900,
        require_all: bool = False,
    ) -> AsyncGenerator[AsyncIterator[Optional[M]], None]:
        """主キーを入力順に1つのスナップショットから読み取ります。

        同期イテラブルを開いたタスクで page_size 件ずつ消費します（1〜1024）。
        欠損は None。同一ページの重複は同じモデルを返します。require_all=True なら
        欠損ページの先頭を返す前に KeyError になります。先に渡した行は取り消せません。

        Stream a synchronous iterable of primary keys in input order on one snapshot.
        Use async with and consume in the opening task. Keep the input nonblocking.
        Each page uses get_many with chunk_size as the SQL key limit. Duplicates
        share a model within a page. Missing keys yield None or raise KeyError
        before that page is emitted if require_all is true. Earlier pages remain delivered.
        """
        async with self.atomic():
            take = _reads.key_pages(self._meta(model), keys, page_size, chunk_size, require_all)

            async def read() -> list[Optional[M]]:
                batch = take()
                if not batch:
                    return []
                page = await self.get_many(model, batch, chunk_size=chunk_size, require_all=require_all)
                page.reverse()  # stream_rows pops from the end to release consumed models.
                return page

            async with stream_rows_aio(read) as rows:
                yield rows

    @asynccontextmanager
    async def stream_select(
        self,
        model: type[BaseModel],
        fields: list[str],
        *filters: str | Mapping[str, Any],
        page_size: int = 128,
        desc: bool = False,
        limit: Optional[int] = None,
        **kwargs: Any,
    ) -> AsyncGenerator[AsyncIterator[dict[str, Any]], None]:
        """必要な列だけを整数主キー順に取得し、辞書を順に返します。

        ``async with db.stream_select(User, ["name"], active=True) as rows:`` の内側で
        ``async for`` を使ってください。列は select と同じ規則で変換し、モデル全体の検証は行いません。
        fields には重複のない 1 列以上を指定します。主キーは指定した場合だけ辞書に含めます。
        位置引数の辞書で制御引数と同名の列を指定できます。
        ページ幅、降順、総件数の上限、読み取り時点は stream_query と同じです。
        """
        async with self.atomic():
            meta = self._meta(model)
            read = projected_reader(
                self._conn, meta, model.__name__, fields, _build_where(*stream_filters(filters, kwargs), model_meta=meta),
                page_size=page_size, desc=desc, limit=limit,
            )
            async with stream_rows_aio(lambda: self._run_db_call(read)) as rows:
                yield rows

    async def query(
        self,
        model:    type[M],
        *filters: str,
        limit:    Optional[int] = None,
        offset:   Optional[int] = None,
        order_by: Optional[str] = None,
        desc:     bool = False,
        **kwargs: Any,
    ) -> list[M]:
        """フィルタリング、ソート、ページネーションを使用して行を検索します。
        Query rows with optional filtering, ordering, and pagination.

        Args:
            model (type[M]): 検索対象のモデルクラス。
                            The Pydantic model class.
            *filters (str): 文字列形式のフィルタ条件。
                           String filters.
            limit (Optional[int]): 取得する最大行数。
                                  Maximum number of rows to return.
            offset (Optional[int]): 取得を開始するオフセット行数。
                                   Number of rows to skip.
            order_by (Optional[str]): ソートに使用するフィールド名。
                                     Field name to order by.
            desc (bool): 降順でソートするかどうか。デフォルトは False（昇順）。
                        Whether to order in descending order. Defaults to False (ascending).
            **kwargs (Any): キーワード形式のフィルタ条件。
                           Keyword filters.

        Returns:
            list[M]: 取得されたモデルインスタンスのリスト。
                     List of matching model instances.
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)

        if order_by:
            meta.check_fields([order_by], model.__name__)

        page_sql, page_values = _limit_sql(limit, offset)
        sql = (
            f'SELECT {meta.select_columns} FROM "{meta.table}" {where_clause}'  # nosec B608
            + _order_sql(meta.table, order_by, desc)
            + page_sql
        )

        cols, rows = await self._run_db_call(lambda: meta.sql.execute_rows(sql, tuple(values + page_values)))
        if not rows:
            return []
        return await asyncio.to_thread(self._from_rows, model, meta, cols, rows)

    async def select_as(
        self,
        model: type[BaseModel],
        result_model: type[R],
        *,
        fields: Optional[list[str]] = None,
        where: Optional[Mapping[str, Any]] = None,
        order_by: Optional[str] = None,
        desc: bool = False,
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> list[R]:
        """必要な列だけを復号し、未登録の返却モデルでも一括検証します。

        Validate projected rows as result_model. Infer columns from field names
        or string validation aliases, or supply explicit source fields.
        """
        meta = self._meta(model)
        read, decode = _reads.select_as(
            self._conn, meta, result_model, fields, _build_where((), _reads.filters(where), meta),
            order_by, desc, _limit_sql(limit, offset),
        )
        columns, rows = await self._run_db_call(read)
        return await asyncio.to_thread(decode, columns, rows)

    async def aggregate(
        self,
        model: type[BaseModel],
        field: str,
        *,
        functions: Union[tuple[str, ...], list[str]] = ("count", "sum", "min", "max"),  # noqa: UP007 - typing.get_type_hints on Python 3.9
        where: Optional[Mapping[str, Any]] = None,
    ) -> dict[str, Optional[Union[int, float]]]:  # noqa: UP007
        """数値列の NULL を除き、指定された集計を一度に計算します。

        Aggregate an int or float column in one query. With no non-NULL values
        count is zero and sum, min and max are None.
        """
        meta = self._meta(model)
        read = _reads.aggregate(
            self._conn, meta, field, functions, _build_where((), _reads.filters(where), meta),
        )
        return await self._run_db_call(read)

    async def get_many(
        self,
        model: type[M],
        keys: Union[list[Any], tuple[Any, ...]],  # noqa: UP007
        *,
        require_all: bool = False,
        chunk_size: int = 900,
    ) -> list[Optional[M]]:
        """主キーを入力順に一括取得し、重複キーは同じモデルを返します。

        Read int, str or bytes keys in one snapshot. Missing keys yield None
        or raise KeyError for the first missing key when require_all is true.
        """
        meta = self._meta(model)
        read, decode = _reads.get_many(
            self._conn, meta, keys, require_all, chunk_size,
            lambda columns, rows: self._from_rows(model, meta, columns, rows),
            native=self._native,
        )
        columns, rows = await self._run_db_call(read)
        return await asyncio.to_thread(decode, columns, rows)

    @overload
    async def page_after(
        self, model: type[M], *, order_by: Union[tuple[str, ...], list[str]], after: Optional[tuple[Any, ...]] = None,  # noqa: UP007
        desc: bool = False, limit: int = 50, where: Optional[Mapping[str, Any]] = None, fields: None = None,
    ) -> tuple[list[M], Optional[tuple[Any, ...]]]:
        """Without fields the page contains validated model instances."""

    @overload
    async def page_after(
        self, model: type[BaseModel], *, order_by: Union[tuple[str, ...], list[str]], after: Optional[tuple[Any, ...]] = None,  # noqa: UP007
        desc: bool = False, limit: int = 50, where: Optional[Mapping[str, Any]] = None, fields: list[str],
    ) -> tuple[list[dict[str, Any]], Optional[tuple[Any, ...]]]:
        """With fields the page contains projected dictionaries."""

    async def page_after(
        self,
        model: type[M],
        *,
        order_by: Union[tuple[str, ...], list[str]],  # noqa: UP007
        after: Optional[tuple[Any, ...]] = None,
        desc: bool = False,
        limit: int = 50,
        where: Optional[Mapping[str, Any]] = None,
        fields: Optional[list[str]] = None,
    ) -> tuple[Union[list[M], list[dict[str, Any]]], Optional[tuple[Any, ...]]]:  # noqa: UP007
        """複合順で最大 limit 件と次の境界を返します。末尾は整数主キーです。

        Order by non-null int or str columns ending in the integer primary key.
        Pass the returned tuple as after for the same query. None ends the scan.
        Supply fields for projected dictionaries. Each call reads its own page.
        """
        meta = self._meta(model)
        read, decode = _reads.page_after(
            self._conn, meta, order_by, after, desc, limit,
            _build_where((), _reads.filters(where), meta), fields,
            lambda columns, rows: self._from_rows(model, meta, columns, rows),
        )
        columns, rows = await self._run_db_call(read)
        return await asyncio.to_thread(decode, columns, rows)

    # ── SELECT (partial read) ─────────────────────────────────────────── #

    async def select(
        self,
        model:    type[BaseModel],
        fields:   list[str],
        *filters: str,
        limit:    Optional[int] = None,
        offset:   Optional[int] = None,
        order_by: Optional[str] = None,
        desc:     bool = False,
        **kwargs: Any,
    ) -> list[dict[str, Any]]:
        """特定のフィールドのみを辞書のリストとして取得します（部分読み込み）。
        Partial read — fetch only *fields*, returned as plain dicts.

        Args:
            model (type[BaseModel]): 取得対象のモデルクラス。
                                    The model class.
            fields (list[str]): 取得するフィールド名のリスト。
                               List of field names to fetch.
            *filters (str): 文字列形式のフィルタ条件。
                           String filters.
            limit (Optional[int]): 取得する最大行数。
                                  Maximum number of rows.
            offset (Optional[int]): オフセット。
                                   Offset.
            order_by (Optional[str]): ソートに使用するフィールド名。
                                     Field name to order by.
            desc (bool): 降順にするかどうか。
                        Descending order.
            **kwargs (Any): キーワード形式のフィルタ条件。
                           Keyword filters.

        Returns:
            list[dict[str, Any]]: 指定されたフィールドを含む辞書のリスト。
                                 List of dicts containing specified fields.
        """
        meta = self._meta(model)
        # Keep SQL and decoding in agreement if the caller mutates its list.
        fields = list(fields)
        if not fields:
            raise QueryValidationError("fields must not be empty")
        meta.check_fields(fields, model.__name__)
        if order_by:
            meta.check_fields([order_by], model.__name__)

        col_sql = projection_sql(meta.table, fields)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        page_sql, page_values = _limit_sql(limit, offset)
        sql = (
            f'SELECT {col_sql} FROM "{meta.table}" {where_clause}'  # nosec B608
            + _order_sql(meta.table, order_by, desc)
            + page_sql
        )

        columns, rows = await self._run_db_call(lambda: meta.sql.execute_rows(sql, tuple(values + page_values)))
        if not rows:
            return []
        # A bounded number of plain scalar assignments costs less than a second worker hop.
        if len(columns) * len(rows) <= 64 and is_identity_projection(fields, meta.decoders, columns):
            return [dict(zip(fields, row)) for row in rows]
        if len(rows) == 1:
            decoded = decode_small_row(fields, meta.small_decoders, columns, rows[0])
            if decoded is not None:
                return decoded
        return await asyncio.to_thread(decode_projection, fields, meta.decoders, columns, rows)

    # ── FTS5 SEARCH ───────────────────────────────────────────────────── #

    async def search(
        self,
        model:  type[M],
        query:  str,
        *,
        limit:  Optional[int] = None,
    ) -> list[M]:
        """すべての `Searchable[str]` フィールドに対して全文検索を実行します。
        Full-text search on all ``Searchable[str]`` fields.

        Args:
            model (type[M]): 検索対象のモデルクラス。
                            The Pydantic model class.
            query (str): 検索クエリ文字列。
                        FTS5 query string.
            limit (Optional[int]): 取得する最大行数。
                                  Maximum number of rows.

        Returns:
            list[M]: 検索結果に一致するモデルインスタンスのリスト（ランク順）。
                     List of matching model instances, ordered by relevance.

        Raises:
            SearchNotEnabledError: モデルに `Searchable[str]` フィールドが定義されていない場合に発生します。
                                   Raised if the model has no Searchable[str] fields.
        """
        meta = self._meta(model)
        if not meta.fts_table:
            raise SearchNotEnabledError(
                f"{model.__name__} has no Searchable[str] fields. "
                "Annotate at least one str field with Searchable[str] to enable FTS5."
            )

        table = meta.table
        fts   = meta.fts_table
        page_sql, page_values = _limit_sql(limit, None)
        sql = (
            f'SELECT {meta.select_columns} FROM "{table}" '  # nosec B608
            f'JOIN "{fts}" ON "{table}".rowid = "{fts}".rowid '
            f'WHERE "{fts}"."{fts}" MATCH ? '
            f'ORDER BY "{fts}".rank'
            + page_sql
        )

        cols, rows = await self._run_db_call(lambda: meta.sql.execute_rows(sql, (query, *page_values)))
        if not rows:
            return []
        return await asyncio.to_thread(self._from_rows, model, meta, cols, rows)

    # ── COUNT / EXISTS ────────────────────────────────────────────────── #

    async def count(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int:
        """フィルタ条件に一致する行数を返します。
        Return the number of rows matching *filters* and *kwargs*.

        Args:
            model (type[BaseModel]): カウント対象のモデルクラス。
                                    The model class.
            *filters (str): 文字列フィルタ。
                           String filters.
            **kwargs (Any): キーワードフィルタ。
                           Keyword filters.

        Returns:
            int: 条件に一致した行数。
                 Number of matching rows.
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        sql  = f'SELECT COUNT(*) AS n FROM "{meta.table}" {where_clause}'  # nosec B608

        rows = await self._run_db_call(lambda: meta.sql.execute(sql, tuple(values)))
        return rows[0]["n"] if rows else 0

    async def exists(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> bool:
        """フィルタ条件に一致する行が少なくとも1つ存在するかどうかを返します。
        Return ``True`` if at least one row matches *filters* and *kwargs*.

        Args:
            model (type[BaseModel]): 確認対象のモデルクラス。
                                    The model class.
            *filters (str): 文字列フィルタ。
                           String filters.
            **kwargs (Any): キーワードフィルタ。
                           Keyword filters.

        Returns:
            bool: 存在する場合は True、そうでない場合は False。
                  True if matching rows exist, False otherwise.
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        sql  = f'SELECT 1 FROM "{meta.table}" {where_clause} LIMIT 1'  # nosec B608

        result = await self._run_db_call(lambda: meta.sql.execute(sql, tuple(values)))
        return bool(result)

    # ── MAINTENANCE ───────────────────────────────────────────────────── #

    async def rebuild_fts(self, model: type[BaseModel]) -> None:
        """モデルの FTS5 インデックスを再構築します。大量のデータインポート後などに有用です。
        Rebuild the FTS5 index for *model* (useful after bulk imports).

        Args:
            model (type[BaseModel]): インデックスを再構築するモデルクラス。
                                    The model class to rebuild index for.
        """
        meta = self._meta(model)
        if not meta.fts_table:
            return

        async with self._write_context():
            await self._run_db_call(
                lambda: meta.sql.execute(
                    f'INSERT INTO "{meta.fts_table}"("{meta.fts_table}") VALUES(\'rebuild\')'  # nosec B608
                )
            )

    async def vacuum(self) -> None:
        """データベースを VACUUM してディスク領域を解放します。
        VACUUM the database to reclaim disk space.
        """
        async with self._write_context():
            await self._run_db_call(lambda: self._conn.execute("VACUUM"))

    # ── RAW SQL ───────────────────────────────────────────────────────── #

    async def execute_raw(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        """任意のSQLを実行し、結果を辞書のリストとして返します。
        Execute arbitrary SQL and return rows as dicts.

        Args:
            sql (str): 実行するSQL文。
                      SQL statement to execute.
            params (tuple): SQL文に渡すパラメータ。
                           Parameters for the SQL statement.

        Returns:
            list[dict[str, Any]]: 結果行のリスト（各行は辞書）。
                                 List of result rows as dicts.
        """
        return await self._run_db_call(lambda: self._conn.execute(sql, params))

    @asynccontextmanager
    async def atomic(self) -> AsyncGenerator[None, None]:
        """非同期トランザクション（ATOMICブロック）を開始します。
        入れ子のブロックは SAVEPOINT で保護されます。

        Async transaction (ATOMIC block).
        Nested blocks use savepoints.

        Example:
            >>> async with db.atomic():
            >>>     await db.insert(User(id=1, name="Taro"))
            >>>     # Raise error to rollback
        """
        async with self._write_context():
            parent_registry = self._transaction_registry
            registry = self._current_registry().copy()
            self._transaction_registry = registry
            scope = self._conn.transaction_scope()
            try:
                await self._run_db_call(scope.begin)
                yield
                await self._run_db_call(scope.commit)
            except BaseException as error:
                # Cleanup runs in one worker call and is drained even if the
                # task is cancelled again during rollback.
                if scope.active:
                    try:
                        await self._run_db_call(scope.rollback)
                    except asyncio.CancelledError:
                        pass
                    except Exception as rollback_error:
                        raise error from rollback_error
                raise
            finally:
                if scope.committed:
                    if parent_registry is None:
                        self._registry = registry
                    else:
                        parent_registry.update(registry)
                self._transaction_registry = parent_registry

    # ── context manager + info ────────────────────────────────────────── #

    async def __aenter__(self) -> NyanSQLiteAIO:
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    async def close(self) -> None:
        """データベース接続を閉じます。
        Stop admission and close after existing operations, without an admission deadline.
        Cancellation of this wait does not cancel shutdown. Await close again to join it.
        """
        if self._lock_owner is asyncio.current_task():
            raise RuntimeError("Exit the current transaction or stream before closing the database")
        if self._close_task is None:
            idle = self._admission.stop()
            self._close_task = asyncio.create_task(self._close_when_idle(idle))
        # A caller may be waiting on behalf of the current transaction owner.
        # Do not delay its cancellation until the owner leaves the transaction.
        await asyncio.shield(self._close_task)

    async def _close_when_idle(self, idle: asyncio.Event) -> None:
        try:
            await idle.wait()
            await self._serialized_call(self._conn.close, asyncio.current_task())
        except BaseException:
            self._close_task = None  # Allow retry after a failed close.
            raise

    @property
    def accelerator(self) -> Active:
        """実際に選択された処理系。The active CPU helper implementation."""
        return self._accelerator_info.active

    @property
    def accelerator_info(self) -> AcceleratorInfo:
        """処理系の選択結果。Immutable selection, reason and optional extension version."""
        return self._accelerator_info

    @property
    def backend(self) -> str:
        """使用中のバックエンド（'apsw' または 'sqlite3'）。
        ``'apsw'`` or ``'sqlite3'`` depending on what was found at import time.
        """
        return self._conn.backend

    def registered_models(self) -> list[str]:
        """登録されているすべてのモデル名を取得します。
        Names of all registered models.

        Returns:
            list[str]: モデル名のリスト。
                       List of model names.
        """
        return [m.__name__ for m in self._current_registry()]

    def _execute_and_return_changes(self, sql: str, params: tuple[Any, ...]) -> int:
        self._conn.execute(sql, params)
        return self._conn.changes()
