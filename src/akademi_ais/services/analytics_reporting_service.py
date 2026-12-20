"""Phase D7 AnalyticsReportingService — Sales/Purchase Analytics, Voucher Drill-Down, and D8 Export Data Contracts.

Strictly Application Layer:
- Zero UI dependencies, zero float math, 100% derived from live SQLite & pure-Python D3 engine.
- Export Data Contracts (`ReportExportPayload`) define the exact schema Phase D8 PDF (ReportLab)
  and Excel (OpenPyXL) exporters will consume without coupling UI widgets to file generators.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy.orm import Session, sessionmaker

from akademi_ais.core.money import ZERO, r2, safe_div
from akademi_ais.services.accounting_service import AccountingService
from akademi_ais.services.exceptions import ValidationServiceError
from akademi_ais.services.fixed_asset_service import FixedAssetService
from akademi_ais.services.inventory_service import InventoryService
from akademi_ais.services.journal_service import JournalService, ReportMetadata
from akademi_ais.services.ledger_service import LedgerService
from akademi_ais.services.reconciliation_service import ReconciliationService
from akademi_ais.services.reporting_service import FinancialReportingService
from akademi_ais.services.vat_service import VATService


# =====================================================================
# 1. Phase D8 Export Data Contracts (PDF & Excel Ready)
# =====================================================================
@dataclass(frozen=True, slots=True)
class ExportColumnSpec:
    key: str
    title_tr: str
    title_en: str
    kind: Literal["text", "currency", "quantity", "percent", "date", "int"] = "text"
    align: Literal["left", "right", "center"] = "left"


@dataclass(frozen=True, slots=True)
class ExportKPISpec:
    key: str
    label_tr: str
    label_en: str
    value: Decimal | int | str
    kind: Literal["currency", "percent", "int", "text"] = "currency"


@dataclass(frozen=True, slots=True)
class ExportTableSpec:
    table_id: str
    title_tr: str
    title_en: str
    columns: tuple[ExportColumnSpec, ...]
    rows: tuple[dict[str, Any], ...]
    totals: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ReportExportPayload:
    """Canonical D7->D8 data contract consumed by PDF (ReportLab) and Excel (OpenPyXL) generators."""
    contract_version: str
    report_key: str
    title_tr: str
    title_en: str
    company_id: int
    company_name: str
    period_id: int
    period_code: str
    balance_stage: str
    currency: str
    generated_at: datetime
    student_author: str
    kpis: tuple[ExportKPISpec, ...]
    tables: tuple[ExportTableSpec, ...]
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe dictionary representation for D8 exporters and audit snapshots."""
        def _conv(v: Any) -> Any:
            if isinstance(v, Decimal):
                return str(v)
            if isinstance(v, (date, datetime)):
                return v.isoformat()
            return v

        return {
            "contract_version": self.contract_version,
            "report_key": self.report_key,
            "title_tr": self.title_tr,
            "title_en": self.title_en,
            "company_id": self.company_id,
            "company_name": self.company_name,
            "period_id": self.period_id,
            "period_code": self.period_code,
            "balance_stage": self.balance_stage,
            "currency": self.currency,
            "generated_at": self.generated_at.isoformat(),
            "student_author": self.student_author,
            "kpis": [
                {"key": k.key, "label_tr": k.label_tr, "label_en": k.label_en, "value": _conv(k.value), "kind": k.kind}
                for k in self.kpis
            ],
            "tables": [
                {
                    "table_id": t.table_id,
                    "title_tr": t.title_tr,
                    "title_en": t.title_en,
                    "columns": [
                        {"key": c.key, "title_tr": c.title_tr, "title_en": c.title_en, "kind": c.kind, "align": c.align}
                        for c in t.columns
                    ],
                    "rows": [{rk: _conv(rv) for rk, rv in r.items()} for r in t.rows],
                    "totals": {tk: _conv(tv) for tk, tv in t.totals.items()},
                }
                for t in self.tables
            ],
            "notes": list(self.notes),
        }


# =====================================================================
# 2. Analytical DTOs & Voucher Drill-Down DTO
# =====================================================================
@dataclass(frozen=True, slots=True)
class VoucherDrillDownLineDTO:
    line_ref: str
    account_code: str
    account_name_tr: str
    account_name_en: str
    debit: Decimal
    credit: Decimal
    party_code: str | None
    entry_source: str
    description: str


@dataclass(frozen=True, slots=True)
class VoucherDrillDownDTO:
    voucher_no: str
    voucher_date: date | None
    phase: str
    document_number: str
    stage: int
    lines: list[VoucherDrillDownLineDTO]
    total_debit: Decimal
    total_credit: Decimal

    @property
    def is_balanced(self) -> bool:
        return self.total_debit == self.total_credit


@dataclass(frozen=True, slots=True)
class SalesPurchaseAnalyticsDTO:
    meta: ReportMetadata
    gross_sales: Decimal
    sales_returns: Decimal
    net_sales: Decimal
    total_purchases: Decimal
    purchase_returns: Decimal
    net_purchases: Decimal
    cogs: Decimal
    gross_profit: Decimal
    gross_margin_pct: Decimal
    top_products: list[dict[str, Any]]
    top_customers: list[dict[str, Any]]
    top_suppliers: list[dict[str, Any]]
    daily_trend: list[dict[str, Any]]
    payment_breakdown: list[dict[str, Any]]


class AnalyticsReportingService:
    """Provides analytical summaries, voucher drill-downs, and D8 export data contracts."""

    CONTRACT_VERSION = "1.0"
    AUTHOR_TAG = "Muhammed Burhan Kaplan (22080264) — ISL3027 WP1"

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory
        self._acc = AccountingService(session_factory)
        self._journal = JournalService(session_factory)
        self._ledger = LedgerService(session_factory)
        self._fin = FinancialReportingService(session_factory)
        self._inv = InventoryService(session_factory)
        self._vat = VATService(session_factory)
        self._fa = FixedAssetService(session_factory)
        self._recon = ReconciliationService(session_factory)

    # ------------------------------------------------------------------
    # Voucher Drill-Down (works for USER, SYSTEM_COGS, and SYSTEM_PERIOD_END)
    # ------------------------------------------------------------------
    def get_voucher_drilldown(self, company_id: int, period_id: int, voucher_no: str) -> VoucherDrillDownDTO:
        comp = self._acc.compute_period(company_id, period_id)
        rows = [r for r in comp.result.journal if r["voucher_id"] == voucher_no]
        if not rows:
            raise ValidationServiceError(f"Voucher '{voucher_no}' not found in posted journal for period {comp.period_code}.", error_code="E10")
        lines = [
            VoucherDrillDownLineDTO(
                line_ref=str(r["line_id"]),
                account_code=r["account_code"],
                account_name_tr=r["account_name_tr"],
                account_name_en=r["account_name_en"],
                debit=r["debit"],
                credit=r["credit"],
                party_code=r.get("customer_id") or r.get("supplier_id"),
                entry_source=r["entry_source"],
                description=r["description"],
            )
            for r in rows
        ]
        tdr = sum((l.debit for l in lines), ZERO)
        tcr = sum((l.credit for l in lines), ZERO)
        first = rows[0]
        return VoucherDrillDownDTO(
            voucher_no=voucher_no,
            voucher_date=first.get("voucher_date"),
            phase=str(first.get("phase", "")),
            document_number=str(first.get("document_number") or ""),
            stage=int(first.get("stage", 0)),
            lines=lines,
            total_debit=r2(tdr),
            total_credit=r2(tcr),
        )

    # ------------------------------------------------------------------
    # Sales & Purchase Analytics (Derived strictly from Engine Postings & Movements)
    # ------------------------------------------------------------------
    def get_sales_purchase_analytics(self, company_id: int, period_id: int) -> SalesPurchaseAnalyticsDTO:
        comp = self._acc.compute_period(company_id, period_id)
        res = comp.result
        cfg = comp.config
        figs = res.figures

        gross_sales = r2(figs.get("gross_sales", ZERO))
        sales_returns = r2(abs(figs.get("sales_deductions", ZERO)))
        net_sales = r2(figs.get("net_sales", ZERO))
        cogs = r2(abs(figs.get("cost_of_sales", ZERO)))
        gross_profit = r2(figs.get("gross_profit", ZERO))
        gross_margin = r2(safe_div(gross_profit, net_sales) * Decimal("100")) if net_sales > 0 else ZERO

        tot_purch = ZERO
        purch_ret = ZERO
        prod_stats: dict[str, dict[str, Any]] = {}
        daily_map: dict[date, dict[str, Decimal]] = defaultdict(lambda: {"sales": ZERO, "purchases": ZERO})

        for m in res.movements:
            p = cfg.products.get(m.product)
            st = prod_stats.setdefault(
                m.product,
                {
                    "product_code": m.product,
                    "name_tr": p.name_tr if p else m.product,
                    "name_en": p.name_en if p else m.product,
                    "sold_qty": ZERO,
                    "sales_revenue": ZERO,
                    "purchased_qty": ZERO,
                    "purchase_value": ZERO,
                    "net_cogs": ZERO,
                },
            )
            if m.kind == "PURCHASE":
                tot_purch += m.in_value
                st["purchased_qty"] += m.qty_in
                st["purchase_value"] += m.in_value
                daily_map[m.date]["purchases"] += m.in_value
            elif m.kind == "PURCHASE_RETURN":
                purch_ret += m.out_cost
                st["purchased_qty"] -= m.qty_out
                st["purchase_value"] -= m.out_cost
                daily_map[m.date]["purchases"] -= m.out_cost
            elif m.kind == "SALE":
                rev = r2((m.sales_unit_price or ZERO) * m.qty_out)
                st["sold_qty"] += m.qty_out
                st["sales_revenue"] += rev
                st["net_cogs"] += m.cogs
                daily_map[m.date]["sales"] += rev
            elif m.kind == "SALES_RETURN":
                rev = r2((m.sales_unit_price or ZERO) * m.qty_in)
                st["sold_qty"] -= m.qty_in
                st["sales_revenue"] -= rev
                st["net_cogs"] += m.cogs
                daily_map[m.date]["sales"] -= rev

        top_products = sorted(
            [
                {
                    **v,
                    "gross_profit": r2(v["sales_revenue"] - v["net_cogs"]),
                }
                for v in prod_stats.values()
            ],
            key=lambda x: x["sales_revenue"],
            reverse=True,
        )

        # Party totals from party_ledgers (120 AR debit = credit sales; 320 AP credit = credit purchases)
        top_customers = sorted(
            [
                {
                    "code": code,
                    "name": info["name"],
                    "total_debit": r2(info["debit"]),
                    "total_credit": r2(info["credit"]),
                    "balance": r2(info["balance"]),
                }
                for code, info in res.party_ledgers.items()
                if info["type"] == "CUSTOMER"
            ],
            key=lambda x: x["total_debit"],
            reverse=True,
        )
        top_suppliers = sorted(
            [
                {
                    "code": code,
                    "name": info["name"],
                    "total_debit": r2(info["debit"]),
                    "total_credit": r2(info["credit"]),
                    "balance": r2(info["balance"]),
                }
                for code, info in res.party_ledgers.items()
                if info["type"] == "SUPPLIER"
            ],
            key=lambda x: x["total_credit"],
            reverse=True,
        )

        # Payment method breakdown for SALE vouchers (based on 100/102/120 debit lines on SALE vouchers)
        pm_totals = {"CASH": ZERO, "BANK": ZERO, "CREDIT": ZERO}
        v_types = {v.voucher_no: v.voucher_type for v in comp.context.vouchers}
        for r in res.journal:
            if r["entry_source"] != "USER":
                continue
            if v_types.get(r["voucher_id"]) == "SALE" and r["debit"] > 0:
                if r["account_code"] == "100":
                    pm_totals["CASH"] += r["debit"]
                elif r["account_code"] == "102":
                    pm_totals["BANK"] += r["debit"]
                elif r["account_code"] == "120":
                    pm_totals["CREDIT"] += r["debit"]

        pm_sum = sum(pm_totals.values(), ZERO)
        payment_breakdown = [
            {
                "method": k,
                "gross_amount": r2(v),
                "share_pct": r2(safe_div(v, pm_sum) * Decimal("100")) if pm_sum > 0 else ZERO,
            }
            for k, v in pm_totals.items()
        ]
        daily_trend = [
            {"date": d, "sales": r2(vals["sales"]), "purchases": r2(vals["purchases"])}
            for d, vals in sorted(daily_map.items())
        ]

        return SalesPurchaseAnalyticsDTO(
            meta=ReportMetadata(
                company_id=company_id,
                company_name=comp.company_name,
                period_id=period_id,
                period_code=comp.period_code,
                computed_at=comp.computed_at,
                balance_stage="B3",
                currency=comp.currency,
            ),
            gross_sales=gross_sales,
            sales_returns=sales_returns,
            net_sales=net_sales,
            total_purchases=r2(tot_purch),
            purchase_returns=r2(purch_ret),
            net_purchases=r2(tot_purch - purch_ret),
            cogs=cogs,
            gross_profit=gross_profit,
            gross_margin_pct=gross_margin,
            top_products=top_products,
            top_customers=top_customers,
            top_suppliers=top_suppliers,
            daily_trend=daily_trend,
            payment_breakdown=payment_breakdown,
        )

    # ------------------------------------------------------------------
    # Standardized Phase D8 Export Data Contract Builder
    # ------------------------------------------------------------------
    def build_export_payload(
        self,
        company_id: int,
        period_id: int,
        report_key: Literal[
            "general_journal",
            "trial_balance",
            "balance_sheet",
            "income_statement",
            "equity_changes",
            "inventory_valuation",
            "party_statements",
            "vat_report",
            "fixed_assets",
            "sales_purchase_analytics",
            "reconciliations",
        ],
    ) -> ReportExportPayload:
        supported = {
            "general_journal",
            "trial_balance",
            "balance_sheet",
            "income_statement",
            "equity_changes",
            "inventory_valuation",
            "party_statements",
            "vat_report",
            "fixed_assets",
            "sales_purchase_analytics",
            "reconciliations",
        }
        if report_key not in supported:
            raise ValidationServiceError(f"Unsupported export report key: '{report_key}'.", error_code="E03")
        if report_key == "balance_sheet":
            bs = self._fin.get_balance_sheet(company_id, period_id)
            rows = tuple(
                {"code": k, "side": v["side"], "name_tr": v["name_tr"], "name_en": v["name_en"], "amount": v["amount"]}
                for k, v in bs.lines.items()
            )
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Bilanço (MSUGT)", "Balance Sheet (MSUGT)",
                company_id, bs.meta.company_name, period_id, bs.meta.period_code, bs.meta.balance_stage, bs.meta.currency,
                bs.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("total_assets", "Toplam Varlıklar", "Total Assets", bs.total_assets),
                    ExportKPISpec("total_liabilities", "Toplam Borçlar", "Total Liabilities", bs.total_liabilities),
                    ExportKPISpec("total_equity", "Toplam Özkaynaklar", "Total Equity", bs.total_equity),
                    ExportKPISpec("difference", "Bilanço Farkı", "Difference", bs.difference),
                ),
                tables=(
                    ExportTableSpec(
                        "balance_sheet_lines", "Bilanço Kalemleri", "Balance Sheet Lines",
                        (
                            ExportColumnSpec("code", "Kalem Kodu", "Line Code"),
                            ExportColumnSpec("side", "Taraf", "Side"),
                            ExportColumnSpec("name_tr", "Kalem (TR)", "Line (TR)"),
                            ExportColumnSpec("name_en", "Kalem (EN)", "Line (EN)"),
                            ExportColumnSpec("amount", "Tutar", "Amount", "currency", "right"),
                        ),
                        rows,
                        {"total_assets": bs.total_assets, "total_liabilities_equity": bs.total_liabilities_equity},
                    ),
                ),
                notes=("D8 PDF/Excel export contract — derived live from Stage B4.",),
            )

        if report_key == "income_statement":
            inc = self._fin.get_income_statement(company_id, period_id)
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Gelir Tablosu (MSUGT)", "Income Statement (MSUGT)",
                company_id, inc.meta.company_name, period_id, inc.meta.period_code, inc.meta.balance_stage, inc.meta.currency,
                inc.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("net_sales", "Net Satışlar", "Net Sales", inc.figures.get("net_sales", ZERO)),
                    ExportKPISpec("gross_profit", "Brüt Kâr", "Gross Profit", inc.figures.get("gross_profit", ZERO)),
                    ExportKPISpec("net_profit", "Dönem Net Kârı", "Net Profit", inc.figures.get("net_profit", ZERO)),
                ),
                tables=(
                    ExportTableSpec(
                        "income_statement_lines", "Gelir Tablosu", "Income Statement",
                        (
                            ExportColumnSpec("line", "Kod", "Line"),
                            ExportColumnSpec("name", "Kalem", "Item"),
                            ExportColumnSpec("amount", "Tutar", "Amount", "currency", "right"),
                        ),
                        tuple(inc.rows),
                        {"net_profit": inc.figures.get("net_profit", ZERO)},
                    ),
                ),
            )

        if report_key == "trial_balance":
            tb = self._ledger.get_trial_balance(company_id, period_id, tb_type="adjusted")
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Kesin / Düzeltilmiş Mizan (B3)", "Adjusted Trial Balance (B3)",
                company_id, tb.meta.company_name, period_id, tb.meta.period_code, tb.meta.balance_stage, tb.meta.currency,
                tb.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("debit", "Toplam Borç", "Total Debit", tb.totals["debit"]),
                    ExportKPISpec("credit", "Toplam Alacak", "Total Credit", tb.totals["credit"]),
                ),
                tables=(
                    ExportTableSpec(
                        "trial_balance_rows", "Mizan", "Trial Balance",
                        (
                            ExportColumnSpec("code", "Hesap", "Account"),
                            ExportColumnSpec("name_tr", "Hesap Adı (TR)", "Name (TR)"),
                            ExportColumnSpec("debit", "Borç", "Debit", "currency", "right"),
                            ExportColumnSpec("credit", "Alacak", "Credit", "currency", "right"),
                            ExportColumnSpec("debit_balance", "Borç Bakiyesi", "DR Balance", "currency", "right"),
                            ExportColumnSpec("credit_balance", "Alacak Bakiyesi", "CR Balance", "currency", "right"),
                        ),
                        tuple(tb.rows),
                        dict(tb.totals),
                    ),
                ),
            )

        if report_key == "general_journal":
            j = self._journal.get_general_journal(company_id, period_id)
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Yevmiye Defteri", "General Journal",
                company_id, j.meta.company_name, period_id, j.meta.period_code, j.meta.balance_stage, j.meta.currency,
                j.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("total_debit", "Toplam Borç", "Total Debit", j.total_debit),
                    ExportKPISpec("total_credit", "Toplam Alacak", "Total Credit", j.total_credit),
                    ExportKPISpec("row_count", "Kayıt Satırı", "Entry Lines", len(j.rows), "int"),
                ),
                tables=(
                    ExportTableSpec(
                        "journal_rows", "Yevmiye Kayıtları", "Journal Entries",
                        (
                            ExportColumnSpec("voucher_date", "Tarih", "Date", "date"),
                            ExportColumnSpec("voucher_id", "Fiş No", "Voucher"),
                            ExportColumnSpec("account_code", "Hesap", "Account"),
                            ExportColumnSpec("account_name_tr", "Hesap Adı", "Account Name"),
                            ExportColumnSpec("debit", "Borç", "Debit", "currency", "right"),
                            ExportColumnSpec("credit", "Alacak", "Credit", "currency", "right"),
                            ExportColumnSpec("description", "Açıklama", "Description"),
                        ),
                        tuple(j.rows),
                        {"total_debit": j.total_debit, "total_credit": j.total_credit},
                    ),
                ),
            )

        if report_key == "equity_changes":
            eq = self._fin.get_equity_changes(company_id, period_id)
            rows = tuple(
                {
                    "movement": k,
                    "share_capital": v.get("share_capital", ZERO),
                    "unpaid_capital": v.get("unpaid_capital", ZERO),
                    "net_profit": v.get("net_profit", ZERO),
                    "total": v.get("total", ZERO),
                }
                for k, v in eq.rows.items()
                if k != "capital_contributions"
            )
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Özkaynak Değişim Tablosu", "Statement of Changes in Equity",
                company_id, eq.meta.company_name, period_id, eq.meta.period_code, eq.meta.balance_stage, eq.meta.currency,
                eq.meta.computed_at, self.AUTHOR_TAG,
                kpis=(ExportKPISpec("closing_equity", "Dönem Sonu Özkaynak", "Closing Equity", eq.rows["closing_balance"]["total"]),),
                tables=(
                    ExportTableSpec(
                        "equity_rows", "Özkaynak Hareketleri", "Equity Movements",
                        (
                            ExportColumnSpec("movement", "Hareket", "Movement"),
                            ExportColumnSpec("share_capital", "500 Sermaye", "Share Capital", "currency", "right"),
                            ExportColumnSpec("unpaid_capital", "501 Ödenmemiş Sermaye", "Unpaid Capital", "currency", "right"),
                            ExportColumnSpec("net_profit", "590/591 Dönem Kârı/Zararı", "Net Profit/Loss", "currency", "right"),
                            ExportColumnSpec("total", "Toplam", "Total", "currency", "right"),
                        ),
                        rows,
                    ),
                ),
            )

        if report_key == "inventory_valuation":
            inv = self._inv.get_inventory_report(company_id, period_id)
            rows = tuple(
                {
                    "product_code": p.product_code, "name_tr": p.name_tr, "on_hand_qty": p.on_hand_qty,
                    "moving_avg_cost": p.moving_avg_cost, "total_value": p.total_value, "net_cogs": p.net_cogs,
                }
                for p in inv.products
            )
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Stok Değerleme Raporu (HAO)", "Inventory Valuation Report (MWA)",
                company_id, inv.meta.company_name, period_id, inv.meta.period_code, inv.meta.balance_stage, inv.meta.currency,
                inv.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("total_inventory", "Toplam Stok Değeri", "Total Inventory Value", inv.total_inventory_value),
                    ExportKPISpec("total_cogs", "Toplam SMM", "Total COGS", inv.total_cogs),
                ),
                tables=(
                    ExportTableSpec(
                        "inventory_rows", "Ürün Stok Değerleme", "Product Valuation",
                        (
                            ExportColumnSpec("product_code", "Kod", "Code"),
                            ExportColumnSpec("name_tr", "Ürün", "Product"),
                            ExportColumnSpec("on_hand_qty", "Miktar", "On Hand", "quantity", "right"),
                            ExportColumnSpec("moving_avg_cost", "Ort. Maliyet", "Avg Cost", "currency", "right"),
                            ExportColumnSpec("total_value", "Stok Değeri", "Total Value", "currency", "right"),
                            ExportColumnSpec("net_cogs", "Net SMM", "Net COGS", "currency", "right"),
                        ),
                        rows,
                    ),
                ),
            )

        if report_key == "party_statements":
            pl = self._ledger.get_party_ledgers(company_id, period_id)
            rows = tuple(
                {"type": "CUSTOMER", "code": c, "name": v["name"], "debit": v["debit"], "credit": v["credit"], "balance": v["balance"]}
                for c, v in pl.customers.items()
            ) + tuple(
                {"type": "SUPPLIER", "code": s, "name": v["name"], "debit": v["debit"], "credit": v["credit"], "balance": v["balance"]}
                for s, v in pl.suppliers.items()
            )
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Cari Hesap Ekstre Özeti", "Customer & Supplier Statements",
                company_id, pl.meta.company_name, period_id, pl.meta.period_code, pl.meta.balance_stage, pl.meta.currency,
                pl.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("ar", "120 Alıcılar", "120 AR", pl.gl_120_balance),
                    ExportKPISpec("ap", "320 Satıcılar", "320 AP", pl.gl_320_balance),
                ),
                tables=(
                    ExportTableSpec(
                        "party_rows", "Cari Bakiyeler", "Party Balances",
                        (
                            ExportColumnSpec("type", "Tür", "Type"),
                            ExportColumnSpec("code", "Kod", "Code"),
                            ExportColumnSpec("name", "Ünvan", "Name"),
                            ExportColumnSpec("debit", "Borç", "Debit", "currency", "right"),
                            ExportColumnSpec("credit", "Alacak", "Credit", "currency", "right"),
                            ExportColumnSpec("balance", "Bakiye", "Balance", "currency", "right"),
                        ),
                        rows,
                    ),
                ),
            )

        if report_key == "vat_report":
            vr = self._vat.get_vat_report(company_id, period_id)
            by_rate = vr.summary.get("by_rate", {})
            rows = tuple(
                {"rate": str(k), "input_vat": v.get("input_vat", ZERO), "output_vat": v.get("output_vat", ZERO)}
                for k, v in sorted(by_rate.items())
            )
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "KDV Özet ve Mahsup Raporu", "VAT Summary & Settlement Report",
                company_id, vr.meta.company_name, period_id, vr.meta.period_code, vr.meta.balance_stage, vr.meta.currency,
                vr.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("input_vat", "191 İndirilecek KDV", "191 Input VAT", vr.net_input_vat),
                    ExportKPISpec("output_vat", "391 Hesaplanan KDV", "391 Output VAT", vr.net_output_vat),
                    ExportKPISpec("vat_190", "190 Devreden KDV", "190 Carried Forward", vr.vat_carried_forward_190),
                    ExportKPISpec("vat_360", "360 Ödenecek KDV", "360 Payable VAT", vr.vat_payable_360),
                ),
                tables=(
                    ExportTableSpec(
                        "vat_by_rate", "Oran Bazlı KDV", "VAT By Rate",
                        (
                            ExportColumnSpec("rate", "Oran", "Rate"),
                            ExportColumnSpec("input_vat", "İndirilecek KDV", "Input VAT", "currency", "right"),
                            ExportColumnSpec("output_vat", "Hesaplanan KDV", "Output VAT", "currency", "right"),
                        ),
                        rows,
                    ),
                ),
            )

        if report_key == "fixed_assets":
            fa = self._fa.get_fixed_asset_report(company_id, period_id)
            rows = tuple(
                {
                    "code": r.code, "name_tr": r.name_tr, "cost": r.cost,
                    "period_depreciation": r.period_depreciation,
                    "accumulated_depreciation": r.accumulated_depreciation,
                    "net_book_value": r.net_book_value,
                }
                for r in fa.rows
            )
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Duran Varlık ve Amortisman Tablosu", "Fixed Assets & Depreciation Schedule",
                company_id, fa.meta.company_name, period_id, fa.meta.period_code, fa.meta.balance_stage, fa.meta.currency,
                fa.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("total_cost", "Toplam Maliyet", "Total Cost", fa.total_cost),
                    ExportKPISpec("total_accum", "Birikmiş Amortisman", "Accum. Depr.", fa.total_accumulated_depreciation),
                    ExportKPISpec("total_nbv", "Net Defter Değeri", "Net Book Value", fa.total_net_book_value),
                ),
                tables=(
                    ExportTableSpec(
                        "fa_rows", "Demirbaşlar", "Fixed Assets",
                        (
                            ExportColumnSpec("code", "Kod", "Code"),
                            ExportColumnSpec("name_tr", "Demirbaş", "Asset"),
                            ExportColumnSpec("cost", "Maliyet", "Cost", "currency", "right"),
                            ExportColumnSpec("period_depreciation", "Dönem Amort.", "Period Depr.", "currency", "right"),
                            ExportColumnSpec("accumulated_depreciation", "Birikmiş Amort.", "Accum. Depr.", "currency", "right"),
                            ExportColumnSpec("net_book_value", "Net Defter Değeri", "NBV", "currency", "right"),
                        ),
                        rows,
                    ),
                ),
            )

        if report_key == "sales_purchase_analytics":
            an = self.get_sales_purchase_analytics(company_id, period_id)
            return ReportExportPayload(
                self.CONTRACT_VERSION, report_key, "Satış ve Alış Analiz Raporu", "Sales & Purchase Analytics Report",
                company_id, an.meta.company_name, period_id, an.meta.period_code, an.meta.balance_stage, an.meta.currency,
                an.meta.computed_at, self.AUTHOR_TAG,
                kpis=(
                    ExportKPISpec("net_sales", "Net Satışlar", "Net Sales", an.net_sales),
                    ExportKPISpec("net_purchases", "Net Alışlar", "Net Purchases", an.net_purchases),
                    ExportKPISpec("gross_profit", "Brüt Kâr", "Gross Profit", an.gross_profit),
                    ExportKPISpec("gross_margin_pct", "Brüt Kâr Marjı (%)", "Gross Margin (%)", an.gross_margin_pct, "text"),
                ),
                tables=(
                    ExportTableSpec(
                        "top_products", "Ürün Bazlı Satış Analizi", "Top Products",
                        (
                            ExportColumnSpec("product_code", "Kod", "Code"),
                            ExportColumnSpec("name_tr", "Ürün", "Product"),
                            ExportColumnSpec("sold_qty", "Satış Miktarı", "Sold Qty", "quantity", "right"),
                            ExportColumnSpec("sales_revenue", "Satış Geliri", "Sales Revenue", "currency", "right"),
                            ExportColumnSpec("gross_profit", "Brüt Kâr", "Gross Profit", "currency", "right"),
                        ),
                        tuple(an.top_products),
                    ),
                ),
            )

        # reconciliations
        rc = self._recon.run_reconciliation(company_id, period_id)
        return ReportExportPayload(
            self.CONTRACT_VERSION, "reconciliations", "İç Kontrol ve Mutabakat Raporu (R01–R18)", "Internal Control & Reconciliation Report (R01–R18)",
            company_id, rc.meta.company_name, period_id, rc.meta.period_code, rc.meta.balance_stage, rc.meta.currency,
            rc.meta.computed_at, self.AUTHOR_TAG,
            kpis=(
                ExportKPISpec("passed", "Başarılı Kontroller", "Passed Controls", rc.passed_count, "int"),
                ExportKPISpec("failed", "Başarısız Kontroller", "Failed Controls", rc.failed_count, "int"),
            ),
            tables=(
                ExportTableSpec(
                    "controls", "R01–R18 Kontrolleri", "R01–R18 Controls",
                    (
                        ExportColumnSpec("control_id", "Kod", "ID"),
                        ExportColumnSpec("control_name", "Kontrol", "Control"),
                        ExportColumnSpec("status", "Durum", "Status"),
                        ExportColumnSpec("evidence", "Kanıt", "Evidence"),
                    ),
                    tuple(rc.controls),
                ),
            ),
        )
