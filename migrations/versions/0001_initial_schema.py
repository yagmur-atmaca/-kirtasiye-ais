"""Initial 19-table relational schema for Akademi AIS Desktop v2.0.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-18 15:30:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. companies
    op.create_table(
        "companies",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("legal_name", sa.String(length=200), nullable=False),
        sa.Column("legal_name_en", sa.String(length=200), nullable=False),
        sa.Column("company_type", sa.String(length=80), nullable=False),
        sa.Column("sector", sa.String(length=120), nullable=False),
        sa.Column("tax_office", sa.String(length=100), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=True),
        sa.Column("address", sa.String(length=300), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("expense_option", sa.String(length=8), nullable=False),
        sa.Column("inventory_method", sa.String(length=32), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("length(currency) = 3", name=op.f("ck_companies_currency_iso3")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_companies")),
        sa.UniqueConstraint("tax_id", name=op.f("uq_companies_tax_id")),
    )
    op.create_index("ix_companies_legal_name", "companies", ["legal_name"], unique=False)

    # 2. accounting_periods
    op.create_table(
        "accounting_periods",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("fiscal_year", sa.Integer(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("start_date < end_date", name=op.f("ck_accounting_periods_valid_date_range")),
        sa.CheckConstraint("status IN ('OPEN','CLOSED','REOPENED')", name=op.f("ck_accounting_periods_valid_period_status")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_accounting_periods_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounting_periods")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_accounting_periods_company_id")),
    )
    op.create_index("ix_periods_company_dates", "accounting_periods", ["company_id", "start_date", "end_date"], unique=False)

    # 3. vat_rates
    op.create_table(
        "vat_rates",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("rate", sa.Integer(), nullable=False),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("rate >= 0 AND rate <= 10000", name=op.f("ck_vat_rates_valid_vat_rate_range")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_vat_rates_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vat_rates")),
        sa.UniqueConstraint("company_id", "code", name="uq_vat_rates_company_code"),
        sa.UniqueConstraint("company_id", "rate", name="uq_vat_rates_company_rate"),
    )

    # 4. accounts
    op.create_table(
        "accounts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=16), nullable=False),
        sa.Column("name_tr", sa.String(length=160), nullable=False),
        sa.Column("name_en", sa.String(length=160), nullable=False),
        sa.Column("account_class", sa.Integer(), nullable=False),
        sa.Column("account_type", sa.String(length=32), nullable=False),
        sa.Column("normal_balance", sa.String(length=1), nullable=False),
        sa.Column("statement", sa.String(length=16), nullable=False),
        sa.Column("fs_line", sa.String(length=32), nullable=False),
        sa.Column("party_required", sa.String(length=16), nullable=True),
        sa.Column("product_required", sa.Boolean(), nullable=False),
        sa.Column("postable", sa.Boolean(), nullable=False),
        sa.Column("system_only", sa.Boolean(), nullable=False),
        sa.Column("parent_account_id", sa.Integer(), nullable=True),
        sa.Column("reflects_to_id", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.CheckConstraint("account_class BETWEEN 1 AND 7", name=op.f("ck_accounts_valid_tdhp_class")),
        sa.CheckConstraint("normal_balance IN ('D','C','-')", name=op.f("ck_accounts_valid_normal_balance")),
        sa.CheckConstraint("statement IN ('BS','IS','CLOSING','COST')", name=op.f("ck_accounts_valid_statement")),
        sa.CheckConstraint("party_required IS NULL OR party_required IN ('CUSTOMER','SUPPLIER')", name=op.f("ck_accounts_valid_party_req")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_accounts_company_id_companies"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["parent_account_id"], ["accounts.id"], name=op.f("fk_accounts_parent_account_id_accounts"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reflects_to_id"], ["accounts.id"], name=op.f("fk_accounts_reflects_to_id_accounts"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_accounts_company_id")),
    )
    op.create_index("ix_accounts_company_code", "accounts", ["company_id", "code"], unique=False)
    op.create_index("ix_accounts_fs_line", "accounts", ["fs_line"], unique=False)

    # 5. customers
    op.create_table(
        "customers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=False),
        sa.Column("city", sa.String(length=80), nullable=False),
        sa.Column("phone", sa.String(length=40), nullable=False),
        sa.Column("email", sa.String(length=120), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_customers_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customers")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_customers_company_id")),
    )
    op.create_index("ix_customers_company_code", "customers", ["company_id", "code"], unique=False)

    # 6. suppliers
    op.create_table(
        "suppliers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=False),
        sa.Column("city", sa.String(length=80), nullable=False),
        sa.Column("phone", sa.String(length=40), nullable=False),
        sa.Column("email", sa.String(length=120), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_suppliers_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suppliers")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_suppliers_company_id")),
    )
    op.create_index("ix_suppliers_company_code", "suppliers", ["company_id", "code"], unique=False)

    # 7. product_categories
    op.create_table(
        "product_categories",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_product_categories_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_categories")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_product_categories_company_id")),
    )

    # 8. products
    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("vat_rate_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("name_en", sa.String(length=160), nullable=False),
        sa.Column("name_tr", sa.String(length=160), nullable=False),
        sa.Column("unit", sa.String(length=24), nullable=False),
        sa.Column("list_price", sa.Integer(), nullable=False),
        sa.Column("min_stock_level", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("list_price > 0", name=op.f("ck_products_positive_list_price")),
        sa.CheckConstraint("min_stock_level >= 0", name=op.f("ck_products_nonneg_min_stock")),
        sa.ForeignKeyConstraint(["category_id"], ["product_categories.id"], name=op.f("fk_products_category_id_product_categories"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_products_company_id_companies"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["vat_rate_id"], ["vat_rates.id"], name=op.f("fk_products_vat_rate_id_vat_rates"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_products_company_id")),
    )
    op.create_index("ix_products_company_code", "products", ["company_id", "code"], unique=False)

    # 9. fixed_assets
    op.create_table(
        "fixed_assets",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=24), nullable=False),
        sa.Column("name_en", sa.String(length=160), nullable=False),
        sa.Column("name_tr", sa.String(length=160), nullable=False),
        sa.Column("asset_account_id", sa.Integer(), nullable=False),
        sa.Column("contra_account_id", sa.Integer(), nullable=False),
        sa.Column("expense_account_id", sa.Integer(), nullable=False),
        sa.Column("cost", sa.Integer(), nullable=False),
        sa.Column("acquisition_date", sa.Date(), nullable=False),
        sa.Column("useful_life_years", sa.Integer(), nullable=False),
        sa.Column("method", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.CheckConstraint("cost > 0", name=op.f("ck_fixed_assets_positive_asset_cost")),
        sa.CheckConstraint("useful_life_years > 0", name=op.f("ck_fixed_assets_positive_useful_life")),
        sa.CheckConstraint("status IN ('ACTIVE','DISPOSED','FULLY_DEPRECIATED')", name=op.f("ck_fixed_assets_valid_asset_status")),
        sa.ForeignKeyConstraint(["asset_account_id"], ["accounts.id"], name=op.f("fk_fixed_assets_asset_account_id_accounts"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_fixed_assets_company_id_companies"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["contra_account_id"], ["accounts.id"], name=op.f("fk_fixed_assets_contra_account_id_accounts"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["expense_account_id"], ["accounts.id"], name=op.f("fk_fixed_assets_expense_account_id_accounts"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fixed_assets")),
        sa.UniqueConstraint("company_id", "code", name=op.f("uq_fixed_assets_company_id")),
    )

    # 10. transactions
    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("txn_no", sa.String(length=32), nullable=False),
        sa.Column("txn_date", sa.Date(), nullable=False),
        sa.Column("txn_type", sa.String(length=32), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=True),
        sa.Column("supplier_id", sa.Integer(), nullable=True),
        sa.Column("payment_method", sa.String(length=24), nullable=True),
        sa.Column("document_ref", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("ref_transaction_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('DRAFT','POSTED','REVERSED')", name=op.f("ck_transactions_valid_txn_status")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_transactions_company_id_companies"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], name=op.f("fk_transactions_customer_id_customers"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["period_id"], ["accounting_periods.id"], name=op.f("fk_transactions_period_id_accounting_periods"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ref_transaction_id"], ["transactions.id"], name=op.f("fk_transactions_ref_transaction_id_transactions"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_id"], ["suppliers.id"], name=op.f("fk_transactions_supplier_id_suppliers"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transactions")),
        sa.UniqueConstraint("company_id", "txn_no", name=op.f("uq_transactions_company_id")),
    )
    op.create_index("ix_transactions_period_date", "transactions", ["period_id", "txn_date"], unique=False)
    op.create_index("ix_transactions_type", "transactions", ["txn_type"], unique=False)

    # 11. transaction_items
    op.create_table(
        "transaction_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Integer(), nullable=False),
        sa.Column("vat_rate", sa.Integer(), nullable=False),
        sa.Column("net_amount", sa.Integer(), nullable=False),
        sa.Column("vat_amount", sa.Integer(), nullable=False),
        sa.Column("gross_amount", sa.Integer(), nullable=False),
        sa.Column("ref_item_id", sa.Integer(), nullable=True),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_transaction_items_positive_item_qty")),
        sa.CheckConstraint("unit_price >= 0 AND net_amount >= 0 AND vat_amount >= 0 AND gross_amount >= 0", name=op.f("ck_transaction_items_nonneg_item_amounts")),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], name=op.f("fk_transaction_items_product_id_products"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ref_item_id"], ["transaction_items.id"], name=op.f("fk_transaction_items_ref_item_id_transaction_items"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["transaction_id"], ["transactions.id"], name=op.f("fk_transaction_items_transaction_id_transactions"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transaction_items")),
        sa.UniqueConstraint("transaction_id", "line_no", name=op.f("uq_transaction_items_transaction_id")),
    )
    op.create_index("ix_txn_items_product", "transaction_items", ["product_id"], unique=False)

    # 12. vouchers
    op.create_table(
        "vouchers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=True),
        sa.Column("voucher_no", sa.String(length=32), nullable=False),
        sa.Column("voucher_date", sa.Date(), nullable=False),
        sa.Column("phase", sa.String(length=8), nullable=False),
        sa.Column("voucher_type", sa.String(length=32), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("calc_stage", sa.Integer(), nullable=False),
        sa.Column("document_ref", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reversed_voucher_id", sa.Integer(), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("phase IN ('OPN','REG','ADJ','CLP','CLB')", name=op.f("ck_vouchers_valid_voucher_phase")),
        sa.CheckConstraint("source IN ('USER','SYSTEM')", name=op.f("ck_vouchers_valid_voucher_source")),
        sa.CheckConstraint("calc_stage BETWEEN 0 AND 5", name=op.f("ck_vouchers_valid_calc_stage")),
        sa.CheckConstraint("status IN ('DRAFT','POSTED','INVALID','REVERSED')", name=op.f("ck_vouchers_valid_voucher_status")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_vouchers_company_id_companies"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["period_id"], ["accounting_periods.id"], name=op.f("fk_vouchers_period_id_accounting_periods"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reversed_voucher_id"], ["vouchers.id"], name=op.f("fk_vouchers_reversed_voucher_id_vouchers"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["transaction_id"], ["transactions.id"], name=op.f("fk_vouchers_transaction_id_transactions"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vouchers")),
        sa.UniqueConstraint("company_id", "voucher_no", name=op.f("uq_vouchers_company_id")),
    )
    op.create_index("ix_vouchers_period_date", "vouchers", ["period_id", "voucher_date"], unique=False)
    op.create_index("ix_vouchers_status", "vouchers", ["status"], unique=False)

    # 13. voucher_lines
    op.create_table(
        "voucher_lines",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("voucher_id", sa.Integer(), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.Integer(), nullable=False),
        sa.Column("debit", sa.Integer(), nullable=False),
        sa.Column("credit", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=True),
        sa.Column("supplier_id", sa.Integer(), nullable=True),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("vat_rate", sa.Integer(), nullable=True),
        sa.Column("ref_voucher_id", sa.Integer(), nullable=True),
        sa.Column("line_source", sa.String(length=16), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.CheckConstraint("debit >= 0 AND credit >= 0", name=op.f("ck_voucher_lines_nonneg_dr_cr")),
        sa.CheckConstraint("NOT (debit > 0 AND credit > 0)", name=op.f("ck_voucher_lines_single_sided_line")),
        sa.CheckConstraint("debit > 0 OR credit > 0", name=op.f("ck_voucher_lines_nonzero_line")),
        sa.CheckConstraint("quantity IS NULL OR quantity > 0", name=op.f("ck_voucher_lines_positive_line_qty")),
        sa.CheckConstraint("line_source IN ('MANUAL','COGS','SYSTEM')", name=op.f("ck_voucher_lines_valid_line_source")),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], name=op.f("fk_voucher_lines_account_id_accounts"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], name=op.f("fk_voucher_lines_customer_id_customers"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], name=op.f("fk_voucher_lines_product_id_products"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ref_voucher_id"], ["vouchers.id"], name=op.f("fk_voucher_lines_ref_voucher_id_vouchers"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_id"], ["suppliers.id"], name=op.f("fk_voucher_lines_supplier_id_suppliers"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voucher_id"], ["vouchers.id"], name=op.f("fk_voucher_lines_voucher_id_vouchers"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voucher_lines")),
        sa.UniqueConstraint("voucher_id", "line_no", name=op.f("uq_voucher_lines_voucher_id")),
    )
    op.create_index("ix_vlines_account", "voucher_lines", ["account_id"], unique=False)
    op.create_index("ix_vlines_customer", "voucher_lines", ["customer_id"], unique=False)
    op.create_index("ix_vlines_product", "voucher_lines", ["product_id"], unique=False)
    op.create_index("ix_vlines_supplier", "voucher_lines", ["supplier_id"], unique=False)

    # 14. stock_movements
    op.create_table(
        "stock_movements",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("voucher_line_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("ref_voucher_id", sa.Integer(), nullable=True),
        sa.Column("movement_date", sa.Date(), nullable=False),
        sa.Column("seq_no", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("prev_qty", sa.Integer(), nullable=False),
        sa.Column("prev_value", sa.Integer(), nullable=False),
        sa.Column("prev_avg", sa.Integer(), nullable=False),
        sa.Column("qty_in", sa.Integer(), nullable=False),
        sa.Column("qty_out", sa.Integer(), nullable=False),
        sa.Column("unit_cost", sa.Integer(), nullable=False),
        sa.Column("cogs_amount", sa.Integer(), nullable=False),
        sa.Column("qty_after", sa.Integer(), nullable=False),
        sa.Column("value_after", sa.Integer(), nullable=False),
        sa.Column("avg_after", sa.Integer(), nullable=False),
        sa.CheckConstraint("kind IN ('PURCHASE','PURCHASE_RETURN','SALE','SALES_RETURN')", name=op.f("ck_stock_movements_valid_move_kind")),
        sa.CheckConstraint("qty_in >= 0 AND qty_out >= 0", name=op.f("ck_stock_movements_nonneg_move_qty")),
        sa.CheckConstraint("qty_after >= 0", name=op.f("ck_stock_movements_nonneg_qty_after")),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_stock_movements_company_id_companies"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["period_id"], ["accounting_periods.id"], name=op.f("fk_stock_movements_period_id_accounting_periods"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], name=op.f("fk_stock_movements_product_id_products"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["ref_voucher_id"], ["vouchers.id"], name=op.f("fk_stock_movements_ref_voucher_id_vouchers"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voucher_line_id"], ["voucher_lines.id"], name=op.f("fk_stock_movements_voucher_line_id_voucher_lines"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_movements")),
        sa.UniqueConstraint("voucher_line_id", name=op.f("uq_stock_movements_voucher_line_id")),
    )
    op.create_index("ix_stock_product_date_seq", "stock_movements", ["product_id", "movement_date", "seq_no"], unique=False)

    # 15. depreciation_records
    op.create_table(
        "depreciation_records",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("fixed_asset_id", sa.Integer(), nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("voucher_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Integer(), nullable=False),
        sa.Column("policy_used", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount >= 0", name=op.f("ck_depreciation_records_nonneg_depreciation")),
        sa.ForeignKeyConstraint(["fixed_asset_id"], ["fixed_assets.id"], name=op.f("fk_depreciation_records_fixed_asset_id_fixed_assets"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["period_id"], ["accounting_periods.id"], name=op.f("fk_depreciation_records_period_id_accounting_periods"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voucher_id"], ["vouchers.id"], name=op.f("fk_depreciation_records_voucher_id_vouchers"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_depreciation_records")),
        sa.UniqueConstraint("fixed_asset_id", "period_id", name=op.f("uq_depreciation_records_fixed_asset_id")),
    )

    # 16. period_closings
    op.create_table(
        "period_closings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("closing_stage", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("voucher_id", sa.Integer(), nullable=True),
        sa.Column("voucher_register_json", sa.Text(), nullable=False),
        sa.Column("net_profit", sa.Integer(), nullable=False),
        sa.Column("total_assets", sa.Integer(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notes", sa.String(length=300), nullable=False),
        sa.CheckConstraint("status IN ('ACTIVE','SUPERSEDED')", name=op.f("ck_period_closings_valid_closing_status")),
        sa.CheckConstraint("closing_stage BETWEEN 1 AND 5", name=op.f("ck_period_closings_valid_closing_stage")),
        sa.ForeignKeyConstraint(["period_id"], ["accounting_periods.id"], name=op.f("fk_period_closings_period_id_accounting_periods"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voucher_id"], ["vouchers.id"], name=op.f("fk_period_closings_voucher_id_vouchers"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_period_closings")),
    )
    op.create_index("ix_period_closings_period", "period_closings", ["period_id"], unique=False)

    # 17. validation_results
    op.create_table(
        "validation_results",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("period_id", sa.Integer(), nullable=False),
        sa.Column("voucher_id", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=16), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("message", sa.String(length=400), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("severity IN ('ERROR','WARNING','PASS','FAIL')", name=op.f("ck_validation_results_valid_val_severity")),
        sa.ForeignKeyConstraint(["period_id"], ["accounting_periods.id"], name=op.f("fk_validation_results_period_id_accounting_periods"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["voucher_id"], ["vouchers.id"], name=op.f("fk_validation_results_voucher_id_vouchers"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_validation_results")),
    )
    op.create_index("ix_val_results_period", "validation_results", ["period_id"], unique=False)
    op.create_index("ix_val_results_voucher", "validation_results", ["voucher_id"], unique=False)

    # 18. audit_logs
    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("actor_ref", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.String(length=400), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_audit_logs_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_logs")),
    )
    op.create_index("ix_audit_logs_ts", "audit_logs", ["timestamp"], unique=False)

    # 19. settings
    op.create_table(
        "settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.String(length=400), nullable=False),
        sa.Column("value_type", sa.String(length=24), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["company_id"], ["companies.id"], name=op.f("fk_settings_company_id_companies"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settings")),
        sa.UniqueConstraint("company_id", "key", name=op.f("uq_settings_company_id")),
    )


def downgrade() -> None:
    op.drop_table("settings")
    op.drop_index("ix_audit_logs_ts", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_index("ix_val_results_voucher", table_name="validation_results")
    op.drop_index("ix_val_results_period", table_name="validation_results")
    op.drop_table("validation_results")
    op.drop_index("ix_period_closings_period", table_name="period_closings")
    op.drop_table("period_closings")
    op.drop_table("depreciation_records")
    op.drop_index("ix_stock_product_date_seq", table_name="stock_movements")
    op.drop_table("stock_movements")
    op.drop_index("ix_vlines_supplier", table_name="voucher_lines")
    op.drop_index("ix_vlines_product", table_name="voucher_lines")
    op.drop_index("ix_vlines_customer", table_name="voucher_lines")
    op.drop_index("ix_vlines_account", table_name="voucher_lines")
    op.drop_table("voucher_lines")
    op.drop_index("ix_vouchers_status", table_name="vouchers")
    op.drop_index("ix_vouchers_period_date", table_name="vouchers")
    op.drop_table("vouchers")
    op.drop_index("ix_txn_items_product", table_name="transaction_items")
    op.drop_table("transaction_items")
    op.drop_index("ix_transactions_type", table_name="transactions")
    op.drop_index("ix_transactions_period_date", table_name="transactions")
    op.drop_table("transactions")
    op.drop_table("fixed_assets")
    op.drop_index("ix_products_company_code", table_name="products")
    op.drop_table("products")
    op.drop_table("product_categories")
    op.drop_index("ix_suppliers_company_code", table_name="suppliers")
    op.drop_table("suppliers")
    op.drop_index("ix_customers_company_code", table_name="customers")
    op.drop_table("customers")
    op.drop_index("ix_accounts_fs_line", table_name="accounts")
    op.drop_index("ix_accounts_company_code", table_name="accounts")
    op.drop_table("accounts")
    op.drop_table("vat_rates")
    op.drop_index("ix_periods_company_dates", table_name="accounting_periods")
    op.drop_table("accounting_periods")
    op.drop_index("ix_companies_legal_name", table_name="companies")
    op.drop_table("companies")
