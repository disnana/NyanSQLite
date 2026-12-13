# 大量の主キー取得・受付制限・移行前の容量確認

**1.3.0rc3（未公開のリリース候補）** で追加した機能です。RC2 の既定値は変わりません。別の仮想環境を有効にし、RC3 のソース直下で `python -m pip install .` を実行します。以下の例はそれぞれ単独で実行できます。

| 必要な処理 | 選択肢 | 調整するもの |
| --- | --- | --- |
| 外部の ID 列に沿って大量の明細を処理 | `stream_many()` | `page_size` で一度に保持する件数、`chunk_size` で SQL ごとのキー数 |
| API が混雑したときに受付を断る | `NyanSQLiteAIO` の `max_pending_operations` と `admission_timeout` | 1 接続の受付枠と、枠が空くまで待つ**秒数** |
| 他の接続との短い書き込み競合を吸収 | `busy_timeout_ms` | SQLite のロック待ちを**ミリ秒**で指定 |
| 大きなテーブルを移行する前に空きを確認 | `get_storage_stats()` と `plan_migration()` | 再構築・WAL・バックアップ用の空き領域 |

## 外部から渡された順に明細を読む

小さなリストやタプルには [`get_many()`](read_options.md)、整数主キー順の走査には [`stream_query()`・`stream_select()`](streaming.md) を使います。キーを順次生成でき、結果も順に処理できるなら `stream_many()` で全件分の入力・出力リストを省けます。

```python
from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Item(BaseModel):
    id: int


with NyanSQLite() as db:
    db.register(Item)
    db.insert_many([Item(id=1), Item(id=3)])
    keys = (key for key in (3, 1, 3, 9))
    with db.stream_many(Item, keys, page_size=2, chunk_size=1) as rows:
        for row in rows:
            print(row.id if row is not None else None)  # 3, 1, 3, None
```

- 単一主キーに合う `int`・`str`・`bytes` の同期イテラブルを渡します。整数は符号付き 64 ビットの範囲に限り、`bool` や型が異なるキーを渡すと `QueryValidationError` になります。文字列やバイト列 1 件も `[key]` として渡します。空入力なら 0 件です。非同期版も入力は呼び出したタスクで消費するので、生成中にブロックする処理は避けます。
- `page_size=256`（整数 1〜1,024）件ずつ入力し、各ページを `get_many()` で読みます。`chunk_size=900`（正の整数）は SQLite の変数上限にも従います。どちらも `bool` は無効です。行のバイト数や利用側が保持する結果の合計は制限しません。
- 重複は入力順のまま返ります。同じページでは同じモデルを共有し、別ページでは別のインスタンスになり得ます。欠損は既定で `None` です。`require_all=True` なら、欠損ページの行を返す前に最初の欠損キーで `KeyError` が起きます。前のページの出力は残ります。
- 最初の読み取りで確定したスナップショットを全ページで共有します。呼び出したスレッドやタスクで消費し、`break` の後も速やかに `with` を抜けます。長時間の読み取りは接続を占有し、WAL の再利用を遅らせる場合があります。

## 混雑時に早く応答する

この例では 1 枠を 2 つのタスクで共有し、満杯なら直ちに拒否します。サービスでは拒否時の応答や再試行を決め、呼び出し元で作るタスク数も制限します。

```python
import asyncio

from nyansqlite import AdmissionTimeoutError, NyanSQLiteAIO
from pydantic import BaseModel


class Item(BaseModel):
    id: int


async def main():
    async with NyanSQLiteAIO(max_pending_operations=1, admission_timeout=0) as db:
        await db.register(Item)
        await db.insert(Item(id=1))

        async def read(keys):
            try:
                async with db.stream_many(Item, keys) as rows:
                    async for row in rows:
                        print(row)
            except AdmissionTimeoutError:
                print("Busy", keys)

        await asyncio.gather(read([1, 2]), read([1]))
        print(db.get_admission_stats())
        print((await db.get_storage_stats())["logical_bytes"])


asyncio.run(main())
```

例では一方のタスクが `Busy` を表示し、両方の処理が終わると `timed_out` は `1`、`waiting` と `active` は `0` になります。

`max_pending_operations=None` は無制限です。正の整数を指定すると、枠を待つ処理を受付順に通します。`admission_timeout` は上限設定時に指定でき、`None` は無期限、`0` は満杯時に即時拒否、正の有限値は待機秒数です。期限が切れた呼び出しは SQLite に渡る前に `AdmissionTimeoutError` になります。

- 枠を待つタスクの数には上限がありません。受付済みの件数には接続や書き込みロックを待つ処理を含みます。枠を増やしても接続は 1 本で、SQL は直列に実行します。単独読み取り後のモデル変換は枠の外です。
- `atomic()` やストリームは終了まで 1 枠を使い、同じタスクの内部操作は枠を再利用します。ブロック内で同じ接続を必要とする子タスクを待つと互いに進めなくなる場合があります。
- キャンセル時は実行中の SQLite 処理が終わってから枠を解放します。書き込みを再送する前に保存結果を確認します。[接続を閉じる](async.md)ときは `atomic()` やストリームの外で `await db.close()` を呼びます。
- `db.get_admission_stats()` は `await` 不要です。設定値、現在の受付待ち `waiting` と受付済み `active`、累計の受付 `admitted`、期限切れ・即時拒否 `timed_out`、待機中・受付後のキャンセル `cancelled_waiting`・`cancelled_active` を返します。

## SQLite のロック待ちと移行前の空き容量

`busy_timeout_ms=None` ならドライバー既定値を維持し、`0` で待機を無効化します。最大は `2**31 - 1`、`bool` は無効です。ジャーナル方式の設定前に適用します。`NyanSQLiteAIO` でも接続の初期化は同期処理です。受付待ち・SQL 実行・結果変換を合わせた応答期限は別に設定してください。競合時にすぐ失敗する場合もあります。[トランザクションの再試行条件](transactions.md)も確認してください。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Item(BaseModel):
    id: int


with TemporaryDirectory() as directory:
    path = str(Path(directory) / "items.db")
    with NyanSQLite(path, busy_timeout_ms=250) as db:
        db.execute_raw("CREATE TABLE item (id INTEGER PRIMARY KEY, label TEXT)")
        plan = db.plan_migration(Item)
        stats = db.get_storage_stats()
        print(plan.blocked, plan.has_destructive, plan.requires_rebuild)  # () True True
        print(stats["logical_bytes"], stats["wal_bytes"], stats["filesystem_free_bytes"])
```

例では一時ファイルに旧テーブルを作り、`label` 列を省いたモデルと照合します。列の削除には再構築と破壊的変更の許可が必要です。ここでは計画だけを確認するため、`label` 列は残ります。実際の移行では、対象 DB のコピーで変更後のモデルを登録する前に `plan_migration()` を呼びます。非同期版では `await db.plan_migration(Item)` と `await db.get_storage_stats()` を使います。どちらの診断もデータを変更しません。容量は `main` データベースだけを対象とし、`ATTACH` した別ファイルを含みません。

| `get_storage_stats()` のキー | 意味 |
| --- | --- |
| `journal_mode` | 現在のジャーナル方式 |
| `page_size`・`page_count`・`freelist_count` | 1 ページのバイト数、総ページ数、再利用可能な空きページ数 |
| `logical_bytes`・`reusable_bytes` | ページサイズに総ページ数・空きページ数をそれぞれ掛けた値。空きページは DB 内で再利用できます。 |
| `database_bytes`・`wal_bytes`・`shm_bytes` | DB 本体、WAL、共有メモリファイルのサイズ。WAL・SHM ファイルが存在しなければ `0`。 |
| `filesystem_free_bytes` | DB があるファイルシステムの空きバイト数 |

メモリ DB では最後の 4 つのファイル関連値は `None` です。ファイル情報の取得に失敗した項目も `None` です。同時書き込み中は値がずれるため概算として扱い、論理サイズと本体ファイルサイズの二重計上を避けます。

`MigrationPlan.requires_rebuild` は手順に `rebuild_table` または `rebuild_fts` が含まれる場合に `True` です。`blocked` の停止理由と `has_destructive` の許可要否も確認します。再構築時は旧・新テーブルや索引が共存する領域、WAL の増加分、バックアップ先の空きに余裕を持たせ、実データに近いコピーでピークを測ってください。
