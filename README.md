# NyanSQLite

[![PyPI version](https://img.shields.io/pypi/v/nyansqlite.svg)](https://pypi.org/project/nyansqlite/)
[![Python versions](https://img.shields.io/pypi/pyversions/nyansqlite.svg)](https://pypi.org/project/nyansqlite/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![PyPI Downloads](https://static.pepy.tech/personalized-badge/nyansqlite?period=total&units=INTERNATIONAL_SYSTEM&left_color=BLACK&right_color=BLUE&left_text=downloads)](https://pepy.tech/projects/nyansqlite)
[![Tests](https://github.com/disnana/nyansqlite/actions/workflows/ci.yml/badge.svg)](https://github.com/disnana/nyansqlite/actions/workflows/ci.yml)

**Pythonic SQLite with Pydantic models, Django-like queries, and FTS5 full-text search.**

[English](#english) | [日本語](#日本語)

---

## 日本語

NyanSQLiteは、Pydanticモデルをそのままデータベーススキーマとして利用できる、型安全で高性能なSQLiteラッパーです。  
複雑なSQLを書くことなく、Pythonの型ヒントと直感的なクエリでデータを管理できます。

### 🚀 主な特徴

| 機能 | 説明 |
|-----|------|
| **Pydanticベースのスキーマ** | 型ヒントで自動バリデーション、JSON変換も透過的 |
| **Djangoライクなクエリ** | `__gte`, `__in`, `__like` など直感的なフィルタリング |
| **FTS5全文検索** | テキストデータから高速に検索結果を取得 |
| **自動インデックス管理** | `Indexed[T]` アノテーションで B-tree インデックスを自動構築 |
| **複雑な型を透過的に処理** | dict や list を JSON で保存、自動で Python オブジェクトに戻す |
| **パフォーマンス最適化** | WAL モード、バッチ処理による高速化 |

### 2.0.0a1 開発版の Rust アクセラレーター（未公開）

追加の比較試験用に、[1.x の一括挿入の試作](https://github.com/disnana/NyanSQLite/pull/27)を含むドラフトに任意の Rust 拡張を追加しました。`1.3.0rc3` と 1.x の試作では `accelerator` 引数は使えません。

対象は `get_many()` と `stream_many()` の主キー処理、`insert_many()` の行生成、複数行の読み取りで列を対応付けて Pydantic Core の検証を呼び出す処理です。対象のモデルや件数には条件があります。Python のオブジェクトや変換関数を使う処理には引き続き GIL が必要です。

`NyanSQLite` と `NyanSQLiteAIO` は既定の `accelerator="python"` で拡張を読み込みません。`"auto"` は拡張自体がない場合だけ Python を選び、`"rust"` は拡張を必須にします。既存の SQLite ファイルを使えます。[ソースからの導入・対象の処理・動作確認](docs/ja/guide/accelerator.md)

### 1.3.0rc3 の変更点（リリース候補、未公開、2026-12-13）

RC2 からの変更をまとめました。既定値は変わりません。[実行例と使い分け](docs/ja/guide/scale_options.md) · [変更履歴](CHANGELOG.md#更新履歴)

| 用途 | API と設定 |
| --- | --- |
| 大量のキーを入力順に処理 | `stream_many(Model, keys, page_size=256, chunk_size=900, require_all=False)` を `with` または `async with` で開く |
| 短いロック競合を待つ | 両クライアントの [`busy_timeout_ms`](docs/ja/guide/transactions.md) はミリ秒単位。`None` はドライバー既定、`0` は待機なし |
| 非同期 API の混雑を制御 | `max_pending_operations` で受付枠、`admission_timeout` で待機秒数を指定。`0` 秒なら満杯時に即時拒否。`AdmissionTimeoutError` を処理し `get_admission_stats()` で監視 |
| 移行前に容量を確認 | `get_storage_stats()` と `plan_migration(Model).requires_rebuild` で再構築時の空きを検討 |

非同期版では、`atomic()` やストリームを開いたタスクがブロック内で `await db.close()` を呼ぶと `RuntimeError` になります。ブロックを抜けてから閉じてください。[受付制限とキャンセル](docs/ja/guide/async.md)

### 1.3.0rc2 の変更点（リリース候補、2026-12-13）

安定版 1.2.1 からの変更点をまとめました。

| 目的・変更 | API・オプション | 選び方・移行時の注意 |
| --- | --- | --- |
| 型付きの一覧 | [`select_as(Model, Result)`](docs/ja/guide/read_options.md) | 必要な列を読み、返却モデルを検証。別名・既定値に対応。 |
| 合計・最小・最大・件数 | `aggregate(Model, "price", functions=("sum", "count"))` | 数値1列を SQL で集計。NULL を除外。行数は `count()`。 |
| ID 順の明細 | `get_many(Model, keys, chunk_size=900)` | 入力順で重複も保持。欠損は `None`、`require_all=True` で `KeyError`。 |
| 一覧の次のページ | `page_after(Model, order_by=("at_us", "id"), limit=50)` | 末尾は整数主キー。次の位置を `after` へ渡す。ページごとに更新が見える場合がある。 |
| 予約名の列で絞る | `stream_query(Model, {"page_size": 1}, page_size=128)` | 条件を位置引数の辞書で渡し、ページ幅と区別する。 |
| 移行と登録 | [`plan_migration()`、`register()`](docs/ja/guide/error_handling.md) | 同名の別索引や所有を確認できない全文検索用テーブルがあれば停止。 |
| 型と更新 | [`Optional` 内の注釈、`update()`](docs/ja/guide/validation.md) | 既存 DB の列型と一意性を確認。検証で変換した指定列の値を保存。 |
| 全項目の検証 | [`stream_query()`](docs/ja/guide/streaming.md) | Pydantic モデルを1件ずつ受け取る。 |
| 指定列の出力 | [`stream_select()`](docs/ja/guide/streaming.md) | `fields` の列だけを辞書で取得。モデル全体の検証は省く。 |
| 共通の読み取り設定 | `page_size=128`、`desc=False`、`limit=None` | 1〜1,024行ずつ整数主キー順に取得。`desc=True` で降順、`limit` で総件数を指定。 |
| 列名の取り違えを防止 | [生成 SQL と FTS5](docs/ja/guide/error_handling.md) | 欠落列の参照は例外。辞書のキーや同名の検索列も区別。 |
| 例外処理 | [`NyanSQLiteError`](docs/ja/guide/exceptions.md) | `nyansqlite` から直接読み込み可能。従来の読み込みも有効。 |
| 追加依存 | `[speed]`、`[dev]`、`[all]` | 本体が使わない `orjson` を除外。直接使うアプリは依存に明示。 |

`stream_query()` と `stream_select()` には単一の整数主キーが必要です。少数の行や任意の並べ替えには従来の `query()` と `select()` が使えます。[変更履歴と移行時の注意](CHANGELOG.md#更新履歴)

### 📦 インストール

Python 3.9 以上で利用できます。新しい仮想環境で安定版をインストールすると `apsw>=3.40.0.0` と `pydantic>2.0.0` が入ります。

```bash
python -m pip install nyansqlite
```

未公開の **1.3.0rc3** を試すには、別の仮想環境を有効にし、RC3 のソース直下で実行します。

```bash
python -m pip install .
python -c "import nyansqlite; print(nyansqlite.__version__)"  # 1.3.0rc3
```

### ⚡ 5分クイックスタート

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite, Indexed, Searchable

# 1️⃣ スキーマ定義（型ヒント＋Pydantic）
class Article(BaseModel):
    id: int                      # idフィールドが自動的に主キーになる
    author: Indexed[str]         # インデックス付きカラム
    title: Searchable[str]       # 全文検索対象
    body: Searchable[str]        # 全文検索対象
    views: int = 0

# 2️⃣ DB初期化＆テーブル作成
db = NyanSQLite(":memory:")
db.register(Article)

# 3️⃣ データ挿入
db.insert(Article(
    id=1,
    author="neko",
    title="SQLite 入門",
    body="NyanSQLiteで簡単にデータ管理ができます。"
))

# 4️⃣ クエリ実行（Django風）
articles = db.query(Article, author="neko", views__gte=0, order_by="id", desc=True)

# 5️⃣ 全文検索（FTS5）
results = db.search(Article, "SQLite")
for hit in results:
    print(f"✨ {hit.title}")

db.close()
```

### 型付きの記事一覧と集計

RC2 以降ではクイックスタートの `db.close()` の直前に追加できます。ID とタイトルだけを検証し、本文の読み込みを省けます。

```python
class Card(BaseModel):
    id: int
    title: str

cards = db.select_as(Article, Card, where={"author": "neko"}, order_by="id")
stats = db.aggregate(Article, "views", functions=("sum",))
items = db.get_many(Article, [1, 9, 1])
page, cursor = db.page_after(Article, order_by=("views", "id"), desc=True, limit=20)
assert cards[0].title == "SQLite 入門" and stats["sum"] == 0
assert items[1] is None and items[0] is items[2]
```

[一括取得の欠損、集計の NULL、次ページと非同期の実行例](docs/ja/guide/read_options.md)

### 大量の行を読み取る

RC2 以降ではクイックスタートの `db.close()` の直前に次のコードを追加できます。1回の走査では全ページが同じスナップショットを共有します。

```python
with db.stream_query(Article, author="neko", page_size=128) as rows:
    for article in rows:
        print(article.title)

with db.stream_select(Article, ["title"], desc=True, limit=10) as rows:
    for row in rows:
        print(row["title"])
```

RC3 で外部から届いた ID を処理する場合は、同じ位置に次のコードを追加します。`stream_many()` は指定順に読み、重複した位置も返します。欠損した ID は `None` になります。

```python
keys = (key for key in (1, 9, 1))
with db.stream_many(Article, keys, page_size=2) as rows:
    for article in rows:
        print(article.id if article is not None else None)  # 1, None, 1
```

走査が終わったら、速やかにブロックを抜けてください。`NyanSQLiteAIO` では `async with` と `async for` を使います。

[同期・非同期の実行例と WAL の注意点](docs/ja/guide/streaming.md) · [API](docs/ja/api/nyansqlite.md) · [ベストプラクティス](docs/ja/guide/best_practices.md)

### ⚙️ コンストラクタオプション

RC3 では下の引数に `busy_timeout_ms=250` を追加すると、短いロック競合を最大約 250 ミリ秒待てます。指定を省くとドライバーの既定値が使われます。

```python
db = NyanSQLite(
    path=":memory:",              # DBファイルのパス（デフォルト：インメモリ）
    wal=True,                     # WALモード有効化（デフォルト：True）
    strict_deserialization=False,  # 不正な JSON・日時を例外にするか
    statement_cache_size=None,     # SQL 文のキャッシュ件数。None でバックエンドの既定値
)
```

### 🔍 クエリ演算子リファレンス

前の節で開いた `db` に、クイックスタートの `Article` を登録します。

```python
db.register(Article)

# 完全一致
db.query(Article, author="neko")

# 演算子フィルタ
db.query(Article,
    views__gt=10,           # >
    views__gte=10,          # >=
    views__lt=100,          # <
    views__lte=100,         # <=
    views__ne=50,           # !=
)

# LIKE フィルタ
db.query(Article,
    title__like="%Python%", # LIKE検索
)

# 単純な文字列フィルタも利用できます
# v1.1.4 以降、SQL注入を避けるため明示的な単純比較のみサポートします
db.query(Article, "views > 10")

# IN句
db.query(Article,
    id__in=[1, 2, 3],
)

# NULL チェック
db.query(Article,
    author__is_null=False,
)
db.close()
```

### 🎯 実装例：ゲームのプレイヤーシステム

```python
from datetime import datetime
from pydantic import BaseModel
from nyansqlite import Indexed, NyanSQLite

class Player(BaseModel):
    __nyan_primary_key__ = "player_id"
    player_id: int                    # 明示的に主キーとして扱う
    username: Indexed[str]            # ユーザー名でインデックス
    level: Indexed[int]               # レベルでインデックス
    score: int = 0
    created_at: datetime

db = NyanSQLite(":memory:")
db.register(Player)

# バッチ登録（大量データが高速）
players = [
    Player(player_id=i, username=f"player_{i}", level=i%50, created_at=datetime.now())
    for i in range(1, 1001)
]
db.insert_many(players)

# ランキング取得
top_players = db.query(Player, order_by="score", desc=True, limit=10)

# 条件付き検索＆更新
high_level = db.query(Player, level__gte=40, limit=100)
mid_level = db.query(Player, "level > 10", "level < 40") # 文字列形式のフィルタ
db.update(Player, where={"player_id": 1}, score=9999)

# 数を数える
player_count = db.count(Player)
active_count = db.count(Player, level__gte=30)
pro_count = db.count(Player, "level > 40")  # 文字列形式
db.close()
```

### 📊 パフォーマンス

同じモデルをまとめて挿入するときは、`insert_many()` が一つのトランザクションで処理します。入力のリスト自体が大きい場合はアプリで分割できます。外側に `atomic()` がなければ、後のバッチが失敗しても先にコミットしたバッチは残ります。

一覧には `select()`、全件出力には `stream_select()` で必要な列を指定します。件数だけなら `count()`、有無だけなら `exists()` が使えます。[時間とメモリの測り方](docs/ja/guide/performance.md)

### 🔒 同時実行とデータ検証

#### スレッドと接続

同期版は接続へのアクセスを `threading.RLock` で直列化します。ストリームは開いたスレッドで読み切り、走査中の書き込みには別の接続を使ってください。複数の操作をまとめるには [`atomic()`](docs/ja/guide/transactions.md) を使います。

#### 非同期サポート (`asyncio`)

`NyanSQLiteAIO` クラスを使用することで、非同期プログラミング（`asyncio`）をサポートします。接続の初期化は同期処理です。その後の SQLite 操作はワーカーで直列に実行し、行の変換はできるだけ接続ロックの外で行います。

```python
import asyncio
from nyansqlite import NyanSQLiteAIO, Indexed
from pydantic import BaseModel

class User(BaseModel):
    id: int
    name: Indexed[str]

async def main():
    # 1. 非同期コンテキストマネージャによる接続
    async with NyanSQLiteAIO(":memory:") as db:
        # 2. モデルの登録（初回のみテーブル作成）
        await db.register(User)

        # 3. 非同期挿入
        # 内部でスレッドセーフに実行されます
        await db.insert(User(id=1, name="alice"))

        # 4. 非同期クエリ
        # Django風のクエリも非同期で利用可能
        users = await db.query(User, name="alice")
        print(f"Found: {users[0].name}")

        # 5. 一括挿入も非同期
        await db.insert_many([
            User(id=i, name=f"user_{i}") for i in range(2, 5)
        ])

        # 6. 件数を取得
        count = await db.count(User)
        print(f"Total users: {count}")

asyncio.run(main())
```

#### 不正な JSON・日時の扱い

`strict_deserialization=False`（既定）では、復号に失敗した列は警告とともに元の値が返ります。`True` では `ValueError` になります。既定でも `query()` や `stream_query()` では続くモデル検証で `ValidationError` になることがあります。[読み取り時の検証](docs/ja/guide/validation.md)

#### クエリパラメータの検証

負の `limit` など、不正なページング指定は `QueryValidationError` になります。

```python
from nyansqlite import QueryValidationError

with NyanSQLite(":memory:") as db:
    db.register(Article)
    try:
        db.query(Article, limit=-1)
    except QueryValidationError as e:
        print(f"Invalid query parameter: {e}")
```

#### テーブル名衝突の検知

異なるモデルが同じテーブル名にマッピングされる場合、登録時に `TableNameCollisionError` が発生します：

```python
from nyansqlite import TableNameCollisionError

class UserAuth(BaseModel):
    id: int

class User_auth(BaseModel):  # UserAuth と同じ user_auth になる
    id: int

with NyanSQLite(":memory:") as db:
    db.register(UserAuth)
    try:
        db.register(User_auth)  # TableNameCollisionError が発生
    except TableNameCollisionError as e:
        print(f"Collision detected: {e}")
        # 解決策：モデル名を変更して衝突を避ける
```

### 🛠️ 高度な機能

#### 複合インデックス

```python
from datetime import datetime
from nyansqlite import CompositeIndex

class Order(BaseModel):
    __nyan_indexes__ = [
        CompositeIndex("user_id", "created_at"),
        CompositeIndex("product_id", "status", unique=True),
    ]
    id: int
    user_id: int
    product_id: int
    created_at: datetime
    status: str
```

#### 主キーのカスタマイズ

`id` フィールドは自動的に主キーとして扱われます。別名の主キーを使いたい場合は、`__nyan_primary_key__` を明示してください：

```python
class User(BaseModel):
    __nyan_primary_key__ = "user_id"
    user_id: int
    email: str
    name: str
```

#### コンテキストマネージャー

```python
with NyanSQLite(":memory:") as db:
    db.register(Article)
    db.insert(Article(id=1, author="neko", title="SQLite", body="Hello"))
    # 自動的にcloseされる
```

### 🔄 スキーマの移行

モデルにフィールドを足すと、`register()` は `SchemaMismatchError` で止まります。既存テーブルは自動では書き換えません。`migrate()` で明示的に合わせてください。

```python
with NyanSQLite(":memory:") as db:
    db.execute_raw("CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    db.execute_raw("INSERT INTO account (id, name) VALUES (?, ?)", (1, "Alice"))

    class Account(BaseModel):
        id: int
        name: str
        visits: int = 0

    print(db.plan_migration(Account))
    db.migrate(Account)
    db.register(Account)
    assert db.get(Account, id=1).visits == 0
```

型から読み取れない部分は自分で指定します。カラム名の変更はモデルの `__nyan_renames__ = {"新": "旧"}`、新しいカラムや型を変えるカラムの値は `fill={"列": 値または関数}` です。関数は変更前の行を辞書として受け取ります。`db.register(Account, on_mismatch="migrate")` なら登録時に自動で移行します。既定ではバックアップを取りません。ファイル DB で変更前のコピーを残すには `backup=True`、メモリ DB では `backup="before.db"` のように新しい保存先を指定します。

列の削除や型変更には、計画と復元手順を確認してから明示的に `allow_destructive=True` を指定します。各移行のスキーマ変更は一つのトランザクションで実行され、失敗すると元に戻ります。

**1.2.1 や RC1 から更新する場合**　既存 DB のコピーを使い、`plan.blocked`、`plan.has_destructive` と実際の表・主キー集合・値・索引を確認します。特に `Optional[UniqueIndexed[int]]` などの旧列が TEXT なら、同じモデルでも移行が必要な場合があります。旧版での移行による欠損や上書きは、更新だけでは復元されません。[移行前の点検](docs/ja/guide/error_handling.md)

**列の変更**　別接続の列変更で参照列が消えた場合、生成 SQL が列名を文字列として読み込む誤動作を防ぎます。SQLite の二重引用符付き文字列互換機能（DQS）が有効でも、欠落した通常列はバックエンドの例外、暗黙の行 ID と同じ名前の実列が消えた場合は `SchemaMismatchError` になります。走査を終えてモデルと実テーブルを照合し、新しい接続で再登録してください。[変更時の対処](docs/ja/guide/error_handling.md)

### 🧹 メンテナンス

クイックスタートの `db.close()` の直前に次の操作を試せます。

```python
# インデックスの再構築
db.rebuild_fts(Article)

# データベース最適化（ファイルサイズを縮小）
db.vacuum()

# 存在確認
if db.exists(Article, id=1):
    print("Found!")

# 部分取得（カラムを指定）
titles = db.select(Article, ["title", "author"], views__gte=100)
recent_titles = db.select(Article, ["title"], "views > 10", "id > 100")
```

### 型モデルのベストプラクティス

モデル生成後の代入時にも検証が必要な場合は `validate_assignment=True` を指定します。

```python
from pydantic import ConfigDict, Field

class Visit(BaseModel):
    model_config = ConfigDict(validate_assignment=True)
    id: int
    count: int = Field(ge=0)
```

---

## English

NyanSQLite is a type-safe, high-performance SQLite wrapper that transforms Pydantic models directly into database schemas. Write minimal SQL while leveraging the power of FTS5 full-text search and Django-inspired query syntax.

### 🚀 Features

| Feature | Benefit |
|---------|---------|
| **Pydantic Integration** | Type-safe validation and automatic JSON serialization |
| **Django-like Queries** | `__gte`, `__in`, `__like` and more—no SQL needed |
| **FTS5 Search** | Lightning-fast full-text search on `Searchable[str]` fields |
| **Auto-Indexing** | Create B-tree indexes with `Indexed[T]` annotations |
| **Complex Types** | Transparent handling of dict, list, and custom types |
| **Performance Optimized** | WAL mode, batch inserts, parameterized queries |

### Optional Rust accelerator in the unpublished 2.0.0a1 development build

This draft includes the [1.x bulk insert prototype](https://github.com/disnana/NyanSQLite/pull/27) and adds an optional Rust extension for further comparisons. Both `1.3.0rc3` and the 1.x prototype predate the `accelerator` argument.

The extension processes primary keys for `get_many()` and `stream_many()` and builds rows for eligible `insert_many()` batches. On eligible multi-row reads it maps columns to values and calls the existing Pydantic Core validator. Accessing Python objects and calling Python encoders still require the GIL.

`NyanSQLite` and `NyanSQLiteAIO` default to `accelerator="python"` and skip importing the extension. Use `"auto"` to fall back to Python only when the extension itself is missing, or `"rust"` to require it. Existing SQLite files work with all modes. See [installation, supported operations and examples](docs/en/guide/accelerator.md).

### Changes since RC2 in 1.3.0rc3 (unreleased candidate, 2026-12-13)

Existing settings keep their defaults. See the [examples and selection guide](docs/en/guide/scale_options.md) and [changelog](CHANGELOG.md).

| Task | API and options |
| --- | --- |
| Process a large key list in input order | Open `stream_many(Model, keys, page_size=256, chunk_size=900, require_all=False)` with `with` or `async with` |
| Wait for brief lock contention | Both clients take [`busy_timeout_ms`](docs/en/guide/transactions.md) in milliseconds. `None` keeps the driver default. Zero disables waiting. |
| Limit admissions to a busy async API | Set the slot limit with `max_pending_operations` and the wait in seconds with `admission_timeout`. Zero rejects immediately when full. Handle `AdmissionTimeoutError` and monitor `get_admission_stats()`. |
| Check space before migration | Use `get_storage_stats()` and `plan_migration(Model).requires_rebuild` to budget for rebuilds. |

With the async client, leave `atomic()` and streaming blocks before calling `await db.close()`. Calling it from the owning task inside the block raises `RuntimeError`. See [admission limits and cancellation](docs/en/guide/async.md).

### Changes since 1.2.1 in 1.3.0rc2 (release candidate, 2026-12-13)

| Task or change | API or option | What to choose or check |
| --- | --- | --- |
| Validate a summary | [`select_as(Model, Result)`](docs/en/guide/read_options.md) | Read only the needed columns and validate the result model, including aliases and defaults. |
| Compute totals, extrema and counts | `aggregate(Model, "price", functions=("sum", "count"))` | Aggregate one numeric column in SQL. NULL is ignored. Use `count()` for the row count. |
| Fetch details in input order | `get_many(Model, keys, chunk_size=900)` | Retain duplicates. Missing keys yield `None` or raise `KeyError` with `require_all=True`. |
| Request the next page | `page_after(Model, order_by=("at_us", "id"), limit=50)` | End with an integer primary key. Pass the next position as `after`. Updates can be visible between calls. |
| Filter on a reserved name | `stream_query(Model, {"page_size": 1}, page_size=128)` | Use a positional mapping to separate filters from paging options. |
| Migrate and register | [`plan_migration()` and `register()`](docs/en/guide/error_handling.md) | Stop on conflicting index definitions and unverified full-text table ownership. |
| Check types and updates | [Nested annotations and `update()`](docs/en/guide/validation.md) | Verify existing column types and uniqueness. Updates persist the validated values of the requested fields. |
| Validate complete records | [`stream_query()`](docs/en/guide/streaming.md) | Iterate over validated Pydantic models. |
| Export selected columns | [`stream_select()`](docs/en/guide/streaming.md) | Get dictionaries containing only `fields`, skipping whole-model validation. |
| Configure either stream | `page_size=128`, `desc=False`, `limit=None` | Fetch 1–1,024 rows per page in integer key order. Use `desc=True` to reverse and `limit` to cap the total. |
| Avoid column mix-ups | [Generated SQL and FTS5](docs/en/guide/error_handling.md) | Missing column references now fail. Dictionary keys and same-named search columns stay distinct. |
| Handle library errors | [`NyanSQLiteError`](docs/en/guide/exceptions.md) | Import directly from `nyansqlite`. The old import still works. |
| Optional dependencies | `[speed]`, `[dev]`, `[all]` | Removed unused `orjson`. Declare it yourself if your application imports it. |

`stream_query()` and `stream_select()` require a single integer primary key. Use `query()` or `select()` for short lists or custom ordering. See the [changelog and upgrade notes](CHANGELOG.md).

### 📦 Installation

Use Python 3.9 or later. In a fresh virtual environment, the following command installs the stable version with `apsw>=3.40.0.0` and `pydantic>2.0.0`.

```bash
python -m pip install nyansqlite
```

To try the **unreleased 1.3.0rc3 candidate**, activate a separate virtual environment and run these commands from the RC3 source directory.

```bash
python -m pip install .
python -c "import nyansqlite; print(nyansqlite.__version__)"  # 1.3.0rc3
```

### ⚡ Quick Start

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite, Indexed, Searchable

class Post(BaseModel):
    id: int
    title: Searchable[str]
    author: Indexed[str]
    views: int = 0

db = NyanSQLite(":memory:")
db.register(Post)

# Insert
db.insert(Post(id=1, title="Hello SQLite", author="neko"))

# Query
posts = db.query(Post, author="neko", views__gte=0)

# Full-text search
results = db.search(Post, "SQLite")

db.close()
```

### Typed cards and aggregates

With RC2 or later, add this before `db.close()` in the quick start. The result model validates only the fields used by a card.

```python
class Card(BaseModel):
    id: int
    title: str

cards = db.select_as(Post, Card, where={"author": "neko"}, order_by="id")
stats = db.aggregate(Post, "views", functions=("sum",))
items = db.get_many(Post, [1, 9, 1])
page, cursor = db.page_after(Post, order_by=("views", "id"), desc=True, limit=20)
assert cards[0].title == "Hello SQLite" and stats["sum"] == 0
assert items[1] is None and items[0] is items[2]
```

[Missing keys, NULL aggregates, pagination and async examples](docs/en/guide/read_options.md)

### Stream large result sets

With RC2 or later, insert these calls before `db.close()` in the quick start. Each stream reads one snapshot.

```python
with db.stream_query(Post, author="neko", page_size=128) as rows:
    for post in rows:
        print(post.title)

with db.stream_select(Post, ["title"], desc=True, limit=10) as rows:
    for row in rows:
        print(row["title"])
```

In RC3, insert the following example at the same point to read IDs in request order. `stream_many()` preserves duplicate positions and returns `None` for each missing ID.

```python
keys = (key for key in (1, 9, 1))
with db.stream_many(Post, keys, page_size=2) as rows:
    for post in rows:
        print(post.id if post is not None else None)  # 1, None, 1
```

Leave the block promptly to release the read. With `NyanSQLiteAIO`, use `async with` and `async for`.

[Sync and async examples and WAL considerations](docs/en/guide/streaming.md) · [API](docs/en/api/nyansqlite.md) · [Best practices](docs/en/guide/best_practices.md)

### 📚 API Reference

**Core Methods:**

- `register(model)` – Introspect model and create table
- `insert(obj)` – Insert a single record
- `insert_many(objs)` – Bulk insert with transaction
- `query(model, **kwargs)` – SELECT with filters, ordering, pagination
- `search(model, query, limit=None)` – FTS5 full-text search
- `get(model, **kwargs)` – Fetch one record or None
- `update(model, where, **fields)` – Partial UPDATE
- `delete(model, **kwargs)` – Conditional DELETE
- `count(model, **kwargs)` – COUNT rows matching condition
- `exists(model, **kwargs)` – Check if any row matches
- `select(model, fields, **kwargs)` – Fetch specific columns as dicts
- `select_as(model, result_model, ...)` – Validate a typed summary
- `aggregate(model, field, ...)` – Compute numeric statistics
- `get_many(model, keys, ...)` – Fetch models in primary key input order
- `stream_many(model, keys, ...)` – Read keys from an iterable in pages (RC3)
- `get_storage_stats()` – Inspect main database pages, files and available space (RC3)
- `page_after(model, order_by=..., ...)` – Continue from a tuple of stored values
- `vacuum()` – Optimize database file
- `close()` – Close connection

**Constructor Options:**

In RC3, add `busy_timeout_ms=250` to the arguments below to wait up to about 250 ms for brief lock conflicts. Omit it to keep the driver default.

```python
db = NyanSQLite(
    path=":memory:",              # Database file path (default: in-memory)
    wal=True,                     # Enable WAL mode (default: True)
    strict_deserialization=False,  # Raise on malformed JSON or dates when True
    statement_cache_size=None,     # Use the backend’s statement cache default
)
db.close()
```

### 📊 Performance

Use `insert_many()` to insert a list of one model type in a single transaction. Split large input lists in your application to limit memory. Without an enclosing `atomic()`, earlier committed batches survive a later batch failure.

Choose `select()` for a short list or `stream_select()` for a large export. Use `count()` for a count and `exists()` for a yes/no answer. See [measuring time and memory](docs/en/guide/performance.md).

### 🔒 Concurrency and validation

#### Threads and connections

The sync client serializes connection access with `threading.RLock`. Consume each stream on its opening thread. Use another connection for concurrent writes and [`atomic()`](docs/en/guide/transactions.md) to group operations.

#### Asynchronous Support (`asyncio`)

NyanSQLite provides `asyncio` support via the `NyanSQLiteAIO` class. The constructor opens the connection synchronously. Subsequent SQLite operations run serially in worker threads, with row parsing outside the connection lock whenever possible.

```python
import asyncio
from nyansqlite import NyanSQLiteAIO, Indexed
from pydantic import BaseModel

class User(BaseModel):
    id: int
    name: Indexed[str]

async def main():
    # 1. Connection via async context manager
    async with NyanSQLiteAIO(":memory:") as db:
        # 2. Register models
        await db.register(User)

        # 3. Async Insert
        await db.insert(User(id=1, name="alice"))

        # 4. Async Query
        # Django-like queries are fully supported
        users = await db.query(User, name="alice")
        print(f"Found: {users[0].name}")

        # 5. Bulk insert
        await db.insert_many([
            User(id=i, name=f"user_{i}") for i in range(2, 5)
        ])

        # 6. Check for a match
        exists = await db.exists(User, name="user_2")
        print(f"User 2 exists: {exists}")

asyncio.run(main())
```

#### Malformed JSON and dates

With `strict_deserialization=False` (default), the decoder warns and returns the raw value. With `True`, decoding failures raise `ValueError`. Even in the default mode, subsequent model validation in `query()` and `stream_query()` can raise `ValidationError`. See [validation on reads](docs/en/guide/validation.md).

#### Query Parameter Validation

Invalid pagination values such as a negative `limit` raise `QueryValidationError`.

```python
from nyansqlite import QueryValidationError

with NyanSQLite(":memory:") as db:
    db.register(Post)
    try:
        db.query(Post, limit=-1)
    except QueryValidationError as e:
        print(f"Invalid query parameter: {e}")
```

#### Table Name Collision Detection

If different models map to the same table name, `TableNameCollisionError` is raised at registration time:

```python
from nyansqlite import TableNameCollisionError

class UserAuth(BaseModel):
    id: int

class User_auth(BaseModel):  # Both normalize to 'user_auth'
    id: int

with NyanSQLite(":memory:") as db:
    db.register(UserAuth)
    try:
        db.register(User_auth)  # TableNameCollisionError
    except TableNameCollisionError as e:
        print(f"Table name collision: {e}")
```

### 🔄 Schema migration

By default, `register()` raises `SchemaMismatchError` when an existing table lacks a model field. Use `migrate()` to bring the table in line with the model.

```python
with NyanSQLite(":memory:") as db:
    db.execute_raw("CREATE TABLE account (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    db.execute_raw("INSERT INTO account (id, name) VALUES (?, ?)", (1, "Alice"))

    class Account(BaseModel):
        id: int
        name: str
        visits: int = 0

    print(db.plan_migration(Account))
    db.migrate(Account)
    db.register(Account)
    assert db.get(Account, id=1).visits == 0
```

Set `__nyan_renames__ = {"new": "old"}` on the model for renamed columns. Use `fill={"column": value_or_function}` for new or converted columns. Each function receives the original row as a dictionary. `db.register(Account, on_mismatch="migrate")` migrates during registration. Backups are off by default. Set `backup=True` for a file database or choose a new path such as `backup="before.db"` for an in-memory database.

Review the plan and verify your backup before opting into column drops or type changes with `allow_destructive=True`. Each migration applies schema changes in a single transaction and rolls back on failure.

**Upgrading from 1.2.1 or RC1**  Try a copy first. Review `plan.blocked` and `plan.has_destructive`, then compare actual tables, primary keys, values and indexes. Older columns such as `Optional[UniqueIndexed[int]]` may use TEXT and need migration even if you keep the same model. Upgrading cannot recover rows or values already lost during an earlier migration. See the [preflight checklist](docs/en/guide/error_handling.md).

**Column changes**  If another connection drops or renames a referenced ordinary column, generated SQL now surfaces a backend error even when SQLite accepts double-quoted string literals (DQS). Missing explicit row ID aliases raise `SchemaMismatchError`. Finish active reads, check the model against the table and register on a fresh connection. See [handling schema changes](docs/en/guide/error_handling.md).

### 🔗 Resources

- **Repository**: [github.com/disnana/nyansqlite](https://github.com/disnana/nyansqlite)
- **Issues**: [Report bugs](https://github.com/disnana/nyansqlite/issues)
- [Validation and decoding](docs/en/guide/validation.md) · [Library errors](docs/en/guide/exceptions.md)

---

## License

MIT License – see [LICENSE](LICENSE) for details.
