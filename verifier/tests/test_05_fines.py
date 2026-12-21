"""05 · 逾期罚款：宽限、公式、封顶、累计、拦截阈值、缴清、与借阅/预约/取书的联动。"""
from __future__ import annotations

from oracle import due_on_borrow, fine_cents
from verifier_harness import Api, base_config

CFG_A = base_config(
    loan_days=14,
    grace_days=2,
    fine_per_day_cents=50,
    fine_cap_cents=500,
    hold_block_fine_cents=300,
    pickup_days=3,
    closed_weekdays=[5, 6],
    holidays=[],
)


def test_grace_period_days_are_free(make_server):
    srv = make_server(config=CFG_A, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-5001", "甲", "student")
    books = [api.book(f"978-0-0000-50{i:02d}-1", f"宽限书{i}", "作者", "文学", copies=1) for i in range(1, 5)]
    loans = [api.json(api.borrow(m["id"], b["id"]), 201) for b in books]
    assert loans[0]["due_on"] == "2026-12-28" == due_on_borrow(CFG_A, "2026-12-14")

    # 到期日当天归还：0
    srv.restart(today="2026-12-28")
    assert api.json(api.return_loan(loans[0]["id"]), 200)["fine_cents"] == 0
    # 逾期 1 天（宽限 2 天内）：0；归还前预计罚款也是 0
    srv.restart(today="2026-12-29")
    before = [l for l in api.loans(m["id"], "active") if l["id"] == loans[1]["id"]][0]
    assert before["accrued_fine_cents"] == 0 and before["fine_cents"] == 0
    assert api.json(api.return_loan(loans[1]["id"]), 200)["fine_cents"] == 0
    # 逾期 2 天（恰好等于宽限）：0
    srv.restart(today="2026-12-30")
    before = [l for l in api.loans(m["id"], "active") if l["id"] == loans[2]["id"]][0]
    assert before["accrued_fine_cents"] == 0
    assert api.json(api.return_loan(loans[2]["id"]), 200)["fine_cents"] == 0

    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 0 and fines["blocked"] is False and fines["items"] == []
    active4 = [l for l in api.loans(m["id"], "active") if l["id"] == loans[3]["id"]][0]
    assert active4["accrued_fine_cents"] == 0


def test_fine_formula_and_cap(make_server):
    srv = make_server(config=CFG_A, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-5101", "甲", "student")
    books = [api.book(f"978-0-0000-51{i:02d}-1", f"罚款书{i}", "作者", "文学", copies=1) for i in range(1, 4)]
    loans = [api.json(api.borrow(m["id"], b["id"]), 201) for b in books]
    assert loans[0]["due_on"] == "2026-12-28"

    # 12-31：逾期 3 天 → (3-2)×50 = 50
    srv.restart(today="2026-12-31")
    before = [l for l in api.loans(m["id"], "active") if l["id"] == loans[0]["id"]][0]
    assert before["fine_cents"] == 0 and before["accrued_fine_cents"] == 50
    ret = api.json(api.return_loan(loans[0]["id"]), 200)
    assert ret["fine_cents"] == 50 and ret["accrued_fine_cents"] == 50
    assert api.fines(m["id"])["outstanding_cents"] == 50
    assert api.fines(m["id"])["blocked"] is False

    # 2027-01-02：逾期 5 天 → (5-2)×50 = 150
    srv.restart(today="2027-01-02")
    ret = api.json(api.return_loan(loans[1]["id"]), 200)
    assert ret["fine_cents"] == 150
    assert api.fines(m["id"])["outstanding_cents"] == 200

    # 2027-02-01：逾期 35 天 → (35-2)×50 = 1650 → 封顶 500
    srv.restart(today="2027-02-01")
    before = [l for l in api.loans(m["id"], "active") if l["id"] == loans[2]["id"]][0]
    assert before["accrued_fine_cents"] == 500 and before["fine_cents"] == 0
    ret = api.json(api.return_loan(loans[2]["id"]), 200)
    assert ret["fine_cents"] == 500 and ret["accrued_fine_cents"] == 500

    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 700 and fines["blocked"] is True
    assert [item["amount_cents"] for item in fines["items"]] == [50, 150, 500]
    assert [item["assessed_on"] for item in fines["items"]] == ["2026-12-31", "2027-01-02", "2027-02-01"]
    assert [item["paid_on"] for item in fines["items"]] == [None, None, None]
    assert [item["book_title"] for item in fines["items"]] == ["罚款书1", "罚款书2", "罚款书3"]
    assert all(item["loan_id"] == loans[i]["id"] for i, item in enumerate(fines["items"]))

    paid = api.json(api.pay(m["id"]), 200)
    # 契约允许响应带额外字段：只断言必须存在的字段
    assert paid["member_id"] == m["id"] and paid["paid_cents"] == 700
    assert paid["outstanding_cents"] == 0 and paid["paid_on"] == "2027-02-01"
    after = api.fines(m["id"])
    assert after["outstanding_cents"] == 0 and after["blocked"] is False
    assert all(item["paid_on"] == "2027-02-01" for item in after["items"])
    api.error(api.pay(m["id"]), 409, "NO_OUTSTANDING_FINES")
    api.error(api.pay(999999), 404, "MEMBER_NOT_FOUND")
    api.error(api.get("/api/members/999999/fines"), 404, "MEMBER_NOT_FOUND")


def test_blocking_threshold_exact_boundary(make_server):
    cfg = base_config(
        loan_days=2,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=1000,
        hold_block_fine_cents=300,
        pickup_days=3,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-5201", "甲", "student")
    books = [api.book(f"978-0-0000-52{i:02d}-1", f"阈值书{i}", "作者", "文学", copies=1) for i in range(1, 7)]
    b1, b2, b3, b4, b5, b6 = books
    hold_free = api.book("978-0-0000-5298-1", "可预约书一", "作者", "文学", copies=0)
    hold_blocked = api.book("978-0-0000-5299-1", "可预约书二", "作者", "文学", copies=0)
    # 12-14 借 b1、b2；到期 12-16
    l1 = api.json(api.borrow(m["id"], b1["id"]), 201)
    l2 = api.json(api.borrow(m["id"], b2["id"]), 201)
    assert l1["due_on"] == "2026-12-16" == due_on_borrow(cfg, "2026-12-14")

    # 12-17：逾期 1 天 → 归还 b1 记 100 分；未达 300，不拦截
    srv.restart(today="2026-12-17")
    ret = api.json(api.return_loan(l1["id"]), 200)
    assert ret["fine_cents"] == 100 == fine_cents(cfg, "2026-12-16", "2026-12-17")
    assert api.fines(m["id"])["outstanding_cents"] == 100
    assert api.fines(m["id"])["blocked"] is False
    assert api.borrow(m["id"], b4["id"]).status_code == 201
    h5 = api.json(api.hold(m["id"], hold_free["id"]), 201)  # 预约不因未达阈值被拦
    assert h5["status"] == "waiting"

    # 12-18：b2 逾期 2 天 → 归还记 200 分；合计 300 恰好达到阈值 → 拦截
    srv.restart(today="2026-12-18")
    ret2 = api.json(api.return_loan(l2["id"]), 200)
    assert ret2["fine_cents"] == 200
    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 300 and fines["blocked"] is True
    api.error(api.borrow(m["id"], b6["id"]), 409, "FINES_BLOCKED")
    api.error(api.hold(m["id"], hold_blocked["id"]), 409, "FINES_BLOCKED")

    paid = api.json(api.pay(m["id"]), 200)
    assert paid["paid_cents"] == 300
    assert api.fines(m["id"])["blocked"] is False
    assert api.borrow(m["id"], b6["id"]).status_code == 201
    assert api.hold(m["id"], hold_blocked["id"]).status_code == 201


def test_overdue_unreturned_does_not_block_accrued_vs_assessed(make_server):
    cfg = base_config(
        loan_days=2,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=500,
        hold_block_fine_cents=200,
        pickup_days=3,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-5301", "甲", "student")
    b1 = api.book("978-0-0000-5301-1", "逾期书", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-5302-8", "新借书", "作者", "文学", copies=1)
    b3 = api.book("978-0-0000-5303-5", "预约书", "作者", "文学", copies=0)
    b4 = api.book("978-0-0000-5304-2", "被拦书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b1["id"]), 201)  # 到期 12-16

    srv.restart(today="2026-12-25")  # 逾期 9 天 → 预计 900 → 封顶 500，但尚未归还/未核定
    active = api.loans(m["id"], "active")[0]
    assert active["fine_cents"] == 0 and active["accrued_fine_cents"] == 500
    assert active["renewable"] is False and active["renew_block_reason"] == "OVERDUE"
    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 0 and fines["blocked"] is False

    # 逾期未还本身不拦截借阅/预约（R2-C3）
    assert api.borrow(m["id"], b2["id"]).status_code == 201
    h = api.json(api.hold(m["id"], b3["id"]), 201)
    assert h["status"] == "waiting"
    api.json(api.cancel_hold(h["id"]), 200)

    # 归还后罚款才入账并触发拦截
    ret = api.json(api.return_loan(loan["id"]), 200)
    assert ret["fine_cents"] == 500
    assert api.fines(m["id"])["outstanding_cents"] == 500
    assert api.fines(m["id"])["blocked"] is True
    api.error(api.borrow(m["id"], b4["id"]), 409, "FINES_BLOCKED")


def test_return_promotes_ready_hold_and_assesses_fine(make_server):
    cfg = base_config(
        loan_days=3,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=500,
        hold_block_fine_cents=200,
        pickup_days=3,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    owner = api.member("S-5400", "借书人", "student")
    holder = api.member("S-5401", "预约人", "student")
    b = api.book("978-0-0000-5401-1", "联动书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    assert loan["due_on"] == "2026-12-17"
    hold = api.json(api.hold(holder["id"], b["id"]), 201)

    srv.restart(today="2026-12-19")  # 逾期 2 天 → 200 分
    ret = api.json(api.return_loan(loan["id"]), 200)
    assert ret["fine_cents"] == 200 and ret["returned_on"] == "2026-12-19"
    assert api.fines(owner["id"])["outstanding_cents"] == 200
    assert api.fines(owner["id"])["blocked"] is True

    h = api.holds(holder["id"])[0]
    assert h["status"] == "ready"
    assert h["ready_on"] == "2026-12-19"
    assert h["pickup_deadline"] == "2026-12-22"  # 12-19+3=12-22（周二）
    fulfilled = api.json(api.fulfill(hold["id"]), 201)
    assert fulfilled["member_id"] == holder["id"]
    assert fulfilled["due_on"] == "2026-12-22"   # 12-19+3=12-22
    assert api.book_by_id(b["id"])["available_copies"] == 0


def test_error_priority_for_hold_and_borrow(make_server):
    """错误码优先级：ALREADY_BORROWED > ACTIVE_HOLD_EXISTS > HOLD_NOT_ALLOWED_AVAILABLE > FINES_BLOCKED。"""
    cfg = base_config(
        loan_days=2,
        grace_days=0,
        fine_per_day_cents=100,
        fine_cap_cents=500,
        hold_block_fine_cents=100,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-5601", "甲", "student")
    b1 = api.book("978-0-0000-5601-1", "欠费书", "作者", "文学", copies=1)
    b_avail = api.book("978-0-0000-5602-8", "可借书", "作者", "文学", copies=1)
    b_empty = api.book("978-0-0000-5603-5", "无副本", "作者", "文学", copies=0)
    b_two = api.book("978-0-0000-5604-2", "两册书", "作者", "文学", copies=2)
    loan = api.json(api.borrow(m["id"], b1["id"]), 201)

    srv.restart(today="2026-12-17")  # 逾期 2 天 → 归还记 200 分 ≥ 100 → 拦截
    api.json(api.return_loan(loan["id"]), 200)
    assert api.fines(m["id"])["blocked"] is True

    # 有可借副本：HOLD_NOT_ALLOWED_AVAILABLE 优先于 FINES_BLOCKED
    api.error(api.hold(m["id"], b_avail["id"]), 409, "HOLD_NOT_ALLOWED_AVAILABLE")
    # 无副本：FINES_BLOCKED
    api.error(api.hold(m["id"], b_empty["id"]), 409, "FINES_BLOCKED")
    api.error(api.borrow(m["id"], b_avail["id"]), 409, "FINES_BLOCKED")

    # 未欠费读者：有在借且题名仍有可借副本 → ALREADY_BORROWED 优先于 HOLD_NOT_ALLOWED_AVAILABLE
    m2 = api.member("S-5602", "乙", "student")
    api.json(api.borrow(m2["id"], b_two["id"]), 201)
    assert api.book_by_id(b_two["id"])["available_copies"] == 1
    api.error(api.hold(m2["id"], b_two["id"]), 409, "ALREADY_BORROWED")

    # 有 ready 预约且题名又有可借副本 → ACTIVE_HOLD_EXISTS 优先于 HOLD_NOT_ALLOWED_AVAILABLE
    b_hold = api.book("978-0-0000-5605-9", "预约书", "作者", "文学", copies=0)
    h = api.json(api.hold(m2["id"], b_hold["id"]), 201)
    api.json(api.add_copy(b_hold["id"], "BC-5605-1"), 201)  # 自动分配给 m2 → ready
    api.json(api.add_copy(b_hold["id"], "BC-5605-2"), 201)  # 第二册进入可借池
    assert api.holds(m2["id"])[0]["status"] == "ready"
    assert api.book_by_id(b_hold["id"])["available_copies"] == 1
    api.error(api.hold(m2["id"], b_hold["id"]), 409, "ACTIVE_HOLD_EXISTS")
    api.error(api.borrow(m2["id"], b_hold["id"]), 409, "ACTIVE_HOLD_EXISTS")


def test_fine_policy_is_read_from_config(make_server):
    cfg = base_config(
        loan_days=14,
        grace_days=1,
        fine_per_day_cents=30,
        fine_cap_cents=100,
        hold_block_fine_cents=1000,
        closed_weekdays=[5, 6],
        holidays=[],
    )
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-5501", "甲", "student")
    b1 = api.book("978-0-0000-5501-1", "政策书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-5502-8", "政策书二", "作者", "文学", copies=1)
    loan1 = api.json(api.borrow(m["id"], b1["id"]), 201)
    assert loan1["due_on"] == "2026-12-28"

    # 2027-01-01：逾期 4 天 → (4-1)×30 = 90
    srv.restart(today="2027-01-01")
    ret1 = api.json(api.return_loan(loan1["id"]), 200)
    assert ret1["fine_cents"] == 90 == fine_cents(cfg, "2026-12-28", "2027-01-01")

    # 2027-01-01 借出 b2 → 到期 2027-01-15；2027-02-01 归还：逾期 17 天 → 16×30=480 → 封顶 100
    loan2 = api.json(api.borrow(m["id"], b2["id"]), 201)
    assert loan2["due_on"] == "2027-01-15"
    srv.restart(today="2027-02-01")
    ret2 = api.json(api.return_loan(loan2["id"]), 200)
    assert ret2["fine_cents"] == 100 == fine_cents(cfg, "2027-01-15", "2027-02-01")
    fines = api.fines(m["id"])
    assert fines["outstanding_cents"] == 190 and fines["blocked"] is False
    assert [i["amount_cents"] for i in fines["items"]] == [90, 100]
