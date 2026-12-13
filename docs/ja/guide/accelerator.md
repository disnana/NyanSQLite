# 任意の Rust アクセラレーター

**`2.0.0a1` は追加の比較試験に使う未公開の開発ビルドです。** [1.x 向けの一括挿入の試作](https://github.com/disnana/NyanSQLite/pull/27)を含み、その上に任意の Rust 拡張を追加しています。`1.3.0rc3` や 1.x の試作には拡張がなく、`accelerator` 引数も使えません。

## ソースから試す

`native/` を含む `2.0.0a1` のソース直下で、専用の仮想環境（CPython 3.9 以上）を有効にします。Python 版だけなら 1 行目で完了です。Rust 拡張を試す場合は安定版の Rust、Cargo、システムのリンカーを用意し、同じ環境で 2 行目も実行します。

```bash
python -m pip install .
python -m pip install ./native
```

2 行目は別パッケージ `nyansqlite-native`（`0.1.0a1`）の wheel をローカルでビルドしてインストールします。拡張は PyPI 未公開です。対象は GIL を有効にした通常の CPython です。

## 接続ごとに選ぶ

`NyanSQLite` と `NyanSQLiteAIO` のどちらでもキーワード引数で指定します。接続を開き直すときに設定を変えられます。既存の SQLite ファイルやモデルをそのまま使えます。拡張用にモデル名を変更する必要もありません。

| `accelerator` | 選ぶ場面 | 接続時の動作 |
| --- | --- | --- |
| `"python"` | 従来どおり使う、比較の基準にする | 既定値。拡張をインポートしません。 |
| `"auto"` | 拡張がない環境でも同じコードを使う | 拡張があれば Rust、拡張自体がなければ Python を使います。 |
| `"rust"` | 動作確認や計測で Rust を必須にする | 拡張がなければ `AcceleratorUnavailableError` になります。 |

拡張が壊れている、読み込みに必要な依存関係が欠けている、または本体と互換性がない場合は、`"auto"` と `"rust"` のどちらでも DB を開く前に `AcceleratorUnavailableError` になります。本体と拡張を同じソースから同じ環境に入れ直してください。Python で続ける場合は明示的に `"python"` を選びます。接続後の処理が失敗しても、別の実装で自動的に再実行することはありません。

## 同じファイルを開き直して確認する

次の例は一時ファイルに 1 件保存し、`"auto"` で開き直して 64 件追加します。重複した ID と存在しない ID の結果を確認してから、既定の Python 版で 65 件あることを確かめます。

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from nyansqlite import NyanSQLite
from pydantic import BaseModel


class Product(BaseModel):
    id: int
    name: str


with TemporaryDirectory() as directory:
    path = str(Path(directory) / "catalog.db")
    with NyanSQLite(path) as db:
        db.register(Product)
        db.insert(Product(id=1, name="Tea"))

    with NyanSQLite(path, accelerator="auto") as db:
        db.register(Product)
        info = db.accelerator_info
        print(db.backend, info.requested, info.active, info.version, info.reason)
        assert db.accelerator == info.active
        db.insert_many([Product(id=i, name=f"Item {i}") for i in range(2, 66)])
        ids = list(range(65, 0, -1))
        rows = db.get_many(Product, ids + [65, 99], chunk_size=16)
        assert [row.id if row is not None else None for row in rows] == ids + [65, None]
        assert rows[0] is rows[-2]

    with NyanSQLite(path) as db:
        db.register(Product)
        assert db.count(Product) == 65
```

`db.backend` は SQLite ドライバー名（`"apsw"` または `"sqlite3"`）、`db.accelerator` は実際に選ばれた `"python"` または `"rust"` です。読み取り専用の `db.accelerator_info`（`AcceleratorInfo`）で、指定値 `requested`、有効値 `active`、拡張のバージョン `version`、選択理由 `reason` を確認できます。非同期版でも `await` は不要です。

この例で `"auto"` を指定すると、拡張ありの場合は `rust 0.1.0a1 available`、未導入の場合は `python None not-installed` と表示されます。`"python"` や `"rust"` を明示した場合の `reason` は `"explicit"` です。

## 非同期版で Rust を指定する

拡張を導入した環境で単独で実行できます。次の例では文字列の主キーを 2 件ずつ読み、ページをまたぐ重複も指定順に返します。

```python
import asyncio

from nyansqlite import NyanSQLiteAIO
from pydantic import BaseModel


class Label(BaseModel):
    __nyan_primary_key__ = "code"
    code: str


async def main():
    async with NyanSQLiteAIO(accelerator="rust") as db:
        assert db.accelerator == "rust"
        await db.register(Label)
        await db.insert_many([Label(code="A"), Label(code="B")])
        keys = iter(["B", "A", "B", "C"])
        async with db.stream_many(Label, keys, page_size=2) as rows:
            codes = [row.code if row is not None else None async for row in rows]
        assert codes == ["B", "A", "B", None]


asyncio.run(main())
```

## Rust が処理する範囲

- [`get_many()`](read_options.md) と [`stream_many()`](scale_options.md) では、単一の主キー（`int`、`str`、`bytes`）の検証、検索用の重複排除、結果の並べ直しを補助します。欠損時の `None` や `require_all=True` の扱いは同じです。
- [`insert_many()`](best_practices.md) では、列を直接取り出せるモデルを組み込みの `list` で渡すと、Rust で行を組み立てます。独自のシリアライザーやフィールド除外を使うモデルには従来の `model_dump()` を使います。
- `query()` や `get_many()` などが複数のモデルを返すときは、条件に応じて Rust が各列の値をモデルのフィールドに対応付け、1 行ずつ検証を呼び出します。
- 拡張は SQLite を別途リンクしません。SQL の生成と実行、Pydantic の検証、シリアライズ、トランザクションは既存の処理を使います。アプリ側の暗号化もそのまま維持してください。

## 両モードで共通の SQL 処理

同期版の `Product` の例では重複を除くと 66 個の検索キーが残ります。`get_many()` は 16 件ずつの 4 回の検索に同じ SQL を使い、最後の 2 件には短い SQL を作ります。値は毎回バインドします。モデルへの変換では、全チャンクから取得した 65 行をまとめて処理した後に、重複と欠損を含む入力順に戻します。

Python と Rust の両モードで、`__in` と `get_many()` が使う `IN` 句のプレースホルダー列を最大 64 パターンまで保持します。対象は `?` が 1,024 個以下の文字列です。このキャッシュには列名、検索値、結果は入りません。SQLite の変数上限や `chunk_size` の意味も変わりません。

## Pydantic Core と GIL

`accelerator="python"` でも、対象モデルの複数行の読み取りには Rust で実装された Pydantic Core の `SchemaValidator.validate_python()` を直接使います。同期版・非同期版とも、Rust が有効で処理する行数が十分に多く、登録時と現在のバリデーターが同一なら、Rust が各行を辞書にまとめて同じ検証を取得順に呼び出します。少数の行は従来の経路を使います。切り替える行数は開発中に変わる場合があります。

- 省略するのは、値をそのまま返す内部関数そのものの呼び出しだけです。独自の列変換やフィールド検証も順番どおりに実行し、失敗した行で停止します。
- 独自のコンストラクターやモデルバリデーター、`model_post_init()`、`default_factory` などを使うモデルは、従来どおりコンストラクターを通します。`model_rebuild()` で登録時のバリデーターが置き換わった場合も同様です。`select_as()` も従来の返却モデルの検証を使います。

今回の拡張は Python の辞書やモデルの属性にアクセスし、Python の変換関数を呼び出します。通常の CPython ではこれらの操作にグローバルインタープリターロック（GIL）が必要です。`"rust"` を選んでも、この処理中に GIL は解放されません。`NyanSQLiteAIO` も 1 接続での SQL 実行は直列です。

速度は入力件数、重複率、モデルの変換コストやディスク待ちに左右されます。比較するときは同じデータとドライバーで `"python"` と `"rust"` を明示し、結果の一致を確かめてから、全件を消費するまでの時間を測ります。

## 自分の環境で比較する

本体と拡張をインストールし、リポジトリのルートで実行します。

```bash
python scripts/benchmark_accelerator.py
```

一時的なメモリ DB で 4,096 行の挿入と一覧、4,096 キーの取得を比べます。取得はヒット率を 75% に揃え、キーが 32 種類の場合とすべて異なる場合を分けます。保存内容、順序、欠損、重複キーの参照を照合し、各方式を交互に 8 回測ります。JSON の `median_us` は同期 API が返るまでの時間の中央値（マイクロ秒）、`python_over_rust` が 1 を超えると Rust の方が短かったことを示します。

重複の多い一括取得を最初の比較対象にできます。数件の検索、独自の列変換が多いモデル、ディスク待ちが長い書き込みでは、実際のデータと保存先で測ってから選んでください。このスクリプトはディスクへの永続化や同時実行を測定しません。
