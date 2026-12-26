# 一覧・集計・主キーの一括取得・ページ送り

NyanSQLite **1.3.0** の同期版・非同期版で使える読み取り方法です。ここでは注文一覧と明細を例に、必要な列、検証範囲、読み取り時点を選びます。安定版 1.2.1 で試す場合は、従来の `select()`、`query()`、`count()` を使ってください。

| したいこと | 選ぶ API | 注意点 |
| --- | --- | --- |
| 大きな本文を省いて、一覧の型と制約を検証 | `select_as()` | 返却モデルだけを検証。元のモデル全体が必要なら `query()` |
| 数値列の件数・合計・最小・最大 | `aggregate()` | NULL を除外。該当行数は `count()` |
| 外部のリストと同じ順で明細を参照 | `get_many()` | 入力の順序と重複を保持。主キーだけで検索する |
| 大量の ID を入力順に処理 | [`stream_many()`](scale_options.md)（1.3.0） | 同期イテラブルからページごとに取得。欠損位置には既定で `None` |
| 同じ時刻の注文を含む一覧の「次へ」 | `page_after()` | 最後の並べ替え列を整数主キーにして同順位を区別 |
| 全件を同一時点で検証または出力 | `stream_query()`、`stream_select()` | 走査中の接続を確保。利用者の操作はブロックの外で待つ |

`select_as()`、`aggregate()`、`page_after()` では `where={"shop": "a", "at_us__gte": 40}` のように条件を辞書で渡します。`limit` 列の等値条件も `where={"limit": 3}` と書けます。文字列の比較式は受け取りません。`get_many()` は主キー専用です。

## 注文データで試す

この例では店舗 a の注文は3件、金額が確定した注文は2件です。受注時刻が同じ2件も、一意の ID を使って順序を決められます。

```python
from typing import Optional

from nyansqlite import CompositeIndex, NyanSQLite
from pydantic import BaseModel, Field


class Invoice(BaseModel):
    __nyan_indexes__ = [CompositeIndex("shop", "at_us", "id")]
    id: int
    shop: str
    at_us: int
    cents: Optional[int]
    detail: str


class Summary(BaseModel):
    id: int
    total: Optional[int] = Field(alias="cents")


with NyanSQLite() as db:
    db.register(Invoice)
    db.insert_many([
        Invoice(id=1, shop="a", at_us=40, cents=100, detail="item A"),
        Invoice(id=2, shop="a", at_us=42, cents=None, detail="pending"),
        Invoice(id=3, shop="a", at_us=42, cents=200, detail="item B"),
        Invoice(id=4, shop="b", at_us=43, cents=400, detail="item C"),
    ])

    selected = {"shop": "a"}
    cards = db.select_as(Invoice, Summary, where=selected, order_by="id")
    assert [card.total for card in cards] == [100, None, 200]

    stats = db.aggregate(Invoice, "cents", where=selected)
    assert stats == {"count": 2, "sum": 300, "min": 100, "max": 200}
    count = db.count(Invoice, shop="a")
    assert count == 3

    details = db.get_many(Invoice, [3, 9, 3, 1], chunk_size=2)
    assert [item.id if item else None for item in details] == [3, None, 3, 1]
    assert details[0] is details[2]

    options = dict(order_by=("at_us", "id"), where=selected,
                   desc=True, limit=2, fields=["id"])
    first, cursor = db.page_after(Invoice, **options)
    assert first == [{"id": 3}, {"id": 2}] and cursor == (42, 2)
    if cursor is not None:
        last, cursor = db.page_after(Invoice, after=cursor, **options)
        assert last == [{"id": 1}] and cursor is None
```

## 返却モデルで必要な列を検証する

`select_as(Invoice, Summary)` は登録済みの `Invoice` から、返却用の Pydantic モデル `Summary` に必要な列を読みます。返却用のモデルを登録する必要はありません。上の例では `detail` を読まず、`cents` から `total` を作ります。値の変換だけでよい場合は `select(Invoice, ["id", "cents"])` で辞書を取得できます。

- `fields=None` では、文字列の検証用別名やフィールド名から列を選びます。返却モデルが名前での入力を許す場合は、別名の列がなければフィールド名の列を使います。元にない省略可能な項目には返却モデルの既定値を使います。`AliasPath` や `AliasChoices` を使う場合は `fields=["id", "cents"]` のように元の列名を明示してください。
- `fields` は空でない重複のないリストです。別名・既定値・余分な列の扱いは返却モデルの設定に従います。検証に失敗すると呼び出し全体が `pydantic.ValidationError` になります。`exc.errors()` の各 `loc` の先頭は0から始まる結果の行番号です。
- `order_by` は単一の列名です。`desc`、`limit`、`offset` で向きと範囲を指定できます。

## SQL で集計する

`aggregate(Invoice, "cents", functions=("sum", "max"), where={"shop": "a"})` は一度の SQL で指定の集計値だけを返します。`functions` の既定値は `("count", "sum", "min", "max")`。この4種から小文字で1つ以上選び、重複のないタプルかリストを渡します。空集合や全件 NULL では `count` は 0、ほかは `None` です。

対象は `int` または `float` の列で NULL を許すものも指定できます。真偽値、日時、文字列、JSON は対象外です。整数の合計が SQLite の符号付き64ビットを超えるとバックエンドの例外が発生します。浮動小数点の合計は近似値です。想定外の保存型は `SchemaMismatchError` になります。各行をモデルに変換しないため、元のモデルのバリデータで金額を補正している場合は `stream_query()` で行を検証してから集計してください。

## 主キーの順序と欠損を保つ

**1.3.0** では [`stream_many()`](scale_options.md) でジェネレーターから主キーを読み、全件分の入力・出力リストを省けます。

`get_many()` には、単一の主キーと同じ型の値をリストかタプルで渡します。`int`、`str`、`bytes` が対象で `bool` は使えません。整数キーは符号付き64ビット、文字列キーは `COLLATE BINARY` の完全一致で検索します。空入力は `[]`。既定では欠損位置に `None` が入り、`require_all=True` なら入力順で最初の欠損キーが `KeyError` になります。重複した位置は同じモデルを共有します。別々に編集するには必要に応じて `model_copy(deep=True)` で複製します。

重複を除いたキーを1つの読み取りトランザクションで分割取得します。`chunk_size` は正の整数で既定値は 900。接続の SQL 変数上限に合わせて縮めます。取得結果全体は保持します。店舗など主キー以外の絞り込みも必要なら `query(Invoice, shop="a", id__in=[1, 3])` を使い、結果の順序を別に指定してください。

## 更新がある一覧で次のページを取得する

`page_after()` は `(行のリスト, 次の位置)` を返します。初回は `after=None` で開始し、次の位置が `None` になったら終了します。

- `order_by` は重複のないリストかタプル。NULL を許さない `int` または `str` の列を指定し、最後を単一の整数主キーにします。`desc=True` は全列を降順にします。
- `limit` は 1〜1,024、既定 50。最大で1行余分に読んで続きの有無を判定します。既定は検証済みモデル、`fields` 指定時は指定列を復号した辞書です。並べ替え列をすべて返す必要はありません。
- 次の位置は最後に返した行の保存値のタプルです。モデルの変換後の値から再作成せず、同じモデル、条件、並び順、方向で `after` に渡します。条件が変わったら先頭からやり直します。
- 各呼び出しの間に追加・削除・並び順の変更があると見える行は変わります。読み飛ばしや重複を避けるには、短い処理を `atomic()` で囲むか、整数主キー順でよければストリームを使います。複合索引は等値条件、並べ替え列の順を候補とし、書き込みの費用と照合します。

## 非同期クライアント

上の `Invoice` と `Summary` を定義した後に実行できます。4メソッドとも `await` を使います。ページと集計の読み取り時点を揃えるため、この2操作を同じタスクで実行しています。

```python
import asyncio

from nyansqlite import NyanSQLiteAIO


async def main():
    async with NyanSQLiteAIO() as db:
        await db.register(Invoice)
        await db.insert(Invoice(id=1, shop="a", at_us=40, cents=100, detail="item A"))
        async with db.atomic():
            page, cursor = await db.page_after(Invoice, order_by=("at_us", "id"))
            stats = await db.aggregate(Invoice, "cents", functions=("sum",))
        cards = await db.select_as(Invoice, Summary)
        items = await db.get_many(Invoice, [1, 2])
        assert page[0].id == 1 and cursor is None
        assert cards[0].total == stats["sum"] == 100
        assert items[1] is None


asyncio.run(main())
```

[読み取りストリーム](streaming.md) · [トランザクション](transactions.md)
