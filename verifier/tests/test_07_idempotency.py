"""07 · 幂等键（R3-D1）：重放、键复用、失败不缓存、持久化、作用域、参数校验、请求体语义比较。"""
from __future__ import annotations

import json

from verifier_harness import Api, base_config


def _key(key: str) -> dict[str, str]:
    return {"Idempotency-Key": key}


def test_borrow_replay_returns_same_response_and_no_duplicate(api):
    m = api.member("S-7001", "甲", "student")
    b = api.book("978-0-0000-7001-1", "幂等书", "作者", "文学", copies=1)
    first = api.borrow(m["id"], b["id"], key="borrow-7001")
    body1 = api.json(first, 201)
    replay = api.borrow(m["id"], b["id"], key="borrow-7001")
    body2 = api.json(replay, 201)
    assert body2 == body1
    assert len(api.loans(m["id"], "all")) == 1
    assert api.book_by_id(b["id"])["available_copies"] == 0

    # 不带 key 的第二次请求按业务规则拒绝（不会误当成重放）
    api.error(api.borrow(m["id"], b["id"]), 409, "ALREADY_BORROWED")


def test_hold_replay_returns_same_response_and_no_duplicate(api):
    m = api.member("S-7101", "甲", "student")
    b = api.book("978-0-0000-7101-1", "无副本", "作者", "文学", copies=0)
    first = api.json(api.hold(m["id"], b["id"], key="hold-7101"), 201)
    replay = api.json(api.hold(m["id"], b["id"], key="hold-7101"), 201)
    assert replay == first
    assert len(api.holds(m["id"])) == 1
    assert api.book_by_id(b["id"])["waiting_holds"] == 1


def test_return_replay_does_not_double_assess_fine(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-7201", "甲", "student")
    b = api.book("978-0-0000-7201-1", "罚款幂等", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)

    srv.restart(today="2026-12-31")  # 逾期 3 天 → 50 分
    first = api.json(api.return_loan(loan["id"], key="ret-7201"), 200)
    assert first["fine_cents"] == 50 and first["returned_on"] == "2026-12-31"
    replay = api.json(api.return_loan(loan["id"], key="ret-7201"), 200)
    assert replay == first

    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 50
    assert len(fines["items"]) == 1
    assert api.loans(m["id"], "returned")[0]["fine_cents"] == 50
    api.error(api.return_loan(loan["id"]), 409, "LOAN_NOT_ACTIVE")


def test_renew_replay_does_not_renew_twice(api):
    m = api.member("S-7301", "甲", "student")
    b = api.book("978-0-0000-7301-1", "续借幂等", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    first = api.json(api.renew(loan["id"], key="ren-7301"), 200)
    assert first["due_on"] == "2027-01-11" and first["renew_count"] == 1
    replay = api.json(api.renew(loan["id"], key="ren-7301"), 200)
    assert replay == first
    current = api.loans(m["id"], "active")[0]
    assert current["renew_count"] == 1 and current["due_on"] == "2027-01-11"


def test_fulfill_replay_does_not_create_second_loan(api):
    owner = api.member("S-7400", "借书人", "student")
    holder = api.member("S-7401", "预约人", "student")
    b = api.book("978-0-0000-7401-1", "取书幂等", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    hold = api.json(api.hold(holder["id"], b["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(holder["id"])[0]["status"] == "ready"

    first = api.json(api.fulfill(hold["id"], key="ful-7401"), 201)
    replay = api.json(api.fulfill(hold["id"], key="ful-7401"), 201)
    assert replay == first
    assert len(api.loans(holder["id"], "active")) == 1
    assert api.holds(holder["id"])[0]["status"] == "fulfilled"
    api.error(api.fulfill(hold["id"]), 409, "HOLD_NOT_READY")


def test_cancel_replay_does_not_advance_queue_twice(api):
    owner = api.member("S-7500", "借书人", "student")
    m1 = api.member("S-7501", "学生一", "student")
    m2 = api.member("S-7502", "学生二", "student")
    b = api.book("978-0-0000-7501-1", "取消幂等", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    h1 = api.json(api.hold(m1["id"], b["id"]), 201)
    h2 = api.json(api.hold(m2["id"], b["id"]), 201)
    api.json(api.return_loan(loan["id"]), 200)
    assert api.holds(m1["id"])[0]["status"] == "ready"

    first = api.json(api.cancel_hold(h1["id"], key="can-7501"), 200)
    assert first["status"] == "cancelled"
    h2_now = api.holds(m2["id"])[0]
    assert h2_now["status"] == "ready" and h2_now["ready_on"] == "2026-12-14"
    assert h2_now["pickup_deadline"] == "2026-12-17"

    replay = api.json(api.cancel_hold(h1["id"], key="can-7501"), 200)
    assert replay == first
    after = api.holds(m2["id"])[0]
    assert after["status"] == "ready" and after["pickup_deadline"] == "2026-12-17"
    assert api.book_by_id(b["id"])["reserved_copies"] == 1


def test_pay_fines_replay_returns_original_response(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-7601", "甲", "student")
    b = api.book("978-0-0000-7601-1", "缴费幂等", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    srv.restart(today="2026-12-31")
    api.json(api.return_loan(loan["id"]), 200)

    first = api.json(api.pay(m["id"], key="pay-7601"), 200)
    assert first["member_id"] == m["id"] and first["paid_cents"] == 50
    assert first["outstanding_cents"] == 0 and first["paid_on"] == "2026-12-31"
    replay = api.json(api.pay(m["id"], key="pay-7601"), 200)
    assert replay == first  # 重放：原样返回首次响应（含可能存在的额外字段）
    assert api.fines(m["id"])["outstanding_cents"] == 0
    api.error(api.pay(m["id"]), 409, "NO_OUTSTANDING_FINES")


def test_same_key_different_body_is_conflict(api):
    m1 = api.member("S-7701", "甲", "student")
    m2 = api.member("S-7702", "乙", "student")
    b1 = api.book("978-0-0000-7701-1", "书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-7702-8", "书二", "作者", "文学", copies=1)
    api.json(api.borrow(m1["id"], b1["id"], key="same-key-1"), 201)
    api.error(api.borrow(m2["id"], b2["id"], key="same-key-1"), 409, "IDEMPOTENCY_KEY_REUSED")
    assert api.loans(m2["id"], "all") == []
    assert api.book_by_id(b2["id"])["available_copies"] == 1

    b3 = api.book("978-0-0000-7703-5", "无副本", "作者", "文学", copies=0)
    api.json(api.hold(m1["id"], b3["id"], key="same-key-2"), 201)
    api.error(api.hold(m2["id"], b3["id"], key="same-key-2"), 409, "IDEMPOTENCY_KEY_REUSED")
    assert api.holds(m2["id"]) == []
    assert api.book_by_id(b3["id"])["waiting_holds"] == 1


def test_invalid_idempotency_keys_are_rejected(api):
    m = api.member("S-7801", "甲", "student")
    b = api.book("978-0-0000-7801-1", "校验书", "作者", "文学", copies=1)
    # 注：HTTP 头只能承载 ASCII/拉丁字符，非 ASCII 键无法通过标准客户端发送，故不测中文键
    for bad in ["bad key", "a" * 65, "key/slash", "key:colon", "key?x", ""]:
        resp = api.borrow(m["id"], b["id"], key=bad)
        api.error(resp, 422, "VALIDATION_ERROR")
    assert api.loans(m["id"], "all") == []
    assert api.book_by_id(b["id"])["available_copies"] == 1

    # 合法字符集与 64 长度边界
    ok1 = api.borrow(m["id"], b["id"], key="A.b_c-1")
    assert ok1.status_code == 201, ok1.text
    b2 = api.book("978-0-0000-7802-8", "校验书二", "作者", "文学", copies=1)
    ok2 = api.borrow(m["id"], b2["id"], key="a" * 64)
    assert ok2.status_code == 201, ok2.text


def test_failed_requests_are_not_cached(api):
    m = api.member("S-7901", "甲", "student")
    m2 = api.member("S-7902", "乙", "student")
    b = api.book("978-0-0000-7901-1", "失败不缓存", "作者", "文学", copies=1)

    # 先因“有可借副本”失败；借走副本后同一 key 重试 → 成功
    api.error(api.hold(m["id"], b["id"], key="hold-retry"), 409, "HOLD_NOT_ALLOWED_AVAILABLE")
    api.json(api.borrow(m2["id"], b["id"]), 201)
    hold = api.json(api.hold(m["id"], b["id"], key="hold-retry"), 201)
    assert hold["status"] == "waiting" and hold["position"] == 1

    # 借阅：先因无副本失败；归还后同一 key 重试 → 成功
    b2 = api.book("978-0-0000-7902-8", "失败不缓存二", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m2["id"], b2["id"]), 201)
    api.error(api.borrow(m["id"], b2["id"], key="borrow-retry"), 409, "NO_AVAILABLE_COPY")
    api.json(api.return_loan(loan["id"]), 200)
    loan2 = api.json(api.borrow(m["id"], b2["id"], key="borrow-retry"), 201)
    assert loan2["member_id"] == m["id"] and loan2["status"] == "active"
    assert len([l for l in api.loans(m["id"], "active") if l["book_id"] == b2["id"]]) == 1


def test_idempotency_records_persist_across_restart(make_server):
    cfg = base_config(closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-8001", "甲", "student")
    b = api.book("978-0-0000-8001-1", "重启幂等", "作者", "文学", copies=1)
    first = api.json(api.borrow(m["id"], b["id"], key="persist-borrow"), 201)

    srv.restart(today="2026-12-14")
    replay = api.json(api.borrow(m["id"], b["id"], key="persist-borrow"), 201)
    assert replay == first
    assert len(api.loans(m["id"], "all")) == 1

    # 归还也持久化：重启后重放归还，仍返回首次成功响应
    ret = api.json(api.return_loan(first["id"], key="persist-return"), 200)
    srv.restart(today="2026-12-15")
    ret_replay = api.json(api.return_loan(first["id"], key="persist-return"), 200)
    assert ret_replay == ret
    assert ret_replay["returned_on"] == "2026-12-14"
    api.error(api.return_loan(first["id"]), 409, "LOAN_NOT_ACTIVE")


def test_key_is_scoped_by_method_and_path(api):
    m1 = api.member("S-8101", "甲", "student")
    m2 = api.member("S-8102", "乙", "student")
    b1 = api.book("978-0-0000-8101-1", "书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-8102-8", "无副本", "作者", "文学", copies=0)

    # 同一个 key 用在 /api/loans 与 /api/holds：互不影响
    loan = api.json(api.borrow(m1["id"], b1["id"], key="shared-key"), 201)
    hold = api.json(api.hold(m2["id"], b2["id"], key="shared-key"), 201)
    assert loan["status"] == "active" and hold["status"] == "waiting"
    assert api.json(api.borrow(m1["id"], b1["id"], key="shared-key"), 201) == loan
    assert api.json(api.hold(m2["id"], b2["id"], key="shared-key"), 201) == hold

    # 同一个 key 用在两个不同 hold 的 cancel 路径：各自独立
    b3 = api.book("978-0-0000-8103-5", "无副本二", "作者", "文学", copies=0)
    h3 = api.json(api.hold(m1["id"], b3["id"]), 201)
    h4 = api.json(api.hold(m2["id"], b3["id"]), 201)
    c1 = api.json(api.cancel_hold(h3["id"], key="shared-cancel"), 200)
    c2 = api.json(api.cancel_hold(h4["id"], key="shared-cancel"), 200)
    assert c1["id"] == h3["id"] and c1["status"] == "cancelled"
    assert c2["id"] == h4["id"] and c2["status"] == "cancelled"


def test_replay_happens_before_business_validation(api):
    m = api.member("S-8201", "甲", "student")
    m2 = api.member("S-8202", "乙", "student")
    b = api.book("978-0-0000-8201-1", "先重放", "作者", "文学", copies=1)
    first = api.json(api.borrow(m["id"], b["id"], key="replay-first"), 201)
    api.json(api.return_loan(first["id"]), 200)  # 归还后：状态已变，但幂等记录仍在

    replay = api.borrow(m["id"], b["id"], key="replay-first")
    assert replay.status_code == 201
    assert replay.json() == first
    assert len(api.loans(m["id"], "all")) == 1

    # 同 key 不同请求体：即使业务上当前可借，也先报 409 幂等键复用
    b2 = api.book("978-0-0000-8202-8", "先重放二", "作者", "文学", copies=1)
    api.error(api.borrow(m2["id"], b2["id"], key="replay-first"), 409, "IDEMPOTENCY_KEY_REUSED")
    assert api.book_by_id(b2["id"])["available_copies"] == 1


def test_body_key_order_is_ignored_for_replay(api):
    """请求体按 JSON 语义比较：键顺序不同不算“不同请求体”。"""
    m = api.member("S-8401", "甲", "student")
    b = api.book("978-0-0000-8401-1", "键序书", "作者", "文学", copies=1)
    headers = {"Idempotency-Key": "order-8401", "Content-Type": "application/json"}
    first = api.server.client.post(
        "/api/loans", content=json.dumps({"member_id": m["id"], "book_id": b["id"]}), headers=headers
    )
    body1 = api.json(first, 201)
    replay = api.server.client.post(
        "/api/loans", content=json.dumps({"book_id": b["id"], "member_id": m["id"]}), headers=headers
    )
    body2 = api.json(replay, 201)
    assert body2 == body1
    assert len(api.loans(m["id"], "all")) == 1
    assert api.book_by_id(b["id"])["available_copies"] == 0


def test_hold_replay_returns_saved_body_even_if_queue_changed(api):
    """重放返回保存时的响应（position 按首次），不按当前队列重算。"""
    owner = api.member("S-8410", "借书人", "student")
    student = api.member("S-8411", "学生", "student")
    teacher = api.member("T-8411", "教师", "teacher")
    b = api.book("978-0-0000-8411-1", "位次书", "作者", "文学", copies=1)
    api.json(api.borrow(owner["id"], b["id"]), 201)
    first = api.json(api.hold(student["id"], b["id"], key="pos-8411"), 201)
    assert first["position"] == 1

    # 教师后到并插到前面；学生当前位次变为 2
    api.json(api.hold(teacher["id"], b["id"]), 201)
    assert api.holds(student["id"])[0]["position"] == 2

    replay = api.json(api.hold(student["id"], b["id"], key="pos-8411"), 201)
    assert replay == first
    assert replay["position"] == 1
    assert len(api.holds(student["id"])) == 1
    assert api.book_by_id(b["id"])["waiting_holds"] == 2


def test_requests_without_key_are_not_idempotent(api):
    m = api.member("S-8301", "甲", "student")
    b = api.book("978-0-0000-8301-1", "无键书", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-8302-8", "无键书二", "作者", "文学", copies=0)
    assert api.borrow(m["id"], b["id"]).status_code == 201
    api.error(api.borrow(m["id"], b["id"]), 409, "ALREADY_BORROWED")
    assert api.hold(m["id"], b2["id"]).status_code == 201
    api.error(api.hold(m["id"], b2["id"]), 409, "ACTIVE_HOLD_EXISTS")
