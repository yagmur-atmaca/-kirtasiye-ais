"""Database initialization service (directories, safety checks, Alembic upgrade)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from akademi_ais.core.paths import AppPaths, resolve_app_paths, resolve_resource_path
from akademi_ais.database.engine import create_sqlite_engine
from akademi_ais.database.health import DatabaseHealthService, EXPECTED_SCHEMA_REVISION
from akademi_ais.models import AccountingPeriod, Company

SQLITE_HEADER_MAGIC = b"SQLite format 3\x00"


@dataclass(frozen=True, slots=True)
class InitStatus:
    connected: bool
    db_path: Path | None
    schema_revision: str | None
    health_status: Literal["HEALTHY", "WARNING", "ERROR"]
    active_company_name: str | None
    active_period_code: str | None
    is_demo_loaded: bool
    message: str


def _default_migrations_dir() -> Path:
    # Works seamlessly in both editable/src layout and PyInstaller frozen bundles (_MEIPASS).
    return resolve_resource_path("migrations")


class DatabaseInitService:
    """Safely initializes or connects to an Akademi AIS SQLite database.

    Crucial safety invariant: NEVER deletes or overwrites an existing corrupted
    database file automatically.
    """

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        app_paths: AppPaths | None = None,
        migrations_dir: Path | None = None,
    ) -> None:
        self.app_paths = app_paths or resolve_app_paths()
        self.db_path = db_path if db_path is not None else self.app_paths.db_file
        self.migrations_dir = migrations_dir or _default_migrations_dir()

    def _is_valid_sqlite_file(self, path: Path) -> bool:
        if not path.exists() or path.stat().st_size == 0:
            return True
        with path.open("rb") as fh:
            header = fh.read(16)
        return header == SQLITE_HEADER_MAGIC

    def _run_alembic_upgrade(self, engine: Engine) -> None:
        cfg = Config()
        cfg.set_main_option("script_location", str(self.migrations_dir))
        cfg.set_main_option("path_separator", "os")
        cfg.set_main_option("sqlalchemy.url", f"sqlite:///{self.db_path.as_posix()}")
        cfg.attributes["skip_logging_config"] = True
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")

    def initialize(self, *, run_migrations: bool = True) -> tuple[Engine | None, InitStatus]:
        if self.db_path == self.app_paths.db_file:
            self.app_paths.ensure_all()
        else:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        if self.db_path.exists() and not self._is_valid_sqlite_file(self.db_path):
            return None, InitStatus(
                connected=False,
                db_path=self.db_path,
                schema_revision=None,
                health_status="ERROR",
                active_company_name=None,
                active_period_code=None,
                is_demo_loaded=False,
                message=(
                    f"Database file '{self.db_path.name}' is not a valid SQLite database. "
                    "File was NOT modified; please restore from backup."
                ),
            )

        engine = create_sqlite_engine(self.db_path)
        try:
            # Verify existing file integrity before attempting migrations
            if self.db_path.exists() and self.db_path.stat().st_size > 0:
                with engine.connect() as conn:
                    ic = [r[0] for r in conn.execute(text("PRAGMA integrity_check")).fetchall()]
                if ic != ["ok"]:
                    engine.dispose()
                    return None, InitStatus(
                        connected=False,
                        db_path=self.db_path,
                        schema_revision=None,
                        health_status="ERROR",
                        active_company_name=None,
                        active_period_code=None,
                        is_demo_loaded=False,
                        message=(
                            f"SQLite integrity check failed ({ic[:2]}). "
                            "File was preserved intact; restore from backup."
                        ),
                    )

            if run_migrations:
                self._run_alembic_upgrade(engine)

            health = DatabaseHealthService(engine, EXPECTED_SCHEMA_REVISION).run_all_checks()

            company_name: str | None = None
            period_code: str | None = None
            is_demo = False
            if health.table_count == 19:
                with Session(engine) as session:
                    company = session.scalar(select(Company).order_by(Company.id).limit(1))
                    if company is not None:
                        company_name = company.legal_name
                        is_demo = bool(company.is_demo)
                        period = session.scalar(
                            select(AccountingPeriod)
                            .where(AccountingPeriod.company_id == company.id)
                            .order_by(AccountingPeriod.start_date.desc())
                            .limit(1)
                        )
                        if period is not None:
                            period_code = period.code

            return engine, InitStatus(
                connected=True,
                db_path=self.db_path,
                schema_revision=health.schema_revision,
                health_status=health.overall_status,
                active_company_name=company_name,
                active_period_code=period_code,
                is_demo_loaded=is_demo,
                message="Database initialized and verified.",
            )
        except Exception as exc:
            engine.dispose()
            return None, InitStatus(
                connected=False,
                db_path=self.db_path,
                schema_revision=None,
                health_status="ERROR",
                active_company_name=None,
                active_period_code=None,
                is_demo_loaded=False,
                message=f"Database initialization error: {exc}",
            )
