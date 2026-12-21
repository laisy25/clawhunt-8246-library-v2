"""SQLite 访问层与 v1→v2 迁移（v2）。

v1 表：members / books / copies / loans
v2 新增：loans.renew_count、holds、fines、idempotency_keys、meta
启动时自动完成迁移（幂等）：
- 给 v1 的 loans 表补 renew_count 列；
- 新建 holds / fines / idempotency_keys / meta 表；
- 对存量 active 借阅的 due_on 按闭馆日顺延规则重算一次（仅顺延，不按当前 loan_days 重算基础到期日）；
- 已归还的存量借阅不动，也不补记罚款。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from .config import db_path, load_config
from .dates import roll_to_open_day

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    card_no TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('student', 'teacher', 'visitor')),
    created_on TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    isbn TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    author TEXT NOT NULL,
    category TEXT NOT NULL,
    created_on TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS copies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id),
    barcode TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('available', 'loaned')) DEFAULT 'available'
);

CREATE TABLE IF NOT EXISTS loans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    copy_id INTEGER NOT NULL REFERENCES copies(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    borrowed_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    returned_on TEXT,
    renew_count INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_copies_book ON copies(book_id);
CREATE INDEX IF NOT EXISTS idx_loans_member ON loans(member_id);
CREATE INDEX IF NOT EXISTS idx_loans_copy ON loans(copy_id);
"""

V2_TABLES = """
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id INTEGER NOT NULL REFERENCES books(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    status TEXT NOT NULL CHECK (status IN ('waiting', 'ready', 'fulfilled', 'cancelled', 'expired')),
    copy_id INTEGER REFERENCES copies(id),
    created_on TEXT NOT NULL,
    ready_on TEXT,
    pickup_deadline TEXT,
    fulfilled_on TEXT,
    cancelled_on TEXT,
    expired_on TEXT
);

CREATE TABLE IF NOT EXISTS fines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    loan_id INTEGER NOT NULL UNIQUE REFERENCES loans(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    amount_cents INTEGER NOT NULL,
    assessed_on TEXT NOT NULL,
    paid_on TEXT
);

-- alternate：幂等日志换成另一种表结构（保存规范化请求 JSON 而非哈希）
CREATE TABLE IF NOT EXISTS idem_log (
    key TEXT NOT NULL,
    method TEXT NOT NULL,
    path TEXT NOT NULL,
    request_canonical TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL,
    created_on TEXT NOT NULL,
    PRIMARY KEY (key, method, path)
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_holds_book_status ON holds(book_id, status);
CREATE INDEX IF NOT EXISTS idx_holds_member ON holds(member_id);
CREATE INDEX IF NOT EXISTS idx_holds_copy ON holds(copy_id);
CREATE INDEX IF NOT EXISTS idx_fines_member ON fines(member_id);
"""


def connect() -> sqlite3.Connection:
    path: Path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _migrate_due_dates_once(conn: sqlite3.Connection) -> None:
    """存量 active 借阅的到期日按闭馆日顺延（只做一次，幂等）。"""
    row = conn.execute("SELECT value FROM meta WHERE key = 'due_roll_v2'").fetchone()
    if row is not None:
        return
    cfg = load_config()
    for loan in conn.execute("SELECT id, due_on FROM loans WHERE returned_on IS NULL").fetchall():
        original = date.fromisoformat(loan["due_on"])
        rolled = roll_to_open_day(cfg, original)
        if rolled != original:
            conn.execute("UPDATE loans SET due_on = ? WHERE id = ?", (rolled.isoformat(), loan["id"]))
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('due_roll_v2', 'done')")


def init_db() -> None:
    """建表 + 迁移（幂等）。已有数据的库不受影响。"""
    conn = connect()
    try:
        conn.executescript(SCHEMA)
        if "renew_count" not in _columns(conn, "loans"):
            conn.execute("ALTER TABLE loans ADD COLUMN renew_count INTEGER NOT NULL DEFAULT 0")
        conn.executescript(V2_TABLES)
        _migrate_due_dates_once(conn)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def session():
    """一次请求一个连接：正常提交，异常回滚，最后关闭。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
