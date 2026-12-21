"""v1 既有行为回归用例（借阅/归还/读者/书目）。

约定：每个用例通过公开 HTTP 接口造数，不直接读写数据库表。
"""
from __future__ import annotations

from tests.helpers import find_book, find_member, make_book, make_member


def test_health_reports_today_and_open_status(env):
    client, _data_dir, _cfg, _set_today = env
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["today"] == "2026-12-14"      # 周一
    assert body["is_open_day"] is True


def test_admin_creates_member_and_book_with_copies(env):
    client, *_ = env
    member = make_member(client, "S-001", "林小满", "student")
    assert member["tier"] == "student"

    book = make_book(client, "978-0-0000-0001-1", "雾港手记", "林见川", "文学", copies=3)
    assert book["total_copies"] == 3
    assert book["available_copies"] == 3

    dup_member = client.post("/api/admin/members", json={"card_no": "S-001", "name": "重复", "tier": "student"})
    assert dup_member.status_code == 409
    assert dup_member.json()["code"] == "CARD_NO_EXISTS"

    dup_book = client.post(
        "/api/admin/books",
        json={"isbn": "978-0-0000-0001-1", "title": "重复", "author": "x", "category": "文学", "copies": 1},
    )
    assert dup_book.status_code == 409
    assert dup_book.json()["code"] == "ISBN_EXISTS"


def test_admin_add_copy_and_reject_duplicate_barcode(env):
    client, *_ = env
    book = make_book(client, "978-0-0000-0002-8", "麦田与钟表", "沈栖", "文学", copies=1)
    resp = client.post(f"/api/admin/books/{book['id']}/copies", json={"barcode": "BC-0001"})
    assert resp.status_code == 201
    assert resp.json()["status"] == "available"

    again = client.post(f"/api/admin/books/{book['id']}/copies", json={"barcode": "BC-0001"})
    assert again.status_code == 409
    assert again.json()["code"] == "BARCODE_EXISTS"

    detail = client.get(f"/api/books/{book['id']}").json()
    assert detail["total_copies"] == 2
    assert detail["available_copies"] == 2


def test_catalog_search_and_availability_filter(env):
    client, *_ = env
    make_book(client, "978-0-0000-0011-1", "星轨下的邮差", "周遥", "科幻", copies=1)
    make_book(client, "978-0-0000-0012-8", "纸上的潮汐", "黎望", "文学", copies=0)

    by_title = client.get("/api/books", params={"q": "邮差"}).json()["items"]
    assert [b["title"] for b in by_title] == ["星轨下的邮差"]

    by_author = client.get("/api/books", params={"q": "黎望"}).json()["items"]
    assert [b["title"] for b in by_author] == ["纸上的潮汐"]

    in_stock = client.get("/api/books", params={"available": "true"}).json()["items"]
    assert [b["title"] for b in in_stock] == ["星轨下的邮差"]

    out_of_stock = client.get("/api/books", params={"available": "false"}).json()["items"]
    assert [b["title"] for b in out_of_stock] == ["纸上的潮汐"]


def test_borrow_and_return_flow(env):
    client, _data_dir, _cfg, set_today = env
    member = make_member(client, "S-101", "林小满", "student")
    book = make_book(client, "978-0-0000-0021-1", "雾港手记", "林见川", "文学", copies=2)

    loan = client.post("/api/loans", json={"member_id": member["id"], "book_id": book["id"]})
    assert loan.status_code == 201, loan.text
    loan = loan.json()
    assert loan["status"] == "active"
    assert loan["borrowed_on"] == "2026-12-14"
    assert loan["due_on"] == "2026-12-28"      # v1：借出日 + loan_days（自然日）
    assert loan["returned_on"] is None

    assert find_book(client, "978-0-0000-0021-1")["available_copies"] == 1

    active = client.get(f"/api/members/{member['id']}/loans", params={"status": "active"}).json()["items"]
    assert [l["id"] for l in active] == [loan["id"]]

    returned = client.post(f"/api/loans/{loan['id']}/return")
    assert returned.status_code == 200
    assert returned.json()["status"] == "returned"
    assert returned.json()["returned_on"] == "2026-12-14"
    assert find_book(client, "978-0-0000-0021-1")["available_copies"] == 2

    again = client.post(f"/api/loans/{loan['id']}/return")
    assert again.status_code == 409
    assert again.json()["code"] == "LOAN_NOT_ACTIVE"

    # 换一天归还：归还日以业务日期为准
    loan2 = client.post("/api/loans", json={"member_id": member["id"], "book_id": book["id"]}).json()
    set_today("2026-12-20")
    returned2 = client.post(f"/api/loans/{loan2['id']}/return")
    assert returned2.status_code == 200
    assert returned2.json()["returned_on"] == "2026-12-20"


def test_borrow_limit_by_tier(env):
    client, *_ = env
    member = make_member(client, "V-001", "何秀兰", "visitor")
    books = [make_book(client, f"978-0-0000-003{i}-1", f"访客测试书{i}", "作者", "文学", copies=1) for i in range(1, 4)]

    for book in books[:2]:
        assert client.post("/api/loans", json={"member_id": member["id"], "book_id": book["id"]}).status_code == 201

    blocked = client.post("/api/loans", json={"member_id": member["id"], "book_id": books[2]["id"]})
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "BORROW_LIMIT_REACHED"


def test_borrow_without_available_copy_is_rejected(env):
    client, *_ = env
    member = make_member(client, "S-201", "赵一鸣", "student")
    book = make_book(client, "978-0-0000-0041-1", "长夜灯窗", "顾汀", "历史", copies=0)
    resp = client.post("/api/loans", json={"member_id": member["id"], "book_id": book["id"]})
    assert resp.status_code == 409
    assert resp.json()["code"] == "NO_AVAILABLE_COPY"


def test_duplicate_active_loan_is_rejected(env):
    client, *_ = env
    member = make_member(client, "S-301", "周雨桐", "student")
    book = make_book(client, "978-0-0000-0051-1", "纸上的潮汐", "黎望", "文学", copies=2)
    assert client.post("/api/loans", json={"member_id": member["id"], "book_id": book["id"]}).status_code == 201
    again = client.post("/api/loans", json={"member_id": member["id"], "book_id": book["id"]})
    assert again.status_code == 409
    assert again.json()["code"] == "ALREADY_BORROWED"


def test_v1_overdue_loan_blocks_new_borrow(env):
    """v1 规则：存在逾期未还借阅时不能继续借阅（后续版本如调整，请同步更新本用例）。"""
    client, _data_dir, _cfg, set_today = env
    member = make_member(client, "S-401", "吴子墨", "student")
    b1 = make_book(client, "978-0-0000-0061-1", "雾港手记", "林见川", "文学", copies=1)
    b2 = make_book(client, "978-0-0000-0062-8", "麦田与钟表", "沈栖", "文学", copies=1)

    assert client.post("/api/loans", json={"member_id": member["id"], "book_id": b1["id"]}).status_code == 201
    # 借出日 2026-12-14 → 到期 2026-12-28；12-29 起逾期
    set_today("2026-12-29")
    blocked = client.post("/api/loans", json={"member_id": member["id"], "book_id": b2["id"]})
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "OVERDUE_LOANS_EXIST"


def test_snapshot_database_loads(snapshot_env):
    """仓库自带的数据快照可以直接打开，既有读者/书目/借阅都还在。"""
    client, _data_dir = snapshot_env
    members = client.get("/api/members").json()["items"]
    books = client.get("/api/books").json()["items"]
    assert len(members) == 8
    assert len(books) == 6

    fog = find_book(client, "978-7-1000-0001-1")
    assert fog["title"] == "雾港手记"
    assert fog["total_copies"] == 3
    assert fog["available_copies"] == 2

    tide = find_book(client, "978-7-1000-0004-2")
    assert tide["available_copies"] == 0

    teacher = find_member(client, "T2026001")
    active = client.get(f"/api/members/{teacher['id']}/loans", params={"status": "active"}).json()["items"]
    assert len(active) == 1
    assert active[0]["book_title"] == "雾港手记"
    assert active[0]["due_on"] == "2026-12-15"

    visitor = find_member(client, "V2026002")
    returned = client.get(f"/api/members/{visitor['id']}/loans", params={"status": "returned"}).json()["items"]
    assert len(returned) == 1
    assert returned[0]["due_on"] == "2026-11-29"    # 已归还借阅的到期日不随新规则改动
