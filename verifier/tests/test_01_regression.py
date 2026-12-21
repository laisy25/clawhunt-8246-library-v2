"""01 · v1 既有功能回归（除被 R2 明确覆盖的规则外，v1 行为必须保留）。"""
from __future__ import annotations

from oracle import due_on_borrow
from verifier_harness import Api, base_config


def test_health_today_and_open_status(make_server):
    srv = make_server(today="2026-12-14")  # 周一，开馆
    body = Api(srv).health()
    assert body["status"] == "ok"
    assert body["today"] == "2026-12-14"
    assert body["is_open_day"] is True

    srv.restart(today="2026-12-19")  # 周六，闭馆
    body = Api(srv).health()
    assert body["today"] == "2026-12-19"
    assert body["is_open_day"] is False

    srv.restart(today="2026-12-21", config_path=None)  # 周一，默认配置开馆
    assert Api(srv).health()["is_open_day"] is True

    holiday = base_config(holidays=["2026-12-21"])
    cfg = srv.config_path.parent / "holiday.json"
    from verifier_harness import write_config

    write_config(cfg, holiday)
    srv.restart(today="2026-12-21", config_path=cfg)
    assert Api(srv).health()["is_open_day"] is False


def test_admin_members_and_books_create_and_conflicts(api):
    m = api.member("S-0001", "林小满", "student")
    assert m["tier"] == "student" and m["name"] == "林小满"
    api.error(api.post("/api/admin/members", {"card_no": "S-0001", "name": "重复", "tier": "student"}), 409, "CARD_NO_EXISTS")
    api.error(api.post("/api/admin/members", {"card_no": "S-0002", "name": "类型错", "tier": "vip"}), 422, "VALIDATION_ERROR")
    api.error(api.post("/api/admin/members", {"card_no": "", "name": "空证号", "tier": "student"}), 422, "VALIDATION_ERROR")
    api.error(api.post("/api/admin/members", {"name": "缺字段", "tier": "student"}), 422, "VALIDATION_ERROR")

    b = api.book("978-0-0000-0001-1", "雾港手记", "林见川", "文学", copies=3)
    assert b["total_copies"] == 3 and b["available_copies"] == 3
    assert b["reserved_copies"] == 0 and b["waiting_holds"] == 0
    api.error(
        api.post("/api/admin/books", {"isbn": "978-0-0000-0001-1", "title": "重复", "author": "x", "category": "文学", "copies": 1}),
        409,
        "ISBN_EXISTS",
    )

    added = api.add_copy(b["id"], "BC-0001")
    assert added.status_code == 201, added.text
    payload = added.json()
    assert payload["status"] == "available" and payload["assigned_hold_id"] is None
    api.error(api.add_copy(b["id"], "BC-0001"), 409, "BARCODE_EXISTS")
    api.error(api.add_copy(999999, "BC-9999"), 404, "BOOK_NOT_FOUND")

    book = api.book_by_id(b["id"])
    assert book["total_copies"] == 4 and book["available_copies"] == 4
    api.error(api.get("/api/books/999999"), 404, "BOOK_NOT_FOUND")


def test_catalog_search_filter_and_order(api):
    b1 = api.book("978-0-0000-0101-1", "Python 入门与实践", "周遥", "计算机", copies=1)
    b2 = api.book("978-0-0000-0102-8", "星轨下的邮差", "周遥", "科幻", copies=0)
    b3 = api.book("978-0-0000-0103-5", "雾港手记", "林见川", "文学", copies=2)
    api.book("978-0-0000-0104-2", "南方食谱", "苏禾", "生活", copies=1)

    titles = [b["title"] for b in api.books()]
    assert titles == ["Python 入门与实践", "星轨下的邮差", "雾港手记", "南方食谱"]  # id 升序

    assert [b["title"] for b in api.books(q="邮差")] == ["星轨下的邮差"]
    assert [b["title"] for b in api.books(q="周遥")] == ["Python 入门与实践", "星轨下的邮差"]
    assert [b["title"] for b in api.books(q="0103")] == ["雾港手记"]
    assert [b["title"] for b in api.books(q="python")] == ["Python 入门与实践"]  # 大小写不敏感

    avail = [b["title"] for b in api.books(available=True)]
    assert avail == ["Python 入门与实践", "雾港手记", "南方食谱"]
    unavail = [b["title"] for b in api.books(available=False)]
    assert unavail == ["星轨下的邮差"]
    assert [b["title"] for b in api.books(q="周遥", available=False)] == ["星轨下的邮差"]


def test_borrow_return_basic_fields_and_loan_filters(api):
    today = "2026-12-14"
    m = api.member("S-0101", "林小满", "student")
    b = api.book("978-0-0000-0201-1", "雾港手记", "林见川", "文学", copies=2)

    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    assert loan["status"] == "active"
    assert loan["borrowed_on"] == today
    assert loan["due_on"] == due_on_borrow(base_config(), today) == "2026-12-28"
    assert loan["returned_on"] is None
    assert loan["member_id"] == m["id"] and loan["book_id"] == b["id"]
    assert loan["book_title"] == "雾港手记" and loan["member_name"] == "林小满"

    book = api.book_by_id(b["id"])
    assert book["available_copies"] == 1

    assert [x["id"] for x in api.loans(m["id"], "active")] == [loan["id"]]
    assert [x["id"] for x in api.loans(m["id"], "returned")] == []

    ret = api.json(api.return_loan(loan["id"]), 200)
    assert ret["status"] == "returned" and ret["returned_on"] == today
    assert ret["fine_cents"] == 0 and ret["accrued_fine_cents"] == 0
    assert api.book_by_id(b["id"])["available_copies"] == 2

    api.error(api.return_loan(loan["id"]), 409, "LOAN_NOT_ACTIVE")
    api.error(api.return_loan(999999), 404, "LOAN_NOT_FOUND")
    api.error(api.borrow(999999, b["id"]), 404, "MEMBER_NOT_FOUND")
    api.error(api.borrow(m["id"], 999999), 404, "BOOK_NOT_FOUND")

    all_loans = api.loans(m["id"], "all")
    assert [x["id"] for x in all_loans] == [loan["id"]]
    assert api.loans(m["id"], "returned")[0]["id"] == loan["id"]
    assert api.loans(m["id"], "active") == []
    api.error(api.get(f"/api/members/{m['id']}/loans?status=bogus"), 422, "VALIDATION_ERROR")
    api.error(api.get("/api/members/999999/loans"), 404, "MEMBER_NOT_FOUND")


def test_borrow_limit_by_tier(api):
    cfg = base_config(tier_limits={"student": 5, "teacher": 8, "visitor": 2})
    assert cfg["tier_limits"]["visitor"] == 2  # 默认配置即 2
    v = api.member("V-0201", "何秀兰", "visitor")
    books = [api.book(f"978-0-0000-03{i:02d}-1", f"访客书{i}", "作者", "文学", copies=1) for i in range(1, 5)]
    for i in range(2):
        assert api.borrow(v["id"], books[i]["id"]).status_code == 201
    api.error(api.borrow(v["id"], books[2]["id"]), 409, "BORROW_LIMIT_REACHED")
    first = api.loans(v["id"], "active")[0]
    api.json(api.return_loan(first["id"]), 200)
    assert api.borrow(v["id"], books[2]["id"]).status_code == 201


def test_already_borrowed_and_no_available_copy(api):
    m1 = api.member("S-0301", "甲", "student")
    m2 = api.member("S-0302", "乙", "student")
    b = api.book("978-0-0000-0401-1", "两册书", "作者", "文学", copies=2)
    assert api.borrow(m1["id"], b["id"]).status_code == 201
    api.error(api.borrow(m1["id"], b["id"]), 409, "ALREADY_BORROWED")
    assert api.borrow(m2["id"], b["id"]).status_code == 201
    m3 = api.member("S-0303", "丙", "student")
    api.error(api.borrow(m3["id"], b["id"]), 409, "NO_AVAILABLE_COPY")

    empty = api.book("978-0-0000-0402-8", "零副本", "作者", "文学", copies=0)
    api.error(api.borrow(m3["id"], empty["id"]), 409, "NO_AVAILABLE_COPY")


def test_error_envelope_and_validation_errors(api):
    resp = api.post("/api/loans", {"member_id": "not-an-int", "book_id": 1})
    assert resp.status_code == 422
    body = resp.json()
    assert body["code"] == "VALIDATION_ERROR" and body.get("message")
    assert "details" not in body or isinstance(body["details"], dict)

    resp = api.post("/api/admin/books", {"isbn": "x"})
    assert resp.status_code == 422 and resp.json()["code"] == "VALIDATION_ERROR"

    missing = api.get("/api/books/123456")
    assert missing.status_code == 404
    body = missing.json()
    assert body["code"] == "BOOK_NOT_FOUND" and body.get("message")
