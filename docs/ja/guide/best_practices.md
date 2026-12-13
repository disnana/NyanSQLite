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

### 検証の範囲と読み取り時点を選ぶ

全件を同じ時点で処理する場合は、1.3.0rc1（リリース候補）の [ストリーミング](streaming.md) を使えます。行全体の検証が必要なら `stream_query()`、大きな列を除いた辞書で処理できるなら `stream_select()` を選びます。少ない件数を一度だけ表示する場合は `query()` や `select()` に `limit` を指定すると、トランザクションを短く保てます。

## セキュリティ

### 自動的なパラメータ化

`query()`、`get()`、`delete()` にはキーワード引数で条件値を渡します。`execute_raw()` では SQL の値を `?` で表し、別引数で渡してください。

### データの整合性

Pydantic でのモデル生成時に `Field` などで入力値を検証します。作成後に値を書き換える場合は `ConfigDict(validate_assignment=True)` も検討してください。

## 運用・メンテナンス

### 定期的な `vacuum`

データの削除を繰り返すと、SQLiteのデータベースファイル内に空き領域（断片化）が生じます。定期的に `db.vacuum()` を実行して、ファイルを最適化しサイズを縮小してください。

### バックアップ

SQLite の `VACUUM INTO` でコミット済みデータのコピーを作れます。走査とトランザクションを終えてから、新しい保存先を指定します。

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
