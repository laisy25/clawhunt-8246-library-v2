"""生成演示数据快照 data/library.db。

全部读者、书目、作者与借阅记录均为虚构示例，不含任何真实个人信息。
用法：
  python scripts/seed.py                # 写入 <项目根>/data/library.db
  python scripts/seed.py --out some.db  # 写入指定路径
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db  # noqa: E402
from app.config import data_dir  # noqa: E402

CREATED_ON = "2026-11-01"

MEMBERS = [
    ("T2026001", "陈知远", "teacher"),
    ("T2026002", "许静", "teacher"),
    ("S2026001", "林小满", "student"),
    ("S2026002", "赵一鸣", "student"),
    ("S2026003", "周雨桐", "student"),
    ("S2026004", "吴子墨", "student"),
    ("V2026001", "何秀兰", "visitor"),
    ("V2026002", "孙德福", "visitor"),
]

BOOKS = [
    ("978-7-1000-0001-1", "雾港手记", "林见川", "文学", 3),
    ("978-7-1000-0002-8", "麦田与钟表", "沈栖", "文学", 2),
    ("978-7-1000-0003-5", "星轨下的邮差", "周遥", "科幻", 1),
    ("978-7-1000-0004-2", "纸上的潮汐", "黎望", "文学", 2),
    ("978-7-1000-0005-9", "长夜灯窗", "顾汀", "历史", 1),
    ("978-7-1000-0006-6", "南方食谱", "苏禾", "生活", 2),
]

# (读者证号, ISBN, 副本序号从 1 起, 借出日, 归还日或 None)
LOANS = [
    ("T2026001", "978-7-1000-0001-1", 1, "2026-12-01", None),
    ("S2026001", "978-7-1000-0003-5", 1, "2026-12-02", None),
    ("S2026002", "978-7-1000-0002-8", 1, "2026-12-04", None),
    ("V2026001", "978-7-1000-0004-2", 1, "2026-12-05", None),
    ("S2026003", "978-7-1000-0005-9", 1, "2026-12-06", None),
    ("T2026002", "978-7-1000-0001-1", 2, "2026-11-20", "2026-12-03"),
    ("V2026002", "978-7-1000-0006-6", 1, "2026-11-15", "2026-12-02"),
    ("S2026004", "978-7-1000-0004-2", 2, "2026-11-24", None),
]


def build(out: Path) -> None:
    if out.exists():
        out.unlink()
    out.parent.mkdir(parents=True, exist_ok=True)
    import sqlite3

    conn = sqlite3.connect(out)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(db.SCHEMA)

    member_ids: dict[str, int] = {}
    for card_no, name, tier in MEMBERS:
        cur = conn.execute(
            "INSERT INTO members (card_no, name, tier, created_on) VALUES (?, ?, ?, ?)",
            (card_no, name, tier, CREATED_ON),
        )
        member_ids[card_no] = int(cur.lastrowid)

    copy_ids: dict[tuple[str, int], int] = {}
    for isbn, title, author, category, copies in BOOKS:
        cur = conn.execute(
            "INSERT INTO books (isbn, title, author, category, created_on) VALUES (?, ?, ?, ?, ?)",
            (isbn, title, author, category, CREATED_ON),
        )
        book_id = int(cur.lastrowid)
        for i in range(1, copies + 1):
            c = conn.execute(
                "INSERT INTO copies (book_id, barcode, status) VALUES (?, ?, 'available')",
                (book_id, f"{isbn}-{i:02d}"),
            )
            copy_ids[(isbn, i)] = int(c.lastrowid)

    from datetime import date, timedelta

    for card_no, isbn, copy_no, borrowed_on, returned_on in LOANS:
        due_on = (date.fromisoformat(borrowed_on) + timedelta(days=14)).isoformat()
        copy_id = copy_ids[(isbn, copy_no)]
        conn.execute(
            "INSERT INTO loans (copy_id, member_id, borrowed_on, due_on, returned_on) VALUES (?, ?, ?, ?, ?)",
            (copy_id, member_ids[card_no], borrowed_on, due_on, returned_on),
        )
        conn.execute(
            "UPDATE copies SET status = ? WHERE id = ?",
            ("available" if returned_on else "loaned", copy_id),
        )

    conn.commit()
    conn.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=None, help="输出数据库路径（默认 data/library.db）")
    args = parser.parse_args()
    out = Path(args.out).resolve() if args.out else (data_dir() / "library.db")
    build(out)
    print(f"seeded {out}")


if __name__ == "__main__":
    main()
