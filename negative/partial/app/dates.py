"""日期规则：闭馆日顺延、罚款计算（v2 新增）。

闭馆日只影响到期日 / 取书截止日的计算，不会禁止接口调用。
"""
from __future__ import annotations

from datetime import date, timedelta

from .config import LibraryConfig

MAX_ROLL_DAYS = 400


def roll_to_open_day(cfg: LibraryConfig, day: date) -> date:
    """若 day 落在闭馆日，则顺延到下一个开馆日（含当天检查）。"""
    cur = day
    for _ in range(MAX_ROLL_DAYS):
        if not cfg.is_closed(cur):
            return cur
        cur += timedelta(days=1)
    raise ValueError("配置的闭馆日覆盖了连续 400 天，无法找到开馆日")


def due_date_for_borrow(cfg: LibraryConfig, borrowed_on: date) -> date:
    return roll_to_open_day(cfg, borrowed_on + timedelta(days=cfg.loan_days))


def due_date_for_renew(cfg: LibraryConfig, current_due_on: date) -> date:
    return roll_to_open_day(cfg, current_due_on + timedelta(days=cfg.renew_days))


def pickup_deadline_for(cfg: LibraryConfig, ready_on: date) -> date:
    return roll_to_open_day(cfg, ready_on + timedelta(days=cfg.pickup_days))


def overdue_days(due_on: date, on_day: date) -> int:
    return max(0, (on_day - due_on).days)


def fine_cents(cfg: LibraryConfig, due_on: date, on_day: date) -> int:
    """罚款 = min(单笔上限, max(0, 逾期天数 - 宽限天数) × 每日金额)。"""
    days = overdue_days(due_on, on_day)
    chargeable = max(0, days - cfg.grace_days)
    return min(max(0, cfg.fine_cap_cents), chargeable * max(0, cfg.fine_per_day_cents))
