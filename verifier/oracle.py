"""独立规则 oracle：不 import 候选应用任何代码，按 TASK.md 文字口径重新实现。

verifier 只通过 HTTP / 浏览器观察候选实现，用本文件独立推算“应该是什么”，
从而避免“实现怎么写就怎么判”的自证循环；随机化用例用固定种子驱动。
"""
from __future__ import annotations

from datetime import date, timedelta

TIER_RANK = {"teacher": 0, "student": 1, "visitor": 2}
TIER_LABEL = {"teacher": "教师", "student": "学生", "visitor": "访客"}


def d(value: str | date) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def iso(day: date) -> str:
    return day.isoformat()


def is_closed(cfg: dict, day: date) -> bool:
    return day.weekday() in set(cfg.get("closed_weekdays", [])) or iso(day) in set(cfg.get("holidays", []))


def roll(cfg: dict, day: date) -> date:
    cur = day
    for _ in range(500):
        if not is_closed(cfg, cur):
            return cur
        cur += timedelta(days=1)
    raise AssertionError("配置的闭馆日覆盖了连续 500 天")


def due_on_borrow(cfg: dict, borrowed_on: str | date) -> str:
    return iso(roll(cfg, d(borrowed_on) + timedelta(days=int(cfg["loan_days"]))))


def due_on_renew(cfg: dict, current_due: str) -> str:
    return iso(roll(cfg, d(current_due) + timedelta(days=int(cfg["renew_days"]))))


def pickup_deadline(cfg: dict, ready_on: str | date) -> str:
    return iso(roll(cfg, d(ready_on) + timedelta(days=int(cfg["pickup_days"]))))


def overdue_days(due_on: str | date, on_day: str | date) -> int:
    return max(0, (d(on_day) - d(due_on)).days)


def fine_cents(cfg: dict, due_on: str | date, on_day: str | date) -> int:
    days = overdue_days(due_on, on_day)
    chargeable = max(0, days - int(cfg["grace_days"]))
    return min(int(cfg["fine_cap_cents"]), chargeable * int(cfg["fine_per_day_cents"]))


def is_blocked(outstanding_cents: int, cfg: dict) -> bool:
    return outstanding_cents > 0 and outstanding_cents >= int(cfg["hold_block_fine_cents"])


def queue_order(members_by_id: dict[int, dict], holds: list[dict]) -> list[dict]:
    """按 TASK.md：tier 优先（教师>学生>访客），同级按 hold id 升序；只看 waiting。"""
    waiting = [h for h in holds if h["status"] == "waiting"]
    return sorted(
        waiting,
        key=lambda h: (TIER_RANK.get(members_by_id[h["member_id"]]["tier"], 99), h["id"]),
    )


def assert_due_equals(actual: str, cfg: dict, borrowed_on: str, note: str = "") -> None:
    expected = due_on_borrow(cfg, d(borrowed_on))
    assert actual == expected, f"到期日不符{(' ' + note) if note else ''}: 期望 {expected}（借出 {borrowed_on}），实际 {actual}"
