"""Add Phase D5 master-data fields (barcode, descriptions, notes, contact info).

Uses native SQLite 3.35+ in-place ADD/DROP COLUMN and UNIQUE INDEX so
PRAGMA foreign_keys=ON never conflicts with parent-table rebuilds.

Revision ID: 0002_master_data_fields
Revises: 0001_initial_schema
Create Date: 2026-12-18 16:48:00
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0002_master_data_fields"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("companies", sa.Column("phone", sa.String(length=40), nullable=False, server_default=""))
    op.add_column("companies", sa.Column("email", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("companies", sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()))

    op.add_column("customers", sa.Column("notes", sa.String(length=300), nullable=False, server_default=""))

    op.add_column("suppliers", sa.Column("contact_person", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("suppliers", sa.Column("notes", sa.String(length=300), nullable=False, server_default=""))

    op.add_column("product_categories", sa.Column("description", sa.String(length=300), nullable=False, server_default=""))

    op.add_column("products", sa.Column("barcode", sa.String(length=64), nullable=True))
    op.add_column("products", sa.Column("description", sa.String(length=300), nullable=False, server_default=""))
    op.create_index("uq_products_company_barcode", "products", ["company_id", "barcode"], unique=True)

    op.add_column("fixed_assets", sa.Column("description", sa.String(length=300), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("fixed_assets", "description")
    op.drop_index("uq_products_company_barcode", table_name="products")
    op.drop_column("products", "description")
    op.drop_column("products", "barcode")
    op.drop_column("product_categories", "description")
    op.drop_column("suppliers", "notes")
    op.drop_column("suppliers", "contact_person")
    op.drop_column("customers", "notes")
    op.drop_column("companies", "is_active")
    op.drop_column("companies", "email")
    op.drop_column("companies", "phone")
