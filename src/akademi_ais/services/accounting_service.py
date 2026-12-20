"""AccountingService — central period computation, stock movement sync, and parameter management."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
import threading
from typing import Any

from sqlalchemy import delete, text
from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, r2, r6
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.domain import DomainConfig, Engine, Result
from akademi_ais.import_export.domain_mapper import AccountingContext, load_accounting_context
from akademi_ais.models import AccountingPeriod, Company, StockMovement
from akademi_ais.services.audit_service import AuditService
from akademi_ais.services.exceptions import AccountingServiceError, ValidationServiceError


@dataclass(slots=True)
class PeriodComputationResult:
    company_id: int
    period_id: int
    company_name: str
    period_code: str
    currency: str
    computed_at: datetime
    context: AccountingContext
    config: DomainConfig
    result: Result


_PERIOD_CACHE_LOCK = threading.Lock()
_PERIOD_CACHE: dict[tuple[Any, ...], PeriodComputationResult] = {}
_PERIOD_CACHE_MAX = 8


def clear_period_computation_cache() -> None:
    """Clear the fingerprint-keyed period computation cache."""
    with _PERIOD_CACHE_LOCK:
        _PERIOD_CACHE.clear()


class AccountingService:
    """Central orchestration service linking SQLite repositories with the pure Domain Engine."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._audit = AuditService(session_factory)

    def _compute_db_fingerprint(self, session: Session, company_id: int, period_id: int) -> tuple[Any, ...]:
        """Fast (<1ms) SQLite state fingerprint so cached period computations never return stale data."""
        bind = session.get_bind()
        db_url = str(getattr(bind, "url", id(bind)))
        dv = session.execute(text("PRAGMA data_version")).scalar()
        v_row = session.execute(
            text(
                "SELECT COUNT(*), COALESCE(MAX(id), 0), "
                "SUM(CASE WHEN status='POSTED' THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN status='REVERSED' THEN 1 ELSE 0 END) "
                "FROM vouchers WHERE company_id=:cid AND period_id=:pid"
            ),
            {"cid": company_id, "pid": period_id},
        ).one()
        vl_row = session.execute(
            text(
                "SELECT COUNT(*), COALESCE(SUM(vl.debit), 0), COALESCE(SUM(vl.credit), 0) "
                "FROM voucher_lines vl JOIN vouchers v ON v.id = vl.voucher_id "
                "WHERE v.company_id=:cid AND v.period_id=:pid"
            ),
            {"cid": company_id, "pid": period_id},
        ).one()
        meta_row = session.execute(
            text(
                "SELECT "
                "(SELECT status || '|' || start_date || '|' || end_date FROM accounting_periods WHERE id=:pid), "
                "(SELECT legal_name || '|' || currency FROM companies WHERE id=:cid), "
                "(SELECT COUNT(*) || '|' || COALESCE(MAX(id),0) FROM period_closings WHERE period_id=:pid), "
                "(SELECT COUNT(*) || '|' || COALESCE(SUM(cost),0) FROM fixed_assets WHERE company_id=:cid), "
                "(SELECT COUNT(*) || '|' || COALESCE(MAX(id),0) FROM accounts WHERE company_id=:cid), "
                "(SELECT COUNT(*) || '|' || COALESCE(MAX(id),0) FROM products WHERE company_id=:cid), "
                "(SELECT GROUP_CONCAT(key || '=' || value, ';') FROM settings WHERE company_id=:cid)"
            ),
            {"cid": company_id, "pid": period_id},
        ).one()
        return (db_url, dv, tuple(v_row), tuple(vl_row), tuple(meta_row))

    def _load_active_closing_register(self, uow: UnitOfWork, period_id: int) -> list[dict[str, str]]:
        closings = uow.period_closings.list_for_period(period_id)
        for cl in closings:
            if cl.status == "ACTIVE" and cl.voucher_register_json:
                try:
                    data = json.loads(cl.voucher_register_json)
                    if isinstance(data, list):
                        return data
                except json.JSONDecodeError:
                    return []
        return []

    def compute_period_in_uow(
        self,
        uow: UnitOfWork,
        company_id: int,
        period_id: int,
        *,
        enforce_entry_order: bool = False,
        sync_stock_movements: bool = False,
    ) -> PeriodComputationResult:
        """Load period data from SQLite and execute the full pure-Python accounting engine."""
        ctx = load_accounting_context(uow.session, company_id=company_id, period_id=period_id)
        register = self._load_active_closing_register(uow, period_id)
        cfg, vouchers, lines = DomainConfig.from_accounting_context(ctx, period_lock_register=register)
        # For newly created companies that do not yet have persisted SYSTEM closing headers,
        # synthesize in-memory open-period simulation headers (S1..S5) so live B1..B4 financial
        # statements and VAT clearing compute with 0.00 TRY balance sheet difference.
        from akademi_ais.domain.closing_engine import STAGE_PHASE, SYSTEM_STAGE
        from akademi_ais.domain.model import Voucher as DomainVoucher

        present_stages = {SYSTEM_STAGE[v.voucher_type] for v in vouchers if v.voucher_type in SYSTEM_STAGE}
        if not present_stages:
            for vtype, stg in sorted(SYSTEM_STAGE.items(), key=lambda x: x[1]):
                vouchers.append(
                    DomainVoucher(
                        voucher_no=f"SIM-{ctx.period.code}-S{stg}",
                        voucher_date=ctx.period.end_date,
                        phase=STAGE_PHASE[stg],
                        voucher_type=vtype,
                        description=f"Open-period simulation stage {stg}",
                        document_ref="SIM",
                    )
                )
        res = Engine(cfg, vouchers, lines, enforce_entry_order=enforce_entry_order).run()

        if sync_stock_movements:
            self._sync_stock_movements_in_uow(uow, company_id, period_id, res)

        return PeriodComputationResult(
            company_id=company_id,
            period_id=period_id,
            company_name=ctx.company.legal_name,
            period_code=ctx.period.code,
            currency=ctx.company.currency,
            computed_at=datetime.now(timezone.utc),
            context=ctx,
            config=cfg,
            result=res,
        )

    def compute_period(
        self,
        company_id: int,
        period_id: int,
        *,
        enforce_entry_order: bool = False,
        sync_stock_movements: bool = False,
    ) -> PeriodComputationResult:
        with UnitOfWork(self._sf) as uow:
            cache_key: tuple[Any, ...] | None = None
            if not sync_stock_movements:
                fp = self._compute_db_fingerprint(uow.session, company_id, period_id)
                cache_key = (company_id, period_id, enforce_entry_order, fp)
                with _PERIOD_CACHE_LOCK:
                    cached = _PERIOD_CACHE.get(cache_key)
                if cached is not None:
                    return cached

            comp = self.compute_period_in_uow(
                uow,
                company_id,
                period_id,
                enforce_entry_order=enforce_entry_order,
                sync_stock_movements=sync_stock_movements,
            )
            if sync_stock_movements:
                self._audit.log_in_uow(
                    uow,
                    company_id=company_id,
                    period_id=period_id,
                    action="SYSTEM_RECOMPUTED",
                    entity_type="AccountingPeriod",
                    entity_id=period_id,
                    actor_ref="system_engine",
                    summary=f"Synchronized {len(comp.result.movements)} stock movements for period {comp.period_code}.",
                )
                uow.commit()
            elif cache_key is not None:
                with _PERIOD_CACHE_LOCK:
                    if len(_PERIOD_CACHE) >= _PERIOD_CACHE_MAX:
                        _PERIOD_CACHE.pop(next(iter(_PERIOD_CACHE)))
                    _PERIOD_CACHE[cache_key] = comp
            return comp

    def _sync_stock_movements_in_uow(
        self,
        uow: UnitOfWork,
        company_id: int,
        period_id: int,
        res: Result,
    ) -> None:
        """Persist derived Moving Weighted Average stock movements atomically for the period."""
        uow.session.execute(delete(StockMovement).where(StockMovement.period_id == period_id))
        uow.session.flush()

        vouchers = {v.voucher_no: v for v in uow.vouchers.list_by_period(period_id)}
        products = {p.code: p.id for p in uow.products.list_all(company_id=company_id)}

        line_lookup: dict[tuple[str, int], int] = {}
        for vno, v in vouchers.items():
            for ln in v.lines:
                line_lookup[(vno, ln.line_no)] = ln.id

        for seq, m in enumerate(res.movements, start=1):
            vline_id = line_lookup.get((m.voucher_no, m.line_no))
            prod_id = products.get(m.product)
            if vline_id is None or prod_id is None:
                continue
            ref_vid = vouchers[m.ref_voucher_no].id if (m.ref_voucher_no and m.ref_voucher_no in vouchers) else None
            uow.stock_movements.add(
                StockMovement(
                    company_id=company_id,
                    period_id=period_id,
                    voucher_line_id=vline_id,
                    product_id=prod_id,
                    ref_voucher_id=ref_vid,
                    movement_date=m.date,
                    seq_no=seq,
                    kind=m.kind,
                    prev_qty=r6(m.prev_qty),
                    prev_value=r2(m.prev_value),
                    prev_avg=r6(m.prev_avg),
                    qty_in=r6(m.qty_in),
                    qty_out=r6(m.qty_out),
                    unit_cost=r6(m.unit_cost),
                    cogs_amount=r2(m.cogs),
                    qty_after=r6(m.qty_after),
                    value_after=r2(m.value_after),
                    avg_after=r6(m.avg_after),
                )
            )
        uow.session.flush()

    def update_parameter(
        self,
        company_id: int,
        key: str,
        value: str,
        *,
        value_type: str = "str",
        actor_ref: str = "local_user",
    ) -> None:
        """Update a company setting with full audit logging."""
        with UnitOfWork(self._sf) as uow:
            existing = uow.settings.get_by_key(company_id, key)
            old_val = existing.value if existing is not None else None
            uow.settings.upsert(company_id, key, value, value_type)
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                action="PARAM_CHANGED",
                entity_type="Setting",
                entity_id=key,
                actor_ref=actor_ref,
                summary=f"Changed parameter '{key}' from '{old_val}' to '{value}'.",
                changes={"old": old_val, "new": value, "value_type": value_type},
            )
            uow.commit()

    def create_period(
        self,
        company_id: int,
        code: str,
        fiscal_year: int,
        start_date: date,
        end_date: date,
    ) -> int:
        if start_date >= end_date:
            raise ValidationServiceError("Accounting period start_date must be earlier than end_date.", error_code="E07")
        with UnitOfWork(self._sf) as uow:
            if uow.periods.has_overlapping_period(company_id, start_date, end_date):
                raise ValidationServiceError(
                    f"Period '{code}' ({start_date}..{end_date}) overlaps an existing period.",
                    error_code="E07",
                )
            p = uow.periods.add(
                AccountingPeriod(
                    company_id=company_id,
                    code=code,
                    fiscal_year=fiscal_year,
                    start_date=start_date,
                    end_date=end_date,
                    status="OPEN",
                )
            )
            self._audit.log_in_uow(
                uow,
                company_id=company_id,
                period_id=p.id,
                action="PERIOD_CREATED",
                entity_type="AccountingPeriod",
                entity_id=p.id,
                summary=f"Created accounting period '{code}' ({start_date} to {end_date}).",
            )
            uow.commit()
            return p.id
