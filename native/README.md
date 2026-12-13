# NyanSQLite native helpers

Optional CPython extension for NyanSQLite 2.0.0a1. This development build accelerates primary key processing and eligible batch insert conversions. It never opens a database, links SQLite, runs SQL, or owns transactions. Keep the default Python implementation for applications that do not need the extension.

## Local installation

Use a virtual environment with CPython 3.9 or newer, a current stable Rust toolchain and a system linker. From the NyanSQLite repository root run the following commands.

```sh
python -m pip install .
python -m pip install ./native
python -c "from nyansqlite import NyanSQLite; db = NyanSQLite(accelerator='rust'); print(db.backend, db.accelerator_info); db.close()"
```

The separate distribution is named `nyansqlite-native` and imports as `nyansqlite_native`. Only install the companion built from this project. The development builds are available as local wheels. The extension's functions are internal. Use the client API to preserve validation, ordered missing-key handling, transaction boundaries and database errors.

## Build a wheel

```sh
python -m pip install "maturin==1.16.0"
cd native
cargo fmt --check
cargo clippy --release --locked -- -D warnings
maturin build --release --locked --out ../dist
```

The wheel uses the CPython stable ABI starting with 3.9. Select a wheel matching your operating system, architecture and libc. Standard GIL builds are the target. Support for free-threaded CPython and other interpreters is unverified.

## 日本語

NyanSQLite 2.0.0a1 の任意拡張です。標準の Python 経路は Rust を必要としません。上記の手順でこのソースから導入後、同期・非同期ともコンストラクタに `accelerator="rust"` を指定できます。拡張が未導入の環境でも同じコードを使うときは `"auto"` を選択します。運用中の処理失敗は別実装で再試行しません。接続、SQL、データ型の検証、コミットとロールバックは引き続き NyanSQLite が管理します。
