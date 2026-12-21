"""业务逻辑（v2）：读者、书目/副本、借阅/续借/归还、预约排队、逾期罚款。

关键规则（最终口径，详见 task/TASK.md）：
- 到期日、取书截止日落在闭馆日时顺延到下一个开馆日；
- 预约队列：waiting 按会员等级（教师 > 学生 > 访客）再按创建先后（id 升序）；ready 不参与重排；
- 续借：已逾期 / 题名存在 waiting 预约 / 达续借上限 时不可续借（优先级按此顺序）；ready 预约不阻止续借；
- 罚款：归还时核定；min(cap, max(0, 逾期天数 - grace_days) × 每日金额)；
- 未缴罚款 ≥ hold_block_fine_cents（且 > 0）时，禁止借阅、预约与取书；
- 过期预约惰性处理：每个业务请求前先处理待取书过期并顺位递补。
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .config import TIER_RANK, LibraryConfig
from .dates import due_date_for_borrow, due_date_for_renew, fine_cents, pickup_deadline_for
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
    return {"id": row["id"], "card_no": row["card_no"], "name": row["name"], "tier": row["tier"]}


def list_members(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [_member_item(r) for r in conn.execute("SELECT * FROM members ORDER BY id").fetchall()]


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
    return _member_item(conn.execute("SELECT * FROM members WHERE id = ?", (cur.lastrowid,)).fetchone())


# --------------------------------------------------------------------------- #
# 书目与副本
# --------------------------------------------------------------------------- #
def _book_row(conn: sqlite3.Connection, book_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    if row is None:
        raise not_found("BOOK_NOT_FOUND", f"书目 {book_id} 不存在")
    return row


def _aggregate_maps(conn: sqlite3.Connection) -> tuple[dict[int, int], dict[int, int], dict[int, int], dict[int, int]]:
    total_map = {r["book_id"]: int(r["n"]) for r in conn.execute(
        "SELECT book_id, COUNT(*) AS n FROM copies GROUP BY book_id"
    ).fetchall()}
    available_map = {r["book_id"]: int(r["n"]) for r in conn.execute(
        """SELECT c.book_id AS book_id, COUNT(*) AS n FROM copies c
           WHERE c.status = 'available'
             AND NOT EXISTS (SELECT 1 FROM holds h WHERE h.status = 'ready' AND h.copy_id = c.id)
           GROUP BY c.book_id"""
    ).fetchall()}
    reserved_map = {r["book_id"]: int(r["n"]) for r in conn.execute(
        "SELECT book_id, COUNT(*) AS n FROM holds WHERE status = 'ready' GROUP BY book_id"
    ).fetchall()}
    waiting_map = {r["book_id"]: int(r["n"]) for r in conn.execute(
        "SELECT book_id, COUNT(*) AS n FROM holds WHERE status = 'waiting' GROUP BY book_id"
    ).fetchall()}
    return total_map, available_map, reserved_map, waiting_map


def _book_item(
    row: sqlite3.Row, total: int, available: int, reserved: int, waiting: int
) -> dict[str, Any]:
    return {
        "id": row["id"],
        "isbn": row["isbn"],
        "title": row["title"],
        "author": row["author"],
        "category": row["category"],
        "total_copies": total,
        "available_copies": available,
        "reserved_copies": reserved,
        "waiting_holds": waiting,
        "x_impl": "alternate",  # 额外字段：验证 verifier 不要求响应字段“恰好相等”
    }


def _book_item_by_id(conn: sqlite3.Connection, book_id: int) -> dict[str, Any]:
    row = _book_row(conn, book_id)
    total_map, available_map, reserved_map, waiting_map = _aggregate_maps(conn)
    return _book_item(
        row,
        total_map.get(book_id, 0),
        available_map.get(book_id, 0),
        reserved_map.get(book_id, 0),
        waiting_map.get(book_id, 0),
    )


def list_books(
    conn: sqlite3.Connection, q: str | None = None, available: bool | None = None
) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM books ORDER BY id").fetchall()
    total_map, available_map, reserved_map, waiting_map = _aggregate_maps(conn)
    needle = q.strip().casefold() if q else ""
    items: list[dict[str, Any]] = []
    for row in rows:
        available_n = available_map.get(row["id"], 0)
        if needle and not any(
            needle in str(field).casefold() for field in (row["title"], row["author"], row["isbn"])
        ):
            continue
        if available is True and available_n == 0:
            continue
        if available is False and available_n > 0:
            continue
        items.append(
            _book_item(
                row,
                total_map.get(row["id"], 0),
                available_n,
                reserved_map.get(row["id"], 0),
                waiting_map.get(row["id"], 0),
            )
        )
    return items


def get_book(conn: sqlite3.Connection, book_id: int) -> dict[str, Any]:
    return _book_item_by_id(conn, book_id)


def create_book(
    conn: sqlite3.Connection, isbn: str, title: str, author: str, category: str, copies: int, day: date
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
        conn.execute(
            "INSERT INTO copies (book_id, barcode, status) VALUES (?, ?, 'available')",
            (book_id, f"{isbn}-{i:02d}"),
        )
    return _book_item_by_id(conn, book_id)


def add_copy(conn: sqlite3.Connection, cfg: LibraryConfig, book_id: int, barcode: str, day: date) -> dict[str, Any]:
    _book_row(conn, book_id)
    barcode = _text(barcode, "barcode", 40)
    if conn.execute("SELECT 1 FROM copies WHERE barcode = ?", (barcode,)).fetchone():
        raise conflict("BARCODE_EXISTS", f"条码 {barcode} 已存在")
    cur = conn.execute(
        "INSERT INTO copies (book_id, barcode, status) VALUES (?, ?, 'available')", (book_id, barcode)
    )
    copy_id = int(cur.lastrowid)
    assigned_hold_id = _allocate_copy(conn, cfg, book_id, copy_id, day)
    return {
        "id": copy_id,
        "book_id": book_id,
        "barcode": barcode,
        "status": "reserved" if assigned_hold_id else "available",
        "assigned_hold_id": assigned_hold_id,
    }


# --------------------------------------------------------------------------- #
# 预约 / 队列
# --------------------------------------------------------------------------- #
_HOLD_SELECT = """
SELECT h.*, b.title AS book_title, m.name AS member_name, m.tier AS tier, m.card_no AS card_no
FROM holds h
JOIN books b ON b.id = h.book_id
JOIN members m ON m.id = h.member_id
"""


def _hold_item(row: sqlite3.Row, position: int | None = None) -> dict[str, Any]:
    return {
        "id": row["id"],
        "book_id": row["book_id"],
        "book_title": row["book_title"],
        "member_id": row["member_id"],
        "member_name": row["member_name"],
        "tier": row["tier"],
        "status": row["status"],
        "created_on": row["created_on"],
        "ready_on": row["ready_on"],
        "pickup_deadline": row["pickup_deadline"],
        "fulfilled_on": row["fulfilled_on"],
        "cancelled_on": row["cancelled_on"],
        "expired_on": row["expired_on"],
        "position": position,
        "x_impl": "alternate",
    }


def _hold_row(conn: sqlite3.Connection, hold_id: int) -> sqlite3.Row:
    row = conn.execute(_HOLD_SELECT + " WHERE h.id = ?", (hold_id,)).fetchone()
    if row is None:
        raise not_found("HOLD_NOT_FOUND", f"预约 {hold_id} 不存在")
    return row


def _waiting_rows(conn: sqlite3.Connection, book_id: int) -> list[sqlite3.Row]:
    # alternate：不在 SQL 里排序，取回后在 Python 侧按（等级, id）稳定排序
    rows = conn.execute(
        _HOLD_SELECT + " WHERE h.book_id = ? AND h.status = 'waiting'", (book_id,)
    ).fetchall()
    return sorted(rows, key=lambda row: (TIER_RANK.get(row["tier"], 99), row["id"]))


def _waiting_positions(conn: sqlite3.Connection, book_id: int) -> dict[int, int]:
    return {row["id"]: i + 1 for i, row in enumerate(_waiting_rows(conn, book_id))}


def _has_active_hold_for_book(conn: sqlite3.Connection, member_id: int, book_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM holds WHERE member_id = ? AND book_id = ? AND status IN ('waiting', 'ready') LIMIT 1",
        (member_id, book_id),
    ).fetchone() is not None


def _has_waiting_hold(conn: sqlite3.Connection, book_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM holds WHERE book_id = ? AND status = 'waiting' LIMIT 1", (book_id,)
    ).fetchone() is not None


def _available_copy_count(conn: sqlite3.Connection, book_id: int) -> int:
    return int(conn.execute(
        """SELECT COUNT(*) FROM copies c WHERE c.book_id = ? AND c.status = 'available'
           AND NOT EXISTS (SELECT 1 FROM holds h WHERE h.status = 'ready' AND h.copy_id = c.id)""",
        (book_id,),
    ).fetchone()[0])


def _allocate_copy(
    conn: sqlite3.Connection, cfg: LibraryConfig, book_id: int, copy_id: int, day: date
) -> int | None:
    """把刚空出的副本分给队首 waiting 预约；没有等待者时副本留在可借池。返回被分配的 hold id。"""
    rows = _waiting_rows(conn, book_id)
    if not rows:
        return None
    top = rows[0]
    deadline = pickup_deadline_for(cfg, day).isoformat()
    conn.execute(
        "UPDATE holds SET status = 'ready', copy_id = ?, ready_on = ?, pickup_deadline = ? WHERE id = ?",
        (copy_id, day.isoformat(), deadline, top["id"]),
    )
    return int(top["id"])


def expire_ready_holds(conn: sqlite3.Connection, cfg: LibraryConfig, day: date) -> None:
    """惰性过期：待取书预约超过取书截止日即过期，副本顺位递给下一位 waiting。"""
    today_iso = day.isoformat()
    while True:
        expired = conn.execute(
            "SELECT * FROM holds WHERE status = 'ready' AND pickup_deadline IS NOT NULL AND pickup_deadline < ? ORDER BY id",
            (today_iso,),
        ).fetchall()
        if not expired:
            return
        for row in expired:
            conn.execute(
                "UPDATE holds SET status = 'expired', expired_on = ? WHERE id = ?", (today_iso, row["id"])
            )
            if row["copy_id"] is not None:
                _allocate_copy(conn, cfg, row["book_id"], row["copy_id"], day)


def create_hold(
    conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int, book_id: int, day: date
) -> dict[str, Any]:
    get_member_row(conn, member_id)
    _book_row(conn, book_id)
    if _has_active_loan_for_book(conn, member_id, book_id):
        raise conflict("ALREADY_BORROWED", "已借阅该题名，归还前不能预约")
    if _has_active_hold_for_book(conn, member_id, book_id):
        raise conflict("ACTIVE_HOLD_EXISTS", "该读者对此题名已有排队中或待取书的预约")
    if _available_copy_count(conn, book_id) > 0:
        raise conflict("HOLD_NOT_ALLOWED_AVAILABLE", "此题名有可借副本，无需预约")
    if _fines_blocked(conn, cfg, member_id):
        raise conflict("FINES_BLOCKED", "未缴罚款已达上限，缴清前不能预约")
    cur = conn.execute(
        "INSERT INTO holds (book_id, member_id, status, created_on) VALUES (?, ?, 'waiting', ?)",
        (book_id, member_id, day.isoformat()),
    )
    hold_id = int(cur.lastrowid)
    row = _hold_row(conn, hold_id)
    position = _waiting_positions(conn, book_id).get(hold_id)
    return _hold_item(row, position)


def cancel_hold(conn: sqlite3.Connection, cfg: LibraryConfig, hold_id: int, day: date) -> dict[str, Any]:
    row = _hold_row(conn, hold_id)
    if row["status"] not in ("waiting", "ready"):
        raise conflict("HOLD_NOT_ACTIVE", "只有排队中或待取书的预约可以取消")
    conn.execute(
        "UPDATE holds SET status = 'cancelled', cancelled_on = ? WHERE id = ?", (day.isoformat(), hold_id)
    )
    if row["status"] == "ready" and row["copy_id"] is not None:
        _allocate_copy(conn, cfg, row["book_id"], row["copy_id"], day)
    return _hold_item(_hold_row(conn, hold_id), None)


def fulfill_hold(conn: sqlite3.Connection, cfg: LibraryConfig, hold_id: int, day: date) -> dict[str, Any]:
    row = _hold_row(conn, hold_id)
    if row["status"] != "ready":
        raise conflict("HOLD_NOT_READY", "该预约当前不是待取书状态")
    member = get_member_row(conn, row["member_id"])
    if _fines_blocked(conn, cfg, row["member_id"]):
        raise conflict("FINES_BLOCKED", "未缴罚款已达上限，缴清前不能取书")
    limit = int(cfg.tier_limits.get(member["tier"], 0))
    if _active_loan_count(conn, row["member_id"]) >= limit:
        raise conflict("BORROW_LIMIT_REACHED", f"已达到该读者类型的借阅上限（{limit} 本）")
    if _has_active_loan_for_book(conn, row["member_id"], row["book_id"]):
        raise conflict("ALREADY_BORROWED", "该读者已借阅此题名")
    copy_id = row["copy_id"]
    if copy_id is None:
        raise conflict("NO_AVAILABLE_COPY", "预约没有绑定副本")
    copy = conn.execute("SELECT * FROM copies WHERE id = ?", (copy_id,)).fetchone()
    if copy is None or copy["status"] != "available":
        raise conflict("NO_AVAILABLE_COPY", "预约副本当前不可借")
    due_on = due_date_for_borrow(cfg, day)
    cur = conn.execute(
        """INSERT INTO loans (copy_id, member_id, borrowed_on, due_on, renew_count)
           VALUES (?, ?, ?, ?, 0)""",
        (copy_id, row["member_id"], day.isoformat(), due_on.isoformat()),
    )
    conn.execute("UPDATE copies SET status = 'loaned' WHERE id = ?", (copy_id,))
    conn.execute(
        "UPDATE holds SET status = 'fulfilled', fulfilled_on = ? WHERE id = ?", (day.isoformat(), hold_id)
    )
    return _loan_item(conn, cfg, _loan_row_by_id(conn, int(cur.lastrowid)), day)


def list_member_holds(conn: sqlite3.Connection, member_id: int) -> list[dict[str, Any]]:
    get_member_row(conn, member_id)
    rows = conn.execute(_HOLD_SELECT + " WHERE h.member_id = ? ORDER BY h.id", (member_id,)).fetchall()
    pos_cache: dict[int, dict[int, int]] = {}
    items: list[dict[str, Any]] = []
    for row in rows:
        position = None
        if row["status"] == "waiting":
            if row["book_id"] not in pos_cache:
                pos_cache[row["book_id"]] = _waiting_positions(conn, row["book_id"])
            position = pos_cache[row["book_id"]].get(row["id"])
        items.append(_hold_item(row, position))
    return items


def list_queue(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    book_ids = [r["book_id"] for r in conn.execute(
        "SELECT DISTINCT book_id FROM holds WHERE status IN ('waiting', 'ready') ORDER BY book_id"
    ).fetchall()]
    items: list[dict[str, Any]] = []
    for book_id in book_ids:
        book = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
        if book is None:
            continue
        waiting = [_hold_item(row, i + 1) for i, row in enumerate(_waiting_rows(conn, book_id))]
        ready_rows = conn.execute(
            _HOLD_SELECT + " WHERE h.book_id = ? AND h.status = 'ready'", (book_id,)
        ).fetchall()
        ready_rows = sorted(ready_rows, key=lambda row: (row["pickup_deadline"], row["id"]))
        ready = [_hold_item(row, None) for row in ready_rows]
        items.append({"book_id": book_id, "title": book["title"], "waiting": waiting, "ready": ready})
    return items


# --------------------------------------------------------------------------- #
# 借阅 / 续借 / 归还
# --------------------------------------------------------------------------- #
_LOAN_SELECT = """
SELECT l.*, c.book_id AS book_id, b.title AS book_title, m.name AS member_name, m.tier AS tier,
       f.amount_cents AS fine_cents, f.assessed_on AS fine_assessed_on, f.paid_on AS fine_paid_on
FROM loans l
JOIN copies c ON c.id = l.copy_id
JOIN books b ON b.id = c.book_id
JOIN members m ON m.id = l.member_id
LEFT JOIN fines f ON f.loan_id = l.id
"""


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


def _renew_block_reason(conn: sqlite3.Connection, cfg: LibraryConfig, row: sqlite3.Row, day: date) -> str | None:
    """不可续借原因；优先级：已逾期 > 有排队预约 > 已达续借上限。"""
    if row["returned_on"] is not None:
        return "LOAN_RETURNED"
    if row["due_on"] < day.isoformat():
        return "OVERDUE"
    if _has_waiting_hold(conn, row["book_id"]):
        return "HOLD_QUEUED"
    if int(row["renew_count"]) >= cfg.max_renewals:
        return "MAX_RENEWALS"
    return None


def _loan_item(conn: sqlite3.Connection, cfg: LibraryConfig, row: sqlite3.Row, day: date) -> dict[str, Any]:
    returned = row["returned_on"] is not None
    assessed = int(row["fine_cents"] or 0) if returned else 0
    if returned:
        accrued = assessed
    else:
        accrued = fine_cents(cfg, date.fromisoformat(row["due_on"]), day)
    reason = _renew_block_reason(conn, cfg, row, day)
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
        "status": "returned" if returned else "active",
        "renew_count": int(row["renew_count"] or 0),
        "fine_cents": assessed,
        "accrued_fine_cents": accrued,
        "renewable": reason is None,
        "renew_block_reason": reason,
        "x_impl": "alternate",
    }


def list_loans(conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int, day: date, status: str | None = None) -> list[dict[str, Any]]:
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
    return [_loan_item(conn, cfg, row, day) for row in conn.execute(sql, (member_id,)).fetchall()]


def create_loan(
    conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int, book_id: int, day: date
) -> dict[str, Any]:
    member = get_member_row(conn, member_id)
    _book_row(conn, book_id)

    if _has_active_loan_for_book(conn, member_id, book_id):
        raise conflict("ALREADY_BORROWED", "该读者已借阅此题名，未归还前不能重复借阅")
    if _has_active_hold_for_book(conn, member_id, book_id):
        raise conflict("ACTIVE_HOLD_EXISTS", "该读者对此题名有预约，请使用取书或先取消预约")
    if _fines_blocked(conn, cfg, member_id):
        raise conflict("FINES_BLOCKED", "未缴罚款已达上限，缴清前不能借阅")

    limit = int(cfg.tier_limits.get(member["tier"], 0))
    if _active_loan_count(conn, member_id) >= limit:
        raise conflict("BORROW_LIMIT_REACHED", f"已达到该读者类型的借阅上限（{limit} 本）")

    copy = conn.execute(
        """SELECT c.* FROM copies c
           WHERE c.book_id = ? AND c.status = 'available'
             AND NOT EXISTS (SELECT 1 FROM holds h WHERE h.status = 'ready' AND h.copy_id = c.id)
           ORDER BY c.id LIMIT 1""",
        (book_id,),
    ).fetchone()
    if copy is None:
        raise conflict("NO_AVAILABLE_COPY", "此题名当前没有可借副本")

    due_on = due_date_for_borrow(cfg, day)
    cur = conn.execute(
        "INSERT INTO loans (copy_id, member_id, borrowed_on, due_on, renew_count) VALUES (?, ?, ?, ?, 0)",
        (copy["id"], member_id, day.isoformat(), due_on.isoformat()),
    )
    conn.execute("UPDATE copies SET status = 'loaned' WHERE id = ?", (copy["id"],))
    return _loan_item(conn, cfg, _loan_row_by_id(conn, int(cur.lastrowid)), day)


def renew_loan(conn: sqlite3.Connection, cfg: LibraryConfig, loan_id: int, day: date) -> dict[str, Any]:
    row = _loan_row_by_id(conn, loan_id)
    if row["returned_on"] is not None:
        raise conflict("LOAN_NOT_ACTIVE", "该借阅已归还，不能续借")
    reason = _renew_block_reason(conn, cfg, row, day)
    if reason is not None:
        raise conflict("RENEW_BLOCKED", "当前借阅不满足续借条件", {"reason": reason})
    new_due = due_date_for_renew(cfg, date.fromisoformat(row["due_on"]))
    conn.execute(
        "UPDATE loans SET due_on = ?, renew_count = renew_count + 1 WHERE id = ?",
        (new_due.isoformat(), loan_id),
    )
    return _loan_item(conn, cfg, _loan_row_by_id(conn, loan_id), day)


def return_loan(conn: sqlite3.Connection, cfg: LibraryConfig, loan_id: int, day: date) -> dict[str, Any]:
    row = _loan_row_by_id(conn, loan_id)
    if row["returned_on"] is not None:
        raise conflict("LOAN_NOT_ACTIVE", "该借阅已归还")
    due_on = date.fromisoformat(row["due_on"])
    amount = fine_cents(cfg, due_on, day)
    conn.execute("UPDATE loans SET returned_on = ? WHERE id = ?", (day.isoformat(), loan_id))
    conn.execute("UPDATE copies SET status = 'available' WHERE id = ?", (row["copy_id"],))
    if amount > 0:
        conn.execute(
            "INSERT INTO fines (loan_id, member_id, amount_cents, assessed_on) VALUES (?, ?, ?, ?)",
            (loan_id, row["member_id"], amount, day.isoformat()),
        )
    _allocate_copy(conn, cfg, row["book_id"], row["copy_id"], day)
    return _loan_item(conn, cfg, _loan_row_by_id(conn, loan_id), day)


# --------------------------------------------------------------------------- #
# 罚款
# --------------------------------------------------------------------------- #
def _outstanding_cents(conn: sqlite3.Connection, member_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS s FROM fines WHERE member_id = ? AND paid_on IS NULL",
        (member_id,),
    ).fetchone()
    return int(row["s"])


def _fines_blocked(conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int) -> bool:
    outstanding = _outstanding_cents(conn, member_id)
    return outstanding > 0 and outstanding >= cfg.hold_block_fine_cents


def get_member_fines(conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int) -> dict[str, Any]:
    get_member_row(conn, member_id)
    rows = conn.execute(
        """SELECT f.id, f.loan_id, c.book_id AS book_id, b.title AS book_title,
                  f.amount_cents, f.assessed_on, f.paid_on
           FROM fines f
           JOIN loans l ON l.id = f.loan_id
           JOIN copies c ON c.id = l.copy_id
           JOIN books b ON b.id = c.book_id
           WHERE f.member_id = ? ORDER BY f.id""",
        (member_id,),
    ).fetchall()
    outstanding = sum(int(r["amount_cents"]) for r in rows if r["paid_on"] is None)
    return {
        "member_id": member_id,
        "outstanding_cents": outstanding,
        "blocked": outstanding > 0 and outstanding >= cfg.hold_block_fine_cents,
        "items": [
            {
                "id": r["id"],
                "loan_id": r["loan_id"],
                "book_id": r["book_id"],
                "book_title": r["book_title"],
                "amount_cents": int(r["amount_cents"]),
                "assessed_on": r["assessed_on"],
                "paid_on": r["paid_on"],
            }
            for r in rows
        ],
    }


def pay_fines(conn: sqlite3.Connection, cfg: LibraryConfig, member_id: int, day: date) -> dict[str, Any]:
    get_member_row(conn, member_id)
    outstanding = _outstanding_cents(conn, member_id)
    if outstanding <= 0:
        raise conflict("NO_OUTSTANDING_FINES", "该读者没有未缴罚款")
    conn.execute(
        "UPDATE fines SET paid_on = ? WHERE member_id = ? AND paid_on IS NULL",
        (day.isoformat(), member_id),
    )
    return {
        "member_id": member_id,
        "paid_cents": outstanding,
        "outstanding_cents": 0,
        "paid_on": day.isoformat(),
    }
