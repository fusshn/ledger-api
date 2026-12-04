"""月摘要：/api/summary

用台幣看一個月的生活現金流。唯讀，不寫入。

- 入帳合計：received_on 落在該月的 incomes，每列 amount × fx_rate_to_twd 後加總。
  透過 trade_id 從現金股利、減資寫進來的入帳也在這裡，只算這一次。
- 花費合計：spent_on 落在該月的 expenses，每列 amount × fx_rate_to_twd 後加總。
- 投資交易（trades）本身完全不讀：買進、賣出是資產換手，不是生活收支；
  股利與減資的現金若要算進來，要先記成入帳。
"""

import calendar
import re
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from flask import Blueprint, request
from sqlalchemy import func, select

from extensions import db
from models import Expense, Income
from responses import api_response
from validation import ValidationError

bp = Blueprint("summary", __name__, url_prefix="/api/summary")

MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
TWD_QUANT = Decimal("0.0001")


def _parse_month(raw):
    """回傳該月第一天與最後一天；格式不對回 None。"""
    if raw is None:
        return None
    m = MONTH_RE.match(raw.strip())
    if not m:
        return None
    year, month = int(m.group(1)), int(m.group(2))
    if year < 1:
        return None
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def _twd(value):
    return str(Decimal(value).quantize(TWD_QUANT, rounding=ROUND_HALF_UP))


@bp.get("")
def get_summary():
    raw = request.args.get("month")
    if raw is None:
        raise ValidationError({"month": "必填，格式為 YYYY-MM"}, "請提供要查詢的月份")
    month_range = _parse_month(raw)
    if month_range is None:
        raise ValidationError(
            {"month": "格式必須是 YYYY-MM，例如 2026-12"}, "月份格式不正確"
        )
    first, last = month_range
    zero = Decimal(0)

    # 日期以參數綁定，不拼進 SQL。
    income_twd = db.session.scalar(
        select(
            func.coalesce(func.sum(Income.amount * Income.fx_rate_to_twd), zero)
        ).where(Income.received_on >= first, Income.received_on <= last)
    )
    expense_twd = db.session.scalar(
        select(
            func.coalesce(func.sum(Expense.amount * Expense.fx_rate_to_twd), zero)
        ).where(Expense.spent_on >= first, Expense.spent_on <= last)
    )

    month = f"{first.year:04d}-{first.month:02d}"
    return api_response(
        200,
        f"{month} 的收支摘要",
        {
            "month": month,
            "income_twd": _twd(income_twd),
            "expense_twd": _twd(expense_twd),
        },
    )
