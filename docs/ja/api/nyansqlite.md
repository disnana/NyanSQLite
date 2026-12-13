# NyanSQLite API リファレンス

PydanticネイティブなSQLiteラッパー `NyanSQLite` クラスのドキュメントです。

## クラス: `NyanSQLite`

```python
class NyanSQLite:
    def __init__(self, path: str = ":memory:", wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None, busy_timeout_ms: Optional[int] = None, *, accelerator: Literal["python", "rust", "auto"] = "python") -> None: ...
```

### コンストラクタ

- `path` (str): データベースファイルのパス。デフォルトはメモリ内データベース (`:memory:`)。
- `wal` (bool): WAL (Write-Ahead Logging) モードを有効にするかどうか。デフォルトは `True`。
- `strict_deserialization` は不正な JSON・日時の復号失敗時に `True` で `ValueError` が発生し、既定の `False` では警告と元の値を返します。その後の [モデル検証](../guide/validation.md) で例外になる場合もあります。
- `statement_cache_size` には SQL 文のキャッシュ件数を0以上の整数で指定します。`0` で無効、`None` でバックエンドの既定値を使います。
- **RC3**の `busy_timeout_ms=None` は接続時にドライバー既定を維持します。`0`〜`2**31 - 1` の整数で SQLite のロック待ちをミリ秒指定し、`0` で待機を無効化します。`bool` は無効です。
- **開発版 2.0.0a1** では両クライアントで [`accelerator`](../guide/accelerator.md) をキーワード専用で指定できます。`"python"`（既定）は拡張を読み込まず、`"auto"` は拡張自体がないときだけ Python を選び、`"rust"` は拡張を必須とします。他の値は `ValueError` になります。拡張の読み込み失敗や互換性の問題は DB を開く前に `AcceleratorUnavailableError` になります。

### `NyanSQLiteAIO`

**RC3** では共通オプションに加え、キーワード専用の `max_pending_operations=None`（正の整数で受付枠を制限）と `admission_timeout=None`（上限設定時の待機秒数、`0` で満杯時に即時拒否）を受け取ります。値が不正な場合や、枠数を省いて待機秒数を指定した場合は `ValueError` になります。満杯時の即時拒否と受付期限切れは SQLite 実行前に `AdmissionTimeoutError` となります。接続の初期化は同期処理です。[非同期操作](../guide/async.md)・[RC3 の実行例](../guide/scale_options.md)

### `get_admission_stats`

**RC3・非同期クライアント専用**。`db.get_admission_stats()` は `await` なしで設定値、現在の `waiting`、`active` と累計の `admitted`、`timed_out`、`cancelled_waiting`、`cancelled_active` を辞書で返します。

---

## 主要メソッド

### `register`
```python
def register(self, model: type[BaseModel], *, on_mismatch="error", allow_destructive=False, backup=None, fill=None) -> None
```
Pydantic モデルを登録し、対応するテーブル、インデックス、FTS5 仮想テーブルを作成します。クラス名から表名を生成します。`__tablename__` で上書きできません。RC2 以降では登録時の自動移行と索引作成を一括で確定し、所有を確認できない FTS5 用の表や定義が違う同名索引がある場合は停止します。

既定ではスキーマが異なると `SchemaMismatchError` になります。登録後に別接続で列を変更すると、生成 SQL は通常の列が消えていれば参照時にバックエンドの例外を返します。[再登録と移行手順](../guide/error_handling.md)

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

### `select_as`

```python
db.select_as(model, result_model, *, fields=None, where=None, order_by=None, desc=False, limit=None, offset=None)
```

登録済みモデルから必要列を復号し、返却モデルで検証したリストを返します。返却モデルは登録不要。既定では文字列の検証用別名やフィールド名を使います。複雑な別名は `fields` に元の列名を指定します。失敗時は `ValidationError` の `loc` 先頭に結果の行番号が入ります。 [実行例と制約](../guide/read_options.md)

### `aggregate`

```python
db.aggregate(model, field, *, functions=("count", "sum", "min", "max"), where=None)
```

数値1列を SQL で集計し、指定した関数名と結果の辞書を返します。NULL を除き、対象の値がなければ count は 0、ほかは `None` です。型は `int` または `float` で、NULL 許容も指定できます。行ごとのモデル検証は行いません。 [実行例と制約](../guide/read_options.md)

### `get_many`

```python
db.get_many(model, keys, *, require_all=False, chunk_size=900)
```

主キーと同じ型の `int`、`str`、`bytes` の値をリストかタプルで渡します。1つのトランザクションで分割取得し、入力順のリストを返します。重複は同じモデルを共有し、欠損は `None`、`require_all=True` なら最初の欠損キーで `KeyError` です。文字列は完全一致です。 [実行例と制約](../guide/read_options.md)

### `stream_many`

```python
db.stream_many(model, keys, *, page_size=256, chunk_size=900, require_all=False)
```

**RC3**。`with` または `async with` で開き、同じスレッドまたはタスクで消費します。同期イテラブルから単一主キー（`int`、`str`、`bytes`）を 1〜1,024 件ずつ取り出し、単一スナップショットから入力順にモデルを返します。`chunk_size` は SQL ごとのキー数を制限する正の整数です。重複は同じページでモデルを共有し、欠損は `None` です。`require_all=True` なら欠損ページの先頭を返す前に `KeyError` が発生します。前のページの出力は残ります。[実行例](../guide/scale_options.md)

### `page_after`

```python
db.page_after(model, *, order_by, after=None, desc=False, limit=50, where=None, fields=None)
```

NULL を許さない整数または文字列の列をリストかタプルで指定し、末尾を整数主キーにします。返り値は `(rows, next_after)`。上限は 1〜1,024 行で、`fields` 指定時は辞書、既定ではモデルです。次の位置が `None` なら終了し、タプルなら同じ条件で `after` に渡します。 [実行例と制約](../guide/read_options.md)

### `stream_query`

```python
db.stream_query(model, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

`with` で開くと、`query()` と同じフィルタで絞り込んだ検証済みモデルを反復できます。`NyanSQLiteAIO` は `async with` と `async for` を使います。反復はブロックを開いたスレッドまたはタスク内で行ってください。

オプションと同名の列には位置引数で辞書を渡します。例は `db.stream_query(Item, {"page_size": 1}, page_size=128)` です。同一の条件キーの重複や継続分を含む SQL 変数上限の超過は `QueryValidationError` になります。

- 単一の整数主キーを持つ登録済みモデルが対象です。昇順が既定で、`desc=True` で降順になります。`order_by` と `offset` は使えません。
- `page_size` は1〜1,024の整数、`limit` は全体の上限（0以上の整数または `None`）です。どちらにも `bool` は使えません。`desc` は `bool` です。
- 最初の反復で主キー定義を確認し、全ページで同じスナップショットを保持します。`limit=0` では表を読みません。早期終了時もブロックを抜けて解放してください。`atomic()` 内では外側のトランザクションが続きます。

[実行例・検証エラー・WAL の注意点](../guide/streaming.md)

### `stream_select`

```python
db.stream_select(model, fields, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

`stream_query()` と同じ読み取り条件とブロックの使い方で、`select()` と同様に復号した辞書を1件ずつ返します。モデル全体の検証は行いません。主キーを内部で読み、指定した列だけを返します。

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
条件（`where`）に一致するレコードの指定列（`fields`）を検証後の値に更新します。行ごとに保存すべき値が変わる場合は `QueryValidationError` となり、更新されません。[入力検証](../guide/validation.md)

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
指定した列だけを復号し、辞書のリストとして返します。空リストは `QueryValidationError`、重複した列は辞書の1キーになります。`stream_select()` は重複を拒否します。非同期版はコルーチンの実行開始後、最初の待機前に列リストをコピーします。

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

### `get_storage_stats`

**RC3**。`db.get_storage_stats()`（非同期版は `await db.get_storage_stats()`）は `main` DB の `page_size`、`page_count`、`freelist_count`、`logical_bytes`、`reusable_bytes`、`journal_mode` とファイル情報 `database_bytes`、`wal_bytes`、`shm_bytes`、`filesystem_free_bytes` を辞書で返します。読み取り専用の概算です。メモリ DB ではファイル情報は `None` です。ファイル情報の取得失敗は項目ごとに `None`、存在しない WAL・SHM は `0` です。[移行前の確認](../guide/scale_options.md)

### `plan_migration`

`db.plan_migration(Model, fill=None)` はデータベースを変更せずに移行計画を返します。`plan.blocked` に停止理由、`plan.has_destructive` に許可が必要な変更の有無が入ります。`plan.sql` に Python でのコピーや検証は含まれません。

**RC3**の `MigrationPlan.requires_rebuild` は手順に `rebuild_table` または `rebuild_fts` があれば `True` です。

### `migrate`

`db.migrate(Model, backup=True)` は変更前にバックアップを作成して移行します。列の削除などには `allow_destructive=True` が必要です。再構築時は定義が一致するモデル索引を復元します。新しい索引を作成するため実行後に `register()` してください。[移行の制約と手順](../guide/error_handling.md)

### `atomic`

同期版の `with db.atomic():`、非同期版の `async with db.atomic():` で複数の操作をまとめます。入れ子は SAVEPOINT を使います。[トランザクション](../guide/transactions.md)

### `execute_raw`

`db.execute_raw(sql, params)` は指定した SQL を実行します。値はプレースホルダを使って渡してください。モデル用の列名の修飾や復号は行いません。

### `close`
```python
def close(self) -> None
```
データベース接続を閉じます。RC3 の非同期版では `atomic()` やストリームを抜けてから `await db.close()` を呼びます。所有タスクがブロック内で呼ぶと `RuntimeError` になります。[終了時の扱い](../guide/async.md)

### `backend`

`db.backend` は使用中のバックエンド名（`"apsw"` または `"sqlite3"`）を返すプロパティです。トランザクションは [`atomic()`](../guide/transactions.md) で管理します。

### `accelerator`

開発版の `db.accelerator` は選択された実装名（`"python"` または `"rust"`）です。`db.backend` は引き続き SQLite ドライバー名です。

### `accelerator_info`

開発版の `db.accelerator_info` は変更不可の `AcceleratorInfo` です。`requested` は要求したモード、`active` は選択された実装、`version` は拡張のバージョン（Python の場合は `None`）です。`reason` は明示指定なら `"explicit"`、自動選択なら拡張の有無に応じて `"available"` または `"not-installed"` です。非同期版でも `await` は不要です。

### `registered_models`

`db.registered_models()` は登録中のモデル名を `list[str]` で返します。
