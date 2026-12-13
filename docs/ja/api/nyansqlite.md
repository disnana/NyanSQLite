# NyanSQLite API リファレンス

PydanticネイティブなSQLiteラッパー `NyanSQLite` クラスのドキュメントです。

## クラス: `NyanSQLite`

```python
class NyanSQLite:
    def __init__(self, path: str = ":memory:", wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None) -> None: ...
```

### コンストラクタ

- `path` (str): データベースファイルのパス。デフォルトはメモリ内データベース (`:memory:`)。
- `wal` (bool): WAL (Write-Ahead Logging) モードを有効にするかどうか。デフォルトは `True`。
- `strict_deserialization` は不正な JSON・日時の復号失敗時に `True` で `ValueError` が発生し、既定の `False` では警告と元の値を返します。その後の [モデル検証](../guide/validation.md) で例外になる場合もあります。
- `statement_cache_size` には SQL 文のキャッシュ件数を0以上の整数で指定します。`0` で無効、`None` でバックエンドの既定値を使います。

### `NyanSQLiteAIO`

`NyanSQLiteAIO` は同じオプションを受け取ります。[非同期操作](../guide/async.md) と [ストリームの使い分け](../guide/streaming.md) を参照してください。

---

## 主要メソッド

### `register`
```python
def register(self, model: type[BaseModel], *, on_mismatch="error", allow_destructive=False, backup=None, fill=None) -> None
```
Pydanticモデルを登録し、対応するテーブル、インデックス、FTS5仮想テーブルを自動的に作成します。

既定ではスキーマが異なると `SchemaMismatchError` になります。登録後に別接続で列を変更すると、1.3.0rc1 以降の生成 SQL は通常の列が消えていれば参照時にバックエンドの例外を返します。[再登録と移行手順](../guide/error_handling.md)

### `insert`
```python
def insert(self, obj: M) -> M
```
モデルのインスタンスをデータベースに挿入します。

### `insert_many`
```python
def insert_many(self, objs: list[M]) -> int
```
同じモデル型のリストを一つのトランザクションで挿入し、件数を返します。空リストでは 0、複数のモデル型が混在すると `TypeError` になります。

### `query`
```python
def query(self, model: type[M], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[M]
```
Djangoライクなフィルタリングを使用してデータを検索し、モデルインスタンスのリストを返します。

- `filters`: `"age > 20"` のような文字列形式のフィルタ。v1.1.4dev1 以降は、安全のため明示的な単純比較のみサポートします。
- `kwargs`: `name="Alice"`, `views__gte=100` のようなキーワード形式のフィルタ。
- `limit` / `offset`: 取得件数と開始位置の制限。
- `order_by`: ソート対象のフィールド名。
- `desc`: `True` の場合、降順でソート。

### `stream_query`

```python
db.stream_query(model, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1（リリース候補）** で追加。`with` で開くと、`query()` と同じフィルタで絞り込んだ検証済みモデルを反復できます。`NyanSQLiteAIO` は `async with` と `async for` を使います。反復はブロックを開いたスレッドまたはタスク内で行ってください。

- 単一の整数主キーを持つ登録済みモデルが対象です。昇順が既定で、`desc=True` で降順になります。`order_by` と `offset` は使えません。
- `page_size` は1〜1,024の整数、`limit` は全体の上限（0以上の整数または `None`）です。どちらにも `bool` は使えません。`desc` は `bool` です。
- 最初の反復で主キー定義を確認し、全ページで同じスナップショットを保持します。`limit=0` では表を読みません。早期終了時もブロックを抜けて解放してください。`atomic()` 内では外側のトランザクションが続きます。

[実行例・検証エラー・WAL の注意点](../guide/streaming.md)

### `stream_select`

```python
db.stream_select(model, fields, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1（リリース候補）** で追加。`stream_query()` と同じ読み取り条件とブロックの使い方で、`select()` と同様に復号した辞書を1件ずつ返します。モデル全体の検証は行いません。主キーを内部で読み、指定した列だけを返します。

`fields` は重複のない空でない `list[str]` です。形式が不正な場合は `QueryValidationError`、未知の列は `FieldNotFoundError` になります。[同期・非同期の例](../guide/streaming.md)

### `get`
```python
def get(self, model: type[M], *filters: str, **kwargs: Any) -> Optional[M]
```
条件に一致する最初の1件を取得します。見つからない場合は `None` を返します。

### `update`
```python
def update(self, model: type[BaseModel], where: dict[str, Any], **fields: Any) -> int
```
条件（`where`）に一致するレコードを指定した値（`fields`）で更新します。

### `delete`
```python
def delete(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```
条件に一致するレコードを削除します。

---

## 検索と集計

### `search`
```python
def search(self, model: type[M], query: str, *, limit: Optional[int] = None) -> list[M]
```
FTS5を使用した全文検索を実行します。`Searchable` アノテーションが付いたフィールドが対象となります。

### `count`
```python
def count(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```
条件に一致するレコード数を返します。

### `exists`
```python
def exists(self, model: type[BaseModel], *filters: str, **kwargs: Any) -> bool
```
条件に一致するレコードが存在するかどうかを返します。

### `select`
```python
def select(self, model: type[BaseModel], fields: list[str], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[dict[str, Any]]
```
特定のフィールドのみを取得し、辞書のリストとして返します。

---

## メンテナンスと管理

### `rebuild_fts`
```python
def rebuild_fts(self, model: type[BaseModel]) -> None
```
全文検索（FTS5）インデックスを再構築します。

### `vacuum`
```python
def vacuum(self) -> None
```
データベースの `VACUUM` を実行し、ファイルサイズを最適化します。

### `plan_migration`

`db.plan_migration(Model, fill=None)` はデータベースを変更せずに移行計画を返します。`plan.sql` で SQL を確認できます。

### `migrate`

`db.migrate(Model, backup=True)` は変更前にバックアップを作成して移行します。列の削除などには `allow_destructive=True` が必要です。実行後に `register()` してください。[移行の制約と手順](../guide/error_handling.md)

### `atomic`

同期版の `with db.atomic():`、非同期版の `async with db.atomic():` で複数の操作をまとめます。入れ子は SAVEPOINT を使います。[トランザクション](../guide/transactions.md)

### `execute_raw`

`db.execute_raw(sql, params)` は指定した SQL を実行します。値はプレースホルダを使って渡してください。モデル用の列名の修飾や復号は行いません。

### `close`
```python
def close(self) -> None
```
データベース接続を閉じます。

### `backend`

`db.backend` は使用中のバックエンド名（`"apsw"` または `"sqlite3"`）を返すプロパティです。トランザクションは [`atomic()`](../guide/transactions.md) で管理します。

### `registered_models`

`db.registered_models()` は登録中のモデル名を `list[str]` で返します。
