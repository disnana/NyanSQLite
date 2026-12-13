# トランザクションガイド

NyanSQLiteは、SQLiteのトランザクション機能を安全かつ簡単に利用するためのAPIを提供しています。

## NyanSQLiteのトランザクション

NyanSQLiteの `insert_many` などの一括処理メソッドは、内部で自動的にトランザクションを使用します。これにより、大量のデータを高速に、かつアトミックに（すべて成功するかすべて失敗するか）処理できます。

### 内部的な挙動

NyanSQLiteは、一括処理の際に以下のステップを実行します：

1. 最外側で `BEGIN`、入れ子では `SAVEPOINT` を発行
2. 対象行を処理
3. 成功時は最外側で `COMMIT`、入れ子では `RELEASE`
4. 失敗時は最外側で `ROLLBACK`、入れ子では `ROLLBACK TO` の後に `RELEASE`

## 手動でのトランザクション管理 (`atomic`)

`atomic()` コンテキストマネージャを使用すると、複数の操作を一つのトランザクションとして明示的にまとめることができます。

### 同期版 (NyanSQLite)

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite


class Item(BaseModel):
    id: int


with NyanSQLite(":memory:") as db:
    db.register(Item)
    with db.atomic():
        db.insert(Item(id=1))
        db.insert(Item(id=2))
    assert db.count(Item) == 2
```

### 非同期版 (NyanSQLiteAIO)

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import NyanSQLiteAIO


class Item(BaseModel):
    id: int


async def main():
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(Item)
        async with db.atomic():
            await db.insert(Item(id=1))
            await db.insert(Item(id=2))
        assert await db.count(Item) == 2


asyncio.run(main())
```

### ネスト（入れ子）されたトランザクション

内側の `atomic()` や `insert_many()` は SAVEPOINT で保護されます。失敗した処理の範囲は取り消され、外側で例外を捕捉すれば残りの処理を続けられます。例外が最外側の `atomic()` まで伝わった場合は全体がロールバックされます。コミットは最外側のブロックが正常終了したときに行われます。

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite


class Item(BaseModel):
    id: int


with NyanSQLite(":memory:") as db:
    db.register(Item)
    with db.atomic():
        db.insert(Item(id=1))
        try:
            with db.atomic():
                db.insert(Item(id=2))
                raise ValueError("cancel this item")
        except ValueError:
            pass
        db.insert(Item(id=3))
    assert db.select(Item, ["id"], order_by="id") == [{"id": 1}, {"id": 3}]
```

## 同じタスクで処理する

非同期の `atomic()` 内では接続を確保したタスクから各操作を直接 `await` します。`asyncio.gather()` や `create_task()` に同じ接続を使う処理を渡すと、その子タスクは親が接続を解放するまで待ちます。親も子を待つと進めなくなるため、別タスクを待つ処理はブロックの外に置きます。

RC2 の [`get_many()` と `page_after()`](read_options.md) は、前者が全チャンクを同一時点で、後者が1回の呼び出し分を同一時点で読みます。複数のページや合計の表示を同じ時点に揃えるには、上の例のように短い `atomic()` にまとめます。

## 走査中のトランザクション

1.3.0rc2（リリース候補）の [`stream_query()` と `stream_select()`](streaming.md) は、読み取りブロックの間 `atomic()` を保持します。ページごとのコミットはありません。`break` 後はすぐに読み取りブロックを抜け、同じ接続の次の処理へ進みます。外側の `atomic()` 内で呼ぶと、そのトランザクションが終了するまでスナップショットが残ります。長い読み取りでは WAL の増加に注意してください。

## トランザクションの大きさ

一緒に確定したい操作を `atomic()` でまとめると、1件ごとのコミットを省けます。大きなトランザクションほど他の書き込みを待たせる可能性があります。WAL でも同時に書き込める接続は一つです。分割を検討するときは、途中まで確定した状態を許容できるか、再試行時に二重適用を防げるかを確認してください。

## 関連リファレンス

- [NyanSQLite API リファレンス](../api/nyansqlite.md)
- [SQLite の SAVEPOINT](https://www.sqlite.org/lang_savepoint.html)

