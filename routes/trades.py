"""投資交易：/api/trades

依交易種類要求不同的欄位；會減少股數的交易先重播檢查持有，不足就不寫入。
現金股利與減資可以順便記一筆入帳，交易與入帳在同一個資料庫交易裡。
不提供刪除，錯誤的交易用作廢（voided_at）。
"""

import re

from flask import Blueprint, abort, request
from sqlalchemy import select

from extensions import db
from holdings import REDUCES, NegativeHolding, replay
from models import (
    TRADE_TYPES,
    Account,
    Income,
    IncomeCategory,
    Instrument,
    Trade,
    utc_now,
)
from responses import api_response, decimal_str, iso_date, iso_datetime
from routes.incomes import income_to_dict
from routes.instruments import active_trades, get_instrument_or_404
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("trades", __name__, url_prefix="/api/trades")

QUANTITY_DIGITS = {"int_digits": 14, "scale": 6}  # numeric(20,6)
AMOUNT_DIGITS = {"int_digits": 14, "scale": 4}  # numeric(18,4)
RATE_DIGITS = {"int_digits": 10, "scale": 8}  # numeric(18,8)

VALUE_FIELDS = ("quantity", "price", "fee", "tax", "cash_amount", "ratio")
# 每種交易：(必填欄位, 選填欄位)。沒列出的數值欄位不能有值。
TYPE_FIELDS = {
    "buy": (("quantity", "price"), ("fee", "tax")),
    "sell": (("quantity", "price"), ("fee", "tax")),
    "drip": (("quantity", "price"), ()),
    "stock_dividend": (("quantity",), ()),
    "split": (("ratio",), ()),
    "merge": (("ratio",), ()),
    "cash_dividend": (("cash_amount",), ()),
    "capital_reduction": (("quantity",), ("cash_amount",)),
}
INCOME_TYPES = ("cash_dividend", "capital_reduction")
INCOME_SOURCE = {"cash_dividend": "現金股利", "capital_reduction": "減資退回現金"}
TYPE_NAMES = {
    "buy": "買進",
    "sell": "賣出",
    "drip": "股息再投入",
    "stock_dividend": "股票股利",
    "split": "分割",
    "merge": "合併",
    "cash_dividend": "現金股利",
    "capital_reduction": "減資",
}
# 送 JSON null 等同沒送。
NULL_MEANS_OMITTED = VALUE_FIELDS + ("income_category_id", "post_income")

_POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]{0,18}$")


def trade_to_dict(trade: Trade, income_id=None):
    return {
        "id": trade.id,
        "instrument_id": trade.instrument_id,
        "account_id": trade.account_id,
        "trade_type": trade.trade_type,
        "traded_on": iso_date(trade.traded_on),
        "quantity": decimal_str(trade.quantity),
        "price": decimal_str(trade.price),
        "cash_amount": decimal_str(trade.cash_amount),
        "ratio": decimal_str(trade.ratio),
        "fee": decimal_str(trade.fee),
        "tax": decimal_str(trade.tax),
        "currency": trade.currency,
        "fx_rate_to_twd": decimal_str(trade.fx_rate_to_twd),
        "voided_at": iso_datetime(trade.voided_at),
        "income_id": income_id,
        "created_at": iso_datetime(trade.created_at),
        "updated_at": iso_datetime(trade.updated_at),
    }


def _income_id_for(trade_id):
    return db.session.scalar(select(Income.id).where(Income.trade_id == trade_id))


def _negative_holding_error(err: NegativeHolding):
    trade = err.trade
    when = iso_date(trade.traded_on)
    return ValidationError(
        {
            "quantity": f"{when} 當時持有 {decimal_str(err.quantity_before.normalize())}，"
            f"不足以{TYPE_NAMES[trade.trade_type]} {decimal_str(trade.quantity.normalize())}"
        },
        "持有股數不足",
    )


def _parse_body():
    body = get_json_object()
    body = {k: v for k, v in body.items() if not (k in NULL_MEANS_OMITTED and v is None)}
    parser = Parser(body)
    parser.integer("instrument_id", required=True, min_value=1)
    parser.integer("account_id", required=True, min_value=1)
    trade_type = parser.choice("trade_type", TRADE_TYPES, required=True)
    parser.date("traded_on", required=True)
    currency = parser.currency("currency", required=True)
    fx_rate = parser.decimal("fx_rate_to_twd", required=True, positive=True, **RATE_DIGITS)

    parser.decimal("quantity", positive=True, **QUANTITY_DIGITS)
    parser.decimal("price", **QUANTITY_DIGITS)
    parser.decimal("ratio", positive=True, **RATE_DIGITS)
    for field in ("fee", "tax", "cash_amount"):
        parser.decimal(field, **AMOUNT_DIGITS)
    for field in ("price", "fee", "tax", "cash_amount"):
        value = parser.values.get(field)
        if value is not None and value < 0:
            parser.errors[field] = "不可以是負數"

    if currency == "TWD" and fx_rate is not None and fx_rate != 1:
        parser.errors["fx_rate_to_twd"] = "幣別是 TWD 時匯率必須是 1"

    # 依種類檢查欄位：必填的要有，用不到的不能有值。
    if trade_type is not None:
        required, optional = TYPE_FIELDS[trade_type]
        name = TYPE_NAMES[trade_type]
        for field in VALUE_FIELDS:
            if field in required and field not in body:
                parser.errors[field] = f"{name}必填"
            elif field not in required and field not in optional and field in body:
                parser.errors[field] = f"{name}不使用這個欄位"
        ratio = parser.values.get("ratio")
        if trade_type == "split" and ratio is not None and ratio <= 1:
            parser.errors["ratio"] = "分割的比例（新股數 ÷ 舊股數）必須大於 1，例如一拆二填 2"
        if trade_type == "merge" and ratio is not None and ratio >= 1:
            parser.errors["ratio"] = "合併的比例（新股數 ÷ 舊股數）必須小於 1，例如二併一填 0.5"

    # 是否同時記入帳。只有 true 才記；false 或 null（省略）都不記。
    post_income = body.get("post_income", False)
    if not isinstance(post_income, bool):
        parser.errors["post_income"] = "必須是 true 或 false"
        post_income = False
    if post_income:
        if trade_type is not None and trade_type not in INCOME_TYPES:
            parser.errors["post_income"] = "只有現金股利與減資可以同時記入帳"
        elif trade_type is not None and "cash_amount" not in body:
            parser.errors["cash_amount"] = "要同時記入帳時必填"
        elif parser.values.get("cash_amount") == 0:
            parser.errors["cash_amount"] = "要同時記入帳時必須大於 0"
        parser.integer("income_category_id", required=True, min_value=1)
    elif "income_category_id" in body:
        parser.errors["income_category_id"] = "只有 post_income 為 true 時才使用"

    values = parser.finish()
    category_id = values.pop("income_category_id", None)
    return values, post_income, category_id


@bp.get("")
def list_trades():
    errors = {}
    filters = []
    for field, column in (
        ("instrument_id", Trade.instrument_id),
        ("account_id", Trade.account_id),
    ):
        raw = request.args.get(field)
        if raw is None:
            continue
        raw = raw.strip()
        if not _POSITIVE_INT_RE.match(raw):
            errors[field] = "必須是正整數"
        else:
            filters.append(column == int(raw))  # 以參數綁定，不拼進 SQL
    if errors:
        raise ValidationError(errors, "查詢條件有誤")

    rows = db.session.execute(
        select(Trade, Income.id)
        .outerjoin(Income, Income.trade_id == Trade.id)
        .where(*filters)
        .order_by(Trade.traded_on.desc(), Trade.id.desc())
    ).all()
    return api_response(200, "成功", [trade_to_dict(t, i) for t, i in rows])


@bp.post("")
def create_trade():
    # 只取上面列出的欄位；客戶端送來的 id、created_at、updated_at、voided_at 不採用。
    values, post_income, category_id = _parse_body()

    try:
        # 鎖住標的，同一標的的新增與作廢依序進行，持有檢查不會被同時寫入繞過。
        instrument = db.session.scalar(
            select(Instrument)
            .where(Instrument.id == values["instrument_id"])
            .with_for_update()
        )
        if instrument is None:
            raise ValidationError(
                {"instrument_id": "找不到這個投資標的"}, "找不到這個投資標的"
            )
        errors = {}
        account = db.session.get(Account, values["account_id"])
        if account is None:
            errors["account_id"] = "找不到這個帳戶"
        elif account.currency != values["currency"]:
            errors["currency"] = f"帳戶幣別是 {account.currency}，交易幣別必須相同"
        if instrument.currency != values["currency"]:
            errors["currency"] = f"標的幣別是 {instrument.currency}，交易幣別必須相同"
        if post_income and db.session.get(IncomeCategory, category_id) is None:
            errors["income_category_id"] = "找不到這個入帳分類"
        if errors:
            raise ValidationError(errors, "帳戶或分類不存在，或幣別不符")

        trade = Trade(**values)
        if trade.trade_type in REDUCES:
            # 把新交易放進歷史重播；任何時點持有小於 0 都不寫入。
            try:
                replay([*active_trades(instrument.id), trade])
            except NegativeHolding as err:
                raise _negative_holding_error(err)

        db.session.add(trade)
        income = None
        if post_income:
            db.session.flush()  # 取得 trade.id
            income = Income(
                received_on=trade.traded_on,
                amount=trade.cash_amount,
                currency=trade.currency,
                fx_rate_to_twd=trade.fx_rate_to_twd,
                category_id=category_id,
                account_id=trade.account_id,
                source=f"{instrument.name}（{instrument.symbol}）"
                f"{INCOME_SOURCE[trade.trade_type]}",
                trade_id=trade.id,
            )
            db.session.add(income)
        db.session.commit()
    except Exception:
        # 交易與入帳一起退回，不會只留下一邊。
        db.session.rollback()
        raise

    data = trade_to_dict(trade, income.id if income else None)
    data["income"] = income_to_dict(income) if income else None
    message = f"已新增{TYPE_NAMES[trade.trade_type]}交易"
    if income:
        message += "，並記入一筆入帳"
    return api_response(201, message, data)


@bp.post("/<int:trade_id>/void")
def void_trade(trade_id):
    try:
        trade = db.session.get(Trade, trade_id)
        if trade is None:
            abort(404, description="找不到這筆交易")
        get_instrument_or_404(trade.instrument_id, for_update=True)
        db.session.refresh(trade)

        if trade.voided_at is not None:
            raise ValidationError({"voided_at": "已經作廢"}, "這筆交易已經作廢了")
        if _income_id_for(trade.id) is not None:
            raise ValidationError(
                {"income": "這筆交易已有入帳"}, "這筆交易已經記了入帳，不能作廢"
            )
        # 拿掉這筆後重播；例如作廢買進會讓後面的賣出超賣，就不允許。
        others = [t for t in active_trades(trade.instrument_id) if t.id != trade.id]
        try:
            replay(others)
        except NegativeHolding as err:
            raise ValidationError(
                {"trade": f"作廢後，{iso_date(err.trade.traded_on)} 那筆"
                 f"{TYPE_NAMES[err.trade.trade_type]}會超過持有"},
                "作廢這筆會讓之後的交易持有不足，不能作廢",
            )

        trade.voided_at = utc_now()
        trade.updated_at = trade.voided_at
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return api_response(200, "已作廢交易", trade_to_dict(trade))
