"""入帳：/api/incomes

入帳表示錢進入某個帳戶。這裡只記錄入帳，不對獎；invoice_id 由對獎流程寫入，
這支 API 不接受、也不修改它。不提供刪除。
"""

import re
from datetime import date
from decimal import Decimal

from flask import Blueprint, abort, request
from sqlalchemy import select

from extensions import db
from models import Account, Income, IncomeCategory, utc_now
from responses import api_response, decimal_str, iso_date, iso_datetime
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("incomes", __name__, url_prefix="/api/incomes")

AMOUNT_DIGITS = {"int_digits": 14, "scale": 4}  # numeric(18,4)
FX_RATE_DIGITS = {"int_digits": 10, "scale": 8}  # numeric(18,8)

EDITABLE_FIELDS = (
    "received_on",
    "amount",
    "currency",
    "fx_rate_to_twd",
    "category_id",
    "account_id",
    "source",
    "note",
)
IMMUTABLE_FIELDS = ("id", "invoice_id", "trade_id", "created_at", "updated_at")
# 送 JSON null 等同沒送這個欄位。
NULL_MEANS_OMITTED = ("source", "note")

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_POSITIVE_INT_RE = re.compile(r"^[1-9][0-9]{0,18}$")


def income_to_dict(income: Income):
    return {
        "id": income.id,
        "received_on": iso_date(income.received_on),
        "amount": decimal_str(income.amount),
        "currency": income.currency,
        "fx_rate_to_twd": decimal_str(income.fx_rate_to_twd),
        "category_id": income.category_id,
        "account_id": income.account_id,
        "source": income.source,
        "note": income.note,
        "invoice_id": income.invoice_id,
        "trade_id": income.trade_id,
        "created_at": iso_datetime(income.created_at),
        "updated_at": iso_datetime(income.updated_at),
    }


def get_income_or_404(income_id):
    income = db.session.get(Income, income_id)
    if income is None:
        abort(404, description="找不到這筆入帳")
    return income


def _body_without_null_text():
    body = get_json_object()
    return {
        k: v for k, v in body.items() if not (k in NULL_MEANS_OMITTED and v is None)
    }


def _parse_fields(parser, *, required):
    parser.date("received_on", required=required)
    parser.decimal("amount", required=required, positive=True, **AMOUNT_DIGITS)
    parser.currency("currency", required=required)
    parser.decimal(
        "fx_rate_to_twd", required=required, positive=True, **FX_RATE_DIGITS
    )
    parser.integer("category_id", required=required, min_value=1)
    parser.integer("account_id", required=required, min_value=1)
    # 空字串或只有空白視為沒有內容，存成 null。
    parser.text("source", nullable=True)
    parser.text("note", nullable=True)


def _check_row_rules(row, errors):
    """整列的規則：PATCH 時以「舊值 + 新值」合併後的結果檢查。"""
    if row["source"] is None and row["note"] is None:
        errors["source"] = "來源與備註至少要填一個"
        errors["note"] = "來源與備註至少要填一個"
    if (
        row["currency"] == "TWD"
        and row["fx_rate_to_twd"] is not None
        and row["fx_rate_to_twd"] != Decimal(1)
    ):
        errors["fx_rate_to_twd"] = "幣別是 TWD 時匯率必須是 1"


def _check_references(row, errors):
    """分類與帳戶要存在；入帳幣別要等於帳戶幣別（金額是帳戶幣別的金額）。"""
    if db.session.get(IncomeCategory, row["category_id"]) is None:
        errors["category_id"] = "找不到這個入帳分類"
    account = db.session.get(Account, row["account_id"])
    if account is None:
        errors["account_id"] = "找不到這個帳戶"
    elif account.currency != row["currency"]:
        errors["currency"] = (
            f"帳戶幣別是 {account.currency}，入帳幣別必須相同"
        )


@bp.get("")
def list_incomes():
    errors = {}
    filters = []

    for field, column in (
        ("account_id", Income.account_id),
        ("category_id", Income.category_id),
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

    if "date_from" in dates:
        filters.append(Income.received_on >= dates["date_from"])
    if "date_to" in dates:
        filters.append(Income.received_on <= dates["date_to"])

    incomes = db.session.scalars(
        select(Income)
        .where(*filters)
        .order_by(Income.received_on.desc(), Income.id.desc())
    ).all()
    return api_response(200, "成功", [income_to_dict(i) for i in incomes])


@bp.post("")
def create_income():
    # 只取下面列出的欄位；客戶端送來的 id、created_at、updated_at、invoice_id 不採用。
    parser = Parser(_body_without_null_text())
    _parse_fields(parser, required=True)
    row = {
        **parser.values,
        "source": parser.values.get("source"),
        "note": parser.values.get("note"),
    }
    # 欄位錯誤與整列規則一起回報。
    _check_row_rules(row, parser.errors)
    parser.finish()

    errors = {}
    _check_references(row, errors)
    if errors:
        raise ValidationError(errors, "分類或帳戶不存在，或幣別不符")

    income = Income(**row)
    db.session.add(income)
    db.session.commit()
    # commit 後屬性過期，序列化時重新 SELECT，回傳的是資料庫實際寫入的那一列。
    return api_response(201, "已新增入帳", income_to_dict(income))


@bp.get("/<int:income_id>")
def get_income(income_id):
    return api_response(200, "成功", income_to_dict(get_income_or_404(income_id)))


@bp.patch("/<int:income_id>")
def update_income(income_id):
    income = get_income_or_404(income_id)

    body = _body_without_null_text()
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
    row = {field: getattr(income, field) for field in EDITABLE_FIELDS}
    row.update(values)
    errors = {}
    _check_row_rules(row, errors)
    if errors:
        raise ValidationError(errors)
    _check_references(row, errors)
    if errors:
        raise ValidationError(errors, "分類或帳戶不存在，或幣別不符")

    for field, value in values.items():
        setattr(income, field, value)
    # 明確寫入，即使新值與舊值相同也會更新時間。
    income.updated_at = utc_now()
    db.session.commit()
    return api_response(200, "已更新入帳", income_to_dict(income))
