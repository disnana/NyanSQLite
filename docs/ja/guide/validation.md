# バリデーションガイド

NyanSQLiteは、Pydantic v2の強力なバリデーション機能をそのまま活用できます。

## どんなときに使うか

バリデーションは次のようなケースで役立ちます。

- 不正なレコードを保存前に弾きたい
- データベース内のデータ型を一貫させたい
- 文字列として渡されたデータを自動的に適切な型（int, datetime等）に変換したい

## Pydanticによる自動バリデーション

Pydantic は `User(...)` でモデルを作るときに入力を検証します。`insert()` と `insert_many()` には検証済みのモデルを渡します。代入後にも検証が必要なら `ConfigDict(validate_assignment=True)` を使います。

```python
from pydantic import BaseModel, Field, ValidationError
from nyansqlite import NyanSQLite

class User(BaseModel):
    id: int
    name: str = Field(min_length=2)
    email: str # EmailStr を使うには pydantic[email] が必要
    age: int = Field(ge=0, le=150)

db = NyanSQLite(":memory:")
db.register(User)

# OK
db.insert(User(id=1, name="Alice", email="alice@example.com", age=30))

# バリデーション失敗 (Pydantic の ValidationError が発生)
try:
    db.insert(User(id=2, name="A", email="invalid", age=-1))
except ValidationError as e:
    print(f"バリデーション失敗: {e}")
```

## `update()` 時のバリデーション

`update()` メソッドを使用する場合、更新対象のフィールド値も Pydantic モデルの定義に基づいてチェックされます。

```python
# 年齢を不正な値に更新しようとする
try:
    db.update(User, where={"id": 1}, age=200) # Field(le=150) に違反
except ValidationError as e:
    print(f"更新失敗: {e}")
```

### 検証後に保存される値

RC2 の `update()` は行全体の検証が必要な場合も、変換後の指定列の値を保存します。下の例では文字列を真偽値に変換します。`strict=True` など、モデルの設定で文字列を許可していない場合は入力時に真偽値を渡してください。

```python
from nyansqlite import NyanSQLite
from pydantic import BaseModel, ConfigDict


class Flag(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    active: bool


with NyanSQLite() as flags:
    flags.register(Flag)
    flags.insert(Flag(id=1, active=True))
    changed = flags.update(Flag, where={"id": 1}, active="false")
    assert changed == 1
    assert flags.get(Flag, id=1).active is False
    assert flags.count(Flag, active=False) == 1
```

複数行の検証後に異なる保存値が必要な場合は、一括で同じ値を設定できないため `QueryValidationError` になります。対象を主キーで指定して1件ずつ更新し、まとめて確定したい場合は `atomic()` を使ってください。

### NULL 許容と索引

RC2 は `Optional[Indexed[int]]`、`Optional[UniqueIndexed[int]]`、`Optional[Searchable[str]]` の内側の指定を解釈します。`Optional` で NULL を許しても Pydantic の引数を省略できるとは限りません。省略時の値は `= None` などで指定します。旧版からの更新では列型と一意性を再確認します。

返却用モデルだけの検証は [`select_as()`](read_options.md) で指定できます。

## 複雑な型のバリデーション

リストや辞書は JSON で保存します。文字列の列挙値を含む場合は、以下のように `str` を継承することで JSON に文字列として保存できます。

```python
from typing import List, Dict
from enum import Enum

class Role(str, Enum):
    ADMIN = "admin"
    USER = "user"

class Profile(BaseModel):
    id: int
    roles: List[Role]
    metadata: Dict[str, str]

db.register(Profile)

# 自動的に JSON シリアライズされ、取得時には元の型に戻ります
db.insert(Profile(
    id=1,
    roles=[Role.ADMIN],
    metadata={"login": "2024-01-01"}
))
assert db.get(Profile, id=1).roles[0] is Role.ADMIN
assert db.select(Profile, ["roles"]) == [{"roles": ["admin"]}]
db.close()
```

## 厳格なデシリアライズ（`strict_deserialization`）

データベースからデータを読み込む際、破損したデータ（不正なJSONなど）があった場合の挙動を `NyanSQLite` のコンストラクタで制御できます。

- `strict_deserialization=False`（デフォルト）: 警告を出して生データを返します。
- `strict_deserialization=True`: `ValueError` を発生させます。

```python
with NyanSQLite(":memory:", strict_deserialization=True) as db:
    db.register(Profile)
```

## 読み取り時の検証

[ストリーミング](streaming.md) では、`stream_query()` が `query()` と同じモデル検証をページごとに行います。`stream_select()` と `select()` は指定列を復号した辞書を返し、モデル全体の検証を省きます。フィールド間の制約や独自バリデータに依存する処理にはモデルを使ってください。`strict_deserialization=False` でも、復号後の値をモデルに変換できなければ `ValidationError` が発生します。

## 関連リファレンス

- [NyanSQLite API リファレンス](../api/nyansqlite.md)
- [Pydantic 公式ドキュメント](https://docs.pydantic.dev/)
