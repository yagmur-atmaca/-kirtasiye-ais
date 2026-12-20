"""LedgerService — General Ledger, Trial Balances (unadjusted/adjusted/post-closing), and Party Sub-ledgers."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO
from akademi_ais.domain.ledger_engine import general_ledger
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.journal_service import ReportMetadata


@dataclass(frozen=True, slots=True)
class GeneralLedgerReport:
    meta: ReportMetadata
    accounts: dict[str, dict[str, Any]]
    total_debit: Decimal
    total_credit: Decimal


@dataclass(frozen=True, slots=True)
class TrialBalanceReport:
    meta: ReportMetadata
    tb_type: str
    rows: list[dict[str, Any]]
    totals: dict[str, Decimal]

    @property
    def is_balanced(self) -> bool:
        return (
            self.totals["debit"] == self.totals["credit"]
            and self.totals["debit_balance"] == self.totals["credit_balance"]
        )


@dataclass(frozen=True, slots=True)
class PartyLedgerReport:
    meta: ReportMetadata
    customers: dict[str, dict[str, Any]]
    suppliers: dict[str, dict[str, Any]]
    customer_subledger_total: Decimal
    gl_120_balance: Decimal
    supplier_subledger_total: Decimal
    gl_320_balance: Decimal

    @property
    def ar_reconciled(self) -> bool:
        return self.customer_subledger_total == self.gl_120_balance

    @property
    def ap_reconciled(self) -> bool:
        return self.supplier_subledger_total == self.gl_320_balance


class LedgerService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._accounting = AccountingService(session_factory)

    def get_general_ledger(
        self,
        company_id: int,
        period_id: int,
        *,
        account_code: str | None = None,
        max_stage: int = 5,
    ) -> GeneralLedgerReport:
        comp = self._accounting.compute_period(company_id, period_id)
        led = general_ledger(comp.config, comp.result.journal, max_stage=max_stage)
        if account_code is not None:
            led = {k: v for k, v in led.items() if k == account_code}
        tdr = sum((g["total_debit"] for g in led.values()), ZERO)
        tcr = sum((g["total_credit"] for g in led.values()), ZERO)
        return GeneralLedgerReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage=f"B{max_stage}",
                currency=comp.currency,
                filters={"account_code": account_code, "max_stage": max_stage},
            ),
            accounts=led,
            total_debit=tdr,
            total_credit=tcr,
        )

    def get_trial_balance(
        self,
        company_id: int,
        period_id: int,
        *,
        tb_type: Literal["unadjusted", "adjusted", "post_closing", "after_closing_entry"] = "adjusted",
    ) -> TrialBalanceReport:
        stage_map = {
            "unadjusted": "B0",
            "adjusted": "B3",
            "post_closing": "B4",
            "after_closing_entry": "B5",
        }
        comp = self._accounting.compute_period(company_id, period_id)
        tb = comp.result.trial_balances[tb_type]
        return TrialBalanceReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage=stage_map[tb_type],
                currency=comp.currency,
                filters={"tb_type": tb_type},
            ),
            tb_type=tb_type,
            rows=tb["rows"],
            totals=tb["totals"],
        )

    def get_party_ledgers(
        self,
        company_id: int,
        period_id: int,
        *,
        party_code: str | None = None,
    ) -> PartyLedgerReport:
        comp = self._accounting.compute_period(company_id, period_id)
        pl = comp.result.party_ledgers
        customers = {k: v for k, v in pl.items() if v["type"] == "CUSTOMER" and (party_code is None or k == party_code)}
        suppliers = {k: v for k, v in pl.items() if v["type"] == "SUPPLIER" and (party_code is None or k == party_code)}
        all_cust_tot = sum((v["balance"] for v in pl.values() if v["type"] == "CUSTOMER"), ZERO)
        all_supp_tot = sum((v["balance"] for v in pl.values() if v["type"] == "SUPPLIER"), ZERO)
        B4 = comp.result.stages["B4"]
        return PartyLedgerReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B4",
                currency=comp.currency,
                filters={"party_code": party_code},
            ),
            customers=customers,
            suppliers=suppliers,
            customer_subledger_total=all_cust_tot,
            gl_120_balance=B4.get("120", ZERO),
            supplier_subledger_total=all_supp_tot,
            gl_320_balance=-B4.get("320", ZERO),
        )
