"""FixedAssetService — fixed asset register, depreciation schedule, and idempotent booking.

Prevents double-booking depreciation (e.g., FA001 already booked via JV-2026-12-023)
by enforcing a single authoritative DepreciationRecord per (fixed_asset_id, period_id).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, r2
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.domain.closing_engine import period_depreciation
from akademi_ais.models import DepreciationRecord, FixedAsset, Voucher, VoucherLine
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import CrossCompanyError, DuplicateEntityError, PeriodClosedError, ValidationServiceError
from akademi_ais.services.journal_service import ReportMetadata
from akademi_ais.services.master_data.dtos import clean_code, clean_text, validate_money


@dataclass(frozen=True, slots=True)
class FixedAssetScheduleRow:
    code: str
    name_en: str
    name_tr: str
    acquisition_date: date
    cost: Decimal
    method: str
    useful_life_years: int
    period_depreciation: Decimal
    accumulated_depreciation: Decimal
    net_book_value: Decimal
    is_booked_for_period: bool


@dataclass(frozen=True, slots=True)
class FixedAssetReport:
    meta: ReportMetadata
    rows: list[FixedAssetScheduleRow]
    total_cost: Decimal
    total_period_depreciation: Decimal
    total_accumulated_depreciation: Decimal
    total_net_book_value: Decimal


@dataclass(frozen=True, slots=True)
class DepreciationRunResult:
    period_id: int
    booked_count: int
    skipped_already_booked: int
    total_booked_amount: Decimal
    voucher_nos: list[str]


class FixedAssetService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._accounting = AccountingService(session_factory)
        self._audit = AuditService(session_factory)

    def get_fixed_asset_report(self, company_id: int, period_id: int) -> FixedAssetReport:
        comp = self._accounting.compute_period(company_id, period_id)
        with UnitOfWork(self._sf) as uow:
            assets = uow.fixed_assets.list_all(company_id=company_id)
            rows: list[FixedAssetScheduleRow] = []
            for fa in assets:
                d_fa = comp.config.fixed_assets[fa.code]
                calc_dep = period_depreciation(d_fa, comp.config)
                rec = uow.depreciation_records.get_for_asset_period(fa.id, period_id)
                all_recs = uow.depreciation_records.filter(fixed_asset_id=fa.id)
                accum = sum((r.amount for r in all_recs), ZERO)
                if rec is None:
                    # Not yet booked: show expected period depreciation separately from booked accum
                    nbv = r2(fa.cost - accum)
                else:
                    nbv = r2(fa.cost - accum)
                rows.append(
                    FixedAssetScheduleRow(
                        code=fa.code,
                        name_en=fa.name_en,
                        name_tr=fa.name_tr,
                        acquisition_date=fa.acquisition_date,
                        cost=r2(fa.cost),
                        method=fa.method,
                        useful_life_years=fa.useful_life_years,
                        period_depreciation=r2(rec.amount if rec is not None else calc_dep),
                        accumulated_depreciation=r2(accum),
                        net_book_value=nbv,
                        is_booked_for_period=(rec is not None),
                    )
                )

        return FixedAssetReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B4",
                currency=comp.currency,
            ),
            rows=rows,
            total_cost=sum((r.cost for r in rows), ZERO),
            total_period_depreciation=sum((r.period_depreciation for r in rows), ZERO),
            total_accumulated_depreciation=sum((r.accumulated_depreciation for r in rows), ZERO),
            total_net_book_value=sum((r.net_book_value for r in rows), ZERO),
        )

    def post_period_depreciation(self, company_id: int, period_id: int) -> DepreciationRunResult:
        """Idempotently book period depreciation for all unbooked ACTIVE fixed assets.

        If an asset already has a DepreciationRecord for this period (e.g., FA001
        seeded with JV-2026-12-023), it is skipped — guaranteeing zero double-booking.
        """
        with UnitOfWork(self._sf) as uow:
            period = uow.periods.get_by_id(period_id)
            if period is None or period.company_id != company_id:
                raise ValueError(f"Period {period_id} not found for company {company_id}")
            if period.status == "CLOSED":
                raise PeriodClosedError(f"Period '{period.code}' is CLOSED; cannot book depreciation.")

            comp = self._accounting.compute_period_in_uow(uow, company_id, period_id)
            assets = [a for a in uow.fixed_assets.list_all(company_id=company_id) if a.status == "ACTIVE"]

            booked = 0
            skipped = 0
            total_amt = ZERO
            vnos: list[str] = []
            policy = "VUK_FULL_YEAR" if comp.config.full_year_depreciation else "MONTHLY_PRO_RATA"

            for fa in assets:
                if uow.depreciation_records.get_for_asset_period(fa.id, period_id) is not None:
                    skipped += 1
                    continue
                d_fa = comp.config.fixed_assets[fa.code]
                amt = period_depreciation(d_fa, comp.config)
                if amt <= 0:
                    continue

                vno = f"JV-{period.code}-DEP-{fa.code}"
                voucher = uow.vouchers.add(
                    Voucher(
                        company_id=company_id,
                        period_id=period_id,
                        voucher_no=vno,
                        voucher_date=period.end_date,
                        phase="ADJ",
                        voucher_type="DEPRECIATION",
                        source="USER",
                        calc_stage=0,
                        document_ref=f"DEP-{period.code}-{fa.code}",
                        description=f"Period depreciation of {fa.code} ({policy})",
                        status="POSTED",
                        posted_at=datetime.now(timezone.utc),
                    )
                )
                uow.voucher_lines.add(
                    VoucherLine(
                        voucher_id=voucher.id,
                        line_no=1,
                        account_id=fa.expense_account_id,
                        debit=amt,
                        credit=ZERO,
                        line_source="MANUAL",
                        description=f"Depreciation expense {fa.code}",
                    )
                )
                uow.voucher_lines.add(
                    VoucherLine(
                        voucher_id=voucher.id,
                        line_no=2,
                        account_id=fa.contra_account_id,
                        debit=ZERO,
                        credit=amt,
                        line_source="MANUAL",
                        description=f"Accumulated depreciation {fa.code}",
                    )
                )
                uow.depreciation_records.add(
                    DepreciationRecord(
                        fixed_asset_id=fa.id,
                        period_id=period_id,
                        voucher_id=voucher.id,
                        amount=amt,
                        policy_used=policy,
                    )
                )
                booked += 1
                total_amt += amt
                vnos.append(vno)

            if booked > 0:
                self._audit.log_in_uow(
                    uow,
                    company_id=company_id,
                    period_id=period_id,
                    action="DEPRECIATION_BOOKED",
                    entity_type="AccountingPeriod",
                    entity_id=period_id,
                    actor_ref="system_engine",
                    summary=f"Booked depreciation for {booked} asset(s): {total_amt} TRY.",
                    changes={"vouchers": vnos, "total": str(total_amt)},
                )
                uow.commit()

            return DepreciationRunResult(
                period_id=period_id,
                booked_count=booked,
                skipped_already_booked=skipped,
                total_booked_amount=total_amt,
                voucher_nos=vnos,
            )

    def create_fixed_asset(
        self,
        company_id: int,
        *,
        code: str,
        name_tr: str,
        name_en: str = "",
        description: str = "",
        asset_account_code: str = "255",
        contra_account_code: str = "257",
        expense_account_code: str = "770",
        cost: Decimal,
        acquisition_date: date,
        useful_life_years: int,
        method: str = "STRAIGHT_LINE",
    ) -> int:
        """Create a fixed asset master card ONLY (does NOT generate an accounting voucher)."""
        c = clean_code(code, "Asset Code")
        ntr = clean_text(name_tr, "Turkish Asset Name", required=True, max_len=160)
        nen = clean_text(name_en, "English Asset Name", max_len=160) or ntr
        desc = clean_text(description, "Description", max_len=300)
        cost_dec = validate_money(cost, "Acquisition Cost", allow_zero=False)
        life = int(useful_life_years)
        if life <= 0:
            raise ValidationServiceError("Useful life years must be positive.", error_code="E06")
        if method != "STRAIGHT_LINE":
            raise ValidationServiceError(f"Unsupported depreciation method: {method}", error_code="E03")

        with UnitOfWork(self._sf) as uow:
            if uow.fixed_assets.get_by_code(company_id, c) is not None:
                raise DuplicateEntityError(f"Fixed asset code '{c}' already exists.", error_code="E08")
            a_acc = uow.accounts.get_by_code(company_id, asset_account_code)
            c_acc = uow.accounts.get_by_code(company_id, contra_account_code)
            e_acc = uow.accounts.get_by_code(company_id, expense_account_code)
            if a_acc is None or c_acc is None or e_acc is None:
                raise CrossCompanyError("Asset, accumulated depreciation, or expense account not found in active company.")
            fa = uow.fixed_assets.add(
                FixedAsset(
                    company_id=company_id,
                    code=c,
                    name_tr=ntr,
                    name_en=nen,
                    description=desc,
                    asset_account_id=a_acc.id,
                    contra_account_id=c_acc.id,
                    expense_account_id=e_acc.id,
                    cost=cost_dec,
                    acquisition_date=acquisition_date,
                    useful_life_years=life,
                    method=method,
                    status="ACTIVE",
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="FIXED_ASSET_CREATED",
                entity_type="FixedAsset",
                entity_id=fa.id,
                summary=f"Created fixed asset card '{c}' ({ntr}) cost={cost_dec} TRY (no accounting voucher posted).",
            )
            uow.commit()
            return fa.id
