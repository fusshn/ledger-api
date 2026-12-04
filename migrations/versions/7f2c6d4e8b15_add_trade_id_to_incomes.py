"""add incomes.trade_id

Revision ID: 7f2c6d4e8b15
Revises: 3e8a5b1c9d42
Create Date: 2026-12-04 00:00:00

讓一筆入帳可以指向一筆投資交易（例如現金股利、減資退回的現金）。
一筆交易最多一筆入帳，所以加唯一約束；唯一約束同時充當索引。
既有的入帳列 trade_id 都是空值，不需要回填。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "7f2c6d4e8b15"
down_revision: Union[str, Sequence[str], None] = "3e8a5b1c9d42"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("incomes", sa.Column("trade_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_incomes_trade_id",
        "incomes",
        "trades",
        ["trade_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_unique_constraint("uq_incomes_trade_id", "incomes", ["trade_id"])
    # 一筆入帳不能同時是發票獎金與投資現金。
    op.create_check_constraint(
        "ck_incomes_invoice_or_trade",
        "incomes",
        "num_nonnulls(invoice_id, trade_id) <= 1",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("ck_incomes_invoice_or_trade", "incomes", type_="check")
    op.drop_constraint("uq_incomes_trade_id", "incomes", type_="unique")
    op.drop_constraint("fk_incomes_trade_id", "incomes", type_="foreignkey")
    op.drop_column("incomes", "trade_id")
