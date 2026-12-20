"""Add Phase D6 commercial indexes (fast 10k product/barcode search) and fixed asset acquisition voucher link.

Revision ID: 0003_d6_commercial_fields
Revises: 0002_master_data_fields
Create Date: 2026-12-18 18:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_d6_commercial_fields"
down_revision = "0002_master_data_fields"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Link FixedAsset to its capitalization voucher (strictly prevents double capitalization)
    op.add_column(
        "fixed_assets",
        sa.Column("acquisition_voucher_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "uq_fixed_assets_acq_voucher",
        "fixed_assets",
        ["acquisition_voucher_id"],
        unique=True,
        sqlite_where=sa.text("acquisition_voucher_id IS NOT NULL"),
    )

    # 2. Fast SQL product & barcode lookup indexes for 10,000+ SKU catalogs
    op.create_index("ix_products_d6_code", "products", ["company_id", "code"], unique=False)
    op.create_index("ix_products_d6_name_tr", "products", ["company_id", "name_tr"], unique=False)
    op.create_index("ix_products_d6_active", "products", ["company_id", "is_active"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_products_d6_active", table_name="products")
    op.drop_index("ix_products_d6_name_tr", table_name="products")
    op.drop_index("ix_products_d6_code", table_name="products")
    op.drop_index("uq_fixed_assets_acq_voucher", table_name="fixed_assets")
    op.drop_column("fixed_assets", "acquisition_voucher_id")
