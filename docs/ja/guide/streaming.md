# 大量の行を一つのスナップショットから読む

**1.3.0rc2（リリース候補、2026-12-13）** では、`stream_query()` で検証済みモデル、`stream_select()` で指定列の辞書を1件ずつ受け取れます。いずれも全件のリストを保持せずに、整数主キーの順に読みます。試す場合は専用の仮想環境で、公開前は RC2 ソース直下から `python -m pip install .`、PyPI 公開後は `python -m pip install "nyansqlite==1.3.0rc2"` を実行してください。

**開発版**で外部のキー列に沿って読みたい場合は [`stream_many()`](scale_options.md) を使います。このページの整数主キー制約は `stream_query()` と `stream_select()` に適用されます。

| 目的 | 使うメソッド | 判断の目安 |
| --- | --- | --- |
| 一覧画面に20件表示 | `query(..., order_by="id", limit=20)` | 並び順と件数を指定でき、結果はリストになります。 |
| 大きな JSON を除いて必要な列だけ取得 | `select(Model, ["id", "title"], limit=20)` | 辞書のリストを返します。モデル全体の検証は行いません。 |
| 1件でもあるか、何件あるかを確認 | `exists()`、`count()` | アプリ側で全件を走査せずに済みます。 |
| 全件を検証しながら集計、エクスポート | `stream_query()` | 読み取り時点をそろえ、ページ単位でモデルに変換します。 |
| 大きな JSON を除いて全件を出力 | `stream_select(Model, ["title"])` | 指定列だけを復号し、辞書を順に返します。 |

## 同期版

次の2例はそれぞれ単独で実行できます。最初の走査では主キーに欠番があっても、条件に合う行だけが昇順で返ります。次に、降順で先頭2件の価格を読みます。`page_size=2` は一度に取得する行数の上限です。

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite


class Item(BaseModel):
    id: int
    price: int


with NyanSQLite(":memory:") as db:
    db.register(Item)
    db.insert_many([
        Item(id=8, price=400),
        Item(id=1, price=100),
        Item(id=4, price=200),
        Item(id=6, price=300),
    ])
    total = 0
    with db.stream_query(Item, price__gte=200, page_size=2) as rows:
        for item in rows:
            print(item.id)  # 4, 6, 8
            total += item.price
    assert total == 900

    with db.stream_select(Item, ["price"], desc=True, page_size=1, limit=2) as rows:
        for row in rows:
            print(row)  # {"price": 400}, {"price": 300}
```

## 非同期版

`stream_query()` は `async with` で開き、同じタスクの `async for` で読みます。メソッドの呼び出し自体に `await` は付けません。

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import NyanSQLiteAIO


class Item(BaseModel):
    id: int
    price: int


async def main():
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(Item)
        await db.insert_many([Item(id=1, price=100), Item(id=2, price=200)])
        async with db.stream_query(Item, "price > 0", page_size=1) as rows:
            async for item in rows:
                print(item.id)  # 1
                break
        assert await db.count(Item) == 2

        async with db.stream_select(Item, ["price"], desc=True, limit=1) as rows:
            async for row in rows:
                print(row)  # {"price": 200}


asyncio.run(main())
```

## 読み取り条件と検証

- 単一の整数主キーが必要です。`id: int` や `__nyan_primary_key__` で指定した整数フィールドが使えます。型注釈には `Annotated[int, ...]`、`Optional[int]` も使えます。
- `query()` と同じ単純比較や `__gte`、`__in` などで絞り込めます。主キーの昇順が既定で、`desc=True` なら降順です。`desc` には真偽値を指定します。`bytearray` や `memoryview` の条件値は、ブロックに入ったときの内容を全ページで使います。`order_by` や `offset` が必要な場合は `query()` または `select()` を使います。
- `limit` は全ページを通じた最大件数です。既定の `None` で全件を返します。`0` では引数とモデルを確認した後、テーブルを読まずに終了します。0以上の整数を指定します（`bool` は不可）。
- `page_size` は既定値128、範囲は1〜1,024の整数（`bool` は不可）です。不正な `page_size`、`limit`、`desc` や未対応の主キーは `QueryValidationError`、未登録のモデルは `ModelNotRegisteredError`、未知のフィールドは `FieldNotFoundError` になります。
- `stream_query()` は各ページを復号し、`query()` と同じモデル検証を行います。検証に失敗すると反復中に例外が伝わり、失敗したページの行は渡されません。先に書き出したファイルなどはロールバックされないので、完全な出力が必要なら一時ファイルへ書き、成功後に置き換えてください。
- `stream_select()` は `select()` と同じ列ごとの変換を行い、モデル全体の検証を省きます。`fields` は重複のない空でない `list[str]` です。形式が不正な場合は `QueryValidationError`、未知の列名は `FieldNotFoundError` になります。ページの境界に使う主キーは内部で取得し、`fields` に含めた場合だけ辞書に返します。
- `limit=0` を除き、最初の反復でテーブルに単一の `INTEGER PRIMARY KEY` があることを再確認します。登録後の変更でキーが一致しない場合や、読み出したキーが整数でない場合は `SchemaMismatchError` になります。既存テーブルの列定義が `INTEGER PRIMARY KEY DESC` の場合、SQLite は NULL を許すことがあります。条件と `limit` の範囲に NULL キーがあれば、降順のページ境界でも例外になります。

## 予約名と SQL 変数の上限

`stream_query()` の `page_size`、`limit`、`desc` は操作の設定です。`query(Setting, page_size=1)` は列で絞り込みますが、`stream_query(Setting, page_size=1)` は各ページを1行にするだけです。**RC2 では列の条件を位置引数の辞書で渡せます**。`stream_select()` では指定列リストの後に置きます。

```python
from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Setting(BaseModel):
    id: int
    page_size: int
    limit: int
    desc: bool


with NyanSQLite() as db:
    db.register(Setting)
    db.insert_many([
        Setting(id=1, page_size=1, limit=2, desc=True),
        Setting(id=2, page_size=2, limit=2, desc=False),
    ])
    with db.stream_query(Setting, {"page_size": 1, "limit": 2}, page_size=16) as rows:
        assert [row.id for row in rows] == [1]
    with db.stream_select(Setting, ["id"], {"desc": True}, desc=False) as rows:
        assert list(rows) == [{"id": 1}]
```

文字列をキーとする辞書に `__gte` などの演算子も書けます。文字列比較式やキーワード条件と併用できます。辞書同士や辞書とキーワードで同じ条件キーを重ねると `QueryValidationError` になります。

最初の反復時に、条件値の変数に加えてページ幅に1個、次ページに進む可能性があれば境界キーにもう1個を確保できるかを確認します。上限を超えると行を渡す前に `QueryValidationError` になります。`limit=0` は読み取りを省きます。大量の主キーだけが条件なら [`get_many()`](read_options.md) による分割取得も候補です。こちらは結果をリストに保持します。

## いつ読み取りが終わるか

1. 最初の反復で主キーを確認するときに読み取り時点が決まります。次のページは、同じトランザクション内で直前の最終主キーを境に続きを読みます（昇順は `>`、降順は `<`）。途中で別接続がコミットした行は混ざりません。すでに `atomic()` 内なら、外側の読み取り時点を引き継ぎます。
2. 反復はブロックを開いたスレッドまたはタスクで行います。別のスレッドやタスクに反復を引き渡すと `RuntimeError` になります。走査中の接続でデータやスキーマを変更したり、同じ接続を待つタスクの完了を待ったりしないでください。
3. `break` はループだけを抜けます。`with` または `async with` を抜けると、早期終了、例外、キャンセルの場合も後処理が行われます。反復子はブロック内で使い切るか破棄してください。外側に `atomic()` があれば、そのトランザクションは続きます。

## メモリと同時書き込み

ページを小さくすると、幅の広い行を一度に保持する量が減り、SQL の実行回数は増えます。`list(rows)` や全件を蓄積する出力先を使うと、消費メモリは件数に応じて増えます。ページサイズでバイト数やトランザクションの長さは制限できません。結果が1ページに収まる場合や行が大きい場合、リストで取得する場合と同等以上のピークメモリを使うことがあります。

WAL モードでは別接続から書き込めますが、長時間の読み取りはチェックポイントの進行を妨げ、WAL ファイルが増える場合があります。他のジャーナル方式では書き込みのコミットが待たされる場合もあります。遅いネットワーク送信はブロックの外に移してください。ページ間で最新の変更が見えてよい場合は、`query(Item, id__gt=last_id, order_by="id", limit=128)` のようにページごとに読み取りを終え、最後に処理した ID を保存できます。この場合、全ページが同じ時点の結果である保証はありません。

## 店舗別の出力に合う索引を選ぶ

店舗ごとに主キー順で出力するなら、条件列と主キーを並べた `(tenant, id)` が候補です。次の例では時刻が前後しても ID 順で読みます。

```python
from nyansqlite import CompositeIndex, NyanSQLite
from pydantic import BaseModel


class Invoice(BaseModel):
    __nyan_indexes__ = [CompositeIndex("tenant", "id")]
    id: int
    tenant: str
    at_us: int
    cents: int


with NyanSQLite() as db:
    db.register(Invoice)
    db.insert_many([
        Invoice(id=1, tenant="a", at_us=90, cents=500),
        Invoice(id=2, tenant="b", at_us=20, cents=600),
        Invoice(id=3, tenant="a", at_us=10, cents=700),
    ])
    with db.stream_select(Invoice, ["cents"], tenant="a", page_size=1) as rows:
        assert [row["cents"] for row in rows] == [500, 700]
```

時刻順の一覧には [`page_after()`](read_options.md) と `(tenant, at_us, id)` が向きます。この索引だけで ID 順に出力すると、ページごとに並べ替えが発生することがあります。実際の店舗別件数に近いコピーで、先頭と続き（`id > ?`）の両方の [実行計画](https://sqlite.org/eqp.html) を確認してください。特定の店舗に行が集中する場合は、[統計の更新](https://sqlite.org/lang_analyze.html)だけで計画が変わることもあります。索引を増やす前に保存容量と書き込み時間も比較しましょう。

## 手元で読み取り時間を比較する

このリリース候補と `pytest-benchmark` をインストールし、リポジトリ直下で実行します。

```bash
python -m pytest tests/test_benchmark.py -k read_ids --benchmark-only
```

メモリ内のデータベースに、1,024文字の文字列と JSON を含む1,024行を用意し、主キー順に読み取った ID の合計が一致することを確認します。`query()` と `stream_query()` はモデル全体を検証し、`select()` と `stream_select()` は ID 列だけを取得します。それぞれ一括取得と128行ごとの取得を比べます。この試験の測定対象は処理時間です。メモリ使用量やディスク I/O は別に測ってください。
