# NyanSQLite ベストプラクティス

本番環境でNyanSQLiteを効果的に使用するための包括的なガイドです。

## パフォーマンス最適化

### 一括挿入には `insert_many` を使用する

同じモデル型のリストは `insert_many()` で一つのトランザクションにまとめると、1件ごとのコミットを省けます。入力リストが大きい場合はアプリ側で分割します。全バッチを一緒に取り消せるようにするには、外側に `atomic()` を置きます。

```python
# ✅ ベストプラクティス: 一括挿入
users = [User(id=i, username=f"User{i}") for i in range(1000)]
db.insert_many(users)
```

### インデックスの活用

頻繁に少数の行へ絞り込む列には `Indexed[T]` で B-tree 索引を作れます。読み取り時間と併せて、更新時間とファイル容量も測ってください。

```python
class User(BaseModel):
    id: int
    username: Indexed[str]
```

### 全文検索の適切な使用

単語やフレーズを検索する場合は `Searchable[str]` で FTS5 索引を作れます。`LIKE` の部分一致とは検索対象が異なるため、実際の言語と入力例で結果を確認してください。

```python
class Article(BaseModel):
    title: Searchable[str]
    body: Searchable[str]
```

### 必要な列だけ取得する

モデル全体が不要な一覧画面では `select()` で列を絞ってください。JSON列の復元とPydanticモデル生成を省けます。

```python
summaries = db.select(Article, ["title"], limit=20)
```

### 非同期の細かな読み取りをまとめる

1件ずつ多数の `get()` を待つ場合は、可能なら `__in` でまとめて取得してください。大量のIDはSQLiteの変数数制限を超えないよう分割します。

```python
async def load_users(db, user_ids):
    return await db.query(User, id__in=user_ids)
```

### 深いページは続き位置から取得する

大きい `offset` は前の行を読み飛ばすため遅くなります。一意な主キー順の一覧なら、前ページ最後のIDを使います。

```python
first_page = db.query(User, order_by="id", limit=20)
next_page = (
    db.query(User, id__gt=first_page[-1].id, order_by="id", limit=20)
    if first_page else []
)
```

### 検証の範囲と読み取り時点を選ぶ

全件を同じ時点で処理する場合は、1.3.0rc1（リリース候補）の [ストリーミング](./streaming) を使えます。行全体の検証が必要なら `stream_query()`、大きな列を除いた辞書で処理できるなら `stream_select()` を選びます。少ない件数を一度だけ表示する場合は `query()` や `select()` に `limit` を指定すると、トランザクションを短く保てます。

## セキュリティ

### 自動的なパラメータ化

`query()`、`get()`、`delete()` にはキーワード引数で条件値を渡します。`execute_raw()` では SQL の値を `?` で表し、別引数で渡してください。

### データの整合性

Pydantic でのモデル生成時に `Field` などで入力値を検証します。作成後に値を書き換える場合は `ConfigDict(validate_assignment=True)` も検討してください。

## 運用・メンテナンス

### 定期的な `vacuum`

データの削除を繰り返すと、SQLiteのデータベースファイル内に空き領域（断片化）が生じます。定期的に `db.vacuum()` を実行して、ファイルを最適化しサイズを縮小してください。

### バックアップ

SQLiteの `VACUUM INTO` で、コミット済みデータの一貫したコピーを作成できます。出力先ファイルは存在しない必要があり、トランザクションの外で実行してください。

```python
db.execute_raw("VACUUM INTO ?", ("backup.db",))
```

## デザインパターン

### モデルの共通化

複数のアプリケーションで同じデータベースを共有する場合、モデル定義を独立したモジュールにまとめ、それを各アプリケーションからインポートするようにしてください。

### コンテキストマネージャの使用

常に `with` 文を使用して NyanSQLite を初期化し、リソースが確実に解放されるようにしてください。

```python
with NyanSQLite("app.db") as db:
    db.register(MyModel)
    # ... 操作
```

## まとめ

1. ✅ 大量データの挿入には `insert_many` を使用。
2. ✅ 検索頻度の高いフィールドには `Indexed` を指定。
3. ✅ テキスト検索には `Searchable` (FTS5) を活用。
4. ✅ 常にコンテキストマネージャでリソース管理。
5. ✅ 定期的に `vacuum` でデータベースを最適化。
