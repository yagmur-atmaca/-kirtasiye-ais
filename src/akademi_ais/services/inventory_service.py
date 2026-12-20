"""InventoryService — per-product MWA cost cards, stock movements, and 153/621 reconciliation."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, r2, r6
from akademi_ais.domain.inventory_engine import Movement
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.journal_service import ReportMetadata


@dataclass(frozen=True, slots=True)
class ProductCostSummary:
    product_code: str
    name_en: str
    name_tr: str
    opening_qty: Decimal
    purchased_qty: Decimal
    purchase_return_qty: Decimal
    sold_qty: Decimal
    sales_return_qty: Decimal
    on_hand_qty: Decimal
    moving_avg_cost: Decimal
    total_value: Decimal
    net_cogs: Decimal


@dataclass(frozen=True, slots=True)
class InventoryReport:
    meta: ReportMetadata
    products: list[ProductCostSummary]
    movements: list[Movement]
    total_inventory_value: Decimal
    gl_153_balance: Decimal
    total_cogs: Decimal
    gl_621_balance: Decimal

    @property
    def is_reconciled(self) -> bool:
        return self.total_inventory_value == self.gl_153_balance and self.total_cogs == self.gl_621_balance


class InventoryService:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._accounting = AccountingService(session_factory)

    def get_inventory_report(
        self,
        company_id: int,
        period_id: int,
        *,
        product_code: str | None = None,
    ) -> InventoryReport:
        comp = self._accounting.compute_period(company_id, period_id)
        res = comp.result
        moves = [m for m in res.movements if product_code is None or m.product == product_code]

        summaries: list[ProductCostSummary] = []
        for code in sorted(res.inventory):
            if product_code is not None and code != product_code:
                continue
            info = res.inventory[code]
            pmoves = [m for m in res.movements if m.product == code]
            pur_q = sum((m.qty_in for m in pmoves if m.kind == "PURCHASE"), ZERO)
            pret_q = sum((m.qty_out for m in pmoves if m.kind == "PURCHASE_RETURN"), ZERO)
            sale_q = sum((m.qty_out for m in pmoves if m.kind == "SALE"), ZERO)
            sret_q = sum((m.qty_in for m in pmoves if m.kind == "SALES_RETURN"), ZERO)
            net_cogs = sum((m.cogs for m in pmoves), ZERO)
            summaries.append(
                ProductCostSummary(
                    product_code=code,
                    name_en=info["name_en"],
                    name_tr=info["name_tr"],
                    opening_qty=ZERO,
                    purchased_qty=r6(pur_q),
                    purchase_return_qty=r6(pret_q),
                    sold_qty=r6(sale_q),
                    sales_return_qty=r6(sret_q),
                    on_hand_qty=r6(info["qty"]),
                    moving_avg_cost=r6(info["avg_cost"]),
                    total_value=r2(info["value"]),
                    net_cogs=r2(net_cogs),
                )
            )

        total_val = sum((v["value"] for v in res.inventory.values()), ZERO)
        total_cogs = sum((m.cogs for m in res.movements), ZERO)
        return InventoryReport(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B4",
                currency=comp.currency,
                filters={"product_code": product_code},
            ),
            products=summaries,
            movements=moves,
            total_inventory_value=r2(total_val),
            gl_153_balance=r2(res.stages["B4"].get("153", ZERO)),
            total_cogs=r2(total_cogs),
            gl_621_balance=r2(res.stages["B0"].get("621", ZERO)),
        )
