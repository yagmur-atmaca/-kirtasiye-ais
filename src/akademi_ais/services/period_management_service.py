"""Phase D8 PeriodManagementService — Period Lifecycle, Closing Wizard Previews, Safe Reopen & Opening Carry-Forward."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, r2
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.models import AccountingPeriod, PeriodClosing, Voucher, VoucherLine
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import DuplicateEntityError, PeriodClosedError, ValidationServiceError
from akademi_ais.services.period_closing_service import PeriodClosingResult, PeriodClosingService


@dataclass(frozen=True, slots=True)
class PeriodListItemDTO:
    id: int
    company_id: int
    code: str
    start_date: date
    end_date: date
    fiscal_year: int
    status: str
    user_voucher_count: int
    draft_voucher_count: int
    system_voucher_count: int
    closed_at: datetime | None
    closing_version: int
    has_opening_transfer: bool


@dataclass(frozen=True, slots=True)
class ClosingPreconditionDTO:
    code: str
    title_tr: str
    title_en: str
    status: str  # PASS | WARNING | FAIL
    blocking: bool
    detail: str


@dataclass(frozen=True, slots=True)
class ClosingPreviewDTO:
    company_id: int
    company_name: str
    period_id: int
    period_code: str
    period_status: str
    data_fingerprint: str
    user_voucher_count: int
    draft_voucher_count: int
    invalid_voucher_count: int
    can_close: bool
    preconditions: list[ClosingPreconditionDTO]
    system_vouchers: list[dict[str, Any]]
    net_sales: Decimal
    cogs: Decimal
    gross_profit: Decimal
    profit_before_tax: Decimal
    tax_expense: Decimal
    net_profit: Decimal
    vat_payable_360: Decimal
    vat_carried_forward_190: Decimal
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity: Decimal
    balance_sheet_diff: Decimal


@dataclass(frozen=True, slots=True)
class OpeningTransferLineDTO:
    line_no: int
    account_code: str
    account_name_tr: str
    debit: Decimal
    credit: Decimal
    party_code: str | None
    product_code: str | None
    quantity: Decimal | None
    description: str


@dataclass(frozen=True, slots=True)
class OpeningTransferPreviewDTO:
    company_id: int
    source_period_id: int
    source_period_code: str
    target_period_id: int
    target_period_code: str
    voucher_no: str
    transfer_date: date
    lines: list[OpeningTransferLineDTO]
    total_debit: Decimal
    total_credit: Decimal
    already_transferred: bool

    @property
    def is_balanced(self) -> bool:
        return self.total_debit == self.total_credit


@dataclass(frozen=True, slots=True)
class OpeningTransferResultDTO:
    voucher_id: int
    voucher_no: str
    target_period_id: int
    line_count: int
    total_debit: Decimal
    total_credit: Decimal


class PeriodManagementService:
    """Manages accounting periods, closing preconditions/previews, safe reopen, and carry-forward opening entries."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._acc = AccountingService(session_factory)
        self._closing = PeriodClosingService(session_factory)
        self._audit = AuditService(session_factory)

    def _compute_period_fingerprint(self, uow: UnitOfWork, company_id: int, period_id: int) -> str:
        """Stable SHA-256 fingerprint of all posted user vouchers/lines in a period (detects stale closing previews)."""
        vouchers = uow.vouchers.list_by_period(period_id, source="USER")
        payload = []
        for v in sorted(vouchers, key=lambda x: (x.voucher_date, x.voucher_no)):
            if v.status not in ("POSTED", "REVERSED"):
                continue
            lines = sorted(v.lines, key=lambda l: l.line_no)
            payload.append(
                {
                    "v": v.voucher_no,
                    "d": v.voucher_date.isoformat(),
                    "s": v.status,
                    "l": [(l.line_no, l.account_id, str(l.debit), str(l.credit)) for l in lines],
                }
            )
        raw = json.dumps(payload, sort_keys=True).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def list_periods(self, company_id: int) -> list[PeriodListItemDTO]:
        with UnitOfWork(self._sf) as uow:
            periods = sorted(uow.periods.list_all(company_id=company_id), key=lambda p: p.start_date)
            items: list[PeriodListItemDTO] = []
            for p in periods:
                vouchers = uow.vouchers.list_by_period(p.id)
                u_cnt = sum(1 for v in vouchers if v.source == "USER" and v.status in ("POSTED", "REVERSED"))
                d_cnt = sum(1 for v in vouchers if v.status == "DRAFT")
                s_cnt = sum(1 for v in vouchers if v.source == "SYSTEM")
                closings = uow.period_closings.list_for_period(p.id)
                has_opn = any(v.voucher_no.startswith("OPN-CF-") for v in vouchers)
                items.append(
                    PeriodListItemDTO(
                        id=p.id,
                        company_id=p.company_id,
                        code=p.code,
                        start_date=p.start_date,
                        end_date=p.end_date,
                        fiscal_year=p.fiscal_year,
                        status=p.status,
                        user_voucher_count=u_cnt,
                        draft_voucher_count=d_cnt,
                        system_voucher_count=s_cnt,
                        closed_at=p.closed_at,
                        closing_version=len(closings),
                        has_opening_transfer=has_opn,
                    )
                )
            return items

    def create_period(
        self,
        *,
        company_id: int,
        code: str,
        start_date: date,
        end_date: date,
        fiscal_year: int | None = None,
    ) -> PeriodListItemDTO:
        clean_code = (code or "").strip()
        if not clean_code:
            raise ValidationServiceError("Period code is required.", error_code="E03")
        if start_date >= end_date:
            raise ValidationServiceError("Period start date must be strictly earlier than end date.", error_code="E07")
        fy = fiscal_year or start_date.year

        with UnitOfWork(self._sf) as uow:
            comp = uow.companies.get_by_id(company_id)
            if comp is None:
                raise ValidationServiceError(f"Company {company_id} not found.", error_code="E03")
            existing = uow.periods.list_all(company_id=company_id)
            for ep in existing:
                if ep.code == clean_code:
                    raise DuplicateEntityError(f"Accounting period '{clean_code}' already exists.", error_code="E08")
                if start_date <= ep.end_date and end_date >= ep.start_date:
                    raise ValidationServiceError(
                        f"Period date range {start_date}..{end_date} overlaps with existing period '{ep.code}' ({ep.start_date}..{ep.end_date}).",
                        error_code="E07",
                    )
            per = uow.periods.add(
                AccountingPeriod(
                    company_id=company_id,
                    code=clean_code,
                    fiscal_year=fy,
                    start_date=start_date,
                    end_date=end_date,
                    status="OPEN",
                )
            )
            uow.session.flush()
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                period_id=per.id,
                action="PERIOD_CREATED",
                entity_type="AccountingPeriod",
                entity_id=per.id,
                summary=f"Created accounting period {per.code} ({start_date}..{end_date}).",
            )
            uow.commit()
            return PeriodListItemDTO(
                id=per.id,
                company_id=per.company_id,
                code=per.code,
                start_date=per.start_date,
                end_date=per.end_date,
                fiscal_year=per.fiscal_year,
                status=per.status,
                user_voucher_count=0,
                draft_voucher_count=0,
                system_voucher_count=0,
                closed_at=None,
                closing_version=0,
                has_opening_transfer=False,
            )

    def preview_period_closing(self, company_id: int, period_id: int) -> ClosingPreviewDTO:
        with UnitOfWork(self._sf) as uow:
            per = uow.periods.get_by_id(period_id)
            if per is None or per.company_id != company_id:
                raise ValidationServiceError(f"Period {period_id} not found for company {company_id}.", error_code="E07")
            vouchers = uow.vouchers.list_by_period(period_id)
            draft_cnt = sum(1 for v in vouchers if v.status == "DRAFT")
            user_cnt = sum(1 for v in vouchers if v.source == "USER" and v.status in ("POSTED", "REVERSED"))
            fp = self._compute_period_fingerprint(uow, company_id, period_id)

        comp = self._acc.compute_period(company_id, period_id)
        res = comp.result
        bs = res.balance_sheet
        figs = res.figures
        vat = res.vat_summary

        preconds: list[ClosingPreconditionDTO] = []
        inv_cnt = len(res.invalid_vouchers)
        preconds.append(
            ClosingPreconditionDTO(
                "PRE-01",
                "Geçersiz Muhasebe Fişi Kontrolü",
                "Invalid Vouchers Check",
                "PASS" if inv_cnt == 0 else "FAIL",
                True,
                "0 invalid vouchers" if inv_cnt == 0 else f"Invalid: {', '.join(res.invalid_vouchers)}",
            )
        )
        preconds.append(
            ClosingPreconditionDTO(
                "PRE-02",
                "Taslak İşlem Kontrolü",
                "Draft Transactions Policy",
                "PASS" if draft_cnt == 0 else "WARNING",
                False,
                "0 draft vouchers" if draft_cnt == 0 else f"{draft_cnt} draft voucher(s) excluded from closing",
            )
        )
        bs_ok = bs["difference"] == ZERO
        preconds.append(
            ClosingPreconditionDTO(
                "PRE-03",
                "Bilanço Denkliği (Aktif = Pasif)",
                "Balance Sheet Equation",
                "PASS" if bs_ok else "FAIL",
                True,
                f"Assets={bs['total_assets']}, L+E={bs['total_liabilities_equity']}, Diff={bs['difference']}",
            )
        )
        failed_ctls = [c for c in res.reconciliation if c["status"] != "PASS" and c["control_id"] != "R18"]
        preconds.append(
            ClosingPreconditionDTO(
                "PRE-04",
                "R01–R17 İç Kontrol & Mutabakat",
                "R01–R17 Reconciliation Controls",
                "PASS" if not failed_ctls else "FAIL",
                True,
                f"{len(res.reconciliation) - len(failed_ctls)}/{len(res.reconciliation)} controls passed"
                if not failed_ctls
                else f"Failed: {', '.join(c['control_id'] for c in failed_ctls)}",
            )
        )

        # Group system period-end journal lines by stage/voucher
        sys_grouped: dict[str, dict[str, Any]] = {}
        for r in res.journal:
            if r["entry_source"] != "SYSTEM_PERIOD_END":
                continue
            vid = r["voucher_id"]
            grp = sys_grouped.setdefault(
                vid,
                {
                    "voucher_id": vid,
                    "stage": r["stage"],
                    "phase": r["phase"],
                    "lines": [],
                    "total_debit": ZERO,
                    "total_credit": ZERO,
                },
            )
            grp["lines"].append(r)
            grp["total_debit"] += r["debit"]
            grp["total_credit"] += r["credit"]

        sys_vouchers = sorted(sys_grouped.values(), key=lambda x: (x["stage"], x["voucher_id"]))
        can_close = all(not (p.blocking and p.status == "FAIL") for p in preconds)

        return ClosingPreviewDTO(
            company_id=company_id,
            company_name=comp.company_name,
            period_id=period_id,
            period_code=comp.period_code,
            period_status=comp.context.period.status,
            data_fingerprint=fp,
            user_voucher_count=user_cnt,
            draft_voucher_count=draft_cnt,
            invalid_voucher_count=inv_cnt,
            can_close=can_close,
            preconditions=preconds,
            system_vouchers=sys_vouchers,
            net_sales=r2(figs.get("net_sales", ZERO)),
            cogs=r2(abs(figs.get("cost_of_sales", ZERO))),
            gross_profit=r2(figs.get("gross_profit", ZERO)),
            profit_before_tax=r2(figs.get("profit_before_tax", ZERO)),
            tax_expense=r2(
                abs(figs.get("tax", figs.get("tax_expense", figs.get("profit_before_tax", ZERO) - figs.get("net_profit", ZERO))))
            ),
            net_profit=r2(figs.get("net_profit", ZERO)),
            vat_payable_360=r2(vat["vat_payable_360"]),
            vat_carried_forward_190=r2(vat["vat_carried_forward_190"]),
            total_assets=r2(bs["total_assets"]),
            total_liabilities=r2(bs["total_liabilities"]),
            total_equity=r2(bs["total_equity"]),
            balance_sheet_diff=r2(bs["difference"]),
        )

    def close_period_with_guard(
        self,
        company_id: int,
        period_id: int,
        *,
        expected_fingerprint: str | None = None,
    ) -> PeriodClosingResult:
        """Close period atomically after verifying preview fingerprint has not gone stale."""
        if expected_fingerprint is not None:
            with UnitOfWork(self._sf) as uow:
                current_fp = self._compute_period_fingerprint(uow, company_id, period_id)
            if current_fp != expected_fingerprint:
                raise ValidationServiceError(
                    "Period data changed after closing preview was generated. Please refresh the preview before closing.",
                    error_code="E23",
                )
        return self._closing.close_period(company_id, period_id)

    def reopen_period_safe(self, company_id: int, period_id: int, *, reason: str) -> None:
        clean_reason = (reason or "").strip()
        if len(clean_reason) < 3:
            raise ValidationServiceError("A reopen reason (at least 3 characters) is required.", error_code="E03")
        with UnitOfWork(self._sf) as uow:
            per = uow.periods.get_by_id(period_id)
            if per is None or per.company_id != company_id:
                raise ValidationServiceError(f"Period {period_id} not found.", error_code="E07")
            if per.status != "CLOSED":
                raise ValidationServiceError(f"Period '{per.code}' is not CLOSED.", error_code="E23")
            # Block unsafe reopen if a later period already received opening carry-forward from this period
            cf_vno = f"OPN-CF-{per.code}"
            existing_cf = uow.vouchers.get_by_voucher_no(company_id, cf_vno)
            if existing_cf is not None and existing_cf.status == "POSTED":
                raise ValidationServiceError(
                    f"Cannot safely reopen period '{per.code}' because subsequent opening carry-forward voucher '{cf_vno}' already exists.",
                    error_code="E23",
                )
        self._closing.reopen_period(company_id, period_id, reason=clean_reason)

    # ------------------------------------------------------------------
    # Opening Balance Carry-Forward (Closed Source Period -> Open Target Period)
    # ------------------------------------------------------------------
    def preview_opening_transfer(
        self,
        company_id: int,
        source_period_id: int,
        target_period_id: int,
    ) -> OpeningTransferPreviewDTO:
        with UnitOfWork(self._sf) as uow:
            src = uow.periods.get_by_id(source_period_id)
            tgt = uow.periods.get_by_id(target_period_id)
            if src is None or src.company_id != company_id:
                raise ValidationServiceError("Source period not found for company.", error_code="E07")
            if tgt is None or tgt.company_id != company_id:
                raise ValidationServiceError("Target period not found for company.", error_code="E07")
            if src.id == tgt.id:
                raise ValidationServiceError("Source and target periods must be different.", error_code="E07")
            if src.status != "CLOSED":
                raise ValidationServiceError(f"Source period '{src.code}' must be CLOSED before carrying forward balances.", error_code="E23")
            if tgt.status == "CLOSED":
                raise PeriodClosedError(f"Target period '{tgt.code}' is CLOSED.", error_code="E22")
            if tgt.start_date <= src.end_date:
                raise ValidationServiceError("Target period must start after source period ends.", error_code="E07")
            src_id, src_code = src.id, src.code
            tgt_id, tgt_code, tgt_start = tgt.id, tgt.code, tgt.start_date
            vno = f"OPN-CF-{src_code}"
            already = uow.vouchers.get_by_voucher_no(company_id, vno) is not None

        comp = self._acc.compute_period(company_id, source_period_id)
        res = comp.result
        cfg = comp.config
        tb4_rows = res.trial_balances["post_closing"]["rows"]

        lines: list[OpeningTransferLineDTO] = []
        ln = 1
        for row in tb4_rows:
            code = str(row["code"])
            # Strictly carry forward Balance Sheet accounts ONLY (Class 1-5); never Class 6/7 P&L
            if code[0] not in ("1", "2", "3", "4", "5"):
                continue
            dr_bal = r2(row["debit_balance"])
            cr_bal = r2(row["credit_balance"])
            if dr_bal == ZERO and cr_bal == ZERO:
                continue
            acc_tr = row["name_tr"]

            if code == "153":
                # Carry forward per-product inventory qty & MWA value so perpetual stock sub-ledger reconciles!
                for pcode, pinfo in sorted(res.inventory.items()):
                    val = r2(pinfo["value"])
                    qty = pinfo["qty"]
                    if qty > ZERO and val > ZERO:
                        lines.append(
                            OpeningTransferLineDTO(
                                ln, "153", acc_tr, val, ZERO, None, pcode, qty,
                                f"Opening inventory carry-forward {pcode} ({qty} units)",
                            )
                        )
                        ln += 1
            elif code == "120":
                # Carry forward per-customer AR sub-ledger balances
                for ccode, cinfo in sorted(res.party_ledgers.items()):
                    if cinfo["type"] != "CUSTOMER":
                        continue
                    bal = r2(cinfo["balance"])
                    if bal > ZERO:
                        lines.append(OpeningTransferLineDTO(ln, "120", acc_tr, bal, ZERO, ccode, None, None, f"Opening AR {ccode}"))
                        ln += 1
                    elif bal < ZERO:
                        lines.append(OpeningTransferLineDTO(ln, "120", acc_tr, ZERO, abs(bal), ccode, None, None, f"Opening AR credit {ccode}"))
                        ln += 1
            elif code == "320":
                # Carry forward per-supplier AP sub-ledger balances
                for scode, sinfo in sorted(res.party_ledgers.items()):
                    if sinfo["type"] != "SUPPLIER":
                        continue
                    bal = r2(sinfo["balance"])
                    if bal > ZERO:
                        lines.append(OpeningTransferLineDTO(ln, "320", acc_tr, ZERO, bal, scode, None, None, f"Opening AP {scode}"))
                        ln += 1
                    elif bal < ZERO:
                        lines.append(OpeningTransferLineDTO(ln, "320", acc_tr, abs(bal), ZERO, scode, None, None, f"Opening AP debit {scode}"))
                        ln += 1
            else:
                lines.append(
                    OpeningTransferLineDTO(
                        ln, code, acc_tr, dr_bal, cr_bal, None, None, None,
                        f"Opening balance carry-forward from {src_code}",
                    )
                )
                ln += 1

        tdr = r2(sum((l.debit for l in lines), ZERO))
        tcr = r2(sum((l.credit for l in lines), ZERO))
        return OpeningTransferPreviewDTO(
            company_id=company_id,
            source_period_id=src_id,
            source_period_code=src_code,
            target_period_id=tgt_id,
            target_period_code=tgt_code,
            voucher_no=vno,
            transfer_date=tgt_start,
            lines=lines,
            total_debit=tdr,
            total_credit=tcr,
            already_transferred=already,
        )

    def execute_opening_transfer(
        self,
        company_id: int,
        source_period_id: int,
        target_period_id: int,
    ) -> OpeningTransferResultDTO:
        preview = self.preview_opening_transfer(company_id, source_period_id, target_period_id)
        if preview.already_transferred:
            raise DuplicateEntityError(
                f"Opening balance transfer '{preview.voucher_no}' has already been posted.",
                error_code="E08",
            )
        if not preview.lines:
            raise ValidationServiceError("No non-zero balance sheet accounts to carry forward.", error_code="E03")
        if not preview.is_balanced:
            raise ValidationServiceError(
                f"Opening carry-forward is unbalanced (DR={preview.total_debit} != CR={preview.total_credit}).",
                error_code="E04",
            )

        with UnitOfWork(self._sf) as uow:
            accs = {a.code: a for a in uow.accounts.list_all(company_id=company_id)}
            custs = {c.code: c.id for c in uow.customers.list_all(company_id=company_id)}
            supps = {s.code: s.id for s in uow.suppliers.list_all(company_id=company_id)}
            prods = {p.code: p.id for p in uow.products.list_all(company_id=company_id)}

            v = uow.vouchers.add(
                Voucher(
                    company_id=company_id,
                    period_id=target_period_id,
                    voucher_no=preview.voucher_no,
                    voucher_date=preview.transfer_date,
                    phase="OPN",
                    voucher_type="OPENING",
                    source="USER",
                    calc_stage=0,
                    document_ref=f"CF-{preview.source_period_code}",
                    description=f"Opening balance carry-forward from {preview.source_period_code}",
                    status="POSTED",
                )
            )
            uow.session.flush()
            for l in preview.lines:
                acc = accs.get(l.account_code)
                if acc is None:
                    raise ValidationServiceError(f"Account '{l.account_code}' missing in company chart.", error_code="E01")
                uow.session.add(
                    VoucherLine(
                        voucher_id=v.id,
                        line_no=l.line_no,
                        account_id=acc.id,
                        debit=l.debit,
                        credit=l.credit,
                        customer_id=custs.get(l.party_code) if l.account_code == "120" and l.party_code else None,
                        supplier_id=supps.get(l.party_code) if l.account_code == "320" and l.party_code else None,
                        product_id=prods.get(l.product_code) if l.product_code else None,
                        quantity=l.quantity,
                        line_source="MANUAL",
                        description=l.description,
                    )
                )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                period_id=target_period_id,
                action="OPENING_TRANSFER_POSTED",
                entity_type="Voucher",
                entity_id=v.id,
                summary=f"Carried forward {len(preview.lines)} opening balance lines ({preview.total_debit} TRY) from {preview.source_period_code} to {preview.target_period_code}.",
            )
            uow.commit()
            return OpeningTransferResultDTO(
                voucher_id=v.id,
                voucher_no=v.voucher_no,
                target_period_id=target_period_id,
                line_count=len(preview.lines),
                total_debit=preview.total_debit,
                total_credit=preview.total_credit,
            )
