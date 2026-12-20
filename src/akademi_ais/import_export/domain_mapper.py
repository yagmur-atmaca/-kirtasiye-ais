"""Pure-domain AccountingContext DTOs and ORM-to-Domain mapper for D3 integration.

The DTOs below have zero SQLAlchemy or PySide6 imports so the accounting engine
can remain completely independent of persistence and UI frameworks.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from akademi_ais.models import (
    Account,
    AccountingPeriod,
    Company,
    Customer,
    FixedAsset,
    Product,
    Setting,
    Supplier,
    VATRate,
    Voucher,
)


@dataclass(frozen=True, slots=True)
class CompanyDTO:
    id: int
    legal_name: str
    legal_name_en: str
    currency: str
    expense_option: str
    inventory_method: str
    is_demo: bool


@dataclass(frozen=True, slots=True)
class PeriodDTO:
    id: int
    code: str
    fiscal_year: int
    start_date: date
    end_date: date
    status: str


@dataclass(frozen=True, slots=True)
class AccountDTO:
    code: str
    name_tr: str
    name_en: str
    account_class: int
    account_type: str
    normal_balance: str
    statement: str
    fs_line: str
    party_required: str | None
    product_required: bool
    postable: bool
    system_only: bool
    reflects_to_code: str | None
    is_active: bool


@dataclass(frozen=True, slots=True)
class PartyDTO:
    code: str
    party_type: str  # CUSTOMER | SUPPLIER
    name: str
    tax_id: str
    city: str
    is_active: bool


@dataclass(frozen=True, slots=True)
class ProductDTO:
    code: str
    name_en: str
    name_tr: str
    unit: str
    list_price: Decimal
    vat_rate: Decimal
    is_active: bool


@dataclass(frozen=True, slots=True)
class FixedAssetDTO:
    code: str
    name_en: str
    name_tr: str
    asset_account: str
    contra_account: str
    expense_account: str
    cost: Decimal
    acquisition_date: date
    useful_life_years: int
    method: str


@dataclass(frozen=True, slots=True)
class VoucherLineDTO:
    line_no: int
    account_code: str
    debit: Decimal
    credit: Decimal
    party_code: str | None
    product_code: str | None
    quantity: Decimal | None
    vat_rate: Decimal | None
    ref_voucher_no: str | None
    line_source: str
    description: str


@dataclass(frozen=True, slots=True)
class VoucherDTO:
    voucher_no: str
    voucher_date: date
    phase: str
    voucher_type: str
    source: str
    calc_stage: int
    document_ref: str
    description: str
    status: str
    lines: tuple[VoucherLineDTO, ...]


@dataclass(slots=True)
class AccountingContext:
    """In-memory snapshot loaded from SQLite, ready to feed the D3 accounting engine."""

    company: CompanyDTO
    period: PeriodDTO
    vat_rates: tuple[Decimal, ...]
    accounts: dict[str, AccountDTO] = field(default_factory=dict)
    parties: dict[str, PartyDTO] = field(default_factory=dict)
    products: dict[str, ProductDTO] = field(default_factory=dict)
    fixed_assets: dict[str, FixedAssetDTO] = field(default_factory=dict)
    vouchers: list[VoucherDTO] = field(default_factory=list)
    settings: dict[str, str] = field(default_factory=dict)


def load_accounting_context(
    session: Session,
    *,
    company_id: int,
    period_id: int,
) -> AccountingContext:
    """Load all master data and period vouchers from SQLite into pure domain DTOs."""
    company = session.get(Company, company_id)
    if company is None:
        raise ValueError(f"Company id={company_id} not found")
    period = session.get(AccountingPeriod, period_id)
    if period is None or period.company_id != company_id:
        raise ValueError(f"AccountingPeriod id={period_id} not found for company_id={company_id}")

    vat_rows = list(session.scalars(select(VATRate).where(VATRate.company_id == company_id).order_by(VATRate.rate)))
    vat_by_id = {v.id: v.rate for v in vat_rows}

    acc_rows = list(session.scalars(select(Account).where(Account.company_id == company_id).order_by(Account.code)))
    acc_code_by_id = {a.id: a.code for a in acc_rows}
    accounts = {
        a.code: AccountDTO(
            code=a.code,
            name_tr=a.name_tr,
            name_en=a.name_en,
            account_class=a.account_class,
            account_type=a.account_type,
            normal_balance=a.normal_balance,
            statement=a.statement,
            fs_line=a.fs_line,
            party_required=a.party_required,
            product_required=a.product_required,
            postable=a.postable,
            system_only=a.system_only,
            reflects_to_code=acc_code_by_id.get(a.reflects_to_id) if a.reflects_to_id else None,
            is_active=a.is_active,
        )
        for a in acc_rows
    }

    cust_rows = list(session.scalars(select(Customer).where(Customer.company_id == company_id).order_by(Customer.code)))
    supp_rows = list(session.scalars(select(Supplier).where(Supplier.company_id == company_id).order_by(Supplier.code)))
    cust_code_by_id = {c.id: c.code for c in cust_rows}
    supp_code_by_id = {s.id: s.code for s in supp_rows}
    parties: dict[str, PartyDTO] = {}
    for c in cust_rows:
        parties[c.code] = PartyDTO(c.code, "CUSTOMER", c.name, c.tax_id, c.city, c.is_active)
    for s in supp_rows:
        parties[s.code] = PartyDTO(s.code, "SUPPLIER", s.name, s.tax_id, s.city, s.is_active)

    prod_rows = list(session.scalars(select(Product).where(Product.company_id == company_id).order_by(Product.code)))
    prod_code_by_id = {p.id: p.code for p in prod_rows}
    products = {
        p.code: ProductDTO(
            code=p.code,
            name_en=p.name_en,
            name_tr=p.name_tr,
            unit=p.unit,
            list_price=p.list_price,
            vat_rate=vat_by_id[p.vat_rate_id],
            is_active=p.is_active,
        )
        for p in prod_rows
    }

    fa_rows = list(session.scalars(select(FixedAsset).where(FixedAsset.company_id == company_id).order_by(FixedAsset.code)))
    fixed_assets = {
        fa.code: FixedAssetDTO(
            code=fa.code,
            name_en=fa.name_en,
            name_tr=fa.name_tr,
            asset_account=acc_code_by_id[fa.asset_account_id],
            contra_account=acc_code_by_id[fa.contra_account_id],
            expense_account=acc_code_by_id[fa.expense_account_id],
            cost=fa.cost,
            acquisition_date=fa.acquisition_date,
            useful_life_years=fa.useful_life_years,
            method=fa.method,
        )
        for fa in fa_rows
    }

    v_rows = list(
        session.scalars(
            select(Voucher)
            .options(selectinload(Voucher.lines))
            .where(Voucher.period_id == period_id)
            .order_by(Voucher.voucher_date, Voucher.id)
        )
    )
    vno_by_id = {v.id: v.voucher_no for v in v_rows}
    vouchers: list[VoucherDTO] = []
    for v in v_rows:
        sorted_lines = sorted(v.lines, key=lambda ln: ln.line_no)
        line_dtos = tuple(
            VoucherLineDTO(
                line_no=ln.line_no,
                account_code=acc_code_by_id[ln.account_id],
                debit=ln.debit,
                credit=ln.credit,
                party_code=(
                    cust_code_by_id.get(ln.customer_id)
                    if ln.customer_id
                    else (supp_code_by_id.get(ln.supplier_id) if ln.supplier_id else None)
                ),
                product_code=prod_code_by_id.get(ln.product_id) if ln.product_id else None,
                quantity=ln.quantity,
                vat_rate=ln.vat_rate,
                ref_voucher_no=vno_by_id.get(ln.ref_voucher_id) if ln.ref_voucher_id else None,
                line_source=ln.line_source,
                description=ln.description,
            )
            for ln in sorted_lines
        )
        vouchers.append(
            VoucherDTO(
                voucher_no=v.voucher_no,
                voucher_date=v.voucher_date,
                phase=v.phase,
                voucher_type=v.voucher_type,
                source=v.source,
                calc_stage=v.calc_stage,
                document_ref=v.document_ref,
                description=v.description,
                status=v.status,
                lines=line_dtos,
            )
        )

    setting_rows = list(session.scalars(select(Setting).where(Setting.company_id == company_id)))
    settings = {s.key: s.value for s in setting_rows}

    return AccountingContext(
        company=CompanyDTO(
            id=company.id,
            legal_name=company.legal_name,
            legal_name_en=company.legal_name_en,
            currency=company.currency,
            expense_option=company.expense_option,
            inventory_method=company.inventory_method,
            is_demo=company.is_demo,
        ),
        period=PeriodDTO(
            id=period.id,
            code=period.code,
            fiscal_year=period.fiscal_year,
            start_date=period.start_date,
            end_date=period.end_date,
            status=period.status,
        ),
        vat_rates=tuple(v.rate for v in vat_rows),
        accounts=accounts,
        parties=parties,
        products=products,
        fixed_assets=fixed_assets,
        vouchers=vouchers,
        settings=settings,
    )
