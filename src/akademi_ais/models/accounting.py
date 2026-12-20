"""Transactional & accounting ORM models (Transactions, TransactionItems, Vouchers, VoucherLines, StockMovements, DepreciationRecords)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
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


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        UniqueConstraint("company_id", "txn_no"),
        CheckConstraint("status IN ('DRAFT','POSTED','REVERSED')", name="valid_txn_status"),
        Index("ix_transactions_period_date", "period_id", "txn_date"),
        Index("ix_transactions_type", "txn_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    period_id: Mapped[int] = mapped_column(ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False)
    txn_no: Mapped[str] = mapped_column(String(32), nullable=False)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    txn_type: Mapped[str] = mapped_column(String(32), nullable=False)
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=True)
    payment_method: Mapped[str | None] = mapped_column(String(24), nullable=True)
    document_ref: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    ref_transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="POSTED")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    items: Mapped[list[TransactionItem]] = relationship("TransactionItem", back_populates="transaction", cascade="all, delete-orphan")


class TransactionItem(Base):
    __tablename__ = "transaction_items"
    __table_args__ = (
        UniqueConstraint("transaction_id", "line_no"),
        CheckConstraint("quantity > 0", name="positive_item_qty"),
        CheckConstraint("unit_price >= 0 AND net_amount >= 0 AND vat_amount >= 0 AND gross_amount >= 0", name="nonneg_item_amounts"),
        Index("ix_txn_items_product", "product_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    transaction_id: Mapped[int] = mapped_column(ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    vat_rate: Mapped[Decimal] = mapped_column(RateType, nullable=False)
    net_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    vat_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    gross_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    ref_item_id: Mapped[int | None] = mapped_column(ForeignKey("transaction_items.id", ondelete="RESTRICT"), nullable=True)

    transaction: Mapped[Transaction] = relationship("Transaction", back_populates="items")


class Voucher(Base):
    __tablename__ = "vouchers"
    __table_args__ = (
        UniqueConstraint("company_id", "voucher_no"),
        CheckConstraint("phase IN ('OPN','REG','ADJ','CLP','CLB')", name="valid_voucher_phase"),
        CheckConstraint("source IN ('USER','SYSTEM')", name="valid_voucher_source"),
        CheckConstraint("calc_stage BETWEEN 0 AND 5", name="valid_calc_stage"),
        CheckConstraint("status IN ('DRAFT','POSTED','INVALID','REVERSED')", name="valid_voucher_status"),
        Index("ix_vouchers_period_date", "period_id", "voucher_date"),
        Index("ix_vouchers_status", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    period_id: Mapped[int] = mapped_column(ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False)
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=True)
    voucher_no: Mapped[str] = mapped_column(String(32), nullable=False)
    voucher_date: Mapped[date] = mapped_column(Date, nullable=False)
    phase: Mapped[str] = mapped_column(String(8), nullable=False)
    voucher_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="USER")
    calc_stage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    document_ref: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="POSTED")
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reversed_voucher_id: Mapped[int | None] = mapped_column(ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    lines: Mapped[list[VoucherLine]] = relationship(
        "VoucherLine",
        back_populates="voucher",
        foreign_keys="VoucherLine.voucher_id",
        cascade="all, delete-orphan",
    )


class VoucherLine(Base):
    __tablename__ = "voucher_lines"
    __table_args__ = (
        UniqueConstraint("voucher_id", "line_no"),
        CheckConstraint("debit >= 0 AND credit >= 0", name="nonneg_dr_cr"),
        CheckConstraint("NOT (debit > 0 AND credit > 0)", name="single_sided_line"),
        CheckConstraint("debit > 0 OR credit > 0", name="nonzero_line"),
        CheckConstraint("quantity IS NULL OR quantity > 0", name="positive_line_qty"),
        CheckConstraint("line_source IN ('MANUAL','COGS','SYSTEM')", name="valid_line_source"),
        Index("ix_vlines_account", "account_id"),
        Index("ix_vlines_customer", "customer_id"),
        Index("ix_vlines_supplier", "supplier_id"),
        Index("ix_vlines_product", "product_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("vouchers.id", ondelete="CASCADE"), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False)
    debit: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=Decimal("0.00"))
    credit: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=Decimal("0.00"))
    customer_id: Mapped[int | None] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=True)
    quantity: Mapped[Decimal | None] = mapped_column(UnitCostType, nullable=True)
    vat_rate: Mapped[Decimal | None] = mapped_column(RateType, nullable=True)
    ref_voucher_id: Mapped[int | None] = mapped_column(ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=True)
    line_source: Mapped[str] = mapped_column(String(16), nullable=False, default="MANUAL")
    description: Mapped[str] = mapped_column(String(300), nullable=False)

    voucher: Mapped[Voucher] = relationship("Voucher", back_populates="lines", foreign_keys=[voucher_id])


class StockMovement(Base):
    __tablename__ = "stock_movements"
    __table_args__ = (
        UniqueConstraint("voucher_line_id"),
        CheckConstraint("kind IN ('PURCHASE','PURCHASE_RETURN','SALE','SALES_RETURN')", name="valid_move_kind"),
        CheckConstraint("qty_in >= 0 AND qty_out >= 0", name="nonneg_move_qty"),
        CheckConstraint("qty_after >= 0", name="nonneg_qty_after"),
        Index("ix_stock_product_date_seq", "product_id", "movement_date", "seq_no"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    period_id: Mapped[int] = mapped_column(ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False)
    voucher_line_id: Mapped[int] = mapped_column(ForeignKey("voucher_lines.id", ondelete="RESTRICT"), nullable=False)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id", ondelete="RESTRICT"), nullable=False)
    ref_voucher_id: Mapped[int | None] = mapped_column(ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=True)
    movement_date: Mapped[date] = mapped_column(Date, nullable=False)
    seq_no: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    prev_qty: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False)
    prev_value: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    prev_avg: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False)
    qty_in: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False, default=Decimal("0"))
    qty_out: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False, default=Decimal("0"))
    unit_cost: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False)
    cogs_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=Decimal("0.00"))
    qty_after: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False)
    value_after: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    avg_after: Mapped[Decimal] = mapped_column(UnitCostType, nullable=False)


class DepreciationRecord(Base):
    __tablename__ = "depreciation_records"
    __table_args__ = (
        UniqueConstraint("fixed_asset_id", "period_id"),
        CheckConstraint("amount >= 0", name="nonneg_depreciation"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fixed_asset_id: Mapped[int] = mapped_column(ForeignKey("fixed_assets.id", ondelete="RESTRICT"), nullable=False)
    period_id: Mapped[int] = mapped_column(ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False)
    voucher_id: Mapped[int] = mapped_column(ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    policy_used: Mapped[str] = mapped_column(String(32), nullable=False, default="VUK_FULL_YEAR")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
