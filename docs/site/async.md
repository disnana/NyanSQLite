# 非同期サポート (`NyanSQLiteAIO`)

NyanSQLite v1.1.0 から、`asyncio` を使用した非同期プログラミングをネイティブにサポートする `NyanSQLiteAIO` クラスが導入されました。

## 特徴

`NyanSQLiteAIO` は、以下の特徴を持っています：

1. 接続の初期化は同期処理です。接続後の SQLite 操作はワーカーで実行します。
2. **接続の共有**　同じイベントループ内で非同期ロックを使って操作を調整します。
3. **短い読み取りクリティカルセクション**: SQLite 接続へのアクセスは保護しつつ、Pydantic モデルへの変換はできるだけロック外で行います。

## 基本的な使い方

`NyanSQLiteAIO` は非同期コンテキストマネージャをサポートしており、`async with` 構文で安全に接続・切断を行えます。

```python
import asyncio
from pydantic import BaseModel
from nyansqlite import NyanSQLiteAIO, Indexed

class User(BaseModel):
    id: int
    name: Indexed[str]

async def main():
    # 非同期コンテキストマネージャを使用
    async with NyanSQLiteAIO(":memory:") as db:
        await db.register(User)
        
        # 非同期挿入
        await db.insert(User(id=1, name="alice"))
        
        # 非同期クエリ
        users = await db.query(User, name="alice")
        if users:
            print(f"Found: {users[0].name}")

        # 一括挿入
        await db.insert_many([
            User(id=i, name=f"user_{i}") for i in range(2, 6)
        ])
        
        # カウント操作
        count = await db.count(User)
        print(f"Total users: {count}")

if __name__ == "__main__":
    asyncio.run(main())
```

## 非同期での読み取りと取り消し

RC2 で追加した [`select_as()`、`aggregate()`、`get_many()`、`page_after()`](./read_options) はすべて `await` で結果を受け取ります。`atomic()` 内では同じタスクから直接 `await` します。同じ接続を使う子タスクを `gather()` で待つと、接続が解放されるまで互いに待つことがあります。

`select()` はコルーチンの実行開始後、最初の待機前に列リストをコピーします。コルーチンを作っただけではコピーされません。`register()` を取り消しても、ワーカーで処理が完了していることがあります。RC2 以降はその結果を登録状態に反映します。再試行の前に外側のトランザクションの結果、`db.registered_models()` と実テーブルを確認してください。

## 読み書きが混在する API の同時実行数

**1.3.0** では [`max_pending_operations` と `admission_timeout`](./scale_options) で接続ごとの受付数と待機秒数を指定できます。上限設定時に `0` 秒を指定すると、満杯なら `AdmissionTimeoutError` が直ちに発生します。受付後に接続を待つ時間や SQL 実行時間はこの期限に含まれません。次のアプリ側セマフォは RC2 や、結果変換まで含めて同時実行数を制限したい場合に使えます。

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

`stream_query()`、`stream_select()`、1.3.0 の [`stream_many()`](./scale_options) は `async with` で開きます。`await db.query(...)` は従来どおりリストを返します。以下は上の `async with NyanSQLiteAIO(...) as db:` 内で実行します。

```python
async with db.stream_query(User, page_size=128) as rows:
    async for row in rows:
        print(row.id)
```

反復はブロックを開いたタスクで行います。途中でやめる場合もブロックを抜けてください。`CancelledError` は呼び出し元へ伝播させ、実行中の SQLite 操作と後処理が完了してから接続を再利用します。[辞書の取得と読み取り時点](./streaming)

## メソッド一覧

`NyanSQLite` (同期版) とほぼ同じ API を非同期（`await` 可能）として提供しています：

- `await db.insert(obj)`
- `await db.insert_many(objs)`
- `await db.query(model, ...)`
- `await db.get(model, ...)`
- `await db.select(model, fields, ...)`
- `await db.select_as(model, result_model, ...)` (RC2)
- `await db.aggregate(model, field, ...)` (RC2)
- `await db.get_many(model, keys, ...)` (RC2)
- `async with db.stream_many(model, keys) as rows:` (1.3.0)
- `await db.get_storage_stats()` (1.3.0)
- `db.get_admission_stats()` (1.3.0)
- `await db.page_after(model, order_by=...)` (RC2)
- `await db.search(model, query, ...)`
- `await db.update(model, where, ...)`
- `await db.delete(model, ...)`
- `await db.count(model, ...)`
- `await db.exists(model, ...)`

## パフォーマンスの最適化

v1.1.0 以降、読み取り操作（`query`, `select`, `search`）は、SQLite 接続へのアクセス時間を短く保つよう最適化されています。
データ取得後の Python オブジェクト変換は、可能な限り接続ロックの外で進める設計です。
