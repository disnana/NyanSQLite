# 例外クラス

NyanSQLite が公開する例外は次のとおりです。

| 例外 | 発生する場面 |
| --- | --- |
| `NyanSQLiteError` | 以下のライブラリ固有例外の基底クラス |
| `ModelNotRegisteredError` | 未登録モデルを操作した |
| `FieldNotFoundError` | モデルにないフィールドを指定した |
| `QueryValidationError` | 検索条件やページング指定が不正 |
| `SearchNotEnabledError` | 全文検索対象のないモデルで `search()` した |
| `TableNameCollisionError` | 異なるモデルが同じテーブル名に対応した |
| `SchemaMismatchError` | 既存テーブルと登録するモデルのスキーマが異なる |
| `MigrationError` | 移行の実行条件やバックアップ先に問題がある |
| `AcceleratorUnavailableError` | [開発版の Rust 拡張](accelerator.md)を `"rust"` で指定して未導入、または `"auto"`・`"rust"` で拡張が読み込めないか互換性がない。DB を開く前に発生 |
| `AdmissionTimeoutError` | [RC3 の非同期受付](scale_options.md)で待機期限を超えたか、満杯時に即時拒否された。`TimeoutError` も継承 |

[ストリーミング](streaming.md) で不正なページ指定、主キー型、列リストを使うと `QueryValidationError`、別スレッドや別タスクで反復すると `RuntimeError` になります。主キー定義と実テーブルの不一致は `SchemaMismatchError` です。[登録後の列変更](error_handling.md) は参照時にバックエンドの例外になることがあります。

モデルの入力・更新値の検証には Pydantic の `ValidationError` が使われます。SQLite 自体のエラーは APSW または `sqlite3` の例外として届き、`NyanSQLiteError` には包まれません。

## RC3 で呼び出し元が区別する例外

- `max_pending_operations` を指定せずに `admission_timeout` の秒数を設定した場合や、`busy_timeout_ms` が範囲外の場合は接続前に `ValueError` になります。
- `stream_many(require_all=True)` は、欠損キーを含むページを返す前に `KeyError` になります。既に出力したページは残ります。

- [読み取り API](read_options.md) の `get_many(require_all=True)` で欠損したキーは `KeyError`、`select_as()` の結果が不正なら `pydantic.ValidationError` です。
- `aggregate()` で対象列に想定外の保存型があると `SchemaMismatchError` になります。整数の合計が扱える範囲を超えれば SQLite の例外です。
- 空列の `select()`、ストリームの条件キーの重複、行によって異なる値が必要な一括更新は `QueryValidationError` になります。従来の `query()` で既知の列に未知の演算子を付けた場合などは `ValueError` です。
- `UserAuth` と `User_auth` のように異なるクラスが同じ表名に変換される場合は、変換後の名前が違うようにクラス名を選んでください。`__tablename__` の指定では変更できません。

1.3.0rc3（リリース候補）では、以下のように例外の基底クラスをパッケージから直接読み込めます。1.2.1 でも動くコードには `from nyansqlite.exceptions import NyanSQLiteError` を使います。

```python
from pydantic import ValidationError
from nyansqlite import NyanSQLiteError, SchemaMismatchError

try:
    # モデル登録や操作
    ...
except SchemaMismatchError:
    # 明示的なスキーマ移行が必要
    ...
except ValidationError:
    # モデルの値が不正
    ...
except NyanSQLiteError:
    # その他のライブラリ固有エラー
    ...
```
