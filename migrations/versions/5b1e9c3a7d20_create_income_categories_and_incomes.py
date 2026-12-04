"""create income_categories, incomes

Revision ID: 5b1e9c3a7d20
Revises: 846f4762e123
Create Date: 2026-12-04 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "5b1e9c3a7d20"
down_revision: Union[str, Sequence[str], None] = "846f4762e123"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _timestamps():
    # created_at 由資料庫在插入時填 now()；timestamptz 內部一律存 UTC。
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    ]


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "income_categories",
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(always=True), primary_key=True
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("name", name="uq_income_categories_name"),
        sa.CheckConstraint(
            "btrim(name) <> ''", name="ck_income_categories_name_not_blank"
        ),
    )

    op.create_table(
        "incomes",
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(always=True), primary_key=True
        ),
        sa.Column("received_on", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("fx_rate_to_twd", sa.Numeric(18, 8), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("invoice_id", sa.BigInteger(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["income_categories.id"],
            name="fk_incomes_category_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_incomes_account_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name="fk_incomes_invoice_id",
            ondelete="RESTRICT",
        ),
        # 一張發票最多一筆入帳；唯一約束同時充當 invoice_id 的索引。
        sa.UniqueConstraint("invoice_id", name="uq_incomes_invoice_id"),
        sa.CheckConstraint("amount > 0", name="ck_incomes_amount_positive"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_incomes_currency"),
        sa.CheckConstraint(
            "fx_rate_to_twd > 0", name="ck_incomes_fx_rate_positive"
        ),
        sa.CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1",
            name="ck_incomes_twd_rate_one",
        ),
        sa.CheckConstraint(
            "num_nonnulls(source, note) >= 1",
            name="ck_incomes_source_or_note",
        ),
    )
    # PostgreSQL 不會自動替外鍵建索引；查詢與 RESTRICT 檢查都會用到。
    op.create_index("ix_incomes_category_id", "incomes", ["category_id"])
    op.create_index("ix_incomes_account_id", "incomes", ["account_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_incomes_account_id", table_name="incomes")
    op.drop_index("ix_incomes_category_id", table_name="incomes")
    op.drop_table("incomes")
    op.drop_table("income_categories")
