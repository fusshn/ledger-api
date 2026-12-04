"""SQLAlchemy 模型。

這個模組只依賴 extensions，不可以 import app：
app.py 在模組層級執行 create_app()，import 它會要求 DATABASE_URL，
之後 app 若 import 這裡也會形成循環匯入。

約束名稱與 migrations/versions 裡的遷移一致，修改時兩邊要一起改。
"""

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from extensions import db

ACCOUNT_KINDS = ("cash", "bank", "credit_card", "broker")


def utc_now():
    return datetime.now(timezone.utc)


class TimestampMixin:
    # 插入時由資料庫填 now()。timestamptz 內部一律存 UTC。
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # 資料庫不會自動改寫這個欄位。ORM 送出 UPDATE 時由程式填入當下 UTC；
    # 插入時保持空值。
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, onupdate=utc_now
    )


class Account(TimestampMixin, db.Model):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("name", name="uq_accounts_name"),
        CheckConstraint("btrim(name) <> ''", name="ck_accounts_name_not_blank"),
        CheckConstraint(
            "kind IN ('cash', 'bank', 'credit_card', 'broker')",
            name="ck_accounts_kind",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_accounts_currency"),
        CheckConstraint(
            "statement_day BETWEEN 1 AND 31", name="ck_accounts_statement_day"
        ),
        CheckConstraint("payment_day BETWEEN 1 AND 31", name="ck_accounts_payment_day"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(
        CHAR(3),
        nullable=False,
        server_default=text("'TWD'"),
    )
    opening_balance: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, server_default=text("0")
    )
    statement_day: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    payment_day: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    transfers_out: Mapped[list["Transfer"]] = relationship(
        back_populates="from_account", foreign_keys="Transfer.from_account_id"
    )
    transfers_in: Mapped[list["Transfer"]] = relationship(
        back_populates="to_account", foreign_keys="Transfer.to_account_id"
    )

    def __repr__(self):
        return f"<Account {self.id} {self.name!r}>"


class Transfer(TimestampMixin, db.Model):
    __tablename__ = "transfers"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_transfers_amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_transfers_currency"),
        CheckConstraint("fx_rate_to_twd > 0", name="ck_transfers_fx_rate_positive"),
        CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1", name="ck_transfers_twd_rate_one"
        ),
        CheckConstraint(
            "from_account_id <> to_account_id", name="ck_transfers_distinct_accounts"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    transferred_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(
        CHAR(3), nullable=False
    )
    fx_rate_to_twd: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    from_account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "accounts.id", ondelete="RESTRICT", name="fk_transfers_from_account_id"
        ),
        nullable=False,
        index=True,
    )
    to_account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "accounts.id", ondelete="RESTRICT", name="fk_transfers_to_account_id"
        ),
        nullable=False,
        index=True,
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    from_account: Mapped[Account] = relationship(
        back_populates="transfers_out", foreign_keys=[from_account_id]
    )
    to_account: Mapped[Account] = relationship(
        back_populates="transfers_in", foreign_keys=[to_account_id]
    )

    def __repr__(self):
        return f"<Transfer {self.id} {self.from_account_id}->{self.to_account_id}>"


INVOICE_KINDS = ("paper", "electronic")
INVOICE_PRIZE_STATUSES = ("unchecked", "lost", "won", "claimed", "void")
DRAW_PRIZE_TIERS = (
    "special",
    "grand",
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "extra_sixth",
)


class Invoice(TimestampMixin, db.Model):
    __tablename__ = "invoices"
    __table_args__ = (
        UniqueConstraint("number", name="uq_invoices_number"),
        CheckConstraint("number ~ '^[A-Z]{2}[0-9]{8}$'", name="ck_invoices_number"),
        CheckConstraint("amount > 0", name="ck_invoices_amount_positive"),
        CheckConstraint("kind IN ('paper', 'electronic')", name="ck_invoices_kind"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_invoices_currency"),
        CheckConstraint("fx_rate_to_twd > 0", name="ck_invoices_fx_rate_positive"),
        CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1", name="ck_invoices_twd_rate_one"
        ),
        CheckConstraint(
            "random_code ~ '^[0-9]{4}$'", name="ck_invoices_random_code"
        ),
        CheckConstraint("seller_ban ~ '^[0-9]{8}$'", name="ck_invoices_seller_ban"),
        CheckConstraint(
            "prize_status IN ('unchecked', 'lost', 'won', 'claimed', 'void')",
            name="ck_invoices_prize_status",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    number: Mapped[str] = mapped_column(CHAR(10), nullable=False)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(
        CHAR(3), nullable=False, server_default=text("'TWD'")
    )
    fx_rate_to_twd: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    random_code: Mapped[str | None] = mapped_column(CHAR(4), nullable=True)
    seller_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    seller_ban: Mapped[str | None] = mapped_column(CHAR(8), nullable=True)
    prize_status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'unchecked'")
    )

    # 刪除交給資料庫的 ON DELETE CASCADE；passive_deletes 讓 ORM 不先逐筆載入品項。
    items: Mapped[list["InvoiceItem"]] = relationship(
        back_populates="invoice", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self):
        return f"<Invoice {self.id} {self.number}>"


class InvoiceItem(TimestampMixin, db.Model):
    __tablename__ = "invoice_items"
    __table_args__ = (
        CheckConstraint("btrim(name) <> ''", name="ck_invoice_items_name_not_blank"),
        CheckConstraint("quantity > 0", name="ck_invoice_items_quantity_positive"),
        CheckConstraint(
            "unit_price > 0", name="ck_invoice_items_unit_price_positive"
        ),
        CheckConstraint(
            "line_amount > 0", name="ck_invoice_items_line_amount_positive"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    invoice_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "invoices.id", ondelete="CASCADE", name="fk_invoice_items_invoice_id"
        ),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    line_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)

    invoice: Mapped[Invoice] = relationship(back_populates="items")

    def __repr__(self):
        return f"<InvoiceItem {self.id} invoice={self.invoice_id} {self.name!r}>"


class DrawPeriod(TimestampMixin, db.Model):
    __tablename__ = "draw_periods"
    __table_args__ = (
        UniqueConstraint("period_key", name="uq_draw_periods_period_key"),
        # 期別 YYYYMM：西元年加該期第一個月（奇數月），見 docs/資料表設計.md 5.1。
        CheckConstraint(
            "period_key ~ '^[0-9]{4}(01|03|05|07|09|11)$'",
            name="ck_draw_periods_period_key",
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    period_key: Mapped[str] = mapped_column(CHAR(6), nullable=False)

    prizes: Mapped[list["DrawPrize"]] = relationship(
        back_populates="draw_period", cascade="all, delete-orphan", passive_deletes=True
    )

    def __repr__(self):
        return f"<DrawPeriod {self.id} {self.period_key}>"


class DrawPrize(TimestampMixin, db.Model):
    """某一期某個獎別的一組中獎號碼與獎金。獎金是資料，不寫死在程式裡。"""

    __tablename__ = "draw_prizes"
    __table_args__ = (
        UniqueConstraint(
            "draw_period_id",
            "tier",
            "matching_number",
            name="uq_draw_prizes_period_tier_number",
        ),
        CheckConstraint(
            "tier IN ('special', 'grand', 'first', 'second', 'third', "
            "'fourth', 'fifth', 'sixth', 'extra_sixth')",
            name="ck_draw_prizes_tier",
        ),
        # 特別獎、特獎、頭獎八碼；二獎到六獎是頭獎末 7 到 3 碼；增開六獎三碼。
        CheckConstraint(
            "matching_number ~ '^[0-9]{3,8}$'", name="ck_draw_prizes_matching_number"
        ),
        CheckConstraint("amount >= 0", name="ck_draw_prizes_amount_non_negative"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    # 唯一約束以 draw_period_id 開頭，外鍵查詢直接用它，不另建索引。
    draw_period_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "draw_periods.id",
            ondelete="CASCADE",
            name="fk_draw_prizes_draw_period_id",
        ),
        nullable=False,
    )
    tier: Mapped[str] = mapped_column(Text, nullable=False)
    matching_number: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)

    draw_period: Mapped[DrawPeriod] = relationship(back_populates="prizes")

    def __repr__(self):
        return f"<DrawPrize {self.id} {self.tier} {self.matching_number}>"


class IncomeCategory(TimestampMixin, db.Model):
    __tablename__ = "income_categories"
    __table_args__ = (
        UniqueConstraint("name", name="uq_income_categories_name"),
        CheckConstraint(
            "btrim(name) <> ''", name="ck_income_categories_name_not_blank"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    incomes: Mapped[list["Income"]] = relationship(back_populates="category")

    def __repr__(self):
        return f"<IncomeCategory {self.id} {self.name!r}>"


class Income(TimestampMixin, db.Model):
    __tablename__ = "incomes"
    __table_args__ = (
        # 一張發票最多一筆入帳；唯一約束同時充當 invoice_id 的索引。
        UniqueConstraint("invoice_id", name="uq_incomes_invoice_id"),
        # 一筆交易最多一筆入帳；唯一約束同時充當 trade_id 的索引。
        UniqueConstraint("trade_id", name="uq_incomes_trade_id"),
        # 一筆入帳不能同時是發票獎金與投資現金。
        CheckConstraint(
            "num_nonnulls(invoice_id, trade_id) <= 1",
            name="ck_incomes_invoice_or_trade",
        ),
        CheckConstraint("amount > 0", name="ck_incomes_amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_incomes_currency"),
        CheckConstraint("fx_rate_to_twd > 0", name="ck_incomes_fx_rate_positive"),
        CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1", name="ck_incomes_twd_rate_one"
        ),
        CheckConstraint(
            "num_nonnulls(source, note) >= 1", name="ck_incomes_source_or_note"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    fx_rate_to_twd: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    category_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "income_categories.id",
            ondelete="RESTRICT",
            name="fk_incomes_category_id",
        ),
        nullable=False,
        index=True,
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="RESTRICT", name="fk_incomes_account_id"),
        nullable=False,
        index=True,
    )
    source: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    invoice_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("invoices.id", ondelete="RESTRICT", name="fk_incomes_invoice_id"),
        nullable=True,
    )
    # 現金股利、減資退回的現金等，指回產生這筆錢的投資交易。
    trade_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("trades.id", ondelete="RESTRICT", name="fk_incomes_trade_id"),
        nullable=True,
    )

    category: Mapped[IncomeCategory] = relationship(back_populates="incomes")
    account: Mapped[Account] = relationship()
    invoice: Mapped[Invoice | None] = relationship()
    trade: Mapped["Trade | None"] = relationship()

    def __repr__(self):
        return f"<Income {self.id} {self.amount} {self.currency}>"


class ExpenseCategory(TimestampMixin, db.Model):
    __tablename__ = "expense_categories"
    __table_args__ = (
        UniqueConstraint("name", name="uq_expense_categories_name"),
        CheckConstraint(
            "btrim(name) <> ''", name="ck_expense_categories_name_not_blank"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    expenses: Mapped[list["Expense"]] = relationship(back_populates="category")

    def __repr__(self):
        return f"<ExpenseCategory {self.id} {self.name!r}>"


class Expense(TimestampMixin, db.Model):
    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_expenses_amount_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_expenses_currency"),
        CheckConstraint("fx_rate_to_twd > 0", name="ck_expenses_fx_rate_positive"),
        CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1", name="ck_expenses_twd_rate_one"
        ),
        CheckConstraint(
            "num_nonnulls(merchant, note) >= 1", name="ck_expenses_merchant_or_note"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    spent_on: Mapped[date] = mapped_column(Date, nullable=False)
    settled_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    fx_rate_to_twd: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    category_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "expense_categories.id",
            ondelete="RESTRICT",
            name="fk_expenses_category_id",
        ),
        nullable=False,
        index=True,
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="RESTRICT", name="fk_expenses_account_id"),
        nullable=False,
        index=True,
    )
    merchant: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 一張發票可以對應多筆花費，所以不加唯一約束，只建一般索引。
    invoice_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("invoices.id", ondelete="RESTRICT", name="fk_expenses_invoice_id"),
        nullable=True,
        index=True,
    )

    category: Mapped[ExpenseCategory] = relationship(back_populates="expenses")
    account: Mapped[Account] = relationship()
    invoice: Mapped[Invoice | None] = relationship()

    def __repr__(self):
        return f"<Expense {self.id} {self.amount} {self.currency}>"


INSTRUMENT_MARKETS = ("tw_stock", "us_stock", "fund", "other")
TRADE_TYPES = (
    "buy",
    "sell",
    "cash_dividend",
    "stock_dividend",
    "drip",
    "split",
    "merge",
    "capital_reduction",
)


class Instrument(TimestampMixin, db.Model):
    """投資標的，例如一檔股票或基金。"""

    __tablename__ = "instruments"
    __table_args__ = (
        UniqueConstraint("market", "symbol", name="uq_instruments_market_symbol"),
        CheckConstraint(
            "market IN ('tw_stock', 'us_stock', 'fund', 'other')",
            name="ck_instruments_market",
        ),
        CheckConstraint("btrim(symbol) <> ''", name="ck_instruments_symbol_not_blank"),
        CheckConstraint("btrim(name) <> ''", name="ck_instruments_name_not_blank"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_instruments_currency"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    market: Mapped[str] = mapped_column(Text, nullable=False)
    symbol: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)

    trades: Mapped[list["Trade"]] = relationship(back_populates="instrument")

    def __repr__(self):
        return f"<Instrument {self.id} {self.market}:{self.symbol}>"


class Trade(TimestampMixin, db.Model):
    """一筆投資交易。

    數值欄位只存大小，方向由 trade_type 表示。哪一種交易必須填哪些欄位
    （例如買賣要有 quantity 與 price、配息要有 cash_amount、分割要有 ratio）
    依種類而定，由 API 檢查；資料庫只管種類與數值範圍。
    作廢以 voided_at 標記，不刪除。
    """

    __tablename__ = "trades"
    __table_args__ = (
        CheckConstraint(
            "trade_type IN ('buy', 'sell', 'cash_dividend', 'stock_dividend', "
            "'drip', 'split', 'merge', 'capital_reduction')",
            name="ck_trades_trade_type",
        ),
        CheckConstraint("quantity > 0", name="ck_trades_quantity_positive"),
        CheckConstraint("price >= 0", name="ck_trades_price_non_negative"),
        CheckConstraint("cash_amount >= 0", name="ck_trades_cash_amount_non_negative"),
        CheckConstraint("ratio > 0", name="ck_trades_ratio_positive"),
        CheckConstraint("fee >= 0", name="ck_trades_fee_non_negative"),
        CheckConstraint("tax >= 0", name="ck_trades_tax_non_negative"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_trades_currency"),
        CheckConstraint("fx_rate_to_twd > 0", name="ck_trades_fx_rate_positive"),
        CheckConstraint(
            "currency <> 'TWD' OR fx_rate_to_twd = 1", name="ck_trades_twd_rate_one"
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    instrument_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "instruments.id", ondelete="RESTRICT", name="fk_trades_instrument_id"
        ),
        nullable=False,
        index=True,
    )
    account_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="RESTRICT", name="fk_trades_account_id"),
        nullable=False,
        index=True,
    )
    trade_type: Mapped[str] = mapped_column(Text, nullable=False)
    traded_on: Mapped[date] = mapped_column(Date, nullable=False)
    # 股數可以有小數（零股、基金單位數），所以用 6 位小數。
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    price: Mapped[Decimal | None] = mapped_column(Numeric(20, 6), nullable=True)
    cash_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    # 分割、合併、配股等的比例。
    ratio: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    fee: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    tax: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    fx_rate_to_twd: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    voided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    instrument: Mapped[Instrument] = relationship(back_populates="trades")
    account: Mapped[Account] = relationship()

    def __repr__(self):
        return f"<Trade {self.id} {self.trade_type} {self.traded_on}>"
