"""Unit of Work pattern providing atomic multi-repository transactions."""
from __future__ import annotations

from types import TracebackType

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.repositories import (
    AccountRepository,
    AccountingPeriodRepository,
    AuditLogRepository,
    CompanyRepository,
    CustomerRepository,
    DepreciationRecordRepository,
    FixedAssetRepository,
    PeriodClosingRepository,
    ProductCategoryRepository,
    ProductRepository,
    SettingRepository,
    StockMovementRepository,
    SupplierRepository,
    TransactionItemRepository,
    TransactionRepository,
    VATRateRepository,
    ValidationResultRepository,
    VoucherLineRepository,
    VoucherRepository,
)


class UnitOfWork:
    """Explicit transaction boundary over all 19 repositories.

    Usage:
        with UnitOfWork(session_factory) as uow:
            uow.companies.add(...)
            uow.commit()
    If an exception escapes or commit() is not called, changes are rolled back.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Session | None = None
        self._committed = False

    @property
    def session(self) -> Session:
        if self._session is None:
            raise RuntimeError("UnitOfWork must be entered via 'with UnitOfWork(...) as uow:'")
        return self._session

    def __enter__(self) -> UnitOfWork:
        self._session = self._session_factory()
        self._committed = False
        self.companies = CompanyRepository(self._session)
        self.periods = AccountingPeriodRepository(self._session)
        self.vat_rates = VATRateRepository(self._session)
        self.accounts = AccountRepository(self._session)
        self.customers = CustomerRepository(self._session)
        self.suppliers = SupplierRepository(self._session)
        self.product_categories = ProductCategoryRepository(self._session)
        self.products = ProductRepository(self._session)
        self.fixed_assets = FixedAssetRepository(self._session)
        self.transactions = TransactionRepository(self._session)
        self.transaction_items = TransactionItemRepository(self._session)
        self.vouchers = VoucherRepository(self._session)
        self.voucher_lines = VoucherLineRepository(self._session)
        self.stock_movements = StockMovementRepository(self._session)
        self.depreciation_records = DepreciationRecordRepository(self._session)
        self.period_closings = PeriodClosingRepository(self._session)
        self.validation_results = ValidationResultRepository(self._session)
        self.audit_logs = AuditLogRepository(self._session)
        self.settings = SettingRepository(self._session)
        return self

    def commit(self) -> None:
        self.session.commit()
        self._committed = True

    def rollback(self) -> None:
        if self._session is not None:
            self._session.rollback()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        try:
            if exc_type is not None or not self._committed:
                self.rollback()
        finally:
            if self._session is not None:
                self._session.close()
                self._session = None
