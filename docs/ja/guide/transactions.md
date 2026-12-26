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

RC2 で追加した [`get_many()` と `page_after()`](read_options.md) は、前者が全チャンクを同一時点で、後者が1回の呼び出し分を同一時点で読みます。複数のページや合計の表示を同じ時点に揃えるには、上の例のように短い `atomic()` にまとめます。

## 走査中のトランザクション

[`stream_query()` と `stream_select()`](streaming.md)、1.3.0 の [`stream_many()`](scale_options.md) は、読み取りブロックの間 `atomic()` を保持します。ページごとのコミットはありません。`break` 後はすぐに読み取りブロックを抜け、同じ接続の次の処理へ進みます。外側の `atomic()` 内で呼ぶと、そのトランザクションが終了するまでスナップショットが残ります。長い読み取りでは WAL の増加に注意してください。

## トランザクションの大きさ

一緒に確定したい操作を `atomic()` でまとめると、1件ごとのコミットを省けます。大きなトランザクションほど他の書き込みを待たせる可能性があります。WAL でも同時に書き込める接続は一つです。分割を検討するときは、途中まで確定した状態を許容できるか、再試行時に二重適用を防げるかを確認してください。

## 複数プロセスから同じファイルに書き込む

プロセスを起動してから各ワーカーで接続を開きます。移行は先に済ませ、書き込みの競合が続く場合は、書き込みを一つのワーカーに集約する方法も検討してください。

### 接続ごとに待ち時間を選ぶ

**1.3.0** では両クライアントで [`busy_timeout_ms=250`](scale_options.md) のように接続時に指定できます。ジャーナル方式を設定する前に適用されます。`None` はドライバー既定、`0` は待機なしです。非同期版の `admission_timeout` は受付枠を待つ秒数です。

既定では通常、APSW の待ち時間は 0 ms、標準の sqlite3 では 5,000 ms です。RC2 を使う場合も、次のように接続を開いた後で待ち時間を確認し、250 ms に変更できます。

```python
from nyansqlite import NyanSQLite

with NyanSQLite("jobs.db") as db:
    before = db.execute_raw("PRAGMA busy_timeout")[0]["timeout"]
    db.execute_raw("PRAGMA busy_timeout = 250")
    after = db.execute_raw("PRAGMA busy_timeout")[0]["timeout"]
    print(db.backend, before, after)
```

非同期版は各 `db.execute_raw(...)` を `await` してから結果を参照します。[busy_timeout](https://www.sqlite.org/pragma.html#pragma_busy_timeout) はその接続の既存のビジーハンドラーを置き換えます。接続を開く処理には適用されません。待ち時間を増やすと応答も遅くなり得ます。SQL 全体の処理時間の上限は別に設けてください。

### 読み取った後に競合したら

WAL で `atomic()` 内の読み取り後に別の接続が更新を確定すると、元の接続での書き込みが [SQLITE_BUSY_SNAPSHOT](https://www.sqlite.org/rescode.html#busy_snapshot)（517）になることがあります。待っても古いスナップショットは更新されません。

1. 例外を最外側の `atomic()` の外まで伝えてロールバックします。APSW の `BusyError.extendedresult` または Python 3.11 以降の `sqlite3.OperationalError.sqlite_errorcode` を確認します。
2. 安全にやり直せる場合に限り、回数と期限を決めて新しい取引で読み取りから再実行します。たとえば在庫を読み直し、引き当て可能か再判定して残数を計算します。
3. 通知や外部 API の呼び出しはコミット後に行い、必要に応じて重複を防ぐ ID を使います。確定結果が不明な場合は先に保存状態を確認してください。

## 関連リファレンス

- [NyanSQLite API リファレンス](../api/nyansqlite.md)
- [SQLite の SAVEPOINT](https://www.sqlite.org/lang_savepoint.html)

