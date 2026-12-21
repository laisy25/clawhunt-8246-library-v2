"""v2 新功能用例：预约排队、续借、罚款、闭馆顺延、幂等与并发。

这些用例只是参考解的自检；完整验收以独立 verifier 为准。
"""
from __future__ import annotations

from tests.helpers import find_book, make_book, make_member


def member_holds(client, member_id: int) -> list[dict]:
    return client.get(f"/api/members/{member_id}/holds").json()["items"]


def member_loans(client, member_id: int, status: str = "all") -> list[dict]:
    return client.get(f"/api/members/{member_id}/loans", params={"status": status}).json()["items"]


def queue(client) -> list[dict]:
    return client.get("/api/holds/queue").json()["items"]


def test_borrow_due_date_rolls_over_closed_days(env):
    client, _d, _c, set_today = env
    m1 = make_member(client, "S-1001", "甲同学", "student")
    m2 = make_member(client, "S-1002", "乙同学", "student")
    b1 = make_book(client, "978-0-0000-1001-1", "跨年书", "作者", "文学", copies=1)
    b2 = make_book(client, "978-0-0000-1002-8", "周末书", "作者", "文学", copies=1)

    # 2026-12-18（周五）+ 14 天 = 2027-01-01（节假日）→ 顺延到 2027-01-04（周一）
    set_today("2026-12-18")
    loan1 = client.post("/api/loans", json={"member_id": m1["id"], "book_id": b1["id"]}).json()
    assert loan1["due_on"] == "2027-01-04"

    # 2026-12-12（周六）+ 14 天 = 2026-12-26（周六）→ 顺延到 2026-12-28（周一）
    set_today("2026-12-12")
    loan2 = client.post("/api/loans", json={"member_id": m2["id"], "book_id": b2["id"]}).json()
    assert loan2["due_on"] == "2026-12-28"


def test_hold_queue_tier_priority_pickup_and_fulfill(env):
    client, _d, _c, set_today = env
    set_today("2026-12-14")
    owner = make_member(client, "S-1101", "借书人", "student")
    student = make_member(client, "S-1102", "学生甲", "student")
    teacher = make_member(client, "T-1101", "教师乙", "teacher")
    book = make_book(client, "978-0-0000-1101-1", "热门书", "作者", "文学", copies=1)

    loan = client.post("/api/loans", json={"member_id": owner["id"], "book_id": book["id"]}).json()

    h_student = client.post("/api/holds", json={"member_id": student["id"], "book_id": book["id"]}).json()
    assert h_student["status"] == "waiting"
    assert h_student["position"] == 1

    # 教师后预约，但按等级优先排到第 1 位；学生顺延到第 2 位
    h_teacher = client.post("/api/holds", json={"member_id": teacher["id"], "book_id": book["id"]}).json()
    assert h_teacher["position"] == 1
    assert [h["id"] for h in queue(client)[0]["waiting"]] == [h_teacher["id"], h_student["id"]]
    assert member_holds(client, student["id"])[0]["position"] == 2

    # 归还：教师预约变为待取书，取书截止 = 归还日 + 3 天（12-15 + 3 = 12-18 周五）
    set_today("2026-12-15")
    returned = client.post(f"/api/loans/{loan['id']}/return").json()
    assert returned["status"] == "returned"
    teacher_hold = member_holds(client, teacher["id"])[0]
    assert teacher_hold["status"] == "ready"
    assert teacher_hold["ready_on"] == "2026-12-15"
    assert teacher_hold["pickup_deadline"] == "2026-12-18"
    assert find_book(client, "978-0-0000-1101-1")["reserved_copies"] == 1
    assert find_book(client, "978-0-0000-1101-1")["available_copies"] == 0
    assert member_holds(client, student["id"])[0]["position"] == 1

    # 取书：生成借阅，到期日 = 12-15 + 14 = 12-29（周二）
    fulfilled = client.post(f"/api/holds/{teacher_hold['id']}/fulfill")
    assert fulfilled.status_code == 201, fulfilled.text
    lo = fulfilled.json()
    assert lo["member_id"] == teacher["id"]
    assert lo["borrowed_on"] == "2026-12-15"
    assert lo["due_on"] == "2026-12-29"
    assert member_holds(client, teacher["id"])[0]["status"] == "fulfilled"
    assert find_book(client, "978-0-0000-1101-1")["available_copies"] == 0


def test_expired_ready_hold_promotes_next_waiting(env):
    client, _d, _c, set_today = env
    set_today("2026-12-14")
    owner = make_member(client, "S-1201", "借书人", "student")
    first = make_member(client, "S-1202", "学生甲", "student")
    second = make_member(client, "S-1203", "学生乙", "student")
    book = make_book(client, "978-0-0000-1201-1", "仅一册", "作者", "文学", copies=1)

    loan = client.post("/api/loans", json={"member_id": owner["id"], "book_id": book["id"]}).json()
    h1 = client.post("/api/holds", json={"member_id": first["id"], "book_id": book["id"]}).json()
    h2 = client.post("/api/holds", json={"member_id": second["id"], "book_id": book["id"]}).json()

    set_today("2026-12-15")
    client.post(f"/api/loans/{loan['id']}/return")
    assert member_holds(client, first["id"])[0]["status"] == "ready"
    assert member_holds(client, first["id"])[0]["pickup_deadline"] == "2026-12-18"

    # 12-19（周六）已超过取书截止日：第一次预约过期，副本顺位给第二位；
    # 新的取书截止 = 2026-12-19 + 3 = 2026-12-22（周二）。
    set_today("2026-12-19")
    assert member_holds(client, first["id"])[0]["status"] == "expired"
    second_hold = member_holds(client, second["id"])[0]
    assert second_hold["status"] == "ready"
    assert second_hold["ready_on"] == "2026-12-19"
    assert second_hold["pickup_deadline"] == "2026-12-22"
    assert find_book(client, "978-0-0000-1201-1")["reserved_copies"] == 1

    expired_fulfill = client.post(f"/api/holds/{h1['id']}/fulfill")
    assert expired_fulfill.status_code == 409
    assert expired_fulfill.json()["code"] == "HOLD_NOT_READY"

    # 取书截止日当天（12-22）仍可取书；到期日 = 12-22 + 14 = 2027-01-05（周二）
    set_today("2026-12-22")
    fulfilled = client.post(f"/api/holds/{h2['id']}/fulfill")
    assert fulfilled.status_code == 201, fulfilled.text
    assert fulfilled.json()["borrowed_on"] == "2026-12-22"
    assert fulfilled.json()["due_on"] == "2027-01-05"


def test_renew_rules(env):
    client, _d, _c, set_today = env
    set_today("2026-12-14")
    a = make_member(client, "S-1301", "甲", "student")
    b = make_member(client, "S-1302", "乙", "student")
    c = make_member(client, "S-1303", "丙", "student")
    d = make_member(client, "S-1304", "丁", "student")
    e = make_member(client, "S-1305", "戊", "student")
    f = make_member(client, "S-1306", "己", "student")
    g = make_member(client, "S-1307", "庚", "student")
    h = make_member(client, "S-1308", "辛", "student")

    book = make_book(client, "978-0-0000-1301-1", "两册书", "作者", "文学", copies=2)
    loan_a = client.post("/api/loans", json={"member_id": a["id"], "book_id": book["id"]}).json()
    loan_b = client.post("/api/loans", json={"member_id": b["id"], "book_id": book["id"]}).json()
    assert loan_a["due_on"] == "2026-12-28"
    assert loan_a["renewable"] is True
    assert loan_a["renew_block_reason"] is None

    # 第一次续借：12-28 + 14 = 2027-01-11（周一）
    r1 = client.post(f"/api/loans/{loan_a['id']}/renew")
    assert r1.status_code == 200
    assert r1.json()["due_on"] == "2027-01-11"
    assert r1.json()["renew_count"] == 1

    # 第二次续借：2027-01-11 + 14 = 2027-01-25（周一）
    r2 = client.post(f"/api/loans/{loan_a['id']}/renew")
    assert r2.status_code == 200
    assert r2.json()["due_on"] == "2027-01-25"
    assert r2.json()["renew_count"] == 2

    # 第三次：达到上限
    r3 = client.post(f"/api/loans/{loan_a['id']}/renew")
    assert r3.status_code == 409
    assert r3.json()["code"] == "RENEW_BLOCKED"
    assert r3.json()["details"]["reason"] == "MAX_RENEWALS"

    # 有 waiting 预约时不可续借
    client.post("/api/holds", json={"member_id": c["id"], "book_id": book["id"]})
    blocked = client.post(f"/api/loans/{loan_b['id']}/renew")
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "RENEW_BLOCKED"
    assert blocked.json()["details"]["reason"] == "HOLD_QUEUED"

    # 12-15 归还一册 → c 变 ready；已归还的借阅不能再续借
    set_today("2026-12-15")
    client.post(f"/api/loans/{loan_b['id']}/return")
    assert member_holds(client, c["id"])[0]["status"] == "ready"
    returned_renew = client.post(f"/api/loans/{loan_b['id']}/renew")
    assert returned_renew.status_code == 409
    assert returned_renew.json()["code"] == "LOAN_NOT_ACTIVE"

    # ready 不阻止续借：另一题名两册都借出，第三人预约后归还一册变 ready，另一位读者仍可续借
    book2 = make_book(client, "978-0-0000-1302-8", "两册书二", "作者", "文学", copies=2)
    loan_e = client.post("/api/loans", json={"member_id": e["id"], "book_id": book2["id"]}).json()
    loan_f = client.post("/api/loans", json={"member_id": f["id"], "book_id": book2["id"]}).json()
    client.post("/api/holds", json={"member_id": g["id"], "book_id": book2["id"]})
    client.post(f"/api/loans/{loan_f['id']}/return")
    assert member_holds(client, g["id"])[0]["status"] == "ready"
    allowed = client.post(f"/api/loans/{loan_e['id']}/renew")
    assert allowed.status_code == 200
    assert allowed.json()["due_on"] == "2027-01-12"   # 12-15 借出 → 12-29 到期 → 续借 +14 = 2027-01-12
    assert allowed.json()["renew_count"] == 1
    # 之后又出现 waiting 预约 → 不可续借
    client.post("/api/holds", json={"member_id": h["id"], "book_id": book2["id"]})
    blocked_e = client.post(f"/api/loans/{loan_e['id']}/renew")
    assert blocked_e.status_code == 409
    assert blocked_e.json()["details"]["reason"] == "HOLD_QUEUED"

    # 原因优先级：已逾期 > 有排队预约 > 达上限
    set_today("2026-12-01")
    book3 = make_book(client, "978-0-0000-1303-5", "逾期书", "作者", "文学", copies=1)
    loan_o = client.post("/api/loans", json={"member_id": a["id"], "book_id": book3["id"]}).json()
    assert loan_o["due_on"] == "2026-12-15"
    set_today("2026-12-16")
    late = client.post(f"/api/loans/{loan_o['id']}/renew")
    assert late.status_code == 409
    assert late.json()["details"]["reason"] == "OVERDUE"


def test_fines_grace_cap_blocking_and_pay(env):
    client, _d, _c, set_today = env
    set_today("2026-12-01")
    m = make_member(client, "S-1401", "欠费读者", "student")
    b1 = make_book(client, "978-0-0000-1401-1", "书一", "作者", "文学", copies=1)
    b2 = make_book(client, "978-0-0000-1402-8", "书二", "作者", "文学", copies=1)
    b3 = make_book(client, "978-0-0000-1403-5", "书三", "作者", "文学", copies=1)
    b4 = make_book(client, "978-0-0000-1404-2", "书四", "作者", "文学", copies=1)
    b5 = make_book(client, "978-0-0000-1405-9", "书五（无副本）", "作者", "文学", copies=0)

    l1 = client.post("/api/loans", json={"member_id": m["id"], "book_id": b1["id"]}).json()
    l3 = client.post("/api/loans", json={"member_id": m["id"], "book_id": b3["id"]}).json()
    l4 = client.post("/api/loans", json={"member_id": m["id"], "book_id": b4["id"]}).json()
    assert l1["due_on"] == "2026-12-15"

    # 宽限期内归还：逾期 2 天 → 0 元
    set_today("2026-12-17")
    assert client.post(f"/api/loans/{l1['id']}/return").json()["fine_cents"] == 0

    # 逾期 16 天（12-31 归还）：(16-2) × 50 = 700 分
    set_today("2026-12-31")
    ret3 = client.post(f"/api/loans/{l3['id']}/return")
    assert ret3.status_code == 200
    assert ret3.json()["fine_cents"] == 700
    assert ret3.json()["accrued_fine_cents"] == 700

    # 逾期 67 天：触发单笔上限 2000 分；未缴合计 2700 分 ≥ 2000 → 拦截
    set_today("2027-02-20")
    ret4 = client.post(f"/api/loans/{l4['id']}/return")
    assert ret4.json()["fine_cents"] == 2000

    fines = client.get(f"/api/members/{m['id']}/fines").json()
    assert fines["outstanding_cents"] == 2700
    assert fines["blocked"] is True
    assert [f["amount_cents"] for f in fines["items"]] == [700, 2000]

    blocked_borrow = client.post("/api/loans", json={"member_id": m["id"], "book_id": b2["id"]})
    assert blocked_borrow.status_code == 409
    assert blocked_borrow.json()["code"] == "FINES_BLOCKED"

    blocked_hold = client.post("/api/holds", json={"member_id": m["id"], "book_id": b5["id"]})
    assert blocked_hold.status_code == 409
    assert blocked_hold.json()["code"] == "FINES_BLOCKED"

    paid = client.post(f"/api/members/{m['id']}/fines/pay")
    assert paid.status_code == 200
    assert paid.json()["paid_cents"] == 2700
    assert paid.json()["outstanding_cents"] == 0
    assert client.get(f"/api/members/{m['id']}/fines").json()["blocked"] is False

    no_more = client.post(f"/api/members/{m['id']}/fines/pay")
    assert no_more.status_code == 409
    assert no_more.json()["code"] == "NO_OUTSTANDING_FINES"

    # 缴清后恢复借阅与预约
    set_today("2026-12-31")
    assert client.post("/api/loans", json={"member_id": m["id"], "book_id": b2["id"]}).status_code == 201
    assert client.post("/api/holds", json={"member_id": m["id"], "book_id": b5["id"]}).status_code == 201


def test_add_copy_assigns_to_waiting_hold(env):
    client, _d, _c, set_today = env
    set_today("2026-12-14")
    owner = make_member(client, "S-1501", "借书人", "student")
    first = make_member(client, "S-1502", "学生甲", "student")
    second = make_member(client, "T-1501", "教师乙", "teacher")
    book = make_book(client, "978-0-0000-1501-1", "一册书", "作者", "文学", copies=1)

    client.post("/api/loans", json={"member_id": owner["id"], "book_id": book["id"]})
    h1 = client.post("/api/holds", json={"member_id": first["id"], "book_id": book["id"]}).json()
    h2 = client.post("/api/holds", json={"member_id": second["id"], "book_id": book["id"]}).json()
    assert h2["position"] == 1
    assert member_holds(client, first["id"])[0]["position"] == 2

    added = client.post(f"/api/admin/books/{book['id']}/copies", json={"barcode": "NEW-1501-1"})
    assert added.status_code == 201
    assert added.json()["status"] == "reserved"
    assert added.json()["assigned_hold_id"] == h2["id"]

    book_now = find_book(client, "978-0-0000-1501-1")
    assert book_now["total_copies"] == 2
    assert book_now["available_copies"] == 0
    assert book_now["reserved_copies"] == 1
    assert book_now["waiting_holds"] == 1

    added2 = client.post(f"/api/admin/books/{book['id']}/copies", json={"barcode": "NEW-1501-2"})
    assert added2.json()["assigned_hold_id"] == h1["id"]
    assert find_book(client, "978-0-0000-1501-1")["waiting_holds"] == 0


def test_hold_creation_rules_and_cancel(env):
    client, _d, _c, set_today = env
    set_today("2026-12-14")
    m = make_member(client, "S-1601", "甲", "student")
    m2 = make_member(client, "S-1602", "乙", "student")
    available = make_book(client, "978-0-0000-1601-1", "有副本", "作者", "文学", copies=1)
    empty = make_book(client, "978-0-0000-1602-8", "无副本", "作者", "文学", copies=0)

    # 有可借副本时不能预约
    resp = client.post("/api/holds", json={"member_id": m["id"], "book_id": available["id"]})
    assert resp.status_code == 409
    assert resp.json()["code"] == "HOLD_NOT_ALLOWED_AVAILABLE"

    # 无可借副本：可预约；重复预约 → 409
    hold = client.post("/api/holds", json={"member_id": m["id"], "book_id": empty["id"]}).json()
    assert hold["status"] == "waiting" and hold["position"] == 1
    dup = client.post("/api/holds", json={"member_id": m["id"], "book_id": empty["id"]})
    assert dup.status_code == 409
    assert dup.json()["code"] == "ACTIVE_HOLD_EXISTS"

    # 已借阅该书时不能预约
    client.post("/api/loans", json={"member_id": m2["id"], "book_id": available["id"]})
    resp = client.post("/api/holds", json={"member_id": m2["id"], "book_id": available["id"]})
    assert resp.status_code == 409
    assert resp.json()["code"] == "ALREADY_BORROWED"

    # 新增副本会自动分给预约者 → 待取书；此时不能绕过预约直接借阅同一题名
    added = client.post(f"/api/admin/books/{empty['id']}/copies", json={"barcode": "NEW-1602-1"})
    assert added.json()["assigned_hold_id"] == hold["id"]
    resp = client.post("/api/loans", json={"member_id": m["id"], "book_id": empty["id"]})
    assert resp.status_code == 409
    assert resp.json()["code"] == "ACTIVE_HOLD_EXISTS"

    # 取消待取书预约：副本回到可借池
    cancelled = client.post(f"/api/holds/{hold['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["cancelled_on"] == "2026-12-14"
    assert find_book(client, "978-0-0000-1602-8")["available_copies"] == 1
    again = client.post(f"/api/holds/{hold['id']}/cancel")
    assert again.status_code == 409
    assert again.json()["code"] == "HOLD_NOT_ACTIVE"


def test_idempotency_replay_reuse_and_failure_not_cached(env):
    client, _d, _c, set_today = env
    set_today("2026-12-14")
    m = make_member(client, "S-1701", "幂等读者", "student")
    m2 = make_member(client, "S-1702", "另一读者", "student")
    b1 = make_book(client, "978-0-0000-1701-1", "书一", "作者", "文学", copies=1)
    b2 = make_book(client, "978-0-0000-1702-8", "书二", "作者", "文学", copies=1)

    headers = {"Idempotency-Key": "borrow-1701"}
    first = client.post("/api/loans", json={"member_id": m["id"], "book_id": b1["id"]}, headers=headers)
    assert first.status_code == 201
    replay = client.post("/api/loans", json={"member_id": m["id"], "book_id": b1["id"]}, headers=headers)
    assert replay.status_code == 201
    assert replay.json()["id"] == first.json()["id"]
    assert len(member_loans(client, m["id"])) == 1

    # 同 key 不同请求体 → 409
    reused = client.post("/api/loans", json={"member_id": m2["id"], "book_id": b2["id"]}, headers=headers)
    assert reused.status_code == 409
    assert reused.json()["code"] == "IDEMPOTENCY_KEY_REUSED"

    # 非法 key → 422
    bad = client.post("/api/loans", json={"member_id": m["id"], "book_id": b2["id"]}, headers={"Idempotency-Key": "bad key!"})
    assert bad.status_code == 422
    assert bad.json()["code"] == "VALIDATION_ERROR"

    # 失败不缓存：先因“有可借副本”失败，再借走副本后重放同一 key/请求 → 成功
    hold_headers = {"Idempotency-Key": "hold-1701"}
    first_try = client.post("/api/holds", json={"member_id": m["id"], "book_id": b2["id"]}, headers=hold_headers)
    assert first_try.status_code == 409
    assert first_try.json()["code"] == "HOLD_NOT_ALLOWED_AVAILABLE"
    assert client.post("/api/loans", json={"member_id": m2["id"], "book_id": b2["id"]}).status_code == 201
    second_try = client.post("/api/holds", json={"member_id": m["id"], "book_id": b2["id"]}, headers=hold_headers)
    assert second_try.status_code == 201
    assert second_try.json()["status"] == "waiting"
