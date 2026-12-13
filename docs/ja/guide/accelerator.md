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

次の例は一時ファイルに 1 件保存し、`"auto"` で開き直して 2 件追加します。重複した ID と存在しない ID の結果を確認してから、既定の Python 版で 3 件あることを確かめます。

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
        db.insert_many([Product(id=2, name="Milk"), Product(id=3, name="Coffee")])
        rows = db.get_many(Product, [3, 1, 3, 9])
        assert [row.name if row is not None else None for row in rows] == [
            "Coffee", "Tea", "Coffee", None
        ]

    with NyanSQLite(path) as db:
        db.register(Product)
        assert db.count(Product) == 3
```

`db.backend` は SQLite ドライバー名（`"apsw"` または `"sqlite3"`）、`db.accelerator` は実際に選ばれた `"python"` または `"rust"` です。読み取り専用の `db.accelerator_info`（`AcceleratorInfo`） で、指定値 `requested`、有効値 `active`、拡張のバージョン `version`、選択理由 `reason` を確認できます。非同期版でも `await` は不要です。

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
- 拡張は SQLite を別途リンクしません。SQL の生成と実行、Pydantic の検証、シリアライズ、トランザクションは既存の処理を使います。アプリ側の暗号化もそのまま維持してください。

## Pydantic Core と GIL

`accelerator="python"` でも、条件を満たすモデルの複数行の読み取りには、Rust で実装された Pydantic Core の `SchemaValidator.validate_python()` を直接使います。独自の初期化処理やモデルバリデーターがある場合は、従来どおりモデルのコンストラクターを呼びます。どちらの経路でも検証を行います。

今回の拡張は Python の辞書やモデルの属性にアクセスし、Python の変換関数を呼び出します。通常の CPython ではこれらの操作にグローバルインタープリターロック（GIL）が必要です。`"rust"` を選んでも、この処理中に GIL は解放されません。`NyanSQLiteAIO` も 1 接続での SQL 実行は直列です。

速度は入力件数、重複率、モデルの変換コストやディスク待ちに左右されます。比較するときは同じデータとドライバーで `"python"` と `"rust"` を明示し、結果の一致を確かめてから、全件を消費するまでの時間を測ります。
