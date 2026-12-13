from ._accelerator import AcceleratorInfo
from ._markers import CompositeIndex, Indexed, Searchable, UniqueIndexed
from ._migrate import MigrationPlan, MigrationStep
from .core import NyanSQLite
from .core_aio import NyanSQLiteAIO
from .exceptions import (
    AcceleratorUnavailableError,
    AdmissionTimeoutError,
    FieldNotFoundError,
    MigrationError,
    ModelNotRegisteredError,
    NyanSQLiteError,
    QueryValidationError,
    SchemaMismatchError,
    SearchNotEnabledError,
    TableNameCollisionError,
)

__all__ = [
    "NyanSQLite",
    "NyanSQLiteAIO",
    "Indexed",
    "UniqueIndexed",
    "Searchable",
    "CompositeIndex",
    "NyanSQLiteError",
    "AcceleratorInfo",
    "AcceleratorUnavailableError",
    "AdmissionTimeoutError",
    "FieldNotFoundError",
    "ModelNotRegisteredError",
    "SearchNotEnabledError",
    "TableNameCollisionError",
    "QueryValidationError",
    "SchemaMismatchError",
    "MigrationError",
    "MigrationPlan",
    "MigrationStep",
]
__version__ = "2.0.0a1"
