"""create expense_categories, expenses

Revision ID: 9c4d2e7f1a36
Revises: 5b1e9c3a7d20
Create Date: 2026-12-04 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9c4d2e7f1a36"
down_revision: Union[str, Sequence[str], None] = "5b1e9c3a7d20"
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
        "expense_categories",
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(always=True), primary_key=True
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        *_timestamps(),
        sa.UniqueConstraint("name", name="uq_expense_categories_name"),
        sa.CheckConstraint(
            "btrim(name) <> ''", name="ck_expense_categories_name_not_blank"
        ),
    )

    op.create_table(
        "expenses",
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(always=True), primary_key=True
        ),
        sa.Column("spent_on", sa.Date(), nullable=False),
        sa.Column("settled_on", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(18, 4), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("fx_rate_to_twd", sa.Numeric(18, 8), nullable=False),
        sa.Column("category_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("merchant", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("invoice_id", sa.BigInteger(), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["expense_categories.id"],
            name="fk_expenses_category_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_expenses_account_id",
            ondelete="RESTRICT",
        ),
        # 一張發票可以對應多筆花費，所以 invoice_id 不加唯一約束。
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name="fk_expenses_invoice_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("amount > 0", name="ck_expenses_amount_positive"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_expenses_currency"),
        sa.CheckConstraint(
            "fx_rate_to_twd > 0", name="ck_expenses_fx_rate_positive"
        ),
        sa.CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1",
            name="ck_expenses_twd_rate_one",
        ),
        sa.CheckConstraint(
            "num_nonnulls(merchant, note) >= 1",
            name="ck_expenses_merchant_or_note",
        ),
    )
    # PostgreSQL 不會自動替外鍵建索引；查詢與 RESTRICT 檢查都會用到。
    op.create_index("ix_expenses_category_id", "expenses", ["category_id"])
    op.create_index("ix_expenses_account_id", "expenses", ["account_id"])
    op.create_index("ix_expenses_invoice_id", "expenses", ["invoice_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_expenses_invoice_id", table_name="expenses")
    op.drop_index("ix_expenses_account_id", table_name="expenses")
    op.drop_index("ix_expenses_category_id", table_name="expenses")
    op.drop_table("expenses")
    op.drop_table("expense_categories")
