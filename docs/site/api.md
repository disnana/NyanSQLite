---
outline: [2, 3]
---

# NyanSQLite API リファレンス

PydanticネイティブなSQLiteラッパー NyanSQLite クラスのドキュメントです。

## NyanSQLite

```python
class NyanSQLite(path: str = ':memory:', wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None)
```

- `path` (str): データベースファイルのパス。デフォルトはメモリ内データベース (`:memory:`)。
- `wal` (bool): WAL (Write-Ahead Logging) モードを有効にするかどうか。デフォルトは `True`。
- `strict_deserialization` は不正な JSON・日時の復号失敗時に `True` で `ValueError` が発生し、既定の `False` では警告と元の値を返します。その後の [モデル検証](./validation) で例外になる場合もあります。
- `statement_cache_size` には SQL 文のキャッシュ件数を0以上の整数で指定します。`0` で無効、`None` でバックエンドの既定値を使います。

## NyanSQLiteAIO

```python
class NyanSQLiteAIO(path: str = ':memory:', wal: bool = True, strict_deserialization: bool = False, statement_cache_size: Optional[int] = None)
```

`NyanSQLiteAIO` は同じオプションを受け取ります。[非同期操作](./async) と [ストリームの使い分け](./streaming) を参照してください。

以下の署名は同期版です。非同期版では通常の読み書きと `close()` に `await` を付けます。`stream_query()`、`stream_select()`、`atomic()` は `async with` で開きます。`registered_models()` と `db.backend` はそのまま参照できます。

`db.backend` は使用中のバックエンド名（`"apsw"` または `"sqlite3"`）を返すプロパティです。トランザクションは [`atomic()`](./transactions) で管理します。

---

## コアメソッド

### `register`

```python
def register(model: type[BaseModel], *, on_mismatch: str = 'error', allow_destructive: bool = False, backup: bool | str | os.PathLike[str] | None = None, fill: Optional[Mapping[str, Any]] = None) -> None
```

Pydanticモデルを登録し、対応するテーブル、インデックス、FTS5仮想テーブルを自動的に作成します。

既定ではスキーマが異なると `SchemaMismatchError` になります。登録後に別接続で列を変更すると、1.3.0rc1 以降の生成 SQL は通常の列が消えていれば参照時にバックエンドの例外を返します。[再登録と移行手順](./error_handling)

---

### `close`

```python
def close() -> None
```

基盤となるデータベース接続を閉じます。

---

### `registered_models`

```python
def registered_models() -> list[str]
```

登録されているすべてのモデル名を取得します。

#### 戻り値

**Type:** `list[str]`

list[str]: モデル名のリスト。

---

## CRUD操作

### `insert`

```python
def insert(obj: M) -> M
```

Pydanticモデルのインスタンスをデータベースに挿入します。
Pydanticによる検証後、INSERTします。オブジェクトは変更されずに返されます。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `obj` | `M` | 挿入するモデルのインスタンス。 |

#### 戻り値

**Type:** `M`

M: 挿入されたオブジェクト（変更なし）。

::: warning 例外
- ModelNotRegisteredError: モデルが登録されていない場合に発生します。
:::

---

### `insert_many`

```python
def insert_many(objs: list[M]) -> int
```

複数のモデルインスタンスを1つのトランザクションで一括挿入します。

executemany() で各行を順次シリアライズし、1つのトランザクションで挿入します。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `objs` | `list[M]` | 挿入するモデルインスタンスのリスト。 |

#### 戻り値

**Type:** `int`

int: 挿入された行数。

::: warning 例外
- ModelNotRegisteredError: モデルが登録されていない場合に発生します。
:::

---

### `update`

```python
def update(model: type[BaseModel], where: dict[str, Any], **fields: Any) -> int
```

指定されたフィールドのみを更新する部分更新を行います。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | 更新対象のモデルクラス。 |
| `where` | `dict[str, Any]` | 更新対象の行を特定する一致条件（例: `{"id": 1}`）。 |
| `fields` |  | 更新する `フィールド名=新しい値` のペア。 |

#### 戻り値

**Type:** `int`

int: 更新された行数。

::: warning 例外
- ModelNotRegisteredError: モデルが登録されていない場合に発生します。
- FieldNotFoundError: 指定されたフィールドがモデルに存在しない場合に発生します。
:::

::: tip 使用例
```python
db.update(User, where={"id": 1}, age=26, bio="updated")
```
:::

---

### `delete`

```python
def delete(model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```

フィルタ条件に一致するすべての行を削除します。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | 削除対象のモデルクラス。 |
| `filters` | `str` | 文字列形式のフィルタ条件（例: `"age > 50"`）。 |
| `kwargs` |  | キーワード形式のフィルタ条件（例: `id=42`）。 |

#### 戻り値

**Type:** `int`

int: 削除された行数。

::: tip 使用例
```python
db.delete(User, id=42)
db.delete(User, "age > 50")
db.delete(Session, user_id=1, active=True)
```
:::

---

## クエリ & 検索

### `get`

```python
def get(model: type[M], *filters: str, **kwargs: Any) -> Optional[M]
```

条件に一致する最初の行をPydanticモデルとして取得します。一致しない場合は `None` を返します。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[M]` | 取得対象のモデルクラス。 |
| `filters` | `str` | 文字列形式のフィルタ条件。 |
| `kwargs` |  | キーワード形式のフィルタ条件。 |

#### 戻り値

**Type:** `Optional[M]`

Optional[M]: 取得されたモデルインスタンス、または None。

::: tip 使用例
```python
user = db.get(User, id=1)
user = db.get(User, "age > 30", name="Alice")
user = db.get(User, email="taro@example.com")
```
:::

---

### `stream_query`

```python
db.stream_query(model, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1（リリース候補）** で追加。`with` で開くと、`query()` と同じフィルタで絞り込んだ検証済みモデルを反復できます。`NyanSQLiteAIO` は `async with` と `async for` を使います。反復はブロックを開いたスレッドまたはタスク内で行ってください。

- 単一の整数主キーを持つ登録済みモデルが対象です。昇順が既定で、`desc=True` で降順になります。`order_by` と `offset` は使えません。
- `page_size` は1〜1,024の整数、`limit` は全体の上限（0以上の整数または `None`）です。どちらにも `bool` は使えません。`desc` は `bool` です。
- 最初の反復で主キー定義を確認し、全ページで同じスナップショットを保持します。`limit=0` では表を読みません。早期終了時もブロックを抜けて解放してください。`atomic()` 内では外側のトランザクションが続きます。

[実行例・検証エラー・WAL の注意点](./streaming)

---

### `stream_select`

```python
db.stream_select(model, fields, *filters, page_size=128, desc=False, limit=None, **kwargs)
```

**1.3.0rc1（リリース候補）** で追加。`stream_query()` と同じ読み取り条件とブロックの使い方で、`select()` と同様に復号した辞書を1件ずつ返します。モデル全体の検証は行いません。主キーを内部で読み、指定した列だけを返します。

`fields` は重複のない空でない `list[str]` です。形式が不正な場合は `QueryValidationError`、未知の列は `FieldNotFoundError` になります。[同期・非同期の例](./streaming)

---

### `query`

```python
def query(model: type[M], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[M]
```

フィルタリング、ソート、ページネーションを使用して行を検索します。

文字列フィルタおよび演算子サフィックス（`__gt`, `__like` など）をサポートしています。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[M]` | 検索対象のモデルクラス。 |
| `filters` | `str` | 文字列形式のフィルタ条件。 |
| `limit` | `Optional[int]` | 取得する最大行数。 |
| `offset` | `Optional[int]` | 取得を開始するオフセット行数。 |
| `order_by` | `Optional[str]` | ソートに使用するフィールド名。 |
| `desc` | `bool` | 降順でソートするかどうか。デフォルトは False（昇順）。 **kwargs (Any): キーワード形式のフィルタ条件。 |
| `kwargs` |  | キーワード形式のフィルタ条件。 |

#### 戻り値

**Type:** `list[M]`

list[M]: 取得されたモデルインスタンスのリスト。

::: tip 使用例
```python
db.query(User)                                  # 全ての行
db.query(User, age=25)                          # 完全一致
db.query(User, "age > 20", limit=10)            # 文字列フィルタ
db.query(User, age__gte=20, limit=10)           # 演算子サフィックス
db.query(User, order_by="name", desc=True)      # ソート
db.query(User, order_by="id", limit=20, offset=40)  # ページネーション
```
:::

---

### `select`

```python
def select(model: type[BaseModel], fields: list[str], *filters: str, limit: Optional[int] = None, offset: Optional[int] = None, order_by: Optional[str] = None, desc: bool = False, **kwargs: Any) -> list[dict[str, Any]]
```

特定のフィールドのみを辞書のリストとして取得します（部分読み込み）。

大きな行を持つテーブルで、未使用の列をロードするのを避けることができます。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | 取得対象のモデルクラス。 |
| `fields` | `list[str]` | 取得するフィールド名のリスト。 |
| `filters` | `str` | 文字列形式のフィルタ条件。 |
| `limit` | `Optional[int]` | 取得する最大行数。 |
| `offset` | `Optional[int]` | オフセット。 |
| `order_by` | `Optional[str]` | ソートに使用するフィールド名。 |
| `desc` | `bool` | 降順にするかどうか。 **kwargs (Any): キーワード形式のフィルタ条件。 |
| `kwargs` |  | キーワード形式のフィルタ条件。 |

#### 戻り値

**Type:** `list[dict[str, Any]]`

list[dict[str, Any]]: 指定されたフィールドを含む辞書のリスト。

::: tip 使用例
```python
db.select(Article, ["title", "views"], author="neko", order_by="views", desc=True)
db.select(Article, ["title"], "views > 100")
```
:::

---

### `search`

```python
def search(model: type[M], query: str, *, limit: Optional[int] = None) -> list[M]
```

すべての `Searchable[str]` フィールドに対して全文検索を実行します。

FTS5の `MATCH` を使用し、BM25アルゴリズムでランク付け（`ORDER BY rank`）されます。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[M]` | 検索対象のモデルクラス。 |
| `query` | `str` | FTS5検索クエリ文字列。 limit (Optional[int]): 取得する最大行数。 |
| `limit` | `Optional[int]` | 取得する最大行数。 |

#### 戻り値

**Type:** `list[M]`

list[M]: 検索結果に一致するモデルインスタンスのリスト（関連度順）。

::: warning 例外
- SearchNotEnabledError: モデルに `Searchable[str]` フィールドが定義されていない場合に発生します。
:::

::: tip 使用例
```python
    db.search(Article, "python sqlite")
    db.search(Article, "python sqlite", limit=5)
```

フィールドを限定した検索には FTS5 のカラム指定構文が使用できます:
```python
    db.search(Article, "title:python")
```
:::

---

### `count`

```python
def count(model: type[BaseModel], *filters: str, **kwargs: Any) -> int
```

フィルタ条件に一致する行数を返します。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | カウント対象のモデルクラス。 |
| `filters` | `str` | 文字列フィルタ。 |
| `kwargs` |  | キーワードフィルタ。 |

#### 戻り値

**Type:** `int`

int: 条件に一致した行数。

::: tip 使用例
```python
total  = db.count(User)
adults = db.count(User, "age >= 18")
adults = db.count(User, age__gte=18)
```
:::

---

### `exists`

```python
def exists(model: type[BaseModel], *filters: str, **kwargs: Any) -> bool
```

フィルタ条件に一致する行が少なくとも1つ存在するかどうかを返します。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | 確認対象のモデルクラス。 |
| `filters` | `str` | 文字列フィルタ。 |
| `kwargs` |  | キーワードフィルタ。 |

#### 戻り値

**Type:** `bool`

bool: 存在する場合は True、そうでない場合は False。

::: tip 使用例
```python
if db.exists(User, email="taro@example.com"):
    ...
```
:::

---

## メンテナンス

### `rebuild_fts`

```python
def rebuild_fts(model: type[BaseModel]) -> None
```

モデルの FTS5 インデックスを再構築します（大量のデータインポート後などに有用です）。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | インデックスを再構築するモデルクラス。 |

---

### `vacuum`

```python
def vacuum() -> None
```

データベースを VACUUM してディスク領域を解放します。

---

## 生のSQL実行

### `execute_raw`

```python
def execute_raw(sql: str, params: tuple = ()) -> list[dict[str, Any]]
```

任意のSQLを実行し、結果を辞書のリストとして返します。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `sql` | `str` | 実行するSQL文。 |
| `params` | `tuple` | SQL文に渡すパラメータ。 |

#### 戻り値

**Type:** `list[dict[str, Any]]`

list[dict[str, Any]]: 結果行のリスト（各行は辞書）。

::: tip 使用例
```python
db.execute_raw("SELECT count(*) AS n FROM user WHERE age > ?", (18,))
```
:::

---

## その他のメソッド

### `plan_migration`

```python
def plan_migration(model: type[BaseModel], *, fill: Optional[Mapping[str, Any]] = None) -> MigrationPlan
```

既存テーブルをモデルに合わせるための手順を、DBを変更せずに返します。

Return the steps needed to bring an existing table in line with ``model`` without
changing the database. Print the result or read ``plan.sql`` to review it.
``fill`` is the same mapping you would pass to ``migrate()``.

---

### `migrate`

```python
def migrate(model: type[BaseModel], *, allow_destructive: bool = False, dry_run: bool = False, backup: bool | str | os.PathLike[str] | None = None, fill: Optional[Mapping[str, Any]] = None) -> MigrationPlan
```

既存テーブルをモデルの定義に合わせます。実行後に ``register()`` を呼んでください。

カラム追加・カラム名の変更のようにデータを失わない変更は、そのまま実行されます。
カラム削除・型変更・NOT NULLの追加は ``allow_destructive=True`` が必要です。
すべての変更は1つのトランザクションで実行され、失敗すると元に戻ります。

型から推測できない部分は利用者が指定します。

* カラム名の変更: モデルに ``__nyan_renames__ = {"新しい名前": "古い名前"}`` を書く。
* 新しいカラムや型を変えるカラムの値: ``fill={"カラム名": 値 または 関数(row)}``。
  関数には既存の行(カラム名→保存されている値の辞書)が渡されます。

#### 引数名

| 引数名 | 型 | 説明 |
|---|---|---|
| `model` | `type[BaseModel]` | 合わせる先のPydanticモデル。 |
| `allow_destructive` | `bool` | データが変わる・失われる可能性のある変更を許可します。 |
| `dry_run` | `bool` | Trueの場合は計画だけを返し、DBは変更しません。 |
| `backup` | `bool \| str \| os.PathLike[str] \| None` | Trueで ``<DBファイル>.bak-<日時>`` に、文字列/パスでその場所に、 変更の前にDBをコピーします(``VACUUM INTO``)。既定は行いません。 |
| `fill` | `Optional[Mapping[str, Any]]` | 上記のとおり、カラムごとの値の指定。すでに移行済みのカラムは無視されるので、 起動時のコードに残しておいても再実行できます。 |

::: warning 例外
- MigrationError: 実行できない変更がある、許可が足りない、または途中で失敗した場合。
:::

---

### `atomic`

同期版の `with db.atomic():`、非同期版の `async with db.atomic():` で複数の操作をまとめます。入れ子は SAVEPOINT を使います。[トランザクション](./transactions)

---
