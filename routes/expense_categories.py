"""花費分類：/api/expense-categories

只提供查詢、新增、修改。不提供刪除：分類底下可能已有花費，
刪除會讓那些花費失去分類（資料庫也以 RESTRICT 擋下）。
"""

from flask import Blueprint, abort
from sqlalchemy import select

from extensions import db
from models import ExpenseCategory, utc_now
from responses import api_response, iso_datetime
from validation import Parser, ValidationError, get_json_object

bp = Blueprint("expense_categories", __name__, url_prefix="/api/expense-categories")

EDITABLE_FIELDS = ("name", "description")


def category_to_dict(category: ExpenseCategory):
    return {
        "id": category.id,
        "name": category.name,
        "description": category.description,
        "created_at": iso_datetime(category.created_at),
        "updated_at": iso_datetime(category.updated_at),
    }


def get_category_or_404(category_id):
    category = db.session.get(ExpenseCategory, category_id)
    if category is None:
        abort(404, description="找不到這個花費分類")
    return category


def _check_name_unique(name, exclude_id=None):
    """先查一次給出清楚的訊息；同時寫入的競態仍由資料庫唯一約束把關。"""
    stmt = select(ExpenseCategory.id).where(ExpenseCategory.name == name)
    if exclude_id is not None:
        stmt = stmt.where(ExpenseCategory.id != exclude_id)
    if db.session.scalar(stmt.limit(1)) is not None:
        raise ValidationError({"name": "分類名稱已經存在"}, "分類名稱已經存在")


@bp.get("")
def list_categories():
    categories = db.session.scalars(
        select(ExpenseCategory).order_by(ExpenseCategory.id)
    ).all()
    return api_response(200, "成功", [category_to_dict(c) for c in categories])


@bp.post("")
def create_category():
    # 只取下面列出的欄位；客戶端送來的 id、created_at、updated_at 一律不採用。
    parser = Parser(get_json_object())
    name = parser.text("name", required=True)
    parser.text("description", nullable=True)
    values = parser.finish()

    _check_name_unique(name)

    category = ExpenseCategory(**values)
    db.session.add(category)
    db.session.commit()
    return api_response(201, "已新增花費分類", category_to_dict(category))


@bp.get("/<int:category_id>")
def get_category(category_id):
    return api_response(
        200, "成功", category_to_dict(get_category_or_404(category_id))
    )


@bp.patch("/<int:category_id>")
def update_category(category_id):
    category = get_category_or_404(category_id)

    body = get_json_object()
    parser = Parser(body)
    # 只認得名稱與說明。其他欄位（主鍵、時間戳、或任何像是要刪除、封存的旗標）
    # 一律退回，不會被默默忽略，也不會被當成刪除。
    for field in body:
        if field not in EDITABLE_FIELDS:
            parser.errors[field] = "不可修改，可修改：" + "、".join(EDITABLE_FIELDS)
    name = parser.text("name")
    parser.text("description", nullable=True)
    values = parser.finish()

    if not values:
        return api_response(
            400, "沒有可更新的欄位，可修改：" + "、".join(EDITABLE_FIELDS)
        )
    if name is not None:
        _check_name_unique(name, exclude_id=category.id)

    for field, value in values.items():
        setattr(category, field, value)
    category.updated_at = utc_now()
    db.session.commit()
    return api_response(200, "已更新花費分類", category_to_dict(category))
