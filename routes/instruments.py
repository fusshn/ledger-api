"""投資標的：/api/instruments

只提供查詢、新增，以及由交易算出的持有。不提供刪除：標的被交易參照時，
資料庫也以 RESTRICT 擋下。
"""

from decimal import ROUND_HALF_UP, Decimal

from flask import Blueprint, abort
from sqlalchemy import select

from extensions import db
from holdings import QUANTITY_QUANT, replay
from models import INSTRUMENT_MARKETS, Instrument, Trade
from responses import api_response, decimal_str, iso_datetime
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("instruments", __name__, url_prefix="/api/instruments")

COST_QUANT = Decimal("0.0001")
AVG_COST_QUANT = Decimal("0.000001")


def instrument_to_dict(instrument: Instrument):
    return {
        "id": instrument.id,
        "market": instrument.market,
        "symbol": instrument.symbol,
        "name": instrument.name,
        "currency": instrument.currency,
        "created_at": iso_datetime(instrument.created_at),
        "updated_at": iso_datetime(instrument.updated_at),
    }


def get_instrument_or_404(instrument_id, *, for_update=False):
    stmt = select(Instrument).where(Instrument.id == instrument_id)
    if for_update:
        stmt = stmt.with_for_update()
    instrument = db.session.scalar(stmt)
    if instrument is None:
        abort(404, description="找不到這個投資標的")
    return instrument


def active_trades(instrument_id):
    """這個標的所有未作廢的交易。"""
    return db.session.scalars(
        select(Trade).where(
            Trade.instrument_id == instrument_id, Trade.voided_at.is_(None)
        )
    ).all()


def _q(value, quant):
    return None if value is None else str(value.quantize(quant, rounding=ROUND_HALF_UP))


@bp.get("")
def list_instruments():
    instruments = db.session.scalars(
        select(Instrument).order_by(Instrument.market, Instrument.symbol)
    ).all()
    return api_response(200, "成功", [instrument_to_dict(i) for i in instruments])


@bp.post("")
def create_instrument():
    # 只取下面列出的欄位；客戶端送來的 id、created_at、updated_at 一律不採用。
    parser = Parser(get_json_object())
    parser.choice("market", INSTRUMENT_MARKETS, required=True)
    parser.text("symbol", required=True)
    parser.text("name", required=True)
    parser.currency("currency", required=True)
    values = parser.finish()

    exists = db.session.scalar(
        select(Instrument.id)
        .where(
            Instrument.market == values["market"],
            Instrument.symbol == values["symbol"],
        )
        .limit(1)
    )
    if exists is not None:
        raise ValidationError(
            {"symbol": "這個市場已經有相同代號的標的"}, "標的代號重複"
        )

    instrument = Instrument(**values)
    db.session.add(instrument)
    db.session.commit()
    return api_response(201, "已新增投資標的", instrument_to_dict(instrument))


@bp.get("/<int:instrument_id>")
def get_instrument(instrument_id):
    return api_response(
        200, "成功", instrument_to_dict(get_instrument_or_404(instrument_id))
    )


@bp.get("/<int:instrument_id>/holding")
def get_holding(instrument_id):
    """所有帳戶合計的持有。忽略作廢的交易，依 traded_on、id 重播。"""
    instrument = get_instrument_or_404(instrument_id)
    trades = active_trades(instrument.id)
    holding = replay(trades)
    return api_response(
        200,
        "成功",
        {
            "instrument_id": instrument.id,
            "currency": instrument.currency,
            "quantity": _q(holding.quantity, QUANTITY_QUANT),
            "average_cost": _q(holding.average_cost, AVG_COST_QUANT),
            "total_cost": _q(holding.total_cost, COST_QUANT),
            "trade_count": len(trades),
        },
    )
