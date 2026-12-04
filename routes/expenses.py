"""花費：/api/expenses

花費表示錢離開某個帳戶。可以連到一張發票，多筆花費可以指向同一張發票，
花費合計不必等於發票總額。這裡不對獎，也不提供刪除。
"""

import re
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, request
from sqlalchemy import select

from extensions import db
from models import Account, Expense, ExpenseCategory, Invoice, utc_now
from responses import api_response, decimal_str, iso_date, iso_datetime
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("expenses", __name__, url_prefix="/api/expenses")

AMOUNT_DIGITS = {"int_digits": 14, "scale": 4}  # numeric(18,4)
FX_RATE_DIGITS = {"int_digits": 10, "scale": 8}  # numeric(18,8)

EDITABLE_FIELDS = (
    "spent_on",
    "settled_on",
    "amount",
    "currency",
    "fx_rate_to_twd",
    "category_id",
    "account_id",
    "merchant",
    "note",
    "invoice_id",
)
IMMUTABLE_FIELDS = ("id", "created_at", "updated_at")
# 這些欄位送 JSON null 等同沒送。
NULL_MEANS_OMITTED = ("merchant", "note", "settled_on", "invoice_id")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]{0,18}$")


def expense_to_dict(expense: Expense):
    return {
        "id": expense.id,
        "spent_on": iso_date(expense.spent_on),
        "settled_on": iso_date(expense.settled_on),
        "amount": decimal_str(expense.amount),
        "currency": expense.currency,
        "fx_rate_to_twd": decimal_str(expense.fx_rate_to_twd),
        "category_id": expense.category_id,
        "account_id": expense.account_id,
        "merchant": expense.merchant,
        "note": expense.note,
        "invoice_id": expense.invoice_id,
        "created_at": iso_datetime(expense.created_at),
        "updated_at": iso_datetime(expense.updated_at),
    }


def get_expense_or_404(expense_id):
    expense = db.session.get(Expense, expense_id)
    if expense is None:
        abort(404, description="找不到這筆花費")
    return expense


def _body_without_nulls():
    body = get_json_object()
    return {
        k: v for k, v in body.items() if not (k in NULL_MEANS_OMITTED and v is None)
    }


def _parse_fields(parser, *, required):
    parser.date("spent_on", required=required)
    parser.date("settled_on")
    parser.decimal("amount", required=required, positive=True, **AMOUNT_DIGITS)
    parser.currency("currency", required=required)
    parser.decimal(
        "fx_rate_to_twd", required=required, positive=True, **FX_RATE_DIGITS
    )
    parser.integer("category_id", required=required, min_value=1)
    parser.integer("account_id", required=required, min_value=1)
    parser.integer("invoice_id", min_value=1)
    # 空字串或只有空白視為沒有內容，存成 null。
    parser.text("merchant", nullable=True)
    parser.text("note", nullable=True)


def _check_row_rules(row, errors):
    """整列的規則：PATCH 時以「舊值 + 新值」合併後的結果檢查。"""
    if row.get("merchant") is None and row.get("note") is None:
        errors["merchant"] = "商家與備註至少要填一個"
        errors["note"] = "商家與備註至少要填一個"
    if (
        row.get("currency") == "TWD"
        and row.get("fx_rate_to_twd") is not None
        and row["fx_rate_to_twd"] != Decimal(1)
    ):
        errors["fx_rate_to_twd"] = "幣別是 TWD 時匯率必須是 1"


def _check_references(row):
    """分類、帳戶、發票（有填時）要存在；花費幣別要等於帳戶幣別。

    不比對發票總額：花費合計與發票總額不同時照樣寫入。
    """
    errors = {}
    if db.session.get(ExpenseCategory, row["category_id"]) is None:
        errors["category_id"] = "找不到這個花費分類"
    account = db.session.get(Account, row["account_id"])
    if account is None:
        errors["account_id"] = "找不到這個帳戶"
    elif account.currency != row["currency"]:
        errors["currency"] = f"帳戶幣別是 {account.currency}，花費幣別必須相同"
    invoice_id = row.get("invoice_id")
    if invoice_id is not None and db.session.get(Invoice, invoice_id) is None:
        errors["invoice_id"] = "找不到這張發票"
    if errors:
        raise ValidationError(errors, "分類、帳戶或發票不存在，或幣別不符")


@bp.get("")
def list_expenses():
    errors = {}
    filters = []

    for field, column in (
        ("account_id", Expense.account_id),
        ("category_id", Expense.category_id),
        ("invoice_id", Expense.invoice_id),
    ):
        raw = request.args.get(field)
        if raw is None:
            continue
        raw = raw.strip()
        if not _POSITIVE_INT_RE.match(raw):
            errors[field] = "必須是正整數"
        else:
            filters.append(column == int(raw))  # 以參數綁定，不拼進 SQL

    dates = {}
    for field in ("date_from", "date_to"):
        raw = request.args.get(field)
        if raw is None:
            continue
        raw = raw.strip()
        try:
            if not _DATE_RE.match(raw):
                raise ValueError
            dates[field] = date.fromisoformat(raw)
        except ValueError:
            errors[field] = "必須是 YYYY-MM-DD 格式的有效日期"
    if "date_from" in dates and "date_to" in dates:
        if dates["date_from"] > dates["date_to"]:
            errors["date_to"] = "結束日期不可以早於開始日期"
    if errors:
        raise ValidationError(errors, "查詢條件有誤")

    # 日期區間以消費日篩選。
    if "date_from" in dates:
        filters.append(Expense.spent_on >= dates["date_from"])
    if "date_to" in dates:
        filters.append(Expense.spent_on <= dates["date_to"])

    expenses = db.session.scalars(
        select(Expense)
        .where(*filters)
        .order_by(Expense.spent_on.desc(), Expense.id.desc())
    ).all()
    return api_response(200, "成功", [expense_to_dict(e) for e in expenses])


@bp.post("")
def create_expense():
    # 只取下面列出的欄位；客戶端送來的 id、created_at、updated_at 不採用。
    parser = Parser(_body_without_nulls())
    _parse_fields(parser, required=True)
    row = dict(parser.values)
    # 欄位錯誤與整列規則一起回報。
    _check_row_rules(row, parser.errors)
    values = parser.finish()

    _check_references(values)

    expense = Expense(**values)
    db.session.add(expense)
    db.session.commit()
    # commit 後屬性過期，序列化時重新 SELECT，回傳的是資料庫實際寫入的那一列。
    return api_response(201, "已新增花費", expense_to_dict(expense))


@bp.get("/<int:expense_id>")
def get_expense(expense_id):
    return api_response(
        200, "成功", expense_to_dict(get_expense_or_404(expense_id))
    )


@bp.patch("/<int:expense_id>")
def update_expense(expense_id):
    expense = get_expense_or_404(expense_id)

    body = _body_without_nulls()
    parser = Parser(body)
    parser.reject(IMMUTABLE_FIELDS, "不可修改")
    for field in body:
        if field not in EDITABLE_FIELDS and field not in IMMUTABLE_FIELDS:
            parser.errors[field] = "不認得這個欄位，可修改：" + "、".join(
                EDITABLE_FIELDS
            )
    _parse_fields(parser, required=False)
    values = parser.finish()

    if not values:
        return api_response(
            400, "沒有可更新的欄位，可修改：" + "、".join(EDITABLE_FIELDS)
        )

    # 以「舊值 + 新值」合併後的整列檢查。
    row = {field: getattr(expense, field) for field in EDITABLE_FIELDS}
    row.update(values)
    errors = {}
    _check_row_rules(row, errors)
    if errors:
        raise ValidationError(errors)
    _check_references(row)

    for field, value in values.items():
        setattr(expense, field, value)
    # 明確寫入，即使新值與舊值相同也會更新時間。
    expense.updated_at = utc_now()
    db.session.commit()
    return api_response(200, "已更新花費", expense_to_dict(expense))
