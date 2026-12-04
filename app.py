"""個人記帳本 RESTful API。

目前有健康檢查、帳戶（/api/accounts）、移轉（/api/transfers）、
入帳分類（/api/income-categories）、入帳（/api/incomes）、
花費分類（/api/expense-categories）、花費（/api/expenses）、
發票（/api/invoices）、開獎（/api/draw-periods）、
投資標的（/api/instruments）、投資交易（/api/trades）與月摘要（/api/summary）。
資料表設計見 docs/資料表設計.md。
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from werkzeug.exceptions import HTTPException, NotFound

import cors
from cors import register_cors
from database_url import normalize_database_url
from extensions import db
from responses import api_response, now_iso
from routes import register_blueprints
from validation import ValidationError

# 資料庫約束名稱 → 回給呼叫端的說明。名稱與 models.py、遷移檔一致。
CONSTRAINT_MESSAGES = {
    "uq_accounts_name": ("name", "帳戶名稱已經存在"),
    "fk_transfers_from_account_id": ("from_account_id", "找不到這個帳戶"),
    "fk_transfers_to_account_id": ("to_account_id", "找不到這個帳戶"),
    "uq_income_categories_name": ("name", "分類名稱已經存在"),
    "ck_income_categories_name_not_blank": ("name", "分類名稱不可以是空白"),
    "fk_incomes_category_id": ("category_id", "找不到這個入帳分類"),
    "fk_incomes_account_id": ("account_id", "找不到這個帳戶"),
    "ck_incomes_amount_positive": ("amount", "金額必須大於 0"),
    "ck_incomes_currency": ("currency", "必須是三碼英文幣別，例如 TWD"),
    "ck_incomes_fx_rate_positive": ("fx_rate_to_twd", "匯率必須大於 0"),
    "ck_incomes_twd_rate_one": ("fx_rate_to_twd", "幣別是 TWD 時匯率必須是 1"),
    "ck_incomes_source_or_note": ("source", "來源與備註至少要填一個"),
    "uq_expense_categories_name": ("name", "分類名稱已經存在"),
    "ck_expense_categories_name_not_blank": ("name", "分類名稱不可以是空白"),
    "fk_expenses_category_id": ("category_id", "找不到這個花費分類"),
    "fk_expenses_account_id": ("account_id", "找不到這個帳戶"),
    "fk_expenses_invoice_id": ("invoice_id", "找不到這張發票"),
    "ck_expenses_amount_positive": ("amount", "金額必須大於 0"),
    "ck_expenses_currency": ("currency", "必須是三碼英文幣別，例如 TWD"),
    "ck_expenses_fx_rate_positive": ("fx_rate_to_twd", "匯率必須大於 0"),
    "ck_expenses_twd_rate_one": ("fx_rate_to_twd", "幣別是 TWD 時匯率必須是 1"),
    "ck_expenses_merchant_or_note": ("merchant", "商家與備註至少要填一個"),
    "uq_incomes_invoice_id": ("invoice_id", "這張發票的獎金已經入帳過了"),
    "fk_incomes_invoice_id": ("invoice_id", "找不到這張發票"),
    "uq_invoices_number": ("number", "這個發票號碼已經記過了"),
    "ck_invoices_number": ("number", "必須是兩碼大寫英文加八碼數字"),
    "ck_invoices_amount_positive": ("amount", "金額必須大於 0"),
    "ck_invoices_kind": ("kind", "只能是 paper 或 electronic"),
    "ck_invoices_currency": ("currency", "必須是三碼英文幣別，例如 TWD"),
    "ck_invoices_fx_rate_positive": ("fx_rate_to_twd", "匯率必須大於 0"),
    "ck_invoices_twd_rate_one": ("fx_rate_to_twd", "幣別是 TWD 時匯率必須是 1"),
    "ck_invoices_random_code": ("random_code", "必須是 4 碼數字"),
    "ck_invoices_seller_ban": ("seller_ban", "必須是 8 碼數字"),
    "ck_invoices_prize_status": ("prize_status", "中獎狀態不正確"),
    "fk_invoice_items_invoice_id": ("invoice_id", "找不到這張發票"),
    "ck_invoice_items_name_not_blank": ("name", "品名不可以是空白"),
    "ck_invoice_items_quantity_positive": ("quantity", "數量必須大於 0"),
    "ck_invoice_items_unit_price_positive": ("unit_price", "單價必須大於 0"),
    "ck_invoice_items_line_amount_positive": ("line_amount", "小計必須大於 0"),
    "uq_draw_periods_period_key": ("period_key", "這一期已經建立過了"),
    "ck_draw_periods_period_key": ("period_key", "期別格式不正確"),
    "uq_draw_prizes_period_tier_number": ("matching_number", "這一期的這個獎別已經有這組號碼"),
    "fk_draw_prizes_draw_period_id": ("draw_period_id", "找不到這一期開獎"),
    "ck_draw_prizes_tier": ("tier", "獎別不正確"),
    "ck_draw_prizes_matching_number": ("matching_number", "獎號必須是 3 到 8 碼數字"),
    "ck_draw_prizes_amount_non_negative": ("amount", "獎金不可以是負數"),
    "uq_incomes_trade_id": ("trade_id", "這筆交易已經記過入帳了"),
    "fk_incomes_trade_id": ("trade_id", "找不到這筆交易"),
    "ck_incomes_invoice_or_trade": ("trade_id", "一筆入帳不能同時是發票獎金與投資現金"),
    "uq_instruments_market_symbol": ("symbol", "這個市場已經有相同代號的標的"),
    "ck_instruments_market": ("market", "市場只能是 tw_stock、us_stock、fund、other"),
    "ck_instruments_symbol_not_blank": ("symbol", "代號不可以是空白"),
    "ck_instruments_name_not_blank": ("name", "名稱不可以是空白"),
    "ck_instruments_currency": ("currency", "必須是三碼英文幣別，例如 TWD"),
    "fk_trades_instrument_id": ("instrument_id", "找不到這個投資標的"),
    "fk_trades_account_id": ("account_id", "找不到這個帳戶"),
    "ck_trades_trade_type": ("trade_type", "交易種類不正確"),
    "ck_trades_quantity_positive": ("quantity", "數量必須大於 0"),
    "ck_trades_price_non_negative": ("price", "價格不可以是負數"),
    "ck_trades_cash_amount_non_negative": ("cash_amount", "現金金額不可以是負數"),
    "ck_trades_ratio_positive": ("ratio", "比例必須大於 0"),
    "ck_trades_fee_non_negative": ("fee", "手續費不可以是負數"),
    "ck_trades_tax_non_negative": ("tax", "稅不可以是負數"),
    "ck_trades_currency": ("currency", "必須是三碼英文幣別，例如 TWD"),
    "ck_trades_fx_rate_positive": ("fx_rate_to_twd", "匯率必須大於 0"),
    "ck_trades_twd_rate_one": ("fx_rate_to_twd", "幣別是 TWD 時匯率必須是 1"),
}
# 這些約束被違反時固定回 400，不用 SQLSTATE 預設的 409／422。
CONSTRAINT_STATUS = {
    "uq_income_categories_name": 400,
    "fk_incomes_category_id": 400,
    "fk_incomes_account_id": 400,
    "uq_expense_categories_name": 400,
    "fk_expenses_category_id": 400,
    "fk_expenses_account_id": 400,
    "fk_expenses_invoice_id": 400,
    "uq_incomes_invoice_id": 400,
    "fk_incomes_invoice_id": 400,
    "uq_invoices_number": 400,
    "fk_invoice_items_invoice_id": 400,
    "uq_draw_periods_period_key": 400,
    "uq_draw_prizes_period_tier_number": 400,
    "fk_draw_prizes_draw_period_id": 400,
    "uq_incomes_trade_id": 400,
    "fk_incomes_trade_id": 400,
    "uq_instruments_market_symbol": 400,
    "fk_trades_instrument_id": 400,
    "fk_trades_account_id": 400,
}
# PostgreSQL SQLSTATE → HTTP 狀態碼
SQLSTATE_STATUS = {
    "23505": (409, "資料重複"),  # unique_violation
    "23503": (422, "參照的資料不存在或仍被使用"),  # foreign_key_violation
    "23514": (400, "輸入資料不符合規則"),  # check_violation
    "23502": (400, "缺少必填欄位"),  # not_null_violation
}


def _web_origins():
    """WEB_ORIGIN 可寫多個來源，以逗號分隔；去掉空白與結尾斜線。

    例：WEB_ORIGIN=https://xxx.github.io/, http://127.0.0.1:8000
    瀏覽器送來的 Origin 只有 scheme://host[:port]，不含路徑與結尾斜線，
    所以 https://xxx.github.io/repo 也只取 https://xxx.github.io 來比對。
    """
    origins = set()
    for item in os.environ.get("WEB_ORIGIN", "").split(","):
        item = item.strip().rstrip("/")
        if not item:
            continue
        parts = item.split("/")
        if len(parts) >= 3 and parts[0].endswith(":"):  # 去掉路徑，只留 scheme://host[:port]
            item = "/".join(parts[:3])
        origins.add(item.lower())
    return origins


def _is_allowed_origin(origin):
    if not origin:
        return False
    if cors.LOCAL_ORIGIN.match(origin):
        return True
    return origin.lower() in _web_origins()


# cors.py 的 after_request 透過模組層級名稱呼叫 is_allowed_origin，
# 在這裡換成支援多個來源的版本（cors.py 原本只比對單一字串）。
cors.is_allowed_origin = _is_allowed_origin


def create_app():
    app = Flask(__name__)
    app.json.ensure_ascii = False  # 讓中文直接顯示，而非 \uXXXX 跳脫字元
    # app.url_map.strict_slashes = False  # 網址結尾多一個斜線也能對到路由

    # 本機開發：把專案目錄 .env 的值載入環境變數。
    # override=False：程序環境已經有的變數優先，.env 不會蓋掉它。
    # Vercel 上沒有 .env，這行不做任何事，照樣讀平台設定的環境變數。
    load_dotenv(Path(__file__).resolve().parent / ".env", override=False)

    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError(
            "缺少環境變數 DATABASE_URL。請設定 PostgreSQL 連線字串後再啟動，"
            "格式見 .env.example。"
        )

    app.config["SQLALCHEMY_DATABASE_URI"] = normalize_database_url(database_url)
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,  # 取用連線前先確認它還活著
        "connect_args": {"connect_timeout": 5},  # 連不上時 5 秒內放棄
    }
    db.init_app(app)

    register_cors(app)  # 給 ledger-web 畫面的跨來源請求，見 cors.py
    register_routes(app)
    register_blueprints(app)
    register_error_handlers(app)
    return app


def register_routes(app):
    @app.get("/api/health")
    def health_check():
        # 不查資料庫：資料庫離線時這裡仍回 200。
        return api_response(
            200,
            "伺服器運作正常，測試正常可以進行其他任務。",
            {"status": "ok", "time": now_iso()},
        )

    @app.get("/api/health/db")
    def health_check_db():
        try:
            with db.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
        except Exception:
            # 原始錯誤只寫進伺服器日誌，不回給呼叫端。
            app.logger.exception("資料庫健康檢查失敗")
            return api_response(500, "資料庫暫時連不上")
        return api_response(200, "資料庫連線正常", {"status": "ok"})


def register_error_handlers(app):
    @app.errorhandler(404)
    def handle_not_found(e):
        # 路由用 abort(404, description=...) 指定的訊息照原樣回傳。
        if e.description and e.description != NotFound.description:
            return api_response(404, e.description)
        return api_response(404, "找不到這一筆")

    @app.errorhandler(ValidationError)
    def handle_validation_error(e):
        return api_response(e.status, e.message, {"errors": e.errors})

    @app.errorhandler(IntegrityError)
    def handle_integrity_error(e):
        # API 先檢查過，這裡處理的是同時寫入等少數情況，交由資料庫約束把關。
        db.session.rollback()
        orig = getattr(e, "orig", None)
        sqlstate = getattr(orig, "sqlstate", None)
        diag = getattr(orig, "diag", None)
        constraint = getattr(diag, "constraint_name", None)
        status, message = SQLSTATE_STATUS.get(sqlstate, (500, "伺服器內部錯誤"))
        if status == 500:
            app.logger.exception("Unhandled integrity error")
            return api_response(status, message)
        status = CONSTRAINT_STATUS.get(constraint, status)
        errors = None
        if constraint in CONSTRAINT_MESSAGES:
            field, reason = CONSTRAINT_MESSAGES[constraint]
            errors = {field: reason}
            message = reason
        elif constraint:
            errors = {"constraint": constraint}
        return api_response(status, message, {"errors": errors} if errors else None)

    @app.errorhandler(OperationalError)
    def handle_operational_error(_e):
        # 連不上資料庫、連線中斷或逾時。原始錯誤只寫進伺服器日誌。
        db.session.rollback()
        app.logger.exception("資料庫操作失敗")
        return api_response(500, "資料庫暫時連不上，請稍後再試")

    @app.errorhandler(HTTPException)
    def handle_http_exception(e):
        return api_response(e.code, e.description)

    @app.errorhandler(Exception)
    def handle_unexpected_exception(_e):
        app.logger.exception("Unhandled exception")
        return api_response(500, "伺服器內部錯誤")


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
