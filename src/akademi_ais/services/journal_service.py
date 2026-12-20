"""JournalService — General Journal reporting with structured metadata and filters."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO
from akademi_ais.services.accounting_service import AccountingService


@dataclass(frozen=True, slots=True)
class ReportMetadata:
    company_id: int
    company_name: str
    period_id: int
    period_code: str
    computed_at: datetime
    balance_stage: str
    currency: str
    filters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class JournalReport:
    meta: ReportMetadata
    rows: list[dict[str, Any]]
    total_debit: Decimal
    total_credit: Decimal

    @property
    def is_balanced(self) -> bool:
        return self.total_debit == self.total_credit


class JournalService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._accounting = AccountingService(session_factory)

    def get_general_journal(
        self,
        company_id: int,
        period_id: int,
        *,
        date_from: date | None = None,
        date_to: date | None = None,
        account_code: str | None = None,
        phase: str | None = None,
        max_stage: int = 5,
    ) -> JournalReport:
        comp = self._accounting.compute_period(company_id, period_id)
        rows = [
            r
            for r in comp.result.journal
            if r["stage"] <= max_stage
            and (date_from is None or (r["voucher_date"] and r["voucher_date"] >= date_from))
            and (date_to is None or (r["voucher_date"] and r["voucher_date"] <= date_to))
            and (account_code is None or r["account_code"] == account_code)
            and (phase is None or r["phase"] == phase)
        ]
        tdr = sum((r["debit"] for r in rows), ZERO)
        tcr = sum((r["credit"] for r in rows), ZERO)
        return JournalReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage=f"B{max_stage}",
                currency=comp.currency,
                filters={
                    "date_from": str(date_from) if date_from else None,
                    "date_to": str(date_to) if date_to else None,
                    "account_code": account_code,
                    "phase": phase,
                    "max_stage": max_stage,
                },
            ),
            rows=rows,
            total_debit=tdr,
            total_credit=tcr,
        )
