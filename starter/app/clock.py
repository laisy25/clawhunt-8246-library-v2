"""业务时钟：所有日期计算都通过这里取“今天”，便于固定日期复现。"""
from __future__ import annotations

import os
from datetime import date


def today() -> date:
    raw = os.environ.get("LIB_TODAY")
    if raw:
        return date.fromisoformat(raw)
    return date.today()
