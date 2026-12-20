"""PeriodClosingService — idempotent B0–B5 period closing, lock register, and reopen."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
from typing import Literal

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.domain.closing_engine import STAGE_NAME, STAGE_PHASE, SYSTEM_STAGE, build_closing_register
from akademi_ais.models import PeriodClosing, Voucher
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import AccountingServiceError, ValidationServiceError

STAGE_SPECS = (
    (1, "REFLECTION", "ADJ", "7/A reflection of cost accounts to income statement accounts"),
    (2, "VAT_CLEARING", "ADJ", "VAT settlement 191 / 391"),
    (3, "TAX_PROVISION", "ADJ", "Corporate income tax provision"),
    (4, "CLOSING_PL", "CLP", "Closing of income statement accounts and transfer of net profit"),
    (5, "CLOSING_BS", "CLB", "Closing entry of balance sheet accounts"),
)


@dataclass(frozen=True, slots=True)
class PeriodClosingResult:
    period_id: int
    period_code: str
    status: Literal["CLOSED", "ALREADY_CLOSED"]
    closing_id: int
    net_profit: Decimal
    total_assets: Decimal
    system_vouchers_ensured: int
    controls_passed: bool


class PeriodClosingService:
    """Executes atomic, idempotent B0–B5 period closing and persists lock registers."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._accounting = AccountingService(session_factory)
        self._audit = AuditService(session_factory)

    def ensure_system_headers_in_uow(self, uow: UnitOfWork, company_id: int, period_id: int) -> dict[int, Voucher]:
        """Ensure all 5 SYSTEM closing voucher headers exist for the period without duplicating."""
        period = uow.periods.get_by_id(period_id)
        if period is None or period.company_id != company_id:
            raise ValidationServiceError(f"Period {period_id} not found for company {company_id}.", error_code="E07")

        existing = uow.vouchers.list_by_period(period_id, source="SYSTEM")
        by_stage: dict[int, Voucher] = {}
        for v in existing:
            st = SYSTEM_STAGE.get(v.voucher_type)
            if st is not None and st not in by_stage:
                by_stage[st] = v

        for stage, vtype, phase, desc in STAGE_SPECS:
            if stage in by_stage:
                continue
            vno = f"JV-{period.code}-SYS{stage}"
            v = uow.vouchers.add(
                Voucher(
                    company_id=company_id,
                    period_id=period_id,
                    voucher_no=vno,
                    voucher_date=period.end_date,
                    phase=phase,
                    voucher_type=vtype,
                    source="SYSTEM",
                    calc_stage=stage,
                    document_ref="SYS",
                    description=desc,
                    status="POSTED",
                )
            )
            by_stage[stage] = v
        uow.session.flush()
        return by_stage

    def close_period(self, company_id: int, period_id: int) -> PeriodClosingResult:
        """Atomically validate, reconcile, snapshot fingerprints, and close the period.

        Idempotent: re-calling on an already CLOSED period returns ALREADY_CLOSED
        with zero duplicate vouchers or PeriodClosing records.
        """
        with UnitOfWork(self._sf) as uow:
            period = uow.periods.get_by_id(period_id)
            if period is None or period.company_id != company_id:
                raise ValidationServiceError(f"Period {period_id} not found for company {company_id}.", error_code="E07")

            # Idempotency check: if already CLOSED with an active closing record, do not duplicate
            if period.status == "CLOSED":
                active_closings = [c for c in uow.period_closings.list_for_period(period_id) if c.status == "ACTIVE"]
                if active_closings:
                    cl = active_closings[0]
                    return PeriodClosingResult(
                        period_id=period.id,
                        period_code=period.code,
                        status="ALREADY_CLOSED",
                        closing_id=cl.id,
                        net_profit=cl.net_profit,
                        total_assets=cl.total_assets,
                        system_vouchers_ensured=5,
                        controls_passed=True,
                    )

            sys_headers = self.ensure_system_headers_in_uow(uow, company_id, period_id)

            # Run full engine and sync stock movements inside this atomic transaction
            comp = self._accounting.compute_period_in_uow(
                uow,
                company_id,
                period_id,
                enforce_entry_order=False,
                sync_stock_movements=True,
            )
            res = comp.result

            if res.invalid_vouchers:
                raise ValidationServiceError(
                    f"Cannot close period '{period.code}': invalid vouchers present: {', '.join(res.invalid_vouchers)}.",
                    error_code="E18",
                    details={"invalid_vouchers": res.invalid_vouchers},
                )

            # Verify all reconciliation controls except R18 (reclose_required is resolved by this closing)
            failed_ctls = [
                c["control_id"]
                for c in res.reconciliation
                if c["status"] != "PASS" and c["control_id"] != "R18"
            ]
            if failed_ctls:
                raise ValidationServiceError(
                    f"Cannot close period '{period.code}': reconciliation failed on {', '.join(failed_ctls)}.",
                    error_code="E18",
                    details={"failed_controls": failed_ctls},
                )

            # Supersede any prior ACTIVE closing records (e.g., if period was REOPENED)
            for prev in uow.period_closings.list_for_period(period_id):
                if prev.status == "ACTIVE":
                    prev.status = "SUPERSEDED"

            # Build stable voucher fingerprint register for period lock
            _, d_vouchers, d_lines = comp.config.from_accounting_context(comp.context)
            lines_by_v: dict[str, list] = {}
            for dl in d_lines:
                lines_by_v.setdefault(dl.voucher_no, []).append(dl)
            register = build_closing_register(d_vouchers, lines_by_v, res.valid_vouchers)

            closing = uow.period_closings.add(
                PeriodClosing(
                    period_id=period.id,
                    closing_stage=5,
                    status="ACTIVE",
                    voucher_id=sys_headers[5].id,
                    voucher_register_json=json.dumps(register, ensure_ascii=False),
                    net_profit=res.figures["net_profit"],
                    total_assets=res.balance_sheet["total_assets"],
                    notes=f"Closed B0-B5 ({len(res.valid_vouchers)} valid user vouchers).",
                )
            )
            period.status = "CLOSED"
            period.closed_at = datetime.now(timezone.utc)

            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                period_id=period.id,
                action="PERIOD_CLOSED",
                entity_type="AccountingPeriod",
                entity_id=period.id,
                actor_ref="system_engine",
                summary=f"Closed period {period.code}: Net Profit={closing.net_profit} TRY, Assets={closing.total_assets} TRY.",
                changes={
                    "closing_id": closing.id,
                    "net_profit": str(closing.net_profit),
                    "total_assets": str(closing.total_assets),
                },
            )
            uow.commit()
            return PeriodClosingResult(
                period_id=period.id,
                period_code=period.code,
                status="CLOSED",
                closing_id=closing.id,
                net_profit=closing.net_profit,
                total_assets=closing.total_assets,
                system_vouchers_ensured=len(sys_headers),
                controls_passed=True,
            )

    def reopen_period(self, company_id: int, period_id: int, *, reason: str = "Audit adjustment") -> None:
        """Reopen a CLOSED period (sets status=REOPENED and records audit event)."""
        with UnitOfWork(self._sf) as uow:
            period = uow.periods.get_by_id(period_id)
            if period is None or period.company_id != company_id:
                raise ValidationServiceError(f"Period {period_id} not found.", error_code="E07")
            if period.status != "CLOSED":
                return
            period.status = "REOPENED"
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                period_id=period.id,
                action="PERIOD_REOPENED",
                entity_type="AccountingPeriod",
                entity_id=period.id,
                summary=f"Reopened period {period.code}: {reason}",
                changes={"reason": reason},
            )
            uow.commit()
