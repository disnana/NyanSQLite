class NyanSQLiteError(Exception):
    """NyanSQLiteのベース例外クラス"""
    pass

class FieldNotFoundError(NyanSQLiteError):
    """モデルに存在しないフィールドが指定された場合にスローされます"""
    pass

class ModelNotRegisteredError(NyanSQLiteError):
    """db.register() されていないモデルを操作しようとした場合にスローされます"""
    pass

class SearchNotEnabledError(NyanSQLiteError):
    """Searchable[str] が定義されていないモデルで search() を実行した場合にスローされます"""
    pass

class TableNameCollisionError(NyanSQLiteError):
    """異なる2つのモデルが同じテーブル名にマッピングされた場合にスローされます.

    CamelCase の正規化により、意図しないテーブル名の衝突が生じるケースを防ぎます。
    例: UserAuth と User_Auth は両方とも user_auth になる"""
    pass


class SchemaMismatchError(NyanSQLiteError):
    """The existing table does not match the registered Pydantic model."""

    pass

class MigrationError(NyanSQLiteError):
    """Raised when a migration is blocked, needs ``allow_destructive=True``, or fails and is rolled back."""

    pass

class QueryValidationError(NyanSQLiteError):
    """未対応のフィルタ式や負の limit など、クエリの指定が不正な場合の例外です。"""
    pass


class AdmissionTimeoutError(NyanSQLiteError, TimeoutError):
    """The async operation timed out before admission. No SQLite call was submitted."""


class AcceleratorUnavailableError(NyanSQLiteError):
    """The selected optional accelerator is missing, broken or incompatible."""
