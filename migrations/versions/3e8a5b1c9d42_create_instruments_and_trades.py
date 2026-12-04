"""create instruments, trades

Revision ID: 3e8a5b1c9d42
Revises: 9c4d2e7f1a36
Create Date: 2026-12-04 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "3e8a5b1c9d42"
down_revision: Union[str, Sequence[str], None] = "9c4d2e7f1a36"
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
        "instruments",
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(always=True), primary_key=True
        ),
        sa.Column("market", sa.Text(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        *_timestamps(),
        sa.UniqueConstraint("market", "symbol", name="uq_instruments_market_symbol"),
        sa.CheckConstraint(
            "market IN ('tw_stock', 'us_stock', 'fund', 'other')",
            name="ck_instruments_market",
        ),
        sa.CheckConstraint(
            "btrim(symbol) <> ''", name="ck_instruments_symbol_not_blank"
        ),
        sa.CheckConstraint("btrim(name) <> ''", name="ck_instruments_name_not_blank"),
        sa.CheckConstraint(
            "currency ~ '^[A-Z]{3}$'", name="ck_instruments_currency"
        ),
    )

    op.create_table(
        "trades",
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(always=True), primary_key=True
        ),
        sa.Column("instrument_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        sa.Column("trade_type", sa.Text(), nullable=False),
        sa.Column("traded_on", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Numeric(20, 6), nullable=True),
        sa.Column("price", sa.Numeric(20, 6), nullable=True),
        sa.Column("cash_amount", sa.Numeric(18, 4), nullable=True),
        sa.Column("ratio", sa.Numeric(18, 8), nullable=True),
        sa.Column("fee", sa.Numeric(18, 4), nullable=True),
        sa.Column("tax", sa.Numeric(18, 4), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("fx_rate_to_twd", sa.Numeric(18, 8), nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["instruments.id"],
            name="fk_trades_instrument_id",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name="fk_trades_account_id",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "trade_type IN ('buy', 'sell', 'cash_dividend', 'stock_dividend', "
            "'drip', 'split', 'merge', 'capital_reduction')",
            name="ck_trades_trade_type",
        ),
        # 數值的正負由 trade_type 表示，欄位本身只存大小。
        # 哪一種交易必須填哪些欄位，由 API 檢查。
        sa.CheckConstraint("quantity > 0", name="ck_trades_quantity_positive"),
        sa.CheckConstraint("price >= 0", name="ck_trades_price_non_negative"),
        sa.CheckConstraint(
            "cash_amount >= 0", name="ck_trades_cash_amount_non_negative"
        ),
        sa.CheckConstraint("ratio > 0", name="ck_trades_ratio_positive"),
        sa.CheckConstraint("fee >= 0", name="ck_trades_fee_non_negative"),
        sa.CheckConstraint("tax >= 0", name="ck_trades_tax_non_negative"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_trades_currency"),
        sa.CheckConstraint(
            "fx_rate_to_twd > 0", name="ck_trades_fx_rate_positive"
        ),
        sa.CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1",
            name="ck_trades_twd_rate_one",
        ),
    )
    # PostgreSQL 不會自動替外鍵建索引；查詢與 RESTRICT 檢查都會用到。
    op.create_index("ix_trades_instrument_id", "trades", ["instrument_id"])
    op.create_index("ix_trades_account_id", "trades", ["account_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_trades_account_id", table_name="trades")
    op.drop_index("ix_trades_instrument_id", table_name="trades")
    op.drop_table("trades")
    op.drop_table("instruments")
