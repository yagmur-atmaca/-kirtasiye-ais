"""Database layer public exports."""
from akademi_ais.database.backup import BackupResult, create_hot_backup
from akademi_ais.database.base import Base
from akademi_ais.database.engine import create_sqlite_engine
from akademi_ais.database.health import (
    DatabaseHealthService,
    EXPECTED_SCHEMA_REVISION,
    EXPECTED_TABLE_NAMES,
    HealthCheckItem,
    HealthReport,
)
from akademi_ais.database.initialization import DatabaseInitService, InitStatus
from akademi_ais.database.session import create_session_factory
from akademi_ais.database.types import MoneyType, RateType, ScaledDecimal, UnitCostType
from akademi_ais.database.unit_of_work import UnitOfWork

__all__ = [
    "BackupResult",
    "Base",
    "DatabaseHealthService",
    "DatabaseInitService",
    "EXPECTED_SCHEMA_REVISION",
    "EXPECTED_TABLE_NAMES",
    "HealthCheckItem",
    "HealthReport",
    "InitStatus",
    "MoneyType",
    "RateType",
    "ScaledDecimal",
    "UnitCostType",
    "UnitOfWork",
    "create_hot_backup",
    "create_session_factory",
    "create_sqlite_engine",
]
