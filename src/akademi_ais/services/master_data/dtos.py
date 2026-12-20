"""Typed DTOs and shared validation helpers for Phase D5 Master Data Services."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Any

from akademi_ais.core.money import ZERO, dec, r2, r4, r6
from akademi_ais.services.exceptions import ValidationServiceError

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_MONEY = Decimal("999999999999.99")


def clean_code(raw: str, field_name: str = "Code") -> str:
    val = (raw or "").strip()
    if not val:
        raise ValidationServiceError(f"{field_name} is required.", error_code="E03")
    if len(val) > 32:
        raise ValidationServiceError(f"{field_name} exceeds maximum length (32).", error_code="E03")
    return val


def clean_text(raw: str, field_name: str, *, required: bool = False, max_len: int = 200) -> str:
    val = (raw or "").strip()
    if required and not val:
        raise ValidationServiceError(f"{field_name} is required.", error_code="E03")
    if len(val) > max_len:
        raise ValidationServiceError(f"{field_name} exceeds maximum length ({max_len}).", error_code="E03")
    return val


def validate_email(raw: str) -> str:
    val = (raw or "").strip()
    if val and not _EMAIL_RE.match(val):
        raise ValidationServiceError(f"Invalid email format: '{val}'.", error_code="E03")
    return val


def validate_tax_id(raw: str) -> str:
    """Optional Turkish VKN (10 digits) or TCKN (11 digits); empty allowed for walk-in/educational entities."""
    val = (raw or "").strip()
    if val and (not val.isdigit() or len(val) not in (10, 11)):
        raise ValidationServiceError("Tax/ID number must be 10 or 11 digits (or left blank).", error_code="E03")
    return val


def validate_money(raw: Any, field_name: str, *, allow_zero: bool = False) -> Decimal:
    if isinstance(raw, bool) or raw is None or str(raw).strip() == "":
        raise ValidationServiceError(f"{field_name} must be a valid decimal number.", error_code="E06")
    try:
        d = dec(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationServiceError(f"{field_name} is not a valid number.", error_code="E06") from exc
    if not d.is_finite():
        raise ValidationServiceError(f"{field_name} cannot be NaN or Infinity.", error_code="E06")
    if (allow_zero and d < ZERO) or (not allow_zero and d <= ZERO):
        raise ValidationServiceError(f"{field_name} must be {'non-negative' if allow_zero else 'positive'}.", error_code="E06")
    if d > _MAX_MONEY:
        raise ValidationServiceError(f"{field_name} exceeds supported financial range.", error_code="E06")
    return r2(d)


def validate_nonneg_qty(raw: Any, field_name: str) -> Decimal:
    if isinstance(raw, bool) or raw is None or str(raw).strip() == "":
        return ZERO
    try:
        d = dec(raw)
    except (InvalidOperation, ValueError) as exc:
        raise ValidationServiceError(f"{field_name} is not a valid quantity.", error_code="E06") from exc
    if not d.is_finite() or d < ZERO:
        raise ValidationServiceError(f"{field_name} must be a finite non-negative number.", error_code="E06")
    return r6(d)


# ---- Product Categories ----
@dataclass(frozen=True, slots=True)
class ProductCategoryDTO:
    id: int
    company_id: int
    code: str
    name: str
    description: str
    is_active: bool
    product_count: int = 0


@dataclass(frozen=True, slots=True)
class ProductCategoryCreateDTO:
    code: str
    name: str
    description: str = ""


@dataclass(frozen=True, slots=True)
class ProductCategoryUpdateDTO:
    name: str
    description: str = ""


# ---- Products ----
@dataclass(frozen=True, slots=True)
class ProductDTO:
    id: int
    company_id: int
    code: str
    barcode: str | None
    name_tr: str
    name_en: str
    description: str
    category_id: int | None
    category_name: str
    unit: str
    vat_rate_id: int
    vat_rate: Decimal
    list_price: Decimal
    min_stock_level: Decimal
    on_hand_qty: Decimal
    moving_avg_cost: Decimal
    stock_value: Decimal
    is_active: bool
    is_used: bool = False


@dataclass(frozen=True, slots=True)
class ProductCreateDTO:
    code: str
    name_tr: str
    name_en: str
    vat_rate_id: int
    list_price: Decimal
    category_id: int | None = None
    barcode: str | None = None
    unit: str = "pcs"
    min_stock_level: Decimal = ZERO
    description: str = ""


@dataclass(frozen=True, slots=True)
class ProductUpdateDTO:
    name_tr: str
    name_en: str
    vat_rate_id: int
    list_price: Decimal
    category_id: int | None = None
    barcode: str | None = None
    unit: str = "pcs"
    min_stock_level: Decimal = ZERO
    description: str = ""


# ---- Customers & Suppliers ----
@dataclass(frozen=True, slots=True)
class PartyCardDTO:
    id: int
    company_id: int
    party_type: str  # CUSTOMER | SUPPLIER
    code: str
    name: str
    contact_person: str
    tax_id: str
    city: str
    phone: str
    email: str
    address: str
    notes: str
    is_active: bool
    balance: Decimal = ZERO
    total_debit: Decimal = ZERO
    total_credit: Decimal = ZERO
    recent_entries: tuple[dict[str, Any], ...] = ()
    is_used: bool = False


@dataclass(frozen=True, slots=True)
class CustomerCreateDTO:
    code: str
    name: str
    tax_id: str = ""
    city: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    notes: str = ""


@dataclass(frozen=True, slots=True)
class CustomerUpdateDTO:
    name: str
    tax_id: str = ""
    city: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    notes: str = ""


@dataclass(frozen=True, slots=True)
class SupplierCreateDTO:
    code: str
    name: str
    contact_person: str = ""
    tax_id: str = ""
    city: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    notes: str = ""


@dataclass(frozen=True, slots=True)
class SupplierUpdateDTO:
    name: str
    contact_person: str = ""
    tax_id: str = ""
    city: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    notes: str = ""


# ---- Chart of Accounts ----
@dataclass(frozen=True, slots=True)
class AccountCardDTO:
    id: int
    company_id: int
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
    parent_account_id: int | None
    parent_code: str | None
    reflects_to_code: str | None
    is_active: bool
    balance: Decimal = ZERO
    is_used: bool = False


@dataclass(frozen=True, slots=True)
class AccountCreateDTO:
    code: str
    name_tr: str
    name_en: str
    account_class: int
    account_type: str
    normal_balance: str
    statement: str
    fs_line: str
    parent_account_id: int | None = None
    party_required: str | None = None
    product_required: bool = False
    postable: bool = True


@dataclass(frozen=True, slots=True)
class AccountUpdateDTO:
    name_tr: str
    name_en: str
    parent_account_id: int | None = None
    postable: bool = True


# ---- VAT & Settings & Company ----
@dataclass(frozen=True, slots=True)
class VATRateDTO:
    id: int
    company_id: int
    code: str
    rate: Decimal
    description: str
    valid_from: date | None
    valid_until: date | None
    is_default: bool
    is_active: bool
    is_used: bool = False


@dataclass(frozen=True, slots=True)
class CompanyCardDTO:
    id: int
    legal_name: str
    legal_name_en: str
    company_type: str
    sector: str
    tax_office: str
    tax_id: str | None
    address: str
    phone: str
    email: str
    currency: str
    expense_option: str
    inventory_method: str
    is_demo: bool
    is_active: bool


@dataclass(frozen=True, slots=True)
class CompanyUpdateDTO:
    legal_name: str
    legal_name_en: str = ""
    company_type: str = "Limited Company"
    sector: str = "Stationery Retail and Wholesale"
    tax_office: str = ""
    tax_id: str | None = None
    address: str = ""
    phone: str = ""
    email: str = ""


@dataclass(frozen=True, slots=True)
class CompanyWizardCreateDTO:
    legal_name: str
    legal_name_en: str = ""
    company_type: str = "Limited Company"
    sector: str = "Stationery Retail and Wholesale"
    tax_office: str = ""
    tax_id: str | None = None
    address: str = "Ankara, Türkiye"
    phone: str = ""
    email: str = ""
    period_code: str = "2026-12"
    fiscal_year: int = 2026
    period_start: date = date(2026, 12, 1)
    period_end: date = date(2026, 12, 31)
    corporate_tax_rate: Decimal = Decimal("0.25")
    default_vat_rate: Decimal = Decimal("0.20")


@dataclass(frozen=True, slots=True)
class ProductSearchItemDTO:
    """Lightweight SQL-indexed search result for fast commercial entry & barcode scanning."""
    id: int
    code: str
    barcode: str | None
    name_tr: str
    name_en: str
    category_id: int | None
    category_name: str
    unit: str
    vat_rate_id: int
    vat_rate: Decimal
    list_price: Decimal
    on_hand_qty: Decimal
    is_active: bool
