"""Phase D6 CommercialOperationsService — unified atomic commercial operations, preview, drafts, & safe reversals.

Strictly Application Layer:
- Reuses TransactionService, AccountingService, InventoryService, LedgerService, FixedAssetService, AuditService.
- Zero SQL in UI; zero float in monetary math; 100% atomic UnitOfWork with rollback on error.
- Non-mutating Preview before posting; Draft isolation; Safe Reversal with zero double-reversal.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from akademi_ais.core.money import ZERO, dec, r2, r4, r6
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.domain.vat_engine import vat_amount
from akademi_ais.models import FixedAsset, StockMovement, Transaction, TransactionItem, Voucher, VoucherLine
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import (
    CrossCompanyError,
    DuplicateEntityError,
    InsufficientStockError,
    PeriodClosedError,
    ValidationServiceError,
)
from akademi_ais.services.inventory_service import InventoryService
from akademi_ais.services.ledger_service import LedgerService
from akademi_ais.services.transaction_service import (
    CommercialItemInput,
    ManualLineInput,
    PostingReceipt,
    TransactionService,
)


@dataclass(frozen=True, slots=True)
class PreviewLineDTO:
    account_code: str
    account_name_tr: str
    account_name_en: str
    debit: Decimal
    credit: Decimal
    party_code: str | None = None
    product_code: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class AccountingPreviewDTO:
    operation_type: str
    lines: list[PreviewLineDTO]
    total_debit: Decimal
    total_credit: Decimal
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    estimated_cogs: Decimal = ZERO
    stock_impacts: list[str] = field(default_factory=list)
    party_impact: str = ""
    cash_bank_impact: str = ""
    warnings: list[str] = field(default_factory=list)
    is_valid: bool = True


@dataclass(frozen=True, slots=True)
class CommercialTransactionDTO:
    transaction_id: int | None
    txn_no: str
    voucher_id: int
    voucher_no: str
    txn_date: date
    txn_type: str
    party_code: str
    party_name: str
    document_ref: str
    description: str
    payment_method: str
    net_amount: Decimal
    vat_amount: Decimal
    gross_amount: Decimal
    status: str  # DRAFT | POSTED | REVERSED | INVALID
    source: str  # USER | SYSTEM


@dataclass(frozen=True, slots=True)
class ReturnableLineDTO:
    voucher_no: str
    product_code: str
    product_name_tr: str
    product_name_en: str
    original_qty: Decimal
    already_returned_qty: Decimal
    remaining_qty: Decimal
    unit_price: Decimal
    vat_rate: Decimal
    current_on_hand: Decimal


@dataclass(frozen=True, slots=True)
class CashBankLedgerRowDTO:
    voucher_date: date
    voucher_no: str
    voucher_type: str
    description: str
    inflow: Decimal
    outflow: Decimal
    running_balance: Decimal
    status: str


@dataclass(frozen=True, slots=True)
class CashBankLedgerDTO:
    account_code: str
    account_name_tr: str
    account_name_en: str
    total_inflow: Decimal
    total_outflow: Decimal
    closing_balance: Decimal
    rows: list[CashBankLedgerRowDTO]


@dataclass(frozen=True, slots=True)
class OpeningStockLineInput:
    product_code: str
    quantity: Decimal
    unit_cost: Decimal


class CommercialOperationsService:
    """High-level D6 commercial operations facade backed by D3 TransactionService & Domain Engine."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._tx = TransactionService(session_factory)
        self._acc = AccountingService(session_factory)
        self._inv = InventoryService(session_factory)
        self._ledger = LedgerService(session_factory)
        self._audit = AuditService(session_factory)

    # ------------------------------------------------------------------
    # Querying Lists (Sales, Purchases, Returns, Collections, Payments, Expenses, Vouchers, Drafts)
    # ------------------------------------------------------------------
    def list_commercial_transactions(
        self,
        company_id: int,
        period_id: int,
        *,
        txn_types: tuple[str, ...] | None = None,
        status_filter: str = "ALL",
        search: str = "",
    ) -> list[CommercialTransactionDTO]:
        with UnitOfWork(self._sf) as uow:
            stmt = (
                select(Voucher)
                .options(selectinload(Voucher.lines))
                .where(Voucher.company_id == company_id, Voucher.period_id == period_id)
                .order_by(Voucher.voucher_date.desc(), Voucher.id.desc())
            )
            if txn_types:
                stmt = stmt.where(Voucher.voucher_type.in_(txn_types))
            if status_filter != "ALL":
                stmt = stmt.where(Voucher.status == status_filter)
            vouchers = list(uow.session.scalars(stmt).all())

            txns_by_id = {
                t.id: t
                for t in uow.transactions.list_all(company_id=company_id)
            }
            cust_by_id = {c.id: c for c in uow.customers.list_all(company_id=company_id)}
            supp_by_id = {s.id: s for s in uow.suppliers.list_all(company_id=company_id)}
            acc_by_id = {a.id: a.code for a in uow.accounts.list_all(company_id=company_id)}

            q = search.strip().lower()
            out: list[CommercialTransactionDTO] = []
            for v in vouchers:
                tx = txns_by_id.get(v.transaction_id) if v.transaction_id else None
                party_code = ""
                party_name = "-"
                if tx and tx.customer_id and tx.customer_id in cust_by_id:
                    party_code = cust_by_id[tx.customer_id].code
                    party_name = cust_by_id[tx.customer_id].name
                elif tx and tx.supplier_id and tx.supplier_id in supp_by_id:
                    party_code = supp_by_id[tx.supplier_id].code
                    party_name = supp_by_id[tx.supplier_id].name
                else:
                    for ln in v.lines:
                        if ln.customer_id and ln.customer_id in cust_by_id:
                            party_code = cust_by_id[ln.customer_id].code
                            party_name = cust_by_id[ln.customer_id].name
                            break
                        if ln.supplier_id and ln.supplier_id in supp_by_id:
                            party_code = supp_by_id[ln.supplier_id].code
                            party_name = supp_by_id[ln.supplier_id].name
                            break

                manual_lines = [ln for ln in v.lines if ln.line_source == "MANUAL"]
                vat_amt = sum(
                    (ln.debit + ln.credit for ln in manual_lines if acc_by_id.get(ln.account_id) in ("191", "391")),
                    ZERO,
                )
                gross = sum((ln.debit for ln in manual_lines), ZERO)
                net = r2(max(ZERO, gross - vat_amt))
                pm = tx.payment_method if (tx and tx.payment_method) else "-"
                if pm == "-":
                    codes = {acc_by_id.get(ln.account_id) for ln in manual_lines}
                    if "100" in codes:
                        pm = "CASH"
                    elif "102" in codes:
                        pm = "BANK"
                    elif "120" in codes or "320" in codes:
                        pm = "CREDIT"

                dto = CommercialTransactionDTO(
                    transaction_id=v.transaction_id,
                    txn_no=tx.txn_no if tx else v.voucher_no,
                    voucher_id=v.id,
                    voucher_no=v.voucher_no,
                    txn_date=v.voucher_date,
                    txn_type=v.voucher_type,
                    party_code=party_code,
                    party_name=party_name,
                    document_ref=v.document_ref or "",
                    description=v.description or "",
                    payment_method=pm,
                    net_amount=net,
                    vat_amount=r2(vat_amt),
                    gross_amount=r2(gross),
                    status=v.status,
                    source=v.source,
                )
                if q and q not in f"{dto.txn_no} {dto.voucher_no} {dto.party_code} {dto.party_name} {dto.document_ref} {dto.description}".lower():
                    continue
                out.append(dto)
            return out

    # ------------------------------------------------------------------
    # Returnable Lines (Linked Returns with Remaining-Qty Guard)
    # ------------------------------------------------------------------
    def get_returnable_sale_lines(self, company_id: int, period_id: int, sale_voucher_no: str) -> list[ReturnableLineDTO]:
        inv = self._inv.get_inventory_report(company_id, period_id)
        on_hand = {r.product_code: r.on_hand_qty for r in inv.products}
        with UnitOfWork(self._sf) as uow:
            orig = uow.vouchers.get_by_voucher_no(company_id, sale_voucher_no)
            if orig is None or orig.period_id != period_id or orig.voucher_type != "SALE" or orig.status != "POSTED":
                raise ValidationServiceError(f"Posted sale voucher '{sale_voucher_no}' not found.", error_code="E16")
            acc_map = {a.id: a.code for a in uow.accounts.list_all(company_id=company_id)}
            prod_map = {p.id: p for p in uow.products.list_all(company_id=company_id)}

            # Sum prior POSTED sales returns referencing orig.id
            prior_ret_rows = list(
                uow.session.scalars(
                    select(VoucherLine)
                    .join(Voucher, VoucherLine.voucher_id == Voucher.id)
                    .where(
                        Voucher.company_id == company_id,
                        Voucher.period_id == period_id,
                        Voucher.voucher_type == "SALES_RETURN",
                        Voucher.status == "POSTED",
                        VoucherLine.ref_voucher_id == orig.id,
                    )
                ).all()
            )
            returned_by_prod: dict[int, Decimal] = {}
            for rln in prior_ret_rows:
                if rln.product_id and rln.quantity:
                    returned_by_prod[rln.product_id] = returned_by_prod.get(rln.product_id, ZERO) + rln.quantity

            out: list[ReturnableLineDTO] = []
            for ln in sorted(orig.lines, key=lambda x: x.line_no):
                if acc_map.get(ln.account_id) == "600" and ln.product_id and ln.quantity:
                    p = prod_map[ln.product_id]
                    prev_ret = returned_by_prod.get(p.id, ZERO)
                    rem = r6(max(ZERO, ln.quantity - prev_ret))
                    unit_price = r2(ln.credit / ln.quantity) if ln.quantity > 0 else p.list_price
                    out.append(
                        ReturnableLineDTO(
                            voucher_no=orig.voucher_no,
                            product_code=p.code,
                            product_name_tr=p.name_tr,
                            product_name_en=p.name_en,
                            original_qty=ln.quantity,
                            already_returned_qty=prev_ret,
                            remaining_qty=rem,
                            unit_price=unit_price,
                            vat_rate=ln.vat_rate if ln.vat_rate is not None else ZERO,
                            current_on_hand=on_hand.get(p.code, ZERO),
                        )
                    )
            return out

    def get_returnable_purchase_lines(self, company_id: int, period_id: int, purchase_voucher_no: str) -> list[ReturnableLineDTO]:
        inv = self._inv.get_inventory_report(company_id, period_id)
        on_hand = {r.product_code: r.on_hand_qty for r in inv.products}
        with UnitOfWork(self._sf) as uow:
            orig = uow.vouchers.get_by_voucher_no(company_id, purchase_voucher_no)
            if orig is None or orig.period_id != period_id or orig.voucher_type != "PURCHASE" or orig.status != "POSTED":
                raise ValidationServiceError(f"Posted purchase voucher '{purchase_voucher_no}' not found.", error_code="E16")
            acc_map = {a.id: a.code for a in uow.accounts.list_all(company_id=company_id)}
            prod_map = {p.id: p for p in uow.products.list_all(company_id=company_id)}

            prior_ret_rows = list(
                uow.session.scalars(
                    select(VoucherLine)
                    .join(Voucher, VoucherLine.voucher_id == Voucher.id)
                    .where(
                        Voucher.company_id == company_id,
                        Voucher.period_id == period_id,
                        Voucher.voucher_type == "PURCHASE_RETURN",
                        Voucher.status == "POSTED",
                        VoucherLine.ref_voucher_id == orig.id,
                    )
                ).all()
            )
            returned_by_prod: dict[int, Decimal] = {}
            for rln in prior_ret_rows:
                if rln.product_id and rln.quantity:
                    returned_by_prod[rln.product_id] = returned_by_prod.get(rln.product_id, ZERO) + rln.quantity

            out: list[ReturnableLineDTO] = []
            for ln in sorted(orig.lines, key=lambda x: x.line_no):
                if acc_map.get(ln.account_id) == "153" and ln.debit > 0 and ln.product_id and ln.quantity:
                    p = prod_map[ln.product_id]
                    prev_ret = returned_by_prod.get(p.id, ZERO)
                    rem = r6(max(ZERO, ln.quantity - prev_ret))
                    unit_price = r2(ln.debit / ln.quantity) if ln.quantity > 0 else ZERO
                    out.append(
                        ReturnableLineDTO(
                            voucher_no=orig.voucher_no,
                            product_code=p.code,
                            product_name_tr=p.name_tr,
                            product_name_en=p.name_en,
                            original_qty=ln.quantity,
                            already_returned_qty=prev_ret,
                            remaining_qty=rem,
                            unit_price=unit_price,
                            vat_rate=ln.vat_rate if ln.vat_rate is not None else ZERO,
                            current_on_hand=on_hand.get(p.code, ZERO),
                        )
                    )
            return out

    # ------------------------------------------------------------------
    # Non-Mutating Accounting Previews (Zero DB Writes!)
    # ------------------------------------------------------------------
    def _acc_names(self, company_id: int) -> dict[str, tuple[str, str]]:
        with UnitOfWork(self._sf) as uow:
            return {a.code: (a.name_tr, a.name_en) for a in uow.accounts.list_all(company_id=company_id)}

    def preview_sale(
        self,
        company_id: int,
        period_id: int,
        *,
        customer_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
    ) -> AccountingPreviewDTO:
        if not items:
            raise ValidationServiceError("At least one product line is required.", error_code="E03")
        names = self._acc_names(company_id)
        inv = self._inv.get_inventory_report(company_id, period_id)
        inv_map = {r.product_code: r for r in inv.products}
        with UnitOfWork(self._sf) as uow:
            prods = {p.code: (p.id, p.code, p.unit, p.vat_rate_id, p.is_active) for p in uow.products.list_all(company_id=company_id)}
            vats = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}

        settle_acc = {"CASH": "100", "BANK": "102", "CREDIT": "120"}[payment_method]
        lines: list[PreviewLineDTO] = []
        stock_impacts: list[str] = []
        warnings: list[str] = []
        total_net = ZERO
        total_vat = ZERO
        est_cogs = ZERO
        is_valid = True

        for it in items:
            p = prods.get(it.product_code)
            if p is None or not p[4]:
                is_valid = False
                warnings.append(f"Product '{it.product_code}' not found or inactive.")
                continue
            _, p_code, p_unit, p_vat_id, _ = p
            qty = r6(dec(it.quantity))
            price = r2(dec(it.unit_price))
            rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vats.get(p_vat_id, ZERO)
            net = r2(qty * price)
            vat = vat_amount(net, rate)
            total_net += net
            total_vat += vat

            st = inv_map.get(p_code)
            cur_qty = st.on_hand_qty if st else ZERO
            avg_cost = st.moving_avg_cost if st else ZERO
            if qty > cur_qty:
                is_valid = False
                warnings.append(f"Insufficient stock for {p_code}: requested {qty}, on hand {cur_qty} (E13).")
            cogs_line = r2(qty * avg_cost)
            est_cogs += cogs_line
            stock_impacts.append(f"{p_code}: -{qty} {p_unit} (Est. COGS {cogs_line} TRY)")
            lines.append(PreviewLineDTO("600", *names.get("600", ("Yurtiçi Satışlar", "Domestic Sales")), ZERO, net, product_code=p_code, description=f"Sale {p_code} x {qty}"))
            if vat > 0:
                lines.append(PreviewLineDTO("391", *names.get("391", ("Hesaplanan KDV", "Output VAT")), ZERO, vat, description=f"VAT {rate * 100:.0f}%"))

        gross = r2(total_net + total_vat)
        lines.insert(
            0,
            PreviewLineDTO(
                settle_acc,
                *names.get(settle_acc, (settle_acc, settle_acc)),
                gross,
                ZERO,
                party_code=customer_code if settle_acc == "120" else None,
                description=f"Sale settlement ({payment_method})",
            ),
        )
        if est_cogs > 0:
            lines.append(PreviewLineDTO("621", *names.get("621", ("Satılan Ticari Mallar Maliyeti", "COGS")), est_cogs, ZERO, description="Auto COGS (Perpetual MWA)"))
            lines.append(PreviewLineDTO("153", *names.get("153", ("Ticari Mallar", "Merchandise Inventory")), ZERO, est_cogs, description="Inventory reduction"))

        dr = sum((l.debit for l in lines), ZERO)
        cr = sum((l.credit for l in lines), ZERO)
        return AccountingPreviewDTO(
            operation_type="SALE",
            lines=lines,
            total_debit=dr,
            total_credit=cr,
            net_amount=total_net,
            vat_amount=total_vat,
            gross_amount=gross,
            estimated_cogs=est_cogs,
            stock_impacts=stock_impacts,
            party_impact=f"Customer {customer_code} (120 AR): +{gross} TRY" if settle_acc == "120" else f"Customer {customer_code}: Cash/Bank settlement",
            cash_bank_impact=f"Account {settle_acc}: +{gross} TRY" if settle_acc in ("100", "102") else "No direct cash/bank impact",
            warnings=warnings,
            is_valid=is_valid and (dr == cr),
        )

    def preview_purchase(
        self,
        company_id: int,
        *,
        supplier_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
    ) -> AccountingPreviewDTO:
        if not items:
            raise ValidationServiceError("At least one product line is required.", error_code="E03")
        names = self._acc_names(company_id)
        with UnitOfWork(self._sf) as uow:
            prods = {p.code: (p.id, p.code, p.unit, p.vat_rate_id, p.is_active) for p in uow.products.list_all(company_id=company_id)}
            vats = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}

        settle_acc = {"CASH": "100", "BANK": "102", "CREDIT": "320"}[payment_method]
        lines: list[PreviewLineDTO] = []
        stock_impacts: list[str] = []
        warnings: list[str] = []
        total_net = ZERO
        total_vat = ZERO
        is_valid = True

        for it in items:
            p = prods.get(it.product_code)
            if p is None or not p[4]:
                is_valid = False
                warnings.append(f"Product '{it.product_code}' not found or inactive.")
                continue
            _, p_code, p_unit, p_vat_id, _ = p
            qty = r6(dec(it.quantity))
            price = r2(dec(it.unit_price))
            rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vats.get(p_vat_id, ZERO)
            net = r2(qty * price)
            vat = vat_amount(net, rate)
            total_net += net
            total_vat += vat
            stock_impacts.append(f"{p_code}: +{qty} {p_unit} @ {price} TRY (updates MWA cost)")
            lines.append(PreviewLineDTO("153", *names.get("153", ("Ticari Mallar", "Merchandise Inventory")), net, ZERO, product_code=p_code, description=f"Purchase {p_code} x {qty}"))
            if vat > 0:
                lines.append(PreviewLineDTO("191", *names.get("191", ("İndirilecek KDV", "Input VAT")), vat, ZERO, description=f"VAT {rate * 100:.0f}%"))

        gross = r2(total_net + total_vat)
        lines.append(
            PreviewLineDTO(
                settle_acc,
                *names.get(settle_acc, (settle_acc, settle_acc)),
                ZERO,
                gross,
                party_code=supplier_code if settle_acc == "320" else None,
                description=f"Purchase settlement ({payment_method})",
            )
        )
        dr = sum((l.debit for l in lines), ZERO)
        cr = sum((l.credit for l in lines), ZERO)
        return AccountingPreviewDTO(
            operation_type="PURCHASE",
            lines=lines,
            total_debit=dr,
            total_credit=cr,
            net_amount=total_net,
            vat_amount=total_vat,
            gross_amount=gross,
            stock_impacts=stock_impacts,
            party_impact=f"Supplier {supplier_code} (320 AP): +{gross} TRY" if settle_acc == "320" else f"Supplier {supplier_code}: Cash/Bank settlement",
            cash_bank_impact=f"Account {settle_acc}: -{gross} TRY" if settle_acc in ("100", "102") else "No direct cash/bank impact",
            warnings=warnings,
            is_valid=is_valid and (dr == cr),
        )

    # ------------------------------------------------------------------
    # Draft Management (Strictly Excluded from Financial Statements & Stock)
    # ------------------------------------------------------------------
    def _build_sale_lines_for_draft(
        self,
        company_id: int,
        customer_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
        description: str,
    ) -> tuple[list[ManualLineInput], int, list[dict]]:
        if not items:
            raise ValidationServiceError("At least one item is required.", error_code="E03")
        with UnitOfWork(self._sf) as uow:
            cust = uow.customers.get_by_code(company_id, customer_code)
            if cust is None or not cust.is_active:
                raise ValidationServiceError(f"Active customer '{customer_code}' not found.", error_code="E11")
            prods = {p.code: (p.id, p.code, p.vat_rate_id, p.is_active) for p in uow.products.list_all(company_id=company_id)}
            vats = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            cust_id = cust.id

        settle_acc = {"CASH": "100", "BANK": "102", "CREDIT": "120"}[payment_method]
        lines: list[ManualLineInput] = []
        txn_items: list[dict] = []
        gross_total = ZERO
        ln_no = 2
        for idx, it in enumerate(items, start=1):
            p = prods.get(it.product_code)
            if p is None or not p[3]:
                raise ValidationServiceError(f"Active product '{it.product_code}' not found.", error_code="E12")
            p_id, p_code, p_vat_id, _ = p
            qty = r6(dec(it.quantity))
            price = r2(dec(it.unit_price))
            if qty <= 0 or price <= 0:
                raise ValidationServiceError("Quantity and unit price must be positive.", error_code="E06")
            rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vats[p_vat_id]
            net = r2(qty * price)
            vat = vat_amount(net, rate)
            gross_total += net + vat
            txn_items.append({"line_no": idx, "product_id": p_id, "quantity": qty, "unit_price": price, "vat_rate": rate, "net_amount": net, "vat_amount": vat, "gross_amount": net + vat})
            lines.append(ManualLineInput(ln_no, "600", credit=net, product_code=p_code, quantity=qty, vat_rate=rate, description=f"{description} ({p_code})"))
            ln_no += 1
            if vat > 0:
                lines.append(ManualLineInput(ln_no, "391", credit=vat, vat_rate=rate, description="Output VAT"))
                ln_no += 1
        lines.insert(0, ManualLineInput(1, settle_acc, debit=gross_total, party_code=customer_code if settle_acc == "120" else None, description=description))
        return lines, cust_id, txn_items

    def _build_purchase_lines_for_draft(
        self,
        company_id: int,
        supplier_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
        description: str,
    ) -> tuple[list[ManualLineInput], int, list[dict]]:
        if not items:
            raise ValidationServiceError("At least one item is required.", error_code="E03")
        with UnitOfWork(self._sf) as uow:
            supp = uow.suppliers.get_by_code(company_id, supplier_code)
            if supp is None or not supp.is_active:
                raise ValidationServiceError(f"Active supplier '{supplier_code}' not found.", error_code="E11")
            prods = {p.code: (p.id, p.code, p.vat_rate_id, p.is_active) for p in uow.products.list_all(company_id=company_id)}
            vats = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            supp_id = supp.id

        settle_acc = {"CASH": "100", "BANK": "102", "CREDIT": "320"}[payment_method]
        lines: list[ManualLineInput] = []
        txn_items: list[dict] = []
        gross_total = ZERO
        ln_no = 1
        for idx, it in enumerate(items, start=1):
            p = prods.get(it.product_code)
            if p is None or not p[3]:
                raise ValidationServiceError(f"Active product '{it.product_code}' not found.", error_code="E12")
            p_id, p_code, p_vat_id, _ = p
            qty = r6(dec(it.quantity))
            price = r2(dec(it.unit_price))
            if qty <= 0 or price <= 0:
                raise ValidationServiceError("Quantity and unit price must be positive.", error_code="E06")
            rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vats[p_vat_id]
            net = r2(qty * price)
            vat = vat_amount(net, rate)
            gross_total += net + vat
            txn_items.append({"line_no": idx, "product_id": p_id, "quantity": qty, "unit_price": price, "vat_rate": rate, "net_amount": net, "vat_amount": vat, "gross_amount": net + vat})
            lines.append(ManualLineInput(ln_no, "153", debit=net, product_code=p_code, quantity=qty, vat_rate=rate, description=f"{description} ({p_code})"))
            ln_no += 1
            if vat > 0:
                lines.append(ManualLineInput(ln_no, "191", debit=vat, vat_rate=rate, description="Input VAT"))
                ln_no += 1
        lines.append(ManualLineInput(ln_no, settle_acc, credit=gross_total, party_code=supplier_code if settle_acc == "320" else None, description=description))
        return lines, supp_id, txn_items

    def save_sale_draft(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        customer_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
        document_ref: str = "",
        description: str = "Draft merchandise sale",
    ) -> PostingReceipt:
        lines, cust_id, txn_items = self._build_sale_lines_for_draft(company_id, customer_code, payment_method, items, description)
        return self._tx._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="SALE",
            description=description,
            document_ref=document_ref,
            lines=lines,
            customer_id=cust_id,
            payment_method=payment_method,
            txn_items=txn_items,
            status="DRAFT",
            sync_stock=False,
        )

    def save_purchase_draft(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        supplier_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
        document_ref: str = "",
        description: str = "Draft merchandise purchase",
    ) -> PostingReceipt:
        lines, supp_id, txn_items = self._build_purchase_lines_for_draft(company_id, supplier_code, payment_method, items, description)
        return self._tx._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="PURCHASE",
            description=description,
            document_ref=document_ref,
            lines=lines,
            supplier_id=supp_id,
            payment_method=payment_method,
            txn_items=txn_items,
            status="DRAFT",
            sync_stock=False,
        )

    def post_draft_voucher(self, company_id: int, period_id: int, voucher_id: int) -> PostingReceipt:
        """Atomically promote a DRAFT voucher (and linked Transaction) to POSTED with full re-validation."""
        with UnitOfWork(self._sf) as uow:
            self._tx._acquire_write_lock(uow)
            v = uow.vouchers.get_by_id(voucher_id)
            if v is None or v.company_id != company_id or v.period_id != period_id:
                raise CrossCompanyError("Draft voucher not found in active company/period.")
            if v.status != "DRAFT":
                raise DuplicateEntityError(f"Voucher '{v.voucher_no}' is already {v.status}; cannot post twice.", error_code="E08")
            self._tx._check_period_open(uow, company_id, period_id, v.voucher_date)

            v.status = "POSTED"
            v.posted_at = datetime.now(timezone.utc)
            if v.transaction_id is not None:
                tx = uow.transactions.get_by_id(v.transaction_id)
                if tx is not None:
                    tx.status = "POSTED"
            uow.session.flush()

            comp = self._acc.compute_period_in_uow(
                uow,
                company_id,
                period_id,
                enforce_entry_order=False,
                sync_stock_movements=True,
            )
            if v.voucher_no in comp.result.invalid_vouchers:
                errs = sorted(comp.result.voucher_errors.get(v.voucher_no, set()))
                if "E13" in errs or any("E13" in s for s in comp.result.line_errors.values()):
                    raise InsufficientStockError(f"Draft '{v.voucher_no}' cannot be posted: insufficient stock (E13).")
                raise ValidationServiceError(f"Draft '{v.voucher_no}' failed domain controls: {', '.join(errs) or 'INVALID'}.", error_code=errs[0] if errs else "E03")

            tot_dr = sum((ln.debit for ln in v.lines if ln.line_source == "MANUAL"), ZERO)
            tot_cr = sum((ln.credit for ln in v.lines if ln.line_source == "MANUAL"), ZERO)
            cogs = sum((m.cogs for m in comp.result.movements if m.voucher_no == v.voucher_no), ZERO)
            mv_cnt = sum(1 for m in comp.result.movements if m.voucher_no == v.voucher_no)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                period_id=period_id,
                action="DRAFT_POSTED",
                entity_type="Voucher",
                entity_id=v.voucher_no,
                summary=f"Posted draft voucher {v.voucher_no} ({v.voucher_type}).",
            )
            uow.commit()
            return PostingReceipt(v.transaction_id, v.id, v.voucher_no, "POSTED", tot_dr, tot_cr, cogs, mv_cnt)

    def delete_draft_voucher(self, company_id: int, voucher_id: int) -> None:
        """Delete ONLY a DRAFT voucher (never POSTED or REVERSED)."""
        with UnitOfWork(self._sf) as uow:
            v = uow.vouchers.get_by_id(voucher_id)
            if v is None or v.company_id != company_id:
                raise CrossCompanyError("Voucher not found in active company.")
            if v.status != "DRAFT":
                raise ValidationServiceError(f"Cannot delete {v.status} voucher '{v.voucher_no}'; use Reversal instead.", error_code="E23")
            tx_id = v.transaction_id
            vno = v.voucher_no
            uow.session.delete(v)
            uow.session.flush()
            if tx_id is not None:
                tx = uow.transactions.get_by_id(tx_id)
                if tx is not None:
                    uow.session.delete(tx)
            self._audit.log_in_uow(uow, company_id=company_id, action="DRAFT_DELETED", entity_type="Voucher", entity_id=vno, summary=f"Deleted draft voucher {vno}.")
            uow.commit()

    # ------------------------------------------------------------------
    # Commercial Posting Wrappers (Sales, Purchases, Returns, Collections, Payments)
    # ------------------------------------------------------------------
    def _validate_commercial_items_active_and_vat(self, company_id: int, items: list[CommercialItemInput]) -> None:
        if not items:
            raise ValidationServiceError("At least one product line is required.", error_code="E03")
        with UnitOfWork(self._sf) as uow:
            prods = {p.code: p.is_active for p in uow.products.list_all(company_id=company_id)}
            allowed_vats = {r4(v.rate) for v in uow.vat_rates.list_all(company_id=company_id, active_only=True)}
        for it in items:
            if it.product_code not in prods or not prods[it.product_code]:
                raise ValidationServiceError(f"Active product '{it.product_code}' not found.", error_code="E12")
            if it.vat_rate is not None:
                vr = r4(dec(it.vat_rate))
                if vr < ZERO or vr > Decimal("1.0000") or vr not in allowed_vats:
                    raise ValidationServiceError(f"Unsupported or invalid VAT rate: {it.vat_rate} (E21).", error_code="E21")

    def post_sale(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        customer_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
        document_ref: str = "",
        description: str = "Merchandise sale",
    ) -> PostingReceipt:
        self._validate_commercial_items_active_and_vat(company_id, items)
        return self._tx.post_sale(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            customer_code=customer_code,
            payment_method=payment_method,
            items=items,
            document_ref=document_ref,
            description=description,
        )

    def post_purchase(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        supplier_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        items: list[CommercialItemInput],
        document_ref: str = "",
        description: str = "Merchandise purchase",
    ) -> PostingReceipt:
        self._validate_commercial_items_active_and_vat(company_id, items)
        return self._tx.post_purchase(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            supplier_code=supplier_code,
            payment_method=payment_method,
            items=items,
            document_ref=document_ref,
            description=description,
        )

    def post_sales_return(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        original_sale_voucher_no: str,
        customer_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        product_code: str,
        quantity: Decimal,
        reason: str = "Sales return",
        document_ref: str = "",
    ) -> PostingReceipt:
        # Enforce cumulative remaining-qty guard & preserve original price and VAT rate
        ret_lines = self.get_returnable_sale_lines(company_id, period_id, original_sale_voucher_no)
        match = next((r for r in ret_lines if r.product_code == product_code), None)
        if match is None:
            raise ValidationServiceError(f"Product '{product_code}' was not sold on '{original_sale_voucher_no}'.", error_code="E16")
        qty = r6(dec(quantity))
        if qty <= 0:
            raise ValidationServiceError("Return quantity must be positive.", error_code="E06")
        if qty > match.remaining_qty:
            raise ValidationServiceError(
                f"Return quantity ({qty}) exceeds remaining returnable quantity ({match.remaining_qty}) on {original_sale_voucher_no} (E17).",
                error_code="E17",
            )
        return self._tx.post_sales_return(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            ref_voucher_no=original_sale_voucher_no,
            customer_code=customer_code,
            items=[CommercialItemInput(product_code, qty, match.unit_price, match.vat_rate)],
            payment_method=payment_method,
            document_ref=document_ref or f"SRET-{original_sale_voucher_no}",
            description=reason or f"Sales return against {original_sale_voucher_no}",
        )

    def post_purchase_return(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        original_purchase_voucher_no: str,
        supplier_code: str,
        payment_method: Literal["CASH", "BANK", "CREDIT"],
        product_code: str,
        quantity: Decimal,
        reason: str = "Purchase return",
        document_ref: str = "",
    ) -> PostingReceipt:
        ret_lines = self.get_returnable_purchase_lines(company_id, period_id, original_purchase_voucher_no)
        match = next((r for r in ret_lines if r.product_code == product_code), None)
        if match is None:
            raise ValidationServiceError(f"Product '{product_code}' was not purchased on '{original_purchase_voucher_no}'.", error_code="E16")
        qty = r6(dec(quantity))
        if qty <= 0:
            raise ValidationServiceError("Return quantity must be positive.", error_code="E06")
        if qty > match.remaining_qty:
            raise ValidationServiceError(
                f"Purchase return quantity ({qty}) exceeds remaining returnable quantity ({match.remaining_qty}) on {original_purchase_voucher_no}.",
                error_code="E17",
            )
        if qty > match.current_on_hand:
            raise InsufficientStockError(
                f"Insufficient on-hand stock ({match.current_on_hand}) to return {qty} units of '{product_code}' (E13)."
            )
        return self._tx.post_purchase_return(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            ref_voucher_no=original_purchase_voucher_no,
            supplier_code=supplier_code,
            items=[CommercialItemInput(product_code, qty, match.unit_price, match.vat_rate)],
            payment_method=payment_method,
            document_ref=document_ref or f"PRET-{original_purchase_voucher_no}",
            description=reason or f"Purchase return against {original_purchase_voucher_no}",
        )

    def post_collection(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        customer_code: str,
        amount: Decimal,
        payment_method: Literal["CASH", "BANK"],
        document_ref: str = "",
        description: str = "Customer collection",
    ) -> PostingReceipt:
        amt = r2(dec(amount))
        if amt <= 0:
            raise ValidationServiceError("Collection amount must be positive.", error_code="E06")
        pl = self._ledger.get_party_ledgers(company_id, period_id)
        bal = pl.customers.get(customer_code, {}).get("balance", ZERO)
        if amt > bal:
            raise ValidationServiceError(
                f"Collection ({amt} TRY) exceeds customer '{customer_code}' open AR balance ({bal} TRY). "
                "Customer advances (340) are not enabled in this prototype.",
                error_code="E06",
            )
        return self._tx.post_collection(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            customer_code=customer_code,
            amount=amt,
            payment_method=payment_method,
            document_ref=document_ref,
            description=description,
        )

    def post_payment(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        supplier_code: str,
        amount: Decimal,
        payment_method: Literal["CASH", "BANK"],
        document_ref: str = "",
        description: str = "Supplier payment",
    ) -> PostingReceipt:
        amt = r2(dec(amount))
        if amt <= 0:
            raise ValidationServiceError("Payment amount must be positive.", error_code="E06")
        pl = self._ledger.get_party_ledgers(company_id, period_id)
        bal = pl.suppliers.get(supplier_code, {}).get("balance", ZERO)
        if amt > bal:
            raise ValidationServiceError(
                f"Payment ({amt} TRY) exceeds supplier '{supplier_code}' open AP balance ({bal} TRY). "
                "Supplier advances (159) are not enabled in this prototype.",
                error_code="E06",
            )
        return self._tx.post_payment(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            supplier_code=supplier_code,
            amount=amt,
            payment_method=payment_method,
            document_ref=document_ref,
            description=description,
        )

    # ------------------------------------------------------------------
    # Cash & Bank Ledger + Transfers + Operating Expenses
    # ------------------------------------------------------------------
    def get_cash_bank_ledger(self, company_id: int, period_id: int, account_code: Literal["100", "102"]) -> CashBankLedgerDTO:
        gl = self._ledger.get_general_ledger(company_id, period_id, account_code=account_code, max_stage=4)
        acc_data = gl.accounts.get(account_code)
        names = self._acc_names(company_id)
        ntr, nen = names.get(account_code, (account_code, account_code))
        if not acc_data:
            return CashBankLedgerDTO(account_code, ntr, nen, ZERO, ZERO, ZERO, [])
        rows: list[CashBankLedgerRowDTO] = []
        tot_in = ZERO
        tot_out = ZERO
        for e in acc_data.get("entries", []):
            dr = e["debit"]
            cr = e["credit"]
            tot_in += dr
            tot_out += cr
            rows.append(
                CashBankLedgerRowDTO(
                    voucher_date=e["date"],
                    voucher_no=e["voucher_no"],
                    voucher_type=e.get("phase", "REG"),
                    description=e["description"],
                    inflow=dr,
                    outflow=cr,
                    running_balance=e.get("running_balance", e.get("balance", ZERO)),
                    status="POSTED",
                )
            )
        closing = acc_data.get("closing_balance", r2(tot_in - tot_out))
        return CashBankLedgerDTO(
            account_code=account_code,
            account_name_tr=acc_data.get("name_tr", ntr),
            account_name_en=acc_data.get("name_en", nen),
            total_inflow=r2(tot_in),
            total_outflow=r2(tot_out),
            closing_balance=r2(closing),
            rows=rows,
        )

    def post_transfer(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        source_account: str,
        target_account: str,
        amount: Decimal,
        document_ref: str = "",
        description: str = "Cash / Bank transfer",
    ) -> PostingReceipt:
        if source_account == target_account:
            raise ValidationServiceError("Source and target accounts cannot be identical.", error_code="E03")
        if {source_account, target_account} != {"100", "102"}:
            raise ValidationServiceError("Transfers are supported between Cash (100) and Bank (102).", error_code="E01")
        direction: Literal["CASH_TO_BANK", "BANK_TO_CASH"] = "CASH_TO_BANK" if source_account == "100" else "BANK_TO_CASH"
        return self._tx.post_cash_bank_transfer(
            company_id=company_id,
            period_id=period_id,
            txn_date=txn_date,
            amount=amount,
            direction=direction,
            document_ref=document_ref,
            description=description,
        )

    def post_expense(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        expense_account_code: str,
        net_amount: Decimal,
        vat_rate: Decimal | None = None,
        payment_method: Literal["CASH", "BANK", "CREDIT"] = "BANK",
        supplier_code: str | None = None,
        document_ref: str = "",
        description: str = "Operating expense",
    ) -> PostingReceipt:
        if payment_method in ("CASH", "BANK"):
            return self._tx.post_expense(
                company_id=company_id,
                period_id=period_id,
                txn_date=txn_date,
                expense_account_code=expense_account_code,
                net_amount=net_amount,
                vat_rate=vat_rate,
                payment_method=payment_method,
                document_ref=document_ref,
                description=description,
            )
        # Credit expense via 320 Satıcılar
        if not supplier_code:
            raise ValidationServiceError("Supplier is required for credit expense.", error_code="E11")
        net = r2(dec(net_amount))
        if net <= 0:
            raise ValidationServiceError("Expense amount must be positive.", error_code="E06")
        rate = r4(dec(vat_rate)) if vat_rate is not None else None
        vat = vat_amount(net, rate) if (rate is not None and rate > 0) else ZERO
        gross = net + vat
        lines = [ManualLineInput(1, expense_account_code, debit=net, vat_rate=rate, description=description)]
        ln = 2
        if vat > 0:
            lines.append(ManualLineInput(ln, "191", debit=vat, vat_rate=rate, description="Input VAT"))
            ln += 1
        lines.append(ManualLineInput(ln, "320", credit=gross, party_code=supplier_code, description=description))
        with UnitOfWork(self._sf) as uow:
            supp = uow.suppliers.get_by_code(company_id, supplier_code)
            if supp is None or not supp.is_active:
                raise ValidationServiceError(f"Active supplier '{supplier_code}' not found.", error_code="E11")
            supp_id = supp.id
        return self._tx._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="EXPENSE",
            description=description,
            document_ref=document_ref,
            supplier_id=supp_id,
            payment_method="CREDIT",
            lines=lines,
        )

    # ------------------------------------------------------------------
    # Comprehensive Opening Entry & Fixed Asset Acquisition Posting
    # ------------------------------------------------------------------
    def post_opening_balance(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        cash_amount: Decimal = ZERO,
        bank_amount: Decimal = ZERO,
        opening_stocks: list[OpeningStockLineInput] | None = None,
        customer_receivables: list[tuple[str, Decimal]] | None = None,
        supplier_payables: list[tuple[str, Decimal]] | None = None,
        document_ref: str = "OPENING",
        description: str = "Opening balance sheet & capital",
    ) -> PostingReceipt:
        """Create a balanced opening entry (100/102/153/120 vs 320/500) and block duplicate openings."""
        with UnitOfWork(self._sf) as uow:
            existing_open = [
                v for v in uow.vouchers.list_all(company_id=company_id)
                if v.period_id == period_id and v.voucher_type == "OPENING" and v.status == "POSTED"
            ]
            if existing_open:
                raise DuplicateEntityError(
                    f"An opening voucher ({existing_open[0].voucher_no}) already exists for this period.",
                    error_code="E08",
                )

        cash = r2(dec(cash_amount))
        bank = r2(dec(bank_amount))
        if cash < 0 or bank < 0:
            raise ValidationServiceError("Opening cash/bank balances cannot be negative.", error_code="E06")

        lines: list[ManualLineInput] = []
        ln = 1
        total_assets = ZERO
        total_liab = ZERO

        if cash > 0:
            lines.append(ManualLineInput(ln, "100", debit=cash, description="Opening cash"))
            total_assets += cash
            ln += 1
        if bank > 0:
            lines.append(ManualLineInput(ln, "102", debit=bank, description="Opening bank"))
            total_assets += bank
            ln += 1
        for st in opening_stocks or []:
            q = r6(dec(st.quantity))
            uc = r2(dec(st.unit_cost))
            if q <= 0 or uc <= 0:
                raise ValidationServiceError("Opening stock quantity and unit cost must be positive.", error_code="E06")
            val = r2(q * uc)
            lines.append(ManualLineInput(ln, "153", debit=val, product_code=st.product_code, quantity=q, description=f"Opening stock {st.product_code} ({q} @ {uc})"))
            total_assets += val
            ln += 1
        for c_code, ar_amt in customer_receivables or []:
            a = r2(dec(ar_amt))
            if a <= 0:
                raise ValidationServiceError("Opening AR amount must be positive.", error_code="E06")
            lines.append(ManualLineInput(ln, "120", debit=a, party_code=c_code, description=f"Opening AR {c_code}"))
            total_assets += a
            ln += 1
        for s_code, ap_amt in supplier_payables or []:
            a = r2(dec(ap_amt))
            if a <= 0:
                raise ValidationServiceError("Opening AP amount must be positive.", error_code="E06")
            lines.append(ManualLineInput(ln, "320", credit=a, party_code=s_code, description=f"Opening AP {s_code}"))
            total_liab += a
            ln += 1

        capital = r2(total_assets - total_liab)
        if total_assets <= 0 or capital <= 0:
            raise ValidationServiceError(
                "Invalid opening entry: total opening assets must exceed liabilities so opening capital (500) is positive.",
                error_code="E04",
            )
        lines.append(ManualLineInput(ln, "500", credit=capital, description="Opening share capital"))

        return self._tx._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="OPN",
            voucher_type="OPENING",
            description=description,
            document_ref=document_ref,
            lines=lines,
            create_transaction=True,
            status="POSTED",
            sync_stock=True,
        )

    def post_fixed_asset_acquisition(
        self,
        *,
        company_id: int,
        period_id: int,
        asset_code: str,
        txn_date: date,
        vat_rate: Decimal = Decimal("0.20"),
        payment_method: Literal["CASH", "BANK", "CREDIT"] = "BANK",
        supplier_code: str | None = None,
        document_ref: str = "",
        description: str = "",
    ) -> PostingReceipt:
        """Capitalize an unposted FixedAsset card once (strictly prevents double capitalization)."""
        with UnitOfWork(self._sf) as uow:
            fa = uow.fixed_assets.get_by_code(company_id, asset_code)
            if fa is None:
                raise ValidationServiceError(f"Fixed asset '{asset_code}' not found.", error_code="E03")
            if fa.acquisition_voucher_id is not None:
                raise DuplicateEntityError(f"Fixed asset '{asset_code}' is already capitalized.", error_code="E08")
            # Also guard seeded demo FA001 which was already posted on JV-2026-12-003
            acc_a = uow.accounts.get_by_id(fa.asset_account_id)
            asset_acc_code = acc_a.code if acc_a else "255"
            fa_id = fa.id
            cost = r2(fa.cost)
            fa_name = fa.name_tr
            supp_id = None
            if payment_method == "CREDIT":
                if not supplier_code:
                    raise ValidationServiceError("Supplier is required for credit fixed asset acquisition.", error_code="E11")
                s = uow.suppliers.get_by_code(company_id, supplier_code)
                if s is None or not s.is_active:
                    raise ValidationServiceError(f"Active supplier '{supplier_code}' not found.", error_code="E11")
                supp_id = s.id

        rate = r4(dec(vat_rate))
        if rate < 0 or rate > Decimal("1.0000"):
            raise ValidationServiceError("Invalid VAT rate.", error_code="E21")
        vat = vat_amount(cost, rate) if rate > 0 else ZERO
        gross = r2(cost + vat)
        settle_acc = {"CASH": "100", "BANK": "102", "CREDIT": "320"}[payment_method]

        lines = [ManualLineInput(1, asset_acc_code, debit=cost, vat_rate=rate, description=description or f"Fixed asset acquisition {asset_code} ({fa_name})")]
        ln = 2
        if vat > 0:
            lines.append(ManualLineInput(ln, "191", debit=vat, vat_rate=rate, description="Input VAT"))
            ln += 1
        lines.append(ManualLineInput(ln, settle_acc, credit=gross, party_code=supplier_code if settle_acc == "320" else None, description=f"FA settlement ({payment_method})"))

        def _link_fa(uow: UnitOfWork, v: Voucher) -> None:
            fa_obj = uow.fixed_assets.get_by_id(fa_id)
            if fa_obj is not None:
                fa_obj.acquisition_voucher_id = v.id
                uow.session.flush()

        return self._tx._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="FIXED_ASSET",
            description=description or f"Fixed asset acquisition: {asset_code}",
            document_ref=document_ref or f"FA-{asset_code}",
            supplier_id=supp_id,
            payment_method=payment_method,
            lines=lines,
            after_insert_hook=_link_fa,
        )

    # ------------------------------------------------------------------
    # Manual Voucher (with Subledger Integrity Guards) & Safe Reversal
    # ------------------------------------------------------------------
    def post_manual_voucher_safe(
        self,
        *,
        company_id: int,
        period_id: int,
        voucher_date: date,
        voucher_type: str,
        description: str,
        lines: list[ManualLineInput],
        document_ref: str = "",
        status: Literal["POSTED", "DRAFT"] = "POSTED",
    ) -> PostingReceipt:
        """Post or draft a general journal voucher while preventing uncontrolled subledger desync."""
        for ln in lines:
            if ln.account_code in ("120", "320") and not ln.party_code:
                raise ValidationServiceError(
                    f"Line {ln.line_no}: Account {ln.account_code} requires a customer/supplier party link to preserve subledger reconciliation (E11).",
                    error_code="E11",
                )
            if ln.account_code == "153" and (not ln.product_code or ln.quantity is None or ln.quantity <= 0):
                raise ValidationServiceError(
                    f"Line {ln.line_no}: Account 153 requires a product code and positive quantity to preserve inventory reconciliation (E12).",
                    error_code="E12",
                )
        return self._tx.post_manual_voucher(
            company_id=company_id,
            period_id=period_id,
            voucher_date=voucher_date,
            phase="REG",
            voucher_type=voucher_type,
            description=description,
            lines=lines,
            document_ref=document_ref,
            status=status,
        )

    def reverse_voucher_safe(
        self,
        *,
        company_id: int,
        period_id: int,
        voucher_no: str,
        reversal_date: date,
        reason: str = "Controlled reversal entry",
    ) -> PostingReceipt:
        """Create an equal-and-opposite reversal voucher with ZERO double-reversal and stock/party integrity.

        Because DomainConfig.from_accounting_context() keeps REVERSED originals in the posted ledger,
        posting an exact opposite voucher nets every account, party, and stock movement to 0.00 TRY.
        """
        with UnitOfWork(self._sf) as uow:
            orig = uow.vouchers.get_by_voucher_no(company_id, voucher_no)
            if orig is None or orig.period_id != period_id:
                raise ValidationServiceError(f"Voucher '{voucher_no}' not found in active period.", error_code="E10")
            if orig.source == "SYSTEM":
                raise ValidationServiceError("System closing vouchers cannot be reversed directly; reopen the period.", error_code="E23")
            if orig.status == "DRAFT":
                raise ValidationServiceError("Draft vouchers are not posted; delete the draft instead of reversing.", error_code="E03")
            if orig.status == "REVERSED":
                raise DuplicateEntityError(f"Voucher '{voucher_no}' has already been reversed.", error_code="E08")
            self._tx._check_period_open(uow, company_id, period_id, reversal_date)

            acc_map = {a.id: a.code for a in uow.accounts.list_all(company_id=company_id)}
            cust_map = {c.id: c.code for c in uow.customers.list_all(company_id=company_id)}
            supp_map = {s.id: s.code for s in uow.suppliers.list_all(company_id=company_id)}
            prod_map = {p.id: p.code for p in uow.products.list_all(company_id=company_id)}

            rev_lines: list[ManualLineInput] = []
            for ln in sorted(orig.lines, key=lambda x: x.line_no):
                if ln.line_source != "MANUAL":
                    continue
                code = acc_map[ln.account_id]
                party = cust_map.get(ln.customer_id) if ln.customer_id else supp_map.get(ln.supplier_id)
                prod = prod_map.get(ln.product_id) if ln.product_id else None
                # If reversing a SALE (600 Cr), emit 610 Dr with ref_voucher_no so domain engine restores exact original COGS!
                if orig.voucher_type == "SALE" and code == "600" and ln.credit > 0 and prod and ln.quantity:
                    rev_lines.append(
                        ManualLineInput(
                            line_no=ln.line_no,
                            account_code="610",
                            debit=ln.credit,
                            product_code=prod,
                            quantity=ln.quantity,
                            vat_rate=ln.vat_rate,
                            ref_voucher_no=orig.voucher_no,
                            description=f"REV {voucher_no}: {ln.description}",
                        )
                    )
                else:
                    rev_lines.append(
                        ManualLineInput(
                            line_no=ln.line_no,
                            account_code=code,
                            debit=ln.credit,
                            credit=ln.debit,
                            party_code=party,
                            product_code=prod if code == "153" else None,
                            quantity=ln.quantity if code == "153" else None,
                            vat_rate=ln.vat_rate,
                            ref_voucher_no=orig.voucher_no if code == "153" else None,
                            description=f"REV {voucher_no}: {ln.description}",
                        )
                    )
            orig_id = orig.id
            orig_tx_id = orig.transaction_id
            orig_vtype = orig.voucher_type

        def _mark_reversed(uow: UnitOfWork, rev_v: Voucher) -> None:
            ov = uow.vouchers.get_by_id(orig_id)
            if ov is not None:
                ov.status = "REVERSED"
                rev_v.reversed_voucher_id = ov.id
            if orig_tx_id is not None:
                otx = uow.transactions.get_by_id(orig_tx_id)
                if otx is not None:
                    otx.status = "REVERSED"
            uow.session.flush()

        rev_vtype = "SALES_RETURN" if orig_vtype == "SALE" else ("PURCHASE_RETURN" if orig_vtype == "PURCHASE" else "OTHER")
        rec = self._tx._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=reversal_date,
            phase="REG",
            voucher_type=rev_vtype,
            description=f"Reversal of {voucher_no}: {reason}",
            document_ref=f"REV-{voucher_no}",
            lines=rev_lines,
            create_transaction=False,
            status="POSTED",
            sync_stock=True,
            after_insert_hook=_mark_reversed,
        )
        self._audit.log_event(
            company_id=company_id,
            period_id=period_id,
            action="VOUCHER_REVERSED",
            entity_type="Voucher",
            entity_id=voucher_no,
            summary=f"Safely reversed voucher {voucher_no} via {rec.voucher_no}: {reason}",
            changes={"reversal_voucher_no": rec.voucher_no, "reason": reason},
        )
        return rec
