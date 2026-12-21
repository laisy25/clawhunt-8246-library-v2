"""业务逻辑（v1）：读者、书目/副本、借阅与归还。

所有日期都使用业务日期（app.clock.today），不直接调用 date.today()。
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .config import LibraryConfig
from .errors import bad_request, conflict, not_found

TIERS = ("student", "teacher", "visitor")
TIER_LABELS = {"student": "学生", "teacher": "教师", "visitor": "访客"}

MAX_COPIES_PER_BOOK = 50


def _text(value: Any, field: str, max_len: int = 120) -> str:
    if not isinstance(value, str):
        raise bad_request("VALIDATION_ERROR", f"{field} 必须是字符串")
    v = value.strip()
    if not v:
        raise bad_request("VALIDATION_ERROR", f"{field} 不能为空")
    if len(v) > max_len:
        raise bad_request("VALIDATION_ERROR", f"{field} 长度不能超过 {max_len}")
    return v


# --------------------------------------------------------------------------- #
# 读者
# --------------------------------------------------------------------------- #
def _member_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "card_no": row["card_no"],
        "name": row["name"],
        "tier": row["tier"],
    }


def list_members(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM members ORDER BY id").fetchall()
    return [_member_item(r) for r in rows]


def get_member_row(conn: sqlite3.Connection, member_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM members WHERE id = ?", (member_id,)).fetchone()
    if row is None:
        raise not_found("MEMBER_NOT_FOUND", f"读者 {member_id} 不存在")
    return row


def create_member(conn: sqlite3.Connection, card_no: str, name: str, tier: str, day: date) -> dict[str, Any]:
    card_no = _text(card_no, "card_no", 32)
    name = _text(name, "name", 40)
    if tier not in TIERS:
        raise bad_request("VALIDATION_ERROR", "tier 必须是 student / teacher / visitor 之一")
    if conn.execute("SELECT 1 FROM members WHERE card_no = ?", (card_no,)).fetchone():
        raise conflict("CARD_NO_EXISTS", f"读者证号 {card_no} 已存在")
    cur = conn.execute(
        "INSERT INTO members (card_no, name, tier, created_on) VALUES (?, ?, ?, ?)",
        (card_no, name, tier, day.isoformat()),
    )
    row = conn.execute("SELECT * FROM members WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _member_item(row)


# --------------------------------------------------------------------------- #
# 书目与副本
# --------------------------------------------------------------------------- #
def _book_item(row: sqlite3.Row, total: int, available: int) -> dict[str, Any]:
    return {
        "id": row["id"],
        "isbn": row["isbn"],
        "title": row["title"],
        "author": row["author"],
        "category": row["category"],
        "total_copies": total,
        "available_copies": available,
    }


def _counts(conn: sqlite3.Connection, book_id: int) -> tuple[int, int]:
    total = conn.execute("SELECT COUNT(*) FROM copies WHERE book_id = ?", (book_id,)).fetchone()[0]
    available = conn.execute(
        "SELECT COUNT(*) FROM copies WHERE book_id = ? AND status = 'available'", (book_id,)
    ).fetchone()[0]
    return int(total), int(available)


def _book_item_by_id(conn: sqlite3.Connection, book_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        raise not_found("BOOK_NOT_FOUND", f"书目 {book_id} 不存在")
    total, available = _counts(conn, book_id)
    return _book_item(row, total, available)


def list_books(conn: sqlite3.Connection, q: str | None = None, available: bool | None = None) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM books ORDER BY id").fetchall()
    total_map = {r["book_id"]: int(r["n"]) for r in conn.execute(
        "SELECT book_id, COUNT(*) AS n FROM copies GROUP BY book_id"
    ).fetchall()}
    avail_map = {r["book_id"]: int(r["n"]) for r in conn.execute(
        "SELECT book_id, COUNT(*) AS n FROM copies WHERE status = 'available' GROUP BY book_id"
    ).fetchall()}
    needle = q.strip().casefold() if q else ""
    items: list[dict[str, Any]] = []
    for row in rows:
        total = total_map.get(row["id"], 0)
        available_n = avail_map.get(row["id"], 0)
        if needle and not any(
            needle in str(field).casefold() for field in (row["title"], row["author"], row["isbn"])
        ):
            continue
        if available is True and available_n == 0:
            continue
        if available is False and available_n > 0:
            continue
        items.append(_book_item(row, total, available_n))
    return items


def get_book(conn: sqlite3.Connection, book_id: int) -> dict[str, Any]:
    return _book_item_by_id(conn, book_id)


def create_book(
    conn: sqlite3.Connection,
    isbn: str,
    title: str,
    author: str,
    category: str,
    copies: int,
    day: date,
) -> dict[str, Any]:
    isbn = _text(isbn, "isbn", 32)
    title = _text(title, "title", 120)
    author = _text(author, "author", 60)
    category = _text(category, "category", 30)
    if not isinstance(copies, int) or isinstance(copies, bool) or not (0 <= copies <= MAX_COPIES_PER_BOOK):
        raise bad_request("VALIDATION_ERROR", f"copies 必须是 0–{MAX_COPIES_PER_BOOK} 的整数")
    if conn.execute("SELECT 1 FROM books WHERE isbn = ?", (isbn,)).fetchone():
        raise conflict("ISBN_EXISTS", f"ISBN {isbn} 已存在")
    cur = conn.execute(
        "INSERT INTO books (isbn, title, author, category, created_on) VALUES (?, ?, ?, ?, ?)",
        (isbn, title, author, category, day.isoformat()),
    )
    book_id = int(cur.lastrowid)
    for i in range(1, copies + 1):
        barcode = f"{isbn}-{i:02d}"
        conn.execute(
            "INSERT INTO copies (book_id, barcode, status) VALUES (?, ?, 'available')",
            (book_id, barcode),
        )
    return _book_item_by_id(conn, book_id)


def add_copy(conn: sqlite3.Connection, book_id: int, barcode: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        raise not_found("BOOK_NOT_FOUND", f"书目 {book_id} 不存在")
    barcode = _text(barcode, "barcode", 40)
    if conn.execute("SELECT 1 FROM copies WHERE barcode = ?", (barcode,)).fetchone():
        raise conflict("BARCODE_EXISTS", f"条码 {barcode} 已存在")
    cur = conn.execute(
        "INSERT INTO copies (book_id, barcode, status) VALUES (?, ?, 'available')", (book_id, barcode)
    )
    copy_row = conn.execute("SELECT * FROM copies WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {"id": copy_row["id"], "book_id": copy_row["book_id"], "barcode": copy_row["barcode"], "status": copy_row["status"]}


# --------------------------------------------------------------------------- #
# 借阅
# --------------------------------------------------------------------------- #
_LOAN_SELECT = """
SELECT l.id, l.copy_id, c.book_id, b.title AS book_title, l.member_id, m.name AS member_name,
       l.borrowed_on, l.due_on, l.returned_on
FROM loans l
JOIN copies c ON c.id = l.copy_id
JOIN books b ON b.id = c.book_id
JOIN members m ON m.id = l.member_id
"""


def _loan_item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "copy_id": row["copy_id"],
        "book_id": row["book_id"],
        "book_title": row["book_title"],
        "member_id": row["member_id"],
        "member_name": row["member_name"],
        "borrowed_on": row["borrowed_on"],
        "due_on": row["due_on"],
        "returned_on": row["returned_on"],
        "status": "active" if row["returned_on"] is None else "returned",
    }


def _loan_row_by_id(conn: sqlite3.Connection, loan_id: int) -> sqlite3.Row:
    row = conn.execute(_LOAN_SELECT + " WHERE l.id = ?", (loan_id,)).fetchone()
    if row is None:
        raise not_found("LOAN_NOT_FOUND", f"借阅记录 {loan_id} 不存在")
    return row


def _active_loan_count(conn: sqlite3.Connection, member_id: int) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM loans WHERE member_id = ? AND returned_on IS NULL", (member_id,)
    ).fetchone()[0])


def _has_active_loan_for_book(conn: sqlite3.Connection, member_id: int, book_id: int) -> bool:
    return conn.execute(
        """SELECT 1 FROM loans l JOIN copies c ON c.id = l.copy_id
           WHERE l.member_id = ? AND c.book_id = ? AND l.returned_on IS NULL LIMIT 1""",
        (member_id, book_id),
    ).fetchone() is not None


def list_loans(conn: sqlite3.Connection, member_id: int, status: str | None = None) -> list[dict[str, Any]]:
    get_member_row(conn, member_id)
    status = status or "all"
    if status not in ("all", "active", "returned"):
        raise bad_request("VALIDATION_ERROR", "status 必须是 all / active / returned 之一")
    sql = _LOAN_SELECT + " WHERE l.member_id = ?"
    if status == "active":
        sql += " AND l.returned_on IS NULL"
    elif status == "returned":
        sql += " AND l.returned_on IS NOT NULL"
    sql += " ORDER BY l.id"
    return [_loan_item(r) for r in conn.execute(sql, (member_id,)).fetchall()]


def create_loan(conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int, book_id: int, day: date) -> dict[str, Any]:
    member = get_member_row(conn, member_id)
    book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if book is None:
        raise not_found("BOOK_NOT_FOUND", f"书目 {book_id} 不存在")

    if _has_active_loan_for_book(conn, member_id, book_id):
        raise conflict("ALREADY_BORROWED", "该读者已借阅此题名，未归还前不能重复借阅")

    # v1 规则：有逾期未还的借阅时，不允许再借新书。
    overdue = conn.execute(
        "SELECT 1 FROM loans WHERE member_id = ? AND returned_on IS NULL AND due_on < ? LIMIT 1",
        (member_id, day.isoformat()),
    ).fetchone()
    if overdue is not None:
        raise conflict("OVERDUE_LOANS_EXIST", "存在逾期未还的借阅，归还前不能继续借阅")

    limit = int(cfg.tier_limits.get(member["tier"], 0))
    if _active_loan_count(conn, member_id) >= limit:
        raise conflict("BORROW_LIMIT_REACHED", f"已达到该读者类型的借阅上限（{limit} 本）")

    copy = conn.execute(
        "SELECT * FROM copies WHERE book_id = ? AND status = 'available' ORDER BY id LIMIT 1",
        (book_id,),
    ).fetchone()
    if copy is None:
        raise conflict("NO_AVAILABLE_COPY", "此题名当前没有可借副本")

    borrowed_on = day.isoformat()
    due_on = (day + timedelta(days=cfg.loan_days)).isoformat()
    cur = conn.execute(
        "INSERT INTO loans (copy_id, member_id, borrowed_on, due_on) VALUES (?, ?, ?, ?)",
        (copy["id"], member_id, borrowed_on, due_on),
    )
    conn.execute("UPDATE copies SET status = 'loaned' WHERE id = ?", (copy["id"],))
    return _loan_item(_loan_row_by_id(conn, int(cur.lastrowid)))


def return_loan(conn: sqlite3.Connection, loan_id: int, day: date) -> dict[str, Any]:
    row = _loan_row_by_id(conn, loan_id)
    if row["returned_on"] is not None:
        raise conflict("LOAN_NOT_ACTIVE", "该借阅已归还")
    conn.execute("UPDATE loans SET returned_on = ? WHERE id = ?", (day.isoformat(), loan_id))
    conn.execute("UPDATE copies SET status = 'available' WHERE id = ?", (row["copy_id"],))
    return _loan_item(_loan_row_by_id(conn, loan_id))
