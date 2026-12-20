"""ReconciliationService — R01–R18 internal controls and validation persistence."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.models import ValidationResult
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.journal_service import ReportMetadata


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    meta: ReportMetadata
    controls: list[dict[str, Any]]
    all_passed: bool
    passed_count: int
    failed_count: int
    valid_voucher_count: int
    invalid_voucher_count: int
    voucher_errors: dict[str, list[str]]


class ReconciliationService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._accounting = AccountingService(session_factory)

    def run_reconciliation(
        self,
        company_id: int,
        period_id: int,
        *,
        persist_results: bool = False,
    ) -> ReconciliationReport:
        comp = self._accounting.compute_period(company_id, period_id)
        res = comp.result

        if persist_results:
            with UnitOfWork(self._sf) as uow:
                uow.session.execute(delete(ValidationResult).where(ValidationResult.period_id == period_id))
                for ctl in res.reconciliation:
                    uow.validation_results.add(
                        ValidationResult(
                            period_id=period_id,
                            voucher_id=None,
                            error_code=ctl["control_id"],
                            severity="PASS" if ctl["status"] == "PASS" else "FAIL",
                            message=f"{ctl['control_name']} ({ctl['evidence']})",
                            resolved=(ctl["status"] == "PASS"),
                        )
                    )
                uow.commit()

        passed = sum(1 for c in res.reconciliation if c["status"] == "PASS")
        failed = len(res.reconciliation) - passed
        verr_clean = {vno: sorted(codes) for vno, codes in res.voucher_errors.items() if codes}
        return ReconciliationReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B0-B5",
                currency=comp.currency,
            ),
            controls=res.reconciliation,
            all_passed=(failed == 0),
            passed_count=passed,
            failed_count=failed,
            valid_voucher_count=len(res.valid_vouchers),
            invalid_voucher_count=len(res.invalid_vouchers),
            voucher_errors=verr_clean,
        )
