"""TransactionService — dynamic double-entry voucher generation & atomic posting."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Callable, Literal

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, dec, r2, r4, r6
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.domain import DomainConfig, Engine
from akademi_ais.domain.vat_engine import net_from_gross, vat_amount
from akademi_ais.models import FixedAsset, Transaction, TransactionItem, Voucher, VoucherLine
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import (
    AccountingServiceError,
    CrossCompanyError,
    DuplicateEntityError,
    InsufficientStockError,
    PeriodClosedError,
    ValidationServiceError,
)


@dataclass(frozen=True, slots=True)
class CommercialItemInput:
    product_code: str
    quantity: Decimal
    unit_price: Decimal
    vat_rate: Decimal | None = None  # defaults to product's configured VAT rate


@dataclass(frozen=True, slots=True)
class ManualLineInput:
    line_no: int
    account_code: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO
    party_code: str | None = None
    product_code: str | None = None
    quantity: Decimal | None = None
    vat_rate: Decimal | None = None
    ref_voucher_no: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class PostingReceipt:
    transaction_id: int | None
    voucher_id: int
    voucher_no: str
    status: str
    total_debit: Decimal
    total_credit: Decimal
    cogs_amount: Decimal = ZERO
    stock_movements_count: int = 0


class TransactionService:
    """Atomic commercial transaction & double-entry voucher posting service.

    Every posting runs inside a single UnitOfWork with SQLite BEGIN IMMEDIATE
    write serialization for stock-affecting transactions, full domain validation
    (E01–E23), derived stock movement sync, and structured audit logging.
    Any failure rolls back 100% of DB writes.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._accounting = AccountingService(session_factory)
        self._audit = AuditService(session_factory)

    def _acquire_write_lock(self, uow: UnitOfWork) -> None:
        """Acquire SQLite IMMEDIATE write lock when not in a transaction to prevent double-selling stock."""
        try:
            conn = uow.session.connection()
            if conn.dialect.name == "sqlite" and not conn.in_transaction():
                conn.execute(text("BEGIN IMMEDIATE"))
        except Exception:
            pass

    def _next_voucher_no(self, uow: UnitOfWork, company_id: int, period_code: str) -> str:
        prefix = f"JV-{period_code}-"
        existing = uow.vouchers.list_all(company_id=company_id)
        max_seq = 0
        for v in existing:
            if v.voucher_no.startswith(prefix):
                tail = v.voucher_no[len(prefix) :]
                if tail.isdigit():
                    max_seq = max(max_seq, int(tail))
        return f"{prefix}{max_seq + 1:03d}"

    def _next_txn_no(self, uow: UnitOfWork, company_id: int) -> str:
        existing = uow.transactions.list_all(company_id=company_id)
        return f"TXN-{len(existing) + 1:05d}"

    def _get_account_or_raise(self, uow: UnitOfWork, company_id: int, code: str):
        acc = uow.accounts.get_by_code(company_id, code)
        if acc is None:
            raise ValidationServiceError(f"Account '{code}' does not exist in company {company_id}.", error_code="E01")
        if not acc.is_active:
            raise ValidationServiceError(f"Account '{code}' is inactive.", error_code="E19")
        if not acc.postable or acc.system_only:
            raise ValidationServiceError(f"Account '{code}' is not manually postable.", error_code="E02")
        return acc

    def _check_period_open(self, uow: UnitOfWork, company_id: int, period_id: int, txn_date: date):
        period = uow.periods.get_by_id(period_id)
        if period is None or period.company_id != company_id:
            raise CrossCompanyError(f"Period {period_id} does not belong to company {company_id}.")
        if period.status == "CLOSED":
            raise PeriodClosedError(f"Accounting period '{period.code}' is CLOSED; posting rejected (E22).")
        if not (period.start_date <= txn_date <= period.end_date):
            raise ValidationServiceError(
                f"Transaction date {txn_date} is outside period '{period.code}' ({period.start_date}..{period.end_date}).",
                error_code="E07",
            )
        return period

    def _settlement_account_code(self, payment_method: str, party_role: Literal["CUSTOMER", "SUPPLIER"]) -> str:
        pm = payment_method.upper()
        if pm == "CASH":
            return "100"
        if pm == "BANK":
            return "102"
        if pm == "CREDIT":
            return "120" if party_role == "CUSTOMER" else "320"
        raise ValidationServiceError(f"Unsupported payment method: {payment_method}", error_code="E03")

    def _post_core(
        self,
        *,
        company_id: int,
        period_id: int,
        voucher_no: str | None,
        txn_no: str | None,
        txn_date: date,
        phase: str,
        voucher_type: str,
        description: str,
        document_ref: str,
        lines: list[ManualLineInput],
        customer_id: int | None = None,
        supplier_id: int | None = None,
        payment_method: str | None = None,
        txn_items: list[dict] | None = None,
        create_transaction: bool = True,
        status: Literal["POSTED", "DRAFT"] = "POSTED",
        sync_stock: bool = True,
        after_insert_hook: Callable[[UnitOfWork, Voucher], None] | None = None,
    ) -> PostingReceipt:
        try:
            with UnitOfWork(self._sf) as uow:
                self._acquire_write_lock(uow)
                period = self._check_period_open(uow, company_id, period_id, txn_date)
                vno = voucher_no or self._next_voucher_no(uow, company_id, period.code)

                if uow.vouchers.get_by_voucher_no(company_id, vno) is not None:
                    raise DuplicateEntityError(f"Duplicate voucher number '{vno}'.", error_code="E08")

                # Validate company ownership of customer / supplier
                if customer_id is not None:
                    c_obj = uow.customers.get_by_id(customer_id)
                    if c_obj is None or c_obj.company_id != company_id:
                        raise CrossCompanyError("Customer does not belong to target company.")
                if supplier_id is not None:
                    s_obj = uow.suppliers.get_by_id(supplier_id)
                    if s_obj is None or s_obj.company_id != company_id:
                        raise CrossCompanyError("Supplier does not belong to target company.")

                txn_id: int | None = None
                if create_transaction:
                    tno = txn_no or self._next_txn_no(uow, company_id)
                    if uow.transactions.get_by_txn_no(company_id, tno) is not None:
                        raise DuplicateEntityError(f"Duplicate transaction number '{tno}'.", error_code="E08")
                    txn = uow.transactions.add(
                        Transaction(
                            company_id=company_id,
                            period_id=period_id,
                            txn_no=tno,
                            txn_date=txn_date,
                            txn_type=voucher_type,
                            customer_id=customer_id,
                            supplier_id=supplier_id,
                            payment_method=payment_method,
                            document_ref=document_ref,
                            description=description,
                            status=status,
                        )
                    )
                    txn_id = txn.id
                    for item in txn_items or []:
                        uow.transaction_items.add(
                            TransactionItem(
                                transaction_id=txn.id,
                                line_no=item["line_no"],
                                product_id=item["product_id"],
                                quantity=r6(item["quantity"]),
                                unit_price=r2(item["unit_price"]),
                                vat_rate=r4(item["vat_rate"]),
                                net_amount=r2(item["net_amount"]),
                                vat_amount=r2(item["vat_amount"]),
                                gross_amount=r2(item["gross_amount"]),
                            )
                        )

                voucher = uow.vouchers.add(
                    Voucher(
                        company_id=company_id,
                        period_id=period_id,
                        transaction_id=txn_id,
                        voucher_no=vno,
                        voucher_date=txn_date,
                        phase=phase,
                        voucher_type=voucher_type,
                        source="USER",
                        calc_stage=0,
                        document_ref=document_ref,
                        description=description,
                        status=status,
                        posted_at=datetime.now(timezone.utc) if status == "POSTED" else None,
                    )
                )

                # Resolve accounts, parties, products, ref vouchers strictly within company_id
                cust_by_code = {c.code: c for c in uow.customers.list_all(company_id=company_id)}
                supp_by_code = {s.code: s for s in uow.suppliers.list_all(company_id=company_id)}
                prod_by_code = {p.code: p for p in uow.products.list_all(company_id=company_id)}

                total_dr = ZERO
                total_cr = ZERO
                for ln in lines:
                    acc = self._get_account_or_raise(uow, company_id, ln.account_code)
                    dr = r2(dec(ln.debit))
                    cr = r2(dec(ln.credit))
                    if dr < 0 or cr < 0:
                        raise ValidationServiceError("Negative debit or credit amount is forbidden.", error_code="E06")
                    if (dr > 0 and cr > 0) or (dr == 0 and cr == 0):
                        raise ValidationServiceError(
                            f"Line {ln.line_no} must have exactly one positive side (debit or credit).",
                            error_code="E05",
                        )

                    ln_cust_id = None
                    ln_supp_id = None
                    if ln.party_code:
                        if ln.party_code in cust_by_code:
                            ln_cust_id = cust_by_code[ln.party_code].id
                        elif ln.party_code in supp_by_code:
                            ln_supp_id = supp_by_code[ln.party_code].id
                        else:
                            raise ValidationServiceError(f"Unknown party code '{ln.party_code}'.", error_code="E11")

                    ln_prod_id = None
                    if ln.product_code:
                        if ln.product_code not in prod_by_code:
                            raise ValidationServiceError(f"Unknown product code '{ln.product_code}'.", error_code="E12")
                        ln_prod_id = prod_by_code[ln.product_code].id

                    ref_vid = None
                    if ln.ref_voucher_no:
                        rv = uow.vouchers.get_by_voucher_no(company_id, ln.ref_voucher_no)
                        if rv is None:
                            raise ValidationServiceError(
                                f"Referenced voucher '{ln.ref_voucher_no}' not found.", error_code="E16"
                            )
                        ref_vid = rv.id

                    uow.voucher_lines.add(
                        VoucherLine(
                            voucher_id=voucher.id,
                            line_no=ln.line_no,
                            account_id=acc.id,
                            debit=dr,
                            credit=cr,
                            customer_id=ln_cust_id,
                            supplier_id=ln_supp_id,
                            product_id=ln_prod_id,
                            quantity=r6(dec(ln.quantity)) if ln.quantity is not None else None,
                            vat_rate=r4(dec(ln.vat_rate)) if ln.vat_rate is not None else None,
                            ref_voucher_id=ref_vid,
                            line_source="MANUAL",
                            description=ln.description or description,
                        )
                    )
                    total_dr += dr
                    total_cr += cr

                if len(lines) < 2:
                    raise ValidationServiceError("Voucher must contain at least 2 lines (E20).", error_code="E20")
                if total_dr != total_cr:
                    raise ValidationServiceError(
                        f"Voucher '{vno}' is unbalanced: DR={total_dr} != CR={total_cr}.", error_code="E04"
                    )

                if after_insert_hook is not None:
                    after_insert_hook(uow, voucher)

                cogs_amt = ZERO
                mv_count = 0
                if status == "POSTED":
                    # Run full domain validation + MWA stock simulation inside the SAME transaction!
                    comp = self._accounting.compute_period_in_uow(
                        uow,
                        company_id,
                        period_id,
                        enforce_entry_order=False,
                        sync_stock_movements=sync_stock,
                    )
                    res = comp.result
                    if vno in res.invalid_vouchers:
                        # Collect exact error codes for this voucher
                        codes = set(res.voucher_errors.get(vno, set()))
                        for idx_l, l_errs in res.line_errors.items():
                            if idx_l < len(comp.context.vouchers) or True:
                                codes |= l_errs
                        # Specifically check lines belonging to vno
                        v_specific = set(res.voucher_errors.get(vno, set()))
                        # Re-extract from domain lines via compute_period_in_uow
                        _, _, d_lines = DomainConfig.from_accounting_context(comp.context)
                        for idx_i, dl in enumerate(d_lines):
                            if dl.voucher_no == vno:
                                v_specific |= res.line_errors.get(idx_i, set())
                        final_codes = sorted(v_specific or codes)
                        primary = final_codes[0] if final_codes else "E03"
                        if "E13" in final_codes:
                            raise InsufficientStockError(
                                f"Posting '{vno}' rejected: insufficient stock (E13).",
                                details={"voucher_no": vno, "error_codes": final_codes},
                            )
                        raise ValidationServiceError(
                            f"Posting '{vno}' failed domain controls: {', '.join(final_codes)}.",
                            error_code=primary,
                            details={"voucher_no": vno, "error_codes": final_codes},
                        )
                    v_moves = [m for m in res.movements if m.voucher_no == vno]
                    cogs_amt = sum((m.cogs for m in v_moves), ZERO)
                    mv_count = len(v_moves)

                self._audit.log_in_uow(
                    uow,
                    company_id=company_id,
                    period_id=period_id,
                    action="TXN_POSTED" if status == "POSTED" else "TXN_CREATED",
                    entity_type="Voucher",
                    entity_id=vno,
                    summary=f"{voucher_type} {vno} ({status}): DR=CR={total_dr} TRY.",
                    changes={"total_debit": str(total_dr), "cogs": str(cogs_amt), "status": status},
                )
                uow.commit()
                return PostingReceipt(
                    transaction_id=txn_id,
                    voucher_id=voucher.id,
                    voucher_no=vno,
                    status=status,
                    total_debit=total_dr,
                    total_credit=total_cr,
                    cogs_amount=cogs_amt,
                    stock_movements_count=mv_count,
                )
        except AccountingServiceError as exc:
            # Record rejected attempt in a separate audit transaction (without affecting financial tables)
            try:
                self._audit.log_event(
                    company_id=company_id,
                    period_id=period_id,
                    action="TXN_REJECTED",
                    entity_type="Voucher",
                    entity_id=voucher_no or "AUTO",
                    summary=f"Rejected {voucher_type}: {exc.message}",
                    outcome="REJECTED",
                    error_code=exc.error_code,
                )
            except Exception:
                pass
            raise
        except IntegrityError as exc:
            raise DuplicateEntityError(f"Database integrity violation: {exc.orig}", error_code="E08") from exc

    # ------------------------------------------------------------------ commercial builders
    def post_opening_capital(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        cash_amount: Decimal,
        bank_amount: Decimal,
        document_ref: str = "OPENING",
        description: str = "Opening capital contribution",
    ) -> tuple[PostingReceipt, PostingReceipt]:
        cash = r2(dec(cash_amount))
        bank = r2(dec(bank_amount))
        total = cash + bank
        if total <= 0:
            raise ValidationServiceError("Opening capital total must be positive.", error_code="E06")
        r1 = self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="OPN",
            voucher_type="OPENING",
            description=f"{description} (commitment)",
            document_ref=document_ref,
            lines=[
                ManualLineInput(1, "501", debit=total, description="Unpaid capital commitment"),
                ManualLineInput(2, "500", credit=total, description="Share capital"),
            ],
        )
        pay_lines: list[ManualLineInput] = []
        ln_no = 1
        if cash > 0:
            pay_lines.append(ManualLineInput(ln_no, "100", debit=cash, description="Capital paid in cash"))
            ln_no += 1
        if bank > 0:
            pay_lines.append(ManualLineInput(ln_no, "102", debit=bank, description="Capital paid to bank"))
            ln_no += 1
        pay_lines.append(ManualLineInput(ln_no, "501", credit=total, description="Unpaid capital settled"))
        r2_rec = self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="OPN",
            voucher_type="OPENING",
            description=f"{description} (paid-in)",
            document_ref=document_ref,
            lines=pay_lines,
        )
        return r1, r2_rec

    def post_purchase(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        supplier_code: str,
        items: list[CommercialItemInput],
        payment_method: Literal["CREDIT", "CASH", "BANK"] = "CREDIT",
        vat_inclusive: bool = False,
        document_ref: str = "",
        description: str = "Merchandise purchase",
        voucher_no: str | None = None,
        after_insert_hook: Callable[[UnitOfWork, Voucher], None] | None = None,
    ) -> PostingReceipt:
        if not items:
            raise ValidationServiceError("Purchase requires at least one product item.", error_code="E03")
        with UnitOfWork(self._sf) as uow:
            supp = uow.suppliers.get_by_code(company_id, supplier_code)
            if supp is None:
                raise ValidationServiceError(f"Supplier '{supplier_code}' not found.", error_code="E11")
            vat_by_id = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            prods = {p.code: p for p in uow.products.list_all(company_id=company_id)}

            lines: list[ManualLineInput] = []
            txn_items: list[dict] = []
            vat_buckets: dict[Decimal, Decimal] = defaultdict(Decimal)
            ln_no = 1
            grand_total = ZERO

            for it in items:
                prod = prods.get(it.product_code)
                if prod is None:
                    raise ValidationServiceError(f"Product '{it.product_code}' not found.", error_code="E12")
                rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vat_by_id[prod.vat_rate_id]
                qty = dec(it.quantity)
                upx = dec(it.unit_price)
                if qty <= 0 or upx <= 0:
                    raise ValidationServiceError("Quantity and unit price must be positive.", error_code="E06")
                if vat_inclusive:
                    gross = r2(qty * upx)
                    net, vat = net_from_gross(gross, rate)
                else:
                    net = r2(qty * upx)
                    vat = vat_amount(net, rate)
                    gross = net + vat

                lines.append(
                    ManualLineInput(
                        line_no=ln_no,
                        account_code="153",
                        debit=net,
                        product_code=prod.code,
                        quantity=qty,
                        vat_rate=rate,
                        description=f"{prod.name_en} {qty} @{upx}",
                    )
                )
                txn_items.append(
                    {
                        "line_no": ln_no,
                        "product_id": prod.id,
                        "quantity": qty,
                        "unit_price": r2(net / qty),
                        "vat_rate": rate,
                        "net_amount": net,
                        "vat_amount": vat,
                        "gross_amount": gross,
                    }
                )
                vat_buckets[rate] += vat
                grand_total += net
                ln_no += 1

            for rate, v_amt in sorted(vat_buckets.items()):
                if v_amt > 0:
                    lines.append(
                        ManualLineInput(
                            line_no=ln_no,
                            account_code="191",
                            debit=v_amt,
                            vat_rate=rate,
                            description=f"Input VAT {rate * 100:.0f}%",
                        )
                    )
                    grand_total += v_amt
                    ln_no += 1

            settle_acc = self._settlement_account_code(payment_method, "SUPPLIER")
            lines.append(
                ManualLineInput(
                    line_no=ln_no,
                    account_code=settle_acc,
                    credit=grand_total,
                    party_code=supplier_code if settle_acc == "320" else None,
                    description=f"Settlement ({payment_method}) - {supp.name}",
                )
            )
            supp_id = supp.id

        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=voucher_no,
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
            after_insert_hook=after_insert_hook,
        )

    def post_sale(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        customer_code: str,
        items: list[CommercialItemInput],
        payment_method: Literal["CREDIT", "CASH", "BANK"] = "CREDIT",
        vat_inclusive: bool = False,
        document_ref: str = "",
        description: str = "Merchandise sale",
        voucher_no: str | None = None,
        after_insert_hook: Callable[[UnitOfWork, Voucher], None] | None = None,
    ) -> PostingReceipt:
        if not items:
            raise ValidationServiceError("Sale requires at least one product item.", error_code="E03")
        with UnitOfWork(self._sf) as uow:
            cust = uow.customers.get_by_code(company_id, customer_code)
            if cust is None:
                raise ValidationServiceError(f"Customer '{customer_code}' not found.", error_code="E11")
            vat_by_id = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            prods = {p.code: p for p in uow.products.list_all(company_id=company_id)}

            rev_lines: list[ManualLineInput] = []
            txn_items: list[dict] = []
            vat_buckets: dict[Decimal, Decimal] = defaultdict(Decimal)
            ln_no = 2  # line 1 is receivable/cash/bank debit
            grand_total = ZERO

            for it in items:
                prod = prods.get(it.product_code)
                if prod is None:
                    raise ValidationServiceError(f"Product '{it.product_code}' not found.", error_code="E12")
                rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vat_by_id[prod.vat_rate_id]
                qty = dec(it.quantity)
                upx = dec(it.unit_price)
                if qty <= 0 or upx <= 0:
                    raise ValidationServiceError("Quantity and unit price must be positive.", error_code="E06")
                if vat_inclusive:
                    gross = r2(qty * upx)
                    net, vat = net_from_gross(gross, rate)
                else:
                    net = r2(qty * upx)
                    vat = vat_amount(net, rate)
                    gross = net + vat

                rev_lines.append(
                    ManualLineInput(
                        line_no=ln_no,
                        account_code="600",
                        credit=net,
                        product_code=prod.code,
                        quantity=qty,
                        vat_rate=rate,
                        description=f"{prod.name_en} {qty} @{upx}",
                    )
                )
                txn_items.append(
                    {
                        "line_no": ln_no,
                        "product_id": prod.id,
                        "quantity": qty,
                        "unit_price": r2(net / qty),
                        "vat_rate": rate,
                        "net_amount": net,
                        "vat_amount": vat,
                        "gross_amount": gross,
                    }
                )
                vat_buckets[rate] += vat
                grand_total += net
                ln_no += 1

            for rate, v_amt in sorted(vat_buckets.items()):
                if v_amt > 0:
                    rev_lines.append(
                        ManualLineInput(
                            line_no=ln_no,
                            account_code="391",
                            credit=v_amt,
                            vat_rate=rate,
                            description=f"Output VAT {rate * 100:.0f}%",
                        )
                    )
                    grand_total += v_amt
                    ln_no += 1

            settle_acc = self._settlement_account_code(payment_method, "CUSTOMER")
            lines = [
                ManualLineInput(
                    line_no=1,
                    account_code=settle_acc,
                    debit=grand_total,
                    party_code=customer_code if settle_acc == "120" else None,
                    description=f"Receivable/Receipt ({payment_method}) - {cust.name}",
                )
            ] + rev_lines
            cust_id = cust.id

        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=voucher_no,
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
            after_insert_hook=after_insert_hook,
        )

    def post_sales_return(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        ref_voucher_no: str,
        customer_code: str,
        items: list[CommercialItemInput],
        payment_method: Literal["CREDIT", "CASH", "BANK"] = "CREDIT",
        document_ref: str = "",
        description: str = "Sales return",
    ) -> PostingReceipt:
        with UnitOfWork(self._sf) as uow:
            cust = uow.customers.get_by_code(company_id, customer_code)
            if cust is None:
                raise ValidationServiceError(f"Customer '{customer_code}' not found.", error_code="E11")
            vat_by_id = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            prods = {p.code: p for p in uow.products.list_all(company_id=company_id)}

            lines: list[ManualLineInput] = []
            vat_buckets: dict[Decimal, Decimal] = defaultdict(Decimal)
            ln_no = 1
            grand_total = ZERO
            for it in items:
                prod = prods.get(it.product_code)
                if prod is None:
                    raise ValidationServiceError(f"Product '{it.product_code}' not found.", error_code="E12")
                rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vat_by_id[prod.vat_rate_id]
                net = r2(dec(it.quantity) * dec(it.unit_price))
                vat = vat_amount(net, rate)
                lines.append(
                    ManualLineInput(
                        line_no=ln_no,
                        account_code="610",
                        debit=net,
                        product_code=prod.code,
                        quantity=dec(it.quantity),
                        vat_rate=rate,
                        ref_voucher_no=ref_voucher_no,
                        description=f"Sales return {prod.name_en} {it.quantity} @{it.unit_price}",
                    )
                )
                vat_buckets[rate] += vat
                grand_total += net
                ln_no += 1

            for rate, v_amt in sorted(vat_buckets.items()):
                if v_amt > 0:
                    lines.append(
                        ManualLineInput(
                            line_no=ln_no,
                            account_code="391",
                            debit=v_amt,
                            vat_rate=rate,
                            description=f"Output VAT reversed {rate * 100:.0f}%",
                        )
                    )
                    grand_total += v_amt
                    ln_no += 1

            settle_acc = self._settlement_account_code(payment_method, "CUSTOMER")
            lines.append(
                ManualLineInput(
                    line_no=ln_no,
                    account_code=settle_acc,
                    credit=grand_total,
                    party_code=customer_code if settle_acc == "120" else None,
                    description=f"Credit note to {cust.name}",
                )
            )
            cust_id = cust.id

        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="SALES_RETURN",
            description=description,
            document_ref=document_ref,
            lines=lines,
            customer_id=cust_id,
            payment_method=payment_method,
        )

    def post_purchase_return(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        ref_voucher_no: str,
        supplier_code: str,
        items: list[CommercialItemInput],
        payment_method: Literal["CREDIT", "CASH", "BANK"] = "CREDIT",
        document_ref: str = "",
        description: str = "Purchase return",
    ) -> PostingReceipt:
        with UnitOfWork(self._sf) as uow:
            supp = uow.suppliers.get_by_code(company_id, supplier_code)
            if supp is None:
                raise ValidationServiceError(f"Supplier '{supplier_code}' not found.", error_code="E11")
            vat_by_id = {v.id: v.rate for v in uow.vat_rates.list_all(company_id=company_id)}
            prods = {p.code: p for p in uow.products.list_all(company_id=company_id)}

            cr_lines: list[ManualLineInput] = []
            vat_buckets: dict[Decimal, Decimal] = defaultdict(Decimal)
            ln_no = 2
            grand_total = ZERO
            for it in items:
                prod = prods.get(it.product_code)
                if prod is None:
                    raise ValidationServiceError(f"Product '{it.product_code}' not found.", error_code="E12")
                rate = r4(dec(it.vat_rate)) if it.vat_rate is not None else vat_by_id[prod.vat_rate_id]
                net = r2(dec(it.quantity) * dec(it.unit_price))
                vat = vat_amount(net, rate)
                cr_lines.append(
                    ManualLineInput(
                        line_no=ln_no,
                        account_code="153",
                        credit=net,
                        product_code=prod.code,
                        quantity=dec(it.quantity),
                        vat_rate=rate,
                        ref_voucher_no=ref_voucher_no,
                        description=f"Purchase return {prod.name_en} {it.quantity} @{it.unit_price}",
                    )
                )
                vat_buckets[rate] += vat
                grand_total += net
                ln_no += 1

            for rate, v_amt in sorted(vat_buckets.items()):
                if v_amt > 0:
                    cr_lines.append(
                        ManualLineInput(
                            line_no=ln_no,
                            account_code="191",
                            credit=v_amt,
                            vat_rate=rate,
                            description=f"Input VAT reversed {rate * 100:.0f}%",
                        )
                    )
                    grand_total += v_amt
                    ln_no += 1

            settle_acc = self._settlement_account_code(payment_method, "SUPPLIER")
            lines = [
                ManualLineInput(
                    line_no=1,
                    account_code=settle_acc,
                    debit=grand_total,
                    party_code=supplier_code if settle_acc == "320" else None,
                    description=f"Debit note to {supp.name}",
                )
            ] + cr_lines
            supp_id = supp.id

        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="PURCHASE_RETURN",
            description=description,
            document_ref=document_ref,
            lines=lines,
            supplier_id=supp_id,
            payment_method=payment_method,
        )

    def post_collection(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        customer_code: str,
        amount: Decimal,
        payment_method: Literal["BANK", "CASH"] = "BANK",
        document_ref: str = "",
        description: str = "Customer collection",
    ) -> PostingReceipt:
        amt = r2(dec(amount))
        if amt <= 0:
            raise ValidationServiceError("Collection amount must be positive.", error_code="E06")
        with UnitOfWork(self._sf) as uow:
            cust = uow.customers.get_by_code(company_id, customer_code)
            if cust is None:
                raise ValidationServiceError(f"Customer '{customer_code}' not found.", error_code="E11")
            cust_id = cust.id
        acc = "102" if payment_method == "BANK" else "100"
        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="COLLECTION",
            description=description,
            document_ref=document_ref,
            customer_id=cust_id,
            payment_method=payment_method,
            lines=[
                ManualLineInput(1, acc, debit=amt, description=f"Receipt ({payment_method})"),
                ManualLineInput(2, "120", credit=amt, party_code=customer_code, description=description),
            ],
        )

    def post_payment(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        supplier_code: str,
        amount: Decimal,
        payment_method: Literal["BANK", "CASH"] = "BANK",
        document_ref: str = "",
        description: str = "Supplier payment",
    ) -> PostingReceipt:
        amt = r2(dec(amount))
        if amt <= 0:
            raise ValidationServiceError("Payment amount must be positive.", error_code="E06")
        with UnitOfWork(self._sf) as uow:
            supp = uow.suppliers.get_by_code(company_id, supplier_code)
            if supp is None:
                raise ValidationServiceError(f"Supplier '{supplier_code}' not found.", error_code="E11")
            supp_id = supp.id
        acc = "102" if payment_method == "BANK" else "100"
        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="PAYMENT",
            description=description,
            document_ref=document_ref,
            supplier_id=supp_id,
            payment_method=payment_method,
            lines=[
                ManualLineInput(1, "320", debit=amt, party_code=supplier_code, description=description),
                ManualLineInput(2, acc, credit=amt, description=f"Disbursement ({payment_method})"),
            ],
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
        payment_method: Literal["BANK", "CASH"] = "BANK",
        document_ref: str = "",
        description: str = "Operating expense",
    ) -> PostingReceipt:
        net = r2(dec(net_amount))
        if net <= 0:
            raise ValidationServiceError("Expense net amount must be positive.", error_code="E06")
        rate = r4(dec(vat_rate)) if vat_rate is not None else None
        vat = vat_amount(net, rate) if (rate is not None and rate > 0) else ZERO
        gross = net + vat
        pay_acc = "102" if payment_method == "BANK" else "100"
        lines = [ManualLineInput(1, expense_account_code, debit=net, vat_rate=rate, description=description)]
        ln_no = 2
        if vat > 0:
            lines.append(ManualLineInput(ln_no, "191", debit=vat, vat_rate=rate, description="Input VAT"))
            ln_no += 1
        lines.append(ManualLineInput(ln_no, pay_acc, credit=gross, description=f"Paid via {payment_method}"))
        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="EXPENSE",
            description=description,
            document_ref=document_ref,
            payment_method=payment_method,
            lines=lines,
        )

    def post_cash_bank_transfer(
        self,
        *,
        company_id: int,
        period_id: int,
        txn_date: date,
        amount: Decimal,
        direction: Literal["CASH_TO_BANK", "BANK_TO_CASH"] = "CASH_TO_BANK",
        document_ref: str = "",
        description: str = "Cash / Bank transfer",
    ) -> PostingReceipt:
        amt = r2(dec(amount))
        if amt <= 0:
            raise ValidationServiceError("Transfer amount must be positive.", error_code="E06")
        dr_acc, cr_acc = ("102", "100") if direction == "CASH_TO_BANK" else ("100", "102")
        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=txn_date,
            phase="REG",
            voucher_type="TRANSFER",
            description=description,
            document_ref=document_ref,
            lines=[
                ManualLineInput(1, dr_acc, debit=amt, description=description),
                ManualLineInput(2, cr_acc, credit=amt, description=description),
            ],
        )

    def post_manual_voucher(
        self,
        *,
        company_id: int,
        period_id: int,
        voucher_date: date,
        phase: str,
        voucher_type: str,
        description: str,
        lines: list[ManualLineInput],
        voucher_no: str | None = None,
        document_ref: str = "",
        status: Literal["POSTED", "DRAFT"] = "POSTED",
    ) -> PostingReceipt:
        return self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=voucher_no,
            txn_no=None,
            txn_date=voucher_date,
            phase=phase,
            voucher_type=voucher_type,
            description=description,
            document_ref=document_ref,
            lines=lines,
            create_transaction=False,
            status=status,
        )

    def reverse_voucher(
        self,
        *,
        company_id: int,
        period_id: int,
        voucher_no: str,
        reversal_date: date,
        reason: str = "Reversal entry",
    ) -> PostingReceipt:
        """Create an equal-and-opposite reversal voucher instead of deleting posted history."""
        with UnitOfWork(self._sf) as uow:
            orig = uow.vouchers.get_by_voucher_no(company_id, voucher_no)
            if orig is None or orig.period_id != period_id:
                raise ValidationServiceError(f"Voucher '{voucher_no}' not found in period.", error_code="E10")
            if orig.source == "SYSTEM":
                raise ValidationServiceError("System closing vouchers must be reversed via PeriodClosingService.", error_code="E23")
            if orig.status == "REVERSED":
                raise DuplicateEntityError(f"Voucher '{voucher_no}' is already reversed.", error_code="E08")
            acc_map = {a.id: a.code for a in uow.accounts.list_all(company_id=company_id)}
            cust_map = {c.id: c.code for c in uow.customers.list_all(company_id=company_id)}
            supp_map = {s.id: s.code for s in uow.suppliers.list_all(company_id=company_id)}

            rev_lines = []
            for ln in sorted(orig.lines, key=lambda x: x.line_no):
                party = cust_map.get(ln.customer_id) if ln.customer_id else supp_map.get(ln.supplier_id)
                rev_lines.append(
                    ManualLineInput(
                        line_no=ln.line_no,
                        account_code=acc_map[ln.account_id],
                        debit=ln.credit,
                        credit=ln.debit,
                        party_code=party,
                        description=f"REV {voucher_no}: {ln.description}",
                    )
                )
            orig_id = orig.id

        def _mark_reversed(uow: UnitOfWork, rev_voucher: Voucher) -> None:
            orig_v = uow.vouchers.get_by_id(orig_id)
            if orig_v is not None:
                orig_v.status = "REVERSED"
                rev_voucher.reversed_voucher_id = orig_v.id
                uow.session.flush()

        rec = self._post_core(
            company_id=company_id,
            period_id=period_id,
            voucher_no=None,
            txn_no=None,
            txn_date=reversal_date,
            phase="REG",
            voucher_type="OTHER",
            description=f"Reversal of {voucher_no}: {reason}",
            document_ref=f"REV-{voucher_no}",
            lines=rev_lines,
            create_transaction=False,
            status="POSTED",
            after_insert_hook=_mark_reversed,
        )
        self._audit.log_event(
            company_id=company_id,
            period_id=period_id,
            action="VOUCHER_REVERSED",
            entity_type="Voucher",
            entity_id=voucher_no,
            summary=f"Reversed voucher {voucher_no} via {rec.voucher_no}: {reason}",
            changes={"reversal_voucher_no": rec.voucher_no},
        )
        return rec
