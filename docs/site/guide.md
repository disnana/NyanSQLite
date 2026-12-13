# NyanSQLite ドキュメント

Pydanticモデルをそのままデータベーススキーマとして利用できる、型安全で高性能なSQLiteラッパー。

[1.3.0rc3 の変更点](./changelog) · [RC3 の実行例](./scale_options) · [一覧・集計とページ送り](./read_options) · [モデルと指定列の読み分け](./streaming)

## 目次

- [コンセプト](#concept)
- [インストール](#インストール)
- [クイックスタート](#クイックスタート)
- [ガイド](#guide)
  - [チュートリアル](./tutorial)
  - [バリデーション](./validation)
  - [非同期サポート](./async)
  - [一覧・集計とページ送り](./read_options)
  - [大量の行の読み取り](./streaming)
  - [RC3 の主キー取得・受付制限・容量確認](./scale_options)
  - [Rust アクセラレーター（開発版）](./accelerator)
  - [トランザクション](./transactions)
  - [エラーハンドリング](./error_handling)
  - [ベストプラクティス](./best_practices)
  - [暗号化](./encryption)
  - [例外クラス](./exceptions)
- [APIリファレンス](#apiリファレンス)
  - [NyanSQLite](./api)

---

## コンセプト {#concept}

### 課題

従来のデータベースソリューションはSQLの学習、接続管理、シリアライズの手動処理が必要です。また、データの整合性を保つためのバリデーションコードを別途記述する必要があります。

### 解決策

**NyanSQLite**はPydanticモデルをSQLiteのテーブルに直接マッピングし、このギャップを埋めます：

1. **型安全**: Pydanticの型ヒントをそのままデータベーススキーマとして利用。
2. **自動シリアライズ**: dictやlist、datetimeなどの複雑な型を自動的にシリアライズ/デシリアライズ。
3. **Djangoライクなクエリ**: 直感的な構文で複雑な検索を実現。
4. **高速な全文検索**: SQLiteのFTS5をサポート。
5. **非同期サポート**: `asyncio` ネイティブな `NyanSQLiteAIO` クラスを提供。

### 設計原則

1. **トランザクション**　`atomic()` 内の書き込みは外側のトランザクションがコミットすると確定します。
2. **接続の共有**　同期版は `threading.RLock`、非同期版は同じイベントループ内の非同期ロックで接続へのアクセスを直列化します。
3. **設定不要**: パフォーマンス最適化された合理的なデフォルト（WALモード等）。

---

## インストール

**未公開の `2.0.0a1`** は、追加の比較試験用に先行の 1.x 向け試作を含む開発ビルドです。[任意の Rust 拡張の導入手順と実行例](./accelerator)を参照してください。

安定版を新しい仮想環境にインストールする場合は、以下を実行します。

```bash
python -m pip install nyansqlite
```

Python 3.9 以上に対応し、`apsw>=3.40.0.0` と `pydantic>2.0.0` がインストールされます。

**リリース候補 1.3.0rc3（未公開、2026-12-13）** を試すには、別の仮想環境を有効にし、RC3 のソース直下で実行します。

```bash
python -m pip install .
python -c "import nyansqlite; print(nyansqlite.__version__)"  # 1.3.0rc3
```

安定版 1.2.1 と RC1 からの更新では、既存 DB のコピーを作り、既定の `register()` で確認します。特に `Optional[UniqueIndexed[int]]` などの型と索引の解釈が変わります。自動移行を有効にする前に、列型、重複、既存の全文検索用テーブルを照合してください。アプリで `orjson` を直接使う場合は依存関係に追加してください。

---

## クイックスタート

### 基本的な使い方

```python
from pydantic import BaseModel
from nyansqlite import NyanSQLite, Indexed, Searchable

# 1. スキーマ定義
class Article(BaseModel):
    id: int                      # idフィールドが自動的に主キーになります
    author: Indexed[str]         # インデックス付きカラム
    title: Searchable[str]       # 全文検索対象
    body: Searchable[str]        # 全文検索対象
    views: int = 0

# 2. DB初期化＆テーブル作成
db = NyanSQLite(":memory:")
db.register(Article)

# 3. データ挿入
db.insert(Article(
    id=1,
    author="neko",
    title="SQLite 入門",
    body="NyanSQLiteで簡単にデータ管理ができます。"
))

# 4. クエリ実行
articles = db.query(Article, author="neko", views__gte=0)

# 5. 全文検索
results = db.search(Article, "SQLite")
for hit in results:
    print(f"Found: {hit.title}")

db.close()
```

---

## ガイド {#guide}

詳細な情報は以下のガイドを参照してください：

- **[チュートリアル](./tutorial)**: 複数テーブルや高度な機能を含む詳細な例。
- **[バリデーション](./validation)**: Pydanticによるスキーマ検証とデータ型の扱い。
- **[非同期サポート](./async)**: 非同期環境での使用方法。
- **[一覧・集計とページ送り](./read_options)** — 型付き一覧、数値の集計、入力順の明細、次のページを取得する。
- **[大量の行の読み取り](./streaming)** — 整数主キー順にモデルや指定列を1件ずつ処理する。
- **[RC3 の主キー取得・受付制限・容量確認](./scale_options)** — キー列を順に処理し、混雑時の待ち時間と移行時の空き容量を確認する。
- **[トランザクション](./transactions)**: データの整合性と一括書き込みの最適化。
- **[エラーハンドリング](./error_handling)**: 例外処理とトラブルシューティング。
- **[ベストプラクティス](./best_practices)**: 本番環境での推奨パターン。
- **[暗号化](./encryption)** — アプリ側でフィールドを暗号化する例です。ライブラリに透過暗号化機能はありません。
- **[例外クラス](./exceptions)**: 例外クラスの詳細リファレンス。

---

## APIリファレンス

全クラス・メソッドの完全なドキュメント。

- **[NyanSQLite](./api)**
