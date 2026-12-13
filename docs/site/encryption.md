# 暗号化ガイド（計画中）

NyanSQLite 1.3.0rc2 はデータベースファイルの透過的暗号化に対応していません。

以下のアプリ側の暗号化例にはPython 3.10以上と `nyansqlite[encryption]` を使用してください。Python 3.9では、このextraは `cryptography` をインストールしません。

## 現在の状況

NyanSQLiteは標準の SQLite データベースファイル（または APSW の機能範囲内）を使用しており、ライブラリレベルでの暗号化レイヤーは現在実装されていません。

### セキュリティの代替案

下の例ではアプリケーション側で1つの列だけ暗号化します。一時鍵を使うため、この例はメモリ内で完結させています。永続化する場合は鍵を DB と別に保管し、再起動後に同じ鍵で復号できることを検証してください。

```python
from cryptography.fernet import Fernet
from pydantic import BaseModel
from nyansqlite import NyanSQLite

cipher = Fernet(Fernet.generate_key())

class SecretData(BaseModel):
    id: int
    encrypted_payload: str

# データを暗号化して保存
token = cipher.encrypt(b"my-secret-value").decode()
with NyanSQLite(":memory:") as db:
    db.register(SecretData)
    db.insert(SecretData(id=1, encrypted_payload=token))
    stored = db.get(SecretData, id=1)
    assert cipher.decrypt(stored.encrypted_payload.encode()) == b"my-secret-value"
```

## ロードマップ

将来のバージョンでは、以下のような透過的暗号化機能の導入を検討しています：

1. **SQLCipher のサポート**: SQLite 自体を暗号化する業界標準の拡張機能との統合。
2. **透過的フィールド暗号化**: Pydantic モデルのアノテーション（例: `Encrypted[str]`）による自動的なフィールドレベルの暗号化。

暗号化機能に関する進捗や特定の暗号化方式（AES-GCM, ChaCha20等）の要望がある場合は、GitHubのリポジトリにてお知らせください。
