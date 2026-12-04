"""開獎期別、獎號與對獎：/api/draw-periods

獎金是資料，只存在 draw_prizes.amount；程式只決定「比對末幾碼」。
"""

from flask import Blueprint, abort
from sqlalchemy import select

from extensions import db
from invoice_rules import (
    best_prize,
    from_db_period_key,
    parse_period_key,
    period_range,
    to_db_period_key,
    valid_matching_number,
)
from models import DRAW_PRIZE_TIERS, DrawPeriod, DrawPrize, Invoice, utc_now
from responses import api_response, decimal_str, iso_datetime
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("draws", __name__, url_prefix="/api/draw-periods")

AMOUNT_DIGITS = {"int_digits": 14, "scale": 4}  # numeric(18,4)
# 對獎時會重新判定的狀態；void（作廢）與 claimed（已入帳）不動。
CHECKABLE_STATUSES = ("unchecked", "lost", "won")


def period_to_dict(period: DrawPeriod, prizes=()):
    return {
        "id": period.id,
        "period_key": from_db_period_key(period.period_key),
        "prizes": [prize_to_dict(p) for p in prizes],
        "created_at": iso_datetime(period.created_at),
        "updated_at": iso_datetime(period.updated_at),
    }


def prize_to_dict(prize: DrawPrize):
    return {
        "id": prize.id,
        "draw_period_id": prize.draw_period_id,
        "tier": prize.tier,
        "matching_number": prize.matching_number,
        "amount": decimal_str(prize.amount),
        "created_at": iso_datetime(prize.created_at),
        "updated_at": iso_datetime(prize.updated_at),
    }


def get_period_or_404(period_id):
    period = db.session.get(DrawPeriod, period_id)
    if period is None:
        abort(404, description="找不到這一期開獎")
    return period


@bp.post("")
def create_period():
    body = get_json_object()
    raw = body.get("period_key")
    if raw is None:
        raise ValidationError({"period_key": "必填"})
    start = parse_period_key(raw)
    if start is None:
        raise ValidationError(
            {"period_key": "必須是 YYYY-MM，月份為 01、03、05、07、09、11"}
        )
    key = to_db_period_key(start)

    exists = db.session.scalar(
        select(DrawPeriod.id).where(DrawPeriod.period_key == key).limit(1)
    )
    if exists is not None:
        raise ValidationError({"period_key": "這一期已經建立過了"}, "期別重複")

    period = DrawPeriod(period_key=key)
    db.session.add(period)
    db.session.commit()
    return api_response(201, "已建立開獎期別", period_to_dict(period))


@bp.post("/<int:period_id>/prizes")
def create_prize(period_id):
    period = get_period_or_404(period_id)

    parser = Parser(get_json_object())
    tier = parser.choice("tier", DRAW_PRIZE_TIERS, required=True)
    number = parser.text("matching_number", required=True)
    parser.decimal("amount", required=True, positive=True, **AMOUNT_DIGITS)
    if tier is not None and number is not None:
        reason = valid_matching_number(tier, number)
        if reason:
            parser.errors["matching_number"] = reason
    values = parser.finish()

    exists = db.session.scalar(
        select(DrawPrize.id)
        .where(
            DrawPrize.draw_period_id == period.id,
            DrawPrize.tier == values["tier"],
            DrawPrize.matching_number == values["matching_number"],
        )
        .limit(1)
    )
    if exists is not None:
        raise ValidationError(
            {"matching_number": "這一期的這個獎別已經有這組號碼"}, "獎號重複"
        )

    prize = DrawPrize(draw_period_id=period.id, **values)
    db.session.add(prize)
    db.session.commit()
    return api_response(201, "已新增獎號", prize_to_dict(prize))


@bp.post("/<int:period_id>/check")
def check_period(period_id):
    """對這一期開立、未作廢、尚未領獎的發票，依資料表的獎號重新判定中獎狀態。"""
    period = get_period_or_404(period_id)
    prizes = db.session.scalars(
        select(DrawPrize).where(DrawPrize.draw_period_id == period.id)
    ).all()
    if not prizes:
        # 沒有獎號就對獎，會把所有發票誤標成沒中。
        raise ValidationError(
            {"prizes": "這一期還沒有獎號"}, "這一期還沒有登記獎號，無法對獎"
        )

    begin, end = period_range(parse_period_key(period.period_key))
    invoices = db.session.scalars(
        select(Invoice)
        .where(
            Invoice.issued_on >= begin,
            Invoice.issued_on < end,
            Invoice.prize_status.in_(CHECKABLE_STATUSES),
        )
        .order_by(Invoice.id)
        .with_for_update()
    ).all()

    won = []
    now = utc_now()
    for invoice in invoices:
        prize = best_prize(invoice.number, prizes)
        status = "won" if prize is not None else "lost"
        if invoice.prize_status != status:
            invoice.prize_status = status
            invoice.updated_at = now
        if prize is not None:
            won.append(
                {
                    "invoice_id": invoice.id,
                    "number": invoice.number,
                    "tier": prize.tier,
                    "amount": decimal_str(prize.amount),
                }
            )
    db.session.commit()

    return api_response(
        200,
        f"已對獎 {len(invoices)} 張，中獎 {len(won)} 張",
        {
            "period_key": from_db_period_key(period.period_key),
            "checked_count": len(invoices),
            "won_count": len(won),
            "won": won,
        },
    )

