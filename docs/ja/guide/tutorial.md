# NyanSQLite チュートリアル

基礎から応用まで、NyanSQLiteを段階的に学ぶガイドです。

## 前提条件

- Python 3.9以上
- Pydanticの基本的な理解
- SQLiteの知識があると役立ちますが、必須ではありません

## インストール

安定版を新しい仮想環境にインストールする場合は、以下を実行します。

```bash
python -m pip install nyansqlite
```

以下のコードを上から順に実行してください。データベースはメモリ内に作るため、繰り返し実行できます。ストリーミング例も試す場合は、別の仮想環境に RC2 をインストールしてください。公開前は RC2 ソース直下で `python -m pip install .`、PyPI 公開後は `python -m pip install "nyansqlite==1.3.0rc2"` を使います。

## レッスン1: 最初のデータベース

NyanSQLiteはPydanticモデルをスキーマとして使用します。

### モデルの定義と登録

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite

# 1. モデル（スキーマ）を定義
class User(BaseModel):
    id: int
    name: str
    email: str
    age: int = 0

# 2. データベースを初期化
db = NyanSQLite(":memory:")

# 3. モデルを登録（テーブルが自動作成されます）
db.register(User)

# 4. データを挿入
user = User(id=1, name="Alice", email="alice@example.com", age=35)
db.insert(user)

# 5. データを取得
retrieved = db.get(User, id=1)
print(retrieved.name)  # Alice

# 終了時にクローズ
db.close()
```

### コンテキストマネージャの使用

```python
with NyanSQLite(":memory:") as db:
    db.register(User)
    assert db.count(User) == 0
# 自動的にクローズされます
```

## レッスン2: インデックスと全文検索

NyanSQLiteの強力な機能であるインデックスと全文検索（FTS5）を活用しましょう。

```python
from nyansqlite import NyanSQLite, Indexed, Searchable

class Article(BaseModel):
    id: int
    author: Indexed[str]         # B-treeインデックスが作成されます
    title: Searchable[str]       # 全文検索対象
    body: Searchable[str]        # 全文検索対象
    category: str = "general"

db = NyanSQLite(":memory:")
db.register(Article)
db.register(User)
db.insert(user)

# データ挿入
db.insert(Article(id=1, author="neko", title="SQLite 入門", body="NyanSQLiteは便利です。"))

# インデックスを利用した高速クエリ
articles = db.query(Article, author="neko")

# 全文検索
results = db.search(Article, "SQLite")
for hit in results:
    print(hit.title)
```

## レッスン3: Djangoライクなクエリ

複雑な検索もSQLを書かずに実現できます。

```python
# 比較演算子
# __gt (>), __gte (>=), __lt (<), __lte (<=), __ne (!=)
old_users = db.query(User, age__gt=30)

# IN句
selected = db.query(User, id__in=[1, 2, 3])

# LIKE検索
search = db.query(User, name__like="Ali%")

# NULLチェック
null_emails = db.query(User, email__is_null=True)

# 順序指定と制限
recent = db.query(User, order_by="id", desc=True, limit=5)
```

## レッスン4: 一括処理（パフォーマンス）

大量のデータを扱う場合は `insert_many` を使用します。

```python
users = [User(id=i, name=f"User{i}", email=f"user{i}@example.com") for i in range(2, 1002)]

# 一つのトランザクションで挿入
db.insert_many(users)
assert db.count(User) == 1001
```

**1.3.0rc2 を使う場合**　メールアドレスだけを辞書で取り出し、件数を確認できます。`page_size` は一度に読む行数、`limit` は全体の上限です。

```python
with db.stream_select(User, ["email"], page_size=64, limit=100) as rows:
    assert sum(1 for row in rows if row["email"]) == 100
```

## レッスン5: メンテナンス

```python
# データベースの最適化（ファイルサイズの縮小）
db.vacuum()

# 全文検索インデックスの再構築
db.rebuild_fts(Article)

# 存在確認
if db.exists(User, id=1):
    print("User exists")
db.close()
```

## 次のステップ

- [大量の行を読み取る](streaming.md) — `stream_query()` / `stream_select()`
- 詳細なバリデーションについては [validation.md](validation.md) を参照
- パフォーマンスの詳細は [performance.md](performance.md) を参照
- APIの全容は [APIリファレンス](../api/nyansqlite.md) を参照
