"""运行配置与环境变量（v2）。

约定（v1 起沿用，不要改坏）：
- LIB_CONFIG   配置文件路径，默认 <项目根>/config/library.json
- LIB_DATA_DIR 数据目录，默认 <项目根>/data；数据库为 <数据目录>/library.db
- LIB_TODAY    业务日期（YYYY-MM-DD），用于测试与复现；未设置时取服务器本地日期
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent

TIER_RANK = {"teacher": 0, "student": 1, "visitor": 2}


def data_dir() -> Path:
    raw = os.environ.get("LIB_DATA_DIR")
    return Path(raw).resolve() if raw else (ROOT / "data").resolve()


def config_path() -> Path:
    raw = os.environ.get("LIB_CONFIG")
    return Path(raw).resolve() if raw else (ROOT / "config" / "library.json").resolve()


def db_path() -> Path:
    return data_dir() / "library.db"


@dataclass
class LibraryConfig:
    loan_days: int
    closed_weekdays: list[int]
    holidays: set[str]
    tier_limits: dict[str, int]
    max_renewals: int = 2
    renew_days: int = 14
    grace_days: int = 2
    fine_per_day_cents: int = 50
    fine_cap_cents: int = 2000
    pickup_days: int = 3
    hold_block_fine_cents: int = 2000
    raw: dict[str, Any] = field(default_factory=dict)

    def is_closed(self, day: date) -> bool:
        """闭馆日：配置的星期几（周一=0）或节假日列表中的日期。"""
        return day.weekday() in self.closed_weekdays or day.isoformat() in self.holidays


def load_config(path: Path | None = None) -> LibraryConfig:
    p = path or config_path()
    raw = json.loads(p.read_text(encoding="utf-8"))
    return LibraryConfig(
        loan_days=int(raw.get("loan_days", 14)),
        closed_weekdays=[int(x) for x in raw.get("closed_weekdays", [])],
        holidays={str(x) for x in raw.get("holidays", [])},
        tier_limits={str(k): int(v) for k, v in raw.get("tier_limits", {}).items()},
        max_renewals=int(raw.get("max_renewals", 2)),
        renew_days=int(raw.get("renew_days", 14)),
        grace_days=int(raw.get("grace_days", 2)),
        fine_per_day_cents=int(raw.get("fine_per_day_cents", 50)),
        fine_cap_cents=int(raw.get("fine_cap_cents", 2000)),
        pickup_days=int(raw.get("pickup_days", 3)),
        hold_block_fine_cents=int(raw.get("hold_block_fine_cents", 2000)),
        raw=raw,
    )
