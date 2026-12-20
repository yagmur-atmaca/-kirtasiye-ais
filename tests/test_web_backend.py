"""Automated verification tests for Akademi AIS Web Presentation Edition."""
from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
if str(WEB_ROOT) not in sys.path:
    sys.path.insert(0, str(WEB_ROOT))
if str(WEB_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(WEB_ROOT / "src"))

from akademi_ais.services import (
    AnalyticsReportingService,
    CommercialItemInput,
    FinancialReportingService,
    ReconciliationService,
    ReportExportService,
    TransactionService,
)
from web_session import create_isolated_visitor_session


def test_per_visitor_session_isolation_and_reset() -> None:
    """Visitor A's sale MUST NOT affect Visitor B's session, and reset restores clean demo state."""
    vA = create_isolated_visitor_session("VISITOR_A")
    vB = create_isolated_visitor_session("VISITOR_B")
    try:
        # Both start at exact 117,000.00 gross sales & 0.00 balance diff
        incA0 = FinancialReportingService(vA.session_factory).get_income_statement(vA.company_id, vA.period_id).figures
        incB0 = FinancialReportingService(vB.session_factory).get_income_statement(vB.company_id, vB.period_id).figures
        assert incA0["gross_sales"] == Decimal("117000.00")
        assert incB0["gross_sales"] == Decimal("117000.00")

        # Visitor A posts a 1,000.00 TL net cash sale
        TransactionService(vA.session_factory).post_sale(
            company_id=vA.company_id,
            period_id=vA.period_id,
            txn_date=date(2026, 12, 28),
            customer_code="C001",
            payment_method="CASH",
            items=[CommercialItemInput("P001", Decimal("10"), Decimal("100.00"))],
            description="Visitor A isolated sale",
        )

        incA1 = FinancialReportingService(vA.session_factory).get_income_statement(vA.company_id, vA.period_id).figures
        incB1 = FinancialReportingService(vB.session_factory).get_income_statement(vB.company_id, vB.period_id).figures
        assert incA1["gross_sales"] == Decimal("118000.00")
        assert incB1["gross_sales"] == Decimal("117000.00")  # Visitor B 100% untouched!

        # Reset Visitor A -> returns to clean 117,000.00
        vA = vA.dispose_and_reset()
        incA2 = FinancialReportingService(vA.session_factory).get_income_statement(vA.company_id, vA.period_id).figures
        assert incA2["gross_sales"] == Decimal("117000.00")
    finally:
        vA.engine.dispose()
        vB.engine.dispose()


def test_web_financial_parity_and_pdf_excel_exports(tmp_path: Path) -> None:
    """Verify exact demo financial figures, reconciliation, and PDF/XLSX/CSV downloads."""
    vs = create_isolated_visitor_session("EXPORT_T")
    try:
        sf = vs.session_factory
        rep = FinancialReportingService(sf)
        inc = rep.get_income_statement(vs.company_id, vs.period_id).figures
        bs = rep.get_balance_sheet(vs.company_id, vs.period_id)
        rec = ReconciliationService(sf).run_reconciliation(vs.company_id, vs.period_id)

        assert inc["net_sales"] == Decimal("115000.00")
        assert inc["net_profit"] == Decimal("25900.00")
        assert bs.total_assets == Decimal("287033.33")
        assert bs.difference == Decimal("0.00")
        assert rec.all_passed is True

        payload = AnalyticsReportingService(sf).build_export_payload(vs.company_id, vs.period_id, "balance_sheet")
        exp = ReportExportService(sf)
        pdf_p = tmp_path / "bs.pdf"
        xlsx_p = tmp_path / "bs.xlsx"
        csv_p = tmp_path / "bs.csv"
        exp.export_pdf(payload, pdf_p, lang="tr")
        exp.export_excel(payload, xlsx_p, lang="tr")
        exp.export_csv(payload, csv_p, lang="tr")

        assert pdf_p.read_bytes().startswith(b"%PDF-") and pdf_p.stat().st_size > 1000
        assert xlsx_p.is_file() and xlsx_p.stat().st_size > 2000
        assert csv_p.is_file() and csv_p.stat().st_size > 100
    finally:
        vs.engine.dispose()


def test_streamlit_all_18_modules_render_zero_exceptions() -> None:
    """Render app.py via Streamlit AppTest across all 18 modules and assert 0 exceptions."""
    from streamlit.testing.v1 import AppTest
    from app import MODULES

    at = AppTest.from_file(str(WEB_ROOT / "app.py"), default_timeout=30)
    at.run()
    assert not at.exception, f"Initial Dashboard failed: {at.exception}"

    for mod in MODULES:
        at.sidebar.radio[0].set_value(mod).run()
        assert not at.exception, f"Module '{mod}' raised exception: {at.exception}"

