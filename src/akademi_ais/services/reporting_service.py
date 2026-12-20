"""FinancialReportingService — Income Statement (B3), Balance Sheet (B4), SOCE, and 23 KPIs."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.journal_service import ReportMetadata


@dataclass(frozen=True, slots=True)
class IncomeStatementReport:
    meta: ReportMetadata
    rows: list[dict[str, Any]]
    figures: dict[str, Decimal]


@dataclass(frozen=True, slots=True)
class BalanceSheetReport:
    meta: ReportMetadata
    lines: dict[str, dict[str, Any]]
    groups: dict[str, Decimal]
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    total_liabilities_equity: Decimal
    difference: Decimal

    @property
    def is_balanced(self) -> bool:
        return self.difference == Decimal("0.00")


@dataclass(frozen=True, slots=True)
class EquityChangesReport:
    meta: ReportMetadata
    rows: dict[str, dict[str, Decimal]]


@dataclass(frozen=True, slots=True)
class DashboardKPIReport:
    meta: ReportMetadata
    kpis: dict[str, Any]


class FinancialReportingService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._accounting = AccountingService(session_factory)

    def get_income_statement(self, company_id: int, period_id: int) -> IncomeStatementReport:
        comp = self._accounting.compute_period(company_id, period_id)
        return IncomeStatementReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B3",
                currency=comp.currency,
            ),
            rows=comp.result.income_statement,
            figures=comp.result.figures,
        )

    def get_balance_sheet(self, company_id: int, period_id: int) -> BalanceSheetReport:
        comp = self._accounting.compute_period(company_id, period_id)
        bs = comp.result.balance_sheet
        return BalanceSheetReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B4",
                currency=comp.currency,
            ),
            lines=bs["lines"],
            groups=bs["groups"],
            total_assets=bs["total_assets"],
            total_liabilities=bs["total_liabilities"],
            total_equity=bs["total_equity"],
            total_liabilities_equity=bs["total_liabilities_equity"],
            difference=bs["difference"],
        )

    def get_equity_changes(self, company_id: int, period_id: int) -> EquityChangesReport:
        comp = self._accounting.compute_period(company_id, period_id)
        return EquityChangesReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B4",
                currency=comp.currency,
            ),
            rows=comp.result.equity_changes,
        )

    def get_dashboard_kpis(self, company_id: int, period_id: int) -> DashboardKPIReport:
        comp = self._accounting.compute_period(company_id, period_id)
        return DashboardKPIReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B3/B4",
                currency=comp.currency,
            ),
            kpis=comp.result.kpis,
        )
