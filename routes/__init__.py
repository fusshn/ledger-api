"""API 路由。每個資源一個 Blueprint，由 register_blueprints 掛到 app。"""

from routes.accounts import bp as accounts_bp
from routes.draws import bp as draws_bp
from routes.expense_categories import bp as expense_categories_bp
from routes.expenses import bp as expenses_bp
from routes.income_categories import bp as income_categories_bp
from routes.incomes import bp as incomes_bp
from routes.instruments import bp as instruments_bp
from routes.invoices import bp as invoices_bp
from routes.summary import bp as summary_bp
from routes.trades import bp as trades_bp
from routes.transfers import bp as transfers_bp


def register_blueprints(app):
    app.register_blueprint(accounts_bp)
    app.register_blueprint(transfers_bp)
    app.register_blueprint(income_categories_bp)
    app.register_blueprint(incomes_bp)
    app.register_blueprint(expense_categories_bp)
    app.register_blueprint(expenses_bp)
    app.register_blueprint(invoices_bp)
    app.register_blueprint(draws_bp)
    app.register_blueprint(instruments_bp)
    app.register_blueprint(trades_bp)
    app.register_blueprint(summary_bp)
