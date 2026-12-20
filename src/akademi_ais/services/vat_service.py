"""VATService — VAT-exclusive/inclusive calculations and period VAT summary & settlement."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.domain.vat_engine import gross_from_net, net_from_gross, vat_amount
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.journal_service import ReportMetadata


@dataclass(frozen=True, slots=True)
class VATReport:
    meta: ReportMetadata
    summary: dict[str, Any]
    net_input_vat: Decimal
    net_output_vat: Decimal
    vat_payable_360: Decimal
    vat_carried_forward_190: Decimal


class VATService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._accounting = AccountingService(session_factory)

    @staticmethod
    def calculate_vat(base: Decimal, rate: Decimal) -> Decimal:
        return vat_amount(base, rate)

    @staticmethod
    def calculate_gross(net: Decimal, rate: Decimal) -> Decimal:
        return gross_from_net(net, rate)

    @staticmethod
    def split_vat_inclusive(gross: Decimal, rate: Decimal) -> tuple[Decimal, Decimal]:
        return net_from_gross(gross, rate)

    def get_vat_report(self, company_id: int, period_id: int) -> VATReport:
        comp = self._accounting.compute_period(company_id, period_id)
        vs = comp.result.vat_summary
        return VATReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B2/B4",
                currency=comp.currency,
            ),
            summary=vs,
            net_input_vat=vs["net_input_vat"],
            net_output_vat=vs["net_output_vat"],
            vat_payable_360=vs["vat_payable_360"],
            vat_carried_forward_190=vs["vat_carried_forward_190"],
        )
