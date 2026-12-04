"""發票：/api/invoices

包含發票、品項，以及把中獎發票的獎金記成一筆入帳。對獎在 routes/draws.py。
不提供刪除。
"""

import re
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, request
from sqlalchemy import select

from extensions import db
from invoice_rules import (
    TIER_NAMES,
    best_prize,
    parse_period_key,
    period_key_of,
    period_range,
    period_start,
    to_db_period_key,
)
from models import (
    INVOICE_KINDS,
    INVOICE_PRIZE_STATUSES,
    Account,
    DrawPeriod,
    DrawPrize,
    Expense,
    Income,
    IncomeCategory,
    Invoice,
    InvoiceItem,
    utc_now,
)
from responses import api_response, decimal_str, iso_date, iso_datetime
from routes.incomes import income_to_dict
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("invoices", __name__, url_prefix="/api/invoices")

AMOUNT_DIGITS = {"int_digits": 14, "scale": 4}  # numeric(18,4)
FX_RATE_DIGITS = {"int_digits": 10, "scale": 8}  # numeric(18,8)
LOCAL_TZ = ZoneInfo("Asia/Taipei")

NUMBER_RE = re.compile(r"^[A-Z]{2}[0-9]{8}$")
RANDOM_CODE_RE = re.compile(r"^[0-9]{4}$")
SELLER_BAN_RE = re.compile(r"^[0-9]{8}$")

# 選填欄位送 JSON null 等同沒送。
OPTIONAL_FIELDS = ("currency", "fx_rate_to_twd", "random_code", "seller_name", "seller_ban")
EDITABLE_FIELDS = ("seller_name", "seller_ban", "random_code", "prize_status")
# 中獎狀態只能經由對獎或領獎改變；PATCH 只能作廢。
PATCHABLE_PRIZE_STATUSES = ("void",)


def _drop_nulls(body, fields):
    return {k: v for k, v in body.items() if not (k in fields and v is None)}


def invoice_to_dict(invoice: Invoice):
    return {
        "id": invoice.id,
        "number": invoice.number,
        "issued_on": iso_date(invoice.issued_on),
        "period_key": period_key_of(invoice.issued_on),
        "amount": decimal_str(invoice.amount),
        "kind": invoice.kind,
        "currency": invoice.currency,
        "fx_rate_to_twd": decimal_str(invoice.fx_rate_to_twd),
        "random_code": invoice.random_code,
        "seller_name": invoice.seller_name,
        "seller_ban": invoice.seller_ban,
        "prize_status": invoice.prize_status,
        "created_at": iso_datetime(invoice.created_at),
        "updated_at": iso_datetime(invoice.updated_at),
    }


def item_to_dict(item: InvoiceItem):
    return {
        "id": item.id,
        "invoice_id": item.invoice_id,
        "name": item.name,
        "quantity": decimal_str(item.quantity),
        "unit_price": decimal_str(item.unit_price),
        "line_amount": decimal_str(item.line_amount),
        "created_at": iso_datetime(item.created_at),
        "updated_at": iso_datetime(item.updated_at),
    }


def get_invoice_or_404(invoice_id, *, for_update=False):
    stmt = select(Invoice).where(Invoice.id == invoice_id)
    if for_update:
        stmt = stmt.with_for_update()
    invoice = db.session.scalar(stmt)
    if invoice is None:
        abort(404, description="找不到這張發票")
    return invoice


def _check_pattern(parser, field, pattern, reason):
    value = parser.values.get(field)
    if value is not None and not pattern.match(value):
        parser.errors[field] = reason


def _parse_optional_codes(parser):
    # 空字串視為沒有內容，存成 null。
    parser.text("random_code", nullable=True)
    parser.text("seller_name", nullable=True)
    parser.text("seller_ban", nullable=True)
    _check_pattern(parser, "random_code", RANDOM_CODE_RE, "必須是 4 碼數字")
    _check_pattern(parser, "seller_ban", SELLER_BAN_RE, "必須是 8 碼數字")


# ---- 發票 ----


@bp.get("")
def list_invoices():
    errors = {}
    filters = []

    raw_period = request.args.get("period_key")
    if raw_period is not None:
        start = parse_period_key(raw_period)
        if start is None:
            errors["period_key"] = "必須是 YYYY-MM，月份為 01、03、05、07、09、11"
        else:
            begin, end = period_range(start)
            filters += [Invoice.issued_on >= begin, Invoice.issued_on < end]

    raw_status = request.args.get("prize_status")
    if raw_status is not None:
        status = raw_status.strip()
        if status not in INVOICE_PRIZE_STATUSES:
            errors["prize_status"] = "只能是 " + "、".join(INVOICE_PRIZE_STATUSES) + " 之一"
        else:
            filters.append(Invoice.prize_status == status)  # 以參數綁定

    if errors:
        raise ValidationError(errors, "查詢條件有誤")

    invoices = db.session.scalars(
        select(Invoice)
        .where(*filters)
        .order_by(Invoice.issued_on.desc(), Invoice.id.desc())
    ).all()
    return api_response(200, "成功", [invoice_to_dict(i) for i in invoices])


@bp.post("")
def create_invoice():
    # 只取下面列出的欄位；id、created_at、updated_at、prize_status 不採用。
    parser = Parser(_drop_nulls(get_json_object(), OPTIONAL_FIELDS))
    number = parser.text("number", required=True)
    parser.date("issued_on", required=True)
    parser.decimal("amount", required=True, positive=True, **AMOUNT_DIGITS)
    parser.choice("kind", INVOICE_KINDS, required=True)
    currency = parser.currency("currency")
    fx_rate = parser.decimal("fx_rate_to_twd", positive=True, **FX_RATE_DIGITS)
    _parse_optional_codes(parser)

    if number is not None and not NUMBER_RE.match(number):
        parser.errors["number"] = "必須是兩碼大寫英文加八碼數字，例如 AB12345678"

    # 幣別未送用 TWD；TWD 的匯率未送用 1，有送必須是 1；外幣必須送匯率。
    if "currency" not in parser.errors:
        currency = currency or "TWD"
        parser.values["currency"] = currency
        if currency == "TWD":
            if fx_rate is None and "fx_rate_to_twd" not in parser.errors:
                parser.values["fx_rate_to_twd"] = Decimal(1)
            elif fx_rate is not None and fx_rate != Decimal(1):
                parser.errors["fx_rate_to_twd"] = "幣別是 TWD 時匯率必須是 1"
        elif fx_rate is None and "fx_rate_to_twd" not in parser.errors:
            parser.errors["fx_rate_to_twd"] = "幣別不是 TWD 時必填"
    values = parser.finish()

    exists = db.session.scalar(
        select(Invoice.id).where(Invoice.number == values["number"]).limit(1)
    )
    if exists is not None:
        raise ValidationError({"number": "這個發票號碼已經記過了"}, "發票號碼重複")

    invoice = Invoice(**values)
    db.session.add(invoice)
    db.session.commit()
    # commit 後屬性過期，序列化時重新 SELECT，回傳的是資料庫實際寫入的那一列。
    return api_response(201, "已新增發票", invoice_to_dict(invoice))


@bp.get("/<int:invoice_id>")
def get_invoice(invoice_id):
    invoice = get_invoice_or_404(invoice_id)
    items = db.session.scalars(
        select(InvoiceItem)
        .where(InvoiceItem.invoice_id == invoice.id)
        .order_by(InvoiceItem.id)
    ).all()
    expense_ids = db.session.scalars(
        select(Expense.id).where(Expense.invoice_id == invoice.id).order_by(Expense.id)
    ).all()
    data = invoice_to_dict(invoice)
    data["items"] = [item_to_dict(i) for i in items]
    data["expense_ids"] = list(expense_ids)
    return api_response(200, "成功", data)


@bp.patch("/<int:invoice_id>")
def update_invoice(invoice_id):
    invoice = get_invoice_or_404(invoice_id, for_update=True)

    body = _drop_nulls(get_json_object(), EDITABLE_FIELDS)
    parser = Parser(body)
    for field in body:
        if field not in EDITABLE_FIELDS:
            parser.errors[field] = "不可修改，可修改：" + "、".join(EDITABLE_FIELDS)
    _parse_optional_codes(parser)
    status = parser.choice("prize_status", PATCHABLE_PRIZE_STATUSES)
    if "prize_status" in parser.errors:
        parser.errors["prize_status"] = "只能改成 void（作廢）；中獎狀態由對獎決定"
    values = parser.finish()

    if not values:
        return api_response(
            400, "沒有可更新的欄位，可修改：" + "、".join(EDITABLE_FIELDS)
        )
    if status == "void" and invoice.prize_status == "claimed":
        raise ValidationError(
            {"prize_status": "獎金已經入帳，不能作廢"}, "這張發票已經領獎，不能作廢"
        )

    for field, value in values.items():
        setattr(invoice, field, value)
    invoice.updated_at = utc_now()
    db.session.commit()
    return api_response(200, "已更新發票", invoice_to_dict(invoice))


# ---- 品項 ----


@bp.get("/<int:invoice_id>/items")
def list_items(invoice_id):
    invoice = get_invoice_or_404(invoice_id)
    items = db.session.scalars(
        select(InvoiceItem)
        .where(InvoiceItem.invoice_id == invoice.id)
        .order_by(InvoiceItem.id)
    ).all()
    return api_response(200, "成功", [item_to_dict(i) for i in items])


@bp.post("/<int:invoice_id>/items")
def create_item(invoice_id):
    invoice = get_invoice_or_404(invoice_id)

    parser = Parser(get_json_object())
    parser.text("name", required=True)
    parser.decimal("quantity", required=True, positive=True, **AMOUNT_DIGITS)
    parser.decimal("unit_price", required=True, positive=True, **AMOUNT_DIGITS)
    parser.decimal("line_amount", required=True, positive=True, **AMOUNT_DIGITS)
    values = parser.finish()

    item = InvoiceItem(invoice_id=invoice.id, **values)
    db.session.add(item)
    db.session.commit()
    return api_response(201, "已新增品項", item_to_dict(item))


# ---- 中獎入帳 ----


@bp.post("/<int:invoice_id>/prize-income")
def create_prize_income(invoice_id):
    """把中獎獎金記成一筆入帳，並把發票改成 claimed。

    兩件事在同一個交易裡：任何一步失敗都 rollback，發票與入帳都回到呼叫前。
    發票列以 SELECT ... FOR UPDATE 鎖住，同時兩個請求只會有一個成功；
    incomes.invoice_id 的唯一約束是最後一道防線。
    """
    parser = Parser(_drop_nulls(get_json_object(), ("received_on", "note")))
    parser.integer("category_id", required=True, min_value=1)
    parser.integer("account_id", required=True, min_value=1)
    parser.date("received_on")
    parser.text("note", nullable=True)
    values = parser.finish()

    try:
        invoice = get_invoice_or_404(invoice_id, for_update=True)

        already = db.session.scalar(
            select(Income.id).where(Income.invoice_id == invoice.id).limit(1)
        )
        if already is not None:
            raise ValidationError(
                {"invoice_id": "這張發票的獎金已經入帳"}, "這張發票的獎金已經入帳過了"
            )
        if invoice.prize_status != "won":
            raise ValidationError(
                {"prize_status": f"目前是 {invoice.prize_status}，只有 won 可以領獎入帳"},
                "這張發票目前不是中獎狀態，不能領獎入帳",
            )

        prize = _find_prize(invoice)

        errors = {}
        if db.session.get(IncomeCategory, values["category_id"]) is None:
            errors["category_id"] = "找不到這個入帳分類"
        account = db.session.get(Account, values["account_id"])
        if account is None:
            errors["account_id"] = "找不到這個帳戶"
        elif account.currency != invoice.currency:
            errors["account_id"] = (
                f"帳戶幣別是 {account.currency}，與發票幣別 {invoice.currency} 不同"
            )
        if errors:
            raise ValidationError(errors, "分類或帳戶不存在，或幣別不符")

        income = Income(
            received_on=values.get("received_on")
            or datetime.now(LOCAL_TZ).date(),
            amount=prize.amount,  # 獎金只讀 draw_prizes.amount
            currency=invoice.currency,
            fx_rate_to_twd=invoice.fx_rate_to_twd,
            category_id=values["category_id"],
            account_id=values["account_id"],
            source=f"統一發票 {invoice.number} {TIER_NAMES[prize.tier]}",
            note=values.get("note"),
            invoice_id=invoice.id,
        )
        db.session.add(income)
        invoice.prize_status = "claimed"
        invoice.updated_at = utc_now()
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    return api_response(
        201,
        f"已把 {TIER_NAMES[prize.tier]}獎金記成入帳",
        {"income": income_to_dict(income), "invoice": invoice_to_dict(invoice)},
    )


def _find_prize(invoice: Invoice):
    """用資料表裡這一期的獎號重新對一次，取得獎別與獎金。"""
    period_key = to_db_period_key(period_start(invoice.issued_on))
    period = db.session.scalar(
        select(DrawPeriod).where(DrawPeriod.period_key == period_key)
    )
    prizes = []
    if period is not None:
        prizes = db.session.scalars(
            select(DrawPrize).where(DrawPrize.draw_period_id == period.id)
        ).all()
    prize = best_prize(invoice.number, prizes)
    if prize is None:
        raise ValidationError(
            {"prize_status": "依目前的獎號對不到獎"},
            "依目前登記的獎號，這張發票沒有中獎，請重新對獎",
        )
    if prize.amount <= 0:
        raise ValidationError(
            {"prize": "這個獎別的獎金不是正數"}, "這個獎別登記的獎金不大於 0，無法入帳"
        )
    return prize
