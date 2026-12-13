# NyanSQLite ベストプラクティス

先に結果の形、検証範囲、読み取り時点を決めてから、同じ条件で実装を比較します。

## 速度と引き換えに省く処理を確認する

| 用途 | 最初に試す方法 | 切り替えの目安 |
| --- | --- | --- |
| API の一覧に数列だけを返す | `select()` で辞書にする | 型や別名を保証するなら RC2 の `select_as()`。行全体の制約が必要なら `query()` |
| レポート用の金額 | RC2 の `aggregate()` で必要な関数だけ選ぶ | 値が未確定の行を数えるなら `count()`。モデルで値を補正するなら検証後に集計 |
| 関連データの読み込み | 条件付きの一覧は `query(..., id__in=ids)` | 入力 ID ごとの順序と欠損が必要なら RC2 の `get_many()`。重複は同じモデルを共有 |
| 大量の ID から明細を取得 | RC3 の [`stream_many()`](./scale_options) で指定順に処理 | 同じページの重複だけが同じモデルを共有。欠損時に全件の出力を止めたい場合は `get_many(require_all=True)` を検討 |
| 最新順の履歴 | RC2 の `page_after()` で時刻と整数主キーを一緒に指定 | 更新が混ざっては困る一括出力は短時間のスナップショットを検討 |

[同期・非同期の実行例とオプション](./read_options)。導入時は件数、行幅、索引、重複率を本番に近づけ、保存処理を含めた時間とピークメモリを比較してください。

## パフォーマンス最適化

### 一括挿入には `insert_many` を使用する

1件なら `insert()`、登録済みの同じクラスの検証済みモデルをまとめて保存するなら `db.insert_many(users)`（非同期版は `await db.insert_many(users)`）を使います。1回の呼び出しで1つのトランザクションにまとめ、挿入件数を返します。空リストは `0`、親クラスと子クラスを含む異なる型の混在は `TypeError` になります。入力リストが大きい場合はアプリ側で分割します。全バッチを一緒に取り消せるようにするには、外側に `atomic()` を置きます。

```python
# 下の User を登録した同期接続で実行
users = [User(id=i, username=f"User{i}") for i in range(1000)]
written = db.insert_many(users)
assert written == len(users)
```

**RC3 収録外の 1.x 向け試作**　`int` や `str` などの対応する型で全列を直接取得できる場合、列と変換関数を呼び出しごとに一度だけ組み合わせ、入力順に1行ずつ SQLite に渡します。非同期版では変換と書き込みをワーカーで実行します。

独自のシリアライザー、フィールド除外、`serialize_by_alias=True` などを使うモデルは引き続き `model_dump()` を経由します。行ごとに出力列が異なる場合も入力順を保ち、変換エラーや制約違反があればその一括挿入を取り消します。処理方法は自動で選ばれます。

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

全件を同じ時点で処理する場合は、[ストリーミング](./streaming) を使えます。行全体の検証が必要なら `stream_query()`、大きな列を除いた辞書で処理できるなら `stream_select()` を選びます。少ない件数を一度だけ表示する場合は `query()` や `select()` に `limit` を指定すると、トランザクションを短く保てます。

## セキュリティ

### 自動的なパラメータ化

`query()`、`get()`、`delete()` にはキーワード引数で条件値を渡します。`execute_raw()` では SQL の値を `?` で表し、別引数で渡してください。

### データの整合性

Pydantic でのモデル生成時に `Field` などで入力値を検証します。作成後に値を書き換える場合は `ConfigDict(validate_assignment=True)` も検討してください。

## 運用・メンテナンス

### 空き領域が大きい場合の `vacuum`

削除した領域は次の書き込みで再利用されます。ファイルを縮小したい場合は空きページと作業用ディスク容量を確認し、トランザクションを閉じて保守時間に `db.vacuum()` を実行します。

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
5. ✅ 空き容量と停止時間を見て `vacuum` の要否を決定。
