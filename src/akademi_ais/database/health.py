"""Database health verification service (11 structural & integrity checks)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.orm import Session

from akademi_ais.models import ALL_MODELS, Account, AccountingPeriod, Company, Product, Voucher, VoucherLine

EXPECTED_SCHEMA_REVISION = "0003_d6_commercial_fields"
EXPECTED_TABLE_NAMES = frozenset(m.__tablename__ for m in ALL_MODELS)


@dataclass(frozen=True, slots=True)
class HealthCheckItem:
    name: str
    status: Literal["HEALTHY", "WARNING", "ERROR"]
    detail: str


@dataclass(slots=True)
class HealthReport:
    overall_status: Literal["HEALTHY", "WARNING", "ERROR"]
    schema_revision: str | None
    table_count: int
    checks: list[HealthCheckItem] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for c in self.checks if c.status == "ERROR")

    @property
    def warning_count(self) -> int:
        return sum(1 for c in self.checks if c.status == "WARNING")


class DatabaseHealthService:
    """Runs 11 non-destructive health and integrity checks against an SQLite Engine."""

    def __init__(self, engine: Engine, expected_revision: str = EXPECTED_SCHEMA_REVISION) -> None:
        self.engine = engine
        self.expected_revision = expected_revision

    def run_all_checks(self) -> HealthReport:
        checks: list[HealthCheckItem] = []
        schema_rev: str | None = None
        business_tables: set[str] = set()

        # 1. Connection check
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1")).scalar_one()
            checks.append(HealthCheckItem("connection", "HEALTHY", "SQLite connection succeeded"))
        except Exception as exc:
            checks.append(HealthCheckItem("connection", "ERROR", f"Connection failed: {exc}"))
            return HealthReport("ERROR", None, 0, checks)

        with self.engine.connect() as conn:
            # 2. PRAGMA integrity_check
            ic_rows = [r[0] for r in conn.execute(text("PRAGMA integrity_check")).fetchall()]
            if ic_rows == ["ok"]:
                checks.append(HealthCheckItem("integrity_check", "HEALTHY", "PRAGMA integrity_check = ok"))
            else:
                checks.append(HealthCheckItem("integrity_check", "ERROR", f"Integrity errors: {ic_rows[:5]}"))

            # 3. PRAGMA foreign_key_check
            fk_rows = conn.execute(text("PRAGMA foreign_key_check")).fetchall()
            if not fk_rows:
                checks.append(HealthCheckItem("foreign_key_check", "HEALTHY", "0 foreign key violations"))
            else:
                checks.append(HealthCheckItem("foreign_key_check", "ERROR", f"{len(fk_rows)} FK violations detected"))

            # 4. Schema revision
            insp = inspect(conn)
            all_tables = set(insp.get_table_names())
            business_tables = all_tables - {"alembic_version", "sqlite_sequence"}
            if "alembic_version" in all_tables:
                schema_rev = conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
                if schema_rev == self.expected_revision:
                    checks.append(HealthCheckItem("schema_revision", "HEALTHY", f"Revision = {schema_rev}"))
                else:
                    checks.append(
                        HealthCheckItem(
                            "schema_revision",
                            "WARNING" if schema_rev else "ERROR",
                            f"Revision '{schema_rev}' != expected '{self.expected_revision}'",
                        )
                    )
            else:
                checks.append(
                    HealthCheckItem("schema_revision", "WARNING", "alembic_version table absent (untracked schema)")
                )

            # 5. Required 19 business tables
            missing = sorted(EXPECTED_TABLE_NAMES - business_tables)
            if not missing:
                checks.append(
                    HealthCheckItem("required_tables", "HEALTHY", f"All {len(EXPECTED_TABLE_NAMES)} tables present")
                )
            else:
                checks.append(HealthCheckItem("required_tables", "ERROR", f"Missing tables: {', '.join(missing)}"))
                return HealthReport("ERROR", schema_rev, len(business_tables), checks)

            # 6. Master references sanity
            company_count = int(conn.execute(text("SELECT COUNT(*) FROM companies")).scalar() or 0)
            account_count = int(conn.execute(text("SELECT COUNT(*) FROM accounts")).scalar() or 0)
            if company_count > 0 and account_count > 0:
                checks.append(
                    HealthCheckItem(
                        "master_references",
                        "HEALTHY",
                        f"{company_count} company(ies), {account_count} accounts",
                    )
                )
            else:
                checks.append(
                    HealthCheckItem(
                        "master_references",
                        "WARNING",
                        f"Database is initialized but unseeded ({company_count} companies, {account_count} accounts)",
                    )
                )

            # 7. Duplicate business keys
            dup_sqls = [
                ("accounts", "SELECT company_id, code, COUNT(*) c FROM accounts GROUP BY company_id, code HAVING c > 1"),
                ("customers", "SELECT company_id, code, COUNT(*) c FROM customers GROUP BY company_id, code HAVING c > 1"),
                ("suppliers", "SELECT company_id, code, COUNT(*) c FROM suppliers GROUP BY company_id, code HAVING c > 1"),
                ("products", "SELECT company_id, code, COUNT(*) c FROM products GROUP BY company_id, code HAVING c > 1"),
                ("vouchers", "SELECT company_id, voucher_no, COUNT(*) c FROM vouchers GROUP BY company_id, voucher_no HAVING c > 1"),
            ]
            dups = []
            for tbl, q in dup_sqls:
                if conn.execute(text(q)).fetchall():
                    dups.append(tbl)
            if not dups:
                checks.append(HealthCheckItem("duplicate_business_keys", "HEALTHY", "0 duplicate business keys"))
            else:
                checks.append(HealthCheckItem("duplicate_business_keys", "ERROR", f"Duplicates in: {', '.join(dups)}"))

            # 8. Invalid period date ranges & overlaps
            bad_dates = int(
                conn.execute(text("SELECT COUNT(*) FROM accounting_periods WHERE start_date >= end_date")).scalar() or 0
            )
            overlaps = int(
                conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM accounting_periods a
                        JOIN accounting_periods b
                          ON a.company_id = b.company_id
                         AND a.id < b.id
                         AND a.start_date <= b.end_date
                         AND a.end_date >= b.start_date
                        """
                    )
                ).scalar()
                or 0
            )
            if bad_dates == 0 and overlaps == 0:
                checks.append(HealthCheckItem("period_date_ranges", "HEALTHY", "All period ranges valid & non-overlapping"))
            else:
                checks.append(
                    HealthCheckItem(
                        "period_date_ranges",
                        "ERROR",
                        f"Invalid ranges={bad_dates}, overlapping pairs={overlaps}",
                    )
                )

            # 9. Decimal serialization round-trip check
            try:
                with Session(self.engine) as session:
                    _ = session.scalars(select(VoucherLine.debit, VoucherLine.credit).limit(50)).all()
                    _ = session.scalars(select(Product.list_price).limit(50)).all()
                checks.append(HealthCheckItem("decimal_serialization", "HEALTHY", "ScaledDecimal deserialization verified"))
            except Exception as exc:
                checks.append(HealthCheckItem("decimal_serialization", "ERROR", f"Deserialization failed: {exc}"))

            # 10. Orphan voucher lines
            orphan_vlines = int(
                conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM voucher_lines vl
                        LEFT JOIN vouchers v ON v.id = vl.voucher_id
                        LEFT JOIN accounts a ON a.id = vl.account_id
                        WHERE v.id IS NULL OR a.id IS NULL
                        """
                    )
                ).scalar()
                or 0
            )
            if orphan_vlines == 0:
                checks.append(HealthCheckItem("orphan_voucher_lines", "HEALTHY", "0 orphan voucher lines"))
            else:
                checks.append(HealthCheckItem("orphan_voucher_lines", "ERROR", f"{orphan_vlines} orphan voucher lines"))

            # 11. Orphan stock movements
            orphan_stock = int(
                conn.execute(
                    text(
                        """
                        SELECT COUNT(*) FROM stock_movements sm
                        LEFT JOIN voucher_lines vl ON vl.id = sm.voucher_line_id
                        LEFT JOIN products p ON p.id = sm.product_id
                        WHERE vl.id IS NULL OR p.id IS NULL
                        """
                    )
                ).scalar()
                or 0
            )
            if orphan_stock == 0:
                checks.append(HealthCheckItem("orphan_stock_movements", "HEALTHY", "0 orphan stock movements"))
            else:
                checks.append(HealthCheckItem("orphan_stock_movements", "ERROR", f"{orphan_stock} orphan stock movements"))

        if any(c.status == "ERROR" for c in checks):
            overall: Literal["HEALTHY", "WARNING", "ERROR"] = "ERROR"
        elif any(c.status == "WARNING" for c in checks):
            overall = "WARNING"
        else:
            overall = "HEALTHY"

        return HealthReport(
            overall_status=overall,
            schema_revision=schema_rev,
            table_count=len(business_tables),
            checks=checks,
        )
