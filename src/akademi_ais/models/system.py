"""System & control ORM models (PeriodClosings, ValidationResults, AuditLogs, Settings)."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from akademi_ais.database.base import Base
from akademi_ais.database.types import MoneyType


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PeriodClosing(Base):
    __tablename__ = "period_closings"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','SUPERSEDED')", name="valid_closing_status"),
        CheckConstraint("closing_stage BETWEEN 1 AND 5", name="valid_closing_stage"),
        Index("ix_period_closings_period", "period_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False)
    closing_stage: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE")
    voucher_id: Mapped[int | None] = mapped_column(ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=True)
    voucher_register_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    net_profit: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=Decimal("0.00"))
    total_assets: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=Decimal("0.00"))
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    notes: Mapped[str] = mapped_column(String(300), nullable=False, default="")


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (
        CheckConstraint("severity IN ('ERROR','WARNING','PASS','FAIL')", name="valid_val_severity"),
        Index("ix_val_results_period", "period_id"),
        Index("ix_val_results_voucher", "voucher_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    period_id: Mapped[int] = mapped_column(ForeignKey("accounting_periods.id", ondelete="RESTRICT"), nullable=False)
    voucher_id: Mapped[int | None] = mapped_column(ForeignKey("vouchers.id", ondelete="CASCADE"), nullable=True)
    error_code: Mapped[str] = mapped_column(String(16), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(String(400), nullable=False)
    resolved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class AuditLog(Base):
    """Application-level audit log (single-user local app; not a tamper-proof legal audit trail)."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_ts", "timestamp"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_ref: Mapped[str] = mapped_column(String(64), nullable=False, default="local_user")
    summary: Mapped[str] = mapped_column(String(400), nullable=False)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class Setting(Base):
    __tablename__ = "settings"
    __table_args__ = (UniqueConstraint("company_id", "key"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="RESTRICT"), nullable=False)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[str] = mapped_column(String(400), nullable=False)
    value_type: Mapped[str] = mapped_column(String(24), nullable=False, default="str")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)
