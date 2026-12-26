# 非同期サポート (`NyanSQLiteAIO`)

現在の NyanSQLite では、`asyncio` 向けに `NyanSQLiteAIO` を利用できます。

## 現在の挙動

接続の初期化は同期処理です。接続後の SQLite 操作はワーカーで実行します。

1. **安全な接続アクセス**: SQLite 接続へのアクセス自体は直列化し、接続の一貫性を保ちます。
2. **書き込みの排他制御**: `insert`, `update`, `delete`, `atomic()` などの書き込み系は非同期ロックで保護されます。
3. **読み取りの待ち時間を削減**: クエリ結果の Pydantic 変換は、できるだけ接続ロックの外で進めます。

## 基本的な使い方

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import Indexed, NyanSQLiteAIO


class Article(BaseModel):
    id: int
    title: str
    author: Indexed[str]


async def main():
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(Article)
        await db.insert(Article(id=1, title="Hello", author="neko"))

        article = await db.get(Article, id=1)
        print(article.title)

        rows = await db.query(Article, author="neko", order_by="id")
        print(len(rows))


if __name__ == "__main__":
    asyncio.run(main())
```

## 非同期での読み取りと取り消し

RC2 で追加した [`select_as()`、`aggregate()`、`get_many()`、`page_after()`](read_options.md) はすべて `await` で結果を受け取ります。`atomic()` 内では同じタスクから直接 `await` します。同じ接続を使う子タスクを `gather()` で待つと、接続が解放されるまで互いに待つことがあります。

`select()` はコルーチンの実行開始後、最初の待機前に列リストをコピーします。コルーチンを作っただけではコピーされません。`register()` を取り消しても、ワーカーで処理が完了していることがあります。RC2 以降はその結果を登録状態に反映します。再試行の前に外側のトランザクションの結果、`db.registered_models()` と実テーブルを確認してください。

## 読み書きが混在する API の同時実行数

**1.3.0** では [`max_pending_operations` と `admission_timeout`](scale_options.md) で接続ごとの受付数と待機秒数を指定できます。上限設定時に `0` 秒を指定すると、満杯なら `AdmissionTimeoutError` が直ちに発生します。受付後に接続を待つ時間や SQL 実行時間はこの期限に含まれません。次のアプリ側セマフォは RC2 や、結果変換まで含めて同時実行数を制限したい場合に使えます。

一つの接続を多数のタスクで共有する場合は、読み書きの両方が通る受付枠を試してください。次は同じイベントループ内のサービスで共有する例です。`limit=1` は測定の出発点です。CPU に余裕がある場合でも、接続を待つ処理が増えると読み取りの応答時間が長くなることがあります。

```python
import asyncio


class OrderAccess:
    def __init__(self, db, model, limit=1):
        self.db = db
        self.model = model
        self.slots = asyncio.Semaphore(limit)

    async def details(self, keys):
        async with self.slots:
            return await self.db.get_many(self.model, keys)

    async def add(self, order):
        async with self.slots:
            return await self.db.insert(order)
```

枠を減らすと読み取りの遅いケースが減る一方、書き込みが長く待つ場合があります。受付待ち込みの p95・p99 を読み書き別に確認します。セマフォは待機タスク数を制限しません。アプリの入口で有限長の待機列と満杯時の扱いも決めてください。`atomic()` で複数操作をまとめる場合は、取引全体で枠を一度だけ取得します。取消後に同じ書き込みを再送する前に、保存された結果を確認してください。

## 非同期接続を閉じる

1.3.0 の `await db.close()` は新規受付を止め、実行中の処理と既に受付待ちの処理の終了を待ちます。待機中の呼び出しの順番と期限は維持されます。終了処理自体には `admission_timeout` が適用されません。待っているタスクを取り消しても終了処理は続きます。完了を確認するにはもう一度 `await db.close()` を呼びます。

`atomic()` やストリームを開いたタスクは、ブロック内で `await db.close()` を呼ぶと `RuntimeError` になります。ブロックを抜けてから接続を閉じてください。

## 大きな結果を読み取る

`stream_query()`、`stream_select()`、1.3.0 の [`stream_many()`](scale_options.md) は `async with` で開きます。`await db.query(...)` は従来どおりリストを返します。以下は上の `async with NyanSQLiteAIO(...) as db:` 内で実行します。

```python
async with db.stream_query(Article, page_size=128) as rows:
    async for row in rows:
        print(row.id)
```

反復はブロックを開いたタスクで行います。途中でやめる場合もブロックを抜けてください。`CancelledError` は呼び出し元へ伝播させ、実行中の SQLite 操作と後処理が完了してから接続を再利用します。[辞書の取得と読み取り時点](streaming.md)

## メモ

- `register()` を含め、ほとんどの操作は `await` が必要です。
- `async with db.atomic():` を使うと、複数の書き込みを1つのトランザクションとして扱えます。
- 同期版 `NyanSQLite` を `run_in_executor()` で包むより、基本的には `NyanSQLiteAIO` を使う方が素直です。
