"""Pure-Python accounting domain models and DomainConfig (zero YAML/SQLAlchemy/PySide6).

Adapted from Release v1.0.1 src/ais_builder/model.py with embedded MSUGT FS lines
and direct AccountingContext adapter support.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from akademi_ais.core.money import dec

ACCOUNT_TYPES = {
    "ASSET", "CONTRA_ASSET", "LIABILITY", "CONTRA_LIABILITY", "EQUITY",
    "CONTRA_EQUITY", "REVENUE", "CONTRA_REVENUE", "EXPENSE", "CLOSING",
    "COST_7A", "REFLECTION_7A",
}
STATEMENTS = {"BS", "IS", "CLOSING", "COST"}
PARTY_TYPES = {"CUSTOMER", "SUPPLIER"}
PHASES = {
    "OPN": "Opening",
    "REG": "Regular transaction",
    "ADJ": "Period-end adjustment",
    "CLP": "Income statement closing",
    "CLB": "Balance sheet closing",
}
VOUCHER_TYPES = [
    "OPENING", "PURCHASE", "SALE", "COLLECTION", "PAYMENT", "PURCHASE_RETURN",
    "SALES_RETURN", "EXPENSE", "PAYROLL", "FIXED_ASSET", "DEPRECIATION",
    "ACCRUAL", "VAT_CLEARING", "REFLECTION", "TAX_PROVISION", "CLOSING_PL",
    "CLOSING_BS", "TRANSFER", "OTHER",
]


@dataclass(frozen=True)
class Account:
    code: str
    name_tr: str
    name_en: str
    klass: int
    type: str
    normal: str
    statement: str
    fs_line: str
    party: str | None = None
    product: bool = False
    postable: bool = True
    reflects_to: str | None = None
    system_only: bool = False
    active: bool = True


@dataclass(frozen=True)
class FsLine:
    code: str
    side: str
    order: int
    name_tr: str
    name_en: str


@dataclass(frozen=True)
class Party:
    code: str
    type: str
    name: str
    tax_id: str = ""
    city: str = ""


@dataclass(frozen=True)
class Product:
    code: str
    name_en: str
    name_tr: str
    unit: str
    list_price: Decimal
    vat_rate: Decimal


@dataclass(frozen=True)
class FixedAsset:
    code: str
    name_en: str
    name_tr: str
    asset_account: str
    contra_account: str
    expense_account: str
    cost: Decimal
    acquisition_date: date
    useful_life_years: int
    method: str = "STRAIGHT_LINE"


@dataclass
class VoucherLine:
    voucher_no: str
    line_no: int
    account_code: str
    debit: Decimal = Decimal("0")
    credit: Decimal = Decimal("0")
    party_code: str | None = None
    product_code: str | None = None
    quantity: Decimal | None = None
    vat_rate: Decimal | None = None
    description: str = ""
    ref_voucher_no: str | None = None


@dataclass
class Voucher:
    voucher_no: str
    voucher_date: date
    phase: str
    voucher_type: str
    description: str
    document_ref: str = ""
    lines: list[VoucherLine] = field(default_factory=list)
    transaction_id: str = ""


@dataclass
class Posting:
    """A line that reaches the books (user line, auto-COGS line or system line)."""

    voucher_no: str
    line_ref: str
    account: str
    debit: Decimal
    credit: Decimal
    source: str          # MANUAL | COGS | SYSTEM
    phase: str
    stage: int           # 0 manual/COGS, 1..5 system stage
    description: str = ""
    date: date | None = None
    party: str | None = None
    document: str = ""


# Embedded MSUGT/TDHP financial statement line definitions (zero runtime YAML dependency)
DEFAULT_FS_LINES: dict[str, FsLine] = {
    f.code: f
    for f in (
        FsLine("BS.I.A", "ASSET", 10, "I. Dönen Varlıklar / A. Hazır Değerler", "I. Current Assets / A. Cash and Cash Equivalents"),
        FsLine("BS.I.C", "ASSET", 20, "C. Ticari Alacaklar", "C. Trade Receivables"),
        FsLine("BS.I.E", "ASSET", 30, "E. Stoklar", "E. Inventories"),
        FsLine("BS.I.G", "ASSET", 40, "G. Gelecek Aylara Ait Giderler ve Gelir Tahakkukları", "G. Prepaid Expenses and Accrued Income"),
        FsLine("BS.I.H", "ASSET", 50, "H. Diğer Dönen Varlıklar", "H. Other Current Assets"),
        FsLine("BS.II.D", "ASSET", 60, "II. Duran Varlıklar / D. Maddi Duran Varlıklar", "II. Non-current Assets / D. Property, Plant and Equipment"),
        FsLine("BS.III.B", "LIAB_EQ", 110, "III. Kısa Vadeli Yabancı Kaynaklar / B. Ticari Borçlar", "III. Short-term Liabilities / B. Trade Payables"),
        FsLine("BS.III.C", "LIAB_EQ", 120, "C. Diğer Borçlar", "C. Other Payables"),
        FsLine("BS.III.D", "LIAB_EQ", 130, "D. Alınan Avanslar", "D. Advances Received"),
        FsLine("BS.III.F", "LIAB_EQ", 140, "F. Ödenecek Vergi ve Diğer Yükümlülükler", "F. Taxes and Other Liabilities Payable"),
        FsLine("BS.III.G", "LIAB_EQ", 150, "G. Borç ve Gider Karşılıkları", "G. Provisions for Liabilities and Expenses"),
        FsLine("BS.III.H", "LIAB_EQ", 160, "H. Gelecek Aylara Ait Gelirler ve Gider Tahakkukları", "H. Deferred Income and Accrued Expenses"),
        FsLine("BS.III.I", "LIAB_EQ", 170, "I. Diğer Kısa Vadeli Yabancı Kaynaklar", "I. Other Short-term Liabilities"),
        FsLine("BS.V.A", "LIAB_EQ", 210, "V. Özkaynaklar / A. Ödenmiş Sermaye", "V. Equity / A. Paid-in Capital"),
        FsLine("BS.V.F", "LIAB_EQ", 220, "F. Dönem Net Kârı (Zararı)", "F. Net Profit (Loss) for the Period"),
        FsLine("IS.A", "IS", 310, "A. Brüt Satışlar", "A. Gross Sales"),
        FsLine("IS.B", "IS", 320, "B. Satış İndirimleri (-)", "B. Sales Deductions (-)"),
        FsLine("IS.D", "IS", 340, "D. Satışların Maliyeti (-)", "D. Cost of Sales (-)"),
        FsLine("IS.E", "IS", 360, "E. Faaliyet Giderleri (-)", "E. Operating Expenses (-)"),
        FsLine("IS.F", "IS", 380, "F. Diğer Faaliyetlerden Olağan Gelir ve Kârlar", "F. Other Ordinary Income and Gains"),
        FsLine("IS.G", "IS", 390, "G. Diğer Faaliyetlerden Olağan Gider ve Zararlar (-)", "G. Other Ordinary Expenses and Losses (-)"),
        FsLine("IS.H", "IS", 400, "H. Finansman Giderleri (-)", "H. Financing Expenses (-)"),
        FsLine("IS.K", "IS", 440, "K. Dönem Kârı Vergi ve Diğer Yasal Yükümlülük Karşılıkları (-)", "K. Tax Provision on Period Profit (-)"),
        FsLine("CLOSING", "NONE", 900, "Kapanış Hesapları (raporlanmaz)", "Closing accounts (not reported)"),
        FsLine("COST", "NONE", 910, "7/A Maliyet ve Yansıtma Hesapları (dönem sonunda sıfır)", "7/A cost & reflection accounts (zero after reflection)"),
    )
}


@dataclass
class DomainConfig:
    """Pure-Python runtime configuration feeding the domain accounting engine."""

    company_name: str
    company_name_en: str
    currency: str
    period_start: date
    period_end: date
    period_code: str
    fiscal_year: int
    accounts: dict[str, Account]
    parties: dict[str, Party]
    products: dict[str, Product]
    fixed_assets: dict[str, FixedAsset]
    vat_rates: tuple[Decimal, ...] = (Decimal("0.00"), Decimal("0.01"), Decimal("0.10"), Decimal("0.20"))
    corporate_tax_rate: Decimal = Decimal("0.25")
    full_year_depreciation: bool = True
    amount_tolerance: Decimal = Decimal("0.005")
    vat_tolerance: Decimal = Decimal("0.01")
    vat_accounts: dict[str, str] = field(
        default_factory=lambda: {"input": "191", "output": "391", "payable": "360", "carried_forward": "190"}
    )
    period_lock_status: str = "OPEN"
    period_lock_register: list[dict[str, str]] = field(default_factory=list)
    fs_lines: dict[str, FsLine] = field(default_factory=lambda: dict(DEFAULT_FS_LINES))

    @property
    def raw(self) -> dict[str, Any]:
        """Compatibility mapping for reused v1.0.1 domain algorithms."""
        return {
            "period": {"start": self.period_start, "end": self.period_end, "fiscal_year": self.fiscal_year},
            "tax": {
                "vat_rates": list(self.vat_rates),
                "corporate_tax_rate": self.corporate_tax_rate,
                "vat_accounts": dict(self.vat_accounts),
            },
            "depreciation": {"full_year_in_acquisition_year": self.full_year_depreciation},
            "controls": {"amount_tolerance": self.amount_tolerance, "vat_tolerance": self.vat_tolerance},
            "period_lock": {"status": self.period_lock_status, "register": list(self.period_lock_register)},
        }

    @classmethod
    def from_accounting_context(
        cls,
        ctx: Any,
        *,
        period_lock_register: list[dict[str, str]] | None = None,
    ) -> tuple[DomainConfig, list[Voucher], list[VoucherLine]]:
        """Convert a database-loaded AccountingContext DTO into (DomainConfig, vouchers, lines)."""
        settings = ctx.settings or {}
        accounts = {
            code: Account(
                code=a.code,
                name_tr=a.name_tr,
                name_en=a.name_en,
                klass=a.account_class,
                type=a.account_type,
                normal=a.normal_balance,
                statement=a.statement,
                fs_line=a.fs_line,
                party=a.party_required,
                product=a.product_required,
                postable=a.postable,
                reflects_to=a.reflects_to_code,
                system_only=a.system_only,
                active=a.is_active,
            )
            for code, a in ctx.accounts.items()
        }
        parties = {
            code: Party(code=p.code, type=p.party_type, name=p.name, tax_id=p.tax_id, city=p.city)
            for code, p in ctx.parties.items()
        }
        products = {
            code: Product(
                code=pr.code,
                name_en=pr.name_en,
                name_tr=pr.name_tr,
                unit=pr.unit,
                list_price=pr.list_price,
                vat_rate=pr.vat_rate,
            )
            for code, pr in ctx.products.items()
        }
        fixed_assets = {
            code: FixedAsset(
                code=fa.code,
                name_en=fa.name_en,
                name_tr=fa.name_tr,
                asset_account=fa.asset_account,
                contra_account=fa.contra_account,
                expense_account=fa.expense_account,
                cost=fa.cost,
                acquisition_date=fa.acquisition_date,
                useful_life_years=fa.useful_life_years,
                method=fa.method,
            )
            for code, fa in ctx.fixed_assets.items()
        }
        cfg = cls(
            company_name=ctx.company.legal_name,
            company_name_en=ctx.company.legal_name_en,
            currency=ctx.company.currency,
            period_start=ctx.period.start_date,
            period_end=ctx.period.end_date,
            period_code=ctx.period.code,
            fiscal_year=ctx.period.fiscal_year,
            accounts=accounts,
            parties=parties,
            products=products,
            fixed_assets=fixed_assets,
            vat_rates=tuple(dec(r) for r in ctx.vat_rates),
            corporate_tax_rate=dec(settings.get("corporate_tax_rate", "0.25")),
            full_year_depreciation=str(settings.get("depreciation_full_year", "true")).lower() != "false",
            amount_tolerance=dec(settings.get("amount_tolerance", "0.005")),
            vat_tolerance=dec(settings.get("vat_tolerance", "0.01")),
            period_lock_status=ctx.period.status,
            period_lock_register=list(period_lock_register or []),
        )

        vouchers: list[Voucher] = []
        lines: list[VoucherLine] = []
        for v in ctx.vouchers:
            # Draft / Invalid vouchers never enter posted financial reports.
            # REVERSED originals MUST remain in the ledger so their equal-and-opposite
            # POSTED reversal voucher nets to exact 0.00 TRY (preventing double-reversal).
            if v.status in ("DRAFT", "INVALID"):
                continue
            dv = Voucher(
                voucher_no=v.voucher_no,
                voucher_date=v.voucher_date,
                phase=v.phase,
                voucher_type=v.voucher_type,
                description=v.description,
                document_ref=v.document_ref,
            )
            vouchers.append(dv)
            # Only feed MANUAL input lines; COGS and SYSTEM lines are regenerated deterministically
            if v.source == "USER":
                for ln in v.lines:
                    if ln.line_source != "MANUAL":
                        continue
                    dl = VoucherLine(
                        voucher_no=v.voucher_no,
                        line_no=ln.line_no,
                        account_code=ln.account_code,
                        debit=ln.debit,
                        credit=ln.credit,
                        party_code=ln.party_code,
                        product_code=ln.product_code,
                        quantity=ln.quantity,
                        vat_rate=ln.vat_rate,
                        description=ln.description,
                        ref_voucher_no=ln.ref_voucher_no,
                    )
                    dv.lines.append(dl)
                    lines.append(dl)
        return cfg, vouchers, lines
