"""Idempotent YAML-to-SQLite data seeder for Empty Company and Akademi Demo Company.

Reads the read-only v1.0.1 YAML sources (config/project.yaml, config/chart_of_accounts.yaml,
config/master_data.yaml, data/transactions.yaml) and migrates them atomically via UnitOfWork.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
from typing import Any

import yaml

from akademi_ais.core.money import quantize_money, quantize_qty, quantize_rate
from akademi_ais.database.unit_of_work import UnitOfWork
from akademi_ais.models import (
    Account,
    AccountingPeriod,
    Company,
    Customer,
    DepreciationRecord,
    FixedAsset,
    Product,
    ProductCategory,
    Supplier,
    Transaction,
    TransactionItem,
    VATRate,
    Voucher,
    VoucherLine,
)

DEFAULT_CATEGORIES = (
    ("CAT-WRIT", "Writing Instruments"),
    ("CAT-PAPER", "Paper & Notebooks"),
    ("CAT-OFFICE", "Office & School Bags"),
)

PRODUCT_CATEGORY_MAP = {
    "P001": "CAT-WRIT",
    "P003": "CAT-WRIT",
    "P006": "CAT-WRIT",
    "P008": "CAT-WRIT",
    "P002": "CAT-PAPER",
    "P004": "CAT-PAPER",
    "P005": "CAT-OFFICE",
    "P007": "CAT-OFFICE",
}

VAT_RATE_META = {
    Decimal("0.0000"): ("VAT0", "Exempt / 0% VAT"),
    Decimal("0.0100"): ("VAT1", "Reduced 1% VAT (Network drinking water)"),
    Decimal("0.1000"): ("VAT10", "Reduced 10% VAT (School stationery KDV II B/14)"),
    Decimal("0.2000"): ("VAT20", "Standard 20% VAT (General rate)"),
}

SYSTEM_STAGE_MAP = {
    "SYS1": 1,
    "SYS2": 2,
    "SYS3": 3,
    "SYS4": 4,
    "SYS5": 5,
}


class MigrationError(ValueError):
    """Raised when source YAML data is missing, malformed, or fails validation."""


class SeedConflictError(MigrationError):
    """Raised when re-seeding encounters conflicting existing data."""


@dataclass(slots=True)
class SeedReport:
    mode: str  # EMPTY_COMPANY | DEMO_COMPANY
    status: str  # SEEDED | ALREADY_SEEDED
    company_id: int
    period_id: int
    counts: dict[str, int] = field(default_factory=dict)
    total_input_debit: Decimal = Decimal("0.00")
    total_input_credit: Decimal = Decimal("0.00")
    warnings: list[str] = field(default_factory=list)


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise MigrationError(f"Required YAML source file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise MigrationError(f"Invalid YAML syntax in {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise MigrationError(f"Expected YAML mapping at top level of {path.name}")
    return data


def _parse_date(value: Any, field_name: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise MigrationError(f"Invalid ISO date for {field_name}: {value!r}") from exc
    raise MigrationError(f"Invalid date type for {field_name}: {value!r}")


def _to_decimal(value: Any, field_name: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise MigrationError(f"Invalid numeric value for {field_name}: {value!r}")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise MigrationError(f"Non-numeric value for {field_name}: {value!r}") from exc
    if not dec.is_finite():
        raise MigrationError(f"Non-finite value for {field_name}: {value!r}")
    return dec


def _resolve_amount(
    raw: Any,
    *,
    capital_cfg: dict[str, Any],
    depreciation_map: dict[str, Decimal],
    field_name: str,
) -> Decimal:
    if raw is None:
        return Decimal("0.00")
    if isinstance(raw, str):
        if raw == "{capital_total}":
            return quantize_money(_to_decimal(capital_cfg["total"], "capital.total"))
        if raw == "{capital_cash}":
            return quantize_money(_to_decimal(capital_cfg["paid_in"]["cash_100"], "capital.paid_in.cash_100"))
        if raw == "{capital_bank}":
            return quantize_money(_to_decimal(capital_cfg["paid_in"]["bank_102"], "capital.paid_in.bank_102"))
        if raw.startswith("{depreciation:") and raw.endswith("}"):
            fa_code = raw[len("{depreciation:") : -1]
            if fa_code not in depreciation_map:
                raise MigrationError(f"Unknown fixed asset placeholder: {raw}")
            return depreciation_map[fa_code]
    return quantize_money(_to_decimal(raw, field_name))


def default_v1_source_root() -> Path:
    """Resolve the read-only v1.0.1 project root containing config/ and data/."""
    # akademi-ais-desktop/src/akademi_ais/import_export/yaml_seeder.py -> parent of akademi-ais-desktop
    return Path(__file__).resolve().parents[4]


class YamlDemoSeeder:
    """Seeds either an Empty Company or the full Akademi Kırtasiye Demo Company."""

    def __init__(self, source_root: Path | None = None) -> None:
        self.source_root = source_root or default_v1_source_root()

    def _seed_vat_rates_and_coa(
        self,
        uow: UnitOfWork,
        company_id: int,
        coa_data: dict[str, Any],
        vat_rates_list: list[Any],
        default_vat: Decimal,
    ) -> tuple[dict[Decimal, VATRate], dict[str, Account]]:
        vat_map: dict[Decimal, VATRate] = {}
        for raw_rate in vat_rates_list:
            rate_dec = quantize_rate(_to_decimal(raw_rate, "vat_rate"))
            code, desc = VAT_RATE_META.get(rate_dec, (f"VAT{int(rate_dec * 100)}", f"VAT {rate_dec * 100:.0f}%"))
            vr = uow.vat_rates.add(
                VATRate(
                    company_id=company_id,
                    code=code,
                    rate=rate_dec,
                    description=desc,
                    is_default=(rate_dec == default_vat),
                    is_active=True,
                )
            )
            vat_map[rate_dec] = vr

        accounts_raw = coa_data.get("accounts")
        if not isinstance(accounts_raw, list) or not accounts_raw:
            raise MigrationError("chart_of_accounts.yaml must define a non-empty 'accounts' list")

        account_map: dict[str, Account] = {}
        pending_reflections: list[tuple[Account, str]] = []
        for item in accounts_raw:
            code = str(item.get("code", "")).strip()
            if not code:
                raise MigrationError("Account entry missing 'code'")
            if code in account_map:
                raise MigrationError(f"Duplicate account code in YAML: {code}")
            acc = uow.accounts.add(
                Account(
                    company_id=company_id,
                    code=code,
                    name_tr=str(item["name_tr"]),
                    name_en=str(item["name_en"]),
                    account_class=int(item["class"]),
                    account_type=str(item["type"]),
                    normal_balance=str(item["normal"]),
                    statement=str(item["statement"]),
                    fs_line=str(item["fs_line"]),
                    party_required=item.get("party"),
                    product_required=bool(item.get("product", False)),
                    postable=bool(item.get("postable", True)),
                    system_only=bool(item.get("system_only", False)),
                    is_active=True,
                )
            )
            account_map[code] = acc
            if item.get("reflects_to"):
                pending_reflections.append((acc, str(item["reflects_to"])))

        for acc, target_code in pending_reflections:
            if target_code not in account_map:
                raise MigrationError(f"Account {acc.code} reflects_to unknown account {target_code}")
            acc.reflects_to_id = account_map[target_code].id
        uow.session.flush()
        return vat_map, account_map

    def seed_empty_company(
        self,
        uow: UnitOfWork,
        *,
        legal_name: str,
        legal_name_en: str = "",
        period_code: str = "2026-12",
        fiscal_year: int = 2026,
        start_date: date = date(2026, 12, 1),
        end_date: date = date(2026, 12, 31),
    ) -> SeedReport:
        """Create a clean, non-demo company with standard TDHP COA, VAT rates, and 1 open period."""
        existing = uow.companies.get_by_legal_name(legal_name)
        if existing is not None:
            raise SeedConflictError(f"Company '{legal_name}' already exists (id={existing.id}).")

        coa_data = _load_yaml(self.source_root / "config" / "chart_of_accounts.yaml")
        company = uow.companies.add(
            Company(
                legal_name=legal_name,
                legal_name_en=legal_name_en or legal_name,
                company_type="Limited Company",
                sector="General Trading",
                address="Ankara, Türkiye",
                currency="TRY",
                expense_option="7/A",
                inventory_method="MWA",
                is_demo=False,
            )
        )
        period = uow.periods.add(
            AccountingPeriod(
                company_id=company.id,
                code=period_code,
                fiscal_year=fiscal_year,
                start_date=start_date,
                end_date=end_date,
                status="OPEN",
            )
        )
        vat_map, account_map = self._seed_vat_rates_and_coa(
            uow,
            company.id,
            coa_data,
            [0.00, 0.01, 0.10, 0.20],
            Decimal("0.2000"),
        )
        for cat_code, cat_name in DEFAULT_CATEGORIES:
            uow.product_categories.add(
                ProductCategory(company_id=company.id, code=cat_code, name=cat_name, is_active=True)
            )
        uow.settings.upsert(company.id, "corporate_tax_rate", "0.25", "decimal")
        uow.settings.upsert(company.id, "default_vat_rate", "0.20", "decimal")
        uow.settings.upsert(company.id, "depreciation_full_year", "true", "bool")
        uow.audit_logs.record(
            company_id=company.id,
            action="SEED_EMPTY_COMPANY",
            entity_type="Company",
            entity_id=str(company.id),
            summary=f"Created clean company '{legal_name}' with {len(account_map)} TDHP accounts.",
        )
        return SeedReport(
            mode="EMPTY_COMPANY",
            status="SEEDED",
            company_id=company.id,
            period_id=period.id,
            counts={
                "companies": 1,
                "accounting_periods": 1,
                "vat_rates": len(vat_map),
                "accounts": len(account_map),
                "product_categories": len(DEFAULT_CATEGORIES),
                "customers": 0,
                "suppliers": 0,
                "products": 0,
                "fixed_assets": 0,
                "transactions": 0,
                "vouchers": 0,
                "voucher_lines": 0,
            },
        )

    def seed_demo_company(self, uow: UnitOfWork) -> SeedReport:
        """Idempotently migrate Akademi Kırtasiye Ltd. Şti. v1.0.1 YAML dataset into SQLite."""
        proj_data = _load_yaml(self.source_root / "config" / "project.yaml")
        coa_data = _load_yaml(self.source_root / "config" / "chart_of_accounts.yaml")
        master_data = _load_yaml(self.source_root / "config" / "master_data.yaml")
        txn_data = _load_yaml(self.source_root / "data" / "transactions.yaml")

        comp_cfg = proj_data.get("company") or {}
        period_cfg = proj_data.get("period") or {}
        capital_cfg = proj_data.get("capital") or {}
        tax_cfg = proj_data.get("tax") or {}
        depr_cfg = proj_data.get("depreciation") or {}

        legal_name = str(comp_cfg.get("legal_name", "")).strip()
        if not legal_name:
            raise MigrationError("project.yaml missing company.legal_name")

        start_dt = _parse_date(period_cfg.get("start"), "period.start")
        end_dt = _parse_date(period_cfg.get("end"), "period.end")
        fiscal_year = int(period_cfg.get("fiscal_year", start_dt.year))
        period_code = f"{start_dt.year}-{start_dt.month:02d}"

        # Compute deterministic depreciation amounts from fixed_assets YAML
        depreciation_map: dict[str, Decimal] = {}
        full_year_policy = bool(depr_cfg.get("full_year_in_acquisition_year", True))
        for fa in master_data.get("fixed_assets", []):
            cost_dec = quantize_money(_to_decimal(fa["cost"], f"fixed_asset.{fa['code']}.cost"))
            life = int(fa["useful_life_years"])
            if life <= 0:
                raise MigrationError(f"Fixed asset {fa['code']} useful_life_years must be > 0")
            annual = quantize_money(cost_dec / Decimal(life))
            depreciation_map[str(fa["code"])] = annual if full_year_policy else quantize_money(annual / Decimal(12))

        # Check idempotency / conflict if company already exists
        existing_company = uow.companies.get_by_legal_name(legal_name)
        if existing_company is not None:
            return self._verify_existing_demo_idempotency(
                uow, existing_company, period_code, coa_data, master_data, txn_data, capital_cfg, depreciation_map
            )

        company = uow.companies.add(
            Company(
                legal_name=legal_name,
                legal_name_en=str(comp_cfg.get("legal_name_en", "")),
                company_type=str(comp_cfg.get("company_type", "Limited Company")),
                sector=str(comp_cfg.get("sector", "Stationery Retail and Wholesale")),
                address="Ankara, Türkiye",
                currency=str(comp_cfg.get("currency", "TRY")),
                expense_option=str(comp_cfg.get("expense_option", "7/A")),
                inventory_method="MWA",
                is_demo=True,
            )
        )
        period = uow.periods.add(
            AccountingPeriod(
                company_id=company.id,
                code=period_code,
                fiscal_year=fiscal_year,
                start_date=start_dt,
                end_date=end_dt,
                status="OPEN",
            )
        )

        default_vat = quantize_rate(_to_decimal(tax_cfg.get("default_vat_rate", "0.20"), "tax.default_vat_rate"))
        vat_map, account_map = self._seed_vat_rates_and_coa(
            uow,
            company.id,
            coa_data,
            list(tax_cfg.get("vat_rates", [0.00, 0.01, 0.10, 0.20])),
            default_vat,
        )

        # Product categories
        cat_map: dict[str, ProductCategory] = {}
        for cat_code, cat_name in DEFAULT_CATEGORIES:
            cat_map[cat_code] = uow.product_categories.add(
                ProductCategory(company_id=company.id, code=cat_code, name=cat_name, is_active=True)
            )

        # Parties (Customers & Suppliers)
        cust_map: dict[str, Customer] = {}
        supp_map: dict[str, Supplier] = {}
        for party in master_data.get("parties", []):
            pcode = str(party["code"]).strip()
            ptype = str(party["type"]).strip().upper()
            if ptype == "CUSTOMER":
                cust_map[pcode] = uow.customers.add(
                    Customer(
                        company_id=company.id,
                        code=pcode,
                        name=str(party["name"]),
                        tax_id=str(party.get("tax_id", "")),
                        city=str(party.get("city", "")),
                        is_active=True,
                    )
                )
            elif ptype == "SUPPLIER":
                supp_map[pcode] = uow.suppliers.add(
                    Supplier(
                        company_id=company.id,
                        code=pcode,
                        name=str(party["name"]),
                        tax_id=str(party.get("tax_id", "")),
                        city=str(party.get("city", "")),
                        is_active=True,
                    )
                )
            else:
                raise MigrationError(f"Unknown party type '{ptype}' for party '{pcode}'")

        # Products
        prod_map: dict[str, Product] = {}
        for prod in master_data.get("products", []):
            pcode = str(prod["code"]).strip()
            vr_dec = quantize_rate(_to_decimal(prod["vat_rate"], f"product.{pcode}.vat_rate"))
            if vr_dec not in vat_map:
                raise MigrationError(f"Product {pcode} references unconfigured VAT rate {vr_dec}")
            cat_code = PRODUCT_CATEGORY_MAP.get(pcode, "CAT-OFFICE")
            prod_map[pcode] = uow.products.add(
                Product(
                    company_id=company.id,
                    category_id=cat_map[cat_code].id,
                    vat_rate_id=vat_map[vr_dec].id,
                    code=pcode,
                    name_en=str(prod["name_en"]),
                    name_tr=str(prod["name_tr"]),
                    unit=str(prod.get("unit", "pcs")),
                    list_price=quantize_money(_to_decimal(prod["list_price"], f"product.{pcode}.list_price")),
                    min_stock_level=Decimal("0.000000"),
                    is_active=True,
                )
            )

        # Fixed Assets
        fa_map: dict[str, FixedAsset] = {}
        for fa in master_data.get("fixed_assets", []):
            fcode = str(fa["code"]).strip()
            for acc_key in ("asset_account", "contra_account", "expense_account"):
                if str(fa[acc_key]) not in account_map:
                    raise MigrationError(f"Fixed asset {fcode} references unknown account {fa[acc_key]}")
            fa_map[fcode] = uow.fixed_assets.add(
                FixedAsset(
                    company_id=company.id,
                    code=fcode,
                    name_en=str(fa["name_en"]),
                    name_tr=str(fa["name_tr"]),
                    asset_account_id=account_map[str(fa["asset_account"])].id,
                    contra_account_id=account_map[str(fa["contra_account"])].id,
                    expense_account_id=account_map[str(fa["expense_account"])].id,
                    cost=quantize_money(_to_decimal(fa["cost"], f"fixed_asset.{fcode}.cost")),
                    acquisition_date=_parse_date(fa["acquisition_date"], f"fixed_asset.{fcode}.acquisition_date"),
                    useful_life_years=int(fa["useful_life_years"]),
                    method=str(fa.get("method", "STRAIGHT_LINE")),
                    status="ACTIVE",
                )
            )

        # Settings
        settings_pairs = [
            ("corporate_tax_rate", str(tax_cfg.get("corporate_tax_rate", "0.25")), "decimal"),
            ("default_vat_rate", str(default_vat), "decimal"),
            ("depreciation_full_year", "true" if full_year_policy else "false", "bool"),
            ("amount_tolerance", str((proj_data.get("controls") or {}).get("amount_tolerance", "0.005")), "decimal"),
            ("vat_tolerance", str((proj_data.get("controls") or {}).get("vat_tolerance", "0.01")), "decimal"),
            ("demo_source_version", "v1.0.1", "str"),
        ]
        for key, val, vtype in settings_pairs:
            uow.settings.upsert(company.id, key, val, vtype)

        # Vouchers & Transactions
        vouchers_raw = txn_data.get("vouchers")
        lines_raw = txn_data.get("lines")
        if not isinstance(vouchers_raw, list) or not isinstance(lines_raw, list):
            raise MigrationError("transactions.yaml must contain 'vouchers' and 'lines' lists")

        lines_by_vno: dict[str, list[dict[str, Any]]] = {}
        for ln in lines_raw:
            vno_key = str(ln.get("v", "")).strip()
            lines_by_vno.setdefault(vno_key, []).append(ln)

        voucher_map: dict[str, Voucher] = {}
        txn_map: dict[str, Transaction] = {}
        txn_item_count = 0
        now_utc = datetime.now(timezone.utc)

        for v_item in vouchers_raw:
            vno = str(v_item["vno"]).strip()
            txn_code = str(v_item["txn"]).strip()
            vdate = _parse_date(v_item["date"], f"voucher.{vno}.date")
            phase = str(v_item["phase"]).strip()
            vtype = str(v_item["type"]).strip()
            desc = str(v_item["desc"]).strip()
            doc = str(v_item.get("doc", "")).strip()
            is_system = txn_code.startswith("SYS")
            source = "SYSTEM" if is_system else "USER"
            calc_stage = SYSTEM_STAGE_MAP.get(txn_code, 0)

            txn_id: int | None = None
            if not is_system:
                # Infer primary customer/supplier from lines if present
                v_lines_raw = lines_by_vno.get(vno, [])
                cust_id = None
                supp_id = None
                for ln in v_lines_raw:
                    p = ln.get("party")
                    if p and str(p) in cust_map and cust_id is None:
                        cust_id = cust_map[str(p)].id
                    elif p and str(p) in supp_map and supp_id is None:
                        supp_id = supp_map[str(p)].id
                txn = uow.transactions.add(
                    Transaction(
                        company_id=company.id,
                        period_id=period.id,
                        txn_no=txn_code,
                        txn_date=vdate,
                        txn_type=vtype,
                        customer_id=cust_id,
                        supplier_id=supp_id,
                        document_ref=doc,
                        description=desc,
                        status="POSTED",
                    )
                )
                txn_map[vno] = txn
                txn_id = txn.id

            voucher = uow.vouchers.add(
                Voucher(
                    company_id=company.id,
                    period_id=period.id,
                    transaction_id=txn_id,
                    voucher_no=vno,
                    voucher_date=vdate,
                    phase=phase,
                    voucher_type=vtype,
                    source=source,
                    calc_stage=calc_stage,
                    document_ref=doc,
                    description=desc,
                    status="POSTED",
                    posted_at=now_utc if not is_system else None,
                )
            )
            voucher_map[vno] = voucher

        # Voucher Lines & Transaction Items
        total_dr = Decimal("0.00")
        total_cr = Decimal("0.00")
        voucher_line_count = 0
        depr_record_count = 0

        for ln in lines_raw:
            vno = str(ln["v"]).strip()
            if vno not in voucher_map:
                raise MigrationError(f"Voucher line references unknown voucher '{vno}'")
            voucher = voucher_map[vno]
            acc_code = str(ln["acc"]).strip()
            if acc_code not in account_map:
                raise MigrationError(f"Voucher {vno} line {ln['ln']} references unknown account '{acc_code}'")

            dr = _resolve_amount(ln.get("dr"), capital_cfg=capital_cfg, depreciation_map=depreciation_map, field_name="dr")
            cr = _resolve_amount(ln.get("cr"), capital_cfg=capital_cfg, depreciation_map=depreciation_map, field_name="cr")
            if dr < 0 or cr < 0 or (dr > 0 and cr > 0) or (dr == 0 and cr == 0):
                raise MigrationError(f"Voucher {vno} line {ln['ln']} has invalid debit/credit ({dr}, {cr})")

            party_code = ln.get("party")
            cust_id = None
            supp_id = None
            if party_code is not None:
                pcode = str(party_code).strip()
                if pcode in cust_map:
                    cust_id = cust_map[pcode].id
                elif pcode in supp_map:
                    supp_id = supp_map[pcode].id
                else:
                    raise MigrationError(f"Voucher {vno} line {ln['ln']} references unknown party '{pcode}'")

            prod_code = ln.get("prod")
            prod_id = None
            if prod_code is not None:
                prcode = str(prod_code).strip()
                if prcode not in prod_map:
                    raise MigrationError(f"Voucher {vno} line {ln['ln']} references unknown product '{prcode}'")
                prod_id = prod_map[prcode].id

            qty = quantize_qty(_to_decimal(ln["qty"], f"{vno}.qty")) if ln.get("qty") is not None else None
            vat_rate = quantize_rate(_to_decimal(ln["vat"], f"{vno}.vat")) if ln.get("vat") is not None else None

            ref_vno = ln.get("ref")
            ref_voucher_id = None
            if ref_vno is not None:
                rv = str(ref_vno).strip()
                if rv not in voucher_map:
                    raise MigrationError(f"Voucher {vno} line {ln['ln']} references unknown ref voucher '{rv}'")
                ref_voucher_id = voucher_map[rv].id

            uow.voucher_lines.add(
                VoucherLine(
                    voucher_id=voucher.id,
                    line_no=int(ln["ln"]),
                    account_id=account_map[acc_code].id,
                    debit=dr,
                    credit=cr,
                    customer_id=cust_id,
                    supplier_id=supp_id,
                    product_id=prod_id,
                    quantity=qty,
                    vat_rate=vat_rate,
                    ref_voucher_id=ref_voucher_id,
                    line_source="MANUAL",
                    description=str(ln["desc"]),
                )
            )
            voucher_line_count += 1
            total_dr += dr
            total_cr += cr

            # Populate normalized TransactionItem for merchandise lines (153, 600, 610)
            if prod_id is not None and qty is not None and vno in txn_map:
                net_amt = dr if dr > 0 else cr
                unit_px = quantize_money(net_amt / qty)
                vr_eff = vat_rate if vat_rate is not None else Decimal("0.0000")
                vat_amt = quantize_money(net_amt * vr_eff)
                uow.transaction_items.add(
                    TransactionItem(
                        transaction_id=txn_map[vno].id,
                        line_no=int(ln["ln"]),
                        product_id=prod_id,
                        quantity=qty,
                        unit_price=unit_px,
                        vat_rate=vr_eff,
                        net_amount=net_amt,
                        vat_amount=vat_amt,
                        gross_amount=quantize_money(net_amt + vat_amt),
                    )
                )
                txn_item_count += 1

        # Verify every seeded user voucher is strictly balanced (DR == CR)
        for vno, voucher in voucher_map.items():
            if voucher.source == "USER":
                v_dr, v_cr = uow.vouchers.get_voucher_totals(voucher.id)
                if v_dr != v_cr:
                    raise MigrationError(f"Unbalanced voucher {vno}: DR={v_dr} != CR={v_cr}")

        # Seed DepreciationRecord for FA001 linked to JV-2026-12-023 if present
        if "FA001" in fa_map and "JV-2026-12-023" in voucher_map:
            uow.depreciation_records.add(
                DepreciationRecord(
                    fixed_asset_id=fa_map["FA001"].id,
                    period_id=period.id,
                    voucher_id=voucher_map["JV-2026-12-023"].id,
                    amount=depreciation_map["FA001"],
                    policy_used="VUK_FULL_YEAR" if full_year_policy else "MONTHLY_PRO_RATA",
                )
            )
            depr_record_count += 1

        uow.audit_logs.record(
            company_id=company.id,
            action="SEED_DEMO_COMPANY",
            entity_type="Company",
            entity_id=str(company.id),
            summary=(
                f"Migrated Akademi Kırtasiye v1.0.1 demo dataset: "
                f"{len(account_map)} accounts, {len(voucher_map)} vouchers, {voucher_line_count} input lines."
            ),
            payload_json=json.dumps({"total_debit": str(total_dr), "total_credit": str(total_cr)}),
        )

        return SeedReport(
            mode="DEMO_COMPANY",
            status="SEEDED",
            company_id=company.id,
            period_id=period.id,
            counts={
                "companies": 1,
                "accounting_periods": 1,
                "vat_rates": len(vat_map),
                "accounts": len(account_map),
                "product_categories": len(cat_map),
                "customers": len(cust_map),
                "suppliers": len(supp_map),
                "products": len(prod_map),
                "fixed_assets": len(fa_map),
                "transactions": len(txn_map),
                "transaction_items": txn_item_count,
                "vouchers": len(voucher_map),
                "voucher_lines": voucher_line_count,
                "depreciation_records": depr_record_count,
                "settings": len(settings_pairs),
            },
            total_input_debit=total_dr,
            total_input_credit=total_cr,
        )

    def _verify_existing_demo_idempotency(
        self,
        uow: UnitOfWork,
        company: Company,
        period_code: str,
        coa_data: dict[str, Any],
        master_data: dict[str, Any],
        txn_data: dict[str, Any],
        capital_cfg: dict[str, Any],
        depreciation_map: dict[str, Decimal],
    ) -> SeedReport:
        """Verify existing demo records match source; raise SeedConflictError on divergence."""
        period = uow.periods.get_by_code(company.id, period_code)
        if period is None:
            raise SeedConflictError(
                f"Company '{company.legal_name}' exists but expected demo period '{period_code}' is missing."
            )

        # Check account count and codes
        existing_accounts = {a.code: a for a in uow.accounts.list_all(company_id=company.id)}
        for item in coa_data.get("accounts", []):
            code = str(item["code"])
            if code not in existing_accounts:
                raise SeedConflictError(f"Existing company missing expected TDHP account '{code}'.")
            if existing_accounts[code].name_tr != str(item["name_tr"]):
                raise SeedConflictError(
                    f"Conflict on account '{code}': DB has '{existing_accounts[code].name_tr}', "
                    f"source YAML has '{item['name_tr']}'."
                )

        # Check vouchers and line totals for conflict detection
        existing_vouchers = {v.voucher_no: v for v in uow.vouchers.list_by_period(period.id)}
        expected_vouchers = txn_data.get("vouchers", [])
        for v_item in expected_vouchers:
            vno = str(v_item["vno"]).strip()
            if vno not in existing_vouchers:
                raise SeedConflictError(f"Existing demo period missing voucher '{vno}'.")
            if existing_vouchers[vno].description != str(v_item["desc"]).strip():
                raise SeedConflictError(
                    f"Conflict on voucher '{vno}': description modified in DB; refusing to overwrite user data."
                )

        expected_dr = Decimal("0.00")
        expected_cr = Decimal("0.00")
        for ln in txn_data.get("lines", []):
            expected_dr += _resolve_amount(
                ln.get("dr"), capital_cfg=capital_cfg, depreciation_map=depreciation_map, field_name="dr"
            )
            expected_cr += _resolve_amount(
                ln.get("cr"), capital_cfg=capital_cfg, depreciation_map=depreciation_map, field_name="cr"
            )

        db_dr = Decimal("0.00")
        db_cr = Decimal("0.00")
        db_line_count = 0
        for v in existing_vouchers.values():
            if v.source == "USER":
                v_dr, v_cr = uow.vouchers.get_voucher_totals(v.id)
                db_dr += v_dr
                db_cr += v_cr
                db_line_count += len(v.lines)

        if db_dr != expected_dr or db_cr != expected_cr:
            raise SeedConflictError(
                f"Conflict on demo voucher totals: DB (DR={db_dr}, CR={db_cr}) != "
                f"YAML (DR={expected_dr}, CR={expected_cr}). Refusing to overwrite."
            )

        return SeedReport(
            mode="DEMO_COMPANY",
            status="ALREADY_SEEDED",
            company_id=company.id,
            period_id=period.id,
            counts={
                "companies": 1,
                "accounting_periods": 1,
                "vat_rates": len(uow.vat_rates.list_all(company_id=company.id)),
                "accounts": len(existing_accounts),
                "customers": len(uow.customers.list_all(company_id=company.id)),
                "suppliers": len(uow.suppliers.list_all(company_id=company.id)),
                "products": len(uow.products.list_all(company_id=company.id)),
                "fixed_assets": len(uow.fixed_assets.list_all(company_id=company.id)),
                "vouchers": len(existing_vouchers),
                "voucher_lines": db_line_count,
            },
            total_input_debit=db_dr,
            total_input_credit=db_cr,
        )
