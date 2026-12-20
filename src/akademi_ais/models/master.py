"""Master-data SQLAlchemy 2.0 ORM models (Companies, Periods, VAT Rates, Accounts, Customers, Suppliers, Categories, Products, Fixed Assets)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from akademi_ais.database.base import Base
from akademi_ais.database.types import MoneyType, RateType, UnitCostType


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        CheckConstraint("length(currency) = 3", name="currency_iso3"),
        Index("ix_companies_legal_name", "legal_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    legal_name: Mapped[str] = mapped_column(String(200), nullable=False)
    legal_name_en: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    company_type: Mapped[str] = mapped_column(String(80), nullable=False, default="Limited Company")
    sector: Mapped[str] = mapped_column(String(120), nullable=False, default="Stationery Retail and Wholesale")
    tax_office: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    tax_id: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True)
    address: Mapped[str] = mapped_column(String(300), nullable=False, default="Ankara, Türkiye")
    phone: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    email: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="TRY")
    expense_option: Mapped[str] = mapped_column(String(8), nullable=False, default="7/A")
    inventory_method: Mapped[str] = mapped_column(String(32), nullable=False, default="MWA")
    is_demo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


class AccountingPeriod(Base):
    __tablename__ = "accounting_periods"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("start_date < end_date", name="valid_date_range"),
        CheckConstraint("status IN ('OPEN','CLOSED','REOPENED')", name="valid_period_status"),
        Index("ix_periods_company_dates", "company_id", "start_date", "end_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    fiscal_year: Mapped[int] = mapped_column(Integer, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="OPEN")
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class VATRate(Base):
    __tablename__ = "vat_rates"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        UniqueConstraint("company_id", "rate"),
        CheckConstraint("rate >= 0 AND rate <= 10000", name="valid_vat_rate_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    rate: Mapped[Decimal] = mapped_column(RateType, nullable=False)
    description: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("account_class BETWEEN 1 AND 7", name="valid_tdhp_class"),
        CheckConstraint("normal_balance IN ('D','C','-')", name="valid_normal_balance"),
        CheckConstraint("statement IN ('BS','IS','CLOSING','COST')", name="valid_statement"),
        CheckConstraint("party_required IS NULL OR party_required IN ('CUSTOMER','SUPPLIER')", name="valid_party_req"),
        Index("ix_accounts_company_code", "company_id", "code"),
        Index("ix_accounts_fs_line", "fs_line"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name_tr: Mapped[str] = mapped_column(String(160), nullable=False)
    name_en: Mapped[str] = mapped_column(String(160), nullable=False)
    account_class: Mapped[int] = mapped_column(Integer, nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), nullable=False)
    normal_balance: Mapped[str] = mapped_column(String(1), nullable=False)
    statement: Mapped[str] = mapped_column(String(16), nullable=False)
    fs_line: Mapped[str] = mapped_column(String(32), nullable=False)
    party_required: Mapped[str | None] = mapped_column(String(16), nullable=True)
    product_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    postable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    system_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parent_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True)
    reflects_to_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    reflects_to: Mapped[Account | None] = relationship("Account", remote_side=[id], foreign_keys=[reflects_to_id])


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        Index("ix_customers_company_code", "company_id", "code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    tax_id: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    city: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    email: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    address: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    notes: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


class Supplier(Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        Index("ix_suppliers_company_code", "company_id", "code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_person: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    tax_id: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    city: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(40), nullable=False, default="")
    email: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    address: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    notes: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


class ProductCategory(Base):
    __tablename__ = "product_categories"
    __table_args__ = (UniqueConstraint("company_id", "code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        UniqueConstraint("company_id", "barcode", name="uq_products_company_barcode"),
        CheckConstraint("list_price > 0", name="positive_list_price"),
        CheckConstraint("min_stock_level >= 0", name="nonneg_min_stock"),
        Index("ix_products_company_code", "company_id", "code"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("product_categories.id", ondelete="RESTRICT"), nullable=True)
    vat_rate_id: Mapped[int] = mapped_column(ForeignKey("vat_rates.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    barcode: Mapped[str | None] = mapped_column(String(64), nullable=True)
    name_en: Mapped[str] = mapped_column(String(160), nullable=False)
    name_tr: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    unit: Mapped[str] = mapped_column(String(24), nullable=False, default="pcs")
    list_price: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    min_stock_level: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False, default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


class FixedAsset(Base):
    __tablename__ = "fixed_assets"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("cost > 0", name="positive_asset_cost"),
        CheckConstraint("useful_life_years > 0", name="positive_useful_life"),
        CheckConstraint("status IN ('ACTIVE','DISPOSED','FULLY_DEPRECIATED')", name="valid_asset_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    name_en: Mapped[str] = mapped_column(String(160), nullable=False)
    name_tr: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    asset_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    contra_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    expense_account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    cost: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    acquisition_date: Mapped[date] = mapped_column(Date, nullable=False)
    useful_life_years: Mapped[int] = mapped_column(Integer, nullable=False)
    method: Mapped[str] = mapped_column(String(32), nullable=False, default="STRAIGHT_LINE")
    acquisition_voucher_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE")
