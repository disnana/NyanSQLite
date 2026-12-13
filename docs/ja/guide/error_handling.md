# エラーハンドリング

NyanSQLite 固有の例外は `NyanSQLiteError` を継承します。Pydantic の入力検証エラーは `pydantic.ValidationError`、SQLite 自体のエラーは使用中のバックエンドの例外として通知されます。

```python
from pydantic import BaseModel, ValidationError
from nyansqlite import NyanSQLite, QueryValidationError, SchemaMismatchError

class User(BaseModel):
    id: int
    age: int

with NyanSQLite("app.db") as db:
    try:
        db.register(User)
        db.update(User, where={"id": 1}, age="invalid")
    except SchemaMismatchError as exc:
        print(f"既存テーブルとモデルが一致しません: {exc}")
    except ValidationError as exc:
        print(f"更新値がモデルに適合しません: {exc}")
    except QueryValidationError as exc:
        print(f"検索条件が不正です: {exc}")
```

`register()` は既存テーブルの列、型、主キー、NULL 制約、全文検索対象列をモデルと照合します。既定では不一致がある場合に `SchemaMismatchError` を送出し、テーブルやFTS定義を自動変更しません。`db.plan_migration(Model)` で手順を確認し、`db.migrate(Model)` で移行してから再登録してください。詳しくは「スキーマの移行」を参照してください。

`update()` は通常のモデルでは更新フィールドの型・制約を検証します。独自のフィールド／モデルバリデータやモデル設定がある場合は、対象行をトランザクション内で検証してから更新します。検証に失敗すると書き込みは行われません。

`atomic()` ブロック内で例外が発生するとロールバックします。非同期版でも、キャンセルされた実行中の SQLite 呼び出しが終わるまで接続を保護します。

各例外の一覧は[例外クラス](exceptions.md)を参照してください。

## 登録後に参照列が消えたとき

**1.3.0.dev0（未リリース）** では、モデルから生成する SQL の列名にテーブル名を付けます。たとえば登録後に別接続で `title` が `subject` に変わったとします。SQLite で二重引用符付き文字列の互換機能（DQS）が有効だと、`SELECT "title" FROM "article"` が各行に文字列 `"title"` を返すことがありました。`SELECT "article"."title" FROM "article"` は欠落した列を参照すると失敗します。

- `query()`、`get()`、`search()`、`stream_query()` のモデル読み取り、`select()` と `stream_select()` の指定列、絞り込み、並べ替えなどが対象です。更新や削除の条件でも、消えた列を文字列と誤認しません。`execute_raw()` の SQL と SQLite の DQS 設定は変えません。
- 欠落した列への参照には `apsw.SQLError` または `sqlite3.OperationalError` が発生します。読み取り中のスナップショットがまだ旧スキーマなら、終了後の次の読み取りで判明する場合があります。ストリームの主キー定義が一致しないときは `SchemaMismatchError` です。
- モデルに `rowid`、`oid`、`_rowid_` という実列がある場合は、大文字小文字を問わず、暗黙の行 ID と取り違えないよう読み書き前に列の存在を確認します。該当する実列が消えている場合は `SchemaMismatchError` になります。
- 通常のモデルで参照しない列の変更は、ほかの列だけを選択するクエリでは検出できません。`strict_deserialization` は保存値の復号に対する設定です。

運用時は [読み取りブロック](streaming.md) を閉じ、別接続の移行が完了したことを確認してください。新しい接続で最新のモデルを `register()` し、`SchemaMismatchError` が出たら実テーブルとモデルのどちらを直すか判断します。値を引き継ぐ改名には下記の `__nyan_renames__` が使えます。

## スキーマの移行

モデルを変更したら、`register()` の前に `migrate()` で既存テーブルを合わせます。

```python
plan = db.plan_migration(User)   # DBは変更せず、手順だけを返す
print(plan)                      # 人が読める説明
print(plan.sql)                  # 実行されるSQL

db.migrate(User)                 # データを失わない変更だけなら、そのまま実行
db.register(User)
```

| 変更 | 扱い |
| --- | --- |
| カラムの追加(`Optional` または既定値あり) | そのまま実行(`ALTER TABLE ... ADD COLUMN`) |
| NOT NULL → NULL許可 | そのまま実行(テーブルを作り直す) |
| カラムの削除、型の変更、NULL許可 → NOT NULL | `allow_destructive=True` が必要 |
| 既存行がある表への、既定値なしの必須カラム追加 | `fill` を指定するか、既定値を付けるか `Optional` にする。いずれもなければ `MigrationError` |
| `Searchable` の変更 | 全文検索の表だけを作り直す。元データは変更しない |

削除・型変更の実行前に、必ず `plan_migration()` で変更対象と手順を確認し、バックアップから復元できることを確かめてください。具体例は次の節にあります。

- すべての変更は1つのトランザクションで実行され、失敗すると元に戻ります。`atomic()` の中で呼べば、外側の処理と一緒にロールバックします。
- テーブルの作り直しでは、新しいテーブルへ行をコピーし、型が合うことを確認してから入れ替えます。`"abc"` を整数カラムに移すような変換は `MigrationError` になり、元のテーブルは変わりません。
- 既定値は `default=` の値を使います。`default_factory` は行ごとに値が変わるため、既存行には使えません。
- 実行前にバックアップが必要な場合は `VACUUM INTO` を使ってください。
- 非同期版は `await db.migrate(...)` / `await db.plan_migration(...)` です。

### 推測できない変更を指定する

型から読み取れない変更は、利用者が書きます。

**カラム名の変更**は、モデルに `__nyan_renames__ = {"新しい名前": "古い名前"}` を書きます。指定がなければ、古いカラムの削除と新しいカラムの追加として扱われ、中身は引き継がれません。

```python
class User(BaseModel):
    __nyan_renames__ = {"email": "email_address"}
    id: int
    name: str
    email: str
```

**新しいカラムや型を変えるカラムの値**は、`fill=` で指定します。値そのものか、既存の行を受け取る関数を渡せます。関数に渡される行は、カラム名と保存されている値の辞書です。

ここでは改名例とは別に、ファイル上の `user` テーブルに `id: int`、`age: int`、`day: str` があるとします。`day` には `"2026/11/19"` のような日付が入っています。新しい接続で、`tier` を追加し、`day` を整数に変える計画を確認します。

```python
class User(BaseModel):
    id: int
    age: int
    day: int
    tier: str


fill = {
    "tier": lambda row: "pro" if row["age"] >= 20 else "free",
    "day": lambda row: int(row["day"].replace("/", "")),
}
plan = db.plan_migration(User, fill=fill)
print(plan)
print(plan.sql)
```

本番では `plan` と `plan.sql` を確認し、既存の日付が変換できること、復元可能なバックアップがあること、保存先に空き容量があることを確かめてください。`plan_migration()` は `fill` の関数を実行しません。意図した変更だけであることを確認してから、型変更を `allow_destructive=True` で許可します。この例は `atomic()` の外で `backup=True` を使い、変更直前にもデータベースと同じディレクトリにコピーを作ります。

```python
result = db.migrate(User, fill=fill, allow_destructive=True, backup=True)
print(result.backup_path)
db.register(User)
```

- すでに移行済みのカラムに対する `__nyan_renames__` と `fill=` は無視されます。起動時のコードに残したままでも、再実行できます。
- `fill=` が返した値も、新しい型に収まっているかを確認します。収まらなければ `MigrationError` になり、元に戻ります。
- `fill=` を使った変更も、カラム削除や型変更を伴えば `allow_destructive=True` が必要です。

### 登録のときに自動で移行する

次の3行は別々の選択肢です。移行方針に合う1行を使ってください。

```python
db.register(User)                                   # 既定: 食い違えば SchemaMismatchError
db.register(User, on_mismatch="migrate")            # 安全な変更だけ自動で実行
db.register(User, on_mismatch="migrate", allow_destructive=True)   # 削除・型変更も許可
```

`on_mismatch="migrate"` でも、データが変わる変更には `allow_destructive=True` が必要です。`allow_destructive`、`backup`、`fill` は `migrate()` へそのまま渡されます。

### バックアップ

以下は保存先の指定方法が異なる2つの例です。実行する場合はどちらか1つを選んでください。

```python
db.migrate(User, allow_destructive=True, backup=True)          # app.db.bak-<日時> にコピー
db.migrate(User, allow_destructive=True, backup="before.db")   # 場所を指定
```

既定ではバックアップを取りません。SQLite の `VACUUM INTO` を、変更の前に実行します。

- 変更がないとき、または許可が足りずに止まるときは、バックアップを取りません。
- 保存先のファイルがすでにある場合は `MigrationError` になります。
- `backup=True` で保存先を自動決定するにはファイル上のデータベースが必要です。`:memory:` では `backup="before.db"` のように保存先を指定してください。
- バックアップを伴う移行は `atomic()` の外で実行してください。
- 取得したパスは、返り値の `plan.backup_path` で確認できます。
