"""Akademi AIS — Web Sunum Sürümü (Streamlit) · ISL3027 Accounting Information Systems (WP1).

Öğrenci: Muhammed Burhan Kaplan (22080264)
İşletme: Akademi Kırtasiye Ltd. Şti. (Eğitim ve Sunum Amaçlı Demo)
"""
from __future__ import annotations

import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parent
if str(WEB_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(WEB_ROOT / "src"))

import pandas as pd
import streamlit as st

from akademi_ais import APP_VERSION
from akademi_ais.core.money import ZERO
from akademi_ais.services import (
    AccountingService,
    AnalyticsReportingService,
    CommercialItemInput,
    FinancialReportingService,
    InventoryService,
    JournalService,
    LedgerService,
    ManualLineInput,
    ReconciliationService,
    ReportExportService,
    TransactionService,
    VATService,
)
from akademi_ais.services.exceptions import AccountingServiceError
from akademi_ais.services.master_data import (
    AccountCreateDTO,
    ChartOfAccountsService,
    CustomerCreateDTO,
    CustomerService,
    ProductCategoryService,
    ProductCreateDTO,
    ProductService,
    SupplierCreateDTO,
    SupplierService,
    VATRateService,
)
from web_session import VisitorSession, create_isolated_visitor_session

st.set_page_config(
    page_title="Akademi AIS — Web Sunum Sürümü",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Clean corporate finance styling
st.markdown(
    """
    <style>
    [data-testid="stSidebar"] { background-color: #14273F; color: #F8FAFC; }
    [data-testid="stSidebar"] * { color: #F1F5F9; }
    [data-testid="stSidebar"] .stButton button {
        background-color: #2563A6; color: #FFFFFF; border: none; width: 100%; border-radius: 6px;
    }
    [data-testid="stSidebar"] .stButton button:hover { background-color: #1D4ED8; }
    div[data-testid="stMetric"] {
        background-color: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 10px; padding: 14px 16px;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
    }
    .akademi-banner {
        background: linear-gradient(90deg, #14273F 0%, #2563A6 100%);
        color: #FFFFFF; padding: 14px 20px; border-radius: 10px; margin-bottom: 16px;
    }
    .akademi-notice {
        background-color: #FEF3C7; border-left: 4px solid #D97706; color: #78350F;
        padding: 10px 14px; border-radius: 6px; font-size: 0.9rem; margin-bottom: 14px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def fmt_tl(val: Decimal | float | int | str) -> str:
    d = Decimal(str(val))
    s = f"{d:,.2f}"
    return s.replace(",", "_").replace(".", ",").replace("_", ".") + " TL"


def get_visitor_session() -> VisitorSession:
    if "visitor_session" not in st.session_state:
        st.session_state["visitor_session"] = create_isolated_visitor_session()
    return st.session_state["visitor_session"]


MODULES = [
    "1. Dashboard",
    "2. Hesap Planı",
    "3. Ürün ve Stok Yönetimi",
    "4. Müşteriler ve Tedarikçiler",
    "5. Alış İşlemleri",
    "6. Satış İşlemleri",
    "7. İade İşlemleri",
    "8. Tahsilat ve Ödeme",
    "9. Muhasebe Fişleri",
    "10. Yevmiye Defteri",
    "11. Büyük Defter",
    "12. Mizan",
    "13. Bilanço",
    "14. Gelir Tablosu",
    "15. Özkaynak Değişim Tablosu",
    "16. KDV Raporu",
    "17. İç Kontrol Mekanizmaları",
    "18. PDF ve Excel Rapor İndirme",
]


def main() -> None:
    vs = get_visitor_session()
    sf = vs.session_factory
    cid, pid = vs.company_id, vs.period_id

    with st.sidebar:
        st.markdown("### 📊 Akademi AIS Web")
        st.caption(f"Sürüm v{APP_VERSION} · Sunum Sürümü")
        st.divider()
        st.markdown(f"**İşletme:** {vs.company_name}")
        st.markdown(f"**Dönem:** `{vs.period_code}`")
        st.markdown(f"**Oturum ID:** `{vs.session_id}` *(İzole)*")
        st.divider()
        selected = st.radio("Modüller", MODULES, label_visibility="collapsed")
        st.divider()
        if st.button("🔄 Demo Verilerini Sıfırla"):
            st.session_state["visitor_session"] = vs.dispose_and_reset()
            st.success("Oturum verileri temiz başlangıç haline sıfırlandı.")
            st.rerun()
        st.caption(
            "Ankara Üniversitesi SBF · ISL3027 WP1\n\n"
            "Öğrenci: Muhammed Burhan Kaplan (22080264)\n\n"
            "Eğitim ve sunum amaçlıdır. Oturum verileri geçicidir."
        )

    st.markdown(
        f'<div class="akademi-banner">'
        f'<h3 style="margin:0;color:#FFFFFF;">Akademi AIS — Muhasebe Bilgi Sistemi (Web Sunum Sürümü)</h3>'
        f'<div style="font-size:0.9rem;opacity:0.92;">{vs.company_name} · Dönem: {vs.period_code} · Türkiye Tek Düzen Hesap Planı (TDHP) & Sürekli Envanter (MWA)</div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="akademi-notice">'
        '<b>Bilgilendirme:</b> Bu web sürümü yalnızca <b>eğitim ve sunum amaçlıdır</b>. '
        'Her ziyaretçiye bağımsız geçici SQLite oturumu açılır; yaptığınız işlemler diğer ziyaretçileri etkilemez ve kalıcı iş verisi olarak saklanmaz. '
        'Zorunlu akademik Excel prototipinin (v1.0.2) veya Windows masaüstü uygulamasının (v2.0.0) yerine geçmez.'
        '</div>',
        unsafe_allow_html=True,
    )

    if selected == MODULES[0]:
        render_dashboard(sf, cid, pid)
    elif selected == MODULES[1]:
        render_coa(sf, cid)
    elif selected == MODULES[2]:
        render_products_inventory(sf, cid, pid)
    elif selected == MODULES[3]:
        render_parties(sf, cid, pid)
    elif selected == MODULES[4]:
        render_purchase(sf, cid, pid)
    elif selected == MODULES[5]:
        render_sale(sf, cid, pid)
    elif selected == MODULES[6]:
        render_returns(sf, cid, pid)
    elif selected == MODULES[7]:
        render_collections_payments(sf, cid, pid)
    elif selected == MODULES[8]:
        render_vouchers(sf, cid, pid)
    elif selected == MODULES[9]:
        render_general_journal(sf, cid, pid)
    elif selected == MODULES[10]:
        render_general_ledger(sf, cid, pid)
    elif selected == MODULES[11]:
        render_trial_balance(sf, cid, pid)
    elif selected == MODULES[12]:
        render_balance_sheet(sf, cid, pid)
    elif selected == MODULES[13]:
        render_income_statement(sf, cid, pid)
    elif selected == MODULES[14]:
        render_equity_changes(sf, cid, pid)
    elif selected == MODULES[15]:
        render_vat_report(sf, cid, pid)
    elif selected == MODULES[16]:
        render_internal_controls(sf, cid, pid)
    elif selected == MODULES[17]:
        render_exports(sf, cid, pid)


# ---------------------------------------------------------------------------
# 1. DASHBOARD
# ---------------------------------------------------------------------------
def render_dashboard(sf, cid: int, pid: int) -> None:
    st.subheader("Yönetici Özeti (Dashboard)")
    rep = FinancialReportingService(sf)
    inc = rep.get_income_statement(cid, pid).figures
    bs = rep.get_balance_sheet(cid, pid)
    inv = InventoryService(sf).get_inventory_report(cid, pid)
    vat = VATService(sf).get_vat_report(cid, pid)
    rec = ReconciliationService(sf).run_reconciliation(cid, pid)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Brüt Satışlar", fmt_tl(inc["gross_sales"]))
    c2.metric("Net Satışlar", fmt_tl(inc["net_sales"]))
    c3.metric("Brüt Kâr", fmt_tl(inc["gross_profit"]))
    c4.metric("Net Dönem Kârı", fmt_tl(inc["net_profit"]))

    c5, c6, c7, c8 = st.columns(4)
    c5.metric("Toplam Varlıklar", fmt_tl(bs.total_assets))
    c6.metric("Toplam Borçlar", fmt_tl(bs.total_liabilities))
    c7.metric("Toplam Özkaynak", fmt_tl(bs.total_equity))
    c8.metric("Bilanço Farkı", fmt_tl(bs.difference), delta="Dengede ✓" if bs.is_balanced else "FARK VAR!")

    c9, c10, c11, c12 = st.columns(4)
    c9.metric("Stok Değeri (153)", fmt_tl(inv.total_inventory_value))
    c10.metric("Satış Maliyeti (621)", fmt_tl(inv.total_cogs))
    c11.metric("Devreden KDV (190)", fmt_tl(vat.vat_carried_forward_190))
    c12.metric("İç Kontrol Mutabakatı", "Tümü Başarılı ✓" if rec.all_passed else "Uyarı Var")

    st.markdown("#### Gelir ve Kârlılık Özeti (TL)")
    chart_df = pd.DataFrame(
        {
            "Gösterge": ["Brüt Satış", "Net Satış", "SMM (621)", "Brüt Kâr", "Faaliyet Gideri", "Net Kâr"],
            "Tutar (TL)": [
                float(inc["gross_sales"]),
                float(inc["net_sales"]),
                float(inc["cost_of_sales"]),
                float(inc["gross_profit"]),
                float(inc["operating_expenses"]),
                float(inc["net_profit"]),
            ],
        }
    ).set_index("Gösterge")
    st.bar_chart(chart_df)

    st.markdown("#### Stok Değeri Dağılımı (Ürün Bazlı)")
    inv_df = pd.DataFrame(
        [
            {"Ürün": f"{p.product_code} - {p.name_tr}", "Stok Değeri (TL)": float(p.total_value), "Eldeki Miktar": float(p.on_hand_qty)}
            for p in inv.products
        ]
    )
    if not inv_df.empty:
        st.bar_chart(inv_df.set_index("Ürün")[["Stok Değeri (TL)"]])


# ---------------------------------------------------------------------------
# 2. HESAP PLANI
# ---------------------------------------------------------------------------
def render_coa(sf, cid: int) -> None:
    st.subheader("Tek Düzen Hesap Planı (TDHP)")
    svc = ChartOfAccountsService(sf)
    search = st.text_input("Hesap kodu veya adı ara", placeholder="Örn: 100, Kasa, Satış...")
    accounts = svc.list_accounts(cid, search=search or "")
    df = pd.DataFrame(
        [
            {
                "Kod": a.code,
                "Hesap Adı (TR)": a.name_tr,
                "Hesap Adı (EN)": a.name_en,
                "Tür": a.account_type,
                "Tablo": a.statement,
                "Sistem Hesabı": "Evet" if a.system_only else "Hayır",
                "Durum": "Aktif" if a.is_active else "Pasif",
            }
            for a in accounts
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True)

    with st.expander("➕ Yeni Hesap Ekle"):
        with st.form("new_account_form"):
            col1, col2 = st.columns(2)
            code = col1.text_input("Hesap Kodu (Örn: 100.01 veya 770.05)")
            acc_type = col2.selectbox("Hesap Türü", ["ASSET", "LIABILITY", "EQUITY", "REVENUE", "EXPENSE", "COST"])
            name_tr = col1.text_input("Hesap Adı (Türkçe)")
            name_en = col2.text_input("Hesap Adı (İngilizce)")
            stmt = col1.selectbox("Finansal Tablo", ["BALANCE_SHEET", "INCOME_STATEMENT"])
            if st.form_submit_button("Hesabı Kaydet"):
                try:
                    svc.create_account(
                        cid,
                        AccountCreateDTO(
                            code=code.strip(),
                            name_tr=name_tr.strip(),
                            name_en=(name_en.strip() or name_tr.strip()),
                            account_type=acc_type,
                            statement=stmt,
                        ),
                    )
                    st.success(f"Hesap `{code}` başarıyla eklendi.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Hesap eklenemedi: {exc}")


# ---------------------------------------------------------------------------
# 3. ÜRÜN VE STOK YÖNETİMİ
# ---------------------------------------------------------------------------
def render_products_inventory(sf, cid: int, pid: int) -> None:
    st.subheader("Ürün Kataloğu ve Hareketli Ağırlıklı Ortalama (MWA) Stok Değerleme")
    inv = InventoryService(sf).get_inventory_report(cid, pid)
    c1, c2, c3 = st.columns(3)
    c1.metric("Toplam Stok Değeri (Alt Defter)", fmt_tl(inv.total_inventory_value))
    c2.metric("153 Ticari Mallar (Büyük Defter)", fmt_tl(inv.gl_153_balance))
    c3.metric("621 Satılan Mallar Maliyeti", fmt_tl(inv.gl_621_balance))

    df = pd.DataFrame(
        [
            {
                "Ürün Kodu": p.product_code,
                "Ürün Adı": p.name_tr,
                "Alış (Adet)": float(p.purchased_qty),
                "Satış (Adet)": float(p.sold_qty),
                "Satış İadesi": float(p.sales_return_qty),
                "Alış İadesi": float(p.purchase_return_qty),
                "Eldeki Miktar": float(p.on_hand_qty),
                "Birim MWA Maliyet (TL)": float(p.moving_avg_cost),
                "Stok Değeri (TL)": float(p.total_value),
                "Net SMM (TL)": float(p.net_cogs),
            }
            for p in inv.products
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True)

    with st.expander("➕ Yeni Ürün Tanımla"):
        cats = ProductCategoryService(sf).list_categories(cid)
        vats = VATRateService(sf).list_rates(cid)
        with st.form("new_product_form"):
            col1, col2 = st.columns(2)
            pcode = col1.text_input("Ürün Kodu (Örn: P009)")
            pname = col2.text_input("Ürün Adı (TR)")
            cat_choice = col1.selectbox("Kategori", options=cats, format_func=lambda c: f"{c.code} - {c.name}")
            vat_choice = col2.selectbox("KDV Oranı", options=vats, format_func=lambda v: f"%{int(v.rate * 100)} ({getattr(v, 'label', getattr(v, 'code', ''))})")
            price = col1.number_input("Liste Satış Fiyatı (TL)", min_value=0.01, value=25.00, step=1.0)
            if st.form_submit_button("Ürünü Kaydet"):
                try:
                    ProductService(sf).create_product(
                        cid,
                        ProductCreateDTO(
                            code=pcode.strip(),
                            name_tr=pname.strip(),
                            name_en=pname.strip(),
                            vat_rate_id=vat_choice.id,
                            list_price=Decimal(str(price)),
                            category_id=cat_choice.id if cat_choice else None,
                        ),
                    )
                    st.success(f"Ürün `{pcode}` başarıyla tanımlandı.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Ürün eklenemedi: {exc}")


# ---------------------------------------------------------------------------
# 4. MÜŞTERİLER VE TEDARİKÇİLER
# ---------------------------------------------------------------------------
def render_parties(sf, cid: int, pid: int) -> None:
    st.subheader("Müşteri ve Tedarikçi Cari Kartları")
    pl = LedgerService(sf).get_party_ledgers(cid, pid)
    cust_raw = getattr(pl, "customers", {}) or {}
    supp_raw = getattr(pl, "suppliers", {}) or {}
    cust_bal = {k: (v.get("balance", v.get("closing_balance", ZERO)) if isinstance(v, dict) else ZERO) for k, v in cust_raw.items()}
    supp_bal = {k: (v.get("balance", v.get("closing_balance", ZERO)) if isinstance(v, dict) else ZERO) for k, v in supp_raw.items()}
    tab_c, tab_s = st.tabs(["Müşteriler (120 Alıcılar)", "Tedarikçiler (320 Satıcılar)"])

    with tab_c:
        custs = CustomerService(sf).list_customers(cid)
        c_rows = [
            {"Kod": c.code, "Müşteri Adı": c.name, "Vergi No": getattr(c, "tax_no", None) or "-", "Bakiye (TL)": fmt_tl(cust_bal.get(c.code, ZERO))}
            for c in custs
        ]
        st.dataframe(pd.DataFrame(c_rows), width="stretch", hide_index=True)

        with st.expander("➕ Yeni Müşteri Ekle"):
            with st.form("new_cust"):
                cc = st.text_input("Müşteri Kodu (Örn: C005)")
                cn = st.text_input("Müşteri Adı / Ünvanı")
                if st.form_submit_button("Müşteriyi Kaydet"):
                    try:
                        CustomerService(sf).create_customer(cid, CustomerCreateDTO(code=cc.strip(), name=cn.strip()))
                        st.success(f"Müşteri `{cc}` eklendi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))

    with tab_s:
        supps = SupplierService(sf).list_suppliers(cid)
        s_rows = [
            {"Kod": s.code, "Tedarikçi Adı": s.name, "Vergi No": getattr(s, "tax_no", None) or "-", "Bakiye (TL)": fmt_tl(supp_bal.get(s.code, ZERO))}
            for s in supps
        ]
        st.dataframe(pd.DataFrame(s_rows), width="stretch", hide_index=True)

        with st.expander("➕ Yeni Tedarikçi Ekle"):
            with st.form("new_supp"):
                sc = st.text_input("Tedarikçi Kodu (Örn: S005)")
                sn = st.text_input("Tedarikçi Adı / Ünvanı")
                if st.form_submit_button("Tedarikçiyi Kaydet"):
                    try:
                        SupplierService(sf).create_supplier(cid, SupplierCreateDTO(code=sc.strip(), name=sn.strip()))
                        st.success(f"Tedarikçi `{sc}` eklendi.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


# ---------------------------------------------------------------------------
# 5. ALIŞ İŞLEMLERİ
# ---------------------------------------------------------------------------
def render_purchase(sf, cid: int, pid: int) -> None:
    st.subheader("Ticari Mal Alış İşlemi")
    supps = SupplierService(sf).list_suppliers(cid)
    prods = ProductService(sf).list_products(cid)

    with st.form("purchase_form"):
        col1, col2, col3 = st.columns(3)
        supp = col1.selectbox("Tedarikçi", options=supps, format_func=lambda x: f"{x.code} - {x.name}")
        tx_date = col2.date_input("İşlem Tarihi", value=date(2026, 12, 28), min_value=date(2026, 12, 1), max_value=date(2026, 12, 31))
        pm = col3.selectbox("Ödeme Yöntemi", ["CREDIT", "BANK", "CASH"], format_func=lambda m: {"CREDIT": "Vadeli (320 Satıcılar)", "BANK": "Banka (102)", "CASH": "Kasa (100)"}[m])

        col4, col5, col6 = st.columns(3)
        prod = col4.selectbox("Ürün", options=prods, format_func=lambda x: f"{x.code} - {x.name_tr}")
        qty = col5.number_input("Miktar (Adet)", min_value=1, value=20, step=1)
        unit_price = col6.number_input("Birim Alış Fiyatı (KDV Hariç, TL)", min_value=0.01, value=15.00, step=1.0)
        desc = st.text_input("Açıklama", value="Web sunum üzerinden ticari mal alışı")

        if st.form_submit_button("Alış İşlemini Kaydet ve Muhasebeleştir"):
            try:
                res = TransactionService(sf).post_purchase(
                    company_id=cid,
                    period_id=pid,
                    txn_date=tx_date,
                    supplier_code=supp.code,
                    payment_method=pm,
                    items=[CommercialItemInput(prod.code, Decimal(str(qty)), Decimal(str(unit_price)))],
                    description=desc,
                )
                st.success(f"Alış kaydedildi! Fiş No: **{res.voucher_no}** · Toplam Borç/Alacak: **{fmt_tl(res.total_debit)}**")
            except AccountingServiceError as exc:
                st.error(f"Muhasebe Kontrol Hatası ({exc.error_code}): {exc}")
            except Exception as exc:
                st.error(f"İşlem hatası: {exc}")


# ---------------------------------------------------------------------------
# 6. SATIŞ İŞLEMLERİ
# ---------------------------------------------------------------------------
def render_sale(sf, cid: int, pid: int) -> None:
    st.subheader("Ticari Mal Satış İşlemi (Otomatik SMM & Stok Kontrolü)")
    custs = CustomerService(sf).list_customers(cid)
    inv = InventoryService(sf).get_inventory_report(cid, pid)
    stock_map = {p.product_code: p.on_hand_qty for p in inv.products}
    prods = ProductService(sf).list_products(cid)

    with st.form("sale_form"):
        col1, col2, col3 = st.columns(3)
        cust = col1.selectbox("Müşteri", options=custs, format_func=lambda x: f"{x.code} - {x.name}")
        tx_date = col2.date_input("İşlem Tarihi", value=date(2026, 12, 28), min_value=date(2026, 12, 1), max_value=date(2026, 12, 31))
        pm = col3.selectbox("Tahsilat Yöntemi", ["CASH", "BANK", "CREDIT"], format_func=lambda m: {"CASH": "Peşin Kasa (100)", "BANK": "Banka (102)", "CREDIT": "Vadeli (120 Alıcılar)"}[m])

        col4, col5, col6 = st.columns(3)
        prod = col4.selectbox("Ürün (Mevcut Stok)", options=prods, format_func=lambda x: f"{x.code} - {x.name_tr} (Stok: {int(stock_map.get(x.code, 0))})")
        qty = col5.number_input("Satış Miktarı (Adet)", min_value=1, value=5, step=1)
        unit_price = col6.number_input("Birim Satış Fiyatı (KDV Hariç, TL)", min_value=0.01, value=float(prod.list_price or 30), step=1.0)
        desc = st.text_input("Açıklama", value="Web sunum üzerinden kırtasiye satışı")

        if st.form_submit_button("Satışı Kaydet ve Muhasebeleştir"):
            try:
                res = TransactionService(sf).post_sale(
                    company_id=cid,
                    period_id=pid,
                    txn_date=tx_date,
                    customer_code=cust.code,
                    payment_method=pm,
                    items=[CommercialItemInput(prod.code, Decimal(str(qty)), Decimal(str(unit_price)))],
                    description=desc,
                )
                st.success(f"Satış kaydedildi! Fiş No: **{res.voucher_no}** · Fiş Toplamı: **{fmt_tl(res.total_debit)}** · Otomatik SMM (621): **{fmt_tl(res.cogs_amount)}**")
            except AccountingServiceError as exc:
                st.error(f"İç Kontrol Reddi ({exc.error_code}): {exc}")
            except Exception as exc:
                st.error(f"İşlem hatası: {exc}")


# ---------------------------------------------------------------------------
# 7. İADE İŞLEMLERİ
# ---------------------------------------------------------------------------
def render_returns(sf, cid: int, pid: int) -> None:
    st.subheader("Satış ve Alış İade İşlemleri")
    comp = AccountingService(sf).compute_period(cid, pid)
    sale_vouchers = [v for v in comp.context.vouchers if v.voucher_type == "SALE" and v.status == "POSTED"]
    pur_vouchers = [v for v in comp.context.vouchers if v.voucher_type == "PURCHASE" and v.status == "POSTED"]
    custs = CustomerService(sf).list_customers(cid)
    supps = SupplierService(sf).list_suppliers(cid)
    prods = ProductService(sf).list_products(cid)

    t1, t2 = st.tabs(["Satış İadesi (610)", "Alış İadesi (153)"])
    with t1:
        with st.form("sales_return_form"):
            col1, col2, col3 = st.columns(3)
            ref_v = col1.selectbox("Referans Satış Fişi", options=sale_vouchers, format_func=lambda v: f"{v.voucher_no} ({v.voucher_date})")
            cust = col2.selectbox("Müşteri", options=custs, format_func=lambda x: f"{x.code} - {x.name}")
            pm = col3.selectbox("İade Şekli", ["CASH", "BANK", "CREDIT"])
            col4, col5, col6 = st.columns(3)
            prod = col4.selectbox("İade Edilen Ürün", options=prods, format_func=lambda x: f"{x.code} - {x.name_tr}")
            qty = col5.number_input("İade Miktarı", min_value=1, value=2, step=1)
            price = col6.number_input("Birim İade Fiyatı (TL)", min_value=0.01, value=25.00, step=1.0)
            if st.form_submit_button("Satış İadesini Kaydet"):
                try:
                    res = TransactionService(sf).post_sales_return(
                        company_id=cid, period_id=pid, txn_date=date(2026, 12, 29),
                        ref_voucher_no=ref_v.voucher_no, customer_code=cust.code, payment_method=pm,
                        items=[CommercialItemInput(prod.code, Decimal(str(qty)), Decimal(str(price)))],
                        description=f"{ref_v.voucher_no} satış iadesi",
                    )
                    st.success(f"Satış iadesi kaydedildi! Fiş No: **{res.voucher_no}**")
                except Exception as exc:
                    st.error(f"İade reddedildi: {exc}")

    with t2:
        with st.form("purchase_return_form"):
            col1, col2, col3 = st.columns(3)
            ref_p = col1.selectbox("Referans Alış Fişi", options=pur_vouchers, format_func=lambda v: f"{v.voucher_no} ({v.voucher_date})")
            supp = col2.selectbox("Tedarikçi", options=supps, format_func=lambda x: f"{x.code} - {x.name}")
            pm = col3.selectbox("İade Mahsubu", ["CREDIT", "BANK", "CASH"])
            col4, col5, col6 = st.columns(3)
            prod = col4.selectbox("İade Edilen Ürün ", options=prods, format_func=lambda x: f"{x.code} - {x.name_tr}")
            qty = col5.number_input("İade Miktarı ", min_value=1, value=2, step=1)
            price = col6.number_input("Birim İade Maliyeti (TL)", min_value=0.01, value=15.00, step=1.0)
            if st.form_submit_button("Alış İadesini Kaydet"):
                try:
                    res = TransactionService(sf).post_purchase_return(
                        company_id=cid, period_id=pid, txn_date=date(2026, 12, 29),
                        ref_voucher_no=ref_p.voucher_no, supplier_code=supp.code, payment_method=pm,
                        items=[CommercialItemInput(prod.code, Decimal(str(qty)), Decimal(str(price)))],
                        description=f"{ref_p.voucher_no} alış iadesi",
                    )
                    st.success(f"Alış iadesi kaydedildi! Fiş No: **{res.voucher_no}**")
                except Exception as exc:
                    st.error(f"İade reddedildi: {exc}")


# ---------------------------------------------------------------------------
# 8. TAHSİLAT VE ÖDEME
# ---------------------------------------------------------------------------
def render_collections_payments(sf, cid: int, pid: int) -> None:
    st.subheader("Müşteri Tahsilatı, Tedarikçi Ödemesi, Virman ve Gider Kaydı")
    custs = CustomerService(sf).list_customers(cid)
    supps = SupplierService(sf).list_suppliers(cid)
    t1, t2, t3 = st.tabs(["Müşteri Tahsilatı", "Tedarikçi Ödemesi", "Kasa ↔ Banka Virmanı / Gider"])

    with t1:
        with st.form("col_form"):
            c1, c2, c3 = st.columns(3)
            cust = c1.selectbox("Müşteri", options=custs, format_func=lambda x: f"{x.code} - {x.name}")
            amt = c2.number_input("Tutar (TL)", min_value=1.0, value=1000.0, step=100.0)
            pm = c3.selectbox("Kanal", ["BANK", "CASH"])
            if st.form_submit_button("Tahsilatı Kaydet"):
                try:
                    r = TransactionService(sf).post_collection(company_id=cid, period_id=pid, txn_date=date(2026, 12, 28), customer_code=cust.code, amount=Decimal(str(amt)), payment_method=pm)
                    st.success(f"Tahsilat kaydedildi! Fiş No: **{r.voucher_no}**")
                except Exception as exc:
                    st.error(str(exc))

    with t2:
        with st.form("pay_form"):
            c1, c2, c3 = st.columns(3)
            supp = c1.selectbox("Tedarikçi", options=supps, format_func=lambda x: f"{x.code} - {x.name}")
            amt = c2.number_input("Ödeme Tutarı (TL)", min_value=1.0, value=1000.0, step=100.0)
            pm = c3.selectbox("Ödeme Kanalı", ["BANK", "CASH"])
            if st.form_submit_button("Ödemeyi Kaydet"):
                try:
                    r = TransactionService(sf).post_payment(company_id=cid, period_id=pid, txn_date=date(2026, 12, 28), supplier_code=supp.code, amount=Decimal(str(amt)), payment_method=pm)
                    st.success(f"Ödeme kaydedildi! Fiş No: **{r.voucher_no}**")
                except Exception as exc:
                    st.error(str(exc))

    with t3:
        with st.form("trf_form"):
            c1, c2 = st.columns(2)
            direction = c1.selectbox("Transfer Yönü", ["CASH_TO_BANK", "BANK_TO_CASH"], format_func=lambda d: "Kasadan Bankaya (100→102)" if d == "CASH_TO_BANK" else "Bankadan Kasaya (102→100)")
            amt = c2.number_input("Transfer Tutarı (TL)", min_value=1.0, value=500.0, step=100.0)
            if st.form_submit_button("Virmanı Kaydet"):
                try:
                    r = TransactionService(sf).post_cash_bank_transfer(company_id=cid, period_id=pid, txn_date=date(2026, 12, 28), direction=direction, amount=Decimal(str(amt)))
                    st.success(f"Virman kaydedildi! Fiş No: **{r.voucher_no}**")
                except Exception as exc:
                    st.error(str(exc))


# ---------------------------------------------------------------------------
# 9. MUHASEBE FİŞLERİ
# ---------------------------------------------------------------------------
def render_vouchers(sf, cid: int, pid: int) -> None:
    st.subheader("Muhasebe Fişleri ve Ters Kayıt")
    comp = AccountingService(sf).compute_period(cid, pid)
    v_df = pd.DataFrame(
        [
            {
                "Fiş No": v.voucher_no,
                "Tarih": str(v.voucher_date),
                "Aşama": v.phase,
                "Tür": v.voucher_type,
                "Kaynak": v.source,
                "Durum": v.status,
                "Açıklama": v.description,
            }
            for v in comp.context.vouchers
        ]
    )
    st.dataframe(v_df, width="stretch", hide_index=True)

    user_vouchers = [v for v in comp.context.vouchers if v.source == "USER" and v.status == "POSTED"]
    if user_vouchers:
        with st.expander("↩️ Kontrollü Ters Kayıt (Reversal)"):
            sel_v = st.selectbox("Terslenecek Fiş", options=user_vouchers, format_func=lambda v: f"{v.voucher_no} — {v.description}")
            reason = st.text_input("Ters Kayıt Gerekçesi", value="Düzeltme amaçlı kontrollü ters kayıt")
            if st.button("Ters Kayıt Oluştur"):
                try:
                    r = TransactionService(sf).reverse_voucher(company_id=cid, period_id=pid, voucher_no=sel_v.voucher_no, reversal_date=date(2026, 12, 30), reason=reason)
                    st.success(f"Ters kayıt oluşturuldu! Yeni Fiş No: **{r.voucher_no}**")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Ters kayıt reddedildi: {exc}")


# ---------------------------------------------------------------------------
# 10. YEVMİYE DEFTERİ
# ---------------------------------------------------------------------------
def render_general_journal(sf, cid: int, pid: int) -> None:
    st.subheader("Yevmiye Defteri (General Journal)")
    j = JournalService(sf).get_general_journal(cid, pid, max_stage=4)
    c1, c2, c3 = st.columns(3)
    c1.metric("Toplam Satır", len(j.rows))
    c2.metric("Toplam Borç", fmt_tl(j.total_debit))
    c3.metric("Toplam Alacak", fmt_tl(j.total_credit))
    df = pd.DataFrame(
        [
            {
                "Fiş No": r.get("voucher_no", r.get("voucher", "")),
                "Tarih": str(r.get("date", r.get("voucher_date", ""))),
                "Hesap": r.get("account_code", r.get("account", "")),
                "Hesap Adı": r.get("account_name_tr", r.get("account_name", r.get("name_tr", ""))),
                "Borç (TL)": float(r.get("debit", ZERO)),
                "Alacak (TL)": float(r.get("credit", ZERO)),
                "Açıklama": r.get("description", ""),
            }
            for r in j.rows
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 11. BÜYÜK DEFTER
# ---------------------------------------------------------------------------
def render_general_ledger(sf, cid: int, pid: int) -> None:
    st.subheader("Büyük Defter (General Ledger — Hesap Bazlı)")
    gl = LedgerService(sf).get_general_ledger(cid, pid, max_stage=4)
    codes = sorted(gl.accounts.keys())
    selected_code = st.selectbox("Hesap Seçiniz", options=codes, format_func=lambda k: f"{k} - {gl.accounts[k].get('name_tr', gl.accounts[k].get('name', ''))}")
    acc_data = gl.accounts[selected_code]
    c1, c2, c3 = st.columns(3)
    c1.metric("Toplam Borç", fmt_tl(acc_data["total_debit"]))
    c2.metric("Toplam Alacak", fmt_tl(acc_data["total_credit"]))
    c3.metric("Kapanış Bakiyesi", fmt_tl(acc_data.get("closing_balance", acc_data["total_debit"] - acc_data["total_credit"])))
    entries = acc_data.get("entries", acc_data.get("lines", []))
    if entries:
        st.dataframe(pd.DataFrame(entries), width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 12. MİZAN
# ---------------------------------------------------------------------------
def render_trial_balance(sf, cid: int, pid: int) -> None:
    st.subheader("Mizan (Trial Balance)")
    tb_type = st.radio("Mizan Türü", ["adjusted", "unadjusted", "post_closing"], horizontal=True, format_func=lambda t: {"adjusted": "Kesin / Düzeltilmiş Mizan (B4)", "unadjusted": "Genel Geçici Mizan (B0)", "post_closing": "Kapanış Sonrası Mizan (B5)"}[t])
    tb = LedgerService(sf).get_trial_balance(cid, pid, tb_type=tb_type)
    total_dr = sum((Decimal(str(r.get("debit", ZERO))) for r in tb.rows), ZERO)
    total_cr = sum((Decimal(str(r.get("credit", ZERO))) for r in tb.rows), ZERO)
    c1, c2, c3 = st.columns(3)
    c1.metric("Borç Toplamı", fmt_tl(total_dr))
    c2.metric("Alacak Toplamı", fmt_tl(total_cr))
    c3.metric("Denge Durumu", "Dengede ✓" if tb.is_balanced else "DENGESİZ!")
    df = pd.DataFrame(
        [
            {
                "Kod": r["code"],
                "Hesap Adı": r.get("name_tr", r.get("name", "")),
                "Borç Toplam": float(r["debit"]),
                "Alacak Toplam": float(r["credit"]),
                "Borç Bakiye": float(r["debit_balance"]),
                "Alacak Bakiye": float(r["credit_balance"]),
            }
            for r in tb.rows
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 13. BİLANÇO
# ---------------------------------------------------------------------------
def render_balance_sheet(sf, cid: int, pid: int) -> None:
    st.subheader("Bilanço (Balance Sheet — TDHP B4)")
    bs = FinancialReportingService(sf).get_balance_sheet(cid, pid)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Toplam Varlıklar", fmt_tl(bs.total_assets))
    c2.metric("Toplam Borçlar", fmt_tl(bs.total_liabilities))
    c3.metric("Toplam Özkaynak", fmt_tl(bs.total_equity))
    c4.metric("Bilanço Farkı", fmt_tl(bs.difference))
    rows = [{"Kalem Kodu": k, "Açıklama": v.get("label_tr", v.get("label", k)), "Tutar (TL)": fmt_tl(v.get("amount", ZERO))} for k, v in bs.lines.items()]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 14. GELİR TABLOSU
# ---------------------------------------------------------------------------
def render_income_statement(sf, cid: int, pid: int) -> None:
    st.subheader("Gelir Tablosu (Income Statement — TDHP B3)")
    inc = FinancialReportingService(sf).get_income_statement(cid, pid)
    rows = [{"Kalem": r.get("label_tr", r.get("label", "")), "Tutar (TL)": fmt_tl(r.get("amount", ZERO))} for r in inc.rows]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 15. ÖZKAYNAK DEĞİŞİM TABLOSU
# ---------------------------------------------------------------------------
def render_equity_changes(sf, cid: int, pid: int) -> None:
    st.subheader("Özkaynak Değişim Tablosu (Statement of Changes in Equity)")
    soce = FinancialReportingService(sf).get_equity_changes(cid, pid)
    rows = []
    for k, cols in soce.rows.items():
        row = {"Kalem": k}
        for ck, cv in cols.items():
            row[ck] = fmt_tl(cv)
        rows.append(row)
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)


# ---------------------------------------------------------------------------
# 16. KDV RAPORU
# ---------------------------------------------------------------------------
def render_vat_report(sf, cid: int, pid: int) -> None:
    st.subheader("KDV Özeti ve Mahsuplaşma Raporu (191 / 391 / 190 / 360)")
    vat = VATService(sf).get_vat_report(cid, pid)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("İndirilecek KDV (191)", fmt_tl(vat.net_input_vat))
    c2.metric("Hesaplanan KDV (391)", fmt_tl(vat.net_output_vat))
    c3.metric("Devreden KDV (190)", fmt_tl(vat.vat_carried_forward_190))
    c4.metric("Ödenecek KDV (360)", fmt_tl(vat.vat_payable_360))
    st.info("Not: KDV oranları (%0, %1, %10, %20) şirket ayarlarından yönetilir; dönem sonu mahsuplaşması B2 aşamasında otomatik hesaplanır.")


# ---------------------------------------------------------------------------
# 17. İÇ KONTROL MEKANİZMALARI
# ---------------------------------------------------------------------------
def render_internal_controls(sf, cid: int, pid: int) -> None:
    st.subheader("İç Kontrol ve Mutabakat Merkezi (E01–E20)")
    rec = ReconciliationService(sf).run_reconciliation(cid, pid)
    if rec.all_passed:
        st.success("Tüm muhasebe ve alt defter mutabakat kontrolleri BAŞARILI (0 fark).")
    else:
        st.warning("Bazı mutabakat kontrollerinde uyarı tespit edildi.")

    df = pd.DataFrame(
        [
            {
                "Kod": c.get("control_id", c.get("id", "")),
                "Kontrol": c.get("name", c.get("description", "")),
                "Beklenen": str(c.get("expected", "")),
                "Gerçekleşen": str(c.get("actual", "")),
                "Fark": str(c.get("difference", c.get("diff", ""))),
                "Durum": c.get("status", "PASS" if c.get("passed") else "FAIL"),
            }
            for c in rec.controls
        ]
    )
    st.dataframe(df, width="stretch", hide_index=True)

    st.markdown("#### Canlı Hata Engelleme Testleri (Red Team Demo)")
    col1, col2, col3 = st.columns(3)
    if col1.button("🧪 Dengesiz Fiş Dene (E04)"):
        try:
            TransactionService(sf).post_manual_voucher(
                company_id=cid, period_id=pid, voucher_date=date(2026, 12, 28),
                phase="REG", voucher_type="EXPENSE", description="Dengesiz test",
                lines=[ManualLineInput(1, "770", Decimal("100.00"), ZERO), ManualLineInput(2, "100", ZERO, Decimal("90.00"))],
            )
        except AccountingServiceError as exc:
            st.success(f"Sistem hatayı başarıyla engelledi! Kod: **{exc.error_code}** — {exc}")

    if col2.button("🧪 Stoktan Fazla Satış Dene (E13)"):
        try:
            TransactionService(sf).post_sale(
                company_id=cid, period_id=pid, txn_date=date(2026, 12, 28), customer_code="C001", payment_method="CASH",
                items=[CommercialItemInput("P001", Decimal("999999"), Decimal("50.00"))],
            )
        except AccountingServiceError as exc:
            st.success(f"Sistem negatif stoku başarıyla engelledi! Kod: **{exc.error_code}** — {exc}")

    if col3.button("🧪 Sistem Hesabına Manuel Kayıt Dene (E02)"):
        try:
            TransactionService(sf).post_manual_voucher(
                company_id=cid, period_id=pid, voucher_date=date(2026, 12, 28),
                phase="REG", voucher_type="ADJUSTMENT", description="590 manuel kayıt",
                lines=[ManualLineInput(1, "100", Decimal("100.00"), ZERO), ManualLineInput(2, "590", ZERO, Decimal("100.00"))],
            )
        except AccountingServiceError as exc:
            st.success(f"Sistem yetkisiz 590 kaydını başarıyla engelledi! Kod: **{exc.error_code}** — {exc}")


# ---------------------------------------------------------------------------
# 18. PDF VE EXCEL RAPOR İNDİRME
# ---------------------------------------------------------------------------
def render_exports(sf, cid: int, pid: int) -> None:
    st.subheader("PDF, Excel (XLSX) ve CSV Rapor İndirme")
    report_options = {
        "balance_sheet": "Bilanço (Balance Sheet)",
        "income_statement": "Gelir Tablosu (Income Statement)",
        "trial_balance": "Mizan (Trial Balance)",
        "general_journal": "Yevmiye Defteri (General Journal)",
        "equity_changes": "Özkaynak Değişim Tablosu",
        "inventory_valuation": "Stok Değerleme Raporu",
        "party_statements": "Cari Hesap Ekstreleri",
        "vat_report": "KDV Raporu",
        "fixed_assets": "Duran Varlık ve Amortisman Raporu",
        "reconciliations": "İç Kontrol ve Mutabakat Raporu",
    }
    rkey = st.selectbox("İndirilecek Raporu Seçin", options=list(report_options.keys()), format_func=lambda k: report_options[k])

    analytics = AnalyticsReportingService(sf)
    exporter = ReportExportService(sf)
    payload = analytics.build_export_payload(cid, pid, rkey)

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        pdf_file = td_path / f"Akademi_Kirtasiye_{rkey}.pdf"
        xlsx_file = td_path / f"Akademi_Kirtasiye_{rkey}.xlsx"
        csv_file = td_path / f"Akademi_Kirtasiye_{rkey}.csv"

        exporter.export_pdf(payload, pdf_file, lang="tr", orientation="landscape" if rkey == "general_journal" else "portrait")
        exporter.export_excel(payload, xlsx_file, lang="tr")
        exporter.export_csv(payload, csv_file, lang="tr")

        c1, c2, c3 = st.columns(3)
        c1.download_button("📄 PDF İndir", data=pdf_file.read_bytes(), file_name=pdf_file.name, mime="application/pdf", width="stretch")
        c2.download_button("📊 Excel (XLSX) İndir", data=xlsx_file.read_bytes(), file_name=xlsx_file.name, mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")
        c3.download_button("📑 CSV İndir", data=csv_file.read_bytes(), file_name=csv_file.name, mime="text/csv", width="stretch")


if __name__ == "__main__":
    main()
