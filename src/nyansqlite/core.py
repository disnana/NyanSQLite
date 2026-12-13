from __future__ import annotations

import os
import re
import threading
from collections.abc import Generator, Iterable, Iterator, Mapping
from contextlib import contextmanager
from numbers import Integral
from typing import Any, Optional, TypeVar, Union, overload

from pydantic import BaseModel

from . import _reads
from ._accelerator import Accelerator, AcceleratorInfo, Active, select_accelerator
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
from ._projection import decode_projection, projection_sql
from ._row_validation import direct_row_validator
from ._schema import (
    get_primary_key,
    model_hints,
    model_to_fts5,
    model_to_table_name,
)
from ._storage import StorageStats, storage_stats
from ._stream import page_reader, projected_reader, stream_filters, stream_rows
from ._types import compile_deserializer, compile_serializer, is_searchable, serialize_value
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
    """パラメータ化されたWHERE句を文字列フィルタとキーワード引数から構築します。

    文字列フィルタ (args):
        "views > 10", "status = 'active'"

    キーワードフィルタ (kwargs):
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
        QueryValidationError: フィルタ値の型変換に失敗した場合
        FieldNotFoundError: 指定されたフィールドがモデルに存在しない場合
    """
    if not args and not kwargs:
        return "", []

    clauses: list[str] = []
    values:  list[Any] = []

    # 位置指定文字列フィルタを処理: "age > 10"
    for filt in args:
        match = _OP_PATTERN.match(filt)
        if match:
            field, op, val_str = match.groups()
            if model_meta and field not in model_meta.hints:
                raise FieldNotFoundError(
                    f"モデルにフィールド '{field}' が見つかりません。 "
                    f"利用可能なフィールド: {list(model_meta.hints.keys())}"
                )
            q = f'"{model_meta.table}"."{field}"' if model_meta else f'"{field}"'
            clauses.append(f"{q} {op} ?")
            # val_strをPythonリテラル(int, floatなど)に変換を試みる
            # 引用符で囲まれた文字列の場合、引用符を削除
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
                        f"安全でない、または未対応の文字列フィルタです: {filt!r}。 "
                        "サポート形式は `field = value`, `field > 10`, `field = 'text'` です。"
                    )
        else:
            # シンプルな演算子パターンに一致しない場合、SQLインジェクションのリスクがあるため、
            # 現時点では明示的な演算子のみをサポート
            raise QueryValidationError(
                f"安全でない、または未対応の文字列フィルタです: {filt!r}。 "
                "キーワード引数または明示的な比較演算子を使用してください。"
            )

    # Keep validation in the caller's order, then give equivalent predicates
    # a stable SQL shape so APSW can reuse its prepared statement.
    order = keyword_order(tuple(kwargs)) if len(kwargs) > 1 else ()
    normalize_keywords = bool(order)
    keyword_clause_start = len(clauses)
    keyword_value_start = len(values)
    keyword_positions: list[tuple[int, int, int]] = []

    # キーワードフィルタを処理: age__gt=10
    for key, value in kwargs.items():
        value_start = len(values)
        field_name, separator, op = key.rpartition("__")
        if not separator:
            field_name = key
        if model_meta and field_name not in model_meta.hints:
            raise FieldNotFoundError(
                f"モデルにフィールド '{field_name}' が見つかりません。 "
                f"利用可能なフィールド: {list(model_meta.hints.keys())}"
            )

        # モデルのヒントに基づいて値をシリアライズ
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
                # 値が比較可能であることを検証
                try:
                    _ref = serialized_value
                    _ = serialized_value > _ref  # シンプルな型チェック
                except TypeError as e:
                    raise QueryValidationError(
                        f"フィルタ {key}={value!r} で型不一致が発生しました。 "
                        f"'{type(value).__name__}' に '>' 演算子を適用できません。 "
                        f"エラー: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "gte":
                clauses.append(f"{q} >= ?")
                # 値が比較可能であることを検証
                try:
                    _ref = serialized_value
                    _ = serialized_value >= _ref  # シンプルな型チェック
                except TypeError as e:
                    raise QueryValidationError(
                        f"フィルタ {key}={value!r} で型不一致が発生しました。 "
                        f"'{type(value).__name__}' に '>=' 演算子を適用できません。 "
                        f"エラー: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "lt":
                clauses.append(f"{q} < ?")
                # 値が比較可能であることを検証
                try:
                    _ref = serialized_value
                    _ = serialized_value < _ref  # シンプルな型チェック
                except TypeError as e:
                    raise QueryValidationError(
                        f"フィルタ {key}={value!r} で型不一致が発生しました。 "
                        f"'{type(value).__name__}' に '<' 演算子を適用できません。 "
                        f"エラー: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "lte":
                clauses.append(f"{q} <= ?")
                # 値が比較可能であることを検証
                try:
                    _ref = serialized_value
                    _ = serialized_value <= _ref  # シンプルな型チェック
                except TypeError as e:
                    raise QueryValidationError(
                        f"フィルタ {key}={value!r} で型不一致が発生しました。 "
                        f"'{type(value).__name__}' に '<=' 演算子を適用できません。 "
                        f"エラー: {e}"
                    ) from e
                values.append(serialized_value)
            elif op == "like":
                clauses.append(f"{q} LIKE ?")
                values.append(serialized_value)
            elif op == "in":
                try:
                    # 'in' 演算子には値がイテラブルであることを確認
                    if not isinstance(value, (list, tuple, set)):
                        raise TypeError("'in' 演算子の値はイテラブルである必要があります。")
                    if not value:
                        clauses.append("0")
                        if normalize_keywords:
                            keyword_positions.append((len(clauses) - 1, value_start, len(values)))
                        continue
                    ph = in_parameters(len(value))
                except TypeError as e:
                    raise QueryValidationError(
                        f"フィルタ {key} はイテラブルを期待していますが、'{type(value).__name__}' を受け取りました。 "
                        f"エラー: {e}"
                    ) from e
                clauses.append(f"{q} IN ({ph})")
                if model_meta and field_name in model_meta.hints:
                    values.extend(serialize_value(v, model_meta.hints[field_name]) for v in value)
                else:
                    values.extend(value)
            elif op == "is_null":
                clauses.append(f"{q} IS {'NULL' if value else 'NOT NULL'}")
            else:
                raise ValueError(f"不明なフィルタ演算子: __{op}")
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
    """ORDER BY句を構築します。"""
    if not order_by:
        return ""
    return f' ORDER BY "{table}"."{order_by}" {"DESC" if desc else "ASC"}'


def _limit_sql(limit: Optional[int], offset: Optional[int]) -> tuple[str, list[int]]:
    """LIMITおよびOFFSET句を構築します。"""
    sql = ""
    values: list[int] = []
    if limit is not None:
        if isinstance(limit, bool) or not isinstance(limit, Integral):
            raise QueryValidationError(f"limit は0以上の整数である必要があります: {limit!r}")
        limit_value = int(limit)
        if limit_value < 0:
            raise QueryValidationError(f"limit は0以上の整数である必要があります: {limit!r}")
        sql += " LIMIT ?"
        values.append(limit_value)
    if offset is not None:
        if isinstance(offset, bool) or not isinstance(offset, Integral):
            raise QueryValidationError(f"offset は0以上の整数である必要があります: {offset!r}")
        offset_value = int(offset)
        if offset_value < 0:
            raise QueryValidationError(f"offset は0以上の整数である必要があります: {offset!r}")
        if limit is None:
            sql += " LIMIT -1"
        sql += " OFFSET ?"
        values.append(offset_value)
    return sql, values


# ── internal model metadata ───────────────────────────────────────────── #

class _Meta:
    """モデルの内部メタデータ。"""
    __slots__ = ("sql", "table", "pk", "hints", "decoders", "encoders", "insert_fields", "insert_sql", "select_columns", "needs_row_validation", "row_validator", "fts_table", "fts_fields")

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
        self.encoders = {name: compile_serializer(annotation) for name, annotation in hints.items()}
        self.insert_fields = tuple(hints)
        self.insert_sql = insert_statement(table, self.insert_fields)
        self.select_columns = projection_sql(table, hints)
        self.needs_row_validation = needs_row_validation(model)
        self.row_validator = direct_row_validator(model)
        self.fts_table  = fts_table
        self.fts_fields = fts_fields

    def check_fields(self, fields: list[str], model_name: str) -> None:
        """指定されたフィールドがモデルに存在するかをチェックします。"""
        bad = [f for f in fields if f not in self.hints]
        if bad:
            raise FieldNotFoundError(
                f"モデル '{model_name}' にフィールド {bad} が見つかりません。 "
                f"利用可能なフィールド: {list(self.hints)}"
            )


# ── main class ────────────────────────────────────────────────────────── #

class NyanSQLite:
    """PydanticネイティブなSQLiteラッパー。

    自動的なスキーマ作成、B-treeインデックス、FTS5全文検索、
    部分的な読み書き、および高度なクエリ演算子をサポートします。
    バックエンドには高速な `apsw` を使用しています。

    Pydantic-native SQLite wrapper.
    Supports automatic schema creation, B-tree indexes, FTS5 full-text search,
    partial reads/writes, and advanced query operators.
    Powered by the high-performance `apsw` backend.

    Quick start::

        from nyansqlite import NyanSQLite, Indexed, Searchable
        from pydantic import BaseModel

        class Article(BaseModel):
            id:      int
            author:  Indexed[str]
            title:   Searchable[str]
            body:    Searchable[str]
            views:   int = 0

        db = NyanSQLite("blog.sqlite")
        db.register(Article)

        db.insert(Article(id=1, author="neko", title="Hello SQLite", body="…"))
        db.search(Article, "SQLite")
        db.update(Article, where={"id": 1}, views=42)
        db.select(Article, fields=["title", "views"], author="neko")
    """

    def __init__(
        self,
        path: str = ":memory:",
        wal: bool = True,
        strict_deserialization: bool = False,
        statement_cache_size: Optional[int] = None,
        busy_timeout_ms: Optional[int] = None,
        *,
        accelerator: Accelerator = "python",
    ):
        """NyanSQLiteを初期化します。

        Args:
            path (str): データベースファイルのパス。デフォルトはメモリ内データベース (":memory:")。
            wal (bool): WAL (Write-Ahead Logging) モードを有効にするかどうか。デフォルトは True。
            strict_deserialization (bool): デシリアライズ時に厳密なチェックを行うかどうか。
                                         Trueの場合、不正なデータに対して ValueError を発生させます。
                                         Falseの場合、警告を出して生の値を返します。
            statement_cache_size (Optional[int]): よく使うSQL文のキャッシュ件数。
                                                  Noneの場合はバックエンドの既定値を使います。
            busy_timeout_ms (Optional[int]): SQLiteのロック待ち時間（0～2,147,483,647ミリ秒）。
                                             Noneならドライバーの既定値を保ち、0なら待機しません。
                                             SQLite lock wait in milliseconds. None keeps the driver default.
                                             Zero disables waiting. This does not set a query deadline.
            accelerator: "python" (既定)、"rust" (拡張必須)、"auto" (拡張未導入時のみ Python)。
                Choose CPU helpers independently of the SQLite driver. Defaults to Python.
        """
        self._accelerator_info, self._native = select_accelerator(accelerator)
        self._conn = NyanConnection(
            path, wal=wal, statement_cache_size=statement_cache_size, busy_timeout_ms=busy_timeout_ms
        )
        self._registry: dict[type[BaseModel], _Meta] = {}
        self._lock     = threading.RLock()
        self._transaction_state = threading.local()
        self._strict_deserialization = strict_deserialization

    # ── registration ─────────────────────────────────────────────────── #

    def register(
        self,
        model: type[BaseModel],
        *,
        on_mismatch: str = "error",
        allow_destructive: bool = False,
        backup: bool | str | os.PathLike[str] | None = None,
        fill: Optional[Mapping[str, Any]] = None,
    ) -> None:
        """Pydanticモデルを登録し、対応するテーブル、インデックス、FTS5仮想テーブルを作成します。

        Args:
            model (type[BaseModel]): 登録するPydanticモデルクラス。
            on_mismatch (str): 既存テーブルとモデルが食い違うときの扱い。
                ``"error"``(既定)は ``SchemaMismatchError`` で止まります。
                ``"migrate"`` は登録の前に ``migrate()`` を実行します。
            allow_destructive, backup, fill: ``on_mismatch="migrate"`` のときに ``migrate()`` へ渡されます。

        Raises:
            TableNameCollisionError: 同じテーブル名を持つ別のモデルが既に登録されている場合に発生します。
        """
        if on_mismatch not in ("error", "migrate"):
            raise ValueError("on_mismatch must be 'error' or 'migrate'")
        table  = model_to_table_name(model)
        pk     = get_primary_key(model)
        hints  = model_hints(model)

        with self._lock:
            registry = self._current_registry()
            # 異なるモデルとのテーブル名衝突をチェック
            for existing_model, meta in registry.items():
                if meta.table == table and existing_model is not model:
                    raise TableNameCollisionError(
                        f"テーブル名衝突を検出: "
                        f"{existing_model.__name__} → '{table}' と {model.__name__} → '{table}'。 "
                        f"snake_case に変換したテーブル名が重ならないモデル名を使用してください。"
                    )

            fts = model_to_fts5(model)
            metadata = _Meta(
                connection=self._conn, table=table, pk=pk, hints=hints, model=model,
                strict_deserialization=self._strict_deserialization,
                fts_table=f"{table}_fts" if fts[0] else None,
                fts_fields=[name for name, hint in hints.items() if is_searchable(hint)],
            )
            register_model(
                self._conn, model, fts, migrate=on_mismatch == "migrate",
                allow_destructive=allow_destructive, backup=backup, fill=fill,
            )
            registry[model] = metadata

    def get_storage_stats(self) -> StorageStats:
        """Inspect main database pages and file sizes without a checkpoint.

        main の利用ページ・再利用可能なページとファイル長を確認します。
        Memory databases have no file metrics. File sizes and free bytes are
        observations only. Use plan_migration() to check for rebuilds.
        """
        with self._lock:
            return storage_stats(self._conn)

    def plan_migration(
        self, model: type[BaseModel], *, fill: Optional[Mapping[str, Any]] = None
    ) -> MigrationPlan:
        """既存テーブルをモデルに合わせるための手順を、DBを変更せずに返します。

        Return the steps needed to bring an existing table in line with ``model`` without
        changing the database. Print the result or read ``plan.sql`` to review it.
        ``fill`` is the same mapping you would pass to ``migrate()``.
        """
        return self.migrate(model, dry_run=True, fill=fill)

    def migrate(
        self,
        model: type[BaseModel],
        *,
        allow_destructive: bool = False,
        dry_run: bool = False,
        backup: bool | str | os.PathLike[str] | None = None,
        fill: Optional[Mapping[str, Any]] = None,
    ) -> MigrationPlan:
        """既存テーブルをモデルの定義に合わせます。実行後に ``register()`` を呼んでください。

        カラム追加・カラム名の変更のようにデータを失わない変更は、そのまま実行されます。
        カラム削除・型変更・NOT NULLの追加は ``allow_destructive=True`` が必要です。
        すべての変更は1つのトランザクションで実行され、失敗すると元に戻ります。

        型から推測できない部分は利用者が指定します。

        * カラム名の変更: モデルに ``__nyan_renames__ = {"新しい名前": "古い名前"}`` を書く。
        * 新しいカラムや型を変えるカラムの値: ``fill={"カラム名": 値 または 関数(row)}``。
          関数には既存の行(カラム名→保存されている値の辞書)が渡されます。

        Args:
            model: 合わせる先のPydanticモデル。
            allow_destructive: データが変わる・失われる可能性のある変更を許可します。
            dry_run: Trueの場合は計画だけを返し、DBは変更しません。
            backup: Trueで ``<DBファイル>.bak-<日時>`` に、文字列/パスでその場所に、
                変更の前にDBをコピーします(``VACUUM INTO``)。既定は行いません。
            fill: 上記のとおり、カラムごとの値の指定。すでに移行済みのカラムは無視されるので、
                起動時のコードに残しておいても再実行できます。

        Raises:
            MigrationError: 実行できない変更がある、許可が足りない、または途中で失敗した場合。
        """
        with self._lock:
            return run_migration(
                self._conn, model, allow_destructive=allow_destructive,
                dry_run=dry_run, backup=backup, fill=fill,
            )

    def _current_registry(self) -> dict[type[BaseModel], _Meta]:
        return getattr(self._transaction_state, "registry", self._registry)

    def _meta(self, model: type[BaseModel]) -> _Meta:
        """モデルのメタデータを取得します。"""
        meta = self._current_registry().get(model)
        if meta is None:
            raise ModelNotRegisteredError(
                f"{model.__name__} は登録されていません。 "
                f"最初に db.register({model.__name__}) を呼び出してください。"
            )
        return meta

    # ── helpers ───────────────────────────────────────────────────────── #

    def _from_row(self, model: type[M], meta: _Meta, row: dict[str, Any]) -> M:
        """SQLiteの行辞書 → Pydanticモデル。

        Args:
            model: Pydanticモデルクラス
            meta: モデルメタデータ
            row: データベースからの行辞書

        Returns:
            インスタンス化されたPydanticモデル

        Raises:
            ValueError: strict_deserialization=Trueでデータが不正な場合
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

    def insert(self, obj: M) -> M:
        """Pydanticモデルのインスタンスをデータベースに挿入します。
        Pydanticによる検証後、INSERTします。オブジェクトは変更されずに返されます。

        Args:
            obj (M): 挿入するモデルのインスタンス。

        Returns:
            M: 挿入されたオブジェクト（変更なし）。

        Raises:
            ModelNotRegisteredError: モデルが登録されていない場合に発生します。
        """
        meta = self._meta(type(obj))
        row = model_insert_row(obj, meta.encoders)
        fields = tuple(row)
        sql = meta.insert_sql if fields == meta.insert_fields else insert_statement(meta.table, fields)
        with self._lock:
            meta.sql.execute_write(sql, tuple(row.values()))
        return obj

    def insert_many(self, objs: list[M]) -> int:
        """複数のモデルインスタンスを1つのトランザクションで一括挿入します。

        executemany() で各行を順次シリアライズし、1つのトランザクションで挿入します。

        Args:
            objs (list[M]): 挿入するモデルインスタンスのリスト。

        Returns:
            int: 挿入された行数。

        Raises:
            ModelNotRegisteredError: モデルが登録されていない場合に発生します。
        """
        if not objs:
            return 0
        model_type = type(objs[0])
        if any(type(o) is not model_type for o in objs):
            raise TypeError("insert_many() には同じモデル型のインスタンスだけを渡してください。")
        meta = self._meta(model_type)

        with self._lock, meta.sql.transaction():
            if can_bind_fields_directly(model_type, meta.hints):
                rows = direct_insert_rows(meta.insert_fields, meta.encoders, objs, self._native)
                self._conn.executemany(meta.insert_sql, rows)
            else:
                insert_dumped_rows(self._conn, meta.table, meta.encoders, objs)

        return len(objs)

    # ── UPDATE ───────────────────────────────────────────────────────── #

    def update(self, model: type[BaseModel], where: dict[str, Any], **fields: Any) -> int:
        """指定されたフィールドのみを更新する部分更新を行います。

        Args:
            model (type[BaseModel]): 更新対象のモデルクラス。
            where (dict[str, Any]): 更新対象の行を特定する一致条件（例: `{"id": 1}`）。
            **fields (Any): 更新する `フィールド名=新しい値` のペア。

        Returns:
            int: 更新された行数。

        Raises:
            ModelNotRegisteredError: モデルが登録されていない場合に発生します。
            FieldNotFoundError: 指定されたフィールドがモデルに存在しない場合に発生します。

        Example:
            >>> db.update(User, where={"id": 1}, age=26, bio="updated")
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

        with self._lock:
            with meta.sql.transaction():
                if needs_rows:
                    rows = self._conn.execute(f'SELECT {meta.select_columns} FROM "{meta.table}" {where_clause}', tuple(where_vals))
                    normalized = validated_values(model, fields, rows, meta.hints, meta.decoders)
                    if normalized is None:
                        return 0
                    set_vals = normalized
                self._conn.execute(sql, set_vals + tuple(where_vals))
            return self._conn.changes()

    # ── DELETE ───────────────────────────────────────────────────────── #

    def delete(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int:
        """フィルタ条件に一致するすべての行を削除します。

        Args:
            model (type[BaseModel]): 削除対象のモデルクラス。
            *filters (str): 文字列形式のフィルタ条件（例: `"age > 50"`）。
            **kwargs (Any): キーワード形式のフィルタ条件（例: `id=42`）。

        Returns:
            int: 削除された行数。

        Example:
            >>> db.delete(User, id=42)
            >>> db.delete(User, "age > 50")
            >>> db.delete(Session, user_id=1, active=True)
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        sql = f'DELETE FROM "{meta.table}" {where_clause}'  # nosec B608
        with self._lock:
            with meta.sql.transaction():
                self._conn.execute(sql, tuple(values))
            return self._conn.changes()

    # ── GET / QUERY ───────────────────────────────────────────────────── #

    def get(self, model: type[M], *filters: str, **kwargs: Any) -> Optional[M]:
        """条件に一致する最初の行をPydanticモデルとして取得します。一致しない場合は `None` を返します。

        Args:
            model (type[M]): 取得対象のモデルクラス。
            *filters (str): 文字列形式のフィルタ条件。
            **kwargs (Any): キーワード形式のフィルタ条件。

        Returns:
            Optional[M]: 取得されたモデルインスタンス、または None。

        Example:
            >>> user = db.get(User, id=1)
            >>> user = db.get(User, "age > 30", name="Alice")
            >>> user = db.get(User, email="taro@example.com")
        """
        results = self.query(model, *filters, limit=1, **kwargs)
        return results[0] if results else None

    @contextmanager
    def stream_query(
        self,
        model: type[M],
        *filters: str | Mapping[str, Any],
        page_size: int = 128,
        desc: bool = False,
        limit: Optional[int] = None,
        **kwargs: Any,
    ) -> Generator[Iterator[M], None, None]:
        """整数主キー順で、検証済みモデルをページ単位で読み取ります。

        ``with db.stream_query(User, active=True) as rows:`` 内の同一スレッドで
        反復してください。``query`` と同じフィルタを使えます。page_size は 1〜1024 です。
        ``desc=True`` なら降順です。``limit`` は全ページを通じた最大件数です。
        制御引数と同名の列は位置引数の辞書で絞れます。例 ``stream_query(User, {"page_size": 1})``
        反復開始からブロック終了まで読み取りトランザクションを維持します。
        その間は同じ接続から書き込まないでください。
        """
        with self.atomic():
            meta = self._meta(model)
            read = page_reader(
                self._conn, meta, _build_where(*stream_filters(filters, kwargs), model_meta=meta), page_size,
                lambda cols, rows: self._from_rows(model, meta, cols, rows),
                desc=desc, limit=limit,
            )
            with stream_rows(read) as rows:
                yield rows

    @contextmanager
    def stream_many(
        self,
        model: type[M],
        keys: Iterable[Any],
        *,
        page_size: int = 256,
        chunk_size: int = 900,
        require_all: bool = False,
    ) -> Generator[Iterator[Optional[M]], None, None]:
        """主キーを入力順に1つのスナップショットから読み取ります。

        同期イテラブルを開いたスレッドで page_size 件ずつ消費します（1〜1024）。
        欠損は None。同一ページの重複は同じモデルを返します。require_all=True なら
        欠損ページの先頭を返す前に KeyError になります。先に渡した行は取り消せません。

        Stream a synchronous iterable of primary keys in input order on one snapshot.
        Use with and consume in the opening thread. Keep the input nonblocking.
        Each page uses get_many with chunk_size as the SQL key limit. Duplicates
        share a model within a page. Missing keys yield None or raise KeyError
        before that page is emitted if require_all is true. Earlier pages remain delivered.
        """
        with self.atomic():
            take = _reads.key_pages(self._meta(model), keys, page_size, chunk_size, require_all)

            def read() -> list[Optional[M]]:
                batch = take()
                if not batch:
                    return []
                page = self.get_many(model, batch, chunk_size=chunk_size, require_all=require_all)
                page.reverse()  # stream_rows pops from the end to release consumed models.
                return page

            with stream_rows(read) as rows:
                yield rows

    @contextmanager
    def stream_select(
        self,
        model: type[BaseModel],
        fields: list[str],
        *filters: str | Mapping[str, Any],
        page_size: int = 128,
        desc: bool = False,
        limit: Optional[int] = None,
        **kwargs: Any,
    ) -> Generator[Iterator[dict[str, Any]], None, None]:
        """必要な列だけを整数主キー順に取得し、辞書を順に返します。

        ``with db.stream_select(User, ["name"], active=True) as rows:`` の内側で
        ``for`` を使ってください。列は select と同じ規則で変換し、モデル全体の検証は行いません。
        fields には重複のない 1 列以上を指定します。主キーは指定した場合だけ辞書に含めます。
        位置引数の辞書で制御引数と同名の列を指定できます。
        ページ幅、降順、総件数の上限、読み取り時点は stream_query と同じです。
        """
        with self.atomic():
            meta = self._meta(model)
            read = projected_reader(
                self._conn, meta, model.__name__, fields, _build_where(*stream_filters(filters, kwargs), model_meta=meta),
                page_size=page_size, desc=desc, limit=limit,
            )
            with stream_rows(read) as rows:
                yield rows

    def query(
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

        文字列フィルタおよび演算子サフィックス（`__gt`, `__like` など）をサポートしています。

        Args:
            model (type[M]): 検索対象のモデルクラス。
            *filters (str): 文字列形式のフィルタ条件。
            limit (Optional[int]): 取得する最大行数。
            offset (Optional[int]): 取得を開始するオフセット行数。
            order_by (Optional[str]): ソートに使用するフィールド名。
            desc (bool): 降順でソートするかどうか。デフォルトは False（昇順）。
            **kwargs (Any): キーワード形式のフィルタ条件。

        Returns:
            list[M]: 取得されたモデルインスタンスのリスト。

        Example:
            >>> db.query(User)                                  # 全ての行
            >>> db.query(User, age=25)                          # 完全一致
            >>> db.query(User, "age > 20", limit=10)            # 文字列フィルタ
            >>> db.query(User, age__gte=20, limit=10)           # 演算子サフィックス
            >>> db.query(User, order_by="name", desc=True)      # ソート
            >>> db.query(User, order_by="id", limit=20, offset=40)  # ページネーション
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
        with self._lock:
            cols, rows = meta.sql.execute_rows(sql, tuple(values + page_values))
        return self._from_rows(model, meta, cols, rows)

    def select_as(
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
        with self._lock:
            columns, rows = read()
        return decode(columns, rows)

    def aggregate(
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
        with self._lock:
            return read()

    def get_many(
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
        with self._lock:
            columns, rows = read()
        return decode(columns, rows)

    @overload
    def page_after(
        self, model: type[M], *, order_by: Union[tuple[str, ...], list[str]], after: Optional[tuple[Any, ...]] = None,  # noqa: UP007
        desc: bool = False, limit: int = 50, where: Optional[Mapping[str, Any]] = None, fields: None = None,
    ) -> tuple[list[M], Optional[tuple[Any, ...]]]:
        """Without fields the page contains validated model instances."""

    @overload
    def page_after(
        self, model: type[BaseModel], *, order_by: Union[tuple[str, ...], list[str]], after: Optional[tuple[Any, ...]] = None,  # noqa: UP007
        desc: bool = False, limit: int = 50, where: Optional[Mapping[str, Any]] = None, fields: list[str],
    ) -> tuple[list[dict[str, Any]], Optional[tuple[Any, ...]]]:
        """With fields the page contains projected dictionaries."""

    def page_after(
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
        with self._lock:
            columns, rows = read()
        return decode(columns, rows)

    # ── SELECT (partial read) ─────────────────────────────────────────── #

    def select(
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

        大きな行を持つテーブルで、未使用の列をロードするのを避けることができます。

        Args:
            model (type[BaseModel]): 取得対象のモデルクラス。
            fields (list[str]): 取得するフィールド名のリスト。
            *filters (str): 文字列形式のフィルタ条件。
            limit (Optional[int]): 取得する最大行数。
            offset (Optional[int]): オフセット。
            order_by (Optional[str]): ソートに使用するフィールド名。
            desc (bool): 降順にするかどうか。
            **kwargs (Any): キーワード形式のフィルタ条件。

        Returns:
            list[dict[str, Any]]: 指定されたフィールドを含む辞書のリスト。

        Example:
            >>> db.select(Article, ["title", "views"], author="neko", order_by="views", desc=True)
            >>> db.select(Article, ["title"], "views > 100")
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
        with self._lock:
            columns, rows = meta.sql.execute_rows(sql, tuple(values + page_values))
        return decode_projection(fields, meta.decoders, columns, rows)

    # ── FTS5 SEARCH ───────────────────────────────────────────────────── #

    def search(
        self,
        model:  type[M],
        query:  str,
        *,
        limit:  Optional[int] = None,
    ) -> list[M]:
        """すべての `Searchable[str]` フィールドに対して全文検索を実行します。

        FTS5の `MATCH` を使用し、BM25アルゴリズムでランク付け（`ORDER BY rank`）されます。

        Args:
            model (type[M]): 検索対象のモデルクラス。
            query (str): FTS5検索クエリ文字列。
            limit (Optional[int]): 取得する最大行数。

        Returns:
            list[M]: 検索結果に一致するモデルインスタンスのリスト（関連度順）。

        Raises:
            SearchNotEnabledError: モデルに `Searchable[str]` フィールドが定義されていない場合に発生します。

        Example:
            >>> db.search(Article, "python sqlite")
            >>> db.search(Article, "python sqlite", limit=5)

        フィールドを限定した検索には FTS5 のカラム指定構文が使用できます:
            >>> db.search(Article, "title:python")
        """
        meta = self._meta(model)
        if not meta.fts_table:
            raise SearchNotEnabledError(
                f"{model.__name__} に Searchable[str] フィールドがありません。 "
                "FTS5を有効にするには、少なくとも1つのstrフィールドに Searchable[str] をアノテーションしてください。"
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
        with self._lock:
            cols, rows = meta.sql.execute_rows(sql, (query, *page_values))
        return self._from_rows(model, meta, cols, rows)

    # ── COUNT / EXISTS ────────────────────────────────────────────────── #

    def count(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int:
        """フィルタ条件に一致する行数を返します。

        Args:
            model (type[BaseModel]): カウント対象のモデルクラス。
            *filters (str): 文字列フィルタ。
            **kwargs (Any): キーワードフィルタ。

        Returns:
            int: 条件に一致した行数。

        Example:
            >>> total  = db.count(User)
            >>> adults = db.count(User, "age >= 18")
            >>> adults = db.count(User, age__gte=18)
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        sql  = f'SELECT COUNT(*) AS n FROM "{meta.table}" {where_clause}'  # nosec B608
        with self._lock:
            rows = meta.sql.execute(sql, tuple(values))
        return rows[0]["n"] if rows else 0

    def exists(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> bool:
        """フィルタ条件に一致する行が少なくとも1つ存在するかどうかを返します。

        Args:
            model (type[BaseModel]): 確認対象のモデルクラス。
            *filters (str): 文字列フィルタ。
            **kwargs (Any): キーワードフィルタ。

        Returns:
            bool: 存在する場合は True、そうでない場合は False。

        Example:
            >>> if db.exists(User, email="taro@example.com"):
            >>>     ...
        """
        meta = self._meta(model)
        where_clause, values = _build_where(filters, kwargs, model_meta=meta)
        sql  = f'SELECT 1 FROM "{meta.table}" {where_clause} LIMIT 1'  # nosec B608
        with self._lock:
            rows = meta.sql.execute(sql, tuple(values))
        return bool(rows)

    # ── MAINTENANCE ───────────────────────────────────────────────────── #

    def rebuild_fts(self, model: type[BaseModel]) -> None:
        """モデルの FTS5 インデックスを再構築します（大量のデータインポート後などに有用です）。

        Args:
            model (type[BaseModel]): インデックスを再構築するモデルクラス。
        """
        meta = self._meta(model)
        if not meta.fts_table:
            return
        with self._lock:
            meta.sql.execute(
                f'INSERT INTO "{meta.fts_table}"("{meta.fts_table}") VALUES(\'rebuild\')'  # nosec B608
            )

    def vacuum(self) -> None:
        """データベースを VACUUM してディスク領域を解放します。"""
        with self._lock:
            self._conn.execute("VACUUM")

    # ── RAW SQL ───────────────────────────────────────────────────────── #

    def execute_raw(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        """任意のSQLを実行し、結果を辞書のリストとして返します。

        Args:
            sql (str): 実行するSQL文。
            params (tuple): SQL文に渡すパラメータ。

        Returns:
            list[dict[str, Any]]: 結果行のリスト（各行は辞書）。

        Example:
            >>> db.execute_raw("SELECT count(*) AS n FROM user WHERE age > ?", (18,))
        """
        # execute_rawは読み取り/書き込み両方ありうるためロックを維持
        with self._lock:
            return self._conn.execute(sql, params)

    @contextmanager
    def atomic(self) -> Generator[None, None, None]:
        """トランザクション（ATOMICブロック）を開始します。
        入れ子のブロックは SAVEPOINT で保護されます。

        Example:
            >>> with db.atomic():
            >>>     db.insert(User(id=1, name="Taro"))
            >>>     # ここで例外が発生するとロールバックされます
        """
        with self._lock:
            parent_registry = getattr(self._transaction_state, "registry", None)
            registry = self._current_registry().copy()
            self._transaction_state.registry = registry
            try:
                with self._conn.transaction():
                    yield
                if parent_registry is None:
                    self._registry = registry
                else:
                    parent_registry.update(registry)
            finally:
                if parent_registry is None:
                    del self._transaction_state.registry
                else:
                    self._transaction_state.registry = parent_registry

    # ── context manager + info ────────────────────────────────────────── #

    def __enter__(self) -> NyanSQLite:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def close(self) -> None:
        """基盤となるデータベース接続を閉じます。"""
        with self._lock: # 接続クローズも排他的に
            self._conn.close()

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
        """使用中のバックエンド（'apsw' または 'sqlite3'）。"""
        return self._conn.backend

    def registered_models(self) -> list[str]:
        """登録されているすべてのモデル名を取得します。

        Returns:
            list[str]: モデル名のリスト。
        """
        # 読み取り操作なのでロックは不要だが、_registryへのアクセス保護のため維持
        with self._lock:
            return [m.__name__ for m in self._current_registry()]
