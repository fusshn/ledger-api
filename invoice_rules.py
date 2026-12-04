"""統一發票的期別與對獎規則。純函式，不碰資料庫，也不匯入 app。

期別：開立日的月份決定，1–2 月是 YYYY-01，3–4 月是 YYYY-03，…，11–12 月是 YYYY-11。
API 對外用 YYYY-MM；資料庫 draw_periods.period_key 存 YYYYMM（見遷移的 CHECK）。

對獎：只拿發票號碼的 8 碼數字比對（去掉前兩碼英文）。每個獎別比對末幾碼是
規則，寫在這裡；獎金是資料，只從 draw_prizes.amount 讀，不寫在程式裡。
"""

import re
from datetime import date

PERIOD_RE = re.compile(r"^(\d{4})-?(01|03|05|07|09|11)$")

# 獎別 → 比對發票號碼末幾碼。
TIER_MATCH_DIGITS = {
    "special": 8,
    "grand": 8,
    "first": 8,
    "second": 7,
    "third": 6,
    "fourth": 5,
    "fifth": 4,
    "sixth": 3,
    "extra_sixth": 3,
}
# 二獎到六獎由頭獎號碼的末幾碼構成：可以直接存頭獎 8 碼，也可以只存末幾碼。
DERIVED_FROM_FIRST = ("second", "third", "fourth", "fifth", "sixth")

TIER_NAMES = {
    "special": "特別獎",
    "grand": "特獎",
    "first": "頭獎",
    "second": "二獎",
    "third": "三獎",
    "fourth": "四獎",
    "fifth": "五獎",
    "sixth": "六獎",
    "extra_sixth": "增開六獎",
}


def period_start(issued_on: date) -> date:
    """開立日所屬期別的第一天。"""
    month = issued_on.month if issued_on.month % 2 == 1 else issued_on.month - 1
    return date(issued_on.year, month, 1)


def period_range(start: date):
    """期別涵蓋的日期區間 [start, end)：兩個月。"""
    month = start.month + 2
    year = start.year + (month > 12)
    return start, date(year, month - 12 if month > 12 else month, 1)


def period_key_of(issued_on: date) -> str:
    """API 用的期別字串 YYYY-MM。"""
    start = period_start(issued_on)
    return f"{start.year:04d}-{start.month:02d}"


def parse_period_key(raw):
    """接受 YYYY-MM 或 YYYYMM（月份須為奇數月）。回傳該期第一天，不合格回 None。"""
    if not isinstance(raw, str):
        return None
    m = PERIOD_RE.match(raw.strip())
    if not m:
        return None
    year = int(m.group(1))
    if year < 1:
        return None
    return date(year, int(m.group(2)), 1)


def to_db_period_key(start: date) -> str:
    return f"{start.year:04d}{start.month:02d}"


def from_db_period_key(value: str) -> str:
    value = value.strip()
    return f"{value[:4]}-{value[4:]}"


def valid_matching_number(tier, number) -> str | None:
    """檢查獎號長度。合格回 None，不合格回原因。"""
    if not isinstance(number, str) or not number.isascii() or not number.isdigit():
        return "必須是數字字串"
    need = TIER_MATCH_DIGITS[tier]
    if tier in DERIVED_FROM_FIRST:
        if len(number) not in (8, need):
            return f"{TIER_NAMES[tier]}請填頭獎 8 碼或末 {need} 碼"
    elif len(number) != need:
        return f"{TIER_NAMES[tier]}必須是 {need} 碼數字"
    return None


def best_prize(invoice_number: str, prizes):
    """回傳這張發票對到的獎（draw_prizes 列），沒中回 None。

    同時符合多個獎時取獎金最高的那一個。
    """
    digits = invoice_number.strip()[2:]
    best = None
    for prize in prizes:
        n = TIER_MATCH_DIGITS[prize.tier]
        number = prize.matching_number.strip()
        if digits[-n:] == number[-n:] and (best is None or prize.amount > best.amount):
            best = prize
    return best
