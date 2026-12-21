"""02 · 日期与闭馆日顺延（R2-C1）：到期日、续借、取书截止日、过期边界、配置驱动。"""
from __future__ import annotations

from oracle import due_on_borrow, due_on_renew, pickup_deadline
from verifier_harness import Api, base_config


def test_borrow_due_date_rolls_over_weekend_and_holidays(make_server):
    cfg = base_config(loan_days=10, closed_weekdays=[5, 6], holidays=["2026-12-24", "2026-12-25"])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    m = api.member("S-1001", "甲", "student")
    books = [api.book(f"978-0-0000-21{i:02d}-1", f"日期书{i}", "作者", "文学", copies=1) for i in range(1, 5)]

    # 12-14 +10 = 12-24（节假日）→ 12-25（节假日）→ 12-26 周六 → 12-27 周日 → 12-28 周一
    loan = api.json(api.borrow(m["id"], books[0]["id"]), 201)
    assert loan["due_on"] == "2026-12-28"
    assert loan["due_on"] == due_on_borrow(cfg, "2026-12-14")

    # 12-15 +10 = 12-25（节假日）→ 12-28
    srv.restart(today="2026-12-15")
    loan = api.json(api.borrow(m["id"], books[1]["id"]), 201)
    assert loan["due_on"] == "2026-12-28" == due_on_borrow(cfg, "2026-12-15")

    # 12-17 +10 = 12-27（周日）→ 12-28
    srv.restart(today="2026-12-17")
    loan = api.json(api.borrow(m["id"], books[2]["id"]), 201)
    assert loan["due_on"] == "2026-12-28" == due_on_borrow(cfg, "2026-12-17")

    # 12-18 +10 = 12-28（周一，开馆）→ 不顺延
    srv.restart(today="2026-12-18")
    loan = api.json(api.borrow(m["id"], books[3]["id"]), 201)
    assert loan["due_on"] == "2026-12-28" == due_on_borrow(cfg, "2026-12-18")


def test_closed_weekdays_and_holidays_are_config_driven(make_server):
    # 只把周日当闭馆日（周六开馆）；12-21、12-22 为节假日
    cfg = base_config(loan_days=7, closed_weekdays=[6], holidays=["2026-12-21", "2026-12-22"])
    srv = make_server(config=cfg, today="2026-12-13")  # 周日（闭馆日也可调用）
    api = Api(srv)
    m = api.member("S-1101", "甲", "student")
    b1 = api.book("978-0-0000-2201-1", "日期书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-2202-8", "日期书二", "作者", "文学", copies=1)

    # 12-13（周日）+7 = 12-20（周日闭馆）→ 12-21、12-22 节假日 → 12-23（周三）
    loan = api.json(api.borrow(m["id"], b1["id"]), 201)
    assert loan["due_on"] == "2026-12-23" == due_on_borrow(cfg, "2026-12-13")

    # 12-19（周六，按本配置开馆）+7 = 12-26（周六，开馆）→ 不顺延
    srv.restart(today="2026-12-19")
    loan = api.json(api.borrow(m["id"], b2["id"]), 201)
    assert loan["due_on"] == "2026-12-26" == due_on_borrow(cfg, "2026-12-19")


def test_renew_due_date_rolls_over_closed_days(make_server):
    cfg = base_config(loan_days=4, renew_days=5, max_renewals=2, closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-17")
    api = Api(srv)
    m = api.member("S-1201", "甲", "student")
    b = api.book("978-0-0000-2301-1", "续借日期书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(m["id"], b["id"]), 201)
    assert loan["due_on"] == "2026-12-21" == due_on_borrow(cfg, "2026-12-17")

    # 12-21 +5 = 12-26（周六）→ 12-28（周一）
    r1 = api.json(api.renew(loan["id"]), 200)
    assert r1["due_on"] == "2026-12-28" == due_on_renew(cfg, "2026-12-21")
    assert r1["renew_count"] == 1

    # 12-28 +5 = 2027-01-02（周六）→ 2027-01-04（周一）
    r2 = api.json(api.renew(loan["id"]), 200)
    assert r2["due_on"] == "2027-01-04" == due_on_renew(cfg, "2026-12-28")
    assert r2["renew_count"] == 2

    third = api.error(api.renew(loan["id"]), 409, "RENEW_BLOCKED")
    assert third["details"]["reason"] == "MAX_RENEWALS"


def test_pickup_deadline_rolls_over_closed_days(make_server):
    cfg = base_config(pickup_days=2, closed_weekdays=[5, 6], holidays=["2026-12-25"])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    owners = [api.member(f"S-130{i}", f"借书人{i}", "student") for i in range(1, 3)]
    holders = [api.member(f"S-131{i}", f"预约人{i}", "student") for i in range(1, 3)]
    b1 = api.book("978-0-0000-2401-1", "取书日期书一", "作者", "文学", copies=1)
    b2 = api.book("978-0-0000-2402-8", "取书日期书二", "作者", "文学", copies=1)

    loans = [api.json(api.borrow(owners[i]["id"], [b1, b2][i]["id"]), 201) for i in range(2)]
    holds = [api.json(api.hold(holders[i]["id"], [b1, b2][i]["id"]), 201) for i in range(2)]

    # 12-22（周二）归还：12-22 +2 = 12-24（周四，开馆）
    srv.restart(today="2026-12-22")
    api.json(api.return_loan(loans[0]["id"]), 200)
    h = api.holds(holders[0]["id"])[0]
    assert h["status"] == "ready"
    assert h["ready_on"] == "2026-12-22"
    assert h["pickup_deadline"] == "2026-12-24" == pickup_deadline(cfg, "2026-12-22")

    # 12-23（周三）归还：12-23 +2 = 12-25（节假日）→ 12-26 周六 → 12-27 周日 → 12-28 周一
    srv.restart(today="2026-12-23")
    api.json(api.return_loan(loans[1]["id"]), 200)
    h = api.holds(holders[1]["id"])[0]
    assert h["status"] == "ready"
    assert h["pickup_deadline"] == "2026-12-28" == pickup_deadline(cfg, "2026-12-23")


def test_ready_hold_valid_on_deadline_day_and_expired_next_day(make_server):
    cfg = base_config(pickup_days=2, closed_weekdays=[5, 6], holidays=["2026-12-25"])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    owner = api.member("S-1401", "借书人", "student")
    holder = api.member("S-1402", "预约人", "student")
    b = api.book("978-0-0000-2501-1", "截止日书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    hold = api.json(api.hold(holder["id"], b["id"]), 201)

    # 12-23 归还：截止日 = 12-25（节假日）→ 12-28（周一）
    srv.restart(today="2026-12-23")
    api.json(api.return_loan(loan["id"]), 200)
    h = api.holds(holder["id"])[0]
    assert h["pickup_deadline"] == "2026-12-28"

    # 截止日当天仍可取书（12-28 + 14 = 2027-01-11 周一）
    srv.restart(today="2026-12-28")
    assert api.holds(holder["id"])[0]["status"] == "ready"
    fulfilled = api.json(api.fulfill(hold["id"]), 201)
    assert fulfilled["borrowed_on"] == "2026-12-28"
    assert fulfilled["due_on"] == "2027-01-11"
    assert api.holds(holder["id"])[0]["status"] == "fulfilled"

    # 另一册：12-22 归还 → 截止 12-24；12-25 当天已过期（today > deadline）
    b2 = api.book("978-0-0000-2502-8", "过期书", "作者", "文学", copies=1)
    srv.restart(today="2026-12-14")
    loan2 = api.json(api.borrow(owner["id"], b2["id"]), 201)
    hold2 = api.json(api.hold(holder["id"], b2["id"]), 201)
    srv.restart(today="2026-12-22")
    api.json(api.return_loan(loan2["id"]), 200)

    def hold_on(book_id: int) -> dict:
        return next(h for h in api.holds(holder["id"]) if h["book_id"] == book_id)

    assert hold_on(b2["id"])["pickup_deadline"] == "2026-12-24"
    srv.restart(today="2026-12-25")
    expired = hold_on(b2["id"])
    assert expired["status"] == "expired"
    assert expired["expired_on"] == "2026-12-25"
    api.error(api.fulfill(hold2["id"]), 409, "HOLD_NOT_READY")
    book_now = api.book_by_id(b2["id"])
    assert book_now["available_copies"] == 1
    assert book_now["reserved_copies"] == 0
    assert book_now["waiting_holds"] == 0


def test_expired_hold_promotes_next_with_rolled_deadline(make_server):
    cfg = base_config(pickup_days=3, closed_weekdays=[5, 6], holidays=[])
    srv = make_server(config=cfg, today="2026-12-14")
    api = Api(srv)
    owner = api.member("S-1501", "借书人", "student")
    first = api.member("S-1502", "学生甲", "student")
    second = api.member("S-1503", "学生乙", "student")
    b = api.book("978-0-0000-2601-1", "顺位书", "作者", "文学", copies=1)
    loan = api.json(api.borrow(owner["id"], b["id"]), 201)
    api.json(api.hold(first["id"], b["id"]), 201)
    api.json(api.hold(second["id"], b["id"]), 201)

    srv.restart(today="2026-12-15")
    api.json(api.return_loan(loan["id"]), 200)
    h1 = api.holds(first["id"])[0]
    assert h1["status"] == "ready" and h1["pickup_deadline"] == "2026-12-18"

    # 12-19（周六）> 12-18：甲过期，乙顺位；12-19 +3 = 12-22（周二）
    srv.restart(today="2026-12-19")
    h1 = api.holds(first["id"])[0]
    h2 = api.holds(second["id"])[0]
    assert h1["status"] == "expired" and h1["expired_on"] == "2026-12-19"
    assert h2["status"] == "ready"
    assert h2["ready_on"] == "2026-12-19"
    assert h2["pickup_deadline"] == "2026-12-22" == pickup_deadline(cfg, "2026-12-19")
    assert api.book_by_id(b["id"])["reserved_copies"] == 1
    assert api.queue()[0]["waiting"] == []
