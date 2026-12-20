"""Concrete SQLAlchemy 2.0 repositories for all 19 business tables."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from akademi_ais.models import (
    Account,
    AccountingPeriod,
    AuditLog,
    Company,
    Customer,
    DepreciationRecord,
    FixedAsset,
    PeriodClosing,
    Product,
    ProductCategory,
    Setting,
    StockMovement,
    Supplier,
    Transaction,
    TransactionItem,
    VATRate,
    ValidationResult,
    Voucher,
    VoucherLine,
)
from akademi_ais.repositories.base import BaseRepository


class CompanyRepository(BaseRepository[Company]):
    model = Company

    def get_by_legal_name(self, legal_name: str) -> Company | None:
        return self.session.scalar(select(Company).where(Company.legal_name == legal_name))

    def get_default(self) -> Company | None:
        return self.session.scalar(select(Company).order_by(Company.id).limit(1))


class AccountingPeriodRepository(BaseRepository[AccountingPeriod]):
    model = AccountingPeriod

    def get_by_code(self, company_id: int, code: str) -> AccountingPeriod | None:
        return self.session.scalar(
            select(AccountingPeriod).where(
                AccountingPeriod.company_id == company_id,
                AccountingPeriod.code == code,
            )
        )

    def has_overlapping_period(
        self,
        company_id: int,
        start_date: date,
        end_date: date,
        *,
        exclude_id: int | None = None,
    ) -> bool:
        stmt = select(func.count()).select_from(AccountingPeriod).where(
            AccountingPeriod.company_id == company_id,
            AccountingPeriod.start_date <= end_date,
            AccountingPeriod.end_date >= start_date,
        )
        if exclude_id is not None:
            stmt = stmt.where(AccountingPeriod.id != exclude_id)
        return int(self.session.scalar(stmt) or 0) > 0

    def get_active_period(self, company_id: int) -> AccountingPeriod | None:
        stmt = (
            select(AccountingPeriod)
            .where(AccountingPeriod.company_id == company_id)
            .order_by(AccountingPeriod.start_date.desc())
            .limit(1)
        )
        return self.session.scalar(stmt)


class VATRateRepository(BaseRepository[VATRate]):
    model = VATRate

    def get_by_code(self, company_id: int, code: str) -> VATRate | None:
        return self.session.scalar(
            select(VATRate).where(VATRate.company_id == company_id, VATRate.code == code)
        )

    def get_by_rate(self, company_id: int, rate: Decimal) -> VATRate | None:
        return self.session.scalar(
            select(VATRate).where(VATRate.company_id == company_id, VATRate.rate == rate)
        )


class AccountRepository(BaseRepository[Account]):
    model = Account

    def get_by_code(self, company_id: int, code: str) -> Account | None:
        return self.session.scalar(
            select(Account).where(Account.company_id == company_id, Account.code == code)
        )

    def list_postable(self, company_id: int, *, include_system: bool = False) -> list[Account]:
        stmt = select(Account).where(
            Account.company_id == company_id,
            Account.is_active.is_(True),
            Account.postable.is_(True),
        )
        if not include_system:
            stmt = stmt.where(Account.system_only.is_(False))
        return list(self.session.scalars(stmt.order_by(Account.code)).all())


class CustomerRepository(BaseRepository[Customer]):
    model = Customer

    def get_by_code(self, company_id: int, code: str) -> Customer | None:
        return self.session.scalar(
            select(Customer).where(Customer.company_id == company_id, Customer.code == code)
        )


class SupplierRepository(BaseRepository[Supplier]):
    model = Supplier

    def get_by_code(self, company_id: int, code: str) -> Supplier | None:
        return self.session.scalar(
            select(Supplier).where(Supplier.company_id == company_id, Supplier.code == code)
        )


class ProductCategoryRepository(BaseRepository[ProductCategory]):
    model = ProductCategory

    def get_by_code(self, company_id: int, code: str) -> ProductCategory | None:
        return self.session.scalar(
            select(ProductCategory).where(
                ProductCategory.company_id == company_id,
                ProductCategory.code == code,
            )
        )


class ProductRepository(BaseRepository[Product]):
    model = Product

    def get_by_code(self, company_id: int, code: str) -> Product | None:
        return self.session.scalar(
            select(Product).where(Product.company_id == company_id, Product.code == code)
        )


class FixedAssetRepository(BaseRepository[FixedAsset]):
    model = FixedAsset

    def get_by_code(self, company_id: int, code: str) -> FixedAsset | None:
        return self.session.scalar(
            select(FixedAsset).where(FixedAsset.company_id == company_id, FixedAsset.code == code)
        )


class TransactionRepository(BaseRepository[Transaction]):
    model = Transaction

    def get_by_txn_no(self, company_id: int, txn_no: str) -> Transaction | None:
        stmt = (
            select(Transaction)
            .options(selectinload(Transaction.items))
            .where(Transaction.company_id == company_id, Transaction.txn_no == txn_no)
        )
        return self.session.scalar(stmt)

    def list_by_period(self, period_id: int) -> list[Transaction]:
        stmt = (
            select(Transaction)
            .options(selectinload(Transaction.items))
            .where(Transaction.period_id == period_id)
            .order_by(Transaction.txn_date, Transaction.id)
        )
        return list(self.session.scalars(stmt).all())


class TransactionItemRepository(BaseRepository[TransactionItem]):
    model = TransactionItem


class VoucherRepository(BaseRepository[Voucher]):
    model = Voucher

    def get_by_voucher_no(self, company_id: int, voucher_no: str) -> Voucher | None:
        stmt = (
            select(Voucher)
            .options(selectinload(Voucher.lines))
            .where(Voucher.company_id == company_id, Voucher.voucher_no == voucher_no)
        )
        return self.session.scalar(stmt)

    def list_by_period(self, period_id: int, *, source: str | None = None) -> list[Voucher]:
        stmt = (
            select(Voucher)
            .options(selectinload(Voucher.lines))
            .where(Voucher.period_id == period_id)
            .order_by(Voucher.voucher_date, Voucher.id)
        )
        if source is not None:
            stmt = stmt.where(Voucher.source == source)
        return list(self.session.scalars(stmt).all())

    def get_voucher_totals(self, voucher_id: int) -> tuple[Decimal, Decimal]:
        """Exact 64-bit integer SQL SUM converted back to 2-decimal Money Decimal."""
        row = self.session.execute(
            select(
                func.coalesce(func.sum(VoucherLine.debit), 0),
                func.coalesce(func.sum(VoucherLine.credit), 0),
            ).where(VoucherLine.voucher_id == voucher_id)
        ).one()
        # SQLAlchemy returns raw scaled ints for func.sum on TypeDecorator unless cast;
        # normalize safely whether int or Decimal.
        def _to_money(val: int | Decimal) -> Decimal:
            if isinstance(val, Decimal):
                return val.quantize(Decimal("0.01"))
            return (Decimal(int(val)) / Decimal(100)).quantize(Decimal("0.01"))

        return _to_money(row[0]), _to_money(row[1])


class VoucherLineRepository(BaseRepository[VoucherLine]):
    model = VoucherLine


class StockMovementRepository(BaseRepository[StockMovement]):
    model = StockMovement

    def list_for_product(self, product_id: int) -> list[StockMovement]:
        stmt = (
            select(StockMovement)
            .where(StockMovement.product_id == product_id)
            .order_by(StockMovement.movement_date, StockMovement.seq_no, StockMovement.id)
        )
        return list(self.session.scalars(stmt).all())

    def get_latest_for_product(self, product_id: int) -> StockMovement | None:
        stmt = (
            select(StockMovement)
            .where(StockMovement.product_id == product_id)
            .order_by(StockMovement.movement_date.desc(), StockMovement.seq_no.desc(), StockMovement.id.desc())
            .limit(1)
        )
        return self.session.scalar(stmt)


class DepreciationRecordRepository(BaseRepository[DepreciationRecord]):
    model = DepreciationRecord

    def get_for_asset_period(self, fixed_asset_id: int, period_id: int) -> DepreciationRecord | None:
        return self.session.scalar(
            select(DepreciationRecord).where(
                DepreciationRecord.fixed_asset_id == fixed_asset_id,
                DepreciationRecord.period_id == period_id,
            )
        )


class PeriodClosingRepository(BaseRepository[PeriodClosing]):
    model = PeriodClosing

    def list_for_period(self, period_id: int) -> list[PeriodClosing]:
        stmt = (
            select(PeriodClosing)
            .where(PeriodClosing.period_id == period_id)
            .order_by(PeriodClosing.executed_at.desc(), PeriodClosing.id.desc())
        )
        return list(self.session.scalars(stmt).all())


class ValidationResultRepository(BaseRepository[ValidationResult]):
    model = ValidationResult

    def list_unresolved(self, period_id: int) -> list[ValidationResult]:
        stmt = (
            select(ValidationResult)
            .where(ValidationResult.period_id == period_id, ValidationResult.resolved.is_(False))
            .order_by(ValidationResult.checked_at.desc(), ValidationResult.id.desc())
        )
        return list(self.session.scalars(stmt).all())


class AuditLogRepository(BaseRepository[AuditLog]):
    model = AuditLog

    def record(
        self,
        *,
        company_id: int,
        action: str,
        entity_type: str,
        entity_id: str,
        summary: str,
        payload_json: str | None = None,
        actor_ref: str = "local_user",
    ) -> AuditLog:
        entry = AuditLog(
            company_id=company_id,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            actor_ref=actor_ref,
            summary=summary,
            payload_json=payload_json,
        )
        return self.add(entry)


class SettingRepository(BaseRepository[Setting]):
    model = Setting

    def get_by_key(self, company_id: int, key: str) -> Setting | None:
        return self.session.scalar(
            select(Setting).where(Setting.company_id == company_id, Setting.key == key)
        )

    def upsert(self, company_id: int, key: str, value: str, value_type: str = "str") -> Setting:
        existing = self.get_by_key(company_id, key)
        if existing is not None:
            existing.value = value
            existing.value_type = value_type
            self.session.flush()
            return existing
        return self.add(Setting(company_id=company_id, key=key, value=value, value_type=value_type))
